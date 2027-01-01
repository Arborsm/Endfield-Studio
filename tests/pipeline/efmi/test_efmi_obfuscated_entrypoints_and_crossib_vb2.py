"""Unit tests for obfuscated callbacks, post-run merged_skeleton_id, and vb2-name CrossIB lookup."""
from __future__ import annotations

import unittest

from studio.pipeline.efmi.bone_offsets import (
    reassign_cross_component_draws,
    resolve_draw_bone_offset,
)
from studio.pipeline.efmi.component_scan import discover_component_entrypoints
from studio.pipeline.efmi.model import ComponentDef, DrawRange, IniSection


class ObfuscatedEntrypointAndCrossIbVb2Tests(unittest.TestCase):
    def test_obfuscated_override_only_callback_with_skip_hides_original(self) -> None:
        initializer = IniSection(
            'CommandListk1dac0c75b6b6',
            lines=['handling = skip', r'run = CommandList\EFMIv1\Component_DrawInstances'],
        )
        cb_skip = IniSection(
            'CommandListk48d64e24ff54',
            lines=[r'run = CommandList\EFMIv1\OverrideTextures'],
        )
        cb_pass = IniSection(
            'CommandListkca1e1c3c3761',
            lines=[
                r'run = CommandList\EFMIv1\OverrideTextures',
                'drawindexed = INDEX_COUNT, FIRST_INDEX, 0',
            ],
        )
        entry_skip = IniSection(
            'TextureOverride004',
            kv={'hash': 'b5915079', 'match_index_count': '13728'},
            lines=[
                'if $k0 && DRAW_TYPE == 4',
                r'    $\EFMIv1\component_id = 10',
                r'    $\EFMIv1\skip_skeleton_override = 1',
                r'    CommandList\EFMIv1\Callback_Component_DrawCustom = ref CommandListk48d64e24ff54',
                '    run = CommandListk1dac0c75b6b6',
                'endif',
            ],
        )
        entry_pass = IniSection(
            'TextureOverride010',
            kv={'hash': '7289c46d', 'match_index_count': '2148'},
            lines=[
                'if $k0 && DRAW_TYPE == 4',
                r'    $\EFMIv1\component_id = 13',
                r'    CommandList\EFMIv1\Callback_Component_DrawCustom = ref CommandListkca1e1c3c3761',
                '    run = CommandListk1dac0c75b6b6',
                'endif',
            ],
        )
        components, _ = discover_component_entrypoints(
            [initializer, cb_skip, cb_pass, entry_skip, entry_pass]
        )
        self.assertFalse(components[10].texture_only_passthrough)
        self.assertTrue(components[13].texture_only_passthrough)

    def test_post_run_entrypoint_sets_merged_skeleton_id(self) -> None:
        entry = IniSection(
            'TextureOverride372',
            kv={'hash': 'abcd1234', 'match_index_count': '9000'},
            lines=['post run = CommandListD372'],
        )
        post_sec = IniSection(
            'CommandListD372',
            lines=[
                r'$\EFMIv1\component_id = 3',
                r'CommandList\EFMIv1\Callback_Component_DrawCustom = ref CommandListDrawC3',
            ],
        )
        draw_sec = IniSection('CommandListDrawC3', lines=['drawindexed = 9000, 0, 0'])
        components, _ = discover_component_entrypoints([entry, post_sec, draw_sec])
        self.assertIn(3, components)
        self.assertEqual(components[3].merged_skeleton_id, 3)

    def test_crossib_obfuscated_vb2_resolves_provider_and_preserves_material_cid(self) -> None:
        c0 = ComponentDef(
            0, hash='809f7872', bone_index_offset=0,
            resources={'vb2': 'ResourceIIlIlIIlIllIlI'},
            draws=[DrawRange(
                component_id=0, count=100, first=0, conditions=[],
                mesh_name='jacket', commented_vertex_count=None,
                resources={'ib': 'IB0'},
            )],
        )
        cross = DrawRange(
            component_id=5, count=3628, first=100, conditions=[],
            mesh_name='chest_skin', commented_vertex_count=None,
            resources={'ib': 'IB5', 'vb2': 'ResourceIIlIlIIlIllIlI'},
        )
        c5 = ComponentDef(
            5, hash='277e6c33', bone_index_offset=20480,
            resources={'vb2': 'ResourceIlIIl'},
            draws=[cross],
        )
        comps = {0: c0, 5: c5}
        # Direct offset resolution works even before reassignment.
        self.assertEqual(resolve_draw_bone_offset(c5, cross, comps), 0)

        reports = reassign_cross_component_draws(comps)
        self.assertEqual(len(reports), 1)
        self.assertEqual(reports[0]['action'], 'moved')
        self.assertEqual(reports[0]['from'], 5)
        self.assertEqual(reports[0]['to'], 0)
        self.assertEqual(len(c5.draws), 0)
        self.assertIn(cross, c0.draws)
        self.assertEqual(cross.material_component_id, 5)

    def test_crossib_stale_hash_vb2_resolves_updated_provider(self) -> None:
        c0 = ComponentDef(
            0, hash='e21af1da', bone_index_offset=0,
            resources={'vb2': 'Resource_0671628a_87120_0_Blend'},
            draws=[DrawRange(
                component_id=0, count=500, first=0, conditions=[],
                mesh_name='dress', commented_vertex_count=None,
                resources={'ib': 'IB0'},
            )],
        )
        cross = DrawRange(
            component_id=1, count=20883, first=0, conditions=[],
            mesh_name='body_skin', commented_vertex_count=None,
            resources={'ib': 'IB1', 'vb2': 'Resource_0671628a_87120_0_Blend'},
        )
        c1 = ComponentDef(
            1, hash='dadf5a1f', bone_index_offset=4096,
            resources={'vb2': 'Resource_dadf5a1f_7659_0_Blend'},
            draws=[cross],
        )
        comps = {0: c0, 1: c1}
        self.assertEqual(resolve_draw_bone_offset(c1, cross, comps), 0)
        reports = reassign_cross_component_draws(comps)
        self.assertEqual([(r['from'], r['to'], r['action']) for r in reports], [(1, 0, 'moved')])
        self.assertEqual(cross.material_component_id, 1)


if __name__ == '__main__':
    unittest.main()
