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


def _parse_pass_through_ini(
    extra_draw_sections: str = '',
    texture_bind_lines: str = (
        'run = CommandListFaceTextures\n'
        'if $makeup == 0\n'
        '    ResourceFaceDiffuse = ref Resource_FaceA\n'
        'elif $makeup == 1\n'
        '    ResourceFaceDiffuse = ref Resource_FaceB\n'
        'endif\n'
        'run = CommandListFaceSlots\n'
    ),
    extra_sections: str = '',
) -> object:
    """Parse a mod whose component 1 redraws vanilla geometry under overrides.

    ``ResourceFaceDiffuse`` is a caller-side resource alias; the slot helper
    ``CommandListFaceSlots`` binds it to a sampler, which is the shape the
    ``ps-tN = Alias`` tracking has to resolve.
    """
    import tempfile
    from pathlib import Path
    from studio.pipeline.efmi.parser import parse_mod

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / 'mod.ini').write_text(
            '[Constants]\n'
            'global $object_guid = 1\n'
            'global $mod_enabled = 1\n'
            'global $makeup = 0\n'
            '\n'
            '[Key$makeup]\n'
            'key = 7\n'
            'type = cycle\n'
            '$makeup = 0,1\n'
            '\n'
            '[TextureOverride_Component0]\n'
            'hash = aaaaaaa0\n'
            'match_index_count = 300\n'
            'if $mod_enabled && DRAW_TYPE == 4\n'
            '    handling = skip\n'
            '    run = CommandList_Draw_Component0\n'
            'endif\n'
            '\n'
            '[TextureOverride_Component1]\n'
            'hash = aaaaaaa1\n'
            'match_index_count = 200\n'
            'if $mod_enabled && DRAW_TYPE == 4\n'
            '    handling = skip\n'
            '    run = CommandList_Draw_Component1\n'
            'endif\n'
            '\n'
            '[CommandList_Draw_Component0]\n'
            'ib = ref Resource_IB0\n'
            'drawindexed = 30, 0, 0\n'
            '\n'
            '[CommandList_Draw_Component1]\n'
            + texture_bind_lines +
            'draw = from_caller\n'
            + extra_draw_sections +
            '\n'
            '[CommandListFaceSlots]\n'
            'if ps-t8->Format == DXGI_FORMAT_BC7_UNORM_SRGB\n'
            '    if ResourceFaceDiffuse !== null\n'
            '        ps-t8 = ResourceFaceDiffuse\n'
            '    endif\n'
            'endif\n'
            'ps-t1 = Resource_FaceNormal\n'
            '\n'
            + extra_sections +
            '[Resource_IB0]\n'
            'filename = ib.buf\n'
            '[Resource_FaceDefault]\n'
            'filename = face_default.dds\n'
            '[Resource_FaceA]\n'
            'filename = face_a.dds\n'
            '[Resource_FaceB]\n'
            'filename = face_b.dds\n'
            '[Resource_FaceNormal]\n'
            'filename = face_n.dds\n',
            encoding='utf-8',
        )
        return parse_mod(root)


class FromCallerComponentTests(unittest.TestCase):
    def test_from_caller_only_component_redraws_vanilla_geometry(self):
        from types import SimpleNamespace

        from studio.pipeline.blender.export.transfer import collect_hidden_targets
        from studio.pipeline.efmi.switch_states import pass_through_visible

        parsed = _parse_pass_through_ini()
        body, face = parsed.components[0], parsed.components[1]

        self.assertEqual(len(body.draws), 1)
        self.assertFalse(body.cpu_posed)

        self.assertTrue(face.cpu_posed)
        self.assertEqual(face.draws, [])
        self.assertFalse(face.ib_skip_only)
        self.assertEqual(face.pass_through_conditions, [()])

        # The same inputs collect_hidden_targets is given by the exporter.
        components = {
            cid: {
                'mesh': f'S_actor_face_0{cid}_lod0.mesh',
                'cpu_posed': comp.cpu_posed,
                'pass_through_conditions': list(comp.pass_through_conditions),
                'pass_through_visible': pass_through_visible(
                    comp.pass_through_conditions, parsed.defaults, parsed.key_swaps
                ),
            }
            for cid, comp in ((0, body), (1, face))
        }
        official = {
            token: SimpleNamespace(name=token, hide_render=False)
            for token in ('S_actor_face_00_lod0', 'S_actor_face_01_lod0')
        }
        hidden = collect_hidden_targets(
            {0, 1}, {0}, components, set(), official.__getitem__
        )

        # Component 0 was reconstructed and component 1 redraws the official
        # mesh, so no official object is hidden.
        self.assertEqual(hidden, [])
        self.assertFalse(official['S_actor_face_00_lod0'].hide_render)
        self.assertFalse(official['S_actor_face_01_lod0'].hide_render)

    def test_unreferenced_draw_list_is_not_adopted_by_name(self):
        parsed = _parse_pass_through_ini(
            '[CommandList_Draw_Component5]\n'
            'draw = from_caller\n'
        )
        self.assertNotIn(5, parsed.components)

    def test_pass_through_textures_reach_component_material_state(self):
        face = _parse_pass_through_ini().components[1]
        # Default-visible textures are the component's own material; the
        # switch arms are the component-level counterpart of a draw's
        # ``color_bindings``.  The helper's own guards (a sampler-format probe
        # and the alias null test) are not user switches and stay out of them.
        self.assertEqual(
            face.texture_refs,
            {'Diffuse': 'Resource_FaceA', 'NormalMap': 'Resource_FaceNormal'},
        )
        self.assertEqual(
            face.color_bindings,
            {
                '$makeup == 0': {'Diffuse': 'Resource_FaceA'},
                '$makeup == 1': {'Diffuse': 'Resource_FaceB'},
            },
        )

    def test_helper_slot_without_a_bound_alias_retires_previous_binding(self):
        """A helper rebinding ``ps-tN`` to nothing clears what was bound there."""
        parsed = _parse_pass_through_ini(
            texture_bind_lines=(
                'ResourceFaceDiffuse = ref Resource_FaceA\n'
                'run = CommandListFaceSlots\n'
                'ResourceFaceDiffuse = null\n'
                'run = CommandListFaceSlots\n'
                'if $makeup == 1\n'
                '    ResourceFaceDiffuse = ref Resource_FaceB\n'
                'endif\n'
                'run = CommandListFaceSlots\n'
            ),
        )
        face = parsed.components[1]
        # Clearing the alias takes the default-state diffuse away with it;
        # only the arm that assigns it again gets one.
        self.assertEqual(face.texture_refs, {'NormalMap': 'Resource_FaceNormal'})
        self.assertEqual(
            face.color_bindings,
            {'$makeup == 1': {'Diffuse': 'Resource_FaceB'}},
        )


class NamespacedAliasHelperTests(unittest.TestCase):
    """Perlica Velvet Nocturne: per-part helpers point namespaced aliases at a
    part's maps, then one shared helper binds the aliases to sampler slots."""

    def _parse(self, part_lines: str):
        import tempfile
        from pathlib import Path
        from studio.pipeline.efmi.parser import parse_mod

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'Materials.ini').write_text(
                'namespace = Mats\n'
                '[ResourceCurrentD]\n'
                '[ResourceCurrentN]\n'
                '[ResourceOutfit_D]\n'
                'filename = Textures/Outfit_D.dds\n'
                '[ResourceOutfit_N]\n'
                'filename = Textures/Outfit_N.dds\n',
                encoding='utf-8',
            )
            (root / 'mod.ini').write_text(
                '[Constants]\n'
                'global $mod_enabled = 1\n'
                '\n'
                '[TextureOverride_Component0]\n'
                'hash = aaaaaaa0\n'
                'match_index_count = 300\n'
                'if $mod_enabled && DRAW_TYPE == 4\n'
                '    handling = skip\n'
                '    run = CommandList_Draw_Component0\n'
                'endif\n'
                '\n'
                '[CommandList_Draw_Component0]\n'
                'run = CommandListBind_Outfit\n'
                'ib = ref Resource_IB0\n'
                'drawindexed = 30, 0, 0\n'
                '\n'
                '[CommandListBind_Outfit]\n'
                + part_lines +
                'run = CommandListBindDirectTextures\n'
                '\n'
                '[CommandListBindDirectTextures]\n'
                'ps-t0 = ref Resource\\Mats\\CurrentD\n'
                'ps-t1 = ref Resource\\Mats\\CurrentN\n'
                '\n'
                '[Resource_IB0]\n'
                'filename = ib.buf\n',
                encoding='utf-8',
            )
            return parse_mod(root)

    def test_namespaced_alias_reaches_the_shared_slot_helper(self):
        parsed = self._parse(
            'Resource\\Mats\\CurrentD = ref Resource\\Mats\\Outfit_D\n'
            'Resource\\Mats\\CurrentN = ref Resource\\Mats\\Outfit_N\n'
        )
        self.assertEqual(
            parsed.components[0].draws[0].texture_refs,
            {'Diffuse': 'Resource\\Mats\\Outfit_D', 'NormalMap': 'Resource\\Mats\\Outfit_N'},
        )

    def test_unassigned_alias_binds_nothing(self):
        parsed = self._parse('')
        self.assertEqual(parsed.components[0].draws[0].texture_refs or {}, {})


class DrawCommandProbeTests(unittest.TestCase):
    """Only true draw commands make a section a draw section in its own right."""

    @staticmethod
    def _draw_sections(*helper_lines: str) -> dict[str, list[int]]:
        entry = IniSection('TextureOverride_Component3', lines=[
            'if $mod_enabled && DRAW_TYPE == 4',
            '    handling = skip',
            '    run = CommandList_Draw_Helper',
            'endif',
        ])
        helper = IniSection('CommandList_Draw_Helper', lines=list(helper_lines))
        target = IniSection('CommandListTarget', lines=['drawindexed = 30, 0, 0'])
        return discover_component_entrypoints([entry, helper, target])[1]

    def test_draw_command_in_helper_makes_helper_the_draw_section(self):
        for line in ('draw = from_caller', 'drawindexed = auto', 'Draw = 4096, 0'):
            draw_sections = self._draw_sections('run = CommandListTarget', line)
            self.assertIn('CommandList_Draw_Helper', draw_sections, line)
            self.assertNotIn('CommandListTarget', draw_sections, line)

    def test_draw_like_keys_and_commented_draws_still_forward(self):
        for line in (
            'draworder = 1',
            'draw_distance = 5',
            'drawcount = 12',
            ';draw = from_caller',
            '   ; drawindexed = auto',
        ):
            draw_sections = self._draw_sections('run = CommandListTarget', line)
            self.assertIn('CommandListTarget', draw_sections, line)
            self.assertNotIn('CommandList_Draw_Helper', draw_sections, line)


class SwitchArmMergeTests(unittest.TestCase):
    """One merge serves texture kinds and resource aliases of a switch block."""

    @staticmethod
    def _merge(arms, saved, saw_else):
        from studio.pipeline.efmi.command_parser import _switch_arm_bindings

        return _switch_arm_bindings(
            arms, saved, [], saw_else, {'$makeup': [0, 1]}, set()
        )

    def test_full_chain_needs_no_complement_arm(self):
        self.assertEqual(
            self._merge(
                [('$makeup == 0', {'D': 'A'}), ('$makeup == 1', {'D': 'B'})],
                {}, False,
            ),
            {'$makeup == 0': {'D': 'A'}, '$makeup == 1': {'D': 'B'}},
        )

    def test_partial_chain_restores_saved_state_outside_its_arms(self):
        self.assertEqual(
            self._merge([('$makeup == 1', {'D': 'B'})], {'D': 'A'}, False),
            {'$makeup == 1': {'D': 'B'}, '$makeup == 0': {'D': 'A'}},
        )

    def test_repeated_value_is_recorded_so_neighbours_do_not_leak(self):
        self.assertEqual(
            self._merge(
                [('$makeup == 0', {'D': 'A'}), ('$makeup == 1', {'D': 'A'})],
                {'D': 'A'}, True,
            ),
            {'$makeup == 0': {'D': 'A'}, '$makeup == 1': {'D': 'A'}},
        )


class TakenOverTests(unittest.TestCase):
    """``taken_over``: the entry's run chain skips the original draw."""

    @staticmethod
    def _parse(ini_text: str):
        import tempfile
        from pathlib import Path
        from studio.pipeline.efmi.parser import parse_mod

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'mod.ini').write_text(ini_text, encoding='utf-8')
            return parse_mod(root)

    def _ini(self, entry_lines: str, callback_lines: str) -> str:
        return (
            '[Constants]\n'
            'global $object_guid = 1\n'
            'global $mod_enabled = 1\n'
            'global $draw_a = 1\n'
            '\n'
            '[TextureOverride_EntryPoint_Component7]\n'
            'hash = cde12708\n'
            'match_index_count = 11958\n'
            + entry_lines +
            '\n[CommandList_Component_DrawInstances]\n'
            'handling = skip\n'
            '\n'
            '[CommandList_Draw_Component7]\n'
            'ib = ref Resource_Component7_IB\n'
            + callback_lines +
            '\n[Resource_Component7_IB]\n'
            'filename = Meshes/Component7_IB.buf\n'
        )

    def test_skip_entry_with_custom_draw_is_taken_over(self):
        parsed = self._parse(self._ini(
                'if $mod_enabled && DRAW_TYPE == 4\n'
                '    handling = skip\n'
                '    run = CommandList_Draw_Component7\n'
                'endif\n',
                'if $draw_a\n    drawindexed = 37140, 0, 0\nendif\n'))
        comp = parsed.components[7]
        self.assertEqual(len(comp.draws), 1)
        self.assertTrue(comp.taken_over)
        self.assertFalse(comp.ib_skip_only)
        self.assertFalse(comp.texture_only_passthrough)

    def test_skip_through_shared_command_list_is_taken_over(self):
        parsed = self._parse(self._ini(
                'if $mod_enabled && DRAW_TYPE == 4\n'
                r'    CommandList\EFMIv1\Callback_Component_DrawCustom = ref CommandList_Draw_Component7' + '\n'
                '    run = CommandList_Component_DrawInstances\n'
                'endif\n',
                'if $draw_a\n    drawindexed = 37140, 0, 0\nendif\n'))
        self.assertTrue(parsed.components[7].taken_over)
        self.assertEqual(len(parsed.components[7].draws), 1)

    def test_texture_passthrough_without_skip_is_not_taken_over(self):
        parsed = self._parse(self._ini(
                'if $mod_enabled && DRAW_TYPE == 4\n'
                r'    run = CommandList\EFMIv1\OverrideTextures' + '\n'
                'endif\n',
                'draw = from_caller\n'))
        comp = parsed.components[7]
        self.assertFalse(comp.taken_over)
        self.assertTrue(comp.texture_only_passthrough)

    def test_custom_draw_without_skip_is_not_taken_over(self):
        parsed = self._parse(self._ini(
                'if $mod_enabled && DRAW_TYPE == 4\n'
                '    run = CommandList_Draw_Component7\n'
                'endif\n',
                'if $draw_a\n    drawindexed = 37140, 0, 0\nendif\n'))
        comp = parsed.components[7]
        self.assertFalse(comp.taken_over)
        self.assertEqual(len(comp.draws), 1)

    def test_summary_carries_taken_over(self):
        import json
        from studio.pipeline.efmi.summary import parsed_mod_summary

        parsed = self._parse(self._ini(
                'handling = skip\n',
                'if $draw_a\n    drawindexed = 37140, 0, 0\nendif\n'))
        summary = json.loads(json.dumps(parsed_mod_summary(parsed)))
        self.assertTrue(summary['components']['7']['taken_over'])
        self.assertFalse(
            parsed_mod_summary(self._parse(self._ini(
                'run = CommandList_Draw_Component7\n',
                'if $draw_a\n    drawindexed = 37140, 0, 0\nendif\n',
            )))['components']['7']['taken_over']
        )


class PrimaryIniChoiceTests(unittest.TestCase):
    """Without ``mod.ini`` the sole active INI in the directory is primary."""

    def test_sole_ini_is_chosen_without_mod_ini(self):
        import tempfile
        from pathlib import Path
        from studio.pipeline.efmi.parser import parse_mod

        ini = (
            '[Constants]\nglobal $object_guid = 1\n\n'
            '[CommandList]\nps-t1 = null\n'
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'AuthorName.ini').write_text(ini, encoding='utf-8')
            parsed = parse_mod(root)
            self.assertEqual(parsed.ini_path.name, 'AuthorName.ini')

    def test_disabled_and_backup_inis_are_not_primary(self):
        import tempfile
        from pathlib import Path
        from studio.pipeline.efmi.parser import parse_mod

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'DISABLED_old.ini').write_text(
                '[Constants]\nglobal $object_guid = 2\n', encoding='utf-8')
            (root / 'AuthorName.ini').write_text(
                '[Constants]\nglobal $object_guid = 1\n', encoding='utf-8')
            parsed = parse_mod(root)
            self.assertEqual(parsed.ini_path.name, 'AuthorName.ini')


if __name__ == '__main__':
    unittest.main()
