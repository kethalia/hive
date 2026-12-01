#!/usr/bin/env python3
"""Seed approved native plugins once, using the clients' user-level installers."""
import fcntl
import json
import os
from pathlib import Path
import subprocess
import tempfile
import tomllib


CLAUDE_PLUGINS = (
    ('mattpocock-skills', 'claude-plugins-official', 'anthropics/claude-plugins-official'),
    ('emil', 'emilkowalski', 'emilkowalski/skills'),
    ('pstack', 'cursor-plugins', 'cursor/plugins'),
)


def cli(*args):
    # Use a neutral working directory so project-local settings and marketplaces are irrelevant.
    result = subprocess.run(args, cwd=Path.home(), stdin=subprocess.DEVNULL, capture_output=True,
                            timeout=150, env={**os.environ, 'GIT_TERMINAL_PROMPT': '0'})
    if result.returncode:
        raise RuntimeError(f'{" ".join(args)} exited {result.returncode}')
    return result.stdout


def contents(path, missing=''):
    try:
        return path.read_text()
    except FileNotFoundError:
        return missing


def is_codex_source(source):
    return source.removesuffix('.git') == 'https://github.com/mattpocock/skills'


def setup_codex(config):
    name = 'mattpocock-skills@mattpocock'
    data = tomllib.loads(contents(config / 'config.toml'))
    if data.get('plugins', {}).get(name, {}).get('enabled') is False:
        return 'preserved disabled plugin'
    declared = data.get('marketplaces', {}).get('mattpocock')
    if declared is not None and (declared.get('source_type') != 'git' or not is_codex_source(declared.get('source', ''))):
        return 'preserved different marketplace source'
    markets = json.loads(cli('codex', 'plugin', 'marketplace', 'list', '--json'))['marketplaces']
    market = next((entry for entry in markets if entry['name'] == 'mattpocock'), None)
    if market is None:
        cli('codex', 'plugin', 'marketplace', 'add', 'mattpocock/skills', '--json')
    else:
        source = market.get('marketplaceSource', {})
        if source.get('sourceType') != 'git' or not is_codex_source(source.get('source', '')):
            return 'preserved different marketplace source'
    installed = json.loads(cli('codex', 'plugin', 'list', '--marketplace', 'mattpocock', '--json'))['installed']
    if any(entry['pluginId'] == name and entry.get('installed') for entry in installed):
        return 'already installed'
    cli('codex', 'plugin', 'add', name, '--json')
    return 'installed'


def enable_native_updates(path, market, repo):
    # Claude exposes this per-marketplace preference in settings, but has no corresponding CLI flag.
    if path.is_symlink():
        return
    original = path.read_text()
    settings = json.loads(original)
    entry = settings['extraKnownMarketplaces'][market]
    if entry.get('source') != {'source': 'github', 'repo': repo} or 'autoUpdate' in entry:
        return
    entry['autoUpdate'] = True
    with tempfile.NamedTemporaryFile('w', dir=path.parent, delete=False) as output:
        output.write(json.dumps(settings, indent=2, ensure_ascii=False) + '\n')
        temporary = Path(output.name)
    try:
        if path.is_symlink() or path.read_text() != original:
            raise RuntimeError('Claude settings changed during bootstrap; retrying on next run')
        temporary.chmod(path.stat().st_mode & 0o777)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def setup_claude(config, plugin, market, repo):
    name = f'{plugin}@{market}'
    path = config / 'settings.json'
    settings = json.loads(contents(path, '{}'))
    if settings.get('enabledPlugins', {}).get(name) is False:
        return 'preserved disabled plugin'
    declared = settings.get('extraKnownMarketplaces', {}).get(market)
    if declared is not None and declared.get('source') != {'source': 'github', 'repo': repo}:
        return 'preserved different marketplace source'
    installed = json.loads(cli('claude', 'plugin', 'list', '--json'))
    if any(entry['id'] == name and entry.get('scope') == 'user' for entry in installed):
        return 'already installed'
    markets = json.loads(cli('claude', 'plugin', 'marketplace', 'list', '--json'))
    existing = next((entry for entry in markets if entry['name'] == market), None)
    if existing is None:
        cli('claude', 'plugin', 'marketplace', 'add', repo, '--scope', 'user')
    elif existing.get('source') != 'github' or existing.get('repo') != repo:
        return 'preserved different marketplace source'
    if market != 'claude-plugins-official':
        enable_native_updates(path, market, repo)
    cli('claude', 'plugin', 'install', name, '--scope', 'user')
    return 'installed'


def main():
    os.umask(0o077)
    home = Path.home()
    codex = Path(os.environ.get('CODEX_HOME', home / '.codex'))
    claude = Path(os.environ.get('CLAUDE_CONFIG_DIR', home / '.claude'))
    jobs = [(codex, 'mattpocock-skills', setup_codex, ())]
    jobs.extend((claude, plugin, setup_claude, (plugin, market, repo)) for plugin, market, repo in CLAUDE_PLUGINS)
    failed = False
    for config, name, setup, args in jobs:
        # Mark successes separately. A removed plugin stays removed on later starts.
        try:
            state = config / '.hive-plugin-defaults'
            state.mkdir(parents=True, exist_ok=True)
            with (state / 'install.lock').open('a') as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                marker = state / name
                if marker.is_file():
                    continue
                status = setup(config, *args)
                marker.touch()
                print(f'{config.name}/{name}: {status}', flush=True)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError, subprocess.TimeoutExpired) as error:
            print(f'{config.name}/{name}: deferred ({error})', flush=True)
            failed = True
    return int(failed)


if __name__ == '__main__':
    raise SystemExit(main())
