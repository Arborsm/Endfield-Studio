"""Unit tests for dependency version and pinned EFF add-on update checks."""
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from tests import _bootstrap  # noqa: F401
import studio.core.update_checker as uc


class SharedToolsScriptVersionTests(unittest.TestCase):
    """The tools must support the INI script version of the installed addon."""

    @staticmethod
    def _required(env_addon: dict | None, tools_script_version) -> int:
        with tempfile.TemporaryDirectory() as td:
            env = {'shared_tools': {'ok': True, 'version': '', 'script_version': tools_script_version}}
            if env_addon is not None:
                env['eff_addon'] = env_addon
            with mock.patch.object(uc, '_fetch_latest_github_release', return_value={'ok': False, 'tag': '', 'url': '', 'error': 'offline'}):
                report = uc.check_all_updates(Path(td), env_info=env, force=True)
        module = next(m for m in report['modules'] if m['key'] == 'shared_tools')
        return 1 if module['local_version'] == uc.tr('updates.status.old_version') else None

    def test_addon_at_pinned_version_requires_script_version_3(self):
        addon = {'ok': True, 'version': uc.EFF_ADDON_VERSION}
        self.assertEqual(self._required(addon, 1), 1)
        self.assertEqual(self._required(addon, 2), 1)
        self.assertIsNone(self._required(addon, 3))

    def test_older_addon_only_requires_script_version_1(self):
        addon = {'ok': False, 'version': '0.50.42'}
        self.assertIsNone(self._required(addon, 1))
        self.assertEqual(self._required(addon, 0), 1)

    def test_unknown_script_version_never_flags(self):
        addon = {'ok': True, 'version': uc.EFF_ADDON_VERSION}
        self.assertIsNone(self._required(addon, None))

    def test_release_floor_flags_old_release_but_accepts_unknown(self):
        def check(shared_tools_env: dict, remote_ok: bool = True, remote_tag: str = 'v2.0.41'):
            def release(repo, timeout=10.0):
                if repo == 'ssice-a/EFF' and remote_ok:
                    return {'ok': True, 'repo': repo, 'tag': remote_tag, 'url': '', 'published_at': '', 'notes': '', 'error': ''}
                return {'ok': False, 'repo': repo, 'tag': '', 'url': '', 'error': 'offline'}

            env = {
                'eff_addon': {'ok': True, 'version': uc.EFF_ADDON_VERSION},
                'shared_tools': shared_tools_env,
            }
            with tempfile.TemporaryDirectory() as td:
                with mock.patch.object(uc, '_fetch_latest_github_release', side_effect=release):
                    report = uc.check_all_updates(Path(td), env_info=env, force=True)
            return next(m for m in report['modules'] if m['key'] == 'shared_tools')

        # Installed pack below EFF_MIN_NATIVE_TOOLS_VERSION (v2.0.37) flags update
        # even when probe_all marked ok=False due to outdated floor.
        old_rel = check({'ok': False, 'path': '/tools/abc', 'version': 'v2.0.31', 'script_version': 3})
        self.assertTrue(old_rel['has_update'])
        self.assertEqual(old_rel['local_version'], 'v2.0.31')

        # Same when offline: known-below-floor release still surfaces update.
        old_offline = check({'ok': False, 'path': '/tools/abc', 'version': 'v2.0.31', 'script_version': 3}, remote_ok=False)
        self.assertTrue(old_offline['has_update'])

        # Current floor does not flag update.
        current = check({'ok': True, 'path': '/tools/abc', 'version': 'v2.0.41', 'script_version': 3})
        self.assertFalse(current['has_update'])

        # Missing or 'unknown' release receipt without outdated script_version never falsely flags.
        for ver in ('', 'unknown'):
            with self.subTest(version=ver):
                unk = check({'ok': True, 'path': '/tools/abc', 'version': ver, 'script_version': None})
                self.assertFalse(unk['has_update'])

    def test_localizations_carry_shared_tools_outdated_hint(self):
        import json
        import re
        studio_root = Path(__file__).resolve().parents[2]
        for name in ('en-US.json', 'zh-CN.json'):
            data = json.loads((studio_root / 'locales' / 'studio' / name).read_text(encoding='utf-8'))
            self.assertIn('{required}', data['messages']['deps.hint.shared_tools_outdated'])
            self.assertIn('{current}', data['messages']['deps.hint.shared_tools_release_outdated'])
            self.assertIn('{required}', data['messages']['deps.hint.shared_tools_release_outdated'])
        stale = re.compile(r'deps\.hint\.shared_tools_needs_v1')
        for folder in ('studio', 'locales', 'tests'):
            for path in (studio_root / folder).rglob('*'):
                if path.is_file() and path.suffix in ('.py', '.json', '.ts', '.tsx', '.md') and stale.search(path.read_text(encoding='utf-8', errors='replace')):
                    self.fail(f'stale hint key referenced in {path}')


class UpdateCheckerTests(unittest.TestCase):
    def test_version_comparison(self):
        self.assertTrue(uc.is_newer_version('1.0.0', 'v1.0.1'))
        self.assertFalse(uc.is_newer_version('v1.0.1', '1.0.0'))
        self.assertFalse(uc.is_newer_version('1.0.0', '1.0.0'))

    def test_studio_stable_channel_rejects_nightly_tags(self):
        self.assertTrue(uc.is_newer_stable_studio_version('1.0.0', 'v9.9.9'))
        self.assertTrue(uc.is_newer_stable_studio_version('1.0.0', '9.9.9'))
        for tag in (
            'nightly',
            'nightly-20261212-d4f073f',
            'v9.9.9-nightly',
            'v9.9.9-beta.1',
        ):
            self.assertFalse(uc.is_newer_stable_studio_version('1.0.0', tag), tag)

    def _studio_module_for_release(self, studio_release: dict):
        def release(repo, timeout=10.0):
            if repo == uc.GITHUB_REPO:
                return studio_release
            return {'ok': False, 'repo': repo, 'tag': '', 'url': '', 'error': 'offline'}

        with tempfile.TemporaryDirectory() as td:
            with mock.patch.object(uc, '_fetch_latest_github_release', side_effect=release):
                report = uc.check_all_updates(Path(td), env_info={}, force=True)
        return next(item for item in report['modules'] if item['key'] == 'studio')

    def test_studio_nightly_release_is_not_reported_as_update(self):
        studio = self._studio_module_for_release({
            'ok': True,
            'repo': uc.GITHUB_REPO,
            'tag': 'nightly',
            'url': 'https://github.com/Arborsm/Endfield-Studio/releases/tag/nightly',
            'prerelease': True,
            'published_at': '2026-12-12',
            'notes': 'rolling nightly',
            'assets': [{
                'name': 'Endfield-Studio-Installer-nightly-win64.exe',
                'url': 'https://github.com/Arborsm/Endfield-Studio/releases/download/nightly/installer.exe',
                'size': 1,
                'digest': '',
            }],
            'error': '',
        })
        self.assertFalse(studio['has_update'])
        self.assertEqual(studio['installer_url'], '')

    def test_studio_semver_prerelease_is_not_reported_as_stable_update(self):
        studio = self._studio_module_for_release({
            'ok': True,
            'repo': uc.GITHUB_REPO,
            'tag': 'v9.9.9',
            'url': 'https://github.com/Arborsm/Endfield-Studio/releases/tag/v9.9.9',
            'prerelease': True,
            'published_at': '2026-12-12',
            'notes': 'prerelease',
            'assets': [],
            'error': '',
        })
        self.assertFalse(studio['has_update'])

    def test_studio_stable_release_is_still_reported_as_update(self):
        studio = self._studio_module_for_release({
            'ok': True,
            'repo': uc.GITHUB_REPO,
            'tag': 'v9.9.9',
            'url': 'https://github.com/Arborsm/Endfield-Studio/releases/tag/v9.9.9',
            'published_at': '2026-12-12',
            'notes': 'stable release',
            'assets': [
                {
                    'name': 'Endfield-Studio-Installer-v9.9.9-win64.exe',
                    'url': 'https://github.com/Arborsm/Endfield-Studio/releases/download/v9.9.9/installer.exe',
                    'size': 1,
                    'digest': '',
                },
                {
                    'name': 'Endfield-Studio-v9.9.9-linux-x86_64.tar.gz',
                    'url': 'https://github.com/Arborsm/Endfield-Studio/releases/download/v9.9.9/linux.tar.gz',
                    'size': 1,
                    'digest': '',
                },
            ],
            'error': '',
        })
        self.assertTrue(studio['has_update'])
        self.assertTrue(studio['installer_url'])

    def _pinned_addon_check(self, addon_env: dict | None):
        fetched_repos: list[str] = []

        def release(repo, timeout=10.0):
            fetched_repos.append(repo)
            return {'ok': True, 'repo': repo, 'tag': 'v1.0.0', 'url': '', 'published_at': '', 'notes': '', 'error': ''}

        env = {} if addon_env is None else {'eff_addon': addon_env}
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.object(uc, '_fetch_latest_github_release', side_effect=release):
                report = uc.check_all_updates(Path(td), env_info=env, force=True)
        self.assertNotIn(uc.EFF_ADDON_REPO, fetched_repos)
        return next(item for item in report['modules'] if item['key'] == 'eff_addon')

    def test_eff_addon_tracks_pinned_release_without_continuous_loop(self):
        pinned = self._pinned_addon_check({
            'ok': True,
            'version': uc.EFF_ADDON_VERSION,
            'revision': uc.EFF_ADDON_REVISION,
            'path': '/addons/EFF_Blender',
        })
        self.assertFalse(pinned['has_update'])
        self.assertEqual(pinned['status_text'], uc.tr('updates.status.latest_short'))
        self.assertEqual(
            pinned['remote_version'],
            f'v{uc.EFF_ADDON_VERSION} ({uc.EFF_ADDON_REVISION[:8]})',
        )

        # Manual install at the pinned version without .version.json revision
        # or at a newer manual version must not trigger a false update.
        manual_same = self._pinned_addon_check({
            'ok': True,
            'version': uc.EFF_ADDON_VERSION,
            'revision': '',
            'path': '/addons/EFF_Blender',
        })
        self.assertFalse(manual_same['has_update'])

        manual_newer = self._pinned_addon_check({
            'ok': True,
            'version': '0.99.0',
            'revision': '',
            'path': '/addons/EFF_Blender',
        })
        self.assertFalse(manual_newer['has_update'])

        # Older installed version flags an in-app update to the pinned release.
        outdated = self._pinned_addon_check({
            'ok': False,
            'version': '0.50.43',
            'revision': '1497558c10edd9129f2acdf5c7b0efd75c88aea7',
            'path': '/addons/EFF_Blender',
        })
        self.assertTrue(outdated['has_update'])
        self.assertTrue(outdated['can_in_app_update'])
        self.assertEqual(outdated['action'], 'update-addon')

        # Incomplete/unreadable installed copy also offers repair via update-addon.
        incomplete = self._pinned_addon_check({
            'ok': False,
            'version': '',
            'revision': '',
            'path': '/addons/EFF_Blender',
        })
        self.assertTrue(incomplete['has_update'])
        self.assertEqual(incomplete['local_version'], uc.tr('updates.status.unknown_version'))

        # Not installed does not claim "update available".
        missing = self._pinned_addon_check({'ok': False, 'version': '', 'path': ''})
        self.assertFalse(missing['has_update'])
        self.assertEqual(missing['local_version'], uc.tr('updates.status.not_installed'))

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
            with mock.patch.object(uc, '_fetch_latest_github_release', side_effect=release):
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

    def test_bem_tools_remote_version_comes_from_asset_name_not_framework_tag(self):
        def release(repo, timeout=10.0):
            if repo == uc.BEM_TOOLS_REPO:
                return {
                    'ok': True,
                    'repo': repo,
                    'tag': 'v4.4.4',
                    'url': 'https://github.com/Dr-hydra/Better-Endfield/releases/tag/v4.4.4',
                    'published_at': '2026-12-25',
                    'notes': '',
                    'assets': [
                        {'name': 'BEM-Tools-1.7.5-android-arm64.tar.gz', 'url': '', 'size': 1, 'digest': ''},
                        {'name': 'BEM-Tools-1.7.5-win-x64.zip', 'url': '', 'size': 1, 'digest': 'sha256:' + 'a' * 64},
                        {'name': 'BetterEndfieldNext-4.4.4-Setup.exe', 'url': '', 'size': 1, 'digest': ''},
                    ],
                    'error': '',
                }
            return {'ok': False, 'repo': repo, 'tag': '', 'url': '', 'error': 'offline'}

        env = {
            'bem_tools': {'installed': True, 'version': '1.7.5'},
            'be_runtime': {'installed': True, 'version': 'v4.4.2'},
        }
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.object(uc, '_fetch_latest_github_release', side_effect=release):
                report = uc.check_all_updates(Path(td), env_info=env, force=True)
        bt = next(m for m in report['modules'] if m['key'] == 'bem_tools')
        self.assertEqual(bt['remote_version'], 'v1.7.5')
        self.assertFalse(bt['has_update'])
        # The BEM runtime still tracks the framework release tag.
        be = next(m for m in report['modules'] if m['key'] == 'be_runtime')
        self.assertEqual(be['remote_version'], 'v4.4.4')
        self.assertTrue(be['has_update'])

        older = dict(env, bem_tools={'installed': True, 'version': '1.7.4'})
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.object(uc, '_fetch_latest_github_release', side_effect=release):
                report = uc.check_all_updates(Path(td), env_info=older, force=True)
        bt_old = next(m for m in report['modules'] if m['key'] == 'bem_tools')
        self.assertTrue(bt_old['has_update'])
        self.assertIn('v1.7.5', bt_old['status_text'])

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
            cache = root / 'work' / 'cache' / 'updates' / 'update-cache.json'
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
            with mock.patch.object(uc, '_fetch_latest_github_release', side_effect=OSError('rate limited')):
                report = uc.check_all_updates(root, env, force=True)
            rt = next(m for m in report['modules'] if m['key'] == 'eff_runtime')
            self.assertFalse(rt['has_update'])
            # Reused valid cached metadata keeps "latest" status without leaking a warning error.
            self.assertEqual(rt['error'], '')
            self.assertEqual(rt['remote_version'], 'v2.0.25')


if __name__ == '__main__':
    unittest.main()
