"""Run the template's actual startup hook against disposable homes."""
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import tomllib
import unittest


SOURCE = Path(__file__).resolve().parents[2] / "templates/ai-dev-k8s/scripts/tools-ai.sh"
SCRIPT = SOURCE.read_text()
HOOK = SCRIPT[SCRIPT.index("ensure_codex_vm_defaults() {"):SCRIPT.index("\ninstall_official_skills\n")]


class VmSandbox(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name) / "home with spaces"
        self.home.mkdir()
        self.marker = Path(directory.name) / "owner"
        self.marker.write_text("test-vm")
        self.config = self.home / ".codex/config.toml"
        self.tmp = self.home / ".cache/hive-codex-tmp"

    def start(self, **env):
        subprocess.run(["bash", "-ec", HOOK.replace("/etc/hive-owner", '"$1"'), "test", str(self.marker)],
                       check=True, capture_output=True, timeout=10,
                       env={"HOME": str(self.home), "PATH": os.defpath,
                            "HIVE_WORKSPACE_PROFILE": "software", "CODER_WORKSPACE_ID": "test-vm", **env})

    def test_scoped_profile_and_cache_recovery(self):
        self.start()
        first = self.config.read_bytes()
        settings = tomllib.loads(first.decode())
        self.assertEqual(settings["default_permissions"], "hive-workspace")
        profile = settings["permissions"]["hive-workspace"]
        self.assertEqual(profile["extends"], ":workspace")
        self.assertEqual(profile["filesystem"], {":root": "deny", ":slash_tmp": "deny",
                                                 ":minimal": "read", str(self.home): "read"})
        self.assertFalse(profile["network"]["enabled"])
        self.assertEqual(settings["shell_environment_policy"]["set"]["TMPDIR"], str(self.tmp))
        self.assertEqual(stat.S_IMODE(self.config.stat().st_mode), 0o600)
        self.tmp.rmdir()
        self.start()
        self.assertEqual(stat.S_IMODE(self.tmp.stat().st_mode), 0o700)
        self.assertEqual(self.config.read_bytes(), first)

    def test_preserve_other_settings_and_rebuild_after_reset(self):
        self.config.parent.mkdir()
        original = b'# user settings\nmodel = "example"\n[mcp_servers.demo]\ncommand = "demo"'
        for _ in range(2):
            self.config.write_bytes(original)
            self.start()
            self.assertIn(original, self.config.read_bytes())
            self.assertEqual(tomllib.loads(self.config.read_text())["default_permissions"], "hive-workspace")

    def test_explicit_choices_and_invalid_files_are_untouched(self):
        self.config.parent.mkdir()
        for value in ('default_permissions = ":read-only"', 'sandbox_mode = "read-only"',
                      '[permissions.custom]', '[sandbox_workspace_write]', 'bad = [',
                      '[shell_environment_policy.set]\nTMPDIR = "/mine"'):
            with self.subTest(value=value):
                self.config.write_text(value)
                self.start()
                self.assertEqual(self.config.read_text(), value)
                self.assertFalse(self.tmp.exists())

    def test_only_the_registered_software_guest(self):
        self.start(HIVE_WORKSPACE_PROFILE="infrastructure")
        self.start(CODER_WORKSPACE_ID="another-vm")
        self.start(CODER_WORKSPACE_ID="")
        self.start(CODEX_HOME=str(self.home / "other"))
        self.marker.unlink()
        self.start()
        self.assertEqual(list(self.home.iterdir()), [])

    def test_no_symlink_traversal_or_shared_scratch(self):
        self.config.parent.mkdir()
        self.config.symlink_to(self.marker)
        self.start()
        self.assertTrue(self.config.is_symlink())
        self.assertEqual(self.marker.read_text(), "test-vm")
        self.config.unlink()
        self.tmp.parent.mkdir(exist_ok=True)
        self.tmp.symlink_to(self.home)
        self.start()
        self.assertFalse(self.config.exists())
        self.tmp.unlink()
        self.tmp.mkdir()
        self.tmp.chmod(0o755)
        self.start()
        self.assertFalse(self.config.exists())


if __name__ == "__main__":
    unittest.main()
