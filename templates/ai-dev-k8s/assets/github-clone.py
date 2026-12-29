#!/usr/bin/python3 -I
# Hive managed GitHub clone tool
"""Clone one GitHub repository on a primary Hive workspace through Codex stdio."""

import ctypes
import errno
import json
import os
from pathlib import Path
import re
import shlex
import stat
import subprocess
import sys
import tempfile

HOME = Path.home()
ROOT = HOME / "projects"
RUNTIME = Path("/run/user") / str(os.getuid())
STATE = HOME / ".local/state/hive/github-clone"
AUTH = STATE / "auth"
GH = str(HOME / ".local/bin/gh")
CREDENTIAL = str(HOME / ".local/bin/coder-github-credential")
GIT = "/usr/bin/git"
NAME = "clone_github_repository"
NOTE = (
    "Clone a GitHub repository into ~/projects/OWNER/REPO. "
    "For a user-requested public or private clone, pass repository as OWNER/REPO, "
    "for example octocat/Hello-World. Returns the local path if already cloned. "
    "Never updates an existing checkout. No credentials or destination arguments."
)
TOOL = {
    "name": NAME,
    "title": "Clone GitHub repository",
    "description": NOTE,
    "inputSchema": {
        "type": "object",
        "additionalProperties": False,
        "required": ["repository"],
        "properties": {
            "repository": {"type": "string", "description": "GitHub OWNER/REPO"}
        },
    },
    "annotations": {
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
}


class Refuse(Exception):
    pass


def verified_dir(path):
    info = path.lstat()
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_mode & 0o022
        or path.resolve() != path
    ):
        raise Refuse("Unsafe directory. Check ownership and symlinks in ~/projects.")


def parse(value):
    if not isinstance(value, str) or not re.fullmatch(
        r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_.-]{1,100}", value
    ):
        raise Refuse("Use OWNER/REPO without a URL, flags or other path components.")
    owner, name = value.split("/")
    if (
        owner.endswith("-")
        or "--" in owner
        or name.startswith("-")
        or not name.strip(".")
        or name.lower().endswith(".git")
    ):
        raise Refuse("Use the exact GitHub path without a .git suffix.")
    return owner, name


def run(argv, timeout=30):
    # Reuse the workspace's GitHub helpers. Do not inherit owner sessions, git
    # overrides, local templates or executable filters from a project.
    env = dict(
        HOME=str(HOME),
        PATH="/usr/bin:/bin",
        LANG="C.UTF-8",
        GH_PROMPT_DISABLED="1",
        GH_NO_UPDATE_NOTIFIER="1",
        GIT_CONFIG_GLOBAL="/dev/null",
        GIT_CONFIG_NOSYSTEM="1",
        GIT_TERMINAL_PROMPT="0",
        GIT_ALLOW_PROTOCOL="https",
    )
    if argv[0] == GH or "clone" in argv:
        runtime = str(RUNTIME)
        env["XDG_RUNTIME_DIR"] = runtime
        env["DBUS_SESSION_BUS_ADDRESS"] = os.getenv(
            "DBUS_SESSION_BUS_ADDRESS", "unix:path=" + runtime + "/bus"
        )
        if (AUTH / "hosts.yml").is_file():
            env["GH_CONFIG_DIR"] = str(AUTH)
        else:
            # The software agent has a Coder CLI on its own PATH. The
            # independent desktop may have only a native gh login.
            env["PATH"] = os.environ.get("PATH", env["PATH"])
            for name in (
                "CODER_AGENT_URL",
                "CODER_AGENT_TOKEN",
                "CODER_AGENT_TOKEN_FILE",
            ):
                if name in os.environ:
                    env[name] = os.environ[name]
    return subprocess.run(
        argv,
        cwd="/",
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=timeout,
    )


def match(parent, name):
    hits = [p for p in parent.iterdir() if p.name.casefold() == name.casefold()]
    if len(hits) > 1:
        raise Refuse("Case conflict. Resolve the existing paths manually.")
    if hits:
        verified_dir(hits[0])
        return hits[0]
    return None


def existing(path, repo):
    # Only read the literal origin. Do not execute anything from this checkout.
    error = Refuse(
        "Destination already exists and is not a matching checkout. Nothing changed."
    )
    git = path / ".git"
    config = git / "config"
    if (
        git.is_symlink()
        or not git.is_dir()
        or config.is_symlink()
        or not config.is_file()
    ):
        raise error
    r = run(
        [
            GIT,
            "config",
            "--no-includes",
            "--file",
            str(config),
            "--get-all",
            "remote.origin.url",
        ]
    )
    allowed = ("https://github.com/", "git@github.com:", "ssh://git@github.com/")
    if r.returncode or r.stdout.decode(errors="replace").strip().lower().removesuffix(
        ".git"
    ) not in [p + repo.lower() for p in allowed]:
        raise error
    if not (git / "HEAD").is_file():
        raise error
    return "Already cloned at " + str(path) + ". Left untouched."


def publish(src, dest):
    # Linux RENAME_NOREPLACE cannot displace even an empty directory.
    ret = ctypes.CDLL(None, use_errno=True).renameat2(
        -100, os.fsencode(src), -100, os.fsencode(dest), 1
    )
    if ret != 0:
        if ctypes.get_errno() == errno.EEXIST:
            raise Refuse("Another checkout appeared. Nothing was replaced.")
        raise Refuse("Could not publish the new checkout safely.")


def clone(repo):
    owner, name = parse(repo)
    verified_dir(ROOT)
    parent = match(ROOT, owner)
    if parent:
        dest = match(parent, name)
        if dest:
            return existing(dest, repo)
    result = run(
        [GH, "api", "--hostname", "github.com", "repos/" + repo, "--jq", ".full_name"]
    )
    if result.returncode:
        raise Refuse(
            "Check the repository name and GitHub access. If the desktop has no login, run hive-github-clone --login in its terminal."
        )
    canonical = result.stdout.decode().strip()
    if canonical.lower() != repo.lower():
        raise Refuse(
            "GitHub reports a different repository path. Confirm its current OWNER/REPO."
        )
    canonical_owner, name = parse(canonical)
    if not parent:
        parent = ROOT / canonical_owner
        parent.mkdir(mode=0o700, exist_ok=True)
    verified_dir(parent)
    dst = parent / name
    url = "https://github.com/" + canonical + ".git"
    with tempfile.TemporaryDirectory(prefix=".hive-clone-", dir=parent) as tmp:
        stage = Path(tmp) / "checkout"
        result = run(
            [
                GIT,
                "-c",
                "credential.helper=",
                "-c",
                "credential.https://github.com.helper=!" + shlex.quote(CREDENTIAL),
                "-c",
                "core.hooksPath=/dev/null",
                "-c",
                "http.followRedirects=false",
                "-c",
                "transfer.fsckObjects=true",
                "clone",
                "--quiet",
                "--no-recurse-submodules",
                "--template=",
                "--",
                url,
                str(stage),
            ],
            timeout=270,
        )
        if result.returncode:
            raise Refuse(
                "GitHub clone failed. Check access, disk space and the network. No checkout published."
            )
        existing(stage, canonical)
        verified_dir(parent)
        publish(stage, dst)
    return "Cloned " + canonical + " to " + str(dst)


def request(method, params):
    if method == "initialize":
        v = params.get("protocolVersion")
        if v not in ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"):
            v = "2025-06-18"
        return {
            "protocolVersion": v,
            "serverInfo": {"name": "hive_github_clone", "version": "1.0.0"},
            "capabilities": {"tools": {}},
            "instructions": "Use clone_github_repository for GitHub clones.",
        }
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": [TOOL]}
    if method == "tools/call":
        args = params.get("arguments")
        failed = True
        try:
            if (
                params.get("name") != NAME
                or not isinstance(args, dict)
                or set(args) != {"repository"}
            ):
                raise Refuse(
                    "Only clone_github_repository with one repository argument is supported."
                )
            text = clone(args["repository"])
            failed = False
        except Refuse as exc:
            text = str(exc)
        except subprocess.TimeoutExpired:
            text = "GitHub timed out. Check for an existing checkout before retrying."
        except (OSError, UnicodeError):
            text = "Cannot open or create the managed checkout. Check permissions, name and available space."
        return {"isError": failed, "content": [{"type": "text", "text": text}]}
    return None


def login():
    """Only keep profile metadata after gh confirms secure keyring storage."""
    target = AUTH
    gh = str(HOME / ".local/libexec/gh")
    if target.exists():
        raise SystemExit(
            "Clone login already configured. This setup will not overwrite it."
        )
    env = {
        k: os.environ[k]
        for k in (
            "DISPLAY",
            "XAUTHORITY",
            "DBUS_SESSION_BUS_ADDRESS",
            "XDG_RUNTIME_DIR",
            "XDG_CURRENT_DESKTOP",
            "LANG",
            "TERM",
        )
        if k in os.environ
    }
    env.update(
        HOME=str(HOME),
        USER="coder",
        PATH="/usr/bin:/bin",
        GIT_CONFIG_NOSYSTEM="1",
        GH_NO_UPDATE_NOTIFIER="1",
        GH_NO_EXTENSION_UPDATE_NOTIFIER="1",
        GH_PROMPT_DISABLED="1",
        GH_BROWSER="/usr/bin/xdg-open",
    )
    runtime = RUNTIME
    if not runtime.is_dir() or not os.getenv("DISPLAY"):
        raise SystemExit("Run --login in the desktop terminal with a running keyring.")
    with tempfile.TemporaryDirectory(dir=runtime, prefix="hive-clone-login-") as tmp:
        env.update(GH_CONFIG_DIR=tmp, GIT_CONFIG_GLOBAL=tmp + "/gitconfig")
        print("Sign in to GitHub for Codex repository cloning.", flush=True)
        print(
            "Keep the device code in this window. Use it at github.com/login/device.",
            flush=True,
        )
        ok = subprocess.run(
            [
                gh,
                "auth",
                "login",
                "--hostname",
                "github.com",
                "--git-protocol",
                "https",
                "--web",
                "--skip-ssh-key",
            ],
            env=env,
        )
        if ok.returncode:
            raise SystemExit("GitHub login was not completed.")
        hosts = Path(tmp) / "hosts.yml"
        if (
            not hosts.is_file()
            or hosts.is_symlink()
            or re.search(rb"(?mi)^\s*(oauth_token|token|password):", hosts.read_bytes())
        ):
            raise SystemExit("No secure keyring login. No login profile installed.")
        check = subprocess.run(
            [gh, "auth", "status", "--active", "--hostname", "github.com"],
            env=env,
            capture_output=True,
        )
        if check.returncode or b"keyring" not in (check.stdout + check.stderr).lower():
            raise SystemExit("Cannot verify keyring storage. No profile installed.")
        target.mkdir(mode=0o700, parents=True)
        with (target / "hosts.yml").open("xb") as f:
            f.write(hosts.read_bytes())
        print(
            "GitHub sign-in is ready for clone_github_repository. You can close this terminal."
        )


def main():
    os.umask(0o077)
    if sys.argv[1:] == ["--login"]:
        return login()
    if sys.argv[1:]:
        raise SystemExit("Usage: hive-github-clone [--login]")
    for line in sys.stdin.buffer:
        rid = None
        try:
            obj = json.loads(line)
            if "id" not in obj:
                continue
            rid = obj["id"]
            result = request(obj["method"], obj.get("params", {}))
            response = (
                {"result": result}
                if result is not None
                else {"error": {"code": -32601, "message": "Method not found"}}
            )
        except (KeyError, ValueError, TypeError, AttributeError):
            response = {"error": {"code": -32600, "message": "Invalid request"}}
        print(json.dumps({"jsonrpc": "2.0", "id": rid, **response}), flush=True)


if __name__ == "__main__":
    main()
