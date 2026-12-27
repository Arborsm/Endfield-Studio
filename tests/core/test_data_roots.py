"""Data-root / resource-root resolution tests (wave W1).

Covered layouts:
1. source checkout: resources are the repository root, data lives under ``<root>/data``;
2. ``EFMI2EFF_DATA_ROOT`` explicit override;
3. frozen portable: resources next to the exe, but data is fixed under ``%APPDATA%``;
4. frozen installed: historical launcher-config ``dataRoot`` values are ignored;
5. frozen fallback inheritance: only the legacy roaming app-data root is reused.
"""
from __future__ import annotations

import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import studio.paths as sp
from studio.paths import DATA_ROOT_ENV


def _patch_env(remove=(), **values):
    """Patch os.environ, removing keys in ``remove`` and setting ``values``.

    The alternate data-root variable is always cleared so a host shell cannot
    change which layout these tests exercise.
    """
    flat = {k: v for k, v in values.items()}
    removed = tuple(remove)
    if sp.ALT_DATA_ROOT_ENV not in removed:
        removed += (sp.ALT_DATA_ROOT_ENV,)
    def apply(env):
        env = dict(env)
        for key in removed:
            env.pop(key, None)
        env.update(flat)
        return env
    return mock.patch.dict(os.environ, apply(os.environ), clear=True)


class SourceTreeTests(unittest.TestCase):
    def test_source_tree_roots_match_repo(self):
        with _patch_env(remove=(DATA_ROOT_ENV,)):
            self.assertEqual(sp.resource_root(), Path(__file__).resolve().parents[2])
            self.assertEqual(sp.data_root(), sp.resource_root() / 'data')

    def test_env_override_wins(self):
        with tempfile.TemporaryDirectory() as tmp:
            with _patch_env(**{DATA_ROOT_ENV: tmp}):
                self.assertEqual(sp.data_root(), Path(tmp).resolve())


class FrozenLayoutTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        # Build a fake portable layout: <exe>/Endfield-EFF-Studio.exe plus
        # the resource marker studio/pipeline/blender/bone_slots.py.
        self.portable = self.base / 'portable'
        marker = self.portable / 'studio' / 'pipeline' / 'blender'
        marker.mkdir(parents=True)
        (marker / 'bone_slots.py').write_text('# marker', encoding='utf-8')
        self.fake_exe = str(self.portable / 'Endfield-EFF-Studio.exe')

    def _frozen(self, exe=None):
        return mock.patch.multiple(
            sys,
            frozen=True,
            executable=exe or self.fake_exe,
            create=True,
        )

    def test_portable_layout_defaults_to_appdata_not_exe_dir(self):
        # Even if an older portable install already has data folders next to
        # the exe, a fresh launch must not silently keep writing there.
        (self.portable / 'dependencies').mkdir()
        (self.portable / 'work').mkdir()
        appdata = self.base / 'appdata'
        local = self.base / 'localappdata'
        env = _patch_env(remove=(DATA_ROOT_ENV,), APPDATA=str(appdata), LOCALAPPDATA=str(local))
        with env, self._frozen():
            self.assertEqual(sp.resource_root(), self.portable.resolve())
            self.assertEqual(sp.data_root(), (appdata / 'Endfield-Studio' / 'data').resolve())
            self.assertNotEqual(sp.data_root(), self.portable.resolve())

    def test_historical_launcher_config_data_root_is_ignored(self):
        appdata = self.base / 'appdata'
        cfg_dir = appdata / 'Endfield-EFF-Studio'
        cfg_dir.mkdir(parents=True)
        chosen = self.base / 'elsewhere'
        chosen.mkdir()
        (cfg_dir / 'install.json').write_text(
            '{"dataRoot": %s}' % str(chosen).replace('\\', '\\\\').join(['"', '"']),
            encoding='utf-8',
        )
        env = _patch_env(remove=(DATA_ROOT_ENV,), APPDATA=str(appdata))
        with env, self._frozen():
            self.assertEqual(sp.data_root(), (appdata / 'Endfield-Studio' / 'data').resolve())

    def test_installed_layout_falls_back_to_appdata(self):
        other = self.base / 'installed-bin'
        other.mkdir()
        exe = str(other / 'Endfield-Studio.exe')
        appdata = self.base / 'appdata-empty'
        local = self.base / 'localappdata'
        env = _patch_env(remove=(DATA_ROOT_ENV,), APPDATA=str(appdata), LOCALAPPDATA=str(local))
        with env, self._frozen(exe=exe):
            expected = (appdata / 'Endfield-Studio' / 'data').resolve()
            self.assertEqual(sp.data_root(), expected)

    def test_installed_layout_does_not_inherit_legacy_localappdata(self):
        other = self.base / 'installed-bin-legacy'
        other.mkdir()
        exe = str(other / 'Endfield-Studio.exe')
        appdata = self.base / 'appdata-empty'
        local = self.base / 'localappdata-legacy'
        legacy = local / 'Endfield-EFF-Studio' / 'data'
        legacy.mkdir(parents=True)
        env = _patch_env(remove=(DATA_ROOT_ENV,), APPDATA=str(appdata), LOCALAPPDATA=str(local))
        with env, self._frozen(exe=exe):
            self.assertEqual(sp.data_root(), (appdata / 'Endfield-Studio' / 'data').resolve())

    def test_installed_layout_inherits_legacy_roaming_appdata_when_present(self):
        other = self.base / 'installed-bin-roaming-legacy'
        other.mkdir()
        exe = str(other / 'Endfield-Studio.exe')
        appdata = self.base / 'appdata-roaming-legacy'
        legacy = appdata / 'Endfield-EFF-Studio' / 'data'
        legacy.mkdir(parents=True)
        local = self.base / 'localappdata-unused'
        env = _patch_env(remove=(DATA_ROOT_ENV,), APPDATA=str(appdata), LOCALAPPDATA=str(local))
        with env, self._frozen(exe=exe):
            self.assertEqual(sp.data_root(), legacy.resolve())

    def test_existing_preferred_appdata_wins_over_legacy_localappdata(self):
        other = self.base / 'installed-bin-preferred'
        other.mkdir()
        exe = str(other / 'Endfield-Studio.exe')
        appdata = self.base / 'appdata-preferred'
        preferred = appdata / 'Endfield-Studio' / 'data'
        preferred.mkdir(parents=True)
        local = self.base / 'localappdata-with-legacy'
        legacy = local / 'Endfield-EFF-Studio' / 'data'
        legacy.mkdir(parents=True)
        env = _patch_env(remove=(DATA_ROOT_ENV,), APPDATA=str(appdata), LOCALAPPDATA=str(local))
        with env, self._frozen(exe=exe):
            self.assertEqual(sp.data_root(), preferred.resolve())


class LauncherStateTests(unittest.TestCase):
    def test_internal_data_root_env_does_not_hide_default_source_or_portable_suggestion(self):
        from studio.server.context import ServerContext
        from studio.server.methods import app as app_methods

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            portable = base / 'portable'
            marker = portable / 'studio' / 'pipeline' / 'blender'
            marker.mkdir(parents=True)
            (marker / 'bone_slots.py').write_text('# marker', encoding='utf-8')
            (portable / 'dependencies').mkdir()
            fresh_data = base / 'appdata' / 'Endfield-Studio' / 'data'
            ctx = ServerContext(portable, fresh_data, io.BytesIO(), data_root_explicit=False)
            registry: dict = {}
            app_methods.register(registry)

            # The server exports EFMI2EFF_DATA_ROOT for child processes before
            # serving RPCs; that internal propagation must not be mistaken for
            # a user-supplied override.
            env = _patch_env(**{DATA_ROOT_ENV: str(fresh_data)})
            frozen = mock.patch.multiple(
                sys,
                frozen=True,
                executable=str(portable / 'Endfield-Studio.exe'),
                create=True,
            )
            with env, frozen:
                state = registry['app.launcherState'](ctx, None)

            self.assertEqual(state['source'], 'default')
            self.assertEqual(state['suggestedDataRoot'], str(portable.resolve()))

    def test_explicit_data_root_is_reported_as_env_source(self):
        from studio.server.context import ServerContext
        from studio.server.methods import app as app_methods

        with tempfile.TemporaryDirectory() as tmp:
            ctx = ServerContext(Path(tmp), Path(tmp), io.BytesIO(), data_root_explicit=True)
            registry: dict = {}
            app_methods.register(registry)
            state = registry['app.launcherState'](ctx, None)
            self.assertEqual(state['source'], 'env')


class SplitRootConsumerTests(unittest.TestCase):
    """core.characters must preserve unified-root behavior for explicit callers."""

    def test_persisted_dependencies_dir_setting_is_ignored(self):
        import json
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            work = root / 'work'
            work.mkdir()
            (work / 'gui-settings.json').write_text(
                json.dumps({'dependencies_dir': 'D:/elsewhere-dependencies'}),
                encoding='utf-8',
            )
            env = _patch_env(
                remove=(sp.DEPS_DIR_ENV, sp.ALT_DEPS_DIR_ENV),
                **{DATA_ROOT_ENV: str(root)},
            )
            with env:
                self.assertEqual(sp.resolve_deps_dir(), (root / 'dependencies').resolve())

    def test_explicit_unified_root_backcompat(self):
        from studio.core.characters import mod_profile_path
        with tempfile.TemporaryDirectory() as tmp:
            unified = Path(tmp)
            path = mod_profile_path(unified, Path('some-mod'))
            self.assertEqual(path, unified.resolve() / 'work' / 'config' / 'mod-profiles' / 'some-mod.json')

    def test_default_profile_path_uses_data_root(self):
        from studio.core.characters import mod_profile_path
        with tempfile.TemporaryDirectory() as tmp:
            with _patch_env(**{DATA_ROOT_ENV: tmp}):
                path = mod_profile_path(None, Path('some-mod'))
                self.assertEqual(path, Path(tmp).resolve() / 'work' / 'config' / 'mod-profiles' / 'some-mod.json')


class AtomicWriteTests(unittest.TestCase):
    def test_dependency_custom_paths_persist_inside_data_root_settings(self):
        import json
        from studio.server.context import ServerContext
        from studio.server.methods import settings as settings_methods

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            ctx = ServerContext(root, root, io.BytesIO())
            registry: dict = {}
            settings_methods.register(registry)
            patch = {
                'blender_path': 'D:/tools/blender/blender.exe',
                'animestudio_path': 'D:/tools/AnimeStudio/AnimeStudio.GUI.exe',
                'eff_addon_path': 'D:/tools/EFF_Blender',
                'xxmi_launcher_path': 'D:/tools/XXMI/XXMI Launcher.exe',
                'be_launcher_path': 'D:/tools/BEM/Better Endfield.exe',
                'bem_dir': 'D:/tools/BEM/custom-model',
            }
            with _patch_env(**{DATA_ROOT_ENV: str(root)}):
                result = registry['settings.set'](ctx, {'patch': patch})
                settings_file = root / 'work' / 'config' / 'gui-settings.json'
                self.assertTrue(settings_file.is_file())
                stored = json.loads(settings_file.read_text(encoding='utf-8'))
            self.assertNotIn('unknownKeys', result)
            for key, value in patch.items():
                self.assertEqual(stored[key], value)

    def test_save_settings_is_atomic_and_roundtrips(self):
        import json
        import studio.core.settings as core_settings
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / 'work' / 'config' / 'gui-settings.json'
            core_settings.save_settings({'theme': 'dark', 'nested': {'a': [1, 2]}}, target)
            self.assertTrue(target.is_file())
            self.assertFalse(target.with_name(target.name + '.tmp').exists())
            loaded = core_settings.load_settings(target)
            self.assertEqual(loaded['theme'], 'dark')
            self.assertEqual(loaded['nested']['a'], [1, 2])
            # Encoding sanity: utf-8 without bom issues, non-ascii survives.
            core_settings.save_settings({'language': 'zh-CN', 'name': '梨诺'}, target)
            raw = json.loads(target.read_text(encoding='utf-8'))
            self.assertEqual(raw['name'], '梨诺')


if __name__ == '__main__':
    unittest.main()
