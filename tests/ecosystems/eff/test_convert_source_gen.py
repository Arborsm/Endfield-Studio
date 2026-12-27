"""Regression tests for official EFF source generation and frozen studio package paths."""
import errno
import os
from pathlib import Path
import stat
import sys
import tempfile
import types
import unittest
from unittest import mock
import xml.etree.ElementTree as ET

from tests import _bootstrap  # noqa: F401


class GenerateEffSourceTest(unittest.TestCase):
    def test_default_workspace_resolves_without_name_error(self):
        """Regression: the implicit animestudio-workspace fallback used a bare
        ``DATA`` global that only exists inside convert.main(), so source
        generation crashed with `name 'DATA' is not defined` whenever a mod
        needed an official .eff source generated (workspace=None)."""
        from studio.cli.convert import generate_eff_source

        with tempfile.TemporaryDirectory() as td:
            os.environ['EFMI2EFF_DATA_ROOT'] = td
            target = Path(td) / 'target'
            try:
                generate_eff_source(
                    Path('x') / 'animestudio',
                    Path('x') / 'game',
                    'p.eff',
                    target,
                    Path(td) / 'work',
                    log=Path(td) / 'conv.log',
                    dry=True,
                )
            except NameError as exc:
                self.fail(f'generate_eff_source raised {exc}')
            self.assertEqual(target, Path(td) / 'target')

    def test_source_gen_uses_short_temp_staging_autoheals_legacy_and_cleans_on_failure(self):
        """Regression: nesting staging under work/jobs/convert/<long-mod>/source-generation/<stem>
        pushed mod.ini past Windows MAX_PATH (260 chars), causing both 'did not produce
        expected source package' and subsequent [WinError 145] retry failures."""
        from studio.ecosystems.eff.source_gen import generate_eff_source

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            long_work = (
                td_path
                / 'work'
                / 'convert'
                / 'Zhuang_Fangyi_Silent_Benediction_ALPHA-14_Ver_Extra_Long_Mod_Name'
            )
            prefab = (
                'assets/beyond/dynamicassets/gameplay/actors/postmodels/characters/'
                'chr_0030_zhuangfy_postmodel.prefab'
            )
            legacy = long_work / 'source-generation' / 'chr_0030_zhuangfy_postmodel' / 'assets' / 'leftover'
            legacy.mkdir(parents=True)
            (legacy / 'stale.txt').write_text('stale', encoding='utf-8')

            target = td_path / 'inputs' / 'eff-character-sources' / 'chr_0030_zhuangfy_postmodel.eff'
            ws = td_path / 'ws'
            seen_staging: list[Path] = []

            def failing_cli(exe, args, log_p, dry=False, **kwargs):
                del exe, log_p, dry, kwargs
                staging_arg = Path(args[4])
                seen_staging.append(staging_arg)
                (staging_arg / 'partial').mkdir(parents=True, exist_ok=True)
                (staging_arg / 'partial' / 'dump.bin').write_bytes(b'x')
                raise RuntimeError('simulated export crash')

            with (
                mock.patch.dict(os.environ, {'EFMI2EFF_DATA_ROOT': str(td_path)}),
                mock.patch('studio.ecosystems.eff.source_gen.index_recently_verified', return_value=True),
                mock.patch('studio.ecosystems.eff.source_gen.pc.NATIVE_WINDOWS', False),
                mock.patch('studio.ecosystems.eff.source_gen.run_windows_tool', side_effect=failing_cli),
            ):
                with self.assertRaisesRegex(RuntimeError, 'simulated export crash'):
                    generate_eff_source(
                        td_path / 'AnimeStudio.GUI.exe',
                        td_path / 'EndfieldGame',
                        prefab,
                        target,
                        long_work,
                        td_path / 'source-generation.log',
                        workspace=ws,
                        root=td_path,
                    )

            self.assertEqual(len(seen_staging), 1)
            # Staging must NOT live inside the deeply-nested conversion work folder.
            self.assertNotIn(str(long_work.resolve()), str(seen_staging[0].resolve()))
            # Staging must be cleaned up even when AnimeStudio fails mid-export.
            self.assertFalse(seen_staging[0].exists())
            # Legacy leftover source-generation directory must be auto-healed.
            self.assertFalse((long_work / 'source-generation').exists())

    def test_source_gen_inproc_windows_exports_to_flat_pkg_dir(self):
        """On Windows in-process export, ExportOne must receive a flat staging/pkg path
        instead of nesting the ~98-char assets/beyond/... prefab hierarchy."""
        from studio.ecosystems.eff.source_gen import generate_eff_source

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            prefab = (
                'assets/beyond/dynamicassets/gameplay/actors/postmodels/characters/'
                'chr_0030_zhuangfy_postmodel.prefab'
            )
            target = td_path / 'out' / 'chr_0030_zhuangfy_postmodel.eff'
            work = td_path / 'work' / 'Very_Long_Mod_Folder_Name_Here'
            seen_pkg_dirs: list[Path] = []

            class FakeExporter:
                def export_prefab_package(self, prefab_arg: str, package_dir: Path) -> None:
                    self.prefab_arg = prefab_arg
                    seen_pkg_dirs.append(Path(package_dir))
                    Path(package_dir).mkdir(parents=True, exist_ok=True)
                    (Path(package_dir) / 'mod.ini').write_text('[Prefab]\n', encoding='utf-8')

            fake_mod = types.ModuleType('studio.core.endfield_exporter')
            fake_mod.endfield_exporter = lambda *_a, **_kw: FakeExporter()  # type: ignore[attr-defined]

            with (
                mock.patch.dict(os.environ, {'EFMI2EFF_DATA_ROOT': str(td_path)}),
                mock.patch.dict(sys.modules, {'studio.core.endfield_exporter': fake_mod}),
                mock.patch('studio.ecosystems.eff.source_gen.index_recently_verified', return_value=True),
                mock.patch('studio.ecosystems.eff.source_gen.pc.NATIVE_WINDOWS', True),
                mock.patch('studio.ecosystems.eff.source_gen.run_windows_tool') as cli_mock,
            ):
                produced = generate_eff_source(
                    td_path / 'AnimeStudio.GUI.exe',
                    td_path / 'EndfieldGame',
                    prefab,
                    target,
                    work,
                    td_path / 'source-generation.log',
                    workspace=td_path / 'ws',
                    root=td_path,
                )

            cli_mock.assert_not_called()
            self.assertEqual(produced, target.resolve())
            self.assertTrue((target / 'mod.ini').is_file())
            self.assertEqual(len(seen_pkg_dirs), 1)
            self.assertEqual(seen_pkg_dirs[0].name, 'pkg')
            self.assertNotIn('dynamicassets', str(seen_pkg_dirs[0]))
            self.assertFalse(seen_pkg_dirs[0].parent.exists())


class WindowsFsUtilsTest(unittest.TestCase):
    def test_win_long_path_rules(self):
        from studio.core.fs_utils import win_long_path

        short = r'C:\Users\NEAL\temp'
        self.assertEqual(win_long_path(short, is_windows=False), short)
        self.assertEqual(win_long_path(short, force=False, is_windows=True), short)
        self.assertEqual(win_long_path(short, force=True, is_windows=True), r'\\?\C:\Users\NEAL\temp')

        deep = 'C:\\Users\\NEAL\\' + ('a' * 240)
        self.assertEqual(win_long_path(deep, force=False, is_windows=True), '\\\\?\\' + deep)

        unc = r'\\server\share\dir\sub'
        self.assertEqual(
            win_long_path(unc, force=True, is_windows=True),
            r'\\?\UNC\server\share\dir\sub',
        )
        already = r'\\?\C:\already\prefixed'
        self.assertEqual(win_long_path(already, force=True, is_windows=True), already)

    def test_safe_rmtree_clears_readonly_and_retries_transient_enotempty(self):
        from studio.core.fs_utils import safe_rmtree

        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / 'tree'
            nested = root / 'sub'
            nested.mkdir(parents=True)
            ro_file = nested / 'locked.txt'
            ro_file.write_text('hello', encoding='utf-8')
            os.chmod(ro_file, stat.S_IREAD)

            real_rmtree = __import__('shutil').rmtree
            calls = {'n': 0}

            def flaky_rmtree(p, **kw):
                calls['n'] += 1
                if calls['n'] == 1:
                    raise OSError(errno.ENOTEMPTY, 'Directory not empty', str(p))
                return real_rmtree(p, **kw)

            with mock.patch('studio.core.fs_utils.shutil.rmtree', side_effect=flaky_rmtree):
                removed = safe_rmtree(root, retries=3, retry_delay=0.001)

            self.assertTrue(removed)
            self.assertFalse(root.exists())
            self.assertEqual(calls['n'], 2)

    def test_safe_move_dir_handles_cross_device_atomically(self):
        from studio.core.fs_utils import safe_move_dir

        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / 'src_pkg'
            (src / 'textures').mkdir(parents=True)
            (src / 'mod.ini').write_text('[Prefab]\n', encoding='utf-8')
            (src / 'textures' / 'a.png').write_bytes(b'png')
            dst = Path(td) / 'dst' / 'chr.eff'

            real_rename = os.rename
            first_call = {'done': False}

            def cross_dev_rename(a, b):
                if not first_call['done']:
                    first_call['done'] = True
                    raise OSError(errno.EXDEV, 'Invalid cross-device link')
                return real_rename(a, b)

            with mock.patch('studio.core.fs_utils.os.rename', side_effect=cross_dev_rename):
                out = safe_move_dir(src, dst)

            self.assertEqual(out, dst)
            self.assertTrue((dst / 'mod.ini').is_file())
            self.assertTrue((dst / 'textures' / 'a.png').is_file())
            self.assertFalse(src.exists())

    def test_windows_longpath_manifest_is_valid_xml(self):
        manifest = Path(__file__).resolve().parents[3] / 'packaging' / 'windows-longpath.manifest'
        self.assertTrue(manifest.is_file())
        tree = ET.parse(manifest)
        elems = [
            el for el in tree.getroot().iter()
            if el.tag.endswith('longPathAware')
        ]
        self.assertEqual(len(elems), 1)
        self.assertEqual((elems[0].text or '').strip().lower(), 'true')


class ExposeDiskStudioPackageTest(unittest.TestCase):
    def test_frozen_studio_package_gains_disk_submodule_path(self):
        """Regression: inside the PyInstaller-frozen backend, ``studio`` is
        already in sys.modules with a bundle-internal __path__ that lacks
        ``pipeline/``. run_python_script/run_blender_script must extend that
        __path__ with the on-disk studio/ dir or `import studio.pipeline`
        dies with 'No module named 'studio.pipeline''."""
        import sys
        import types
        from studio.cli import convert

        frozen_pkg = types.ModuleType('studio')
        frozen_pkg.__path__ = ['/frozen/_internal/studio']
        real_pkg = sys.modules.get('studio')
        sys.modules['studio'] = frozen_pkg
        try:
            convert._expose_disk_studio_package()
            self.assertIn(str(convert.ROOT / 'studio'), list(frozen_pkg.__path__))
        finally:
            if real_pkg is not None:
                sys.modules['studio'] = real_pkg
            else:
                sys.modules.pop('studio', None)

    def test_nested_pipeline_packages_resolve_from_disk_before_frozen_bundle(self):
        """Regression: PyInstaller may contain studio.pipeline.efmi while still
        lacking helper modules imported only by loose pipeline scripts.  The
        exposed disk tree must win for nested packages, not just ``studio``."""
        import importlib
        import sys
        import types
        from studio.cli import convert

        sentinel = object()
        module_names = (
            'studio',
            'studio.pipeline',
            'studio.pipeline.efmi',
            'studio.pipeline.efmi.boss_palettes',
        )
        saved_modules = {name: sys.modules.get(name, sentinel) for name in module_names}
        old_root = convert.ROOT
        test_root = None

        class FrozenLoader:
            def create_module(self, spec):
                return None

            def exec_module(self, module):
                module.__path__ = ['/frozen/studio/pipeline']

        class FrozenFinder:
            def find_spec(self, fullname, path=None, target=None):
                if fullname != 'studio.pipeline':
                    return None
                return importlib.machinery.ModuleSpec(fullname, FrozenLoader(), is_package=True)

        frozen_finder = FrozenFinder()
        try:
            with tempfile.TemporaryDirectory() as td:
                test_root = Path(td).resolve()
                studio_dir = test_root / 'studio'
                pipeline_dir = studio_dir / 'pipeline'
                efmi_dir = pipeline_dir / 'efmi'
                efmi_dir.mkdir(parents=True)
                for package_dir in (studio_dir, pipeline_dir, efmi_dir):
                    (package_dir / '__init__.py').write_text('', encoding='utf-8')
                (efmi_dir / 'boss_palettes.py').write_text("marker = 'disk'\n", encoding='utf-8')

                convert.ROOT = test_root
                for name in module_names:
                    sys.modules.pop(name, None)
                frozen_studio = types.ModuleType('studio')
                frozen_studio.__path__ = ['/frozen/studio']
                frozen_efmi = types.ModuleType('studio.pipeline.efmi')
                frozen_efmi.__path__ = ['/frozen/studio/pipeline/efmi']
                sys.modules['studio'] = frozen_studio
                sys.modules['studio.pipeline.efmi'] = frozen_efmi
                sys.meta_path.insert(0, frozen_finder)
                try:
                    convert._expose_disk_studio_package()
                    self.assertIn(str(efmi_dir), list(frozen_efmi.__path__))
                    pipeline = importlib.import_module('studio.pipeline')
                    self.assertEqual(Path(pipeline.__file__).resolve(), (pipeline_dir / '__init__.py').resolve())
                    leaf = importlib.import_module('studio.pipeline.efmi.boss_palettes')
                    self.assertEqual(leaf.marker, 'disk')
                finally:
                    if frozen_finder in sys.meta_path:
                        sys.meta_path.remove(frozen_finder)
        finally:
            convert.ROOT = old_root
            sys.meta_path[:] = [
                finder for finder in sys.meta_path
                if not isinstance(finder, convert._StudioDiskFirstFinder)
            ]
            if test_root is not None:
                root_value = str(test_root)
                while root_value in sys.path:
                    sys.path.remove(root_value)
            for name, old_module in saved_modules.items():
                if old_module is sentinel:
                    sys.modules.pop(name, None)
                else:
                    sys.modules[name] = old_module


if __name__ == '__main__':
    unittest.main()
