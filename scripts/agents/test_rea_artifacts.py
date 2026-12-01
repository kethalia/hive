import importlib.util
import io
import json
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest
from unittest.mock import patch


SOURCE = Path(__file__).resolve().parents[2] / 'templates/ai-dev-k8s/scripts/install-rea-artifacts.py'
SPEC = importlib.util.spec_from_file_location('rea_artifacts', SOURCE)
rea = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(rea)


class StaticReaTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)

    def test_partial_registration_retries_only_the_failed_client(self):
        directory = self.home / 'dist'
        directory.mkdir()
        (directory / 'rea').touch()
        with patch.object(rea, 'runtime', return_value=(directory, directory / 'node', directory / 'entry')), \
             patch.object(rea, 'configure', side_effect=[ValueError('client unavailable'), None, None]) as configure:
            with self.assertRaisesRegex(RuntimeError, 'codex'):
                rea.install(self.home)
            (self.home / '.local/bin/rea').unlink()  # The user removed this installed default.
            rea.install(self.home)
            rea.install(self.home)
            self.assertEqual([call.args[0] for call in configure.call_args_list], ['codex', 'claude', 'codex'])
            self.assertFalse((self.home / '.local/bin/rea').is_symlink())

    def test_client_defaults_preserve_named_servers_and_scope_new_connections(self):
        existing = subprocess.CompletedProcess([], 0, json.dumps([{'name': rea.SERVER, 'enabled': False}]), '')
        with patch.dict('os.environ', {'CODEX_HOME': str(self.home / 'codex')}), \
             patch.object(subprocess, 'run', return_value=existing) as run:
            rea.configure('codex', self.home, '/node', '/entry')
            self.assertEqual(run.call_count, 1)
            self.assertIn('list', run.call_args.args[0])
            run.return_value = subprocess.CompletedProcess([], 0, '[]', '')
            rea.configure('codex', self.home, '/node', '/entry')
            self.assertIn('REA_MCP_TOOL_FAMILIES=artifact', run.call_args.args[0])
            rea.configure('claude', self.home, '/node', '/entry')
            args = run.call_args.args[0]
            self.assertEqual(args[3:6], ['--scope', 'user', 'rea-artifacts'])
            self.assertEqual(json.loads(args[-1])['env'], {'REA_MCP_TOOL_FAMILIES': 'artifact'})

    def test_static_cli_rejects_other_commands_before_running_node(self):
        script = self.home / 'rea'
        script.write_text(rea.cli_script('/missing-node', '/missing-entry'))
        result = subprocess.run(['sh', script, 'mcp'], capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn('rea --help', result.stderr)

    def test_archive_rejects_paths_and_links(self):
        for path, kind in [('package/../escape', tarfile.REGTYPE), ('package/link', tarfile.SYMTYPE)]:
            archive = self.home / 'rea.tar.gz'
            with tarfile.open(archive, 'w:gz') as package:
                entry = tarfile.TarInfo(path)
                entry.type = kind
                package.addfile(entry, io.BytesIO())
            with self.assertRaises(ValueError):
                rea.unpack_rea(archive, self.home / 'release')


if __name__ == '__main__':
    unittest.main()
