#!/usr/bin/env python3
"""Create task worktrees and retire only explicitly completed, unchanged checkouts."""
import argparse
from contextlib import ExitStack, contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time


GENERATED = {"node_modules", ".next", ".turbo", "coverage", "__pycache__", ".pytest_cache"}
DETACHED_KEY_AGENTS = {
    b"ssh-agent": b"/usr/bin/ssh-agent\0-s\0",
    b"gpg-agent": b"/usr/bin/gpg-agent\0--sh\0--daemon\0",
}


def protected_key_agent(process):
    """Recognize only the detached key agents whose fd directory Linux protects."""
    try:
        uid = os.getuid()
        if uid == 0 or (process / "fd").stat().st_uid != 0:
            return False
        # stat starts with pid (comm) state ppid pgrp session tty_nr. The name
        # itself can contain spaces and parentheses, so split at its last ')'.
        identity, _, fields = (process / "stat").read_bytes().rpartition(b") ")
        pid, _, name = identity.partition(b" (")
        command = DETACHED_KEY_AGENTS.get(name)
        if not command or pid != process.name.encode():
            return False
        if fields.split()[1:5] != [b"1", pid, pid, b"0"]:
            return False
        # Require the workspace owner for all four IDs (real, effective, saved, fs).
        status = (process / "status").read_bytes().splitlines()
        uids = next((line.split()[1:] for line in status if line.startswith(b"Uid:")), [])
        if uids != [str(uid).encode()] * 4 or (process / "cmdline").read_bytes() != command:
            return False
        # Linux normally hides exe too. Reject a visible executable that contradicts argv.
        try:
            return os.fsencode(os.readlink(process / "exe")) == command.partition(b"\0")[0]
        except PermissionError:
            return True
    except OSError:
        return False


def plain_path(path, root):
    path = Path(os.path.abspath(Path(path).expanduser()))
    if path == root or not path.is_relative_to(root):
        raise ValueError(f"Path must be below {root}: {path}")
    if path.resolve() != path:
        raise ValueError(f"Symlinked paths are not managed: {path}")
    return path


class Worktrees:
    def __init__(self, home):
        self.home = Path(home).expanduser().resolve()
        self.projects = self.home / "projects"
        self.state = plain_path(self.home / ".local/state/hive/worktrees", self.home)
        self.deadline = time.monotonic() + 80

    @contextmanager
    def lock(self):
        self.state.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        plain_path(self.state.parent, self.home)
        fd = os.open(self.state.parent / "worktree-lifecycle.lock",
                     os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield
        finally:
            os.close(fd)

    def git(self, repo, *args):
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Worktree maintenance budget reached")
        result = subprocess.run(
            ["git", "-c", "core.fsmonitor=false", "-C", str(repo), *args], capture_output=True, text=True,
            timeout=min(10, remaining), env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"},
        )
        if result.returncode:
            raise ValueError(result.stderr.strip() or f"Git exited {result.returncode}")
        return result.stdout.strip()

    def primary(self, repo):
        repo = plain_path(repo, self.projects)
        if len(repo.relative_to(self.projects).parts) != 2:
            raise ValueError("Use the primary projects/<owner>/<repo> checkout")
        common = Path(self.git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir"))
        if common != repo / ".git" or not common.is_dir() or common.is_symlink():
            raise ValueError("Repository must be a primary clone, not another worktree")
        return repo

    def task_path(self, path):
        path = plain_path(path, self.home)
        if path.is_relative_to(self.projects):
            return plain_path(path, self.projects)
        codex = self.home / ".codex/worktrees"
        if not path.is_relative_to(codex) or len(path.relative_to(codex).parts) != 2:
            raise ValueError("Expected a project checkout or .codex/worktrees/<task>/<repo>")
        return path

    def validate(self, repo, path):
        repo = self.primary(repo)
        path = self.task_path(path)
        if path.is_relative_to(self.projects):
            plain_path(path, repo.parent)
        elif path.name != repo.name:
            raise ValueError("Codex worktree must match the primary repository name")
        if path == repo or path.is_relative_to(repo):
            raise ValueError("Primary and nested repository directories cannot be retired")
        paths = [line[9:] for line in self.git(repo, "worktree", "list", "--porcelain").splitlines()
                 if line.startswith("worktree ")]
        if str(path) not in paths:
            raise ValueError("Path is not registered with this repository")
        common = self.git(path, "rev-parse", "--path-format=absolute", "--git-common-dir")
        if common != str(repo / ".git"):
            raise ValueError("Worktree Git metadata does not match its primary clone")
        return repo, path

    def record_path(self, path):
        return self.state / (hashlib.sha256(str(path).encode()).hexdigest() + ".json")

    def write_state(self, file, value):
        self.state.mkdir(parents=True, exist_ok=True, mode=0o700)
        plain_path(self.state, self.home)
        fd, temporary = tempfile.mkstemp(dir=self.state)
        try:
            with os.fdopen(fd, "w") as stream:
                json.dump(value, stream, indent=2)
                stream.write("\n")
            os.replace(temporary, file)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    def save(self, record):
        self.write_state(self.record_path(record["path"]), record)

    def load(self, path):
        file = self.record_path(path)
        if file.is_symlink():
            raise ValueError("Symlinked worktree records are not managed")
        record = json.loads(file.read_text())
        if record.get("version") != 1 or record.get("path") != str(path):
            raise ValueError("Invalid worktree record")
        return record

    def adopt(self, repo, path):
        repo, path = self.validate(repo, path)
        # Explicit adoption starts an active lifecycle for the checkout validated
        # now. A record from an earlier checkout must never authorize its removal.
        branch = self.git(path, "branch", "--show-current")
        record = {"version": 1, "repo": str(repo), "path": str(path), "branch": branch,
                  "status": "active", "created_at": time.time()}
        self.save(record)
        return record

    def create(self, repo, task, branch, base):
        repo = self.primary(repo)
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", task) or task in {".", ".."}:
            raise ValueError("Task names must be a single safe directory name")
        self.git(repo, "check-ref-format", "--branch", branch)
        path = plain_path(repo.parent / ".worktrees" / repo.name / task, repo.parent)
        if path.exists():
            self.validate(repo, path)
            if self.git(path, "branch", "--show-current") != branch:
                raise ValueError("Existing task checkout uses a different branch")
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            branches = self.git(repo, "for-each-ref", "--format=%(refname)", "refs/heads").splitlines()
            args = ["worktree", "add"]
            if "refs/heads/" + branch in branches:
                args += [str(path), branch]
            else:
                args += ["-b", branch, str(path), base]
            self.git(repo, *args)
        self.adopt(repo, path)
        return {"path": str(path), "status": "active"}

    def cargo_target(self, path, entry):
        target = path / entry
        if target.name != "target" or not target.is_dir() or target.resolve() != target:
            return False
        manifest = target.parent / "Cargo.toml"
        if not manifest.is_file() or manifest.is_symlink() or not self.git(
                path, "ls-files", "--", manifest.relative_to(path)):
            return False
        # A directory named target alone is ambiguous. Require Cargo output
        # and retain checkouts containing unknown top-level files or archives.
        info = target / ".rustc_info.json"
        if not info.is_file() or info.is_symlink():
            return False
        found = False
        for item in target.iterdir():
            if item.is_symlink():
                return False
            if item.is_file() and item.name in {".rustc_info.json", "CACHEDIR.TAG"}:
                continue
            if not item.is_dir():
                return False
            profiles = [item] if item.name in {"debug", "release"} else list(item.iterdir())
            if not profiles or any(profile.name not in {"debug", "release"} or profile.is_symlink()
                                   or not (profile / ".cargo-lock").is_file() for profile in profiles):
                return False
            found = True
        return found

    def clean_source(self, path):
        if self.git(path, "status", "--porcelain=v1", "--untracked-files=all"):
            raise ValueError("Tracked changes or untracked files remain")
        ignored = self.git(path, "ls-files", "--others", "--ignored", "--exclude-standard",
                           "--directory", "-z")
        for entry in ignored.split("\0"):
            if (entry and not any(part in GENERATED for part in Path(entry).parts)
                    and not self.cargo_target(path, entry)):
                raise ValueError("Ignored files outside recognized generated directories remain")

    def process_references(self, path, own_fd=None, *, allow_key_agents=False):
        for process in Path("/proc").iterdir():
            if not process.name.isdigit():
                continue
            owned = False
            try:
                owned = process.stat().st_uid == os.getuid()
                links = [process / "cwd", process / "exe"]
                protected = False
                try:
                    links.extend((process / "fd").iterdir())
                except PermissionError:
                    if not (allow_key_agents and owned and protected_key_agent(process)):
                        raise
                    protected = True
                for link in links:
                    if own_fd is not None and link == Path(f"/proc/{os.getpid()}/fd/{own_fd}"):
                        continue
                    try:
                        target = os.readlink(link)
                    except FileNotFoundError:
                        continue
                    except PermissionError:
                        if protected:
                            continue
                        raise
                    if target == str(path) or target.startswith(str(path) + "/"):
                        return True
            except FileNotFoundError:
                continue
            except PermissionError:
                if owned:
                    raise ValueError(f"Cannot inspect a workspace-owner process (PID {process.name})")
        return False

    def mounted_paths(self):
        # st_dev alone misses bind mounts on the same filesystem. Linux mountinfo
        # encodes whitespace/backslashes using octal escapes in field five.
        mounted = set()
        for line in Path("/proc/self/mountinfo").read_text().splitlines():
            value = line.split()[4]
            value = re.sub(r"\\([0-7]{3})", lambda match: chr(int(match[1], 8)), value)
            mounted.add(Path(value))
        return mounted

    def remove_completed(self, record):
        repo, path = self.validate(record["repo"], record["path"])
        if record["status"] != "completed":
            return {"path": str(path), "status": "active"}
        if self.process_references(path, allow_key_agents=True):
            return {"path": str(path), "status": "deferred", "reason": "Process still references checkout"}
        if any(mount == path or mount.is_relative_to(path) for mount in self.mounted_paths()):
            raise ValueError("Mounted checkout or nested mount requires manual cleanup")
        if path.stat().st_dev != repo.stat().st_dev:
            raise ValueError("Checkout filesystem differs from the primary clone")
        if self.git(path, "branch", "--show-current") != record["branch"]:
            raise ValueError("Branch changed after registration")
        if self.git(path, "rev-parse", "HEAD") != record["completed_head"]:
            raise ValueError("HEAD changed after task completion")
        self.clean_source(path)
        # Mount points and nested repositories require separate handling.
        device = path.stat().st_dev
        def fail_walk(error):
            raise error

        for root, directories, files in os.walk(path, followlinks=False, onerror=fail_walk):
            if time.monotonic() >= self.deadline:
                raise TimeoutError("Worktree maintenance budget reached")
            if Path(root).stat().st_dev != device or (root != str(path) and ".git" in directories + files):
                raise ValueError("Nested repository or filesystem requires manual cleanup")
            if "HEAD" in files and "objects" in directories and ("refs" in directories or "packed-refs" in files):
                raise ValueError("Nested bare repository requires manual cleanup")
            for name in directories + files:
                if time.monotonic() >= self.deadline:
                    raise TimeoutError("Worktree maintenance budget reached")
                mode = (Path(root) / name).lstat().st_mode
                if not (stat.S_ISREG(mode) or stat.S_ISDIR(mode) or stat.S_ISLNK(mode)):
                    raise ValueError("Socket or other special filesystem node requires manual cleanup")
        # Detached validation checkouts may contain a unique commit. Keep a branch
        # before removing their registration so committed history stays recoverable.
        retained = record["branch"]
        if not retained and not self.git(repo, "for-each-ref", "--contains", record["completed_head"],
                                         "--format=%(refname)", "refs/heads", "refs/remotes"):
            base = "hive/retained/" + hashlib.sha256(str(path).encode()).hexdigest()[:12] + "-" + record["completed_head"]
            retained = base
            branches = set(self.git(repo, "for-each-ref", "--format=%(refname)", "refs/heads").splitlines())
            suffix = 1
            while "refs/heads/" + retained in branches:
                retained = f"{base}-{suffix}"
                suffix += 1
            self.git(repo, "branch", retained, record["completed_head"])
        # Git performs its own final dirty/locked checks; never force removal or delete a branch.
        self.git(repo, "worktree", "remove", str(path))
        self.record_path(path).unlink()
        parent = path.parent
        grouping = repo.parent / ".worktrees"
        while parent.is_relative_to(grouping):
            try:
                parent.rmdir()
            except OSError:
                break
            parent = parent.parent
        return {"path": str(path), "status": "removed", "branch_retained": retained}

    def complete(self, path):
        path = self.task_path(path)
        record = self.load(path)
        self.validate(record["repo"], path)
        if self.git(path, "branch", "--show-current") != record["branch"]:
            raise ValueError("Branch changed after registration")
        self.clean_source(path)
        record.update(status="completed", completed_at=time.time(),
                      completed_head=self.git(path, "rev-parse", "HEAD"))
        self.save(record)
        return self.remove_completed(record)

    def prune(self):
        results = []
        if not self.state.exists():
            return results
        cursor_file = self.state / ".prune-cursor"
        if cursor_file.is_symlink():
            raise ValueError("Symlinked prune cursor is not managed")
        cursor = json.loads(cursor_file.read_text()) if cursor_file.exists() else ""
        if not isinstance(cursor, str) or (cursor and (Path(cursor).name != cursor or not cursor.endswith(".json"))):
            raise ValueError("Invalid prune cursor")
        files = sorted((file for file in self.state.iterdir() if file.suffix == ".json"),
                       key=lambda file: file.name)
        files = [file for file in files if file.name > cursor] + [file for file in files if file.name <= cursor]
        for index, file in enumerate(files):
            if index >= 200 or time.monotonic() >= self.deadline:
                results.append({"status": "deferred", "reason": "Maintenance budget reached"})
                break
            # Checkpoint before inspecting the record so malformed, active, slow,
            # or unremovable records cannot monopolize future bounded scans.
            self.write_state(cursor_file, file.name)
            try:
                if file.is_symlink():
                    raise ValueError("Symlinked record")
                raw = json.loads(file.read_text())
                path = self.task_path(raw["path"])
                record = self.load(path)
                if file != self.record_path(path):
                    raise ValueError("Record filename mismatch")
                if record["status"] == "completed":
                    results.append(self.remove_completed(record))
            except (OSError, ValueError, KeyError, subprocess.TimeoutExpired, TimeoutError) as error:
                results.append({"record": file.name, "status": "skipped", "reason": str(error)})
        return results


GIB = 1024 ** 3
RESERVE = 15 * GIB
DAY = 86400


def storage_status(home):
    usage = shutil.disk_usage(home)
    level = "Low" if usage.free < RESERVE else "Warning" if usage.used >= 0.8 * usage.total else "OK"
    return f"{level} | {usage.free / GIB:.1f} GiB free | 15 GiB reserve"


def repair_cache_links(home):
    # Old space-saving links into a previous pod break Corepack on restart.
    # Preserve the link itself beside the replacement directory for rollback.
    repaired = []
    for name in ("node/corepack", "pnpm", "node-gyp", "typescript", "uv", "gh", "pip"):
        path = home / ".cache" / name
        if path.parent.resolve() != path.parent or not path.is_symlink():
            continue
        target = Path(os.readlink(path))
        if not target.is_relative_to("/tmp") or ".." in target.parts:
            continue
        try:
            path.stat()
        except FileNotFoundError:
            backup = path.with_name(path.name + ".hive-old-link")
            if os.path.lexists(backup):
                continue
            os.symlink(target, backup)
            if path.is_symlink() and os.readlink(path) == str(target):
                path.unlink()
                path.mkdir(mode=0o700)
                repaired.append(name)
    return repaired


class Storage(Worktrees):
    """Only reclaim regenerable caches. Never complete or remove a checkout."""

    def check_time(self):
        if time.monotonic() >= self.deadline:
            raise TimeoutError("Storage maintenance budget reached")

    def repositories(self):
        for dotgit in self.projects.glob("*/*/.git"):
            self.check_time()
            if not dotgit.is_dir() or dotgit.is_symlink():
                continue
            try:
                repo = self.primary(dotgit.parent)
                entries = self.git(repo, "worktree", "list", "--porcelain", "-z")
            except (OSError, ValueError, subprocess.TimeoutExpired):
                continue
            for entry in entries.split("\0\0"):
                fields = entry.split("\0")
                if not fields[0].startswith("worktree ") or any(
                        field.split(" ", 1)[0] in {"locked", "prunable"} for field in fields):
                    continue
                path = Path(fields[0][9:])
                if path == repo:
                    yield path
                    continue
                grouped = repo.parent / ".worktrees" / repo.name
                codex = self.home / ".codex/worktrees"
                if not (path.parent == grouped or (path.parent.parent == codex and path.name == repo.name)):
                    continue
                try:
                    self.validate(repo, path)
                except (OSError, ValueError, subprocess.TimeoutExpired):
                    continue
                yield path

    def caches(self, repo):
        manifests = self.git(repo, "ls-files", "-z", "--", "Cargo.toml", "**/Cargo.toml",
                             "package.json", "**/package.json")
        for entry in manifests.split("\0"):
            if not entry:
                continue
            manifest = repo / entry
            if manifest.resolve() != manifest or not manifest.is_file():
                continue
            if manifest.name == "Cargo.toml":
                target = manifest.parent / "target"
                info = target / ".rustc_info.json"
                if target.resolve() != target or info.is_symlink() or not info.is_file():
                    continue
                for pattern in ("*/.cargo-lock", "*/*/.cargo-lock"):
                    for lock in target.glob(pattern):
                        if lock.parent.name not in {"debug", "release"} or lock.resolve() != lock:
                            continue
                        for kind in ("incremental", "deps"):
                            yield lock.parent / kind, kind, lock
            else:
                root = manifest.parent / ".next"
                if root.resolve() == root and root.is_dir():
                    yield root / "cache/webpack", "webpack", None
                    for cache in root.glob("*/cache/webpack"):
                        yield cache, "webpack", None

    def cache_ignored(self, repo, path):
        relative = path.relative_to(repo)
        for parent in relative.parents:
            if parent.parts and os.path.lexists(repo / parent / ".git"):
                return False
        # Both the index and HEAD must agree, including during staged removals.
        if self.git(repo, "--literal-pathspecs", "ls-files", "-z", "--", relative):
            return False
        if self.git(repo, "--literal-pathspecs", "ls-tree", "-z", "HEAD", "--", relative):
            return False
        return self.git(repo, "check-ignore", "--", relative) == str(relative)

    def candidates(self):
        evidence = self.projects / ".disposable-evidence"
        if evidence.resolve() == evidence and evidence.is_dir():
            for path in evidence.iterdir():
                marker = path / ".hive-disposable"
                if path.resolve() == path and marker.is_file() and not marker.is_symlink():
                    yield None, path, "evidence", None
        for repo in self.repositories():
            try:
                for path, kind, lock in self.caches(repo):
                    self.check_time()
                    if not path.is_dir() or path.resolve() != path:
                        continue
                    try:
                        if self.cache_ignored(repo, path):
                            yield repo, path, kind, lock
                    except (OSError, ValueError, subprocess.TimeoutExpired):
                        continue
            except (OSError, ValueError, subprocess.TimeoutExpired):
                continue

    def snapshot(self, path, kind, cutoff):
        # A fresh file anywhere, an unexpected name, a nested repository, or
        # a special node disqualifies the whole cache. Never follow links.
        entries = {}

        def failed(error):
            raise error

        for root, dirs, files in os.walk(path, onerror=failed):
            self.check_time()
            if ".git" in dirs + files or ("HEAD" in files and "objects" in dirs):
                return None
            if kind == "deps" and dirs:
                return None
            for name in files:
                if kind == "webpack" and not re.fullmatch(r"(?:index|\d+)\.pack(?:\.gz)?(?:\.old)?", name):
                    return None
                if kind == "deps" and not re.fullmatch(
                        r"[\w-]+(?:-[0-9a-f]{16}|\.(?:rlib|rmeta|so|wasm|d|o))", name):
                    return None
                if kind == "incremental" and not name.endswith((".bin", ".o", ".lock", ".rmeta")):
                    return None
            for name in [".", *dirs, *files]:
                item = Path(root) / name
                info = item.lstat()
                if (info.st_mtime > cutoff or info.st_dev != self.device or
                        not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode))):
                    return None
                entries[item.relative_to(path)] = (info.st_ino, info.st_size, info.st_mtime_ns, info.st_blocks)
                if len(entries) > 100000:
                    return None
        return entries

    def reclaim(self, repo, path, kind, lock, apply):
        cutoff = time.time() - (7 if kind == "evidence" else 2) * DAY
        if (path.resolve() != path or not path.is_dir() or path.stat().st_mtime > cutoff
                or (repo and not (repo / ".git").exists())
                or any(m.is_relative_to(self.home) and m != self.home and
                       (path.is_relative_to(m) or m.is_relative_to(path)) for m in self.mounted_paths())
                or self.process_references(repo or path)):
            return 0
        with ExitStack() as stack:
            own_fd = None
            if lock:
                if not stat.S_ISREG(lock.lstat().st_mode) or lock.stat().st_mtime > cutoff:
                    return 0
                stream = stack.enter_context(lock.open("rb"))
                own_fd = stream.fileno()
                fcntl.flock(own_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            entries = self.snapshot(path, kind, cutoff)
            if not entries:
                return 0
            size = sum(data[3] * 512 for data in entries.values())
            if not apply or not size:
                return size
            if self.process_references(repo or path, own_fd) or path.resolve() != path:
                return 0
            if repo and not self.cache_ignored(repo, path):
                return 0
            if not repo and Path(".hive-disposable") not in entries:
                return 0
            self.check_time()
            # Detach first. A concurrent builder can only populate a new
            # cache at the original name. Keep a changed snapshot for review.
            held = Path(tempfile.mkdtemp(prefix=".hive-hold-", dir=path.parent))
            moved = held / path.name
            try:
                path.rename(moved)
            except OSError:
                held.rmdir()
                raise
            if (moved.resolve() != moved or self.snapshot(moved, kind, cutoff) != entries
                    or self.process_references(repo or moved, own_fd)
                    or any(m == moved or m.is_relative_to(moved) for m in self.mounted_paths())):
                raise ValueError(f"Cache changed during cleanup, retained at {moved}")
            shutil.rmtree(moved)
            held.rmdir()
            return size

    def storage(self, apply=False):
        self.device = self.home.stat().st_dev
        before = shutil.disk_usage(self.home).free
        result = {"before": storage_status(self.home), "apply": apply, "candidates": [], "skipped": 0}
        if not apply or before < RESERVE:
            for repo, path, kind, lock in self.candidates():
                self.check_time()
                if apply and shutil.disk_usage(self.home).free >= RESERVE:
                    break
                try:
                    size = self.reclaim(repo, path, kind, lock, apply)
                except (OSError, ValueError) as error:
                    result["skipped"] += 1
                    print(f"Skipped {path}: {error}", file=sys.stderr)
                    continue
                if size:
                    result["candidates"].append({"path": str(path.relative_to(self.home)), "bytes": size})
        result["after"] = storage_status(self.home)
        result["free_change_bytes"] = shutil.disk_usage(self.home).free - before
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", default=str(Path.home()), help=argparse.SUPPRESS)
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser("create", help="Reuse or create .worktrees/<repo>/<task>")
    create.add_argument("repo")
    create.add_argument("task")
    create.add_argument("--branch", required=True)
    create.add_argument("--base", default="HEAD")
    adopt = sub.add_parser("adopt", help="Register an existing task checkout without changing files")
    adopt.add_argument("repo")
    adopt.add_argument("path")
    complete = sub.add_parser("complete", help="Finish a task and remove its idle clean checkout")
    complete.add_argument("path")
    sub.add_parser("prune", help="Retry cleanup of explicitly completed task checkouts")
    storage = sub.add_parser("storage", help="Report idle cache candidates without deleting them")
    mode = storage.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true", help="Reclaim idle caches below 15 GiB free")
    mode.add_argument("--status", action="store_true", help="Show home disk pressure without scanning")
    mode.add_argument("--repair-links", action="store_true", help="Recover dangling tool cache links to /tmp")
    args = parser.parse_args()
    if os.environ.get("HIVE_WORKSPACE_PROFILE", "software") != "software":
        parser.error("Repository lifecycle operations belong in the software workspace")
    try:
        manager = Storage(args.home)
        if args.command == "storage" and args.status:
            print(storage_status(manager.home))
            return
        if args.command == "storage" and args.repair_links:
            print(json.dumps(repair_cache_links(manager.home)))
            return
        with manager.lock():
            if args.command == "storage":
                result = manager.storage(args.apply)
            elif args.command == "create":
                result = manager.create(args.repo, args.task, args.branch, args.base)
            elif args.command == "adopt":
                result = manager.adopt(args.repo, args.path)
            elif args.command == "complete":
                result = manager.complete(args.path)
            else:
                result = manager.prune()
        print(json.dumps(result, indent=2))
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired, TimeoutError) as error:
        parser.exit(1, f"Worktree lifecycle: {error}\n")


if __name__ == "__main__":
    main()
