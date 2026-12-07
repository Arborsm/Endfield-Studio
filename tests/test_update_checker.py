"""Unit tests for dependency version and EFF add-on continuous revision checks."""
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import _bootstrap  # noqa: F401
import studio.core.update_checker as uc


class UpdateCheckerTests(unittest.TestCase):
    def test_version_comparison(self):
        self.assertTrue(uc.is_newer_version('1.0.0', 'v1.0.1'))
        self.assertFalse(uc.is_newer_version('v1.0.1', '1.0.0'))
        self.assertFalse(uc.is_newer_version('1.0.0', '1.0.0'))

    def _continuous_check(self, local_revision: str, relation: str):
        remote_revision = '91eddf29906d8cfa9708240b2ed23402a83c06ef'
        continuous = {
            'ok': True,
            'repo': 'ssice-a/EFF-blender',
            'tag': 'v0.50.39',
            'revision': remote_revision,
            'url': f'https://github.com/ssice-a/EFF-blender/commit/{remote_revision}',
            'published_at': '2026-11-29',
            'notes': '',
            'error': '',
        }

        def release(repo, timeout=10.0):
            return {'ok': True, 'repo': repo, 'tag': 'v1.0.0', 'url': '', 'published_at': '', 'notes': '', 'error': ''}

        env = {'eff_addon': {'ok': True, 'version': '0.50.39', 'revision': local_revision}}
        with tempfile.TemporaryDirectory() as td:
            with (
                mock.patch.object(
                    uc, '_fetch_latest_github_release', side_effect=release
                ),
                mock.patch.object(
                    uc, '_fetch_eff_addon_continuous', return_value=continuous
                ),
                mock.patch.object(
                    uc, '_compare_revisions', return_value=relation
                ),
            ):
                report = uc.check_all_updates(Path(td), env_info=env, force=True)
        return next(item for item in report['modules'] if item['key'] == 'eff_addon')

    def test_eff_addon_continuous_revision_comparison(self):
        old_revision = '9e22ddf500000000000000000000000000000000'
        self.assertTrue(self._continuous_check(old_revision, 'ahead')['has_update'])
        self.assertFalse(self._continuous_check(old_revision, 'behind')['has_update'])
        self.assertFalse(self._continuous_check('91eddf29906d8cfa9708240b2ed23402a83c06ef', '')['has_update'])
        self.assertTrue(self._continuous_check('', '')['has_update'])

    def _switcher_check(self, installed_version: str):
        def release(repo, timeout=10.0):
            return {'ok': True, 'repo': repo, 'tag': 'v1.0.0', 'url': '', 'published_at': '', 'notes': '', 'error': ''}

        env = {
            'eff_switcher': {
                'installed': True,
                'version': installed_version,
                'bundled_version': '1.1.2',
                'installable': True,
            }
        }
        with tempfile.TemporaryDirectory() as td:
            with (
                mock.patch.object(uc, '_fetch_latest_github_release', side_effect=release),
                mock.patch.object(uc, '_fetch_eff_addon_continuous', side_effect=RuntimeError('offline')),
            ):
                report = uc.check_all_updates(Path(td), env_info=env, force=True)
        return next(item for item in report['modules'] if item['key'] == 'eff_switcher')

    def test_switcher_update_uses_embedded_versions(self):
        old = self._switcher_check('1.1.1')
        self.assertTrue(old['has_update'])
        self.assertEqual(old['local_version'], 'v1.1.1')
        self.assertIn('1.1.2', old['remote_version'])

        same = self._switcher_check('1.1.2')
        self.assertFalse(same['has_update'])

        newer = self._switcher_check('1.1.3')
        self.assertFalse(newer['has_update'])

        unknown = self._switcher_check('')
        self.assertTrue(unknown['has_update'])

    def test_pick_studio_installer_asset(self):
        sha = 'a' * 64
        assets = [
            {
                'name': 'Endfield-Studio-v2.5.0-win64-portable.zip',
                'url': 'https://github.com/Arborsm/Endfield-Studio/releases/download/v2.5.0/Endfield-Studio-v2.5.0-win64-portable.zip',
                'size': 80_000_000,
                'digest': '',
            },
            {
                'name': 'Endfield-Studio-Installer-v2.5.0-win64.exe',
                'url': 'https://github.com/Arborsm/Endfield-Studio/releases/download/v2.5.0/Endfield-Studio-Installer-v2.5.0-win64.exe',
                'size': 48_000_000,
                'digest': f'sha256:{sha}',
            },
            {
                'name': 'Endfield-Studio-v2.5.0-linux-x86_64.tar.gz',
                'url': 'https://github.com/Arborsm/Endfield-Studio/releases/download/v2.5.0/Endfield-Studio-v2.5.0-linux-x86_64.tar.gz',
                'size': 70_000_000,
                'digest': '',
            },
        ]
        win = uc.pick_studio_installer_asset(assets, platform_name='win32')
        self.assertIsNotNone(win)
        self.assertEqual(win['name'], 'Endfield-Studio-Installer-v2.5.0-win64.exe')
        self.assertEqual(win['sha256'], sha)
        self.assertEqual(win['size'], 48_000_000)

        lin = uc.pick_studio_installer_asset(assets, platform_name='linux')
        self.assertIsNotNone(lin)
        self.assertEqual(lin['name'], 'Endfield-Studio-v2.5.0-linux-x86_64.tar.gz')
        self.assertEqual(lin['sha256'], '')

    def test_build_simulated_update_report_does_not_touch_cache(self):
        report = uc.build_simulated_update_report({'eff_runtime': {'version': 'v2.0.22'}})
        self.assertTrue(report['simulated'])
        self.assertEqual(report['update_count'], len(report['modules']))
        studio_mod = next(m for m in report['modules'] if m['key'] == 'studio')
        self.assertTrue(studio_mod['has_update'])
        self.assertTrue(studio_mod['can_in_app_update'])
        self.assertTrue(studio_mod['simulated'])
        self.assertTrue(studio_mod['notes'])

    def test_stale_fallback_does_not_leak_error_into_latest_status(self):
        import json
        import tempfile
        import time
        from pathlib import Path
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache = root / 'work' / 'update-cache.json'
            cache.parent.mkdir(parents=True)
            cache.write_text(
                json.dumps({
                    'checked_at': time.time(),
                    'repos': {
                        'eff_runtime': {
                            'ok': True,
                            'repo': 'ssice-a/EFF',
                            'tag': 'v2.0.25',
                            'url': 'https://github.com/ssice-a/EFF/releases/tag/v2.0.25',
                            'published_at': '',
                            'notes': '',
                            'stale': True,
                            'error': 'HTTP Error 403: rate limit exceeded',
                        },
                    },
                }),
                encoding='utf-8',
            )
            env = {
                'eff_runtime': {'installed': True, 'version': 'v2.0.25'},
                'game_dir': {'ok': True},
            }
            with mock.patch.object(uc, '_fetch_latest_github_release', side_effect=OSError('rate limited')), \
                 mock.patch.object(uc, '_fetch_eff_addon_continuous', side_effect=OSError('rate limited')):
                report = uc.check_all_updates(root, env, force=True)
            rt = next(m for m in report['modules'] if m['key'] == 'eff_runtime')
            self.assertFalse(rt['has_update'])
            # Reused valid cached metadata keeps "latest" status without leaking a warning error.
            self.assertEqual(rt['error'], '')
            self.assertEqual(rt['remote_version'], 'v2.0.25')


if __name__ == '__main__':
    unittest.main()
