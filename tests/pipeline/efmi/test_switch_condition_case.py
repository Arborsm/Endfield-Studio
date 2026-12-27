"""Unit tests for case-insensitive switch variable intersection."""
import unittest

from studio.pipeline.efmi.switch_states import intersect_switch_conditions


class SwitchConditionCaseTests(unittest.TestCase):
    def test_draw_and_material_share_namespaced_variable(self):
        draw = (r'$\Panel\curClothIndex', (3, 4))
        material = r'$\panel\curclothindex'
        self.assertEqual(intersect_switch_conditions([draw, (material, 4)]),
                         {draw[0]: (4,)})
        self.assertIsNone(intersect_switch_conditions([draw, (material, 2)]))
