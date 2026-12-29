"""Test the Mac helper with fake USB, Coder, lsof and sudo commands."""

from pathlib import Path
import tempfile
import subprocess

src = (
    Path(__file__)
    .resolve()
    .parents[1]
    .joinpath("home/connect-ai-dev-02-usb.zsh")
    .read_text()
)
assert len([l for l in src.splitlines() if l.startswith("/usr/bin/sudo ")]) == 2
for test, device, request, ok in [
    ("fresh", "1050:0402", "1050:0402", True),
    ("bus", "4-10", "4-10", True),
    ("other", "0bda:1234", "0bda:1234", True),
    ("deny", "1050:0402", "x", False),
    ("invalid", "1050:0402", "1050:0402", False),
    ("busy", "1050:0402", "1050:0402", False),
    ("absent", "1050:0402", "1050:0402", False),
    ("duplicate", "1050:0402", "1050:0402", False),
    ("invalid-address", "4-0", "4-0", False),
    ("old-command", "44057", "1050:0402", False),
]:
    with tempfile.TemporaryDirectory() as d:
        td = Path(d)

        def make(n, s):
            f = td / n
            f.write_text("#!/bin/sh\nset -eu\n" + s)
            f.chmod(0o700)

        make(
            "coder",
            """case "$3" in
 ssh)
 echo opening >> "$FAKE/trace"
 if test "$TEST" = invalid; then echo 'ai-dev-02 USB operator port 99999'; exit; fi
 echo 'ai-dev-02 USB operator port 35022'
 exec sleep 15 ;;
 port-forward)
 echo "$*" >> "$FAKE/trace"
 exec sleep 15 ;;
 *) exit 91;;
esac""",
        )
        make("usbredirect", 'echo "$*" >> "$FAKE/trace"')
        make("sudo", 'if test "$1" = -v; then exit 0; fi;exec "$@"')
        make(
            "ioreg",
            """if test "$TEST" = absent; then exit 0; fi
if test "$TEST" = other; then
 echo '"idVendor" = 3034'
 echo '"idProduct" = 4660'
else
 echo '"idVendor" = 4176'
 echo '"idProduct" = 1026'
 if test "$TEST" = duplicate; then
 echo '"idVendor" = 4176'
 echo '"idProduct" = 1026'
 fi
fi""",
        )
        make(
            "lsof",
            """case "$*" in *"-a -p"*) echo 42;exit 0;; *) test "$TEST" = busy;; esac""",
        )
        s = src.replace('"$OSTYPE" == darwin*', "test == test")
        for f in (
            "/usr/sbin/ioreg",
            "/usr/sbin/lsof",
            "/usr/bin/sudo",
            "/opt/homebrew/bin/usbredirect",
            "/opt/homebrew/bin/coder",
        ):
            s = s.replace(f, str(td / Path(f).name))
        td.joinpath("helper.zsh").write_text(s)
        r = subprocess.run(
            ["zsh", str(td / "helper.zsh"), device],
            cwd=td,
            env={
                "PATH": "/usr/bin:/bin",
                "TMPDIR": str(td),
                "FAKE": d,
                "TEST": test,
                "CODER_URL": "https://example.test",
                "HIVE_USB_PRIMARY": "owner/ai-dev-01",
                "HIVE_USB_OPERATOR": "infra",
                "HIVE_USB_OPENER": "/home/coder/private/usb-port.py",
            },
            input=request + "\n",
            text=True,
            capture_output=True,
            timeout=8,
        )
        lines = (
            (td / "trace").read_text().splitlines() if (td / "trace").is_file() else []
        )
        assert (r.returncode == 0) == ok, (test, r.returncode, r.stdout, r.stderr)
        assert not any("usbredirect" in s for s in lines)
        if ok:
            assert (
                lines[0] == "opening"
                and "port-forward owner/infra" in lines[1]
                and "127.0.0.1:15918:35022" in lines[1]
                and lines[2] == "--device " + device + " --to 127.0.0.1:15918"
            )
        else:
            assert lines == (["opening"] if test == "invalid" else [])
        assert not any(p.is_dir() for p in td.iterdir())
        print(test, "passed")
