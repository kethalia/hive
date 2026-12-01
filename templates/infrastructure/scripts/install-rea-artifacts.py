#!/usr/bin/env python3
"""Seed the static REA artifact CLI and its user-scoped MCP connections."""
import fcntl
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import platform
import shlex
import shutil
import subprocess
import tarfile
import tempfile
import urllib.request

NODE = '24.23.0'
REA = '7.0.0'
NODE_ARCHIVES = {
    'x86_64': ('x64', '2fc22187ff0f84142061112bb34fa8e1f5161172f0735b8aa98ba45917fa2369'),
    'aarch64': ('arm64', '2887a787e600588c0bac69748f8544b5627aff1e6957634225e6f59940297d7b'),
}
REA_SHA512 = ('688431e84546f7895817407a091f4b658d12bbeadf85e9258c8804742ac0bc1f'
              'd8c0878bf617896200c35ef2a7ff65c86ee82034b02ce75d89996980a1d18c9e')
SERVER = 'rea-artifacts'
COMMANDS = '''inspect-artifact inspect-apk-signature inspect-deb-package inspect-elf-dependencies
inspect-go-binary inspect-managed-artifact inspect-maven-gradle-metadata inspect-native-exports
inspect-nuget-nupkg inspect-oci-image-layout inspect-rust-binary inspect-vsix-package
inspect-wasm-artifact compare-wasm-interfaces'''.split()


def download(url, destination, algorithm, expected):
    digest = hashlib.new(algorithm)
    with urllib.request.urlopen(url, timeout=30) as response, destination.open('xb') as output:
        while block := response.read(1024 * 1024):
            if output.tell() + len(block) > 96 * 1024 * 1024:
                raise ValueError('release archive exceeds size limit')
            digest.update(block)
            output.write(block)
    if digest.hexdigest() != expected:
        raise ValueError('release archive checksum mismatch')


def unpack_rea(archive, target):
    # The published release bundles every required dependency as regular files.
    # Reading that release directly avoids npm lifecycle scripts and optional downloads.
    with tarfile.open(archive, 'r|gz') as package:
        for member in package:
            path = PurePosixPath(member.name)
            if path.parts[:1] != ('package',) or '..' in path.parts or path.is_absolute():
                raise ValueError('unsafe package entry')
            if member.isdir():
                continue
            if not member.isfile() or len(path.parts) < 2:
                raise ValueError('unexpected package entry type')
            dest = target.joinpath(*path.parts[1:])
            dest.parent.mkdir(parents=True, exist_ok=True)
            with package.extractfile(member) as source, dest.open('xb') as output:
                shutil.copyfileobj(source, output)
            if member.mode & 0o111:
                dest.chmod(0o700)


def cli_script(node, entry):
    return f'''#!/bin/sh
case "${{1:-}}" in
  --version|{'|'.join(COMMANDS)}) ;;
  ''|--help|-h) printf '%s\\n' 'Usage: rea <command> <path> [options]' {' '.join(COMMANDS)}; exit 0 ;;
  *) printf '%s\\n' 'Run rea --help for the available artifact inspections.' >&2; exit 2 ;;
esac
exec {shlex.quote(str(node))} {shlex.quote(str(entry))} "$@"
'''


def runtime(home):
    release = home / f'.local/share/hive/rea/{REA}-node-{NODE}'
    node = release / 'bin/node'
    relative_entry = Path('node_modules/rea-agents/scripts/rea.mjs')
    entry = release / relative_entry
    if os.path.lexists(release):
        if release.is_symlink() or not (release / '.hive-static-release').is_file():
            raise ValueError('preserving existing REA distribution at ' + str(release))
        if not (node.is_file() and entry.is_file() and (release / 'rea').is_file()):
            raise ValueError('preserving altered REA distribution at ' + str(release))
        return release, node, entry
    arch, checksum = NODE_ARCHIVES[platform.machine()]
    release.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=release.parent, prefix='.bootstrap-') as tmp:
        work = Path(tmp)
        staged = work / 'release'
        (staged / 'bin').mkdir(parents=True)
        basename = f'node-v{NODE}-linux-{arch}'
        download(f'https://nodejs.org/dist/v{NODE}/{basename}.tar.xz', work / 'node.xz', 'sha256', checksum)
        with tarfile.open(work / 'node.xz', 'r|xz') as archive:
            for member in archive:
                if member.name == f'{basename}/bin/node' and member.isfile():
                    with archive.extractfile(member) as src, (staged / 'bin/node').open('xb') as out:
                        shutil.copyfileobj(src, out)
                    break
        (staged / 'bin/node').chmod(0o700)
        download(f'https://registry.npmjs.org/rea-agents/-/rea-agents-{REA}.tgz',
                 work / 'rea.tgz', 'sha512', REA_SHA512)
        unpack_rea(work / 'rea.tgz', staged / 'node_modules/rea-agents')
        result = subprocess.run([staged / 'bin/node', staged / relative_entry, '--version'], cwd=work,
                                capture_output=True, check=True, text=True, timeout=20)
        if result.stdout.strip() != REA:
            raise ValueError('unexpected REA version')
        (staged / 'rea').write_text(cli_script(node, entry))
        (staged / 'rea').chmod(0o700)
        (staged / '.hive-static-release').write_text(REA_SHA512 + '\n')
        staged.rename(release)
    return release, node, entry


def configure(client, home, node, entry):
    environment = {'REA_MCP_TOOL_FAMILIES': 'artifact'}
    if client == 'codex':
        Path(os.environ.get('CODEX_HOME', home / '.codex')).mkdir(mode=0o700, parents=True, exist_ok=True)
        listing = subprocess.run(['codex', 'mcp', 'list', '--json'], cwd=home, capture_output=True,
                                 check=True, timeout=30, text=True)
        if any(server['name'] == SERVER for server in json.loads(listing.stdout)):
            return
        command = ['codex', 'mcp', 'add', SERVER, '--env', 'REA_MCP_TOOL_FAMILIES=artifact',
                   '--', str(node), str(entry), 'mcp']
    else:
        spec = {'type': 'stdio', 'command': str(node), 'args': [str(entry), 'mcp'], 'env': environment}
        command = ['claude', 'mcp', 'add-json', '--scope', 'user', SERVER, json.dumps(spec)]
    # Capture client output because inventory/configuration diagnostics may include other servers.
    result = subprocess.run(command, cwd=home, capture_output=True, text=True, timeout=30)
    if result.returncode:
        if client == 'claude' and f'MCP server {SERVER} already exists in user config' in (result.stderr + result.stdout):
            return
        raise ValueError(f'{client} registration failed (status {result.returncode})')


def install(home):
    state = home / '.local/state/hive/rea-artifacts'
    state.mkdir(parents=True, mode=0o700, exist_ok=True)
    with (state / 'install.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        components = [name for name in ('cli', 'codex', 'claude') if not (state / name).is_file()]
        if not components:
            return
        release, node, entry = runtime(home)
        failed = []
        for name in components:
            try:
                if name == 'cli':
                    link = home / '.local/bin/rea'
                    link.parent.mkdir(parents=True, exist_ok=True)
                    try:
                        link.symlink_to(release / 'rea')
                    except FileExistsError:
                        pass  # The owner's existing command takes precedence.
                else:
                    configure(name, home, node, entry)
                (state / name).touch(mode=0o600)
            except (OSError, ValueError, subprocess.SubprocessError):
                failed.append(name)
        if failed:
            raise RuntimeError('retry required for ' + ', '.join(failed))


if __name__ == '__main__':
    os.umask(0o077)
    try:
        install(Path.home())
    except (OSError, ValueError, KeyError, RuntimeError, tarfile.TarError, subprocess.SubprocessError) as error:
        print(f'REA artifact setup deferred: {error}')
        raise SystemExit(1)
