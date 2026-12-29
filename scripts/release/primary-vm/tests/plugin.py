"""Stub the marketplace to test a VM outage and normal pod discovery."""

from pathlib import Path
import tempfile
import subprocess
from assemble import TOOLS as p

s = p.read_text()
a = s.index("install_official_github_plugin()")
b = s.index("# Ensure PATH includes tool directories", a)
fn = s[a:b]
ref = fn.split('local plugins_ref="', 1)[1].split('"', 1)[0]
stub = r"""
set -eu
command_exists() { return 0; }
checkout_pinned_repo() { :; }
codex() {
 case "$*" in
   "plugin marketplace list --json") echo '{"marketplaces":[{"name":"hive-openai-official"}]}';;
   "plugin marketplace upgrade hive-openai-official --json") :;;
   "plugin list --json") echo pod >> "$HOME/evidence";echo '{"installed":[{"pluginId":"github@hive-openai-official","installed":true}]}';;
   "plugin list --marketplace hive-openai-official --json") echo scoped >> "$HOME/evidence"; if [[ "$MODE" == timeout ]]; then return 124; fi; echo '{"installed":[{"pluginId":"github@hive-openai-official","installed":true}]}';;
   *) echo 'unexpected action' >> "$HOME/evidence"; return 1;;
 esac
}
timeout() { [[ "$1 $2 $3" == "-k 5s 30s" ]] && shift 3; "$@"; }
GREEN='' YELLOW='' RESET=''
"""
for mode in ("pod", "vm", "timeout"):
    with tempfile.TemporaryDirectory() as td:
        home = Path(td)
        if mode != "pod":
            (home / "owner").touch()
            (home / "uuid").touch()
        market = home / ".local/share/hive/codex-marketplaces/openai-official"
        market.mkdir(parents=True)
        (market / ".hive-github-plugin-ref").write_text(ref + "\n")
        shell = (
            stub
            + fn.replace("/etc/hive-owner", td + "/owner").replace(
                "/etc/hive-home-uuid", td + "/uuid"
            )
            + "\ninstall_official_github_plugin\n"
        )
        r = subprocess.run(
            ["bash", "-s"],
            input=shell,
            text=True,
            env={"HOME": td, "PATH": "/usr/bin:/bin", "MODE": mode},
            capture_output=True,
            check=True,
            timeout=10,
        )
        assert (home / "evidence").read_text().splitlines() == [
            "pod" if mode == "pod" else "scoped"
        ]
        assert ("Keeping the current install" in r.stdout) == (mode == "timeout")
        print(mode, "passed")
