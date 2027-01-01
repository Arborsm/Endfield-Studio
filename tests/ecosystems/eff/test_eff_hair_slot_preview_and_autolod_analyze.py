"""Unit tests for hair SplitNormalMap slot selection, preview traversal, and Auto-LOD analyze filter."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from studio.cli.analyze import check_switch_alignment, export_naming
from studio.ecosystems.eff.post_export import find_mod_preview_image
from studio.pipeline.blender.export.textures import resolve_material_slot_for_kind
from studio.pipeline.efmi.model import ComponentDef, DrawRange, ParsedMod, ResourceDef
from studio.pipeline.efmi.texture_heuristics import TextureKindInference


class HairSplitNormalSlotTests(unittest.TestCase):
    def test_bound_split_normal_preferred_over_bump_stub(self) -> None:
        hair_mat = {
            'eiem_texture._BaseMap': 'hair_d.dds',
            'eiem_texture._SplitNormalMap': 'hair_hn.dds',
            'eiem_texture_scale._BumpMap': '1,1',
        }
        prop, warn = resolve_material_slot_for_kind('NormalMap', hair_mat, Path('hair_n.dds'))
        self.assertEqual(prop, '_SplitNormalMap')
        self.assertIsNone(warn)

    def test_empty_bump_binding_value_does_not_beat_bound_split_normal(self) -> None:
        hair_mat = {
            'eiem_texture._BaseMap': 'hair_d.dds',
            'eiem_texture._BumpMap': '',
            'eiem_texture._SplitNormalMap': 'hair_hn.dds',
        }
        prop, warn = resolve_material_slot_for_kind('NormalMap', hair_mat, Path('hair_n.dds'))
        self.assertEqual(prop, '_SplitNormalMap')
        self.assertIsNone(warn)

    def test_scale_stub_only_emission_still_falls_back(self) -> None:
        mat = {
            'eiem_texture._BaseMap': 'base.dds',
            'eiem_texture_scale._EmissionMap': '1,1',
        }
        prop, warn = resolve_material_slot_for_kind('Emissive', mat, Path('glow.dds'))
        self.assertEqual(prop, '_EmissionMap')
        self.assertIsNone(warn)

    def test_hn_heuristic_maps_to_split_normal_map(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            res = ResourceDef('Resource_Hair_Normal_hn', filename='hair_hn.dds')
            inf = TextureKindInference(root, {'Resource_Hair_Normal_hn': res})
            self.assertEqual(inf.infer_texture_kind('Resource_Hair_Normal_hn'), 'SplitNormalMap')


class PreviewImageTraversalTests(unittest.TestCase):
    def _write_img(self, path: Path, size: int = 12000) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'\x89PNG\r\n\x1a\n' + b'\x00' * size)
        return path

    def test_stops_before_character_category_folder_under_mods(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mods = Path(tmp) / 'Mods'
            char_dir = mods / 'Si'
            mod_dir = char_dir / 'NoM_Si_InkProxy'
            self._write_img(char_dir / '_cover.png', size=50000)
            self.assertIsNone(find_mod_preview_image(mod_dir))

            local = self._write_img(mod_dir / 'photo_local.jpg', size=10000)
            self.assertEqual(find_mod_preview_image(mod_dir), local)

    def test_single_wrapper_folder_cover_still_discovered(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mods = Path(tmp) / 'Mods'
            wrapper = mods / 'Gilberta' / 'Gilberta_Archive'
            mod_dir = wrapper / 'Gilberta_Inner'
            mod_dir.mkdir(parents=True)
            cover = self._write_img(wrapper / '1.png', size=20000)
            self.assertEqual(find_mod_preview_image(mod_dir), cover)


class AnalyzeAutoLodFilterTests(unittest.TestCase):
    def test_export_naming_and_switch_alignment_ignore_autolod_parts(self) -> None:
        draw = DrawRange(
            component_id=0, count=300, first=0, conditions=[],
            mesh_name='cloth_01', commented_vertex_count=None,
            resources={'ib': 'IB0'},
        )
        comp = ComponentDef(0, hash='aaaa0000', draws=[draw])
        parsed = ParsedMod(
            root=Path('.'),
            ini_path=Path('mod.ini'),
            components={0: comp},
            resources={},
            defaults={},
            key_swaps={},
            filters={},
            pre_kv={},
            sections=[],
        )
        with tempfile.TemporaryDirectory() as tmp:
            pkg = Path(tmp)
            (pkg / 'mod.ini').write_text(
                '[Mod]\nid=test\n\n'
                '[PartC0_cloth_01]\n'
                'mesh=meshes/c0.effres\n'
                'visible=1\n\n'
                '[PartC0_cloth_01_autolod1]\n'
                'mesh=meshes/c0_autolod1.effres\n'
                'visible=1\n\n'
                '[PartC0_cloth_01_autolod2]\n'
                'mesh=meshes/c0_autolod2.effres\n'
                'visible=1\n\n'
                '[PartC0_cloth_01_autolod3]\n'
                'mesh=meshes/c0_autolod3.effres\n'
                'visible=1\n',
                encoding='utf-8',
            )
            naming = export_naming(parsed, pkg)
            self.assertEqual(naming['parts'], 1)
            self.assertEqual(naming['naming'], 'current')
            align = check_switch_alignment(parsed, pkg)
            self.assertEqual(align.get('unknown_parts', []), [])
            self.assertEqual(align.get('doubled_parts', []), [])


if __name__ == '__main__':
    unittest.main()
