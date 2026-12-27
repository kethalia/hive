"""Exercise lifecycle cleanup against disposable real Git repositories."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "templates/ai-dev-k8s/scripts/worktree-lifecycle.py"
spec = importlib.util.spec_from_file_location("worktree_lifecycle", SCRIPT)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="hive-lifecycle-")
        self.addCleanup(self.temporary.cleanup)
        self.home = Path(self.temporary.name)
        self.repo = self.home / "projects/owner/repo"
        self.repo.mkdir(parents=True)
        self.git(self.repo, "init", "-b", "main")
        self.git(self.repo, "config", "user.name", "Test")
        self.git(self.repo, "config", "user.email", "test@example.invalid")
        (self.repo / "source.txt").write_text("original\n")
        (self.repo / ".gitignore").write_text("node_modules/\n.next/\n.local-only\n")
        self.git(self.repo, "add", ".")
        self.git(self.repo, "commit", "-m", "test: initial fixture")
        self.manager = module.Worktrees(self.home)
        # Inspect real test-owned processes without depending on unrelated runner
        # services, which can share our UID but forbid reading their /proc links.
        self.process_ids = {str(os.getpid())}
        original_iterdir = Path.iterdir

        def controlled_processes(path):
            if path == Path("/proc"):
                return iter(Path("/proc") / pid for pid in self.process_ids)
            return original_iterdir(path)

        process_namespace = patch.object(Path, "iterdir", controlled_processes)
        process_namespace.start()
        self.addCleanup(process_namespace.stop)

    def git(self, repo, *args):
        result = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True,
                                env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"}, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def create(self):
        result = self.manager.create(self.repo, "task", "fix/task", "HEAD")
        return Path(result["path"])

    def mark(self, path):
        record = self.manager.load(path)
        record.update(status="completed", completed_head=self.git(path, "rev-parse", "HEAD"),
                      completed_at=1)
        self.manager.save(record)

    def test_explicit_codex_adoption_and_deferred_cleanup(self):
        path = self.home / ".codex/worktrees/1234/repo"
        self.git(self.repo, "worktree", "add", "--detach", str(path))
        self.manager.adopt(self.repo, path)
        self.assertEqual(self.manager.prune(), [])
        with patch.object(self.manager, "process_references", return_value=True):
            self.assertEqual(self.manager.complete(path)["status"], "deferred")
        self.assertEqual(self.manager.prune()[0]["status"], "removed")
        self.assertFalse(path.exists())
        self.assertTrue(self.repo.is_dir())

    def test_arbitrary_codex_paths_cannot_be_adopted(self):
        path = self.home / ".codex/sessions/1234/repo"
        self.git(self.repo, "worktree", "add", "--detach", str(path))
        with self.assertRaises(ValueError):
            self.manager.adopt(self.repo, path)

    def test_only_cargo_build_directories_are_recognized_as_targets(self):
        path = self.create()
        (path / ".gitignore").write_text("target/\n")
        crate = path / "nested"
        crate.mkdir()
        (crate / "Cargo.toml").write_text("[package]\n")
        self.git(path, "add", ".")
        self.git(path, "commit", "-m", "test: add nested crate")
        target = crate / "target"
        target.mkdir()
        (target / "notes").write_text("private")
        with self.assertRaises(ValueError):
            self.manager.complete(path)
        (target / ".rustc_info.json").write_text("{}")
        with self.assertRaises(ValueError):
            self.manager.complete(path)
        (target / "notes").unlink()
        (target / "debug").mkdir()
        (target / "debug/.cargo-lock").touch()
        self.assertEqual(self.manager.complete(path)["status"], "removed")

    def add_cache_project(self):
        (self.repo / ".gitignore").write_text(".next/\ntarget/\n")
        (self.repo / "Cargo.toml").write_text("[package]\n")
        (self.repo / "package.json").write_text("{}")
        self.git(self.repo, "add", ".")
        self.git(self.repo, "commit", "-m", "test: add manifests")
        self.manager = module.Storage(self.home)

    def fake_cache(self, root):
        profile = root / "target/debug"
        deps = profile / "deps"
        deps.mkdir(parents=True)
        (profile.parent / ".rustc_info.json").write_text("{}")
        (profile / ".cargo-lock").touch()
        (profile / "finished-binary").write_text("keep")
        (deps / "libtest-0123456789abcdef.rlib").write_text("compiled")
        self.age(profile.parent, 3)
        return deps

    def age(self, path, days):
        stamp = time.time() - days * 86400
        for item in [path, *path.rglob("*")]:
            os.utime(item, (stamp, stamp), follow_symlinks=False)

    def test_storage_preview_and_pressure_preserve_worktrees_and_binaries(self):
        self.add_cache_project()
        path = self.create()
        deps = self.fake_cache(path)
        webpack = path / ".next/preview/cache/webpack"
        webpack.mkdir(parents=True)
        (webpack / "index.pack.gz.old").write_text("pack")
        self.age(webpack, 3)
        self.assertEqual(len(self.manager.storage()["candidates"]), 2)
        with patch.object(module, "RESERVE", 0):
            self.assertFalse(self.manager.storage(True)["candidates"])
        self.assertTrue(deps.exists() and webpack.exists())
        with patch.object(module, "RESERVE", 2**64):
            self.assertEqual(len(self.manager.storage(True)["candidates"]), 2)
            self.assertFalse(self.manager.storage(True)["candidates"])
        self.assertFalse(deps.exists() or webpack.exists())
        self.assertTrue((deps.parent / "finished-binary").exists())
        self.assertEqual(self.manager.load(path)["status"], "active")

    def test_storage_preserves_recent_locked_tracked_in_use_and_unknown_data(self):
        self.add_cache_project()
        path = self.create()
        deps = self.fake_cache(path)
        with patch.object(module, "RESERVE", 2**64):
            def retained():
                self.assertFalse(self.manager.storage(True)["candidates"])
                self.assertTrue(deps.exists())

            with patch.object(self.manager, "process_references", return_value=True):
                retained()
            with patch.object(self.manager, "mounted_paths", return_value={deps / "nested"}):
                retained()
            self.git(self.repo, "worktree", "lock", str(path))
            retained()
            self.git(self.repo, "worktree", "unlock", str(path))
            next(deps.iterdir()).touch()
            retained()
            extra = deps / "notes.zip"
            extra.write_text("keep")
            self.age(deps, 3)
            retained()
            extra.unlink()
            extra.symlink_to(path / "Cargo.toml")
            self.age(deps, 3)
            retained()
            extra.unlink()
            self.age(deps, 3)
            self.git(path, "add", "-f", str(deps))
            retained()

    def test_evidence_requires_explicit_marker_and_seven_days(self):
        self.add_cache_project()
        root = self.home / "projects/.disposable-evidence"
        for name in ("marked", "unmarked", "recent"):
            path = root / name
            path.mkdir(parents=True)
            (path / "trace.zip").write_text("evidence")
            if name != "unmarked":
                (path / ".hive-disposable").touch()
            self.age(path, 6 if name == "recent" else 8)
        with patch.object(module, "RESERVE", 2**64):
            self.manager.storage(True)
        self.assertFalse((root / "marked").exists())
        self.assertTrue((root / "unmarked/trace.zip").exists())
        self.assertTrue((root / "recent/trace.zip").exists())

    def test_storage_preserves_changed_candidate_after_rename(self):
        self.add_cache_project()
        deps = self.fake_cache(self.repo)
        rename = Path.rename

        def concurrent_writer(path, new):
            rename(path, new)
            (new / "new-source.txt").write_text("keep")

        with patch.object(Path, "rename", concurrent_writer), patch.object(module, "RESERVE", 2**64):
            result = self.manager.storage(True)
        self.assertEqual(result["skipped"], 1)
        self.assertEqual(next(deps.parent.rglob("new-source.txt")).read_text(), "keep")

    def test_storage_stops_at_reserve(self):
        self.add_cache_project()
        caches = [self.fake_cache(self.repo), self.fake_cache(self.create())]
        def usage(home):
            free = 14 if all(d.exists() for d in caches) else 15
            return module.shutil._ntuple_diskusage(100 * module.GIB, (100 - free) * module.GIB, free * module.GIB)
        with patch.object(module.shutil, "disk_usage", usage):
            result = self.manager.storage(True)
        self.assertEqual(len(result["candidates"]), 1)
        self.assertIn("Warning", result["after"])
        self.assertIn("Low", result["before"])

    def test_repair_only_dangling_tool_cache_links_into_tmp(self):
        cache = self.home / ".cache"
        (cache / "node").mkdir(parents=True)
        (cache / "node/corepack").symlink_to(self.home / "old-pod")
        (cache / "pip").symlink_to(self.home)
        (cache / "gh").symlink_to("/var/missing-link")
        self.assertEqual(module.repair_cache_links(self.home), ["node/corepack"])
        self.assertTrue((cache / "node/corepack").is_dir())
        self.assertTrue((cache / "node/corepack.hive-old-link").is_symlink())
        self.assertTrue((cache / "pip").is_symlink() and (cache / "gh").is_symlink())
        self.assertEqual(module.repair_cache_links(self.home), [])

    def test_create_reuses_task_without_copying_dependencies(self):
        path = self.create()
        self.assertEqual(path, self.repo.parent / ".worktrees/repo/task")
        self.assertEqual(self.git(self.repo, "branch", "--show-current"), "main")
        self.assertFalse((path / "node_modules").exists())
        again = self.manager.create(self.repo, "task", "fix/task", "HEAD")
        self.assertEqual(again["path"], str(path))
        self.assertEqual(len(list(self.manager.state.glob("*.json"))), 1)

    def test_finish_removes_generated_outputs_and_retains_commits(self):
        path = self.create()
        (path / "source.txt").write_text("finished\n")
        self.git(path, "commit", "-am", "fix: finished task")
        head = self.git(path, "rev-parse", "HEAD")
        (path / "node_modules").mkdir()
        (path / "node_modules/package.js").write_text("generated")
        result = self.manager.complete(path)
        self.assertEqual(result["status"], "removed")
        self.assertFalse(path.exists())
        self.assertTrue(self.repo.exists())
        self.assertEqual(self.git(self.repo, "rev-parse", "fix/task"), head)

    def test_recreated_checkout_replaces_stale_completed_record(self):
        path = self.create()
        self.mark(path)
        stale = self.manager.load(path)
        self.git(self.repo, "worktree", "remove", str(path))
        self.assertEqual(self.create(), path)
        record = self.manager.load(path)
        self.assertEqual(record["status"], "active")
        self.assertGreater(record["created_at"], stale["created_at"])
        self.assertNotIn("completed_head", record)
        self.assertNotIn("completed_at", record)
        self.assertEqual(module.Worktrees(self.home).prune(), [])
        self.assertTrue(path.exists())

    def test_public_adopt_reactivates_manually_recreated_checkouts(self):
        for mode in ["same-branch", "new-branch", "detached"]:
            with self.subTest(mode=mode):
                path = self.create()
                self.mark(path)
                stale = self.manager.load(path)
                self.git(self.repo, "worktree", "remove", str(path))
                if mode == "same-branch":
                    self.git(self.repo, "worktree", "add", str(path), "fix/task")
                elif mode == "new-branch":
                    self.git(self.repo, "worktree", "add", "-b", "fix/manual", str(path), "HEAD")
                else:
                    self.git(self.repo, "worktree", "add", "--detach", str(path), "HEAD")
                branch = self.git(path, "branch", "--show-current")
                head = self.git(path, "rev-parse", "HEAD")
                result = subprocess.run(
                    ["python3", "-B", str(SCRIPT), "--home", str(self.home), "adopt", str(self.repo), str(path)],
                    capture_output=True, text=True, timeout=10,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                record = json.loads(result.stdout)
                self.assertEqual(record["status"], "active")
                self.assertEqual(record["branch"], branch)
                self.assertGreater(record["created_at"], stale["created_at"])
                self.assertNotIn("completed_head", record)
                self.assertNotIn("completed_at", record)
                self.assertEqual(module.Worktrees(self.home).prune(), [])
                self.assertTrue(path.exists())
                self.assertEqual(self.git(path, "rev-parse", "HEAD"), head)
                self.assertEqual((path / "source.txt").read_text(), "original\n")
                self.git(self.repo, "worktree", "remove", str(path))

    def test_adoption_cancels_completion_without_changing_checkout_files(self):
        path = self.create()
        self.mark(path)
        (path / "source.txt").write_text("resumed source\n")
        (path / "new-source.txt").write_text("new work\n")
        record = self.manager.adopt(self.repo, path)
        self.assertEqual(record["status"], "active")
        self.assertNotIn("completed_head", record)
        self.assertEqual(module.Worktrees(self.home).prune(), [])
        self.assertEqual((path / "source.txt").read_text(), "resumed source\n")
        self.assertEqual((path / "new-source.txt").read_text(), "new work\n")

    def test_create_with_wrong_branch_preserves_existing_lifecycle_record(self):
        path = self.create()
        self.mark(path)
        before = self.manager.record_path(path).read_bytes()
        with self.assertRaisesRegex(ValueError, "different branch"):
            self.manager.create(self.repo, "task", "fix/wrong", "HEAD")
        self.assertEqual(self.manager.record_path(path).read_bytes(), before)
        self.assertEqual(self.git(path, "branch", "--show-current"), "fix/task")

    def test_dirty_untracked_and_unknown_ignored_files_are_preserved(self):
        for name in ["source.txt", "new-source.txt", ".local-only"]:
            with self.subTest(name=name):
                path = self.create()
                file = path / name
                file.write_text("must retain\n")
                with self.assertRaises(ValueError):
                    self.manager.complete(path)
                self.assertEqual(file.read_text(), "must retain\n")
                self.assertEqual(self.manager.load(path)["status"], "active")
                if name == "source.txt":
                    self.git(path, "restore", "source.txt")
                else:
                    file.unlink()

    def test_prune_does_not_discover_or_delete_unmanaged_or_active_tasks(self):
        path = self.create()
        unmanaged = self.repo.parent / "repo-unmanaged"
        self.git(self.repo, "worktree", "add", "-b", "fix/unmanaged", str(unmanaged))
        self.assertEqual(self.manager.prune(), [])
        self.assertTrue(path.exists())
        self.assertTrue(unmanaged.exists())

    def test_changed_completed_head_is_preserved(self):
        path = self.create()
        self.mark(path)
        (path / "source.txt").write_text("continued work\n")
        self.git(path, "commit", "-am", "fix: resumed task")
        result = self.manager.prune()
        self.assertEqual(result[0]["status"], "skipped")
        self.assertTrue(path.exists())

    def test_changed_completed_branch_and_nested_repositories_are_preserved(self):
        path = self.create()
        self.mark(path)
        self.git(path, "switch", "-c", "fix/resumed")
        self.assertEqual(self.manager.prune()[0]["status"], "skipped")
        self.git(path, "switch", "fix/task")
        nested = path / "node_modules/nested"
        nested.mkdir(parents=True)
        self.git(nested, "init")
        self.assertEqual(self.manager.prune()[0]["status"], "skipped")
        self.assertTrue((nested / ".git").exists())

    def test_nested_bare_repository_and_its_commits_are_preserved(self):
        path = self.create()
        nested = path / "node_modules/important.git"
        nested.mkdir(parents=True)
        self.git(nested, "init", "--bare")
        self.git(nested, "fetch", str(self.repo), "main:refs/heads/main")
        head = self.git(nested, "rev-parse", "refs/heads/main")
        with self.assertRaisesRegex(ValueError, "bare repository"):
            self.manager.complete(path)
        self.assertTrue(path.exists())
        self.assertEqual(self.git(nested, "rev-parse", "refs/heads/main"), head)

    def test_active_process_defers_and_later_prune_retires_task(self):
        path = self.create()
        process = subprocess.Popen(
            ["python3", "-c", "import sys; f=open(sys.argv[1]); print('ready',flush=True); sys.stdin.read()",
             str(path / "source.txt")], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
        )
        self.process_ids.add(str(process.pid))
        try:
            self.assertEqual(process.stdout.readline().strip(), "ready")
            self.assertEqual(self.manager.complete(path)["status"], "deferred")
            self.assertTrue(path.exists())
        finally:
            process.communicate("", timeout=5)
        self.assertEqual(self.manager.prune()[0]["status"], "removed")

    def test_uninspectable_owner_process_blocks_cleanup(self):
        path = self.create()
        original_readlink = os.readlink

        def restricted_readlink(link, *args, **kwargs):
            if Path(link) == Path("/proc") / str(os.getpid()) / "cwd":
                raise PermissionError("runner process is not inspectable")
            return original_readlink(link, *args, **kwargs)

        with patch.object(module.os, "readlink", restricted_readlink):
            with self.assertRaisesRegex(ValueError, "Cannot inspect a workspace-owner process"):
                self.manager.complete(path)
        self.assertTrue(path.exists())

    def protected_process(self, fd_uid=0):
        # Model Linux's protected /proc links without changing the runner's agents.
        process = self.home / "proc/12345"
        process.mkdir(parents=True)
        (process / "status").write_bytes(b"Uid:\t1000\t1000\t1000\t1000\n")
        (process / "stat").write_bytes(b"12345 (ssh-agent) S 1 12345 12345 0 -1 0\n")
        (process / "cmdline").write_bytes(b"/usr/bin/ssh-agent\0-s\0")
        iterdir, stat, readlink = Path.iterdir, Path.stat, os.readlink

        def entries(path):
            if path == Path("/proc"):
                return iter([process, *iterdir(path)])
            if path == process / "fd":
                raise PermissionError
            return iterdir(path)

        def owner(path, **kwargs):
            if path == process or path == process / "fd":
                return SimpleNamespace(st_uid=1000 if path == process else fd_uid)
            return stat(path, **kwargs)

        def link(path, *args, **kwargs):
            if Path(path).parent == process and not Path(path).is_symlink():
                raise PermissionError
            return readlink(path, *args, **kwargs)

        for mock in (patch.object(Path, "iterdir", entries), patch.object(Path, "stat", owner),
                     patch.object(os, "readlink", link), patch.object(os, "getuid", return_value=1000)):
            mock.start()
            self.addCleanup(mock.stop)
        return process

    def test_detached_key_agents_only_allow_idle_cleanup(self):
        path = self.create()
        process = self.protected_process()
        (process / "cwd").symlink_to(path)
        self.assertEqual(self.manager.complete(path)["status"], "deferred")
        (process / "cwd").unlink()
        with (path / "source.txt").open():
            self.assertEqual(self.manager.complete(path)["status"], "deferred")
        self.assertEqual(self.manager.complete(path)["status"], "removed")
        self.assertFalse(path.exists())

    def test_protected_gpg_agent_allows_retry(self):
        path = self.create()
        process = self.protected_process()
        (process / "stat").write_bytes(b"12345 (gpg-agent) S 1 12345 12345 0 -1 0\n")
        (process / "cmdline").write_bytes(b"/usr/bin/gpg-agent\0--sh\0--daemon\0")
        self.mark(path)
        self.assertEqual(self.manager.prune()[0]["status"], "removed")
        self.assertFalse(path.exists())

    def test_incomplete_or_unexpected_agent_metadata_blocks_cleanup(self):
        path = self.create()
        process = self.protected_process()
        for field, value in (
            ("status", b"Uid:\t1001\t1000\t1000\t1000\n"),
            ("cmdline", b"/tmp/ssh-agent\0-s\0"),
            ("cmdline", b"/usr/bin/ssh-agent\0-s\0-A\0/tmp/socket\0"),
            ("cmdline", b"/usr/bin/gpg-agent\0--sh\0--daemon\0"),
            ("stat", b"12345 (other) S 1 12345 12345 0 -1 0\n"),
            ("stat", b"12345 (ssh-agent) S 99 12345 12345 0 -1 0\n"),
            ("stat", b"12345 (ssh-agent) S 1 99 12345 0 -1 0\n"),
            ("stat", b"12345 (ssh-agent) S 1 12345 99 0 -1 0\n"),
            ("stat", b"12345 (ssh-agent) S 1 12345 12345 9 -1 0\n"),
            ("stat", b"12345 (ssh-agent) S\n"),
            ("status", None),
        ):
            with self.subTest(field=field, value=value):
                original = (process / field).read_bytes()
                if value is None:
                    (process / field).unlink()
                else:
                    (process / field).write_bytes(value)
                with self.assertRaises(ValueError):
                    self.manager.complete(path)
                self.assertTrue(path.exists())
                (process / field).write_bytes(original)

    def test_other_fd_permission_errors_still_block_cleanup(self):
        path = self.create()
        self.protected_process(fd_uid=1000)
        with self.assertRaises(ValueError):
            self.manager.complete(path)
        self.assertTrue(path.exists())

    def test_conflicting_executable_blocks_cleanup(self):
        path = self.create()
        process = self.protected_process()
        (process / "exe").symlink_to("/tmp/ssh-agent")
        with self.assertRaises(ValueError):
            self.manager.complete(path)
        self.assertTrue(path.exists())

    def test_agent_exception_does_not_apply_to_cache_reclamation(self):
        self.add_cache_project()
        deps = self.fake_cache(self.create())
        self.protected_process()
        with patch.object(module, "RESERVE", 2**64):
            self.assertFalse(self.manager.storage(True)["candidates"])
        self.assertTrue(deps.exists())

    def test_live_socket_outside_service_cwd_blocks_cleanup(self):
        path = self.create()
        socket_path = path / "service.sock"
        process = subprocess.Popen(
            ["python3", "-c", "import socket,sys; s=socket.socket(socket.AF_UNIX); "
             "s.bind(sys.argv[1]); print('ready',flush=True); sys.stdin.read()", str(socket_path)],
            cwd=self.repo, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
        )
        self.process_ids.add(str(process.pid))
        try:
            self.assertEqual(process.stdout.readline().strip(), "ready")
            self.assertEqual(self.git(path, "status", "--porcelain", "--untracked-files=all"), "")
            with self.assertRaisesRegex(ValueError, "special filesystem node"):
                self.manager.complete(path)
            self.assertTrue(socket_path.exists())
        finally:
            process.communicate("", timeout=5)
        socket_path.unlink()
        self.assertEqual(self.manager.prune()[0]["status"], "removed")

    def test_fifo_in_generated_directory_blocks_cleanup(self):
        path = self.create()
        (path / "node_modules").mkdir()
        fifo = path / "node_modules/service.pipe"
        os.mkfifo(fifo)
        with self.assertRaisesRegex(ValueError, "special filesystem node"):
            self.manager.complete(path)
        self.assertTrue(fifo.exists())

    def test_primary_paths_and_symlinked_state_cannot_be_deleted(self):
        with self.assertRaises(ValueError):
            self.manager.adopt(self.repo, self.repo)
        link = self.repo.parent / "alias"
        link.symlink_to(self.repo)
        with self.assertRaises(ValueError):
            self.manager.adopt(self.repo, link)
        target = self.home / "outside-state"
        target.mkdir()
        state = self.home / ".local/state/hive/worktrees"
        state.parent.mkdir(parents=True)
        state.symlink_to(target)
        with self.assertRaises(ValueError):
            module.Worktrees(self.home)

    def test_locked_task_is_preserved(self):
        path = self.create()
        self.git(self.repo, "worktree", "lock", str(path))
        self.mark(path)
        self.assertEqual(self.manager.prune()[0]["status"], "skipped")
        self.assertTrue(path.exists())

    def test_checkout_and_nested_bind_mounts_are_preserved(self):
        path = self.create()
        self.mark(path)
        for mounted in [path, path / "node_modules/mounted"]:
            with self.subTest(mounted=mounted):
                with patch.object(self.manager, "mounted_paths", return_value={mounted}):
                    self.assertEqual(self.manager.prune()[0]["status"], "skipped")
                self.assertTrue(path.exists())

    def test_detached_unique_commit_keeps_a_recovery_branch(self):
        path = self.repo.parent / "repo-validation"
        self.git(self.repo, "worktree", "add", "--detach", str(path), "HEAD")
        (path / "source.txt").write_text("validation commit\n")
        self.git(path, "commit", "-am", "test: validation fixture")
        head = self.git(path, "rev-parse", "HEAD")
        self.manager.adopt(self.repo, path)
        result = self.manager.complete(path)
        self.assertEqual(result["status"], "removed")
        self.assertEqual(self.git(self.repo, "rev-parse", result["branch_retained"]), head)

    def test_reused_detached_path_retains_both_unique_commits_without_overwriting_refs(self):
        path = self.repo.parent / "repo-validation"
        retained = []
        for index in range(2):
            self.git(self.repo, "worktree", "add", "--detach", str(path), "main")
            (path / "source.txt").write_text(f"validation commit {index}\n")
            self.git(path, "commit", "-am", f"test: validation fixture {index}")
            head = self.git(path, "rev-parse", "HEAD")
            # An unrelated pre-existing ref must never be overwritten either.
            import hashlib
            occupied = "hive/retained/" + hashlib.sha256(str(path).encode()).hexdigest()[:12] + "-" + head
            self.git(self.repo, "branch", occupied, "main")
            self.manager.adopt(self.repo, path)
            result = self.manager.complete(path)
            self.assertEqual(result["status"], "removed")
            self.assertNotEqual(result["branch_retained"], occupied)
            self.assertEqual(self.git(self.repo, "rev-parse", occupied), self.git(self.repo, "rev-parse", "main"))
            retained.append((result["branch_retained"], head))
        self.assertNotEqual(retained[0][0], retained[1][0])
        for branch, head in retained:
            self.assertEqual(self.git(self.repo, "rev-parse", branch), head)

    def test_bounded_scan_rotates_past_active_malformed_and_unremovable_records(self):
        path = self.create()
        self.mark(path)
        target_name = self.manager.record_path(path).name
        for index in range(50):
            name = f"{index:064x}.json"
            self.assertLess(name, target_name)
            (self.manager.state / name).write_text("not JSON")
        count = 0
        candidate = 0
        while count < 150:
            other = self.repo.parent / f"missing-{candidate}"
            candidate += 1
            if self.manager.record_path(other).name >= target_name:
                continue
            self.manager.save({"version": 1, "path": str(other), "repo": str(self.repo),
                               "status": "active" if count < 100 else "completed"})
            count += 1
        original_iterdir = Path.iterdir

        def ordered_iterdir(directory):
            entries = original_iterdir(directory)
            return iter(sorted(entries, key=lambda entry: entry.name)) if directory == self.manager.state else entries

        with patch.object(Path, "iterdir", ordered_iterdir):
            first = self.manager.prune()
            self.assertTrue(path.exists())
            self.assertTrue(any(item["status"] == "deferred" for item in first))
            # A separate daily invocation must pick up where the bounded scan stopped.
            second = module.Worktrees(self.home).prune()
        self.assertTrue(any(item.get("path") == str(path) and item["status"] == "removed" for item in second))
        self.assertFalse(path.exists())

    def test_scan_checkpoints_before_a_record_exhausts_time_budget(self):
        paths = [self.create(), Path(self.manager.create(self.repo, "other", "fix/other", "HEAD")["path"])]
        for path in paths:
            self.mark(path)
        ordered = sorted(paths, key=lambda path: self.manager.record_path(path).name)

        def expire(record):
            self.manager.deadline = time.monotonic() - 1
            raise TimeoutError("Maintenance budget reached")

        original_iterdir = Path.iterdir

        def ordered_iterdir(directory):
            entries = original_iterdir(directory)
            return iter(sorted(entries, key=lambda entry: entry.name)) if directory == self.manager.state else entries

        with patch.object(Path, "iterdir", ordered_iterdir):
            with patch.object(self.manager, "remove_completed", side_effect=expire):
                self.manager.prune()
            results = module.Worktrees(self.home).prune()
        self.assertEqual([item["path"] for item in results], list(map(str, ordered[::-1])))
        self.assertTrue(all(item["status"] == "removed" for item in results))

    def test_forged_record_cannot_remove_another_checkout(self):
        path = self.create()
        self.mark(path)
        record = self.manager.load(path)
        record["path"] = str(self.home / "unrelated")
        self.manager.record_path(path).write_text(json.dumps(record))
        self.assertEqual(self.manager.prune()[0]["status"], "skipped")
        self.assertTrue(path.exists())

    def test_lifecycle_commands_are_serialized(self):
        with self.manager.lock():
            with self.assertRaises(BlockingIOError):
                with self.manager.lock():
                    self.fail("Second writer acquired lock")


class ManifestTests(unittest.TestCase):
    def test_manifest_is_seeded_once_and_never_overwrites_local_choices_or_symlinks(self):
        content = (ROOT / "templates/ai-dev-k8s/scripts/tools-ci.sh").read_text()
        block = content[content.index("# Seed once:"):content.index("worktree_helper=")]
        defaults = "example/one|example/one\nexample/two|example/two\n"
        import base64
        block = block.replace("${repositories_manifest_b64}", base64.b64encode(defaults.encode()).decode())
        with tempfile.TemporaryDirectory(prefix="hive-manifest-") as temporary:
            home = Path(temporary)
            script = "set -eu\n" + block.replace("$HOME", str(home))

            def run():
                result = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=10)
                self.assertEqual(result.returncode, 0, result.stderr)

            manifest = home / "repositories.txt"
            run()
            self.assertEqual(manifest.read_text(), defaults)
            for choice in ["example/one|example/one\n", ""]:
                manifest.write_text(choice)
                run()
                self.assertEqual(manifest.read_text(), choice)
            manifest.unlink()
            target = home / "user-manifest"
            target.write_text("user choices\n")
            manifest.symlink_to(target)
            run()
            self.assertEqual(target.read_text(), "user choices\n")
            self.assertTrue(manifest.is_symlink())
            self.assertEqual(list(home.glob(".hive-repositories.*")), [])


if __name__ == "__main__":
    unittest.main()
