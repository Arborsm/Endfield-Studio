"""EFMI enable/disable and launcher behavior."""
import tempfile
import unittest
from unittest import mock
from pathlib import Path
from types import SimpleNamespace

from studio.ecosystems.efmi.launcher import build_launch_command
from studio.ecosystems.efmi.library import scan_efmi_library, set_efmi_mod_enabled
from tests.ecosystems.context import make_context


class EfmiLifecycleTests(unittest.TestCase):
    def test_efmi_disabled_prefix_toggle_and_launcher_cmd(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            mods = base / 'EFMI' / 'Mods'
            mod_a = mods / 'MyLiinoMod'
            mod_a.mkdir(parents=True)
            (mod_a / 'mod.ini').write_text(
                '[TextureOverride_Component0]\nhash = deadbeef\n[CommandList_Draw_0]\ndrawindexed = 3, 0, 0\nvb0 = ResourceVB0\nib = ResourceIB\n',
                encoding='utf-8',
            )
            xxmi_exe = base / 'XXMI Launcher.exe'
            xxmi_exe.write_bytes(b'MZ')
            ctx = make_context(base, {'efmi_mods_dir': str(mods), 'xxmi_launcher_path': str(xxmi_exe)})

            scan1 = scan_efmi_library(ctx)
            self.assertEqual(scan1['active_count'], 1)
            self.assertEqual(len(scan1['entries']), 1)

            res = set_efmi_mod_enabled(ctx, scan1['entries'][0]['id'], False)
            self.assertFalse(res['enabled'])
            self.assertTrue(Path(res['path']).name.startswith('DISABLED '))

            scan2 = scan_efmi_library(ctx)
            self.assertEqual(scan2['active_count'], 0)
            self.assertEqual(scan2['library_count'], 1)

            cmd, _cwd = build_launch_command(ctx, 'efmi')
            self.assertEqual(cmd[1:], ['--nogui', '--xxmi', 'EFMI'])

    # Keep the real registry, drive scans and Wine prefixes out of this fixture.
    @mock.patch('studio.ecosystems.efmi.launcher.os', new=SimpleNamespace(name='posix'))
    @mock.patch('studio.ecosystems.efmi.launcher.pc.wine_prefix_roots', new=lambda: ())
    def test_vanilla_launch_prefers_official_launcher_and_falls_back_to_game_exe(self):
        from studio.ecosystems.efmi.launcher import detect_official_launcher, launch_game

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            launcher_root = base / 'Hypergryph Launcher'
            game_dir = launcher_root / 'games' / 'EndField Game'
            (game_dir / 'Endfield_Data').mkdir(parents=True)
            (game_dir / 'Endfield.exe').write_bytes(b'MZ')
            launcher_exe = launcher_root / 'Launcher.exe'
            launcher_exe.write_bytes(b'MZ')

            ctx = make_context(base, {'game_dir': str(game_dir)})
            self.assertEqual(detect_official_launcher(ctx, game_dir=game_dir), launcher_exe.resolve())
            res = launch_game(ctx, mode='vanilla', dry_run=True)
            self.assertEqual(res['via'], 'official_launcher')
            self.assertEqual(res['command'], [str(launcher_exe.resolve())])
            self.assertEqual(res['cwd'], str(launcher_root.resolve()))

            # Without Launcher.exe, fall back cleanly to Endfield.exe
            launcher_exe.unlink()
            res_fallback = launch_game(ctx, mode='vanilla', dry_run=True)
            self.assertEqual(res_fallback['via'], 'direct_exe')
            self.assertEqual(res_fallback['command'], [str(game_dir / 'Endfield.exe')])
