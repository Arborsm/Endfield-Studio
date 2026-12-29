"""Unit tests for Round 41 Track 1 server library lazy-imports, per-mod texdiag cache, and profile apply."""
from __future__ import annotations

from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from tests import _bootstrap  # noqa: F401
from tests.ecosystems.context import make_context

from studio.core.mod_library import scanner
from studio.core.mod_profiles import save_mod_profile
from studio.server.methods import library as lib_methods

REPO = Path(__file__).resolve().parents[2]


class LibraryPerf41ServerTests(unittest.TestCase):
    def setUp(self) -> None:
        scanner.invalidate_library_cache()
        lib_methods._invalidate_texture_diagnostics_cache()

    def tearDown(self) -> None:
        scanner.invalidate_library_cache()
        lib_methods._invalidate_texture_diagnostics_cache()

    def _make_mod(self, base: Path, name: str, *, active: bool = True, char_tok: str = 'ardelia') -> Path:
        mod = base / name
        mod.mkdir(parents=True, exist_ok=True)
        ini_name = 'mod.ini' if active else 'mod.ini.off'
        (mod / ini_name).write_text(
            f'[Mod]\nid={name}\n'
            f'[TextureOverride_0]\ntarget.path=assets/actor_{char_tok}_body\n',
            encoding='utf-8',
        )
        return mod

    def test_library_import_defers_texture_diagnostics_modules(self) -> None:
        script = (
            'import sys; '
            'import studio.server.methods.library; '
            'eager = [m for m in ('
            '"studio.ecosystems.eff.atlas_repacker", '
            '"studio.ecosystems.eff.texture_graph", '
            '"studio.pipeline.efmi.vanilla_base", '
            '"studio.core.texture_optimizer"'
            ') if m in sys.modules]; '
            'assert not eager, f"eagerly imported: {eager}"; '
            'print("ok")'
        )
        cp = subprocess.run(
            [sys.executable, '-c', script],
            cwd=str(REPO),
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(cp.returncode, 0, cp.stderr or cp.stdout)
        self.assertEqual(cp.stdout.strip(), 'ok')

    def test_texture_diagnostics_per_mod_cache_survives_unrelated_toggle(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            plugin = root / 'plugin'
            self._make_mod(plugin / 'mods', 'ModOne', active=True, char_tok='ardelia')
            self._make_mod(plugin / 'mod_library', 'ModTwo', active=False, char_tok='zhuangfy')
            ctx = make_context(root / 'data', {'game_dir': str(root)})

            reg: dict = {}
            lib_methods.register(reg)

            import studio.core.texture_optimizer as texopt

            with mock.patch.object(
                texopt, 'scan_dds_inventory', wraps=texopt.scan_dds_inventory
            ) as spy_dds:
                first = reg['library.textureDiagnostics'](ctx, {'force': False})
                self.assertEqual(first['summary']['modCount'], 2)
                self.assertEqual(first['summary']['activeCount'], 1)
                self.assertEqual(spy_dds.call_count, 2)

                # Toggle ModTwo (moves mod_library/ModTwo -> mods/ModTwo and fires _changed)
                reg['library.activate'](ctx, {'folder': 'ModTwo', 'inMods': False})
                spy_dds.reset_mock()

                second = reg['library.textureDiagnostics'](ctx, {'force': False})
                # Only ModTwo moved/changed; ModOne MUST hit per-mod cache!
                self.assertEqual(spy_dds.call_count, 1)
                called_path = Path(spy_dds.call_args.args[0])
                self.assertEqual(called_path.name, 'ModTwo')
                self.assertEqual(second['summary']['modCount'], 2)
                self.assertEqual(second['summary']['activeCount'], 2)

                # Next call with nothing changed hits cache for BOTH mods
                spy_dds.reset_mock()
                third = reg['library.textureDiagnostics'](ctx, {'force': False})
                self.assertEqual(spy_dds.call_count, 0)
                self.assertEqual(third['summary']['activeCount'], 2)

    def test_profile_apply_parity_and_single_ignored_load(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            plugin = root / 'plugin'
            data_root = root / 'data'
            self._make_mod(plugin / 'mods', 'A_Old', active=True, char_tok='ardelia')
            self._make_mod(plugin / 'mods', 'B_Old', active=True, char_tok='zhuangfy')
            self._make_mod(plugin / 'mod_library', 'C_New1', active=False, char_tok='ardelia')
            self._make_mod(plugin / 'mod_library', 'D_New2', active=False, char_tok='zhuangfy')
            self._make_mod(plugin / 'mod_library', 'E_Overlap', active=False, char_tok='ardelia')

            prof = save_mod_profile(
                data_root,
                name='Target',
                ecosystem='eff',
                active_mods=['C_New1', 'D_New2', 'E_Overlap'],
            )
            ctx = make_context(data_root, {'game_dir': str(root)})
            reg: dict = {}
            lib_methods.register(reg)

            from studio.core.mod_library import activation

            with (
                mock.patch.object(
                    lib_methods, 'list_ignored_folders', wraps=lib_methods.list_ignored_folders
                ) as spy_ignored,
                mock.patch.object(
                    activation, 'detect_mod_folder_char', side_effect=AssertionError('profile apply must not scan mods_dir for mutex')
                ),
            ):
                res = reg['library.profiles.apply'](ctx, {'id': prof['id']})

            self.assertTrue(res['ok'])
            self.assertEqual(spy_ignored.call_count, 1)
            # A_Old and B_Old deactivated, plus C_New1 displaced by E_Overlap (same char_id=ardelia)
            self.assertEqual(set(res['activated']), {'C_New1', 'D_New2', 'E_Overlap'})
            self.assertEqual(set(res['deactivated']), {'A_Old', 'B_Old', 'C_New1'})
            active_after = {e['folder_name'] for e in res['scan']['entries'] if e['active']}
            self.assertEqual(active_after, {'D_New2', 'E_Overlap'})


if __name__ == '__main__':
    unittest.main()
