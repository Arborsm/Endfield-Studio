"""Unit tests for material-slot pass expansion and unmodified target filtering."""
import unittest
from types import SimpleNamespace

from studio.pipeline.blender.export.materials import (
    material_slot_for_object,
    renderer_material_pass_slots,
    should_neutralize_inherited_hair_brow_mask,
)
from studio.pipeline.blender.export.transfer import filter_unmodified_targets


class MeshObject(dict):
    def __init__(self, name='mesh', polygons=1, **props):
        super().__init__(**props)
        self.name = name
        self.hide_render = False
        self.data = SimpleNamespace(polygons=list(range(polygons)))


class MaterialVariantTransferTests(unittest.TestCase):
    def test_cross_ib_keeps_consumer_material_even_on_unchanged_geometry(self):
        from studio.pipeline.efmi.bone_offsets import reassign_cross_component_draws
        from studio.pipeline.blender.export.transfer import expand_renderer_material_passes
        draw = SimpleNamespace(resources={'vb2': 'Resource_aabbccdd_Blend'})
        provider = SimpleNamespace(component_id=4, hash='aabbccdd', draws=[])
        consumer = SimpleNamespace(component_id=0, hash='11223344', draws=[draw])
        reassign_cross_component_draws({4: provider, 0: consumer})
        self.assertEqual(provider.draws, [draw])
        self.assertEqual(consumer.draws, [])
        mesh = MeshObject(efmi_component=4, efmi_material_component=draw.material_component_id)
        entries = {4: {'material_slot': 1}, 0: {'material_slot': 0}}
        official = SimpleNamespace(name='original', data=mesh.data, material_slots=[None])
        expanded, _ = expand_renderer_material_passes([mesh], entries, {0: official, 4: official}, {})
        self.assertEqual(mesh['efmi_component'], 4)
        self.assertEqual(material_slot_for_object(mesh, entries[4]), 0)
        kept, _ = filter_unmodified_targets(expanded, lambda obj: obj.name, lambda token: official,
                                             {}, {'mesh': 1.0}, {})
        self.assertEqual(kept, [mesh])

    def test_full_coverage_mesh_with_joint_material_is_exported(self):
        mesh = MeshObject(efmi_colour_conditions_json='{"$a":[0],"$b":[1]}')
        official = SimpleNamespace(name='original', data=mesh.data)
        kept, skipped = filter_unmodified_targets(
            [mesh], lambda obj: obj.name, lambda token: official,
            {}, {'mesh': 1.0}, {},
        )
        self.assertEqual(kept, [mesh])
        self.assertEqual(skipped, [])

    def test_rest_geometry_match_does_not_discard_shape_only_replacement(self):
        mesh = MeshObject(efmi_shape_keys='width,height')
        official = SimpleNamespace(name='original', data=mesh.data)
        kept, skipped = filter_unmodified_targets(
            [mesh], lambda obj: obj.name, lambda token: official, {}, {'mesh': 1.0}, {},
        )
        self.assertEqual(kept, [mesh])
        self.assertFalse(skipped)

    def test_unmodified_mesh_without_variant_is_skipped(self):
        mesh = MeshObject()
        official = SimpleNamespace(name='original', data=mesh.data)
        kept, skipped = filter_unmodified_targets(
            [mesh], lambda obj: obj.name, lambda token: official,
            {}, {'mesh': 1.0}, {},
        )
        self.assertEqual(kept, [])
        self.assertEqual(skipped[0]['object'], 'mesh')

    def test_renderer_pass_group_is_skipped_or_kept_as_one_logical_draw(self):
        primary = MeshObject(
            'hair', efmi_render_pass_group='hair#renderer-passes',
            efmi_render_pass_slot=0,
        )
        extra = MeshObject(
            'hair__mpass1', efmi_render_pass_group='hair#renderer-passes',
            efmi_render_pass_slot=1, efmi_render_pass_primary='hair',
        )
        primary.data = extra.data = SimpleNamespace(polygons=[1, 2, 3])
        official = SimpleNamespace(name='official', data=primary.data)
        coverage = {'hair': 1.0, 'hair__mpass1': 1.0}

        kept, skipped = filter_unmodified_targets(
            [primary, extra], lambda obj: 'target', lambda token: official,
            {}, coverage, {},
        )
        self.assertEqual(kept, [])
        self.assertEqual(skipped[0]['object'], 'hair')

        kept, skipped = filter_unmodified_targets(
            [primary, extra], lambda obj: 'target', lambda token: official,
            {}, coverage, {'hair__mpass1': True},
        )
        self.assertEqual(kept, [primary, extra])
        self.assertEqual(skipped, [])

    def test_explicit_effective_material_slot_wins(self):
        obj = MeshObject(efmi_effective_material_slot=2)
        self.assertEqual(material_slot_for_object(obj, {'material_slot': 0}), 2)


    def test_inherited_hair_brow_mask_neutralized_only_for_uv_mismatch(self):
        material = {
            'eiem_texture._HairBrowMask': 'official_mask',
            'eiem_float._HairBrowMaskThreshold': '0.5',
        }
        self.assertTrue(
            should_neutralize_inherited_hair_brow_mask(material, {}, False)
        )
        self.assertFalse(
            should_neutralize_inherited_hair_brow_mask(material, {}, True)
        )
        self.assertFalse(
            should_neutralize_inherited_hair_brow_mask(
                material, {'_HairBrowMask': 'custom_mask'}, False
            )
        )
        self.assertFalse(
            should_neutralize_inherited_hair_brow_mask({}, {}, False)
        )

    def test_renderer_material_pass_slots_repeat_only_last_submesh(self):
        self.assertEqual(renderer_material_pass_slots(1, 3, 0), [0, 1, 2])
        self.assertEqual(renderer_material_pass_slots(3, 5, 0), [0])
        self.assertEqual(renderer_material_pass_slots(3, 5, 1), [1])
        self.assertEqual(renderer_material_pass_slots(3, 5, 2), [2, 3, 4])
        self.assertEqual(renderer_material_pass_slots(2, 2, 1), [1])
        self.assertEqual(renderer_material_pass_slots(1, 2, 2), [])


if __name__ == '__main__':
    unittest.main()
