"""Unit tests for draw and colour switch-condition intersection."""
import unittest

from studio.pipeline.efmi.switch_states import intersect_switch_conditions


class MaterialSwitchMembershipTests(unittest.TestCase):
    def test_draw_and_material_share_a_variable(self):
        self.assertEqual(intersect_switch_conditions([
            ('$coat', (0, 2)), ('$tone', (1, 2, 3)), ('$coat', 2), ('$makeup', 0),
        ]), {'$coat': (2,), '$tone': (1, 2, 3), '$makeup': (0,)})
        self.assertIsNone(intersect_switch_conditions([('$coat', (0, 2)), ('$coat', 1)]))

    def test_joint_face_variants_have_one_match_per_selection(self):
        variants = [intersect_switch_conditions([('$tone', tones), ('$makeup', makeup)])
                    for tones in [(0,), (1, 2, 3)] for makeup in range(6)]
        for tone in range(4):
            for makeup in range(6):
                matches = [v for v in variants if tone in v['$tone'] and makeup in v['$makeup']]
                self.assertEqual(len(matches), 1, (tone, makeup))
