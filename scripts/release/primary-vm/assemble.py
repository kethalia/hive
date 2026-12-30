"""Reproduce the registered guest archives offline. Never run guest hooks here."""

import argparse
import hashlib
import io
import os
from pathlib import Path, PurePosixPath
import tarfile

HERE = Path(__file__).resolve().parent
TOOLS = HERE.parents[2] / "templates/ai-dev-k8s/scripts/tools-ai.sh"
BASE = "b11bd86889e150664b49692efc63e89b278fff8b20353ffd5836d549e7940a6e"
CLONE = "4cf11bfad4adc3ecf45ae4c102927568c6cd510875803ccc4e058cbfad6c3f12"
PRUNE = "vm-worktree-f6752d96"
STAGE = "vm-coder-stage-03e9fc0a"
RETIRE = "vm-coder-de561612"
DESKTOP = "vm-desktop-057b20e2"
RETURN = "vm-desktop-return-10910cfd"
ARCHIVES = {
    PRUNE: "f6752d96cd11042dd5f5298ae8bf6d77bc3be26db228efeda78671f48b2275d9",
    STAGE: "03e9fc0adb2e5ed68870a9ff1b1e1ee7b54bd9dd71f3d29e1dd665f39cc8eda6",
    RETIRE: "de561612d3adbbb01ff3eee53057f6af64e2479117241f133f1c2e89e2cbaddf",
    DESKTOP: "057b20e2fa9f31991b4daeab629c826d9d43ef038ac6d0ef21c39365e6ad519d",
    RETURN: "10910cfd49943c03b8e93e5425556a7a811f3177d5032473378298298bdc675d",
}


def verify(data, expected, label):
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError(f"{label} checksum mismatch")


def replace_once(data, old, new):
    if data.count(old) != 1:
        raise ValueError("Unexpected guest template layout")
    return data.replace(old, new)


def overlay(files, version):
    """Apply the release delta only to the registered cloud-init file set."""
    if version not in ARCHIVES:
        raise ValueError("Unknown desktop release")
    anchor = b'"hive-start-agent", "run-hiveagent.mount"'
    if version == PRUNE:
        # Keep the registered clone release intact, including its exact cleanup policy.
        unit = "hive-worktree-prune.service"
        files["kubevirt/" + unit] = (HERE / "guest" / unit).read_bytes()
        files["kubevirt/hive-worktree"] = files["scripts/worktree-lifecycle.py"]
        home = "kubevirt/hive-home.service"
        files[home] = replace_once(
            files[home],
            b"Wants=network-online.target\n",
            b"Wants=network-online.target hive-worktree-prune.service\n",
        )
        files["kubevirt.tf"] = replace_once(
            files["kubevirt.tf"],
            anchor,
            b'"hive-worktree-prune.service", "hive-worktree", ' + anchor,
        )
        return

    files["scripts/tools-ai.sh"] = TOOLS.read_bytes()
    # Do not replace active desktop units until cloud-final stops the old session.
    units = ["hive-desktop.service", "hive-desktop"]
    if version == RETURN:
        units.append("hive-return")
        promote = "kubevirt/hive-promote"
        enroll = b"/usr/local/libexec/hive-enroll controller"
        files[promote] = replace_once(
            files[promote], enroll, b"/usr/local/libexec/hive-return\n" + enroll
        )
        for name in units:
            files["kubevirt/" + name] = (HERE / "return" / name).read_bytes()
    else:
        units.append("hive-single-user")
        if version == STAGE:
            units.append("hive-profile-import")
        for name in [
            *units,
            "hive-home.service",
            "hive-primary.service",
            "hive-unlock.service",
            "hive-promote",
        ]:
            origin = "guest"
            if version == STAGE and name in ("hive-single-user", "hive-profile-import"):
                origin = "transition"
            if version != DESKTOP and name == "hive-desktop.service":
                origin = "transition"
            files["kubevirt/" + name] = (HERE / origin / name).read_bytes()

    extra = "".join(f'"{name}", ' for name in units).encode()
    tf = replace_once(files["kubevirt.tf"], anchor, extra + anchor)
    files["kubevirt.tf"] = replace_once(
        tf,
        b"path        = can(regex",
        b'path        = contains(["hive-desktop.service", "hive-unlock.service"], n) ? '
        b'"/var/lib/hive/${n}.next" : can(regex',
    )


def assemble(source, version):
    if version == PRUNE:
        verify(source, CLONE, "Private vm-clone-4cf11bfa input")
    else:
        verify(source, BASE, "Private vm-sandbox-04e4437a input")
    files = {}
    modes = {}
    # Do not extract private input or include other files from the operator's directory.
    with tarfile.open(fileobj=io.BytesIO(source), mode="r:") as archive:
        for member in archive:
            if not (member.isdir() or member.isfile()):
                raise ValueError("Unexpected archive member")
            files[member.name] = (
                None if member.isdir() else archive.extractfile(member).read()
            )
            modes[member.name] = member.mode
    overlay(files, version)
    result = io.BytesIO()
    with tarfile.open(fileobj=result, mode="w", format=tarfile.USTAR_FORMAT) as archive:
        for name in sorted(files, key=PurePosixPath):
            item = tarfile.TarInfo(name)
            item.mode = modes.get(name, 0o644 if name.endswith(".service") else 0o755)
            data = files[name]
            if data is None:
                item.type = tarfile.DIRTYPE
                archive.addfile(item)
            else:
                item.size = len(data)
                archive.addfile(item, io.BytesIO(data))
    payload = result.getvalue()
    verify(payload, ARCHIVES[version], version)
    return payload


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("version", choices=ARCHIVES)
    parser.add_argument(
        "source", type=Path, help="Private Coder archive for the selected release base"
    )
    parser.add_argument(
        "output", type=Path, help="New private tar outside the repository"
    )
    args = parser.parse_args()
    if args.output.resolve().is_relative_to(HERE.parents[2]):
        parser.error("Keep the private archive outside the checkout")
    payload = assemble(args.source.read_bytes(), args.version)
    with os.fdopen(
        os.open(args.output, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb"
    ) as out:
        out.write(payload)
    print(f"{ARCHIVES[args.version]}  {args.output}")


if __name__ == "__main__":
    main()
