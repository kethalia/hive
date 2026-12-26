#!/usr/bin/env python3
"""Install or refresh the skill collections selected by this workspace's owner."""
import argparse
from datetime import datetime, timezone
import fcntl
import gzip
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request


# Keep the set of imported skills reviewed even as their upstream content changes.
EMIL = '''animate animate-expo animation-performance animation-vocabulary apple-design ask-emil
ask-sonner break-ui choreograph emil-design-eng find-animation-opportunities gestures
improve-animations learn-taste mobile-native pick-ui-library prototype remove-animations
review-animations write-swift'''.split()
PRINCIPLES = '''attack-the-premise boundary-discipline build-the-lever encode-lessons-in-structure
exhaust-the-design-space experience-first explain-the-number fix-root-causes foundational-thinking
guard-the-context-window laziness-protocol make-operations-idempotent migrate-callers-then-delete-legacy-apis
minimize-reader-load model-the-domain never-block-on-the-human outcome-oriented-execution prove-it-works
redesign-from-first-principles separate-before-serializing-shared-state sequence-verifiable-units
subtract-before-you-add test-behavior-not-implementation type-system-discipline'''.split()
PSTACK = ['principle-' + name for name in PRINCIPLES] + '''benchmark-checklist blast-radius bro correct
in-your-own-words ketchup ketchup-video maintain-formal-verification-skill reframe sharpen
tdd teach technical-writing typescript-best-practices unslop why'''.split()
# Only these publisher-manual skills have been reviewed for use within an existing task.
AUTOMATIC = {
    'emil': {'review-animations', 'pick-ui-library'},
    'pstack': {
        'benchmark-checklist', 'blast-radius', 'bro', 'ketchup', 'tdd', 'technical-writing',
        'typescript-best-practices', 'unslop', 'why',
        *('principle-' + n for n in (
            'attack-the-premise', 'boundary-discipline', 'explain-the-number', 'fix-root-causes',
            'foundational-thinking', 'laziness-protocol', 'make-operations-idempotent',
            'minimize-reader-load', 'model-the-domain', 'prove-it-works',
            'separate-before-serializing-shared-state', 'sequence-verifiable-units',
            'test-behavior-not-implementation', 'type-system-discipline')),
    },
}
# GitHub repository, revision, skill parent, upstream notice, reviewed directories.
# Game skills keep their upstream names and stay at the reviewed revision on refresh.
GAME_COLLECTIONS = {
    'scenario-blender': (
        'scenario-labs/skills', '208936255772598e9e64f83a5f6873ea882c474f',
        'skills/dcc/blender', 'LICENSE', [
            'scenario-blender-animation', 'scenario-blender-blockout', 'scenario-blender-expert',
            'scenario-blender-export', 'scenario-blender-geometry-nodes', 'scenario-blender-hard-surface',
            'scenario-blender-lighting-rendering', 'scenario-blender-retopology', 'scenario-blender-rigging',
            'scenario-blender-sculpting', 'scenario-blender-texturing-shading', 'scenario-blender-uv-baking',
        ]),
    'el4cteo-blender': (
        'EL4CTEO/blender-skills', '04fbfe6f4e93a9c9df623144e4ba64e43645a58b',
        'skills', 'LICENSE', [
            'blender-core', 'blender-clothing', 'blender-asset-qa', 'blender-game-optimization',
            'blender-environment-kits', 'blender-stylized-npr',
        ]),
    'buckley-unreal': (
        'kevinpbuckley/unreal-engine-skills', 'acb94992f1a16f0888628fb54791d84663805ea9',
        'skills/core', 'README.md', [
            'ue-landscape-and-foliage', 'ue-levels-and-world-partition', 'ue-profiling-and-optimization',
            'ue-nanite-and-rendering', 'ue-lighting-and-lumen', 'ue-materials-and-shaders',
            'ue-importing-content', 'ue-character-and-movement', 'ue-enhanced-input', 'ue-umg-and-slate',
            'ue-audio-and-metasounds', 'ue-control-rig-and-ik', 'ue-animation-system',
            'ue-asset-management', 'ue-meshes-static-and-skeletal',
        ]),
    'epic-unreal': (
        'EpicGames/unreal-engine-skills-for-claude-code-plugin', '0e27bde2b55c5d3f6948532f4296aaa3654d8f4b',
        'skills', 'LICENSE', ['unreal-mcp']),
    'quodsoler-unreal': (
        'quodsoler/unreal-engine-skills', 'f3742d7b688690810df369802b90430324e380b9',
        'skills', 'LICENSE', ['ue-procedural-generation']),
}
COLLECTIONS = {
    'emil': ('emilkowalski/skills', 'cdc447ac47ade70daa931b5134a56f9ba0b26e95',
             'skills', 'LICENSE', EMIL),
    'pstack': ('cursor/plugins', '43fc4fd50d73f4f32cca95cf8563a4c7b24b80c9',
               'pstack/skills', 'pstack/LICENSE', PSTACK),
    'stageshow': ('benjitaylor/skills', '299140fafd08df55a9c234e610c3f64af3f45531',
                  '', 'stageshow/LICENSE', ['stageshow']),
    **GAME_COLLECTIONS,
}
REVISION = r'[0-9a-f]{40}'
SNAPSHOT = REVISION + r'-[0-9a-f]{64}'
RETENTION_SECONDS = 30 * 24 * 60 * 60
MAX_ARCHIVE = 32 * 1024 * 1024
MAX_EXPANDED = 96 * 1024 * 1024


def fetch(url, limit):
    request = urllib.request.Request(url, headers={'User-Agent': 'Hive-shared-skills'})
    with urllib.request.urlopen(request, timeout=30) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError('upstream response exceeds size limit')
    return data


def prepare_manifest(skill, collection):
    manifest = skill / 'SKILL.md'
    text = manifest.read_text()
    front, marker, body = text.removeprefix('---\n').partition('\n---\n')
    if not text.startswith('---\n') or not marker:
        raise ValueError(f'{skill.name}: invalid skill frontmatter')
    name = f'name: {skill.name}'
    if [line for line in front.splitlines() if line.startswith('name:')] != [name]:
        raise ValueError(f'{skill.name}: unexpected upstream skill name')
    if collection in GAME_COLLECTIONS:
        return  # Keep the reviewed manifest and client metadata byte-for-byte.
    # Keep upstream sibling paths intact when qualifying the client-facing name.
    if collection != 'stageshow' and not skill.name.startswith(collection + '-'):
        front = re.sub(r'^' + re.escape(name) + '$', f'name: {collection}-{skill.name}', front, flags=re.MULTILINE)
    if 'disable-model-invocation: true' in front.splitlines():
        policy = skill / 'agents/openai.yaml'
        if policy.exists():
            raise ValueError(f'{skill.name}: upstream Codex policy needs review')
        if skill.name in AUTOMATIC.get(collection, ()):
            front = re.sub(r'^disable-model-invocation: true$', 'disable-model-invocation: false', front, flags=re.MULTILINE)
        else:
            policy.parent.mkdir(exist_ok=True)
            policy.write_text('policy:\n  allow_implicit_invocation: false\n')
    manifest.write_text('---\n' + front + marker + body)


def stage(name, revision, dest):
    repo, pinned, parent, notice_file, skills = COLLECTIONS[name]
    # Scenario's pinned source archive includes about 42 MiB of compressed data.
    limit = 48 * 1024 * 1024 if name == 'scenario-blender' and revision == pinned else MAX_ARCHIVE
    data = fetch(f'https://codeload.github.com/{repo}/tar.gz/{revision}', limit)
    # Bound decompression even for archive entries outside our selected directories.
    with gzip.GzipFile(fileobj=io.BytesIO(data)) as compressed:
        expanded = compressed.read(MAX_EXPANDED + 1)
    if len(expanded) > MAX_EXPANDED:
        raise ValueError('upstream archive exceeds expanded size limit')
    prefix = f'{repo.rsplit("/", 1)[1]}-{revision}/'
    skill_parent = PurePosixPath(parent)
    notice = PurePosixPath(notice_file)
    installed_notice = (notice.relative_to(skill_parent) if notice.is_relative_to(skill_parent)
                        else PurePosixPath(notice.name))
    with tarfile.open(fileobj=io.BytesIO(expanded), mode='r:') as archive:
        for entry in archive:
            if entry.isdir() or not entry.name.startswith(prefix):
                continue
            path = PurePosixPath(entry.name[len(prefix):])
            if path.is_absolute() or '..' in path.parts:
                raise ValueError('unsafe archive path')
            if path == notice:
                relative = installed_notice
            elif path.is_relative_to(skill_parent):
                relative = path.relative_to(skill_parent)
                if len(relative.parts) < 2 or relative.parts[0] not in skills:
                    continue
            else:
                continue
            if not entry.isfile() or (relative.name == 'SKILL.md' and len(relative.parts) != 2):
                raise ValueError('unexpected entry in selected skill')
            target = dest / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.extractfile(entry) as source, target.open('xb') as output:
                output.write(source.read())
            target.chmod(0o700 if entry.mode & 0o111 else 0o600)
    for skill in skills:
        if not (dest / skill / 'SKILL.md').is_file():
            raise ValueError(f'{skill}: upstream skill missing')
        prepare_manifest(dest / skill, name)
    if not (dest / installed_notice).is_file():
        raise ValueError(f'upstream {notice_file} missing')


def digest(root):
    result = hashlib.sha256()
    if root.is_symlink() or not root.is_dir():
        raise ValueError('snapshot directory changed')
    for path in sorted(root.rglob('*')):
        mode = path.lstat().st_mode
        result.update(str(path.relative_to(root)).encode() + b'\0' + str(mode).encode() + b'\0')
        if stat.S_ISREG(mode):
            with path.open('rb') as current_file:
                result.update(hashlib.file_digest(current_file, 'sha256').digest())
        elif not stat.S_ISDIR(mode):
            raise ValueError('unexpected snapshot file type')
    return result.hexdigest()


def current_snapshot(directory):
    current = directory / 'current'
    if not os.path.lexists(current):
        return None
    if not current.is_symlink():
        raise ValueError('preserved unmanaged current destination')
    target = os.readlink(current)
    if not re.fullmatch(SNAPSHOT, target):
        raise ValueError('preserved unmanaged current link')
    if digest(directory / target) != target.split('-')[1]:
        raise ValueError('preserved edited snapshot')
    return target


def atomic_text(path, value):
    with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, delete=False) as output:
        output.write(value + '\n')
    Path(output.name).replace(path)


def prune_retired(directory, retired):
    # Only snapshots recorded at a verified rotation are eligible for removal.
    ledger = directory / 'retired.json'
    if retired is None and not os.path.lexists(ledger):
        return
    history = {'previous': None, 'times': {}}
    if os.path.lexists(ledger):
        if ledger.is_symlink() or not ledger.is_file():
            raise ValueError('unrecognized snapshot history')
        history = json.loads(ledger.read_text())
    if not isinstance(history, dict) or not isinstance(history.get('times'), dict):
        raise ValueError('invalid snapshot history')
    times = history['times']
    if not all(re.fullmatch(SNAPSHOT, name) and type(stamp) is int for name, stamp in times.items()):
        raise ValueError('invalid snapshot history entry')
    previous = history.get('previous')
    if 'previous' not in history or (previous is not None and (not isinstance(previous, str) or previous not in times)):
        raise ValueError('invalid previous snapshot')
    now = int(time.time())
    active = (directory / 'current').readlink().name
    changed = retired is not None
    if retired is not None:
        times.pop(active, None)  # Reactivated by an upstream revision rollback.
        times[retired] = now
        history['previous'] = retired
    for name, stamp in list(times.items()):
        if name in (active, history['previous']) or now - stamp < RETENTION_SECONDS:
            continue
        path = directory / name
        if path.is_dir() and not path.is_symlink():
            try:
                checksum = digest(path)
            except ValueError:
                checksum = None  # An edited tree can contain a symlink or special file.
            if checksum == name.split('-')[1]:
                shutil.rmtree(path)
        # Relinquish a missing, replaced, or edited snapshot and leave its contents alone.
        del times[name]
        changed = True
    if changed:
        atomic_text(ledger, json.dumps(history))


def publish(name, directory, install):
    previous = current_snapshot(directory)
    repo, pinned, *_ = COLLECTIONS[name]
    if previous is None or name in GAME_COLLECTIONS:
        revision = pinned
    elif install:
        revision = previous.split('-')[0]
    else:
        revision = json.loads(fetch(f'https://api.github.com/repos/{repo}/commits/main', 1024 * 1024))['sha']
    if not isinstance(revision, str) or not re.fullmatch(REVISION, revision):
        raise ValueError('invalid upstream revision')
    if previous and previous.startswith(revision + '-'):
        # A reviewed exception or newly selected guide can change at the same upstream revision.
        selected = COLLECTIONS[name][-1]
        automatic = AUTOMATIC.get(name, set()).intersection(selected)
        root = directory / previous
        if (all((root / skill / 'SKILL.md').is_file() for skill in selected)
                and not any('disable-model-invocation: true' in
                            (root / skill / 'SKILL.md').read_text().split('\n---\n', 1)[0].splitlines()
                            for skill in automatic)):
            return revision, None
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        source = Path(tmp) / 'source'
        source.mkdir()
        stage(name, revision, source)
        checksum = digest(source)
        snapshot = directory / f'{revision}-{checksum}'
        if not os.path.lexists(snapshot):
            source.rename(snapshot)
        elif digest(snapshot) != checksum:
            raise ValueError('preserved edited staged snapshot')
        if current_snapshot(directory) != previous:
            raise ValueError('preserved concurrent change')
        link = Path(tmp) / 'current'
        link.symlink_to(snapshot.name)
        link.replace(directory / 'current')
    return revision, previous


def expose(name, directory, home):
    codex = Path(os.environ.get('CODEX_HOME', home / '.codex'))
    claude = Path(os.environ.get('CLAUDE_CONFIG_DIR', home / '.claude'))
    target = directory / 'current'
    if name == 'stageshow' or name in GAME_COLLECTIONS:
        selected = (name,) if name == 'stageshow' else COLLECTIONS[name][-1]
        links = [(client / 'skills' / skill, target / skill)
                 for client in (codex, claude) for skill in selected]
    else:
        links = [(codex / 'skills' / name, target)]
    for skill in sorted(AUTOMATIC.get(name, ())):
        if (target / skill / 'SKILL.md').is_file():
            links.append((claude / 'skills' / f'{name}-{skill}', target / skill))
    collisions = []
    for link, target in links:
        link.parent.mkdir(parents=True, exist_ok=True)
        try:
            link.symlink_to(target, target_is_directory=True)
        except FileExistsError:
            if not link.is_symlink() or link.readlink() != target:
                collisions.append(str(link))
    if collisions:
        raise ValueError('preserved unmanaged skill destination: ' + ', '.join(collisions))


def skill_options(client):
    """Ask the installed client for enabled options in the current repository."""
    if client == 'claude':
        request = {'type': 'control_request', 'request_id': 'skills', 'request': {'subtype': 'initialize'}}
        result = subprocess.run(
            ['claude', '-p', '--input-format', 'stream-json', '--output-format', 'stream-json',
             '--verbose', '--no-session-persistence', '--strict-mcp-config',
             '--settings', '{"disableAllHooks":true}'],
            input=json.dumps(request) + '\n', capture_output=True, text=True, timeout=20, check=True)
        for line in result.stdout.splitlines():
            reply = json.loads(line)
            if reply.get('type') == 'control_response' and reply.get('response', {}).get('request_id') == 'skills':
                return reply['response']['response']['commands']
    else:
        with subprocess.Popen(['timeout', '20s', 'codex', 'app-server'], text=True, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
            try:
                for seq, (method, params) in enumerate([
                    ('initialize', {'clientInfo': {'name': 'hive-skill-options', 'version': '1'}}),
                    ('skills/list', {'cwds': [os.getcwd()]}),
                ]):
                    proc.stdin.write(json.dumps({'id': seq, 'method': method, 'params': params}) + '\n')
                    proc.stdin.flush()
                    for line in proc.stdout:
                        reply = json.loads(line)
                        if reply.get('id') == seq:
                            response = reply['result']
                            break
                    else:
                        raise ValueError('Codex skill discovery ended before a response')
                return [skill for group in response['data'] for skill in group['skills'] if skill['enabled']]
            finally:
                proc.terminate()
    raise ValueError('Claude did not return its skill and command catalog')


def main(home, args):
    state = home / '.local/state/hive/shared-skills'
    enabled = state / 'enabled'
    if not args.install and not enabled.is_file():
        return 0
    state.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (state / 'update.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if args.install:
            enabled.touch(mode=0o600, exist_ok=True)
        today = datetime.now(timezone.utc).date().isoformat()
        last_run = state / 'last-run.json'
        if args.if_due and last_run.is_file():
            try:
                last = json.loads(last_run.read_text())
            except (OSError, ValueError):
                last = None
            if isinstance(last, dict) and last.get('date') == today and last.get('ok') is True:
                return 0
        results = {}
        ok = True
        for name in COLLECTIONS:
            try:
                directory = state / name
                directory.mkdir(exist_ok=True)
                revision, retired = publish(name, directory, args.install)
                try:
                    prune_retired(directory, retired)
                except (OSError, ValueError) as error:
                    print(f'{name}: snapshot cleanup deferred: {error}', file=sys.stderr)
                expose(name, directory, home)
                results[name] = revision
            except (OSError, ValueError, KeyError, tarfile.TarError, EOFError) as error:
                results[name] = str(error)
                ok = False
        report = json.dumps({'date': today, 'ok': ok, 'collections': results}, indent=2)
        atomic_text(last_run, report)
        print(report)
        return 0 if ok else 1


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--install', action='store_true', help='enroll this home and install pinned skills')
    mode.add_argument('--existing', action='store_true', help='refresh an enrolled library (default)')
    mode.add_argument('--if-due', action='store_true', help='check enrolled libraries once per UTC day')
    mode.add_argument('--list-options', choices=('codex', 'claude'), help='show skill names and descriptions for this repository')
    os.umask(0o077)
    args = parser.parse_args()
    if args.list_options:
        try:
            for option in sorted(skill_options(args.list_options), key=lambda row: row['name']):
                print(option['name'], ' '.join((option.get('description') or '').split()), sep='\t')
        except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
            sys.exit(f'{args.list_options} discovery failed: {error}')
    else:
        raise SystemExit(main(Path.home(), args))
