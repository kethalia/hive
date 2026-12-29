"""Public checks use only synthetic inputs. Full reproduction needs a private release."""

from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import assemble
from home import repair_zsh

ROOT = assemble.HERE


class DesktopRelease(unittest.TestCase):
    def test_pinned_input_and_output(self):
        with self.assertRaisesRegex(ValueError, "input checksum mismatch"):
            assemble.assemble(b"another registration", assemble.DESKTOP)
        with self.assertRaisesRegex(ValueError, "layout"):
            assemble.replace_once(b"duplicate duplicate", b"duplicate", b"new")
        with self.assertRaisesRegex(ValueError, "checksum mismatch"):
            assemble.verify(b"changed", assemble.ARCHIVES[assemble.DESKTOP], "release")

    def test_promotion(self):
        for version in assemble.ARCHIVES:
            with self.subTest(version=version):
                files = {
                    "kubevirt.tf": b'["hive-start-agent", "run-hiveagent.mount"]\npath        = can(regex',
                    "kubevirt/hive-promote": b"/usr/local/libexec/hive-enroll controller",
                    "kubevirt/hive-unlock.service": b"User=controller",
                    "private.tf": b"original",
                }
                assemble.overlay(files, version)
                self.assertEqual(files["private.tf"], b"original")
                self.assertIn(b"/var/lib/hive/${n}.next", files["kubevirt.tf"])
                self.assertEqual(
                    "kubevirt/hive-profile-import" in files, version == assemble.STAGE
                )
                desktop = files["kubevirt/hive-desktop.service"]
                if version == assemble.RETURN:
                    self.assertIn(b"User=controller", desktop)
                    self.assertIn(
                        b"hive-return\n/usr/local/libexec/hive-enroll",
                        files["kubevirt/hive-promote"],
                    )
                    self.assertNotIn("kubevirt/hive-single-user", files)
                    continue
                self.assertIn(
                    b"Before=user@1000.service", files["kubevirt/hive-home.service"]
                )
                self.assertIn(
                    b"/coder-keyring.cred", files["kubevirt/hive-unlock.service"]
                )
                for name in ("desktop", "primary", "unlock"):
                    unit = files[f"kubevirt/hive-{name}.service"]
                    self.assertIn(b"User=coder\nGroup=coder", unit)
                    self.assertIn(b"Requires=hive-home.service", unit)
                    self.assertIn(b"NoNewPrivileges=yes", unit)
                    self.assertEqual(
                        b"SupplementaryGroups=tss" in unit,
                        version == assemble.DESKTOP and name == "desktop",
                    )
                if version == assemble.DESKTOP:
                    self.assertIn(b"InaccessiblePaths=-/dev/tpm0", desktop)
                    self.assertIn(b":/home/coder/.local/bin", desktop)
                for name, body in files.items():
                    if body.startswith(b"#!/bin/bash"):
                        subprocess.run(["bash", "-n"], input=body, check=True)

    def test_shell_marker(self):
        profile = (
            repair_zsh.ANCHOR + b'eval "$(starship init zsh)"\n' + repair_zsh.EXPORT
        )
        fixed = repair_zsh.repair(profile)
        self.assertEqual(fixed.count(repair_zsh.EXPORT), 1)
        self.assertLess(fixed.index(repair_zsh.EXPORT), fixed.index(b"starship init"))
        with self.assertRaises(ValueError):
            repair_zsh.repair(fixed)

    def test_chrome_refuses_unknown_signer(self):
        chrome = runpy.run_path(str(ROOT / "home/hive-update-chrome"))
        package = chrome["package"]
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(package.__globals__, {"get": lambda *args: None}),
            patch("subprocess.run") as gpg,
        ):
            status = b"[GNUPG:] IMPORT_OK 1 " + chrome["pinned"].encode()
            gpg.side_effect = [
                subprocess.CompletedProcess([], 0, status),
                subprocess.CompletedProcess([], 0, b"[GNUPG:] VALIDSIG another-key"),
            ]
            with self.assertRaises(RuntimeError):
                package(Path(tmp))
            self.assertEqual(gpg.call_count, 2)

    def test_profile_import(self):
        runpy.run_path(str(ROOT / "tests/profile.py"))

    def test_retirement_and_return(self):
        runpy.run_path(str(ROOT / "tests/accounts.py"))

    def test_marketplace(self):
        runpy.run_path(str(ROOT / "tests/plugin.py"))

    @unittest.skipUnless(shutil.which("zsh"), "Mac client requires zsh")
    def test_usb(self):
        runpy.run_path(str(ROOT / "tests/usb.py"))


if __name__ == "__main__":
    unittest.main()
