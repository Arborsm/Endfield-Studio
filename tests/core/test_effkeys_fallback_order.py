"""Regression tests for Windows/AltGr-safe hotkey fallback ordering."""
from __future__ import annotations

import unittest

from tests import _bootstrap  # noqa: F401

from studio.core.effkeys import (
    FALLBACK_SWITCH_KEYS,
    RESERVED_SWITCH_KEYS,
    allocate_switch_key,
    validate_eff_key,
)
from studio.pipeline.efmi import texture_variants


class FallbackKeyOrderTests(unittest.TestCase):
    def test_first_18_fallbacks_are_ctrl_shift_then_shift_alt(self) -> None:
        self.assertEqual(
            list(FALLBACK_SWITCH_KEYS[:9]),
            [f'CTRL+SHIFT+{i}' for i in range(1, 10)],
        )
        self.assertEqual(
            list(FALLBACK_SWITCH_KEYS[9:18]),
            [f'SHIFT+ALT+{i}' for i in range(1, 10)],
        )

    def test_allocating_40_switches_avoids_ctrl_alt_and_reserved(self) -> None:
        used: set[str] = set()
        allocated = [allocate_switch_key('', used, validate_eff_key) for _ in range(40)]
        self.assertEqual(len(set(allocated)), 40)
        for key in allocated:
            self.assertFalse(key.startswith('CTRL+ALT+'), f'unexpected CTRL+ALT fallback: {key}')
            self.assertNotIn(key.upper(), RESERVED_SWITCH_KEYS)

    def test_explicit_author_ctrl_alt_binding_is_preserved(self) -> None:
        used: set[str] = set()
        key = allocate_switch_key('CTRL+ALT+1', used, validate_eff_key)
        self.assertEqual(key, 'CTRL+ALT+1')

    def test_ctrl_alt_remains_available_at_tail_without_duplicates(self) -> None:
        self.assertEqual(len(FALLBACK_SWITCH_KEYS), len(set(FALLBACK_SWITCH_KEYS)))
        tail_ctrl_alt = [
            *[f'CTRL+ALT+{i}' for i in range(1, 10)],
            *[f'CTRL+ALT+{c}' for c in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'],
        ]
        self.assertEqual(list(FALLBACK_SWITCH_KEYS[-len(tail_ctrl_alt):]), tail_ctrl_alt)
        used: set[str] = set()
        allocated = [
            allocate_switch_key('', used, validate_eff_key)
            for _ in range(len(FALLBACK_SWITCH_KEYS))
        ]
        self.assertEqual(len(allocated), len(FALLBACK_SWITCH_KEYS))
        self.assertEqual(allocated[-len(tail_ctrl_alt):], tail_ctrl_alt)

    def test_texture_variants_shares_fallback_pool_and_avoids_ctrl_alt_for_10_to_18(self) -> None:
        self.assertEqual(texture_variants.FALLBACK_KEYS, FALLBACK_SWITCH_KEYS)
        self.assertEqual(texture_variants.RESERVED_KEYS, RESERVED_SWITCH_KEYS)
        used: set[str] = set()
        allocated = [texture_variants._allocate_key('', used) for _ in range(18)]
        self.assertEqual(allocated[:9], [f'CTRL+SHIFT+{i}' for i in range(1, 10)])
        self.assertEqual(allocated[9:18], [f'SHIFT+ALT+{i}' for i in range(1, 10)])


if __name__ == '__main__':
    unittest.main()
