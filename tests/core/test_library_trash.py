"""Focused tests for EFF/EFMI trash data-loss safety and root isolation."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests import _bootstrap  # noqa: F401

import studio.core.mod_library.trash as trash
from studio.paths import Work


EFMI_INI = (
    '[TextureOverride_Component0]\n'
    'hash = deadbeef\n'
    '[CommandList_Draw_0]\n'
    'drawindexed = 3, 0, 0\n'
    'vb0 = ResourceVB0\n'
    'ib = ResourceIB\n'
)


def _eff_trash(data_root: Path) -> Path:
    return data_root / Work.LIBRARY_TRASH / 'eff'


def _efmi_trash(data_root: Path) -> Path:
    return data_root / Work.LIBRARY_TRASH / 'efmi'


def _make_eff_mod(plugin: Path, name: str, *, in_mods: bool = True) -> Path:
    folder = plugin / ('mods' if in_mods else 'mod_library') / name
    folder.mkdir(parents=True)
    (folder / 'mod.ini').write_text('[Mod]\nid=t\n', encoding='utf-8')
    (folder / 'textures').mkdir()
    (folder / 'textures' / 'body.dds').write_bytes(b'DDS ')
    return folder


def _make_efmi_mod(mods_root: Path, name: str) -> Path:
    folder = mods_root / name
    folder.mkdir(parents=True)
    (folder / 'mod.ini').write_text(EFMI_INI, encoding='utf-8')
    (folder / 'textures').mkdir()
    (folder / 'textures' / 'body.dds').write_bytes(b'DDS ')
    return folder


def _meta(entry_dir: Path) -> dict:
    return json.loads((entry_dir / 'meta.json').read_text(encoding='utf-8'))


def _rewrite_meta(entry_dir: Path, **updates) -> None:
    meta = _meta(entry_dir)
    meta.update(updates)
    (entry_dir / 'meta.json').write_text(json.dumps(meta), encoding='utf-8')


class TrashMoveFailureTests(unittest.TestCase):
    def test_eff_metadata_is_written_before_move(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            data_root = base / 'data'
            plugin = base / 'plugin'
            mod = _make_eff_mod(plugin, 'SafeMod')
            seen: list[bool] = []

            def fake_move(src, dst):
                entry_dir = Path(dst).parent
                seen.append((entry_dir / 'meta.json').is_file())
                raise OSError('simulated move failure')

            with mock.patch.object(trash.shutil, 'move', side_effect=fake_move):
                with self.assertRaises(OSError):
                    trash.trash_eff_mod(data_root, plugin, 'SafeMod', True)

            self.assertEqual(seen, [True])
            self.assertTrue((mod / 'textures' / 'body.dds').is_file())
            self.assertEqual(trash.list_eff_trash(data_root), [])

    def test_eff_failed_rollback_keeps_the_only_payload(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            data_root = base / 'data'
            plugin = base / 'plugin'
            mod = _make_eff_mod(plugin, 'SafeMod')
            calls: list[tuple[Path, Path]] = []

            def fake_move(src, dst):
                calls.append((Path(src), Path(dst)))
                if len(calls) == 1:
                    # Simulate a cross-device copy that completed, then failed
                    # after removing the source: rollback will also fail.
                    import shutil as real_shutil

                    real_shutil.copytree(src, dst)
                    real_shutil.rmtree(src)
                    raise OSError('simulated cross-device failure')
                raise OSError('simulated rollback failure')

            with mock.patch.object(trash.shutil, 'move', side_effect=fake_move):
                with self.assertRaises(OSError):
                    trash.trash_eff_mod(data_root, plugin, 'SafeMod', True)

            self.assertEqual(len(calls), 2)
            self.assertFalse(mod.exists())
            entries = list(_eff_trash(data_root).iterdir())
            self.assertEqual(len(entries), 1)
            entry_dir = entries[0]
            self.assertTrue((entry_dir / 'meta.json').is_file())
            self.assertTrue((entry_dir / 'SafeMod' / 'textures' / 'body.dds').is_file())
            items = trash.list_eff_trash(data_root)
            self.assertEqual([item['id'] for item in items], [entry_dir.name])
            self.assertTrue(items[0]['available'])

    def test_eff_partial_cross_device_copy_never_deletes_payload(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            data_root = base / 'data'
            plugin = base / 'plugin'
            mod = _make_eff_mod(plugin, 'SafeMod')

            def fake_move(src, dst):
                payload = Path(dst)
                payload.mkdir(parents=True)
                (payload / 'partial.dds').write_bytes(b'partial')
                raise OSError('simulated cross-device copy failure')

            with mock.patch.object(trash.shutil, 'move', side_effect=fake_move):
                with self.assertRaises(OSError):
                    trash.trash_eff_mod(data_root, plugin, 'SafeMod', True)

            # The source is still intact and the partial copy is preserved too.
            self.assertTrue((mod / 'textures' / 'body.dds').is_file())
            entries = list(_eff_trash(data_root).iterdir())
            self.assertEqual(len(entries), 1)
            self.assertTrue((entries[0] / 'SafeMod' / 'partial.dds').is_file())
            items = trash.list_eff_trash(data_root)
            self.assertEqual(len(items), 1)
            self.assertTrue(items[0]['available'])

    def test_eff_metadata_write_failure_leaves_source_untouched(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            data_root = base / 'data'
            plugin = base / 'plugin'
            mod = _make_eff_mod(plugin, 'SafeMod')

            with mock.patch.object(trash, '_write_meta', side_effect=OSError('disk full')):
                with self.assertRaises(OSError):
                    trash.trash_eff_mod(data_root, plugin, 'SafeMod', True)

            self.assertTrue((mod / 'textures' / 'body.dds').is_file())
            root = _eff_trash(data_root)
            self.assertEqual(list(root.iterdir()) if root.is_dir() else [], [])

    def test_efmi_failed_rollback_keeps_the_only_payload(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            data_root = base / 'data'
            mods_root = base / 'EFMI' / 'Mods'
            mod = _make_efmi_mod(mods_root, 'SafeMod')
            calls: list[tuple[Path, Path]] = []

            def fake_move(src, dst):
                calls.append((Path(src), Path(dst)))
                if len(calls) == 1:
                    import shutil as real_shutil

                    real_shutil.copytree(src, dst)
                    real_shutil.rmtree(src)
                    raise OSError('simulated cross-device failure')
                raise OSError('simulated rollback failure')

            with mock.patch.object(trash.shutil, 'move', side_effect=fake_move):
                with self.assertRaises(OSError):
                    trash.trash_efmi_mod(data_root, mods_root, 'SafeMod')

            self.assertEqual(len(calls), 2)
            self.assertFalse(mod.exists())
            entries = list(_efmi_trash(data_root).iterdir())
            self.assertEqual(len(entries), 1)
            entry_dir = entries[0]
            self.assertTrue((entry_dir / 'meta.json').is_file())
            self.assertTrue((entry_dir / 'SafeMod' / 'textures' / 'body.dds').is_file())
            items = trash.list_efmi_trash(data_root, mods_root)
            self.assertEqual([item['id'] for item in items], [entry_dir.name])
            self.assertTrue(items[0]['available'])

    def test_efmi_metadata_write_failure_leaves_source_untouched(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            data_root = base / 'data'
            mods_root = base / 'EFMI' / 'Mods'
            mod = _make_efmi_mod(mods_root, 'SafeMod')

            with mock.patch.object(trash, '_write_meta', side_effect=OSError('disk full')):
                with self.assertRaises(OSError):
                    trash.trash_efmi_mod(data_root, mods_root, 'SafeMod')

            self.assertTrue((mod / 'textures' / 'body.dds').is_file())
            self.assertEqual(trash.list_efmi_trash(data_root, mods_root), [])


class EffTrashSafetyTests(unittest.TestCase):
    def test_eff_deletion_rejects_the_root_and_non_mod_folders(self):
        from studio.core.mod_library.activation import delete_eff_mod

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            plugin = base / 'plugin'
            mod = _make_eff_mod(plugin, 'Keep')
            (plugin / 'mods/Tools').mkdir()
            for name in ('.', '..', 'Tools', 'Keep/../Keep', str(mod.resolve())):
                with self.subTest(name=name), self.assertRaises(ValueError):
                    trash.trash_eff_mod(base, plugin, name, True)
                with self.subTest(name=name), self.assertRaises(ValueError):
                    delete_eff_mod(plugin, name, True)
                self.assertTrue((mod / 'mod.ini').is_file())
                self.assertTrue((plugin / 'mods/Tools').is_dir())

    def test_restore_rejects_a_different_recorded_plugin_root(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            data_root = base / 'data'
            plugin_a = base / 'plugin_a'
            plugin_b = base / 'plugin_b'
            mod = _make_eff_mod(plugin_a, 'SafeMod')
            meta = trash.trash_eff_mod(data_root, plugin_a, 'SafeMod', True)
            entry_dir = _eff_trash(data_root) / meta['id']

            with self.assertRaises(ValueError):
                trash.restore_eff_mod(data_root, plugin_b, meta['id'])

            self.assertTrue((entry_dir / 'SafeMod' / 'textures' / 'body.dds').is_file())
            self.assertFalse((plugin_b / 'mods' / 'SafeMod').exists())

            restored = trash.restore_eff_mod(data_root, plugin_a, meta['id'])
            self.assertEqual(restored['restored_path'], str(mod.resolve()))

    def test_purge_is_scoped_to_the_requested_plugin(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            data_root = base / 'data'
            plugin_a = base / 'plugin_a'
            plugin_b = base / 'plugin_b'
            _make_eff_mod(plugin_a, 'ModA')
            _make_eff_mod(plugin_b, 'ModB')
            meta_a = trash.trash_eff_mod(data_root, plugin_a, 'ModA', True)
            meta_b = trash.trash_eff_mod(data_root, plugin_b, 'ModB', True)
            entry_a = _eff_trash(data_root) / meta_a['id']
            entry_b = _eff_trash(data_root) / meta_b['id']

            with self.assertRaises(ValueError):
                trash.purge_eff_trash(data_root, meta_a['id'], plugin_dir=plugin_b)
            self.assertTrue(entry_a.is_dir())

            self.assertEqual(
                trash.purge_eff_trash(data_root, plugin_dir=plugin_a),
                [meta_a['id']],
            )
            self.assertFalse(entry_a.exists())
            self.assertTrue(entry_b.is_dir())

            self.assertEqual(
                trash.purge_eff_trash(data_root, meta_b['id'], plugin_dir=plugin_b),
                [meta_b['id']],
            )
            self.assertFalse(entry_b.exists())

    def test_restore_rejects_unsafe_metadata_payload_names(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            data_root = base / 'data'
            plugin = base / 'plugin'
            (plugin / 'mods').mkdir(parents=True)
            mod = _make_eff_mod(plugin, 'SafeMod')
            meta = trash.trash_eff_mod(data_root, plugin, 'SafeMod', True)
            entry_dir = _eff_trash(data_root) / meta['id']
            outside = base / 'outside'
            outside.mkdir()

            for bad_name in ('../outside', '/abs/path', '.', '..'):
                _rewrite_meta(entry_dir, folder_name=bad_name)
                with self.assertRaises(ValueError):
                    trash.restore_eff_mod(data_root, plugin, meta['id'])
            self.assertFalse((outside / 'body.dds').exists())
            self.assertTrue((entry_dir / 'SafeMod' / 'mod.ini').is_file())


class EfmiTrashIsolationTests(unittest.TestCase):
    def test_list_restore_and_purge_are_scoped_to_mods_root(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            data_root = base / 'data'
            mods_a = base / 'A' / 'Mods'
            mods_b = base / 'B' / 'Mods'
            mod_a = _make_efmi_mod(mods_a, 'ModA')
            mod_b = _make_efmi_mod(mods_b, 'ModB')

            meta_a = trash.trash_efmi_mod(data_root, mods_a, 'ModA')
            meta_b = trash.trash_efmi_mod(data_root, mods_b, 'ModB')
            entry_a = _efmi_trash(data_root) / meta_a['id']
            entry_b = _efmi_trash(data_root) / meta_b['id']
            self.assertTrue((entry_a / 'ModA' / 'mod.ini').is_file())
            self.assertEqual(_meta(entry_a)['mods_root'], str(mods_a.resolve()))

            self.assertEqual(
                [item['id'] for item in trash.list_efmi_trash(data_root, mods_a)],
                [meta_a['id']],
            )
            self.assertEqual(
                [item['id'] for item in trash.list_efmi_trash(data_root, mods_b)],
                [meta_b['id']],
            )

            # Older entries recorded only original_path; they must stay visible
            # to the root they came from and invisible to every other root.
            meta_legacy = _meta(entry_a)
            meta_legacy.pop('mods_root', None)
            (entry_a / 'meta.json').write_text(json.dumps(meta_legacy), encoding='utf-8')
            self.assertEqual(
                [item['id'] for item in trash.list_efmi_trash(data_root, mods_a)],
                [meta_a['id']],
            )
            self.assertEqual(
                [item['id'] for item in trash.list_efmi_trash(data_root, mods_b)],
                [meta_b['id']],
            )

            with self.assertRaises(ValueError):
                trash.purge_efmi_trash(data_root, mods_b, meta_a['id'])
            self.assertTrue(entry_a.is_dir())

            purged = trash.purge_efmi_trash(data_root, mods_a)
            self.assertEqual(purged, [meta_a['id']])
            self.assertFalse(entry_a.exists())
            self.assertTrue((entry_b / 'ModB' / 'mod.ini').is_file())

            restored = trash.restore_efmi_mod(data_root, mods_b, meta_b['id'])
            self.assertEqual(restored['restored_path'], str(mod_b))
            self.assertTrue((mod_b / 'textures' / 'body.dds').is_file())

    def test_restore_rejects_wrong_root_and_leaves_payload_alone(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            data_root = base / 'data'
            mods_a = base / 'A' / 'Mods'
            mods_b = base / 'B' / 'Mods'
            _make_efmi_mod(mods_a, 'ModA')
            mods_b.mkdir(parents=True)
            meta = trash.trash_efmi_mod(data_root, mods_a, 'ModA')
            entry_dir = _efmi_trash(data_root) / meta['id']

            with self.assertRaises(ValueError):
                trash.restore_efmi_mod(data_root, mods_b, meta['id'])

            self.assertTrue((entry_dir / 'ModA' / 'mod.ini').is_file())
            self.assertFalse((mods_b / 'ModA').exists())

    def test_restore_rejects_unsafe_or_symlinked_metadata_payloads(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            data_root = base / 'data'
            mods_root = base / 'EFMI' / 'Mods'
            mods_root.mkdir(parents=True)
            root = _efmi_trash(data_root)
            root.mkdir(parents=True)
            outside = base / 'outside'
            outside.mkdir()
            (outside / 'secret.txt').write_text('keep', encoding='utf-8')

            for index, bad_id in enumerate(('../outside', '/abs/path', '.', 'a/../../b')):
                entry_dir = root / f'bad-{index}'
                entry_dir.mkdir()
                (entry_dir / 'meta.json').write_text(
                    json.dumps(
                        {
                            'id': entry_dir.name,
                            'ecosystem': 'efmi',
                            'mod_id': bad_id,
                            'folder_name': 'bad',
                            'mods_root': str(mods_root.resolve()),
                            'original_path': str(mods_root / 'bad'),
                            'deleted_at': 1.0,
                        }
                    ),
                    encoding='utf-8',
                )
                with self.assertRaises(ValueError):
                    trash.restore_efmi_mod(data_root, mods_root, entry_dir.name)
                self.assertTrue((outside / 'secret.txt').is_file())

            entry_dir = root / 'symlink-entry'
            entry_dir.mkdir()
            (entry_dir / 'meta.json').write_text(
                json.dumps(
                    {
                        'id': entry_dir.name,
                        'ecosystem': 'efmi',
                        'mod_id': 'Evil',
                        'folder_name': 'Evil',
                        'mods_root': str(mods_root.resolve()),
                        'original_path': str(mods_root / 'Evil'),
                        'deleted_at': 1.0,
                    }
                ),
                encoding='utf-8',
            )
            try:
                (entry_dir / 'Evil').symlink_to(outside, target_is_directory=True)
            except OSError as exc:
                self.skipTest(f'Creating a symlink requires privileges: {exc}')
            with self.assertRaises(ValueError):
                trash.restore_efmi_mod(data_root, mods_root, entry_dir.name)
            self.assertTrue((outside / 'secret.txt').is_file())
            self.assertFalse((mods_root / 'Evil').exists())

    def test_restore_rejects_ignored_folder_with_shared_validation(self):
        from studio.core.mod_library.prefs import add_ignored_folder

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            data_root = base / 'data'
            mods_root = base / 'EFMI' / 'Mods'
            _make_efmi_mod(mods_root, 'TrashMe')
            meta = trash.trash_efmi_mod(data_root, mods_root, 'TrashMe')
            entry_dir = _efmi_trash(data_root) / meta['id']
            add_ignored_folder(data_root, mods_root, 'TrashMe')

            with self.assertRaises(ValueError):
                trash.restore_efmi_mod(data_root, mods_root, meta['id'])
            self.assertTrue((entry_dir / 'TrashMe' / 'mod.ini').is_file())
            self.assertFalse((mods_root / 'TrashMe').exists())

    def test_trash_rejects_traversal_links_and_non_mods(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            data_root = base / 'data'
            mods_root = base / 'EFMI' / 'Mods'
            mods_root.mkdir(parents=True)
            outside = base / 'outside'
            _make_efmi_mod(outside, 'OutsideMod')

            with self.assertRaises(ValueError):
                trash.trash_efmi_mod(data_root, mods_root, '../outside/OutsideMod')
            with self.assertRaises(ValueError):
                trash.trash_efmi_mod(data_root, mods_root, '.')

            try:
                (mods_root / 'linked').symlink_to(outside / 'OutsideMod', target_is_directory=True)
            except OSError as exc:
                self.skipTest(f'Creating a symlink requires privileges: {exc}')
            with self.assertRaises(ValueError):
                trash.trash_efmi_mod(data_root, mods_root, 'linked')
            self.assertTrue((outside / 'OutsideMod' / 'mod.ini').is_file())

            (mods_root / 'NotAMod').mkdir()
            with self.assertRaises(ValueError):
                trash.trash_efmi_mod(data_root, mods_root, 'NotAMod')
            self.assertTrue((mods_root / 'NotAMod').is_dir())

    def test_nested_mod_id_roundtrip_and_legacy_metadata_restore(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            data_root = base / 'data'
            mods_root = base / 'EFMI' / 'Mods'
            mod = mods_root / 'Character' / 'NestedMod'
            mod.mkdir(parents=True)
            (mod / 'mod.ini').write_text(EFMI_INI, encoding='utf-8')

            meta = trash.trash_efmi_mod(data_root, mods_root, 'Character/NestedMod')
            entry_dir = _efmi_trash(data_root) / meta['id']
            self.assertEqual(meta['mod_id'], 'Character/NestedMod')
            self.assertEqual(meta['folder_name'], 'NestedMod')
            self.assertTrue((entry_dir / 'Character' / 'NestedMod' / 'mod.ini').is_file())

            # Simulate metadata produced before mods_root was recorded.
            legacy = _meta(entry_dir)
            legacy.pop('mods_root', None)
            (entry_dir / 'meta.json').write_text(json.dumps(legacy), encoding='utf-8')
            self.assertEqual(
                [item['id'] for item in trash.list_efmi_trash(data_root, mods_root)],
                [meta['id']],
            )

            restored = trash.restore_efmi_mod(data_root, mods_root, meta['id'])
            self.assertEqual(restored['restored_path'], str(mod))
            self.assertTrue((mod / 'mod.ini').is_file())
            self.assertFalse(entry_dir.exists())

    def test_purge_all_skips_entries_without_metadata(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            data_root = base / 'data'
            mods_root = base / 'EFMI' / 'Mods'
            _make_efmi_mod(mods_root, 'TrashMe')
            meta = trash.trash_efmi_mod(data_root, mods_root, 'TrashMe')
            orphan = _efmi_trash(data_root) / 'orphan'
            orphan.mkdir()
            (orphan / 'payload.ini').write_text('keep', encoding='utf-8')

            purged = trash.purge_efmi_trash(data_root, mods_root)
            self.assertEqual(purged, [meta['id']])
            self.assertTrue((orphan / 'payload.ini').is_file())


if __name__ == '__main__':
    unittest.main()
