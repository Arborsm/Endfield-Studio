"""Unit tests for conditional texture selector branch harvesting."""
import unittest

from studio.pipeline.efmi.texture_selectors import texture_slot_choices


class TextureSelectorBranchTests(unittest.TestCase):
    def test_else_covers_every_unmatched_value(self):
        lines = [
            r'if $\paint\tone == 1',
            r' cs-t0 = Resource\paint\warm',
            r'elif $\paint\tone == 3',
            r' cs-t0 = Resource\paint\cool',
            'else',
            r' cs-t0 = Resource\paint\neutral',
            'endif',
        ]
        self.assertEqual(texture_slot_choices(lines, r'$\paint\tone', range(4), 'cs-t0'),
                         {0: r'Resource\paint\neutral', 1: r'Resource\paint\warm',
                          2: r'Resource\paint\neutral', 3: r'Resource\paint\cool'})

    def test_no_overlay_preserves_input_slot(self):
        lines = ['if $style == 1', ' cs-t5 = ResourceA', 'elif $style == 2',
                 ' cs-t5 = ResourceB', 'endif']
        self.assertEqual(texture_slot_choices(lines, '$style', range(3), 'cs-t5'),
                         {0: None, 1: 'ResourceA', 2: 'ResourceB'})
        self.assertEqual(texture_slot_choices(lines, '$style', [0], 'cs-t5', initial='ResourceC'),
                         {0: 'ResourceC'})

    def test_unsupported_nested_condition_is_rejected(self):
        lines = ['if $style == 1', 'if $other', 'cs-t5 = ResourceA', 'endif', 'endif']
        with self.assertRaises(ValueError):
            texture_slot_choices(lines, '$style', [1], 'cs-t5')
