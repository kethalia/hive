import os
from pathlib import Path
import subprocess
import tempfile
import unittest


SCRIPTS = Path(__file__).resolve().parents[2] / 'templates/ai-dev-k8s/scripts'


class FirstHomeTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        root = Path(scratch.name)
        self.volume = root / 'volume'
        self.volume.mkdir()
        self.image = root / 'image'
        (self.image / '.local/bin').mkdir(parents=True)
        self.pending = self.volume / '.local/state/hive/agent-defaults'
        self.env = {'HOME': str(self.volume), 'PATH': os.defpath}
        script = (SCRIPTS / 'agent-defaults.sh.tftpl').read_text()
        for key, name in [('portable_skills', 'skills'), ('native_plugins', 'plugins'), ('rea_artifacts', 'rea')]:
            stub = f"""#!/usr/bin/env python3
from pathlib import Path
home = Path.home()
with (home / '{name}.calls').open('a') as log:
    log.write('called\\n')
raise SystemExit(int((home / 'fail-{name}').exists()))
"""
            script = script.replace('${' + key + '}', stub)
        self.bootstrap = root / 'bootstrap.sh'
        self.bootstrap.write_text('set -e\n' + script)

    def seed(self, enabled=True):
        subprocess.run(['sh', SCRIPTS / 'seed-home.sh', self.image, self.volume, str(enabled).lower()],
                       check=True, env=self.env)

    def start(self):
        return subprocess.run(['bash', self.bootstrap], env=self.env, capture_output=True, text=True)

    def test_partial_install_retries_only_the_missing_component(self):
        self.seed()
        (self.volume / 'fail-plugins').touch()
        self.assertNotEqual(self.start().returncode, 0)
        self.assertEqual(list(self.pending.glob('*.pending')), [self.pending / 'plugins.pending'])
        (self.volume / 'fail-plugins').unlink()
        self.seed()
        self.assertEqual(self.start().returncode, 0)
        self.assertEqual(self.start().returncode, 0)
        for item, attempts in [('skills', 1), ('plugins', 2), ('rea', 1)]:
            self.assertEqual((self.volume / f'{item}.calls').read_text().splitlines(), ['called'] * attempts)
        self.assertFalse(list(self.pending.glob('*.pending')))

    def test_opt_out_is_preserved_when_the_home_is_reused(self):
        self.seed(enabled=False)
        self.seed(enabled=True)
        self.assertEqual(self.start().returncode, 0)
        self.assertFalse(self.pending.exists())
        self.assertFalse(list(self.volume.glob('*.calls')))

    def test_existing_initialized_home_is_preserved(self):
        (self.volume / '.workspace_initialized').touch()
        self.seed()
        self.assertEqual(self.start().returncode, 0)
        self.assertFalse(list(self.volume.glob('*.calls')))
