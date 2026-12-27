"""Material assignment diagnostics must distinguish missing slots from missing materials."""
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from tests import _bootstrap  # noqa: F401
import numpy as np

from studio.pipeline.blender.export.materials import material_assignment
from studio.pipeline.blender.export.textures import (
    material_texture_overrides,
    resolve_material_slot_for_kind,
)
from studio.pipeline.efmi.linear_dds import rgba8_unorm_dds


class _DataBlock(dict):
    def __init__(self, name, **props):
        super().__init__(props)
        self.name = name


class MaterialAssignmentDiagnosticsTests(unittest.TestCase):
    def test_shared_textures_apply_to_cloth_but_shadow_retains_its_own_material(self):
        cloth = _DataBlock('cloth', **{
            'eiem_texture._BaseMap': 'base.png',
            'eiem_texture._MetallicGlossMap': 'packed.png',
            'eiem_texture._BumpMap': 'normal.png',
        })
        shadow = _DataBlock('shadow', **{
            'eiem_texture_scale._BaseMap': '1,1',
            'eiem_texture_offset._BaseMap': '0,0',
        })
        mesh = _DataBlock('mesh', eiem_target_asset='shadow_lod0', eiem_asset='other')
        mesh.materials = [shadow]
        draw = SimpleNamespace(name='mask_shadow', data=mesh)
        slots = {'Diffuse': '_BaseMap', 'LightMap': '_MetallicGlossMap', 'NormalMap': '_BumpMap'}
        entry = {'textures': {kind: {'path': kind + '.dds'} for kind in slots}}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pixels = rgba8_unorm_dds(np.zeros((4, 4, 4), dtype=np.uint8))
            for kind in slots:
                (root / (kind + '.dds')).write_bytes(pixels)
            applied, notes = material_texture_overrides(entry, cloth, root, root)
            self.assertEqual({k: Path(v).name for k, v in applied.items()}, {
                slot: kind + '.dds' for kind, slot in slots.items()
            })
            self.assertFalse(notes)
            overrides, warnings = material_texture_overrides(entry, shadow, root, root)
        record = material_assignment(draw, 0, shadow, texture_overrides=overrides, warnings=warnings)
        self.assertEqual(record['target'], 'shadow_lod0')
        self.assertEqual(record['material'], 'shadow')
        self.assertEqual(record['exported_material'], 'shadow')
        self.assertEqual(record['texture_overrides'], {})
        for kind, slot in slots.items():
            warning, = [w for w in record['warnings'] if w.startswith(kind + ':')]
            self.assertIn(slot, warning)
            self.assertIn('shadow', warning)
            self.assertIn('no texture bindings', warning)
            self.assertIn('scale/offset', warning)
            self.assertIn(kind + '.dds', warning)

    def test_donor_diagnostic_identifies_checked_material_not_slot_zero_or_clone(self):
        mesh = _DataBlock('mesh', eiem_asset='multi_pass_lod0')
        mesh.materials = [_DataBlock('primary'), _DataBlock('export_copy')]
        draw = SimpleNamespace(name='pass_1', data=mesh)
        record = material_assignment(draw, 1, _DataBlock('overlay'), template=_DataBlock('donor'))
        self.assertEqual(record['target'], 'multi_pass_lod0')
        self.assertEqual(record['material'], 'donor')
        self.assertEqual(record['source_material'], 'overlay')
        self.assertEqual(record['exported_material'], 'export_copy')

    def test_light_map_does_not_replace_face_mask_and_highlight_does_not_replace_ramp(self):
        face = _DataBlock('face', **{'eiem_texture._SDFMask': 'face.png'})
        prop, warning = resolve_material_slot_for_kind('LightMap', face, Path('mask.dds'))
        self.assertIsNone(prop)
        self.assertIn('_MetallicGlossMap', warning)
        self.assertNotIn('no texture bindings', warning)
        cloth = _DataBlock('cloth', **{
            'eiem_texture._EmissionMap': 'emission.png', 'eiem_texture._SpecRampMap': 'ramp.png',
        })
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'highlight.dds'
            path.write_bytes(rgba8_unorm_dds(np.zeros((64, 64, 4), dtype=np.uint8)))
            prop, warning = resolve_material_slot_for_kind('HighLightMap', cloth, path)
            self.assertIsNone(prop)
            self.assertIn('_HighlightMap/_LineMap', warning)
            self.assertIn('_SpecRampMap', warning)
            self.assertIn('64x64', warning)
            path.write_bytes(rgba8_unorm_dds(np.zeros((16, 64, 4), dtype=np.uint8)))
            self.assertEqual(resolve_material_slot_for_kind('HighLightMap', cloth, path),
                             ('_SpecRampMap', None))
