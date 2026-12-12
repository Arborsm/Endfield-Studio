"""Dependency installation integrity and Blender support-file validation tests."""
from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import _bootstrap  # noqa: F401
from studio.deps import constants as deps_constants
from studio.deps.resolver import DependencyResolver
from studio.version import SWITCHER_VERSION


def _write_zip(path: Path, files: dict[str, bytes]) -> None:
    with zipfile.ZipFile(path, 'w') as zf:
        for name, data in files.items():
            zf.writestr(name, data)


def _blender_tree(root: Path) -> None:
    (root / 'blender.exe').write_bytes(b'exe')
    for rel in (
        '5.2/scripts/modules/addon_utils.py',
        '5.2/datafiles/fonts/Inter.woff2',
        '5.2/python/bin/python.exe',
        '5.2/python/DLLs/unicodedata.pyd',
    ):
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b'x')


class BlenderIntegrityTests(unittest.TestCase):
    def test_blender_python_smoke_prefers_fast_embedded_interpreter(self):
        with tempfile.TemporaryDirectory() as tmp:
            install = Path(tmp) / 'blender'
            install.mkdir()
            _blender_tree(install)
            exe = install / 'blender.exe'
            completed = SimpleNamespace(returncode=0, stdout='EFMI_BLENDER_PY_OK\n')
            with mock.patch('studio.deps.detection.subprocess.run', return_value=completed) as run:
                self.assertIsNone(DependencyResolver.blender_python_error(exe))
            cmd = run.call_args.args[0]
            self.assertEqual(Path(cmd[0]), install / '5.2' / 'python' / 'bin' / 'python.exe')
            self.assertNotEqual(Path(cmd[0]), exe)
            self.assertLessEqual(run.call_args.kwargs['timeout'], 8)

    def test_validate_blender_caches_deterministic_result(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            resolver = DependencyResolver(base, interactive=False, assume_yes=True, allow_download=False)
            install = base / 'blender-cache-one'
            install.mkdir()
            _blender_tree(install)
            exe = install / 'blender.exe'
            with mock.patch.object(DependencyResolver, 'blender_version', return_value=(5, 2, 5)) as ver,                     mock.patch.object(DependencyResolver, 'blender_python_error', return_value=None) as smoke:
                first = resolver.validate_blender(exe)
                second = resolver.validate_blender(exe)
            self.assertEqual(first, second)
            self.assertEqual(first[0], (5, 2, 5))
            self.assertEqual(ver.call_count, 1)
            self.assertEqual(smoke.call_count, 1)

    def test_validate_blender_cache_invalidates_on_file_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            resolver = DependencyResolver(base, interactive=False, assume_yes=True, allow_download=False)
            install = base / 'blender-cache-two'
            install.mkdir()
            _blender_tree(install)
            exe = install / 'blender.exe'
            with mock.patch.object(DependencyResolver, 'blender_version', return_value=(5, 2, 5)) as ver,                     mock.patch.object(DependencyResolver, 'blender_python_error', return_value=None):
                resolver.validate_blender(exe)
                pyd = install / '5.2' / 'python' / 'DLLs' / 'unicodedata.pyd'
                pyd.write_bytes(b'changed-payload')
                resolver.validate_blender(exe)
            self.assertEqual(ver.call_count, 2)

    def test_validate_blender_disk_cache_survives_process_cache_clear(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            resolver = DependencyResolver(base, interactive=False, assume_yes=True, allow_download=False)
            install = base / 'blender-cache-disk'
            install.mkdir()
            _blender_tree(install)
            exe = install / 'blender.exe'
            with mock.patch.object(DependencyResolver, 'blender_version', return_value=(5, 2, 5)) as ver,                     mock.patch.object(DependencyResolver, 'blender_python_error', return_value=None) as smoke:
                first = resolver.validate_blender(exe)
                self.assertEqual(ver.call_count, 1)
                from studio.deps.detection import _BLENDER_CHECK_CACHE
                _BLENDER_CHECK_CACHE.clear()
                second = resolver.validate_blender(exe)
            self.assertEqual(first, second)
            self.assertEqual(ver.call_count, 1)
            self.assertEqual(smoke.call_count, 1)

    def test_validate_blender_does_not_cache_transient_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            resolver = DependencyResolver(base, interactive=False, assume_yes=True, allow_download=False)
            install = base / 'blender-cache-three'
            install.mkdir()
            _blender_tree(install)
            exe = install / 'blender.exe'
            with mock.patch.object(DependencyResolver, 'blender_version', return_value=None) as ver:
                resolver.validate_blender(exe)
                resolver.validate_blender(exe)
            self.assertEqual(ver.call_count, 2)

    def test_usable_blender_rejects_partial_portable_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            resolver = DependencyResolver(base, interactive=False, assume_yes=True, allow_download=False)
            install = base / 'blender'
            install.mkdir()
            _blender_tree(install)
            exe = install / 'blender.exe'
            with (
                mock.patch.object(
                    DependencyResolver, 'blender_version', return_value=(5, 2, 5)
                ),
                mock.patch.object(
                    DependencyResolver, 'blender_python_error', return_value=None
                ),
            ):
                self.assertTrue(resolver.usable_blender(exe))
                (install / '5.2' / 'python' / 'DLLs' / 'unicodedata.pyd').unlink()
                self.assertFalse(resolver.usable_blender(exe))

    def test_switcher_probe_compares_embedded_versions(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            bundled = base / 'plugins' / 'eff-mod-switcher' / 'bin' / 'eff_mod_switcher.dll'
            bundled.parent.mkdir(parents=True)
            bundled.write_bytes(b'bundled\0EFF_MOD_SWITCHER_VERSION=1.1.2\0')
            game = base / 'game'
            plugin = game / 'plugin'
            plugin.mkdir(parents=True)
            (game / 'Endfield.exe').write_bytes(b'MZ')
            (game / 'Endfield_Data').mkdir()
            installed = plugin / 'eff_mod_switcher.dll'
            installed.write_bytes(b'installed\0EFF_MOD_SWITCHER_VERSION=1.1.1\0')

            resolver = DependencyResolver(base, interactive=False, assume_yes=True, allow_download=False)
            sw = resolver.probe_all(explicit_game=str(game))['eff_switcher']
            self.assertEqual(sw['version'], '1.1.1')
            self.assertEqual(sw['bundled_version'], '1.1.2')
            self.assertTrue(sw['needs_update'])
            self.assertFalse(sw['ok'])

            installed.write_bytes(b'installed\0EFF_MOD_SWITCHER_VERSION=1.1.3\0')
            sw = resolver.probe_all(explicit_game=str(game))['eff_switcher']
            self.assertEqual(sw['version'], '1.1.3')
            self.assertFalse(sw['needs_update'])
            self.assertTrue(sw['ok'])

    def test_read_switcher_version_marker(self):
        with tempfile.TemporaryDirectory() as tmp:
            dll = Path(tmp) / 'eff_mod_switcher.dll'
            dll.write_bytes(b'abc\0EFF_MOD_SWITCHER_VERSION=1.2.3\0def')
            self.assertEqual(DependencyResolver.read_switcher_version(dll), '1.2.3')
            dll.write_bytes(b'no marker')
            self.assertEqual(DependencyResolver.read_switcher_version(dll), '')

    def test_switcher_version_generation_matches_studio_constant(self):
        repo = Path(__file__).resolve().parents[1]
        script = repo / 'plugins' / 'eff-mod-switcher' / 'generate_version.py'
        spec = importlib.util.spec_from_file_location('generate_switcher_version', script)
        self.assertIsNotNone(spec)
        self.assertIsNotNone(spec.loader)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            version_py = root / 'version.py'
            version_py.write_text(f"SWITCHER_VERSION = '{SWITCHER_VERSION}'\n", encoding='utf-8')
            out_dir = root / 'bin'
            with (
                mock.patch.object(module, 'VERSION_PY', version_py),
                mock.patch.object(module, 'OUT_DIR', out_dir),
            ):
                self.assertEqual(module.main(), 0)
            header = (out_dir / 'switcher_version.h').read_text(encoding='utf-8')
            resource = (out_dir / 'version.rc').read_text(encoding='utf-8')
            self.assertIn(f'#define EFF_MOD_SWITCHER_VERSION "{SWITCHER_VERSION}"', header)
            self.assertIn('VALUE "OriginalFilename", "eff_mod_switcher.dll\\0"', resource)

    def test_switcher_resolves_bundled_dll_and_icons_from_resource_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_dir = root / 'appdata' / 'data'
            res_dir = root / 'install'
            data_dir.mkdir(parents=True)
            bundled = res_dir / 'plugins' / 'eff-mod-switcher' / 'bin' / 'eff_mod_switcher.dll'
            bundled.parent.mkdir(parents=True)
            bundled.write_bytes(b'bundled\0EFF_MOD_SWITCHER_VERSION=1.1.4\0')
            icons = res_dir / 'assets' / 'character_icons'
            icons.mkdir(parents=True)
            (icons / 'ardelia.png').write_bytes(b'\x89PNG')
            game = root / 'game'
            (game / 'Endfield_Data').mkdir(parents=True)
            (game / 'Endfield.exe').write_bytes(b'MZ')

            resolver = DependencyResolver(
                data_dir,
                interactive=False,
                assume_yes=True,
                allow_download=False,
                resource_root=res_dir,
            )
            self.assertEqual(resolver.find_bundled_switcher_dll(), bundled.resolve())
            self.assertEqual(resolver.find_bundled_character_icons(), icons.resolve())
            sw = resolver.probe_all(explicit_game=str(game))['eff_switcher']
            self.assertTrue(sw['installable'])
            self.assertEqual(sw['bundled_version'], '1.1.4')

            dst = resolver.install_eff_switcher(str(game))
            self.assertTrue(dst.is_file())
            self.assertTrue((game / 'plugin' / 'eff_mod_switcher_icons' / 'ardelia.png').is_file())

    def test_install_archive_replaces_atomically_without_copying_staging_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            resolver = DependencyResolver(base, interactive=False, assume_yes=True, allow_download=False)
            install = base / 'dependencies' / 'blender'
            install.mkdir(parents=True)
            (install / 'old.txt').write_text('old', encoding='utf-8')
            archive = base / 'blender.zip'
            _write_zip(archive, {
                'blender-5.2.5-windows-x64/blender.exe': b'exe',
                'blender-5.2.5-windows-x64/5.2/python/DLLs/unicodedata.pyd': b'pyd',
            })

            resolver.install_archive('Blender', archive, install, 'blender.exe')

            self.assertFalse((install / 'old.txt').exists())
            self.assertEqual((install / 'blender.exe').read_bytes(), b'exe')
            self.assertEqual((install / '5.2' / 'python' / 'DLLs' / 'unicodedata.pyd').read_bytes(), b'pyd')
            self.assertFalse((install.parent / 'blender.extracting').exists())
            self.assertFalse(list(install.parent.glob('blender.replaced-*')))

    def test_install_archive_restores_previous_tree_when_rename_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            resolver = DependencyResolver(base, interactive=False, assume_yes=True, allow_download=False)
            install = base / 'dependencies' / 'blender'
            install.mkdir(parents=True)
            (install / 'old.txt').write_text('old', encoding='utf-8')
            archive = base / 'blender.zip'
            _write_zip(archive, {'pkg/blender.exe': b'exe'})

            original_rename = Path.rename

            def flaky_rename(self, target):
                if self.name == 'pkg':
                    raise OSError('simulated rename failure')
                return original_rename(self, target)

            with mock.patch.object(Path, 'rename', flaky_rename):
                with self.assertRaises(OSError):
                    resolver.install_archive('Blender', archive, install, 'blender.exe')

            self.assertEqual((install / 'old.txt').read_text(encoding='utf-8'), 'old')
            self.assertFalse((install / 'blender.exe').exists())
            self.assertFalse((install.parent / 'blender.extracting').exists())
            self.assertFalse(list(install.parent.glob('blender.replaced-*')))


def _write_addon_tree(parent: Path, version: tuple[int, int, int], *, complete: bool = True) -> Path:
    addon = parent / 'EFF_Blender'
    (addon / 'nativepack').mkdir(parents=True, exist_ok=True)
    (addon / '__init__.py').write_text(
        'bl_info = {"version": (%d, %d, %d)}\n' % version,
        encoding='utf-8',
    )
    (addon / 'eiem_format.py').write_text('FORMAT = 3\n', encoding='utf-8')
    (addon / 'eiem_native_export.py').write_text('# export\n', encoding='utf-8')
    (addon / 'nativepack' / 'author_source.py').write_text('# source\n', encoding='utf-8')
    if not complete:
        (addon / 'nativepack' / 'author_source.py').unlink()
    return addon


class EffAddonIntegrityTests(unittest.TestCase):
    def test_valid_addon_requires_export_nativepack_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            parent = Path(tmp) / 'addons'
            _write_addon_tree(parent, (0, 50, 43), complete=False)
            self.assertFalse(DependencyResolver.valid_addon_parent(parent))
            self.assertIn('nativepack/author_source.py', DependencyResolver.addon_missing_files(parent))
            _write_addon_tree(parent, (0, 50, 43), complete=True)
            self.assertTrue(DependencyResolver.valid_addon_parent(parent))
            self.assertEqual(DependencyResolver.addon_version(parent), '0.50.43')
            self.assertTrue(DependencyResolver.addon_meets_minimum(parent))

    def _pinned_feed(self, **overrides) -> dict:
        feed = {
            'format': 'EFF_BLENDER_UPDATE/1',
            'revision': deps_constants.EFF_ADDON_REVISION,
            'sha256': deps_constants.EFF_ADDON_SHA256,
            'version': [0, 50, 43],
            'url': deps_constants.EFF_ADDON_URL,
        }
        feed.update(overrides)
        return feed

    def test_resolve_replaces_outdated_user_addon_with_continuous_install(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            old_parent = base / 'user-addons'
            _write_addon_tree(old_parent, (0, 50, 41), complete=True)
            archive = base / 'EFF_Blender_main-new.zip'
            init = b'bl_info = {"version": (0, 50, 43)}\n'
            _write_zip(archive, {
                'EFF_Blender/__init__.py': init,
                'EFF_Blender/eiem_format.py': b'FORMAT = 3\n',
                'EFF_Blender/eiem_native_export.py': b'# export\n',
                'EFF_Blender/nativepack/author_source.py': b'# source\n',
            })
            data_root = base / 'data'
            resolver = DependencyResolver(
                data_root,
                interactive=False,
                assume_yes=True,
                allow_download=True,
            )
            feed = self._pinned_feed()
            with (
                mock.patch.dict('os.environ', {'EFMI_EFF_ADDON': str(old_parent)}),
                mock.patch.object(DependencyResolver, 'fetch_continuous_eff_addon', return_value=feed),
                mock.patch.object(DependencyResolver, 'download', return_value=archive) as download,
            ):
                resolved = resolver.resolve_eff_addon()
            expected = data_root.resolve() / 'dependencies' / 'addon-scripts' / 'addons'
            self.assertEqual(resolved, expected)
            self.assertEqual(download.call_count, 1)
            installed = expected / 'EFF_Blender'
            self.assertTrue((installed / 'nativepack' / 'author_source.py').is_file())
            self.assertEqual(DependencyResolver.addon_version(expected), '0.50.43')
            self.assertEqual(
                json.loads((installed / '.version.json').read_text(encoding='utf-8'))['revision'],
                deps_constants.EFF_ADDON_REVISION,
            )
            download.assert_called_once_with(
                'EFF_Blender v0.50.43 (%s)' % deps_constants.EFF_ADDON_REVISION[:8],
                deps_constants.EFF_ADDON_URL,
                sha256=deps_constants.EFF_ADDON_SHA256,
            )

    def test_pinned_addon_refuses_a_feed_that_is_not_the_pinned_build(self):
        newer = 'f' * 40
        for label, overrides, message in (
            ('revision', {'revision': newer, 'url': deps_constants.EFF_ADDON_URL.replace(deps_constants.EFF_ADDON_REVISION, newer)}, 'pinned to'),
            ('sha256', {'sha256': 'c' * 64}, 'pinned archive SHA256'),
        ):
            with self.subTest(field=label), tempfile.TemporaryDirectory() as tmp:
                resolver = DependencyResolver(Path(tmp) / 'data', interactive=False, assume_yes=True, allow_download=True)
                with (
                    mock.patch.object(DependencyResolver, 'fetch_continuous_eff_addon', return_value=self._pinned_feed(**overrides)),
                    mock.patch.object(DependencyResolver, 'download') as download,
                ):
                    with self.assertRaisesRegex(RuntimeError, message):
                        resolver.resolve_eff_addon()
                download.assert_not_called()
                self.assertFalse((resolver.deps_dir / 'addon-scripts' / 'addons' / 'EFF_Blender').exists())


if __name__ == '__main__':
    unittest.main()
