"""Exercise the actual importer against two synthetic, unprivileged homes."""

from pathlib import Path
import tempfile
import os
import zipfile
import types
import hashlib

text = (
    Path(__file__)
    .resolve()
    .parents[1]
    .joinpath("transition/hive-profile-import")
    .read_text()
)


class Identity:
    def __getattr__(self, key):
        if key == "sync":
            return lambda: None
        if key in ["chown", "fchown"]:
            return lambda *args, **kw: None
        return getattr(os, key)


for scenario in [
    "forward",
    "partial",
    "collision",
    "link",
    "badtype",
    "newchat",
    "archived",
]:
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        src = root / "controller"
        dst = root / "coder"
        vault = root / "state/controller-v1"
        for p in (
            src / "Downloads",
            src / ".config/xfce4/panel/launcher-13",
            src / ".config/Thunar",
            dst / ".config",
            vault,
        ):
            p.mkdir(parents=True, exist_ok=True)
        (vault.parent / "guest-home-v1").write_text("w/d")
        for i in range(3):
            (src / f"Downloads/{i}.glb").write_bytes(b"glTF" + str(i).encode())
        for i in range(4):
            with zipfile.ZipFile(src / f"Downloads/{i}.zip", "w") as z:
                z.writestr("folder/a.jpg", b"HELLO")
        (src / ".config/Thunar/uca.xml").write_bytes(b"/home/controller/Downloads")
        (src / ".config/xfce4/panel/launcher-13/app.desktop").write_bytes(
            b"Exec=exo-open --launch FileManager\n"
        )
        (src / ".codex").mkdir()
        (src / ".codex/auth.json").write_bytes(b"not exported")
        (dst / ".codex").mkdir()
        (dst / ".codex/auth.json").write_bytes(b"own profile")
        if scenario in ("partial", "collision"):
            (dst / "Downloads").mkdir()
            (dst / "Downloads/0.glb").write_bytes(
                b"glTF0" if scenario == "partial" else b"other"
            )
        if scenario == "link":
            (dst / "Downloads").symlink_to(root / "state")
        if scenario == "badtype":
            (src / "Downloads/key.pem").write_bytes(b"not exported")
        if scenario == "newchat":
            (src / ".codex/sessions").mkdir()
            (src / ".codex/sessions/new.jsonl").touch()
        if scenario == "archived":
            (src / ".codex/archived_sessions").mkdir()
            (src / ".codex/archived_sessions/old.jsonl").touch()
        m = types.ModuleType("fixture")
        exec(
            compile(
                text.replace("st.st_gid==owner", "st.st_gid==os.getgid()")
                .replace("directory(vault,0)", "directory(vault,uid)")
                .replace("opened(stamp,0)", "opened(stamp,uid)"),
                "profile-import.py",
                "exec",
            ),
            m.__dict__,
        )
        m.src = src
        m.dst = dst
        m.vault = vault
        m.stamp = vault / "profile-import.json"
        m.uid = m.old_uid = os.geteuid()
        m.os = Identity()

        def digest(p):
            return {
                str(f.relative_to(p)): hashlib.sha256(f.read_bytes()).hexdigest()
                for f in p.rglob("*")
                if f.is_file()
            }

        initial = digest(src)
        prior = digest(dst)
        try:
            m.main()
        except (RuntimeError, FileNotFoundError):
            assert (
                scenario in ("collision", "link", "badtype", "newchat", "archived")
                and digest(dst) == prior
                and not m.stamp.exists()
            )
        else:
            assert scenario in ("forward", "partial")
            assert digest(dst / "Downloads") == digest(src / "Downloads")
            assert (
                dst / ".config/Thunar/uca.xml"
            ).read_bytes() == b"/home/coder/Downloads"
            assert not (dst / ".config/autostart").exists()
            assert (dst / ".codex/auth.json").read_bytes() == b"own profile"
            (dst / "Downloads/0.glb").write_bytes(b"user edit")
            m.main()
            assert (dst / "Downloads/0.glb").read_bytes() == b"user edit"
        assert digest(src) == initial
        print(scenario, "passed")
