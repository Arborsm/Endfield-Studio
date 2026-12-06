"""Unit tests for EFF mod library management and archive extraction."""
import tempfile
import unittest
import zipfile
from pathlib import Path

import _bootstrap  # noqa: F401

import studio.core.mod_library.manager as mlm
from studio.pipeline.efmi.texture_variants import _build_material_envelope


class ModLibraryManagerTests(unittest.TestCase):
    def test_import_archive_switch_edit_and_activation_cycle(self):
        root = Path(__file__).resolve().parents[1]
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
        root = Path(__file__).resolve().parents[1]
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
