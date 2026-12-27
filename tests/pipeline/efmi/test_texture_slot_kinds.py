"""Which texture kind a ``ps-tN`` binding is classified as."""
import unittest
from pathlib import Path

from studio.pipeline.efmi.command_parser import IniSection
from studio.pipeline.efmi.command_parser import _infer_ps_slot_kind
from studio.pipeline.efmi.command_parser import format_variable_slots
from studio.pipeline.efmi.command_parser import shader_injected_slots
from studio.pipeline.efmi.model import ResourceDef
from studio.pipeline.efmi.texture_heuristics import TextureKindInference


def _inference(*names: str) -> TextureKindInference:
    # No file exists, so only the name and the format guard decide.
    resources = {name: ResourceDef(name=name, filename=f'{name}.dds') for name in names}
    return TextureKindInference(Path('/nonexistent-m18'), resources)


class FormatVariableGuardTests(unittest.TestCase):
    """Kay Sugar Rush hair: ``$PoolSlotBackupC1[19] = ps-t19->Format`` then a guard on it."""

    RESOURCE = 'Resource_Texture_80231c37_b'
    GUARD = ['$PoolSlotBackupC1[19] == DXGI_FORMAT_BC7_UNORM_SRGB']

    def _kind(self, sections):
        inference = _inference(self.RESOURCE)
        # Elsewhere in the mod ps-t19 holds the linear light map.
        inference.slot_format_hints = {'ps-t19': 'DXGI_FORMAT_BC7_UNORM'}
        inference.format_variables = format_variable_slots(sections)
        return _infer_ps_slot_kind('ps-t19', self.RESOURCE, self.GUARD, inference.infer_texture_kind)

    def test_guard_on_a_variable_holding_the_slot_format_is_the_slot_guard(self):
        backup = IniSection('CommandListBackupTexturesComponent1', lines=[
            '$PoolSlotBackupC1[19] = ps-t19->Format',
        ])
        self.assertEqual(self._kind([backup]), 'Diffuse')

    def test_variable_never_assigned_a_slot_format_leaves_the_mod_wide_hint(self):
        self.assertEqual(self._kind([]), 'LightMap')

    def test_variable_assigned_from_two_slots_names_neither(self):
        backup = IniSection('CommandListBackup', lines=[
            '$PoolSlotBackupC1[19] = ps-t19->Format',
            '$PoolSlotBackupC1[19] = ps-t18->Format',
        ])
        self.assertEqual(self._kind([backup]), 'LightMap')


class ShaderInjectedSlotTests(unittest.TestCase):
    """Perlica Velvet Nocturne: the stocking weave rides on registers its ShaderRegex adds."""

    DECLARATIONS = IniSection('ShaderRegexPerlicaStockNormal.InsertDeclarations', lines=[
        'dcl_resource_texture2d (float,float,float,float) t108',
        'dcl_resource_texture2d (float,float,float,float) t109',
    ])

    def test_declared_registers_are_collected(self):
        self.assertEqual(shader_injected_slots([self.DECLARATIONS]), {'ps-t108', 'ps-t109'})

    def test_material_map_on_an_injected_slot_is_not_a_material_map(self):
        inference = _inference('ResourceWeaveNormal', 'ResourceWeaveAlpha')
        inference.injected_slots = shader_injected_slots([self.DECLARATIONS])
        for slot, name in (('ps-t108', 'ResourceWeaveNormal'), ('ps-t109', 'ResourceWeaveAlpha')):
            self.assertIsNone(_infer_ps_slot_kind(slot, name, [], inference.infer_texture_kind))

    def test_the_same_binding_on_an_ordinary_slot_keeps_its_kind(self):
        inference = _inference('ResourceWeaveNormal')
        inference.injected_slots = shader_injected_slots([self.DECLARATIONS])
        self.assertEqual(
            _infer_ps_slot_kind('ps-t1', 'ResourceWeaveNormal', [], inference.infer_texture_kind),
            'NormalMap',
        )

    def test_mask_on_an_injected_slot_stays_a_mask(self):
        # Masks feed transparency and cutouts, never a material slot.
        inference = _inference('ResourceMask')
        inference.injected_slots = frozenset({'ps-t112'})
        self.assertEqual(
            _infer_ps_slot_kind('ps-t112', 'ResourceMask', [], inference.infer_texture_kind),
            'Mask',
        )


class HandAuthoredWardrobeSuffixTests(unittest.TestCase):
    """Wardrobe INIs spell the official ``_P`` map out as ``...Property``."""

    def test_property_map_is_the_packed_parameter_map(self):
        inference = _inference('ResourceBodyHoseBlackProperty')
        self.assertEqual(
            inference.infer_texture_kind('ResourceBodyHoseBlackProperty'),
            'LightMap',
        )

    def test_property_map_on_an_ordinary_slot_keeps_the_role(self):
        inference = _inference('ResourceBodyHoseBlackProperty')
        self.assertEqual(
            _infer_ps_slot_kind(
                'ps-t17', 'ResourceBodyHoseBlackProperty', [],
                inference.infer_texture_kind,
            ),
            'LightMap',
        )


if __name__ == '__main__':
    unittest.main()
