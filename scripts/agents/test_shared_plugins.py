import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[2] / 'templates/ai-dev-k8s/scripts/install-shared-plugins.py'
SPEC = importlib.util.spec_from_file_location('shared_plugins', SCRIPT)
plugins = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(plugins)


class SharedPluginsTests(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.home = Path(root)
        self.codex = self.home / '.codex'
        self.claude = self.home / '.claude'
        self.codex.mkdir()
        self.claude.mkdir()

    def test_existing_user_choices_remain_intact(self):
        codex = self.codex / 'config.toml'
        codex.write_text('[plugins."mattpocock-skills@mattpocock"]\nenabled = false\n')
        claude = self.claude / 'settings.json'
        name, market, repo = plugins.CLAUDE_PLUGINS[1]
        contents = json.dumps({'enabledPlugins': {f'{name}@{market}': False}, 'model': 'user-choice'})
        claude.write_text(contents)
        with patch.object(plugins, 'cli') as cli:
            self.assertIn('disabled', plugins.setup_codex(self.codex))
            self.assertIn('disabled', plugins.setup_claude(self.claude, name, market, repo))
            self.assertEqual(contents, claude.read_text())
            codex.write_text('[marketplaces.mattpocock]\nsource_type = "local"\nsource = "/mine"\n')
            claude.write_text(json.dumps({'extraKnownMarketplaces': {market: {'source': {'source': 'directory', 'path': '/mine'}}}}))
            self.assertIn('different', plugins.setup_codex(self.codex))
            self.assertIn('different', plugins.setup_claude(self.claude, name, market, repo))
            cli.assert_not_called()

    def test_initial_native_update_preference_merges_without_overriding_explicit_choice(self):
        _, market, repo = plugins.CLAUDE_PLUGINS[1]
        path = self.claude / 'settings.json'
        settings = {'extraKnownMarketplaces': {market: {'source': {'source': 'github', 'repo': repo}}}, 'model': 'existing'}
        path.write_text(json.dumps(settings))
        plugins.enable_native_updates(path, market, repo)
        settings['extraKnownMarketplaces'][market]['autoUpdate'] = True
        self.assertEqual(settings, json.loads(path.read_text()))
        settings['extraKnownMarketplaces'][market]['autoUpdate'] = False
        original = json.dumps(settings, indent=4)
        path.write_text(original)
        plugins.enable_native_updates(path, market, repo)
        self.assertEqual(original, path.read_text())

    def test_retry_only_incomplete_plugins(self):
        env = {'HOME': str(self.home), 'CODEX_HOME': str(self.codex), 'CLAUDE_CONFIG_DIR': str(self.claude)}
        with patch.dict(os.environ, env), contextlib.redirect_stdout(io.StringIO()), \
             patch.object(plugins, 'setup_codex', side_effect=[RuntimeError('offline'), 'installed']) as codex, \
             patch.object(plugins, 'setup_claude', return_value='installed') as claude:
            self.assertEqual(plugins.main(), 1)
            self.assertEqual(plugins.main(), 0)
            self.assertEqual(plugins.main(), 0)
            self.assertEqual(codex.call_count, 2)
            self.assertEqual(claude.call_count, 3)


if __name__ == '__main__':
    unittest.main()
