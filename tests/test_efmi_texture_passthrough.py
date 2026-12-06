"""Unit tests for texture-only pass-through EFMI component detection."""
import unittest

from studio.pipeline.efmi.component_scan import discover_component_entrypoints
from studio.pipeline.efmi.model import IniSection


class TexturePassthroughTests(unittest.TestCase):
    def test_texture_override_only_preserves_original_geometry(self):
        entry = IniSection('TextureOverride_EntryPoint_Component2', lines=[
            'if $mod_enabled && DRAW_TYPE == 4',
            r'    run = CommandList\EFMIv1\OverrideTextures',
            'endif',
        ])
        components, _ = discover_component_entrypoints([entry])
        self.assertTrue(components[2].texture_only_passthrough)

    def test_explicit_skip_still_intercepts_geometry(self):
        entry = IniSection('TextureOverride_EntryPoint_Component2', lines=[
            r'run = CommandList\EFMIv1\OverrideTextures',
            'handling = skip',
        ])
        components, _ = discover_component_entrypoints([entry])
        self.assertFalse(components[2].texture_only_passthrough)

    def test_commented_out_efmiv1_draw_list_hides_the_original(self):
        entry = IniSection('TextureOverride_EntryPoint_Component3', lines=[
            'hash = 1377f2c3',
            'if $mod_enabled && DRAW_TYPE == 4',
            r'    CommandList\EFMIv1\Callback_Component_DrawCustom = ref CommandList_Draw_Component3',
            '    run = CommandList_Component_DrawInstances',
            'endif',
        ])
        callback = IniSection('CommandList_Draw_Component3', lines=[
            '; No matching objects found for this component in Blender.',
            r';run = CommandList\EFMIv1\OverrideTextures',
            ';drawindexed = INDEX_COUNT, FIRST_INDEX, 0',
        ])
        initializer = IniSection('CommandList_Component_DrawInstances', lines=[
            'handling = skip',
        ])
        components, _ = discover_component_entrypoints(
            [entry, callback, initializer]
        )
        self.assertFalse(components[3].texture_only_passthrough)

    def test_empty_object_system_callback_still_keeps_vanilla_geometry(self):
        entry = IniSection('TextureOverride_EntryPoint_Component2', lines=[
            'if $mod_enabled && DRAW_TYPE == 4',
            r'    CommandList\EFMIv1\Callback_Component_DrawCustom = ref CommandList001',
            '    run = CommandList_Component_DrawInstances',
            'endif',
        ])
        callback = IniSection('CommandList001', lines=['; intentionally empty'])
        components, _ = discover_component_entrypoints([entry, callback])
        self.assertTrue(components[2].texture_only_passthrough)

    def test_skeleton_only_efmiv1_callback_hides_the_original(self):
        entry = IniSection('TextureOverride_EntryPoint_Component4', lines=[
            'hash = f4a1e053',
            r'CommandList\EFMIv1\Callback_Component_DrawCustom = ref CommandList_Draw_Component4',
            'run = CommandList_Component_DrawInstances',
        ])
        callback = IniSection('CommandList_Draw_Component4', lines=[
            r'run = CommandList\EFMIv1\OverrideTextures',
            '; This GPU component was removed from the blueprint. It binds or draws no mesh.',
        ])
        initializer = IniSection('CommandList_Component_DrawInstances', lines=[
            'handling = skip',
        ])
        components, _ = discover_component_entrypoints(
            [entry, callback, initializer]
        )
        self.assertFalse(components[4].texture_only_passthrough)

    def test_efmiv1_pass_through_draw_keeps_the_original(self):
        entry = IniSection('TextureOverride_EntryPoint_Component2', lines=[
            r'CommandList\EFMIv1\Callback_Component_DrawCustom = ref CommandList_Draw_Component2',
            'run = CommandList_Component_DrawInstances',
        ])
        callback = IniSection('CommandList_Draw_Component2', lines=[
            r'run = CommandList\EFMIv1\OverrideTextures',
            'drawindexed = INDEX_COUNT, FIRST_INDEX, 0',
        ])
        components, _ = discover_component_entrypoints([entry, callback])
        self.assertTrue(components[2].texture_only_passthrough)
