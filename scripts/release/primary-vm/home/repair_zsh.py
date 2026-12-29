"""Repair only the recorded pre-migration zsh profile. Run as coder."""

import hashlib
import os
from pathlib import Path
import stat
import subprocess
import tempfile

OLD = "2ff1268615e0369e8993b5e530a1826324f2952237c41f45a7f38da32054f291"
NEW = "14afe06ac1114e7a2873ca955d2daf0f96f50d371287de7a813052d1593ff762"
ANCHOR = b"# Direnv hook\n"
EXPORT = b'export PATH="$PATH:/home/coder/.local/bin"\n'
BLOCK = b"""# Include user tools before prompt initialization. Keep the installer export intact.
if [[ :$PATH: != *":$HOME/.local/bin:"* ]]; then
export PATH="$PATH:/home/coder/.local/bin"
fi

"""


def repair(src):
    if src.count(EXPORT) != 1 or src.count(ANCHOR) != 1 or not src.endswith(EXPORT):
        raise ValueError("Unexpected shell initialization order")
    return src.removesuffix(EXPORT).replace(ANCHOR, BLOCK + ANCHOR)


def profile(path):
    info = path.lstat()
    if not (
        stat.S_ISREG(info.st_mode)
        and info.st_nlink == 1
        and info.st_uid == os.getuid()
        and stat.S_IMODE(info.st_mode) == 0o600
    ):
        raise ValueError("Expected a private, regular file owned by coder")
    return path.read_bytes()


def main():
    home = Path.home()
    if not (
        os.getuid() == 1000
        and os.uname().nodename == "ai-dev-02"
        and home == Path("/home/coder")
        and home.is_mount()
        and Path("/etc/hive-owner").is_file()
    ):
        raise SystemExit("Run in the registered desktop home")
    os.umask(0o077)
    rc = home / ".zshrc"
    src = profile(rc)
    digest = hashlib.sha256(src).hexdigest()
    if digest == NEW:
        print("Desktop prompt already configured.")
        return
    if digest != OLD:
        raise SystemExit("Custom .zshrc found. Review the PATH order manually.")
    dst = repair(src)
    if hashlib.sha256(dst).hexdigest() != NEW:
        raise ValueError("Unexpected result")
    backup = home / ".local/state/hive/zshrc-20261229-before-desktop-path"
    if backup.parent.resolve() != backup.parent:
        raise ValueError("Unexpected backup directory")
    if not os.path.lexists(backup):
        with backup.open("xb") as f:
            f.write(src)
            f.flush()
            os.fsync(f.fileno())
    if profile(backup) != src:
        raise ValueError("Backup differs. Leaving the original in place.")
    with tempfile.TemporaryDirectory(dir=home) as tmp:
        target = Path(tmp) / ".zshrc"
        with target.open("xb") as f:
            f.write(dst)
            f.flush()
            os.fsync(f.fileno())
        subprocess.run(["/bin/zsh", "-n", str(target)], check=True)
        if profile(rc) != src:
            raise ValueError("Shell profile changed during repair")
        os.replace(target, rc)


if __name__ == "__main__":
    main()
