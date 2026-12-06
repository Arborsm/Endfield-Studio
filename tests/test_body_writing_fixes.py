"""RabbitFX-only texture bindings and EFMIv1 GPU shape-key sliders."""
import struct
import tempfile
from pathlib import Path
import unittest

import numpy as np

from studio.pipeline.efmi.efmi_v1_shapes import (
    collect_shape_key_controls,
    efmi_v1_draw_shapes,
    read_shape_key_delta,
)
from studio.pipeline.efmi.model import ComponentDef, DrawRange, ResourceDef
from studio.pipeline.efmi.postprocess import harvest_command_list_default_textures


class _Section:
    def __init__(self, name, lines):
        self.name = name
        self.lines = lines


class CommandListTextureTests(unittest.TestCase):
    def test_default_state_texture_is_recovered_from_nested_branches(self):
        section = _Section('CommandList_Draw_Component1', [
            'run = CommandList\\EFMIv1\\OverrideTextures',
            'if $writing == 0',
            '  if $haircolor == 0',
            '    Resource\\RabbitFX\\Diffuse = ref Resource_HairDiffuse.0',
            '  elif $haircolor == 1',
            '    Resource\\RabbitFX\\Diffuse = ref Resource_HairDiffuseW.0',
            '  endif',
            'elif $writing == 1',
            '  if $haircolor == 0',
            '    Resource\\RabbitFX\\Diffuse = ref Resource_HairDiffuse.1',
            '  elif $haircolor == 1',
            '    Resource\\RabbitFX\\Diffuse = ref Resource_HairDiffuseW.1',
            '  endif',
            'endif',
            'run = CommandList\\RabbitFX\\SetTextures',
            'drawindexed = 41307, 0, 0',
        ])
        resources = {
            name: ResourceDef(name=name, filename=f'{name}.dds')
            for name in ('Resource_HairDiffuse.0', 'Resource_HairDiffuse.1',
                         'Resource_HairDiffuseW.0', 'Resource_HairDiffuseW.1')
        }
        component = ComponentDef(1, draws=[DrawRange(
            component_id=1, count=41307, first=0, conditions=[],
            mesh_name='m', commented_vertex_count=None,
        )])
        filled = harvest_command_list_default_textures(
            [section], resources, {1: component}, {'$writing': 0, '$haircolor': 0}
        )
        self.assertGreaterEqual(filled, 1)
        self.assertEqual(component.texture_refs['Diffuse'], 'Resource_HairDiffuse.0')


class ShapeKeySliderTests(unittest.TestCase):
    def _buffers(self, root: Path, component: int, shapes: list[list[tuple[int, tuple[float, float, float]]]]) -> None:
        meshes = root / 'Meshes'
        meshes.mkdir(parents=True, exist_ok=True)
        counts = [len(shape) for shape in shapes]
        starts = [0]
        for count in counts:
            starts.append(starts[-1] + count)
        table = list(starts) + [starts[-1]] * (128 - len(starts))
        configs = bytearray()
        configs += struct.pack('<4f', 1e8, 1e8, 1e8, 0.0)   # quantization
        configs += struct.pack('<4f', 1e-8, 1e-8, 1e-8, 0.0)  # dequantization
        configs += struct.pack('<4I', 0, 0, 0, 0)             # batch vertex offset
        for chunk in range(32):
            configs += struct.pack('<4I', *table[chunk * 4:chunk * 4 + 4])
        ids = bytearray()
        offsets = bytearray()
        for shape in shapes:
            for vertex_id, delta in shape:
                ids += struct.pack('<I', vertex_id)
                offsets += struct.pack('<3e', *delta)
        (meshes / f'Component{component}_ShapeKeyBatchConfigs.buf').write_bytes(bytes(configs))
        (meshes / f'Component{component}_ShapeKeyVertexIds.buf').write_bytes(bytes(ids))
        (meshes / f'Component{component}_ShapeKeyVertexOffsets.buf').write_bytes(bytes(offsets))

    def test_controls_and_deltas_are_read_from_efmi_v1_buffers(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._buffers(root, 3, [
                [(4, (0.01, 0.02, 0.03)), (9, (0.0, 0.0, 0.05))],
                [(2, (0.02, 0.0, 0.0))],
            ])
            sections = [_Section('CommandListShapeKeysValueSet', [
                '$component_id = 3',
                '$shapekey_id = 0',
                '$shapekey_value = $Boobsize',
                'run = CommandListSetShapeKey',
                '$component_id = 3',
                '$shapekey_id = 1',
                '$shapekey_value = $Pregnant',
                'run = CommandListSetShapeKey',
            ])]
            controls = collect_shape_key_controls(sections)
            self.assertEqual(controls, {3: {0: '$Boobsize', 1: '$Pregnant'}})

            delta = read_shape_key_delta(root / 'Meshes', 3, 1)
            self.assertIsNotNone(delta)
            self.assertEqual(delta.shape[0], 3)
            np.testing.assert_allclose(delta[2], np.array([0.02, 0.0, 0.0], dtype=np.float32), atol=1e-3)
            self.assertTrue(np.allclose(delta[0], 0.0))

    def test_draw_shapes_attach_to_component_vb0(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._buffers(root, 6, [[(1, (0.0, 0.0, 0.1))]])
            (root / 'meshes').mkdir(exist_ok=True)
            (root / 'Component6_VB0.buf').write_bytes(b'')
            parsed = type('Parsed', (), {})()
            parsed.all_sections = [_Section('CommandListShapeKeysValueSet', [
                '$component_id = 6', '$shapekey_id = 0',
                '$shapekey_value = $Boobsize', 'run = CommandListSetShapeKey',
            ])]
            parsed.sections = parsed.all_sections
            parsed.components = {
                6: ComponentDef(6, resources={'vb0': 'Resource_Component6_VB0'},
                                draws=[DrawRange(component_id=6, count=3, first=0,
                                                 conditions=[], mesh_name='m',
                                                 commented_vertex_count=None)]),
            }
            parsed.resources = {
                'Resource_Component6_VB0': ResourceDef(
                    name='Resource_Component6_VB0', filename='Component6_VB0.buf'),
            }
            shapes = list(efmi_v1_draw_shapes(root, parsed))
            self.assertEqual(len(shapes), 1)
            base, shape = shapes[0]
            self.assertEqual(base.name, 'Component6_VB0.buf')
            self.assertEqual(shape[1], '$Boobsize')
            self.assertEqual(shape[2].shape[0], 2)


if __name__ == '__main__':
    unittest.main()
