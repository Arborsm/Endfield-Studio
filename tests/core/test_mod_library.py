"""Unit tests for EFF mod library management and archive extraction."""
import tempfile
import unittest
import zipfile
from pathlib import Path

from tests import _bootstrap  # noqa: F401

import studio.core.mod_library.manager as mlm
from studio.pipeline.efmi.texture_variants import _build_material_envelope


class ModLibraryManagerTests(unittest.TestCase):
    def test_import_archive_switch_edit_and_activation_cycle(self):
        root = Path(__file__).resolve().parents[2]
        with tempfile.TemporaryDirectory() as td:
            pdir = Path(td) / 'plugin'
            m1 = pdir / 'mods' / 'old_mod'
            m1.mkdir(parents=True)
            (m1 / 'mod.ini').write_text(
                '[Mod]\nid=m1\n[TextureOverride_0]\ntarget.path=assets/actor_zhuangfy_body\n',
                encoding='utf-8',
            )
            zpath = Path(td) / 'sample.zip'
            with zipfile.ZipFile(zpath, 'w') as zf:
                zf.writestr(
                    'demo_mod/mod.ini',
                    '[Mod]\n'
                    'id=m2\n'
                    'key_switch_enabled=1\n'
                    '[KeySwitch1]\n'
                    'key=CTRL+SHIFT+1\n'
                    'type=cycle\n'
                    'label=ears\n'
                    '$switch=0,1\n'
                    '[TextureOverride_0]\n'
                    'target.path=assets/actor_zhuangfy_body\n'
                    '[MaterialM_test]\n'
                    'path=materials/M_test.effres\n'
                    'source.path=assets/test/m.mat\n'
                    'source.asset=M_test\n'
                    '[MaterialM_test__tint1]\n'
                    'path=materials/M_test.effres\n'
                    'source.path=assets/test/m.mat\n'
                    'source.asset=M_test\n',
                )
                zf.writestr('demo_mod/preview.jpg', b'jpg')
                zf.writestr('demo_mod/materials/M_test.effres', _build_material_envelope(
                    ['EFF_AUTHOR_MATERIAL_EDITS/1', 'MaterialM_test',
                     'materials/M_test.effres', 'assets/test/m.mat', 'M_test'],
                    b'format=EFFMAT\nversion=1\noverrides=true\nrender_queue=2000\n'))

            imported = mlm.import_eff_source(zpath, pdir)
            self.assertEqual(len(imported), 1)
            self.assertTrue((imported[0] / 'mod.ini.off').is_file())

            archived = mlm.archive_mods_to_library(root, pdir)
            self.assertEqual(len(archived['moved']), 1)

            switches = mlm.load_eff_mod_switches(imported[0])
            self.assertEqual(len(switches['switches']), 1)
            mlm.save_eff_mod_switches(
                Path(switches['ini_path']),
                {'KeySwitch1': {'label': '兔耳', 'key': 'CTRL+SHIFT+A'}},
                key_switch_enabled=True,
            )
            switches2 = mlm.load_eff_mod_switches(imported[0])
            self.assertEqual(switches2['switches'][0]['label'], '兔耳')
            self.assertEqual(switches2['switches'][0]['key'], 'CTRL+SHIFT+A')

            activated = mlm.activate_mod_in_library(root, pdir, 'demo_mod')
            self.assertEqual(activated['activated'], 'demo_mod')
            self.assertTrue(
                (
                    pdir / 'mods' / 'demo_mod' / 'materials' / 'MaterialM_test__tint1.effres'
                ).is_file(),
                'activation should repair clone Material resources',
            )
            scan_active = mlm.scan_eff_library(root, pdir)
            demo_active = next(e for e in scan_active['entries'] if e['folder_name'] == 'demo_mod')
            self.assertTrue(demo_active['active'])
            self.assertEqual(scan_active['active_count'], 1)

            mlm.deactivate_mod_to_library(pdir, 'demo_mod')
            scan_off = mlm.scan_eff_library(root, pdir)
            demo_off = next(e for e in scan_off['entries'] if e['folder_name'] == 'demo_mod')
            self.assertFalse(demo_off['active'])
            self.assertEqual(scan_off['active_count'], 0)


if __name__ == '__main__':
    unittest.main()



class SevenZipExtractTests(unittest.TestCase):
    def test_7z_extract_roundtrip_and_path_safety(self):
        """GameBanana mods commonly ship as .7z; extraction must work without
        an installed 7-Zip (bundled py7zr) and still reject traversal."""
        import py7zr

        from studio.core.mod_library.importer import _assert_safe_member, _safe_extract_archive

        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            src = td / 'src'
            src.mkdir()
            (src / 'mod.ini').write_text('[Mod]' + chr(10) + 'name=x', encoding='utf-8')
            (src / 'tex.dds').write_bytes(bytes(67))
            arc = td / 'mod.7z'
            with py7zr.SevenZipFile(arc, 'w') as zf:
                zf.writeall(src, 'inner')
            out = td / 'out'
            out.mkdir()
            _safe_extract_archive(arc, out)
            self.assertEqual(
                (out / 'inner' / 'mod.ini').read_text(encoding='utf-8'),
                '[Mod]' + chr(10) + 'name=x',
            )
            self.assertEqual((out / 'inner' / 'tex.dds').stat().st_size, 67)
            with self.assertRaises(RuntimeError):
                _assert_safe_member(out, '../escape.txt')


if __name__ == '__main__':
    unittest.main()


class UltimateCharacterGroupingTests(unittest.TestCase):
    def test_manifest_character_keeps_ultimate_separate(self):
        """Ultimate prefabs reuse base asset names; the export manifest must win."""
        root = Path(__file__).resolve().parents[2]
        with tempfile.TemporaryDirectory() as td:
            pdir = Path(td) / 'plugin'
            normal = pdir / 'mods' / 'Fangyi_Base'
            ultimate = pdir / 'mod_library' / 'Fangyi_Ult'
            normal.mkdir(parents=True)
            ultimate.mkdir(parents=True)
            ini = (
                '[Mod]\n'
                'id={id}\n'
                '[TextureOverride_0]\n'
                'target.path=assets/beyond/arts/entity/actor/lady/zhuangfy/'
                'models/s_actor_zhuangfy_body_02_lod0.asset\n'
            )
            (normal / 'mod.ini').write_text(ini.format(id='Base-eff'), encoding='utf-8')
            (normal / '.eff-studio-export.json').write_text(
                '{"character": "zhuangfangyi"}', encoding='utf-8'
            )
            (ultimate / 'mod.ini.off').write_text(
                ini.format(id='Ult-eff'), encoding='utf-8'
            )
            (ultimate / '.eff-studio-export.json').write_text(
                '{"character": "zhuangfangyi_ult"}', encoding='utf-8'
            )

            scan = mlm.scan_eff_library(root, pdir)
            by_name = {e['folder_name']: e for e in scan['entries']}
            self.assertEqual(by_name['Fangyi_Base']['char_id'], 'zhuangfangyi')
            self.assertEqual(by_name['Fangyi_Ult']['char_id'], 'zhuangfangyi_ult')
            self.assertNotEqual(
                by_name['Fangyi_Base']['char_display'],
                by_name['Fangyi_Ult']['char_display'],
            )

            activated = mlm.activate_mod_in_library(root, pdir, 'Fangyi_Ult')
            self.assertEqual(activated['disabled'], [])
            self.assertTrue((pdir / 'mods' / 'Fangyi_Ult' / 'mod.ini').is_file())
            self.assertTrue((pdir / 'mods' / 'Fangyi_Base' / 'mod.ini').is_file())


class LibraryIgnoreListTests(unittest.TestCase):
    def test_ignore_patterns_filter_scan_and_block_mutations(self):
        root = Path(__file__).resolve().parents[2]
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            data_root = td_path / 'data'
            pdir = td_path / 'plugin'
            for name, rel in (
                ('GoodMod', 'mods'),
                ('ExternalTool-Live', 'mods'),
                ('.ExternalTool-Live.previous', 'mods'),
                ('ToolPack', 'mod_library'),
            ):
                folder = pdir / rel / name
                folder.mkdir(parents=True)
                (folder / 'mod.ini').write_text(
                    '[Mod]\nid=x\n[TextureOverride_0]\ntarget.path=assets/actor_ardelia_body\n',
                    encoding='utf-8',
                )

            mlm.add_ignored_folder(data_root, pdir, 'ExternalTool-Live')
            mlm.add_ignored_folder(data_root, pdir, '.ExternalTool-Live*')
            mlm.add_ignored_folder(data_root, pdir, 'tool*')

            scan = mlm.scan_eff_library(root, pdir, data_root=data_root)
            names = {e['folder_name'] for e in scan['entries']}
            self.assertEqual(names, {'GoodMod'})
            self.assertEqual(
                scan['ignored_folders'],
                ['ExternalTool-Live', '.ExternalTool-Live*', 'tool*'],
            )
            self.assertTrue((data_root / 'work' / 'config' / 'library-prefs.json').is_file())

            with self.assertRaises(ValueError):
                mlm.activate_mod_in_library(root, pdir, 'ToolPack', data_root=data_root)
            with self.assertRaises(ValueError):
                mlm.delete_eff_mod(pdir, 'ToolPack', False, data_root=data_root)
            with self.assertRaises(ValueError):
                mlm.deactivate_mod_to_library(pdir, 'ExternalTool-Live', data_root=data_root)
            archived = mlm.archive_mods_to_library(
                root, pdir, ['ExternalTool-Live', 'GoodMod'], data_root=data_root
            )
            self.assertEqual(archived['moved'], ['GoodMod'])
            self.assertTrue((pdir / 'mods' / 'ExternalTool-Live' / 'mod.ini').is_file())

            # Ignored folders must not be deactivated when another mod of the
            # same character is activated.
            (pdir / 'mods' / 'ExternalToolSameChar').mkdir(parents=True)
            (pdir / 'mods' / 'ExternalToolSameChar' / 'mod.ini').write_text(
                '[Mod]\nid=k\n[TextureOverride_0]\ntarget.path=assets/actor_ardelia_body\n',
                encoding='utf-8',
            )
            mlm.add_ignored_folder(data_root, pdir, 'ExternalToolSameChar')
            activated = mlm.activate_mod_in_library(root, pdir, 'GoodMod', data_root=data_root)
            self.assertEqual(activated['disabled'], [])
            self.assertTrue((pdir / 'mods' / 'ExternalToolSameChar' / 'mod.ini').is_file())

            mlm.remove_ignored_folder(data_root, pdir, 'tool*')
            scan2 = mlm.scan_eff_library(root, pdir, data_root=data_root)
            self.assertIn('ToolPack', {e['folder_name'] for e in scan2['entries']})
            self.assertEqual(
                scan2['ignored_folders'],
                ['ExternalTool-Live', '.ExternalTool-Live*', 'ExternalToolSameChar'],
            )

    def test_ignore_pattern_rejects_paths(self):
        with tempfile.TemporaryDirectory() as td:
            data_root = Path(td) / 'data'
            pdir = Path(td) / 'plugin'
            with self.assertRaises(ValueError):
                mlm.add_ignored_folder(data_root, pdir, 'sub/dir')
            self.assertEqual(mlm.list_ignored_folders(data_root, pdir), [])


class LibraryTrashTests(unittest.TestCase):
    def test_trash_restore_and_purge_roundtrip(self):
        root = Path(__file__).resolve().parents[2]
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            data_root = td_path / 'data'
            pdir = td_path / 'plugin'
            mod = pdir / 'mods' / 'TrashMe'
            mod.mkdir(parents=True)
            (mod / 'mod.ini').write_text('[Mod]\nid=t\n', encoding='utf-8')
            (mod / '.eff_managed').write_text('managed=1\n', encoding='utf-8')

            meta = mlm.trash_eff_mod(
                data_root, pdir, 'TrashMe', True, char_id='ardelia', char_display='艾尔黛拉', size_mb=1.5
            )
            self.assertFalse(mod.exists())
            entry_dir = data_root / 'work' / 'archive' / 'trash' / 'library' / 'eff' / meta['id']
            self.assertTrue((entry_dir / 'TrashMe' / 'mod.ini').is_file())
            self.assertTrue((entry_dir / 'meta.json').is_file())
            self.assertEqual(meta['char_display'], '艾尔黛拉')

            items = mlm.list_eff_trash(data_root)
            self.assertEqual([i['id'] for i in items], [meta['id']])
            self.assertTrue(items[0]['available'])

            scan = mlm.scan_eff_library(root, pdir, data_root=data_root)
            self.assertEqual(scan['entries'], [])

            restored = mlm.restore_eff_mod(data_root, pdir, meta['id'])
            self.assertEqual(restored['restored_path'], str(mod.resolve()))
            self.assertTrue((mod / 'mod.ini').is_file())
            self.assertEqual(mlm.list_eff_trash(data_root), [])

            # Conflict: a folder reappeared at the original location.
            meta2 = mlm.trash_eff_mod(data_root, pdir, 'TrashMe', True)
            mod.mkdir(parents=True)
            (mod / 'mod.ini').write_text('[Mod]\nid=t2\n', encoding='utf-8')
            with self.assertRaises(ValueError):
                mlm.restore_eff_mod(data_root, pdir, meta2['id'])
            self.assertTrue((data_root / 'work' / 'archive' / 'trash' / 'library' / 'eff' / meta2['id']).is_dir())

            purged = mlm.purge_eff_trash(data_root, meta2['id'])
            self.assertEqual(purged, [meta2['id']])
            self.assertEqual(mlm.list_eff_trash(data_root), [])


class LibraryRenameAndGroupsTests(unittest.TestCase):
    def test_rename_syncs_state_profiles_and_groups(self):
        root = Path(__file__).resolve().parents[2]
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            data_root = td_path / 'data'
            pdir = td_path / 'plugin'
            mod = pdir / 'mods' / 'OldName'
            mod.mkdir(parents=True)
            (mod / 'mod.ini').write_text('[Mod]\nid=r\n', encoding='utf-8')
            (mod / '.eff_managed').write_text('managed=1\n', encoding='utf-8')
            (pdir / 'eff_mod_switcher_state.ini').write_text(
                'suspended=0\r\nmod=OldName\r\nsel_ardelia=OldName\r\nsel_other=Keep\r\n',
                encoding='utf-8',
            )
            from studio.core import mod_profiles

            profile = mod_profiles.save_mod_profile(
                data_root,
                name='Loadout',
                ecosystem='eff',
                active_mods=['OldName', 'Keep'],
                state_snapshots={'OldName': 'a=1\n'},
            )
            old_key = f'eff:{(pdir / "mods" / "OldName").resolve().as_posix().lower()}'
            mlm.save_library_groups(
                data_root,
                pdir,
                [
                    {
                        'id': 'g1',
                        'name': 'Favs',
                        'members': [old_key, 'eff:keep'],
                    }
                ],
            )

            result = mlm.rename_eff_mod(
                root, pdir, 'OldName', 'NewName', True, data_root=data_root
            )
            self.assertEqual(result['new'], 'NewName')
            self.assertTrue(result['state_synced'])
            self.assertTrue((pdir / 'mods' / 'NewName' / 'mod.ini').is_file())
            self.assertFalse((pdir / 'mods' / 'OldName').exists())
            self.assertTrue((pdir / 'mods' / 'NewName' / '.eff_managed').is_file())

            state = (pdir / 'eff_mod_switcher_state.ini').read_text(encoding='utf-8')
            self.assertIn('mod=NewName', state)
            self.assertIn('sel_ardelia=NewName', state)
            self.assertIn('sel_other=Keep', state)

            saved_profile = mod_profiles.get_mod_profile(data_root, profile['id'])
            self.assertEqual(saved_profile['activeMods'], ['NewName', 'Keep'])
            self.assertIn('NewName', saved_profile['stateIni'])
            self.assertNotIn('OldName', saved_profile['stateIni'])

            groups = mlm.list_library_groups(data_root, pdir)
            self.assertEqual(groups[0]['members'][0].rsplit('/', 1)[-1].lower(), 'newname')
            self.assertEqual(groups[0]['members'][1], 'eff:keep')

            with self.assertRaises(ValueError):
                mlm.rename_eff_mod(root, pdir, 'NewName', 'bad/name', True, data_root=data_root)
            with self.assertRaises(ValueError):
                mlm.rename_eff_mod(root, pdir, 'NewName', 'CON', True, data_root=data_root)
            (pdir / 'mods' / 'Existing').mkdir(parents=True)
            with self.assertRaises(ValueError):
                mlm.rename_eff_mod(root, pdir, 'NewName', 'Existing', True, data_root=data_root)

    def test_group_rpc_rejects_foreign_edits_and_keeps_first_owner(self):
        from studio.server.methods import build_registry
        from studio.server.rpc import JsonRpcError
        from tests.ecosystems.context import make_context

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            (base / 'plugin').mkdir()
            ctx = make_context(base / 'data', {'game_dir': str(base)})
            rpc = build_registry()
            save = rpc['library.groups.save']
            saved = save(ctx, {'ecosystem': 'eff', 'groups': [
                {'name': 'A', 'order': 2, 'members': ['eff:One', 'eff:Two']},
                {'name': 'B', 'order': 1, 'members': ['eff:One']},
            ], 'char_assignments': {'ungrouped': ['eff:Three']}})
            self.assertEqual([g['members'] for g in saved['groups']], [['eff:One'], ['eff:Two']])
            for eco in ('efmi', 'bem'):
                for foreign in ({'ecosystem': eco}, {'groups': [{'name': 'Bad', 'members': [eco + ':One']}]},
                                {'char_assignments': {'overrides': {eco + ':Two': 'char'}}},
                                {'char_assignments': {'ungrouped': [eco + ':Three']}}):
                    with self.assertRaises(JsonRpcError):
                        save(ctx, {'groups': [], **foreign})
                    self.assertEqual(rpc['library.groups.list'](ctx, {}), saved)

    def test_exclusive_activation_preserves_unclassified_peers(self):
        from studio.server.methods import build_registry
        from tests.ecosystems.context import make_context

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            ctx = make_context(base / 'data', {'game_dir': str(base)})
            plugin = base / 'plugin'
            for name in ('First', 'Second', 'Third'):
                folder = plugin / ('mods' if name == 'First' else 'mod_library') / name
                folder.mkdir(parents=True)
                (folder / 'mod.ini').write_text(f'[Mod]\nid={name}\n', encoding='utf-8')
            rpc = build_registry()
            result = rpc['library.activate'](ctx, {'folder': 'Second', 'inMods': False, 'exclusive': True})
            self.assertEqual(result['deactivated'], [])
            scan = rpc['ecosystem.mods.toggle'](ctx, {
                'ecosystem': 'eff', 'modId': 'Third', 'enabled': True, 'exclusive': True,
            })['scan']
            self.assertEqual({e['id'] for e in scan['entries'] if e['enabled']}, {'First', 'Second', 'Third'})
            self.assertEqual(scan['conflicts']['totalConflicts'], 0)

    def test_non_exclusive_eff_activation_allows_multiple_same_char_mods(self):
        from studio.core.mod_profiles import save_mod_profile
        from studio.server.methods import build_registry
        from tests.ecosystems.context import make_context

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            ctx = make_context(base / 'data', {'game_dir': str(base)})
            plugin = base / 'plugin'
            plugin.mkdir(parents=True, exist_ok=True)
            (plugin / 'eff_mod_switcher.dll').write_bytes(b'dummy')
            for idx, (name, in_mods) in enumerate((
                ('LastriteA', True),
                ('LastriteB', False),
                ('LastriteC', False),
                ('LastriteD', False),
            )):
                folder = plugin / ('mods' if in_mods else 'mod_library') / name
                folder.mkdir(parents=True)
                ini_name = 'mod.ini' if in_mods else 'mod.ini.off'
                (folder / ini_name).write_text(
                    f'[Mod]\nid={name}_{idx}\n'
                    '[TextureOverride_0]\ntarget.path=assets/chr_0026_lastrite/body.fbx\n',
                    encoding='utf-8',
                )

            rpc = build_registry()

            # 1. library.activate with exclusive=False keeps LastriteA active alongside LastriteB
            res = rpc['library.activate'](ctx, {
                'folder': 'LastriteB', 'inMods': False, 'exclusive': False,
            })
            self.assertEqual(res['deactivated'], [])
            active_ids = {e['folder_name'] for e in res['scan']['entries'] if e['active']}
            self.assertEqual(active_ids, {'LastriteA', 'LastriteB'})
            # Switcher state gets multi=lastrite so eff_mod_switcher.dll won't kill the second mod on launch
            state_text = (plugin / 'eff_mod_switcher_state.ini').read_text(encoding='utf-8')
            self.assertIn('multi=lastrite', state_text.splitlines())

            # 2. ecosystem.mods.toggle with exclusive=False also preserves same-char peers
            eco_res = rpc['ecosystem.mods.toggle'](ctx, {
                'ecosystem': 'eff', 'modId': 'LastriteC', 'enabled': True, 'exclusive': False,
            })
            active_eco = {e['id'] for e in eco_res['scan']['entries'] if e['enabled']}
            self.assertEqual(active_eco, {'LastriteA', 'LastriteB', 'LastriteC'})

            # 3. library.batchAction activate with exclusive=False preserves same-char peers
            batch_res = rpc['library.batchAction'](ctx, {
                'ecosystem': 'eff',
                'action': 'activate',
                'exclusive': False,
                'items': [{'folder': 'LastriteD', 'inMods': False}],
            })
            active_batch = {e['folder_name'] for e in batch_res['scan']['entries'] if e['active']}
            self.assertEqual(active_batch, {'LastriteA', 'LastriteB', 'LastriteC', 'LastriteD'})

            # 4. library.activate with exclusive=True disables all same-char peers
            ex_res = rpc['library.activate'](ctx, {
                'folder': 'LastriteA', 'inMods': True, 'exclusive': True,
            })
            self.assertEqual(set(ex_res['deactivated']), {'LastriteB', 'LastriteC', 'LastriteD'})
            active_ex = {e['folder_name'] for e in ex_res['scan']['entries'] if e['active']}
            self.assertEqual(active_ex, {'LastriteA'})

            # 5. library.profiles.apply with exclusive=False restores multiple mods for the same character
            prof = save_mod_profile(
                base / 'data',
                name='DualLastrite',
                ecosystem='eff',
                active_mods=['LastriteA', 'LastriteB'],
            )
            prof_res = rpc['library.profiles.apply'](ctx, {
                'id': prof['id'], 'ecosystem': 'eff', 'exclusive': False,
            })
            active_prof = {e['folder_name'] for e in prof_res['scan']['entries'] if e['active']}
            self.assertEqual(active_prof, {'LastriteA', 'LastriteB'})

    def test_groups_sanitize_and_persist(self):
        with tempfile.TemporaryDirectory() as td:
            data_root = Path(td) / 'data'
            pdir = Path(td) / 'plugin'
            saved = mlm.save_library_groups(
                data_root,
                pdir,
                [
                    {'id': 'g1', 'name': '  Favs ', 'members': ['eff:a', 'eff:a', 'eff:b']},
                    {'id': 'g1', 'name': 'Dup', 'members': ['eff:c']},
                    {'id': 'g3', 'name': '   ', 'members': []},
                    {'name': 'NoId', 'members': ['eff:d'], 'order': 2},
                ],
            )
            names = [g['name'] for g in saved]
            self.assertEqual(names, ['Favs', 'Dup', 'NoId'])
            self.assertEqual(len({g['id'] for g in saved}), 3)
            self.assertEqual(saved[0]['members'], ['eff:a', 'eff:b'])
            self.assertTrue(saved[2]['id'])
            loaded = mlm.list_library_groups(data_root, pdir)
            self.assertEqual(loaded, saved)

    def test_char_assignments_persist_sanitize_and_follow_rename(self):
        root = Path(__file__).resolve().parents[2]
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            data_root = td_path / 'data'
            pdir = td_path / 'plugin'
            mod = pdir / 'mods' / 'OldName'
            mod.mkdir(parents=True)
            (mod / 'mod.ini').write_text('[Mod]\nid=c\n', encoding='utf-8')

            saved = mlm.save_char_assignments(
                data_root,
                pdir,
                {
                    'overrides': {
                        'eff:f:/x/oldname': 'zhuangfangyi',
                        'eff:/bad': 'other',
                    },
                    'ungrouped': ['eff:/y/OldName', 'eff:/y/OldName', 'eff:f:/x/oldname'],
                },
            )
            self.assertEqual(saved['overrides'], {'eff:f:/x/oldname': 'zhuangfangyi'})
            self.assertEqual(saved['ungrouped'], ['eff:/y/OldName'])
            self.assertEqual(
                mlm.list_char_assignments(data_root, pdir),
                {'overrides': {'eff:f:/x/oldname': 'zhuangfangyi'}, 'ungrouped': ['eff:/y/OldName']},
            )

            mlm.rename_eff_mod(root, pdir, 'OldName', 'NewName', True, data_root=data_root)
            updated = mlm.list_char_assignments(data_root, pdir)
            # Windows-style keys are lower-cased by modLogicalKey and stay lower-cased;
            # POSIX-style keys preserve the new folder name's case.
            self.assertEqual(updated['overrides'], {'eff:f:/x/newname': 'zhuangfangyi'})
            self.assertEqual(updated['ungrouped'], ['eff:/y/NewName'])

    def test_case_only_rename_ignore_ini_sync_and_trash_isolation(self):
        root = Path(__file__).resolve().parents[2]
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            data_root = td_path / 'data'
            pdir_a = td_path / 'plugin_a'
            pdir_b = td_path / 'plugin_b'
            (pdir_a / 'mods' / 'MixedCase').mkdir(parents=True)
            (pdir_a / 'mods' / 'MixedCase' / 'mod.ini').write_text('[Mod]\nid=m\n', encoding='utf-8')
            (pdir_a / 'eff_mod_switcher.ini').write_text('toggle_key=END\r\nlanguage=auto\r\n', encoding='utf-8')

            # 1. Case-only rename must succeed without triggering rename_exists.
            res = mlm.rename_eff_mod(root, pdir_a, 'MixedCase', 'mixedcase', True, data_root=data_root)
            self.assertEqual(res['new'], 'mixedcase')
            self.assertTrue((pdir_a / 'mods' / 'mixedcase' / 'mod.ini').is_file())

            # 2. Ignore list syncs into eff_mod_switcher.ini `exclude=`.
            mlm.add_ignored_folder(data_root, pdir_a, 'ExternalTool*')
            ini_text = (pdir_a / 'eff_mod_switcher.ini').read_text(encoding='utf-8')
            self.assertIn('exclude=ExternalTool*', ini_text)
            mlm.remove_ignored_folder(data_root, pdir_a, 'ExternalTool*')
            ini_after = (pdir_a / 'eff_mod_switcher.ini').read_text(encoding='utf-8')
            self.assertNotIn('exclude=', ini_after)

            # 3. Trash list filters by plugin_dir; restore avoids same-char conflict in mods/.
            (pdir_b / 'mods' / 'ModB').mkdir(parents=True)
            (pdir_b / 'mods' / 'ModB' / 'mod.ini').write_text('[Mod]\nid=b\n', encoding='utf-8')
            meta_a = mlm.trash_eff_mod(
                data_root, pdir_a, 'mixedcase', True, char_id='ardelia', char_display='艾尔黛拉'
            )
            meta_b = mlm.trash_eff_mod(data_root, pdir_b, 'ModB', True)
            self.assertEqual([i['id'] for i in mlm.list_eff_trash(data_root, plugin_dir=pdir_a)], [meta_a['id']])
            self.assertEqual([i['id'] for i in mlm.list_eff_trash(data_root, plugin_dir=pdir_b)], [meta_b['id']])

            # Place another active Ardelia mod in pdir_a/mods so restoring meta_a lands safely in mod_library/.
            peer = pdir_a / 'mods' / 'ardelia_active'
            peer.mkdir(parents=True)
            (peer / 'mod.ini').write_text(
                '[Mod]\nid=a2\n[Replace0]\ntarget.asset=S_actor_ardelia_body_01_lod0\n',
                encoding='utf-8',
            )
            restored = mlm.restore_eff_mod(data_root, pdir_a, meta_a['id'], root=root)
            self.assertTrue(restored.get('restored_to_library'))
            self.assertFalse(restored['in_mods'])
            self.assertTrue((pdir_a / 'mod_library' / 'mixedcase' / 'mod.ini.off').is_file())
