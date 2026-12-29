"""Run retirement and recovery with a temporary filesystem and stubbed system tools."""

from pathlib import Path
import tempfile
import shutil
import re
import subprocess

src = Path(__file__).resolve().parents[1]
rules = (
    (src / "transition/hive-single-user")
    .read_text()
    .split("<<'USB_RULES'\n")[1]
    .split("USB_RULES")[0]
)
stubs = r"""
stat(){
 case "$2" in
  %d) echo 1;;
  *)case "${@: -1}" in
    */home/controller) if [[ -f "$ROOT/home/controller/asset" ]]; then echo 1100:1100:700; else echo 0:0:0; fi;;
    */controller-v1/home) echo 1100:1100:700;;
    */hive-target/home) echo 1000:1000:700;;
    *) echo 0:0:700;;
  esac;;
 esac
}
id(){ case "$*" in "-nG controller") echo 'controller tss';; *controller) echo 1100;; *coder) echo 1000;; esac; }
getent(){
 case "$*" in
   "passwd controller"|"passwd 1100") grep '^controller:' "$ROOT/etc/passwd";;
   "group controller"|"group 1100") grep '^controller:' "$ROOT/etc/group";;
   *) return 1;;
 esac
}
findmnt(){ case "$*" in *UUID*) echo d;; *OPTIONS*) echo rw;; esac; }
od(){ echo 1; }
mountpoint(){ return 1; }
systemctl(){ if [[ "$1" == 'is-active' ]]; then return 3; fi; echo "$*" >>"$ROOT/systemctl"; }
loginctl(){ echo "$*" >>"$ROOT/logins"; }
udevadm(){ :; }
pgrep(){ [[ -e "$ROOT/busy" ]]; }
sync(){ :; }
systemd-creds(){ if [[ $1 == decrypt ]]; then printf '%048d\n' 0; else return 1; fi; }
useradd(){ cp "$ROOT/var/lib/hive/controller-v1/original/passwd" "$ROOT/etc/passwd"; }
groupadd(){ cp "$ROOT/var/lib/hive/controller-v1/original/group" "$ROOT/etc/group"; }
userdel(){
 [[ $# == 1 && "$1" == controller && -f "$ROOT/var/lib/hive/controller-v1/home/asset" ]] || exit 8
 echo removed >> "$ROOT/removed"
 : > "$ROOT/etc/passwd"
 : > "$ROOT/etc/group"
}
"""


def run(name, ok):
    script = (src / name).read_text()
    script = script.replace("test -c /dev/tpmrm0", "true").replace(
        "install -d -o root -g root -m 0000", "install -d -m 0000"
    )
    script = re.sub(r'(?<=[ ="])/(etc/|var/|srv/|home/)', r"$ROOT/\1", script)
    # Expand the fixture root in the rule checksum command.
    script = re.sub(r"echo '([0-9a-f]{64}  [^']+)'", r'echo "\1"', script)
    out = subprocess.run(
        ["bash", "-s"],
        cwd=root,
        text=True,
        input=stubs + script,
        capture_output=True,
        timeout=10,
        env={"PATH": "/usr/bin:/bin", "ROOT": str(root)},
    )
    if (out.returncode == 0) != ok:
        raise AssertionError((name, case, out.returncode, out.stderr[:140]))


for case in [
    "roundtrip",
    "partial-move",
    "busy",
    "wrong-owner",
    "new-session",
    "no-import",
    "changed-rule",
    "changed-account",
    "reused-account",
]:
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        vault = root / "var/lib/hive/controller-v1"
        ctrl = root / "home/controller"
        home = root / "srv/hive-target/home"
        for rel in [
            "etc/systemd/system",
            "etc/udev/rules.d",
            "var/lib/hive/controller-v1/original",
            "srv/hive-target/home/.local/share/keyrings",
            "srv/hive-target/home/.local/state/hive",
            "home/controller/.local/share/keyrings",
        ]:
            (root / rel).mkdir(parents=True, exist_ok=True)
        for n, s in {
            "etc/hive-owner": "w",
            "etc/hive-home-uuid": "d",
            "var/lib/hive/guest-home-v1": "w/d",
            "var/lib/hive/keyring.cred": "original seal",
            "var/lib/hive/coder-keyring.cred": "new seal",
            "var/lib/hive/controller-v1/enrolled": "ok",
            "var/lib/hive/controller-v1/profile-import.json": "ok",
            "home/controller/asset": "before",
            "home/controller/.local/share/keyrings/login.keyring": "before",
            "srv/hive-target/home/.local/share/keyrings/login.keyring": "after",
            "srv/hive-target/home/.local/state/hive/test.sha256": "after",
            "srv/hive-target/home/work": "current",
        }.items():
            (root / n).write_text(s)
        for n, s in {
            "passwd": "controller:x:1100:1100::/home/controller:/bin/bash",
            "shadow": "controller:!",
            "gshadow": "controller:!::",
            "group": "controller:x:1100:",
            "subuid": "controller:165536:65536",
            "subgid": "controller:165536:65536",
        }.items():
            (root / "etc" / n).write_text(s + "\n")
            (vault / "original" / n).write_text(s + "\n")
        for n in ("hive-desktop.service", "hive-unlock.service"):
            for dest in (root / "etc/systemd/system" / n, vault.parent / (n + ".next")):
                shutil.copyfile(src / "guest" / n, dest)
        (vault / "original/fido.rules").write_text("old rule")
        (root / "etc/udev/rules.d/90-hive-forwarded-usb.rules").write_text(rules)
        if case == "busy":
            (root / "busy").touch()
        if case == "partial-move":
            ctrl.rename(vault / "home")
        if case == "wrong-owner":
            (root / "etc/hive-owner").write_text("other")
        if case == "new-session":
            (ctrl / ".codex/sessions").mkdir(parents=True)
        if case == "no-import":
            (vault / "profile-import.json").write_text("")
        if case == "changed-rule":
            (root / "etc/udev/rules.d/90-hive-forwarded-usb.rules").write_text("custom")
        if case == "changed-account":
            (root / "etc/shadow").write_text("controller:changed")
        if case == "reused-account":
            (vault / "retired").touch()
        happy = case in ("roundtrip", "partial-move")
        run("guest/hive-single-user", happy)
        if happy:
            run("guest/hive-single-user", True)
            assert (root / "removed").read_text() == "removed\n"
            assert (vault / "home/asset").read_text() == "before"
            shutil.copyfile(
                src / "return/hive-desktop.service",
                vault.parent / "hive-desktop.service.next",
            )
            (vault.parent / "hive-unlock.service.next").write_text(
                "[Service]\nUser=controller\n"
            )
            run("return/hive-return", True)
            assert (root / "etc/passwd").read_bytes() == (
                vault / "original/passwd"
            ).read_bytes()
            assert (
                root / "etc/udev/rules.d/90-hive-fido.rules"
            ).read_text() == "old rule"
        else:
            assert not (root / "removed").exists()
        assert (home / "work").read_text() == "current" and (
            ctrl / "asset"
        ).read_text() == "before"
        assert (vault.parent / "keyring.cred").read_text() == "original seal" and (
            vault.parent / "coder-keyring.cred"
        ).read_text() == "new seal"
        print(case, "passed")
