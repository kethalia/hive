"""Local template tests. Never call GitHub or the user's credential store."""

import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

SOURCE = (
    Path(__file__).resolve().parents[2] / "templates/ai-dev-k8s/assets/github-clone.py"
)


class GitHubClone(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="clone fixture ")
        self.addCleanup(directory.cleanup)
        home = self.home = Path(directory.name).resolve()
        self.env = {
            "HOME": str(home),
            "PATH": "/usr/bin:/bin",
            "GIT_CONFIG_NOSYSTEM": "1",
        }
        spec = importlib.util.spec_from_file_location("github_clone", SOURCE)
        self.tool = importlib.util.module_from_spec(spec)
        with patch.dict(os.environ, self.env, clear=True):
            spec.loader.exec_module(self.tool)
        self.tool.ROOT.mkdir(mode=0o700)

    def call(self, repo="owner/example", **extra):
        return self.tool.request(
            "tools/call",
            {
                "name": self.tool.NAME,
                "arguments": {"repository": repo, **extra},
            },
        )

    def test_stdio_exposes_only_the_clone_tool(self):
        messages = [
            {
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": "2025-06-18"},
            },
            {"method": "notifications/initialized"},
            {"id": 2, "method": "tools/list"},
            {
                "id": 3,
                "method": "tools/call",
                "params": {"name": "run", "arguments": {}},
            },
        ]
        run = subprocess.run(
            ["/usr/bin/python3", "-I", "-B", SOURCE],
            env=self.env,
            check=True,
            capture_output=True,
            input="".join(json.dumps({"jsonrpc": "2.0", **m}) + "\n" for m in messages),
            text=True,
        )
        hello, listing, unknown = map(json.loads, run.stdout.splitlines())
        self.assertEqual(hello["result"]["protocolVersion"], "2025-06-18")
        (tool,) = listing["result"]["tools"]
        self.assertEqual(tool["name"], "clone_github_repository")
        self.assertEqual(tool["inputSchema"]["required"], ["repository"])
        self.assertFalse(tool["inputSchema"]["additionalProperties"])
        self.assertTrue(unknown["result"]["isError"])

    def test_invalid_names_and_occupied_paths_never_start_a_clone(self):
        root = self.tool.ROOT
        owner = root / "Owner"
        owner.mkdir()
        (root / "link").symlink_to(self.home)
        (owner / "linked").symlink_to(self.home)
        (owner / "taken").mkdir()
        (owner / "taken" / "work").write_text("private work")
        with patch.object(self.tool, "run") as run:
            for name in (
                "bad",
                "/repo",
                "a/.",
                "a/..",
                "a/--bare",
                "a/b.git",
                "a/b/c",
                "a/b\n",
                "a/b;cmd",
                "https://github.com/a/b",
                "link/repo",
                "owner/linked",
                "owner/TAKEN",
                None,
                {},
                42,
            ):
                with self.subTest(name=name):
                    self.assertTrue(self.call(name)["isError"])
            self.assertTrue(self.call(path="/tmp")["isError"])
            run.assert_not_called()
        self.assertEqual((owner / "taken" / "work").read_text(), "private work")

    def test_real_git_checkout_and_repeat_without_network(self):
        origin = self.home / "source"

        def git(*args):
            return subprocess.run(
                ["/usr/bin/git", *args], env=self.env, check=True, capture_output=True
            )

        git("init", "-q", str(origin))
        (origin / "file").write_text("initial")
        git("-C", str(origin), "add", "file")
        git(
            "-C",
            str(origin),
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.com",
            "commit",
            "-qm",
            "test",
        )
        url = "https://github.com/Owner/Example.git"
        normal = self.tool.run

        def local(argv, timeout=30):
            if argv[0] == self.tool.GH:
                return subprocess.CompletedProcess(argv, 0, b"Owner/Example\n")
            if "clone" in argv:
                self.assertEqual(argv[-2], url)
                self.assertIn("--no-recurse-submodules", argv)
                self.assertIn("core.hooksPath=/dev/null", argv)
                self.assertIn("http.followRedirects=false", argv)
                return git("-c", f"url.{origin.as_uri()}.insteadOf={url}", *argv[1:])
            return normal(argv, timeout)

        with patch.object(self.tool, "run", local):
            result = self.call()
        self.assertFalse(result["isError"], result)
        dest = self.tool.ROOT / "Owner" / "Example"
        self.assertEqual((dest / "file").read_text(), "initial")
        self.assertEqual(
            git("-C", str(dest), "config", "remote.origin.url").stdout.decode().strip(),
            url,
        )
        (dest / "file").write_text("edited")
        self.assertFalse(self.call("OWNER/EXAMPLE")["isError"])
        self.assertEqual((dest / "file").read_text(), "edited")
        git(
            "-C",
            str(dest),
            "remote",
            "set-url",
            "origin",
            "https://github.com/another/repo.git",
        )
        self.assertTrue(self.call()["isError"])

    def test_failure_redirect_and_concurrent_creation(self):
        owner = self.tool.ROOT / "owner"
        owner.mkdir()
        for case in ("redirect", "failure", "timeout", "race"):

            def simulate(argv, timeout=30):
                if argv[0] == self.tool.GH:
                    return subprocess.CompletedProcess(
                        argv, 0, b"new/name" if case == "redirect" else b"owner/example"
                    )
                if "clone" not in argv:
                    return subprocess.CompletedProcess(
                        argv, 0, b"https://github.com/owner/example.git"
                    )
                stage = Path(argv[-1])
                stage.mkdir()
                if case == "timeout":
                    raise subprocess.TimeoutExpired("git", 1)
                if case == "race":
                    (owner / "example").mkdir()
                    (stage / ".git").mkdir()
                    for name in ("config", "HEAD"):
                        (stage / ".git" / name).touch()
                return subprocess.CompletedProcess(argv, int(case == "failure"))

            with self.subTest(case=case), patch.object(self.tool, "run", simulate):
                self.assertTrue(self.call()["isError"])
                self.assertFalse(list(owner.glob(".hive-clone-*")))
                self.assertEqual((owner / "example").exists(), case == "race")
        self.assertFalse(list((owner / "example").iterdir()))

    def test_authentication_scope(self):
        with (
            patch.dict(
                os.environ,
                dict(
                    self.env,
                    CODER_SESSION_TOKEN="owner",
                    CODER_AGENT_TOKEN="agent",
                    GH_TOKEN="other",
                    GIT_CONFIG_COUNT="1",
                ),
                clear=True,
            ),
            patch.object(subprocess, "run") as run,
        ):
            self.tool.run([self.tool.GH, "api"])
            env = run.call_args.kwargs["env"]
            self.assertFalse(
                {"CODER_SESSION_TOKEN", "GH_TOKEN", "GIT_CONFIG_COUNT"} & env.keys()
            )
            self.assertEqual(env["CODER_AGENT_TOKEN"], "agent")
            self.tool.AUTH.mkdir(parents=True)
            (self.tool.AUTH / "hosts.yml").touch()
            self.tool.run([self.tool.GIT, "clone"])
            env = run.call_args.kwargs["env"]
            self.assertNotIn("CODER_AGENT_TOKEN", env)
            self.assertEqual(env["GH_CONFIG_DIR"], str(self.tool.AUTH))
            self.assertEqual(env["GIT_ALLOW_PROTOCOL"], "https")
            self.assertEqual(env["GIT_CONFIG_GLOBAL"], "/dev/null")

    def test_login_never_installs_a_plaintext_token(self):
        for contents, status in [
            (b"  oauth_token: unsafe", b"keyring"),
            (b"github.com:", b"file"),
            (b"github.com:", b"keyring"),
        ]:

            def fake_login(argv, env, **kwargs):
                if "login" in argv:
                    (Path(env["GH_CONFIG_DIR"]) / "hosts.yml").write_bytes(contents)
                return subprocess.CompletedProcess(argv, 0, status, b"")

            with (
                patch.dict(os.environ, {"DISPLAY": ":1"}),
                patch.object(subprocess, "run", fake_login),
                patch.object(self.tool, "RUNTIME", self.home),
            ):
                if status == b"keyring" and contents == b"github.com:":
                    self.tool.login()
                    self.assertEqual(
                        (self.tool.AUTH / "hosts.yml").read_bytes(), contents
                    )
                    with self.assertRaises(SystemExit):
                        self.tool.login()
                else:
                    with self.assertRaises(SystemExit):
                        self.tool.login()
                    self.assertFalse(self.tool.AUTH.exists())


if __name__ == "__main__":
    unittest.main()
