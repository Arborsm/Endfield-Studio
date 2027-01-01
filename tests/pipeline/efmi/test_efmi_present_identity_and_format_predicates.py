"""Unit tests for [Present] identity switch copies and local format predicates."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from studio.pipeline.efmi.command_parser import (
    _expand_format_predicates,
    _extract_format_predicate_assign,
)
from studio.pipeline.efmi.derived_vars import (
    collect_present_identity_copies,
    rewrite_condition,
)
from studio.pipeline.efmi.parser import parse_mod


class PresentIdentityCopyTests(unittest.TestCase):
    def test_unconditional_copy_matches_and_conflicting_or_conditional_are_skipped(self) -> None:
        sections = [
            SimpleNamespace(
                name='Present',
                lines=[
                    r'$\Bridge_B\key_0 = $\Bridge_A\value_0',
                    r'$\Bridge_B\key_1 = $\Bridge_A\value_1',
                    'if $cond == 1',
                    r'    $\Bridge_B\key_1 = 9',
                    r'    $\Bridge_B\key_2 = $\Bridge_A\value_2',
                    'endif',
                    r'$\Bridge_A\value_0 = $\Bridge_A\value_2',
                ],
            )
        ]
        swaps = {
            r'$\Bridge_A\value_0': {'values': [0, 1]},
            r'$\Bridge_A\value_1': {'values': [0, 1]},
            r'$\Bridge_A\value_2': {'values': [0, 1]},
        }
        copies = collect_present_identity_copies(sections, swaps)
        self.assertEqual(copies, {r'$\Bridge_B\key_0': r'$\Bridge_A\value_0'})

    def test_dual_bridge_mod_rewrites_conditions_and_color_bindings_without_duplicate_switch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / '0').mkdir()
            (root / '0' / '1.ini').write_text(
                '[Constants]\n'
                r'global persist $\QAQM\Persist\Bridge_A\Si_val_0 = 1' '\n'
                '[KeyOutfit]\n'
                'key = CTRL+SHIFT+1\n'
                'type = cycle\n'
                r'$\QAQM\Persist\Bridge_A\Si_val_0 = 0,1' '\n'
                '[Present]\n'
                r'$\QAQM\Persist\Bridge_B\Si_key_0 = $\QAQM\Persist\Bridge_A\Si_val_0' '\n',
                encoding='utf-8',
            )
            (root / 'mod.ini').write_text(
                '[Constants]\n'
                r'global persist $\QAQM\Persist\Bridge_B\Si_key_0 = 0' '\n'
                '[TextureOverride_Component0]\n'
                'hash = aaaa0001\n'
                'match_index_count = 300\n'
                'if DRAW_TYPE == 4\n'
                '    handling = skip\n'
                '    run = CommandList_Draw_Component0\n'
                'endif\n'
                '[CommandList_Draw_Component0]\n'
                'ib = ref ResourceIB0\n'
                r'if $\QAQM\Persist\Bridge_B\Si_key_0 == 0' '\n'
                '    ps-t0 = ResourceTexA\n'
                'else\n'
                '    ps-t0 = ResourceTexB\n'
                'endif\n'
                'drawindexed = 300, 0, 0\n'
                '[ResourceIB0]\nfilename = ib.buf\n'
                '[ResourceTexA]\nfilename = a_d.dds\n'
                '[ResourceTexB]\nfilename = b_d.dds\n',
                encoding='utf-8',
            )
            parsed = parse_mod(root)
            self.assertEqual(
                list(parsed.key_swaps.keys()),
                [r'$\QAQM\Persist\Bridge_A\Si_val_0'],
            )
            draw = parsed.components[0].draws[0]
            self.assertIn(
                r'$\QAQM\Persist\Bridge_A\Si_val_0 == 0',
                list(draw.color_bindings.keys()),
            )
            self.assertFalse(
                any('Si_key_0' in str(k) for k in draw.color_bindings.keys())
            )
            self.assertFalse(
                any('Si_key_0' in str(c) for c in draw.conditions)
            )

    def test_identity_rewrite_is_case_insensitive_and_rewrites_conditional_texture_overrides(self) -> None:
        derivations = {
            r'$\Bridge_B\Si_key_0': {
                'controller': r'$\Bridge_A\Si_val_0',
                'values': {},
                'identity': True,
            }
        }
        self.assertEqual(
            rewrite_condition(r'$\bridge_b\si_key_0 == 1', derivations),
            r'$\Bridge_A\Si_val_0 == 1',
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'mod.ini').write_text(
                '[Constants]\n'
                r'global persist $\Bridge_A\Si_val_0 = 0' '\n'
                r'global persist $\Bridge_B\Si_key_0 = 0' '\n'
                '[KeyOutfit]\n'
                'key = CTRL+SHIFT+1\n'
                'type = cycle\n'
                r'$\Bridge_A\Si_val_0 = 0,1' '\n'
                '[Present]\n'
                r'$\Bridge_B\Si_key_0 = $\Bridge_A\Si_val_0' '\n'
                '[TextureOverride_TexHash]\n'
                'hash = 1234abcd\n'
                r'if $\bridge_b\si_key_0 == 1' '\n'
                '    this = ResourceTexAlt\n'
                'endif\n'
                '[ResourceTexAlt]\n'
                'filename = alt_d.dds\n',
                encoding='utf-8',
            )
            parsed = parse_mod(root)
            self.assertEqual(len(parsed.conditional_texture_overrides), 1)
            conds = parsed.conditional_texture_overrides[0]['conditions']
            self.assertEqual(conds, (r'$\Bridge_A\Si_val_0 == 1',))
            self.assertFalse(any('si_key_0' in c.lower() for c in conds))


class FormatPredicateTests(unittest.TestCase):
    def test_extract_and_expand_positive_only(self) -> None:
        assign = _extract_format_predicate_assign(
            '$slot_match0 = ps-t0->Format == DXGI_FORMAT_BC7_UNORM_SRGB'
        )
        self.assertEqual(assign, ('$slot_match0', 'ps-t0->Format == DXGI_FORMAT_BC7_UNORM_SRGB'))
        preds = {assign[0].casefold(): assign[1]}
        self.assertEqual(
            _expand_format_predicates('$slot_match0', preds),
            '(ps-t0->Format == DXGI_FORMAT_BC7_UNORM_SRGB)',
        )
        self.assertEqual(
            _expand_format_predicates('$slot_match0 == 1 && $outfit == 0', preds),
            '(ps-t0->Format == DXGI_FORMAT_BC7_UNORM_SRGB) && $outfit == 0',
        )
        # Negated guards must never expand into a positive format hint.
        self.assertEqual(_expand_format_predicates('!$slot_match0', preds), '!$slot_match0')
        self.assertEqual(_expand_format_predicates('$slot_match0 == 0', preds), '$slot_match0 == 0')

    def test_helper_and_draw_recover_textures_behind_local_slot_match(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'mod.ini').write_text(
                '[Constants]\nglobal $mod_enabled = 1\n'
                '[TextureOverride_Component0]\n'
                'hash = aaaa0002\n'
                'match_index_count = 300\n'
                'if $mod_enabled && DRAW_TYPE == 4\n'
                '    handling = skip\n'
                '    run = CommandList_Draw_Component0\n'
                'endif\n'
                '[CommandListSetTex]\n'
                'local $slot_match0 = 0\n'
                '$slot_match0 = ps-t0->Format == DXGI_FORMAT_BC7_UNORM_SRGB\n'
                'local $slot_match1 = 0\n'
                '$slot_match1 = ps-t1->Format == DXGI_FORMAT_BC5_UNORM\n'
                'local $slot_match2 = 0\n'
                '$slot_match2 = ps-t12->Format == DXGI_FORMAT_R8G8B8A8_UNORM && ps-t18->Format == DXGI_FORMAT_BC7_UNORM\n'
                'if $slot_match0\n'
                '    ps-t0 = ResourceD\n'
                'endif\n'
                'if $slot_match1\n'
                '    ps-t1 = ResourceN\n'
                'endif\n'
                'if $slot_match2\n'
                '    ps-t18 = ResourceL\n'
                'endif\n'
                '[CommandList_Draw_Component0]\n'
                'ib = ref ResourceIB0\n'
                'run = CommandListSetTex\n'
                'drawindexed = 300, 0, 0\n'
                '[ResourceIB0]\nfilename = ib.buf\n'
                '[ResourceD]\nfilename = body_d.dds\n'
                '[ResourceN]\nfilename = body_n.dds\n'
                '[ResourceL]\nfilename = body_l.dds\n',
                encoding='utf-8',
            )
            parsed = parse_mod(root)
            draw = parsed.components[0].draws[0]
            self.assertEqual(draw.texture_refs.get('Diffuse'), 'ResourceD')
            self.assertEqual(draw.texture_refs.get('NormalMap'), 'ResourceN')
            self.assertEqual(draw.texture_refs.get('LightMap'), 'ResourceL')
            self.assertFalse(
                any('slot_match' in str(k) for k in draw.color_bindings.keys())
            )


if __name__ == '__main__':
    unittest.main()
