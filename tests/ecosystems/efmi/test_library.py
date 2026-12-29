"""EFMI library mutations use the same roots, eligibility and conflicts as scans."""
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from studio.server.methods import build_registry
from studio.server.rpc import JsonRpcError
from tests.ecosystems.context import make_context


class EfmiLibraryManagementTests(unittest.TestCase):
    @staticmethod
    def _make_ctx(base: Path, mods: Path):
        return make_context(base / 'data', {'efmi_mods_dir': str(mods)})

    @staticmethod
    def _make_efmi_mod(mods: Path, name: str) -> Path:
        folder = mods / name
        folder.mkdir(parents=True)
        (folder / 'mod.ini').write_text(
            '[TextureOverride_Component0]\nhash = deadbeef\n'
            '[CommandList_Draw_0]\ndrawindexed = 3, 0, 0\nvb0 = ResourceVB0\nib = ResourceIB\n',
            encoding='utf-8',
        )
        return folder

    def test_prepare_paths_retries_failed_roster_and_refreshes_next_request(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            mods = base / 'Mods'
            ctx = self._make_ctx(base, mods)
            paths = [str(self._make_efmi_mod(mods, f'Outfit-{i}')) for i in range(3)]
            prepare = build_registry()['efmi.preparePaths']
            roster = [{'id': 'test', 'internal': 'test', 'aliases': ['outfit']}]
            with patch('studio.core.characters.list_characters', side_effect=[OSError(), roster, []]):
                first = prepare(ctx, {'paths': paths})['items']
                second = prepare(ctx, {'paths': paths})['items']
            self.assertEqual([m['character'] for m in first], ['', 'test', 'test'])
            self.assertEqual([m['character'] for m in second], ['', '', ''])

    def test_efmi_ignore_list_filters_scan_and_blocks_mutations(self):
        from studio.core.mod_library.prefs import add_ignored_folder, remove_ignored_folder
        from studio.ecosystems.efmi.library import (
            delete_efmi_mod,
            scan_efmi_library,
            set_efmi_mod_enabled,
        )

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            mods = base / 'EFMI' / 'Mods'
            self._make_efmi_mod(mods, 'GoodMod')
            self._make_efmi_mod(mods, 'BadMod')
            ctx = self._make_ctx(base, mods)

            scan0 = scan_efmi_library(ctx)
            self.assertEqual({e['name'] for e in scan0['entries']}, {'GoodMod', 'BadMod'})
            self.assertEqual(scan0['ignored_folders'], [])

            add_ignored_folder(ctx.data_root, mods, 'BadMod')
            scan1 = scan_efmi_library(ctx)
            self.assertEqual([e['name'] for e in scan1['entries']], ['GoodMod'])
            self.assertEqual(scan1['ignored_folders'], ['BadMod'])

            with self.assertRaises(ValueError):
                set_efmi_mod_enabled(ctx, 'BadMod', False)
            with self.assertRaises(ValueError):
                delete_efmi_mod(ctx, 'BadMod')
            self.assertTrue((mods / 'BadMod').is_dir())

            # The DISABLED prefix must not defeat the ignore match.
            (mods / 'BadMod').rename(mods / 'DISABLED BadMod')
            scan2 = scan_efmi_library(ctx)
            self.assertEqual([e['name'] for e in scan2['entries']], ['GoodMod'])
            with self.assertRaises(ValueError):
                set_efmi_mod_enabled(ctx, 'DISABLED BadMod', True)

            remove_ignored_folder(ctx.data_root, mods, 'BadMod')
            scan3 = scan_efmi_library(ctx)
            self.assertEqual({e['name'] for e in scan3['entries']}, {'GoodMod', 'BadMod'})

    def test_efmi_delete_uses_trash_and_restore_purge_roundtrip(self):
        from studio.core.mod_library.trash import list_efmi_trash

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            mods = base / 'EFMI' / 'Mods'
            mod = self._make_efmi_mod(mods, 'TrashMe')
            ctx = self._make_ctx(base, mods)
            registry = build_registry()

            res = registry['library.delete'](
                ctx, {'ecosystem': 'efmi', 'modId': 'TrashMe', 'confirm': True}
            )
            self.assertIsNotNone(res['trashed'])
            self.assertFalse(mod.exists())
            entry_dir = base / 'data' / 'work' / 'archive' / 'trash' / 'library' / 'efmi' / res['trashed']['id']
            self.assertTrue((entry_dir / 'TrashMe' / 'mod.ini').is_file())

            items = registry['library.trash.list'](ctx, {'ecosystem': 'efmi'})['items']
            self.assertEqual([i['id'] for i in items], [res['trashed']['id']])
            self.assertTrue(items[0]['available'])
            self.assertEqual(registry['library.trash.list'](ctx, {}), {'items': []})

            restored = registry['library.restore'](
                ctx, {'ecosystem': 'efmi', 'id': res['trashed']['id']}
            )
            self.assertEqual(restored['restored']['restored_path'], str(mod.resolve()))
            self.assertTrue((mod / 'mod.ini').is_file())
            self.assertEqual(list_efmi_trash(ctx.data_root, mods), [])

            # Conflict: a folder reappeared at the original location.
            res2 = registry['library.delete'](
                ctx, {'ecosystem': 'efmi', 'modId': 'TrashMe', 'confirm': True}
            )
            self._make_efmi_mod(mods, 'TrashMe')

            with self.assertRaises(JsonRpcError):
                registry['library.restore'](ctx, {'ecosystem': 'efmi', 'id': res2['trashed']['id']})
            purged = registry['library.purge'](
                ctx, {'ecosystem': 'efmi', 'id': res2['trashed']['id']}
            )
            self.assertEqual(purged['purged'], [res2['trashed']['id']])
            self.assertEqual(list_efmi_trash(ctx.data_root, mods), [])

    def test_efmi_import_accepts_archive_via_ecosystem_rpc(self):

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            mods = base / 'EFMI' / 'Mods'
            mods.mkdir(parents=True)
            ctx = self._make_ctx(base, mods)
            archive = base / 'DemoMod.zip'
            with zipfile.ZipFile(archive, 'w') as zf:
                zf.writestr(
                    'DemoMod/mod.ini',
                    '[TextureOverride_Component0]\nhash = deadbeef\n'
                    '[CommandList_Draw_0]\ndrawindexed = 3, 0, 0\n'
                    'vb0 = ResourceVB0\nib = ResourceIB\n',
                )
            res = build_registry()['ecosystem.mods.import'](
                ctx, {'ecosystem': 'efmi', 'sourcePath': str(archive)}
            )
            self.assertEqual(len(res['imported']), 1)
            self.assertTrue((mods / 'DemoMod' / 'mod.ini').is_file())

    def test_mutations_reject_root_aliases_wrappers_and_non_mods(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            mods = base / 'Mods'
            folder = self._make_efmi_mod(mods, 'Wrapper/Mod')
            child = self._make_efmi_mod(folder, 'Child')
            (mods / 'Tools').mkdir()
            ctx = self._make_ctx(base, mods)
            rpc = build_registry()
            for mod_id in ('.', './', '..', 'Tools', 'Wrapper', 'Missing', 'Wrapper/Mod/Child',
                           './Wrapper/Mod', 'Wrapper//Mod', 'Wrapper/Mod/', str(folder.resolve())):
                params = {'ecosystem': 'efmi', 'modId': mod_id, 'confirm': True}
                for method, extra in [('library.delete', {}), ('library.delete', {'permanent': True}),
                                      ('ecosystem.mods.delete', {}), ('ecosystem.mods.toggle', {'enabled': False})]:
                    with self.subTest(method=method, mod_id=mod_id, extra=extra), self.assertRaises(JsonRpcError):
                        rpc[method](ctx, {**params, **extra})
                self.assertTrue((child / 'mod.ini').is_file())
                self.assertTrue((mods / 'Tools').is_dir())
            with patch('studio.ecosystems.efmi.library.scan_efmi_library', side_effect=OSError('unreadable')):
                with self.assertRaises(JsonRpcError):
                    rpc['library.delete'](ctx, {**params, 'modId': 'Wrapper/Mod'})
            self.assertTrue((folder / 'mod.ini').is_file())

    def test_ignore_wrapper_filters_batch_and_change_events_keep_conflicts(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            mods = base / 'Mods'
            ctx = self._make_ctx(base, mods)
            events = []
            ctx.write = events.append
            rpc = build_registry()
            eco = {'ecosystem': 'efmi'}
            for name in ('Liino-A', 'Liino-B', 'DISABLED Wrapper/First', 'DISABLED Wrapper/Second'):
                self._make_efmi_mod(mods, name)
            with patch('studio.ecosystems.efmi.library.auto_detect_character', return_value=('liino', 'test')):
                initial = rpc['ecosystem.mods.scan'](ctx, eco)['conflicts']
                self.assertEqual(set(initial['byModId']), {'Liino-A', 'Liino-B'})
                ignored = rpc['library.ignore'](ctx, {**eco, 'folder': 'DISABLED Wrapper/First'})
                self.assertEqual(ignored['ignored_folders'], ['Wrapper'])
                self.assertEqual(ignored['scan']['conflicts'], initial)
                self.assertEqual(events[-1]['params']['scan']['conflicts'], initial)
                batch = rpc['library.efmiBatch'](ctx, {'character': 'liino'})
                self.assertEqual({Path(item['modDir']).name for item in batch['added']}, {'Liino-A', 'Liino-B'})
                restored = rpc['library.unignore'](ctx, {**eco, 'pattern': 'Wrapper'})
                self.assertEqual(len(restored['scan']['entries']), 4)
                toggle = rpc['ecosystem.mods.toggle'](ctx, {**eco, 'modId': 'Liino-A', 'enabled': False})
                self.assertEqual(toggle['scan']['conflicts']['totalConflicts'], 0)
                self.assertEqual(events[-1]['params']['scan']['conflicts'], toggle['scan']['conflicts'])
                self.assertEqual(rpc['ecosystem.mods.scan'](ctx, eco)['conflicts'], toggle['scan']['conflicts'])

    def test_purge_cannot_fall_back_to_another_installation(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            mods = base / 'Mods'
            self._make_efmi_mod(mods, 'Keep')
            a = self._make_ctx(base, mods)
            b = self._make_ctx(base, base / 'missing')
            rpc = build_registry()
            eco = {'ecosystem': 'efmi'}
            deleted = rpc['library.delete'](a, {**eco, 'modId': 'Keep', 'confirm': True})
            with patch('studio.ecosystems.efmi.runtime.detect_efmi_mods_dirs', return_value=[str(mods)]):
                with self.assertRaises(JsonRpcError):
                    rpc['library.purge'](b, eco)
            for bad in ({**eco, 'id': ''}, {'ecosystem': 'bem'}, {'ecosystem': 'bogus'}):
                with self.assertRaises(JsonRpcError):
                    rpc['library.purge'](a, bad)
            items = rpc['library.trash.list'](a, eco)['items']
            self.assertEqual([e['id'] for e in items], [deleted['trashed']['id']])
