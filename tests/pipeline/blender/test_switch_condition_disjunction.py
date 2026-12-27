"""Unit tests for disjunctive and joint draw switch conditions."""
import unittest

from studio.pipeline.blender.export.conditions import draw_switch_conditions, simple_swapkey_condition


class JointDrawConditionTests(unittest.TestCase):
    def test_inequality_uses_the_declared_cycle_domain(self):
        obj = {'efmi_conditions': '$stocking == 1 && $shoe != 1'}
        domains = {'$shoe': {'values': [0, 1, 2, 3]}}
        self.assertEqual(draw_switch_conditions(obj, {}, domains),
                         [('$stocking', 1), ('$shoe', (0, 2, 3))])

    def test_shader_pass_does_not_hide_the_player_selector(self):
        from studio.pipeline.efmi.model import IniSection
        from studio.pipeline.efmi.toggles import collect_defaults_and_toggle_aliases

        section = IniSection('ShaderOverrideDetail', lines=['$detail_pass = 1',
                                                           'post $detail_pass = 0'])
        _, aliases = collect_defaults_and_toggle_aliases({}, [section])
        obj = {'efmi_conditions': '$costume == 2 && $detail_pass == 0'}
        self.assertEqual(draw_switch_conditions(obj, aliases), [('$costume', 2)])
        self.assertEqual(draw_switch_conditions({'efmi_conditions': '$detail_pass == 1'}, aliases), [])

    def test_parenthesized_selectors_keep_both_memberships(self):
        text = '($marks == 2 || $marks == 3) && ($body == 2 || $body == 3)'
        self.assertEqual(draw_switch_conditions({'efmi_conditions': text}, {}),
                         [('$marks', (2, 3)), ('$body', (2, 3))])

    def test_unparenthesized_disjunction_does_not_become_a_conjunction(self):
        text = '$marks == 2 || $marks == 3 && $body == 1'
        self.assertEqual(draw_switch_conditions({'efmi_conditions': text}, {}), [])


class SwitchConditionDisjunctionTests(unittest.TestCase):
    def test_two_states_of_one_namespaced_variable(self):
        obj = {'efmi_conditions': r'$\Wardrobe\style == 4 || $\Wardrobe\style == 3'}
        self.assertEqual(simple_swapkey_condition(obj, {}), (r'$\Wardrobe\style', (3, 4)))

    def test_different_variables_do_not_form_one_switch(self):
        obj = {'efmi_conditions': '$style == 4 || $palette == 3'}
        self.assertIsNone(simple_swapkey_condition(obj, {}))
