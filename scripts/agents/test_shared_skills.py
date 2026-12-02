import argparse
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[2] / 'templates/ai-dev-k8s/scripts/update-shared-skills.py'
SPEC = importlib.util.spec_from_file_location('shared_skills', SCRIPT)
skills = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(skills)
PIN = 'a' * 40
NEXT = 'b' * 40
COLLECTION = ('owner/tool', PIN, 'skills', 'LICENSE', ['prototype'])


def archive(revision, extras=None):
    files = {
        'skills/prototype/SKILL.md': '---\nname: prototype\ndisable-model-invocation: true\n---\nTest\n',
        'skills/prototype/examples/reference.md': revision,
        'skills/another/SKILL.md': 'Another skill',
        'LICENSE': 'Example license',
    }
    files.update(extras or {})
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode='w:gz') as tar:
        for path, content in files.items():
            info = tarfile.TarInfo(f'tool-{revision}/{path}')
            if content is None:
                info.type = tarfile.SYMTYPE
                info.linkname = 'elsewhere'
                tar.addfile(info)
            else:
                data = content.encode()
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
    return output.getvalue()


class SharedSkillsTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        self.source = archive(PIN)
        self.next = archive(NEXT)
        self.head = NEXT
        self.user_link = self.home / '.codex/skills/emil'
        self.state = self.home / '.local/state/hive/shared-skills'
        self.enterContext(patch.dict(skills.COLLECTIONS, {'emil': COLLECTION}, clear=True))
        self.enterContext(patch.dict(os.environ, {'CODEX_HOME': str(self.home / '.codex'),
                                                   'CLAUDE_CONFIG_DIR': str(self.home / '.claude')}))
        self.fetch = self.enterContext(patch.object(skills, 'fetch', side_effect=self.remote))
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))

    def remote(self, url, limit):
        if 'api.github.com' in url:
            return json.dumps({'sha': self.head}).encode()
        return self.source if url.endswith(PIN) else self.next

    def run_update(self, install=False, if_due=False):
        return skills.main(self.home, argparse.Namespace(install=install, if_due=if_due))

    def test_refresh_requires_opt_in_and_respects_daily_success(self):
        self.assertEqual(self.run_update(if_due=True), 0)
        self.assertFalse(self.state.exists())
        self.fetch.assert_not_called()
        self.assertEqual(self.run_update(install=True), 0)
        self.assertEqual(self.fetch.call_count, 1)
        self.assertEqual(self.run_update(if_due=True), 0)
        self.assertEqual(self.fetch.call_count, 1)

    def test_refresh_preserves_references_manual_policy_and_source_scope(self):
        self.assertEqual(self.run_update(install=True), 0)
        leaf = self.user_link / 'prototype'
        self.assertIn('name: emil-prototype\n', (leaf / 'SKILL.md').read_text())
        self.assertIn('allow_implicit_invocation: false', (leaf / 'agents/openai.yaml').read_text())
        self.assertFalse((self.user_link / 'another').exists())
        self.assertEqual((self.user_link / 'LICENSE').read_text(), 'Example license')
        self.assertEqual(self.run_update(), 0)
        self.assertEqual((leaf / 'examples/reference.md').read_text(), NEXT)

    def test_existing_manual_animation_review_becomes_automatic_for_both_clients(self):
        manifest = '---\nname: review-animations\ndisable-model-invocation: true\n---\nReview the diff.\n'
        self.source = archive(PIN, {'skills/review-animations/SKILL.md': manifest,
                                    'skills/review-animations/STANDARDS.md': 'standards'})
        skills.COLLECTIONS['emil'] = (*COLLECTION[:-1], ['prototype', 'review-animations'])
        directory = self.state / 'emil'
        previous = directory / 'legacy'
        leaf = previous / 'review-animations'
        (leaf / 'agents').mkdir(parents=True)
        (leaf / 'SKILL.md').write_text(manifest.replace('name: review-', 'name: emil-review-'))
        (leaf / 'agents/openai.yaml').write_text('policy:\n  allow_implicit_invocation: false\n')
        snapshot = PIN + '-' + skills.digest(previous)
        previous.rename(directory / snapshot)
        (directory / 'current').symlink_to(snapshot)
        self.assertEqual(self.run_update(install=True), 0)
        review = self.user_link / 'review-animations'
        claude = self.home / '.claude/skills/emil-review-animations'
        self.assertEqual(claude.resolve(), review.resolve())
        self.assertIn('disable-model-invocation: false', (review / 'SKILL.md').read_text())
        self.assertFalse((review / 'agents/openai.yaml').exists())
        self.assertEqual((claude / 'STANDARDS.md').read_text(), 'standards')
        self.assertTrue((self.user_link / 'prototype/agents/openai.yaml').is_file())
        self.fetch.reset_mock()
        self.assertEqual(self.run_update(install=True), 0)
        self.fetch.assert_not_called()

    def test_new_reviewed_pstack_entry_is_added_at_same_revision(self):
        manifest = '---\nname: blast-radius\ndisable-model-invocation: true\n---\nCheck callers.\n'
        with patch.dict(skills.COLLECTIONS, {'pstack': COLLECTION}, clear=True):
            self.assertEqual(self.run_update(install=True), 0)
            skills.COLLECTIONS['pstack'] = (*COLLECTION[:-1], ['prototype', 'blast-radius'])
            self.source = archive(PIN, {'skills/blast-radius/SKILL.md': manifest})
            self.assertEqual(self.run_update(install=True), 0)
            root = self.home / '.codex/skills/pstack'
            claude = self.home / '.claude/skills/pstack-blast-radius'
            self.assertEqual(claude.resolve(), (root / 'blast-radius').resolve())
            self.assertIn('disable-model-invocation: false', (claude / 'SKILL.md').read_text())
            self.assertTrue((root / 'prototype/agents/openai.yaml').exists())
            self.assertFalse((claude.parent / 'pstack-prototype').exists())
            self.fetch.reset_mock()
            self.assertEqual(self.run_update(install=True), 0)
            self.fetch.assert_not_called()

    def test_unmanaged_link_and_user_edits_are_preserved(self):
        self.user_link.mkdir(parents=True)
        self.assertEqual(self.run_update(install=True), 1)
        self.assertFalse(self.user_link.is_symlink())
        self.user_link.rmdir()
        self.assertEqual(self.run_update(install=True), 0)
        leaf = self.user_link / 'prototype/SKILL.md'
        leaf.write_text('local edit')
        self.assertEqual(self.run_update(), 1)
        self.assertEqual(leaf.read_text(), 'local edit')

    def test_unusable_new_archive_retains_working_snapshot_for_retry(self):
        self.assertEqual(self.run_update(install=True), 0)
        previous = self.user_link.resolve()
        for extras in ({'skills/prototype/linked': None}, {'skills/prototype/../escape': 'bad'},
                       {'skills/prototype/extra/SKILL.md': 'unreviewed'},
                       {'skills/prototype/agents/openai.yaml': 'custom upstream policy'}):
            with self.subTest(extras=extras):
                self.next = archive(NEXT, extras)
                self.assertEqual(self.run_update(), 1)
                self.assertEqual(self.user_link.resolve(), previous)
        self.next = archive(NEXT)
        self.assertEqual(self.run_update(if_due=True), 0)
        self.assertNotEqual(self.user_link.resolve(), previous)

    def test_malformed_daily_cache_is_overdue(self):
        self.assertEqual(self.run_update(install=True), 0)
        last_run = self.state / 'last-run.json'
        for malformed in ('{', 'null', '[]'):
            with self.subTest(malformed=malformed):
                last_run.write_text(malformed)
                self.fetch.reset_mock()
                self.assertEqual(self.run_update(if_due=True), 0)
                self.assertTrue(self.fetch.called)
                self.assertIs(json.loads(last_run.read_text())['ok'], True)

    def test_expiry_runs_on_idle_days_and_keeps_previous_edited_and_unknown(self):
        self.assertEqual(self.run_update(install=True), 0)
        snapshots = [self.user_link.resolve()]
        clock = self.enterContext(patch.object(skills.time, 'time', return_value=1000))
        for letter in 'bcd':
            clock.return_value += 86400
            self.head = letter * 40
            self.next = archive(self.head)
            self.assertEqual(self.run_update(), 0)
            snapshots.append(self.user_link.resolve())
        oldest, edited, previous, current = snapshots
        self.assertTrue(oldest.is_dir())  # Grace starts at retirement.
        (edited / 'prototype/reference').symlink_to('user-addition')
        unknown = current.with_name('e' * 40 + '-' + 'f' * 64)
        unknown.mkdir()
        clock.return_value += skills.RETENTION_SECONDS + 1
        self.assertEqual(self.run_update(), 0)  # Upstream has stayed on d for over a month.
        self.assertFalse(oldest.exists())
        self.assertTrue((edited / 'prototype/reference').is_symlink())
        self.assertTrue(previous.is_dir())
        self.assertEqual(self.user_link.resolve(), current)
        self.assertTrue(unknown.is_dir())

    def test_retention_failure_preserves_successful_update(self):
        self.assertEqual(self.run_update(install=True), 0)
        history = self.state / 'emil/retired.json'
        history.write_text('broken')
        warning = io.StringIO()
        with contextlib.redirect_stderr(warning):
            self.assertEqual(self.run_update(), 0)
        self.assertIn('cleanup deferred', warning.getvalue())
        self.assertEqual(history.read_text(), 'broken')
        self.assertEqual((self.user_link / 'prototype/examples/reference.md').read_text(), NEXT)

    def test_stageshow_points_both_agents_at_one_skill(self):
        directory = self.home / 'snapshots/stageshow'
        skills.expose('stageshow', directory, self.home)
        for root in ('.codex', '.claude'):
            link = self.home / root / 'skills/stageshow'
            self.assertEqual(link.readlink(), directory / 'current/stageshow')


if __name__ == '__main__':
    unittest.main()
