"""``[Present]``-derived aliases are rewritten back to their controller switch."""
from types import SimpleNamespace
import unittest

from studio.pipeline.efmi.derived_vars import (
    collect_present_derivations,
    rewrite_condition,
)


class DerivedVarTests(unittest.TestCase):
    def _sections(self, lines):
        return [SimpleNamespace(name='Present', lines=lines)]

    def test_boolean_alias_and_chain_map_to_controller(self):
        sections = self._sections([
            '$gloves = ($arm_style == 4)',
            'if $arm_style == 0 || $arm_style == 4',
            '  $shoubi = 3',
            'elif $arm_style == 1',
            '  $shoubi = -1',
            'elif $arm_style == 2',
            '  $shoubi = 1',
            'else',
            '  $shoubi = 2',
            'endif',
        ])
        key_swaps = {'$arm_style': {'values': [0, 1, 2, 3, 4], 'key': 'SHIFT LEFT'}}
        derivations = collect_present_derivations(sections, key_swaps)
        self.assertEqual(set(derivations), {'$gloves', '$shoubi'})
        self.assertEqual(derivations['$shoubi']['controller'], '$arm_style')
        self.assertEqual(dict(derivations['$shoubi']['values']), {
            3: frozenset({0, 4}), -1: frozenset({1}), 1: frozenset({2}),
            2: frozenset({3}),
        })
        rewritten = rewrite_condition(
            '(($shoubi == 1)) && ($gloves == 0)', derivations)
        self.assertNotIn('$shoubi', rewritten)
        self.assertNotIn('$gloves', rewritten)
        self.assertIn('$arm_style == 2', rewritten)
        self.assertIn('!($arm_style == 4)', rewritten)

    def test_incomplete_chain_is_left_alone(self):
        sections = self._sections([
            'if $jiao == 0',
            '  $jiao = 6',
            'endif',
            'if $arm_style == 0',
            '  $shoubi = 3',
            'endif',
        ])
        key_swaps = {'$arm_style': {'values': [0, 1, 2, 3, 4]}}
        self.assertEqual(collect_present_derivations(sections, key_swaps), {})

    def test_variable_with_its_own_key_swap_is_kept(self):
        sections = self._sections([
            '$gloves = ($arm_style == 4)',
        ])
        key_swaps = {'$gloves': {'values': [0, 1]}}
        self.assertEqual(collect_present_derivations(sections, key_swaps), {})


if __name__ == '__main__':
    unittest.main()
