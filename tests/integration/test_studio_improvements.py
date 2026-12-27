"""Regression tests for material-setter branch pruning, mod profiles/conflicts,
viewer cover saving, and conversion health summaries."""
from __future__ import annotations

import base64
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

from studio.cli.convert import summarize_export_health
from studio.core.mod_profiles import (
    compute_character_conflicts,
    delete_mod_profile,
    get_mod_profile,
    list_mod_profiles,
    save_mod_profile,
)
from studio.core.procstream import parse_artifact_line
from studio.pipeline.efmi.material_setters import MaterialSelection, _merge_material_branches
from studio.server.context import ServerContext
from studio.server.methods import viewer as viewer_mod
from studio.server.rpc import JsonRpcError


class TestMaterialBranchPruning(unittest.TestCase):
    def test_guarded_set_and_restore_collapses_to_none_without_explosion(self):
        # Simulates 20 sequential SuperSet + SuperRestore blocks with the same guard G
        setter = MaterialSelection('', {}, [('$swapkey16 == 0', {'Diffuse': 'ResD1'}), ('$swapkey16 == 1', {'Diffuse': 'ResD2'})])
        current = None
        for i in range(20):
            guard = f'ps == 1718.1 && $est_color_use{i:03d} == 1'
            # Set branch: if guard -> setter, else -> current
            after_set = _merge_material_branches([guard, None], [setter, current])
            self.assertIsNotNone(after_set)
            # Restore branch: if guard -> None, else -> after_set
            current = _merge_material_branches([guard, None], [None, after_set])
            # Exact G && !G pruning must collapse current cleanly back to None every iteration!
            self.assertIsNone(current)


class TestModProfilesAndConflicts(unittest.TestCase):
    def test_compute_character_conflicts_detects_same_and_cross_eco(self):
        entries = [
            {'folder_name': 'mod_a', 'active': True, 'char_display': '庄方宜'},
            {'folder_name': 'mod_b', 'active': True, 'char_display': '庄方宜'},
            {'folder_name': 'mod_c', 'active': True, 'char_display': '艾尔黛拉'},
            {'folder_name': 'mod_d', 'active': False, 'char_display': '艾尔黛拉'},
        ]
        res = compute_character_conflicts(
            entries,
            other_active_by_char={'艾尔黛拉': [('efmi', 'ardelia_efmi')]},
        )
        self.assertEqual(res['totalConflicts'], 2)
        self.assertTrue(res['byCharacter']['庄方宜']['sameEcosystem'])
        self.assertEqual(res['byCharacter']['庄方宜']['activeCount'], 2)
        self.assertFalse(res['byCharacter']['艾尔黛拉']['sameEcosystem'])
        self.assertEqual(res['byCharacter']['艾尔黛拉']['crossEcosystems'], ['efmi'])

    def test_other_unclassified_mods_do_not_count_as_character_conflict(self):
        # Two active MMD motion/logic libraries: both resolve to char_id=other and
        # share the "其他 / 未分组" display bucket, which must not be a conflict.
        entries = [
            {'folder_name': 'Dance_MotionPack', 'active': True, 'char_id': 'other', 'char_display': '其他 / 未分组'},
            {'folder_name': 'TougenRenka3P', 'active': True, 'char_id': 'other', 'char_display': '其他 / 未分组'},
            {'folder_name': 'ModA', 'active': True, 'char_id': 'zhuangfangyi', 'char_display': '庄方宜'},
            {'folder_name': 'ModB', 'active': True, 'char_id': 'zhuangfangyi', 'char_display': '庄方宜'},
        ]
        res = compute_character_conflicts(entries)
        self.assertEqual(res['totalConflicts'], 1)
        self.assertNotIn('其他 / 未分组', res['byCharacter'])
        self.assertIn('庄方宜', res['byCharacter'])

    def test_character_ids_separate_variants_and_ignore_synthetic_labels(self):
        entries = [
            {'folder_name': cid, 'active': True, 'char_id': cid, 'char_display': label}
            for cid, label in [('base', 'Same'), ('ult', 'Same'), ('other', 'Same'),
                               ('', '未归类'), ('', '未归类'), ('', 'Other / Ungrouped'),
                               ('', 'Other / Ungrouped'), ('unknown', 'Same')]
        ]
        self.assertEqual(compute_character_conflicts(entries)['totalConflicts'], 0)
        entries += [dict(e, folder_name=e['folder_name'] + '2') for e in entries[:2]]
        conflicts = compute_character_conflicts(entries)
        self.assertEqual(conflicts['totalConflicts'], 2)
        self.assertEqual(conflicts['byModId']['base']['otherMods'], ['base2'])
        self.assertEqual(conflicts['byModId']['ult']['otherMods'], ['ult2'])

    def test_mod_profile_save_list_get_delete_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            saved = save_mod_profile(
                root,
                name='Daily',
                ecosystem='eff',
                active_mods=['mod_a', 'mod_b'],
                state_snapshots={'mod_a': '$swapkey0=1\n'},
            )
            self.assertEqual(saved['name'], 'Daily')
            listed = list_mod_profiles(root, ecosystem='eff')
            self.assertEqual(len(listed), 1)
            loaded = get_mod_profile(root, saved['id'])
            self.assertEqual(loaded['activeMods'], ['mod_a', 'mod_b'])
            self.assertEqual(loaded['stateIni']['mod_a'], '$swapkey0=1\n')
            self.assertTrue(delete_mod_profile(root, saved['id']))
            self.assertEqual(list_mod_profiles(root, ecosystem='eff'), [])


class TestViewerSavePreviewAndHealth(unittest.TestCase):
    def test_viewer_save_preview_writes_4x3_jpeg_and_blocks_official(self):
        from PIL import Image

        buf = io.BytesIO()
        Image.new('RGB', (640, 360), color=(40, 120, 220)).save(buf, format='PNG')
        data_url = 'data:image/png;base64,' + base64.b64encode(buf.getvalue()).decode('ascii')

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            mod_dir = root / 'my_mod'
            mod_dir.mkdir()
            official_dir = root / 'inputs' / 'eff-character-sources' / 'chr_0025_ardelia_postmodel.eff'
            official_dir.mkdir(parents=True)

            ctx = ServerContext(stdout=io.BytesIO(), data_root=root, resource_root=root)
            reg = {}
            viewer_mod.register(reg)

            res = reg['viewer.savePreview'](ctx, {'packageDir': str(mod_dir), 'dataUrl': data_url})
            self.assertTrue(res['ok'])
            preview = mod_dir / 'preview.jpg'
            self.assertTrue(preview.is_file())
            with Image.open(preview) as im:
                self.assertEqual(im.size, (480, 360))  # 4:3 crop from 640x360

            with self.assertRaises(JsonRpcError):
                reg['viewer.savePreview'](ctx, {'packageDir': str(official_dir), 'dataUrl': data_url})

    def test_summarize_export_health_and_artifact_parser(self):
        with tempfile.TemporaryDirectory() as td:
            pkg = Path(td) / 'pkg'
            pkg.mkdir()
            (pkg / 'a.mesh').write_bytes(b'EFFMESH\x00')
            (pkg / 'b.dds').write_bytes(b'DDS ')
            (pkg / 'preview.jpg').write_bytes(b'\xff\xd8')
            (pkg / 'mod.ini').write_text(
                '[KeySwitch0]\nkey=F4\n[Control0]\nname=chest\n[ResourcePhysics0]\n',
                encoding='utf-8',
            )
            logs = Path(td) / 'logs'
            logs.mkdir()
            (logs / 'fast.log').write_text('DEGENERATE_TRIANGLES_REPAIRED M0 uv=3 position=2 normals=1\n', encoding='utf-8')

            health = summarize_export_health(pkg, logs)
            self.assertEqual(health['meshes'], 1)
            self.assertEqual(health['textures'], 1)
            self.assertEqual(health['switches'], 1)
            self.assertEqual(health['controls'], 1)
            self.assertTrue(health['physics'])
            self.assertEqual(health['repairedTriangles'], 6)
            self.assertTrue(health['hasPreview'])

            line = 'HEALTH ' + json.dumps(health)
            self.assertEqual(parse_artifact_line(line), ('health', json.dumps(health)))


class TestViewerStabilityAndSurtrDetection(unittest.TestCase):
    def test_surtr_42_and_crossib_never_detect_as_rossi(self):
        from studio.core.characters import auto_detect_character

        with tempfile.TemporaryDirectory() as td:
            # 1. Nested '42' folder under Laevatain wrapper with CrossIBClassifier.ini
            mod1 = Path(td) / 'Laevatain Red Rosa by LunarBun 1.40 FIX' / '42'
            mod1.mkdir(parents=True)
            (mod1 / 'CrossIBClassifier.ini').write_text('; helper\n', encoding='utf-8')
            (mod1 / 'mod.ini').write_text('[TextureOverrideComponent0]\n', encoding='utf-8')
            cid1, _ = auto_detect_character(REPO, mod1)
            self.assertEqual(cid1, 'laevatain')

            # 2. Standalone '42' folder with CrossIBClassifier.ini
            mod2 = Path(td) / '42'
            mod2.mkdir()
            (mod2 / 'CrossIBClassifier.ini').write_text('; helper\n', encoding='utf-8')
            (mod2 / 'mod.ini').write_text('[TextureOverrideComponent0]\n', encoding='utf-8')
            cid2, _ = auto_detect_character(REPO, mod2)
            self.assertEqual(cid2, 'laevatain')

            # 3. '史尔特尔' / 'Surtr' alias
            mod3 = Path(td) / '史尔特尔_红裙'
            mod3.mkdir()
            (mod3 / 'mod.ini').write_text('[TextureOverrideComponent0]\n', encoding='utf-8')
            cid3, _ = auto_detect_character(REPO, mod3)
            self.assertEqual(cid3, 'laevatain')

    def test_sidecar_stdout_isolated_from_stray_prints(self):
        """Even if backend code prints to stdout, JSON-RPC stdout must stay 100% pure JSON."""
        import subprocess
        script = (
            'import json, sys\n'
            'from studio.server.__main__ import _isolate_protocol_stdout\n'
            'proto = _isolate_protocol_stdout()\n'
            'print("[deps] noisy stdout message")\n'
            'proto.write(b\'{"jsonrpc":"2.0","id":1,"result":{"ok":true}}\\n\')\n'
            'proto.flush()\n'
        )
        cp = subprocess.run(
            [sys.executable, '-c', script],
            cwd=str(REPO),
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(cp.returncode, 0, cp.stderr)
        lines = [ln for ln in cp.stdout.splitlines() if ln.strip()]
        self.assertEqual(len(lines), 1, f'unexpected stdout lines: {lines!r}')
        self.assertEqual(json.loads(lines[0]), {'jsonrpc': '2.0', 'id': 1, 'result': {'ok': True}})
        self.assertIn('[deps] noisy stdout message', cp.stderr)

    def test_dynamic_operator_and_weapon_discovery_without_whitelist(self):
        from studio.core.viewer_index import is_catalog_weapon, is_playable_operator, operator_sort_order

        # Known and newly patched operators are included automatically
        self.assertTrue(is_playable_operator('chr_0039_mimino_postmodel'))
        self.assertTrue(is_playable_operator('chr_0045_newop_postmodel'))
        self.assertGreater(operator_sort_order('chr_0045_newop_postmodel'), operator_sort_order('chr_0039_mimino_postmodel'))
        # Memory shells, story/ult variants, and test rigs stay excluded
        self.assertFalse(is_playable_operator('chr_0045_newop_postmodel_memory_shell'))
        self.assertFalse(is_playable_operator('chr_0030_zhuangfy_ult_postmodel'))
        self.assertFalse(is_playable_operator('chr_0003_endminfunmasked_postmodel'))
        self.assertFalse(is_playable_operator('chr_0037_minghe02_postmodel'))
        self.assertFalse(is_playable_operator('chr_9003_loli_postmodel'))
        # Newly patched base weapons included; refined/vfx variants excluded
        self.assertTrue(is_catalog_weapon('wpn_sword_0099'))
        self.assertFalse(is_catalog_weapon('wpn_sword_0099_refined'))
        self.assertFalse(is_catalog_weapon('p_cinematic_e1m1pelicaweaponeffect'))


if __name__ == '__main__':
    unittest.main()
