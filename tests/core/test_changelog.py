"""Unit tests for CHANGELOG.md section parsing and localization."""
import unittest
from pathlib import Path

from tests import _bootstrap  # noqa: F401
import studio.core.changelog as cl
import studio.version as version


SAMPLE_CHANGELOG = (
    '# 更新日志\n'
    '\n'
    '## [Unreleased]\n'
    '\n'
    '- draft\n'
    '\n'
    '## [1.0.2] - 2026-11-28\n'
    '\n'
    '### 新增\n'
    '- new feature\n'
    '\n'
    '## [1.0.1] - 2026-11-27\n'
    '\n'
    '### 修复\n'
    '- bug fix\n'
    '\n'
    '## [1.0.0] - 2026-11-27\n'
    '\n'
    '### 新增\n'
    '- initial release\n'
)


class ChangelogTests(unittest.TestCase):
    def test_extract_version_notes(self):
        notes = cl.extract_version_notes(SAMPLE_CHANGELOG, 'v1.0.1')
        self.assertIn('bug fix', notes)
        self.assertNotIn('new feature', notes)

    def test_extract_upgrade_notes_merges_intermediate_versions(self):
        notes = cl.extract_upgrade_notes(SAMPLE_CHANGELOG, '1.0.2', '1.0.0')
        self.assertIn('1.0.2', notes)
        self.assertIn('1.0.1', notes)
        self.assertNotIn('initial release', notes)

    def test_repository_changelog_covers_current_version(self):
        root = Path(__file__).resolve().parents[2]
        text = (root / 'CHANGELOG.md').read_text(encoding='utf-8-sig')
        self.assertTrue(cl.extract_version_notes(text, version.APP_VERSION))

    def test_self_update_records_pre_update_version_without_overwriting_unseen_baseline(self):
        import hashlib
        import io
        import tempfile
        from unittest import mock
        from studio.server.methods.app import register

        payload = b'installer-bytes'
        sha = hashlib.sha256(payload).hexdigest()

        class _FakeJobs:
            def start_callable(self, kind, label, worker):
                del kind, label
                job = mock.MagicMock(id='job-1', cancel_requested=False)
                worker(job, lambda _p: None, lambda _l: None)
                return job

        class _FakeCtx:
            def __init__(self, root: Path, initial_settings: dict):
                self.data_root = root
                self.jobs = _FakeJobs()
                self._settings = dict(initial_settings)

            def settings(self):
                return dict(self._settings)

            def merge_settings(self, patch):
                self._settings.update(patch)
                return dict(self._settings)

        class _FakeResp(io.BytesIO):
            headers = {'Content-Length': str(len(payload))}

            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                self.close()

        registry: dict = {}
        register(registry)
        app_self_update = registry['app.downloadSelfUpdate']
        params = {
            'url': 'https://github.com/Arborsm/Endfield-Studio/releases/download/v9.9.9/Endfield-Studio-Setup.exe',
            'name': 'Endfield-Studio-Setup.exe',
            'sha256': sha,
            'launch': False,
        }

        with tempfile.TemporaryDirectory() as tmp:
            # Case 1: no prior version recorded -> records current APP_VERSION before update
            ctx_fresh = _FakeCtx(Path(tmp), {})
            with mock.patch('urllib.request.urlopen', return_value=_FakeResp(payload)):
                app_self_update(ctx_fresh, params)
            self.assertEqual(ctx_fresh._settings.get('changelog_seen_version'), version.APP_VERSION)

            # Case 2: an older unseen baseline already exists -> preserve it for multi-hop notes
            ctx_unseen = _FakeCtx(Path(tmp), {'changelog_seen_version': '1.0.0'})
            with mock.patch('urllib.request.urlopen', return_value=_FakeResp(payload)):
                app_self_update(ctx_unseen, params)
            self.assertEqual(ctx_unseen._settings.get('changelog_seen_version'), '1.0.0')

            # Case 3: dry-run never modifies changelog_seen_version
            ctx_dry = _FakeCtx(Path(tmp), {})
            app_self_update(ctx_dry, {'dryRun': True, 'name': 'dry.exe'})
            self.assertNotIn('changelog_seen_version', ctx_dry._settings)


if __name__ == '__main__':
    unittest.main()
