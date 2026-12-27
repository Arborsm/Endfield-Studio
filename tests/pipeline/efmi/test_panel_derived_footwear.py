"""Unit tests for panel-derived footwear and dependent visibility aliases."""
import unittest

from studio.pipeline.blender.export.conditions import draw_switch_conditions
from studio.pipeline.efmi.model import IniSection
from studio.pipeline.efmi.toggles import collect_defaults_and_toggle_aliases


class DerivedVisibilityTests(unittest.TestCase):
    def test_later_body_override_limits_sleeve_visibility(self):
        sections = [
            IniSection('Present', lines=[
                'if $sleeve == 2', '$sleeve = 0', 'else', '$sleeve = $sleeve + 1', 'endif',
                'if $body == 3', '$body = 1', 'else', '$body = $body + 1', 'endif',
                'run = CommandListNormalize',
            ]),
            IniSection('CommandListNormalize', lines=[
                '$visible = 0', 'if $sleeve == 1', '$visible = 1', 'endif',
                'if $body == 2 || $body == 3', '$visible = 0', 'endif',
            ]),
        ]
        _, aliases = collect_defaults_and_toggle_aliases({}, sections)
        actual = draw_switch_conditions({'efmi_conditions': '$visible == 1'}, aliases)
        self.assertEqual(dict(actual), {'$body': (1,), '$sleeve': (1,)})

    def test_normalized_visibility_tracks_the_panel_selector(self):
        sections = [
            IniSection('Present', lines=[
                'if $style == 3', '$style = 0', 'else', '$style = $style + 1', 'endif',
                'run = CommandListNormalize',
            ]),
            IniSection('CommandListNormalize', lines=[
                '$first = 0', '$foot = 0', '$heel = 0',
                'if $style == 1', '$first = 1', 'else', '$foot = 1',
                'if $style == 2', '$heel = 1', 'endif', 'endif',
            ]),
        ]
        _, aliases = collect_defaults_and_toggle_aliases({}, sections)
        for flag, states in [('$first', (1,)), ('$foot', (0, 2, 3)), ('$heel', (2,))]:
            with self.subTest(flag=flag):
                self.assertEqual(draw_switch_conditions({'efmi_conditions': flag + ' == 1'}, aliases),
                                 [('$style', states)])
