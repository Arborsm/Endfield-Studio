"""Unit tests for case-insensitive switch variable intersection."""
import unittest
from types import SimpleNamespace

from studio.pipeline.efmi.model import IniSection
from studio.pipeline.efmi.switch_states import (
    classify_meta_control_switches,
    condition_variables,
    intersect_switch_conditions,
)


def _component(*conditions: str) -> SimpleNamespace:
    return SimpleNamespace(
        draws=[
            SimpleNamespace(
                conditions=list(conditions),
                color_bindings={},
                cutout_refs=[],
            )
        ],
        vanilla_fallback_conditions=[],
        entry_conditions=[],
        pass_through_conditions=[],
        color_bindings={},
    )


def _parsed(
    key_swaps: dict[str, dict[str, object]],
    switch_aliases: dict[str, str],
    sections: list[IniSection],
    conditions: tuple[str, ...] = (),
) -> SimpleNamespace:
    return SimpleNamespace(
        key_swaps=key_swaps,
        float_key_swaps={},
        switch_aliases=switch_aliases,
        components={0: _component(*conditions)} if conditions else {},
        controller_sections=sections,
        toggle_aliases={},
        shape_controls={},
        conditional_texture_overrides=[],
        native_ib_overrides=[],
    )


class SwitchConditionCaseTests(unittest.TestCase):
    def test_draw_and_material_share_namespaced_variable(self):
        draw = (r'$\Panel\curClothIndex', (3, 4))
        material = r'$\panel\curclothindex'
        self.assertEqual(intersect_switch_conditions([draw, (material, 4)]),
                         {draw[0]: (4,)})
        self.assertIsNone(intersect_switch_conditions([draw, (material, 2)]))

    def test_condition_variables_keep_the_namespace_prefix(self):
        self.assertEqual(
            condition_variables([r'if $\A\style == 1 && $style == 0']),
            {r'$\A\style', '$style'},
        )
        self.assertEqual(
            condition_variables([r'$\B\style == 1']),
            {r'$\B\style'},
        )

    def test_meta_control_never_crosses_namespace_tails(self):
        style_a = r'$\A\style'
        style_b = r'$\B\style'
        parsed = _parsed(
            {
                style_a: {'values': [0, 1]},
                style_b: {'values': [0, 1]},
                '$menu': {'values': [0, 1]},
            },
            {
                style_a.casefold(): style_a,
                style_b.casefold(): style_b,
                '$menu': '$menu',
            },
            [
                IniSection('Key_Menu', kv={'$menu': '0, 1'}),
                IniSection(
                    'CommandList_Menu',
                    lines=['if $menu == 1', f'    {style_b} = 1', 'endif'],
                ),
            ],
            conditions=(f'{style_b} == 1',),
        )

        meta = classify_meta_control_switches(parsed)

        self.assertEqual(meta, {'$menu': [style_b]})
        self.assertNotIn(style_a, meta)

    def test_explicit_short_name_is_not_shadowed_by_qualified_twin(self):
        short = '$style'
        qualified = r'$\A\style'
        parsed = _parsed(
            {
                short: {'values': [0, 1]},
                qualified: {'values': [0, 1]},
            },
            {
                short: short,
                qualified.casefold(): qualified,
            },
            [
                IniSection('Key_Style', kv={short: '0, 1'}),
                IniSection(
                    'CommandList_Menu',
                    lines=[f'if {short} == 1', f'    {qualified} = 1', 'endif'],
                ),
            ],
            conditions=(f'{qualified} == 1',),
        )

        meta = classify_meta_control_switches(parsed)

        self.assertEqual(meta, {short: [qualified]})
