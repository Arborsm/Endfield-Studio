"""Dependency CLI uses persisted per-dependency paths when probing/installing."""
from __future__ import annotations

import io
import unittest
from contextlib import redirect_stdout
from unittest import mock

from studio.deps.cli import cli_main


class DependencyCliSettingsTests(unittest.TestCase):
    def test_probe_uses_saved_dependency_paths_as_fallbacks(self):
        saved = {
            'game_dir': 'E:/Games/Endfield',
            'blender_path': 'D:/Tools/Blender/blender.exe',
            'eff_addon_path': 'D:/Tools/EFF_Blender',
            'animestudio_path': 'D:/Tools/AnimeStudio/AnimeStudio.GUI.exe',
            'xxmi_launcher_path': 'D:/Tools/XXMI/XXMI Launcher.exe',
            'bem_dir': 'D:/Tools/BEM',
            'be_launcher_path': 'D:/Tools/BetterEndfield/BetterEndfieldNext.exe',
        }
        resolver = mock.Mock()
        resolver.probe_all.return_value = {}
        with (
            mock.patch('studio.deps.cli.apply_wine_environment'),
            mock.patch('studio.deps.cli.load_settings', return_value=saved),
            mock.patch('studio.deps.cli.DependencyResolver', return_value=resolver),
        ):
            with redirect_stdout(io.StringIO()):
                rc = cli_main(['--action', 'probe', '--yes'])
        self.assertEqual(rc, 0)
        resolver.probe_all.assert_called_once_with(
            explicit_game=saved['game_dir'],
            explicit_blender=saved['blender_path'],
            explicit_addon=saved['eff_addon_path'],
            explicit_animestudio=saved['animestudio_path'],
            explicit_xxmi=saved['xxmi_launcher_path'],
            explicit_bem_dir=saved['bem_dir'],
            explicit_be_launcher=saved['be_launcher_path'],
        )

    def test_probe_command_line_game_wins_over_saved_game(self):
        saved = {'game_dir': 'E:/Saved/Endfield'}
        resolver = mock.Mock()
        resolver.probe_all.return_value = {}
        with (
            mock.patch('studio.deps.cli.apply_wine_environment'),
            mock.patch('studio.deps.cli.load_settings', return_value=saved),
            mock.patch('studio.deps.cli.DependencyResolver', return_value=resolver),
        ):
            with redirect_stdout(io.StringIO()):
                rc = cli_main(['--action', 'probe', '--game', 'E:/Explicit/Endfield', '--yes'])
        self.assertEqual(rc, 0)
        self.assertEqual(resolver.probe_all.call_args.kwargs['explicit_game'], 'E:/Explicit/Endfield')


if __name__ == '__main__':
    unittest.main()
