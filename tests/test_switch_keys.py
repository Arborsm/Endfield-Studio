"""Switch-related EFMI parsing: key names, colour variants, conditional pass-through.

Covers the JK mod regressions:
- ``VK_UP``/``VK_DOWN``/``VK_LEFT`` must reach EFF as ``UP``/``DOWN``/``LEFT``
  instead of falling back to arbitrary ``SHIFT+n`` keys;
- a colour variant selected by ``if $color == 0 ... else ...`` must record both
  the alternative and the default resource, otherwise the exporter drops the
  whole variant (it requires the default texture plus at least one alternative);
- a CPU-posed component whose only pass-through draw is inside ``if $mask == 1``
  with ``$mask`` defaulting to 0 is hidden by the source mod and must be hidden
  by EFF too, with the switch reported as unrepresentable.
"""
from __future__ import annotations

import re
import unittest

import _bootstrap  # noqa: F401  (repo root on sys.path)

from studio.pipeline.efmi.command_parser import color_condition
from studio.core.effkeys import allocate_switch_key, normalize_switch_chord, validate_eff_key
from studio.pipeline.efmi.keymap import normalize_key_token, split_key_chord
from studio.pipeline.efmi.switch_state import (
    condition_variables,
    pass_through_visible,
    visible_at_defaults,
)


class KeyMapTests(unittest.TestCase):
    def test_virtual_key_names_map_to_eff_names(self) -> None:
        self.assertEqual(split_key_chord('VK_UP'), ([], 'UP'))
        self.assertEqual(split_key_chord('VK_DOWN'), ([], 'DOWN'))
        self.assertEqual(split_key_chord('VK_LEFT'), ([], 'LEFT'))
        self.assertEqual(split_key_chord('VK_PRIOR'), ([], 'PAGEUP'))
        self.assertEqual(split_key_chord('VK_NUMPAD4'), ([], 'NUMPAD4'))

    def test_modifiers_are_preserved(self) -> None:
        self.assertEqual(split_key_chord('CTRL + VK_LEFT'), (['CTRL'], 'LEFT'))
        self.assertEqual(split_key_chord('Shift+Alt+VK_UP'), (['SHIFT', 'ALT'], 'UP'))
        self.assertEqual(split_key_chord('CTRL+SHIFT+F1'), (['CTRL', 'SHIFT'], 'F1'))

    def test_punctuation_and_unknown_tokens(self) -> None:
        self.assertEqual(split_key_chord('/'), ([], '/'))
        # ']' maps to EFF's own RIGHTBRACKET name (input_keys.def).
        self.assertEqual(split_key_chord('VK_OEM_6'), ([], 'RIGHTBRACKET'))
        self.assertEqual(normalize_key_token('key_f9'), 'F9')

    def test_empty_input(self) -> None:
        self.assertEqual(split_key_chord(''), ([], ''))
        self.assertEqual(split_key_chord('   '), ([], ''))


class EffKeyValidationTests(unittest.TestCase):
    def test_slash_is_a_valid_eff_key(self) -> None:
        # EFF_Blender accepts `/` and `SLASH` and canonicalizes SLASH to `/`;
        # VK_OEM_2 must not fall back to an auto-assigned key.
        self.assertEqual(validate_eff_key('/'), '/')
        self.assertEqual(validate_eff_key('SLASH'), '/')
        self.assertEqual(validate_eff_key('VK_OEM_2'), '/')
        self.assertEqual(validate_eff_key('CTRL+/'), 'CTRL+/')
        self.assertEqual(validate_eff_key('CTRL+VK_OEM_2'), 'CTRL+/')

    def test_tilde_still_validates(self) -> None:
        self.assertEqual(validate_eff_key('TILDE'), 'TILDE')
        self.assertEqual(validate_eff_key('VK_OEM_3'), 'TILDE')


class SwitchKeyAllocationTests(unittest.TestCase):
    """EFF_Blender's validator only splits on ``+``; EFMI writes ``ALT LEFT``."""

    @staticmethod
    def _validate(value: str) -> str:
        parts = [part.strip().upper() for part in str(value).split('+')]
        if (not parts or any(part not in {'CTRL', 'SHIFT', 'ALT'} for part in parts[:-1])):
            raise ValueError('invalid key: ' + str(value))
        key = parts[-1]
        if not (re.fullmatch(r'[A-Z0-9]', key) or key in {'UP', 'DOWN', 'LEFT', 'RIGHT'}
                or re.fullmatch(r'F(?:[1-9]|1[0-9]|2[0-4])', key)):
            raise ValueError('invalid key: ' + str(value))
        return '+'.join([p for p in ('CTRL', 'SHIFT', 'ALT') if p in parts[:-1]] + [key])

    def test_space_written_chords_keep_the_author_key(self) -> None:
        self.assertEqual(normalize_switch_chord('ALT LEFT'), 'ALT+LEFT')
        used: set[str] = set()
        self.assertEqual(allocate_switch_key('ALT LEFT', used, self._validate), 'ALT+LEFT')
        self.assertEqual(allocate_switch_key('SHIFT DOWN', used, self._validate), 'SHIFT+DOWN')
        self.assertEqual(allocate_switch_key('VK_UP', used, self._validate), 'UP')

    def test_unknown_key_falls_back_to_a_documented_key(self) -> None:
        used: set[str] = set()
        key = allocate_switch_key('=', used, self._validate)
        self.assertIn(key, {'CTRL+SHIFT+1', 'CTRL+SHIFT+2', 'CTRL+ALT+1', 'ALT+1'})
        self.assertNotIn(key, {'F9', 'F10', 'F11', 'F12'})


class ColorConditionTests(unittest.TestCase):
    DEFAULTS = {'$color': 1, '$makeup': 2}

    def test_alternative_branch(self) -> None:
        self.assertEqual(color_condition('$color == 0', self.DEFAULTS), ('$color', 0))
        self.assertEqual(color_condition('($color == 0)', self.DEFAULTS), ('$color', 0))

    def test_else_branch_selects_the_default_value(self) -> None:
        self.assertEqual(color_condition('!($color == 0)', self.DEFAULTS), ('$color', 1))
        # default is 0, so the else branch of `$makeup == 2` selects 0
        self.assertEqual(color_condition('!( $makeup == 2 )', {'$makeup': 0}), ('$makeup', 0))

    def test_negated_branch_equal_to_excluded_value_is_skipped(self) -> None:
        self.assertIsNone(color_condition('!($color == 1)', self.DEFAULTS))

    def test_unrelated_conditions(self) -> None:
        self.assertIsNone(color_condition('$shoe == 1', self.DEFAULTS))
        self.assertIsNone(color_condition('ps == 1718.1', self.DEFAULTS))
        self.assertIsNone(color_condition('!($color == 0)', {}))


class SwitchStateTests(unittest.TestCase):
    def test_condition_variables(self) -> None:
        self.assertEqual(condition_variables(['$mask == 1', '($shoe == 1 && $hb == 0)']),
                         {'$mask', '$shoe', '$hb'})
        self.assertEqual(condition_variables([]), set())

    def test_conditional_pass_through_is_hidden_at_default(self) -> None:
        stacks = [['$mask == 1']]
        self.assertFalse(pass_through_visible(stacks, {'$mask': 0}, {'$mask'}))
        self.assertTrue(pass_through_visible(stacks, {'$mask': 1}, {'$mask'}))

    def test_unconditional_pass_through_stays_visible(self) -> None:
        self.assertTrue(pass_through_visible([[]], {'$mask': 0}, {'$mask'}))
        self.assertTrue(pass_through_visible([[], ['$mask == 1']], {'$mask': 0}, {'$mask'}))
        self.assertTrue(pass_through_visible([], {'$mask': 0}, {'$mask'}))

    def test_framework_variables_are_not_judged(self) -> None:
        # A pass-through conditioned only on a runtime variable must stay visible:
        # its INI default does not describe reachability at runtime.
        self.assertTrue(visible_at_defaults(['$mod_enabled'], {'$mod_enabled': 0}, {'$mask'}))
        self.assertTrue(visible_at_defaults(['$mask == 1 && $mod_enabled'], {'$mask': 0, '$mod_enabled': 0}, {'$mask'}))

    def test_without_switch_variables_everything_is_visible(self) -> None:
        self.assertTrue(visible_at_defaults(['$mask == 1'], {'$mask': 0}, set()))


if __name__ == '__main__':
    unittest.main()
