"""Cross-platform host/Wine bridge tests.

These run on every host: on Windows the Wine branches are skipped, on Linux they
exercise path translation, command construction and game discovery against a
synthetic Wine prefix, so CI never needs Wine installed.
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path, PurePosixPath
from unittest import mock

from tests import _bootstrap  # noqa: F401

from studio import platform_compat as pc


def _write_fake_pe(path: Path, extra: bytes = b'') -> Path:
    """Create a minimal file with a valid PE header (enough for is_pe)."""
    head = b'MZ' + b'\x00' * 0x3a + (0x40).to_bytes(4, 'little')
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(head + b'PE\x00\x00' + extra)
    return path


class _FakePrefixCase(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.tmp = Path(self._td.name)
        self.prefix = self.tmp / 'prefix'
        (self.prefix / 'drive_c').mkdir(parents=True)
        dosdevices = self.prefix / 'dosdevices'
        dosdevices.mkdir()
        try:
            os.symlink('../drive_c', dosdevices / 'c:')
            os.symlink('/', dosdevices / 'z:')
            os.symlink(str(self.tmp), dosdevices / 'x:')
        except OSError:
            # Windows refuses symlinks without Developer Mode/elevation.  The
            # drive-map code falls back to ``drive_c`` for C:, and the tests
            # that need Z:/X: translation are POSIX-only anyway.
            pass
        pc.clear_caches()
        self.addCleanup(pc.clear_caches)


class PeDetectionTests(unittest.TestCase):
    def test_detects_pe_and_rejects_scripts(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pe = _write_fake_pe(Path(td) / 'tool.exe')
            txt = Path(td) / 'tool.sh'
            txt.write_text('#!/bin/sh\nexit 0\n', encoding='utf-8')
            self.assertTrue(pc.is_pe(pe))
            self.assertFalse(pc.is_pe(txt))
            self.assertFalse(pc.is_pe(Path(td) / 'missing.exe'))
            self.assertFalse(pc.is_pe(None))

    def test_requires_wine_only_for_pe_on_non_windows(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pe = _write_fake_pe(Path(td) / 'tool.exe')
            self.assertEqual(pc.requires_wine(pe), not pc.NATIVE_WINDOWS)


class PathTranslationTests(_FakePrefixCase):
    @unittest.skipIf(pc.NATIVE_WINDOWS, 'host-to-Wine translation is a Linux/macOS concern')
    def test_drive_c_paths_map_to_c_drive(self) -> None:
        game = self.prefix / 'drive_c' / 'Program Files' / 'Hypergryph Launcher' / 'games' / 'Endfield Game'
        game.mkdir(parents=True)
        self.assertEqual(
            pc.to_windows_path(game, prefix=self.prefix),
            'C:\\Program Files\\Hypergryph Launcher\\games\\Endfield Game',
        )

    @unittest.skipIf(pc.NATIVE_WINDOWS, 'host-to-Wine translation is a Linux/macOS concern')
    def test_outside_paths_map_through_z_or_extra_drive(self) -> None:
        target = self.tmp / 'work' / 'job.json'
        target.parent.mkdir(parents=True)
        target.write_text('{}', encoding='utf-8')
        translated = pc.to_windows_path(target, prefix=self.prefix)
        self.assertTrue(translated.startswith(('Z:', 'X:')), translated)
        self.assertEqual(pc.to_host_path(translated, prefix=self.prefix), target.resolve())

    def test_windows_paths_pass_through(self) -> None:
        self.assertEqual(pc.to_windows_path('Z:/tmp/a b.json'), 'Z:\\tmp\\a b.json')
        self.assertEqual(pc.to_windows_path('C:\\Games\\x'), 'C:\\Games\\x')

    def test_translate_arg_leaves_flags_and_vfs_paths_alone(self) -> None:
        self.assertEqual(pc.translate_arg('--update-eff-index'), '--update-eff-index')
        self.assertEqual(pc.translate_arg('-b'), '-b')
        self.assertEqual(pc.translate_arg('0,1,2,3'), '0,1,2,3')
        self.assertEqual(pc.translate_arg('assets/beyond/actor.prefab'), 'assets/beyond/actor.prefab')
        if not pc.NATIVE_WINDOWS:
            absolute = str(self.tmp / 'out dir')
            self.assertEqual(
                pc.to_host_path(pc.translate_arg(absolute, prefix=self.prefix), prefix=self.prefix).resolve(),
                Path(absolute).resolve(),
            )


class ToolCommandTests(_FakePrefixCase):
    def setUp(self) -> None:
        super().setUp()
        self.wine = self.tmp / 'bin' / 'wine'
        self.wine.parent.mkdir(parents=True)
        self.wine.write_text('#!/bin/sh\nexit 0\n', encoding='utf-8')
        self.wine.chmod(0o755)

    def test_native_tool_runs_directly(self) -> None:
        native = self.tmp / 'tool.sh'
        native.write_text('#!/bin/sh\nexit 0\n', encoding='utf-8')
        native.chmod(0o755)
        argv, _env = pc.tool_command(native, ['--version'])
        self.assertEqual(argv, [str(native), '--version'])

    @unittest.skipIf(pc.NATIVE_WINDOWS, 'Wine is a Linux/macOS concern')
    def test_pe_runs_through_wine_with_translated_args(self) -> None:
        exe = _write_fake_pe(self.tmp / 'tools' / 'texconv.exe')
        out_dir = self.tmp / 'out'
        out_dir.mkdir()
        with mock.patch.dict(os.environ, {'EFMI_WINE': str(self.wine), 'WINEPREFIX': str(self.prefix)}):
            argv, env = pc.tool_command(exe, ['-o', out_dir, '--flag'], prefix=self.prefix)
        self.assertEqual(argv[0], str(self.wine))
        self.assertEqual(argv[1], pc.to_windows_path(exe, prefix=self.prefix))
        self.assertEqual(argv[2], '-o')
        self.assertEqual(argv[3], pc.to_windows_path(out_dir, prefix=self.prefix))
        self.assertEqual(argv[4], '--flag')
        self.assertEqual(env['WINEPREFIX'], str(self.prefix))
        self.assertIn('WINEFSYNC', env)

    @unittest.skipIf(pc.NATIVE_WINDOWS, 'Wine is a Linux/macOS concern')
    def test_missing_wine_is_reported_clearly(self) -> None:
        exe = _write_fake_pe(self.tmp / 'tools' / 'texconv.exe')
        with mock.patch.dict(os.environ, {'EFMI_WINE': str(self.tmp / 'no-wine')}):
            with mock.patch.object(pc.shutil, 'which', return_value=None):
                with self.assertRaises(pc.WineUnavailableError) as ctx:
                    pc.tool_command(exe)
        self.assertIn(pc.WINE_ENV, str(ctx.exception))

    @unittest.skipIf(pc.NATIVE_WINDOWS, 'Wine is a Linux/macOS concern')
    def test_run_tool_executes_fake_wine(self) -> None:
        exe = _write_fake_pe(self.tmp / 'tools' / 'texconv.exe')
        with mock.patch.dict(os.environ, {'EFMI_WINE': str(self.wine), 'WINEPREFIX': str(self.prefix)}):
            cp = pc.run_tool(exe, ['-h'], capture=True)
        self.assertEqual(cp.returncode, 0)


class BlenderBridgeTests(_FakePrefixCase):
    def setUp(self) -> None:
        super().setUp()
        self.wine = self.tmp / 'bin' / 'wine'
        self.wine.parent.mkdir(parents=True)
        self.wine.write_text('#!/bin/sh\nexit 0\n', encoding='utf-8')
        self.wine.chmod(0o755)
        self.blender = _write_fake_pe(self.tmp / 'blender' / 'blender.exe')
        self.bridge = pc.BlenderBridge(self.blender, prefix=self.prefix)

    def test_export_capability(self) -> None:
        self.assertTrue(self.bridge.export_capable)
        self.assertEqual(self.bridge.uses_wine, not pc.NATIVE_WINDOWS)
        if not pc.NATIVE_WINDOWS:
            native = self.tmp / 'blender-native'
            native.write_bytes(b'\x7fELF' + b'\x00' * 128)
            self.assertFalse(pc.BlenderBridge(native).export_capable)

    def test_command_has_bridge_contract(self) -> None:
        script = self.tmp / 'pipeline' / 'stage.py'
        script.parent.mkdir()
        script.write_text('print(1)', encoding='utf-8')
        blend = self.tmp / 'work' / 'scene.blend'
        blend.parent.mkdir()
        blend.write_bytes(b'BLENDER')
        with mock.patch.dict(os.environ, {'EFMI_WINE': str(self.wine), 'WINEPREFIX': str(self.prefix)}):
            argv, _env = self.bridge.command(script, ['--lods', '0,1'], blend=blend)
        self.assertIn('-b', argv)
        self.assertIn('--python', argv)
        self.assertIn('--', argv)
        self.assertIn('--lods', argv)
        self.assertIn('0,1', argv)
        self.assertIn(pc.translate_arg(self.tmp / 'pipeline' / 'stage.py', prefix=self.prefix), argv)
        self.assertIn(pc.translate_arg(blend, prefix=self.prefix), argv)
        if not pc.NATIVE_WINDOWS:
            self.assertEqual(argv[0], str(self.wine))

    def test_factory_startup_replaces_blend(self) -> None:
        script = self.tmp / 'stage.py'
        script.write_text('print(1)', encoding='utf-8')
        with mock.patch.dict(os.environ, {'EFMI_WINE': str(self.wine), 'WINEPREFIX': str(self.prefix)}):
            argv, _env = self.bridge.command(script, [], factory=True)
        self.assertIn('--factory-startup', argv)
        self.assertEqual(argv.index('--factory-startup') + 1, argv.index('-noaudio'))

    def test_environment_translates_pipeline_export_paths(self) -> None:
        tools = self.tmp / 'tools-tree'
        addon = self.tmp / 'addon-tree'
        (tools / 'nativepack').mkdir(parents=True)
        addon.mkdir()
        with mock.patch.dict(os.environ, {
            'EFMI_WINE': str(self.wine),
            'WINEPREFIX': str(self.prefix),
            'EFF_RESOURCE_ROOT': str(tools),
            'EFF_ADDON_DIR': str(addon),
            'EFMI2EFF_DATA_ROOT': str(self.tmp / 'data'),
        }):
            env = self.bridge.environment()
        if pc.NATIVE_WINDOWS:
            self.assertEqual(env['EFF_RESOURCE_ROOT'], str(tools))
        else:
            self.assertEqual(env['EFF_RESOURCE_ROOT'], pc.to_windows_path(tools, prefix=self.prefix))
            self.assertEqual(env['EFF_ADDON_DIR'], pc.to_windows_path(addon, prefix=self.prefix))
            self.assertEqual(env['EFMI2EFF_DATA_ROOT'], pc.to_windows_path(self.tmp / 'data', prefix=self.prefix))
            self.assertEqual(env['WINEPREFIX'], str(self.prefix))

    def test_job_file_paths_are_translated(self) -> None:
        out = self.tmp / 'out'
        out.mkdir()
        payload = {
            'mod': str(self.tmp / 'mods' / 'estella'),
            'out': str(out),
            'lods': '0,1,2,3',
            'audit': True,
            'ttl_material_token': 'MaterialM_actor_whiten_cloth_01_1',
            'nested': {'report': str(self.tmp / 'reports' / 'x.json')},
            'list': [str(self.tmp / 'a'), 'flag'],
        }
        job = self.bridge.write_job_file(self.tmp / 'job.json', payload)
        data = json.loads(job.read_text(encoding='utf-8'))
        if pc.NATIVE_WINDOWS:
            self.assertEqual(data['mod'], payload['mod'])
        else:
            self.assertEqual(data['mod'], pc.to_windows_path(payload['mod'], prefix=self.prefix))
            self.assertEqual(data['nested']['report'], pc.to_windows_path(payload['nested']['report'], prefix=self.prefix))
            self.assertEqual(data['list'][0], pc.to_windows_path(payload['list'][0], prefix=self.prefix))
        self.assertEqual(data['lods'], '0,1,2,3')
        self.assertIs(data['audit'], True)
        self.assertEqual(data['ttl_material_token'], payload['ttl_material_token'])
        self.assertEqual(data['list'][1], 'flag')

    def test_copy_json_for_blender_keeps_the_original(self) -> None:
        source = self.tmp / 'slot-map.json'
        source.write_text(json.dumps({'mod_root': str(self.tmp / 'mods' / 'x')}), encoding='utf-8')
        target = self.bridge.copy_json_for_blender(source, self.tmp / 'slot-map.windows.json')
        self.assertEqual(
            json.loads(source.read_text(encoding='utf-8'))['mod_root'],
            str(self.tmp / 'mods' / 'x'),
        )
        copied = json.loads(target.read_text(encoding='utf-8'))['mod_root']
        if pc.NATIVE_WINDOWS:
            self.assertEqual(copied, str(self.tmp / 'mods' / 'x'))
        else:
            self.assertEqual(copied, pc.to_windows_path(self.tmp / 'mods' / 'x', prefix=self.prefix))


class GameDiscoveryTests(_FakePrefixCase):
    def test_looks_like_game_dir(self) -> None:
        game = self.tmp / 'game'
        self.assertFalse(pc.looks_like_game_dir(game))
        game.mkdir()
        (game / 'Endfield.exe').write_bytes(b'MZ')
        self.assertFalse(pc.looks_like_game_dir(game))
        (game / 'Endfield_Data').mkdir()
        self.assertTrue(pc.looks_like_game_dir(game))

    @unittest.skipIf(pc.NATIVE_WINDOWS, 'Wine prefixes are a Linux/macOS concern')
    def test_detects_game_inside_prefix(self) -> None:
        game = (self.prefix / 'drive_c' / 'Program Files' / 'Hypergryph Launcher'
                / 'games' / 'Endfield Game')
        game.mkdir(parents=True)
        (game / 'Endfield.exe').write_bytes(b'MZ')
        (game / 'Endfield_Data').mkdir()
        with mock.patch.dict(os.environ, {'EFMI_WINE_PREFIX': str(self.prefix)}):
            found = dict(pc.detect_wine_game_dirs())
        self.assertIn(game.resolve(), found.values())

    def test_candidates_cover_portable_layouts(self) -> None:
        deps = self.tmp / 'deps'
        (deps / 'blender').mkdir(parents=True)
        _write_fake_pe(deps / 'blender' / 'blender.exe')
        candidates = [Path(p) for p in pc.blender_candidates(deps, self.tmp / 'root')]
        self.assertIn(deps / 'blender' / 'blender.exe', candidates)
        animestudio = pc.animestudio_candidates(deps, self.tmp / 'root')
        self.assertIn(deps / 'animestudio' / 'AnimeStudio.GUI.exe', animestudio)
        addons = [Path(p) for p in pc.addon_parent_candidates(deps, self.tmp / 'root')]
        self.assertIn(deps / 'addon-scripts' / 'addons', addons)
        # An add-on manually copied into a portable Blender install is found too.
        scripts = deps / 'blender' / '5.2' / 'scripts'
        self.assertIn(scripts / 'addons', addons)
        self.assertIn(scripts / 'addons_core', addons)

    def test_eff_addon_dir_candidates_cover_every_install_layout(self) -> None:
        deps = self.tmp / 'deps'
        root = self.tmp / 'root'
        saved = {'eff_addon_path': str(self.tmp / 'custom' / 'EFF_Blender')}
        env = {'EFMI_EFF_ADDON': str(self.tmp / 'from-env'), 'BLENDER_USER_SCRIPTS': ''}
        with mock.patch.dict(pc.os.environ, env, clear=False), \
                mock.patch('studio.core.settings.load_settings', return_value=saved):
            dirs = pc.eff_addon_dir_candidates(deps, root)
        # Env override, then the saved dependency-page path, then the Studio install,
        # then a manually copied add-on in a Blender install.
        self.assertEqual(dirs[0], self.tmp / 'from-env' / 'EFF_Blender')
        self.assertEqual(dirs[1], self.tmp / 'custom' / 'EFF_Blender')
        self.assertEqual(dirs[2], deps / 'addon-scripts' / 'addons' / 'EFF_Blender')
        self.assertIn(deps / 'blender' / '5.2' / 'scripts' / 'addons_core' / 'EFF_Blender', dirs)
        self.assertEqual(len(dirs), len(set(dirs)))

    def test_resolve_host_path_maps_shared_mount_and_rejects_unmapped_windows_drive(self) -> None:
        from studio.ecosystems.eff.blender_runner import rel_or_abs

        mount = self.tmp / 'ntfs-mount'
        lib = mount / 'Games' / 'GRYPHLINK' / 'games' / 'Arknights Endfield' / 'plugin' / 'mod_library'
        workspace = mount / 'Arbor' / 'repo'
        lib.mkdir(parents=True)
        workspace.mkdir(parents=True)
        win_path = r'E:\Games\GRYPHLINK\games\Arknights Endfield\plugin\mod_library'
        # Unmapped drive paths are relative on POSIX, even when the test runs on Windows.
        with (mock.patch.object(pc, 'NATIVE_WINDOWS', False),
              mock.patch.object(pc, 'to_host_path', side_effect=lambda raw, **kw: PurePosixPath(raw))):
            self.assertTrue(pc.is_windows_drive_path(win_path))
            resolved = pc.resolve_host_path(win_path, fallback_roots=(workspace,), prefix=self.prefix)
            self.assertEqual(resolved, lib.resolve())
            self.assertEqual(rel_or_abs(win_path, base=workspace), lib.resolve())
            self.assertIsNone(
                pc.resolve_host_path(r'Q:\NoSuchDrive\plugin\mod_library', fallback_roots=(workspace,), prefix=self.prefix)
            )
            with self.assertRaisesRegex(ValueError, 'Windows path'):
                rel_or_abs(r'Q:\NoSuchDrive\plugin\mod_library', base=workspace)


class HostLayoutTests(unittest.TestCase):
    def test_launcher_config_and_data_dir_use_xdg_off_windows(self) -> None:
        if pc.NATIVE_WINDOWS:
            self.skipTest('Windows layout covered by paths tests')
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.dict(os.environ, {'XDG_CONFIG_HOME': td, 'XDG_DATA_HOME': td + '/data'}):
                self.assertEqual(pc.launcher_config_path(), Path(td) / 'Endfield-EFF-Studio' / 'install.json')
                self.assertEqual(pc.local_app_data_dir(), Path(td + '/data'))
            user_scripts = pc.user_blender_scripts_dir()
            self.assertEqual(user_scripts.name, 'scripts')
            self.assertEqual(user_scripts.parent.name, '5.2')

    def test_export_backend_error_mentions_the_dll_constraint(self) -> None:
        message = pc.export_backend_error('/opt/blender/blender')
        self.assertIn('eff_author_assets.dll', message)
        self.assertIn('Windows', message)


if __name__ == '__main__':
    unittest.main()
