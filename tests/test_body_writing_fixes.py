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

    def test_a_resource_name_with_hyphens_is_bound_whole(self):
        # ``[\w.]+`` stopped at the first hyphen: ``Resource_Body-D`` was
        # looked up as ``Resource_Body``, found nothing, and the binding was
        # dropped on both paths that read a hand-off line.
        names = ('Resource_Body-D', 'Resource-Body_D')
        resources = {name: ResourceDef(name=name, filename=f'{name}.dds') for name in names}
        draw_list = _Section('CommandList_Draw_Component1', [
            r'Resource\RabbitFX\Diffuse = ref Resource_Body-D',
            r'Resource\RabbitFX\NormalMap = ref Resource-Body_D ; staged',
            'drawindexed = 41307, 0, 0',
        ])
        component = ComponentDef(1, draws=[DrawRange(
            component_id=1, count=41307, first=0, conditions=[],
            mesh_name='m', commented_vertex_count=None,
        )])
        filled = harvest_command_list_default_textures(
            [draw_list], resources, {1: component}, {}
        )
        self.assertEqual(
            component.texture_refs,
            {'Diffuse': 'Resource_Body-D', 'NormalMap': 'Resource-Body_D'},
        )
        self.assertGreaterEqual(filled, 2)
        override = _Section('TextureOverride_PosX_PosY_PosZ_7a378ed4', list(draw_list.lines[:2]))
        component = self._component_with('Diffuse', 'Resource_SlotBackup')
        component.hash = '7a378ed4'
        harvest_command_list_default_textures([override], resources, {1: component}, {})
        self.assertEqual(component.texture_refs['Diffuse'], 'Resource_Body-D')

    def _component_with(self, kind: str, resource: str) -> ComponentDef:
        return ComponentDef(1, draws=[DrawRange(
            component_id=1, count=41307, first=0, conditions=[],
            mesh_name='m', commented_vertex_count=None,
        )], texture_refs={kind: resource})

    def _harvest(self, section, resources, component) -> int:
        return harvest_command_list_default_textures(
            [section], resources, {1: component}, {}
        )

    def test_slot_number_in_a_texture_name_keeps_it_a_material_texture(self):
        # A mod's extracted textures are named after the slot they came from;
        # ``ResourceTexture_ps-t13_Body_D`` is the body diffuse, not a staging
        # copy.  With it bound the component needs nothing from the draw list.
        section = _Section('CommandList_Draw_Component1', [
            r'Resource\RabbitFX\Diffuse = ref Resource_Dress_D',
            'drawindexed = 41307, 0, 0',
        ])
        resources = {
            name: ResourceDef(name=name, filename=f'{name}.dds')
            for name in ('ResourceTexture_ps-t13_Body_D', 'Resource_Dress_D')
        }
        component = self._component_with('Diffuse', 'ResourceTexture_ps-t13_Body_D')
        self.assertEqual(self._harvest(section, resources, component), 0)
        self.assertEqual(component.texture_refs['Diffuse'], 'ResourceTexture_ps-t13_Body_D')

    def test_staged_copy_of_a_slot_is_overridden_by_the_clean_binding(self):
        # ``*SavedDiffuse`` is where a mod parks ps-t0 while it borrows the
        # slot: never a material texture, so the draw list's binding wins.
        section = _Section('CommandList_Draw_Component1', [
            r'Resource\RabbitFX\Diffuse = ref Resource_Dress_D',
            'drawindexed = 41307, 0, 0',
        ])
        resources = {
            name: ResourceDef(name=name, filename=f'{name}.dds')
            for name in ('ResourceDressSavedDiffuse', 'Resource_Dress_D')
        }
        component = self._component_with('Diffuse', 'ResourceDressSavedDiffuse')
        self.assertEqual(self._harvest(section, resources, component), 1)
        self.assertEqual(component.texture_refs['Diffuse'], 'Resource_Dress_D')

    def test_vanilla_dump_of_a_slot_is_overridden_by_the_clean_binding(self):
        # The game's own ps-t14 texture, saved by the mod and bound back onto
        # the slot, is shader-private data (the rainbow regression).
        section = _Section('CommandList_Draw_Component1', [
            r'Resource\RabbitFX\Diffuse = ref Resource_Dress_D',
            'drawindexed = 41307, 0, 0',
        ])
        resources = {
            'Resource_SleeveT14': ResourceDef(
                name='Resource_SleeveT14', filename='Textures/vanilla_t14_9f20bd71.dds'),
            'Resource_Dress_D': ResourceDef(name='Resource_Dress_D', filename='d.dds'),
        }
        component = self._component_with('Diffuse', 'Resource_SleeveT14')
        self.assertEqual(self._harvest(section, resources, component), 1)
        self.assertEqual(component.texture_refs['Diffuse'], 'Resource_Dress_D')

    def test_texture_override_null_cleanup_does_not_bleed_glowmap_to_component(self):
        # A GlowMap bound inside a draw branch and cleared via ``= ref null``
        # afterward must never stick onto ``component.texture_refs``.
        override = _Section('TextureOverride_LOD0.1f3a085f_59172_0', [
            r'Resource\RabbitFx\Diffuse = ref Resource_Base_D',
            'if $swapkey2 == 0',
            '  if $glowkey == 0',
            r'    Resource\RabbitFX\Glowmap = ref Resource_Glow_Clothing1',
            '  else',
            r'    Resource\RabbitFX\Glowmap = ref null',
            '  endif',
            '  drawindexed = 100, 0, 0',
            'endif',
            r'Resource\RabbitFX\Glowmap = ref null',
            'drawindexed = 100, 100, 0',
        ])
        resources = {
            'Resource_Base_D': ResourceDef(name='Resource_Base_D', filename='base.dds'),
            'Resource_Glow_Clothing1': ResourceDef(name='Resource_Glow_Clothing1', filename='glow.dds'),
        }
        component = ComponentDef(
            1,
            hash='1f3a085f',
            draws=[
                DrawRange(component_id=1, count=100, first=0, conditions=[], mesh_name='a', commented_vertex_count=None),
                DrawRange(component_id=1, count=100, first=100, conditions=[], mesh_name='b', commented_vertex_count=None),
            ],
        )
        harvest_command_list_default_textures(
            [override], resources, {1: component}, {'$swapkey2': 0, '$glowkey': 0}
        )
        self.assertEqual(component.texture_refs.get('Diffuse'), 'Resource_Base_D')
        self.assertNotIn('Emissive', component.texture_refs)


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
