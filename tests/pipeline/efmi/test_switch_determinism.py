"""Unit tests for deterministic switch key, label, and state ordering."""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

from studio.core.effkeys import resolve_default_eff_keys
from studio.pipeline.efmi.key_swaps import collect_key_swaps
from studio.pipeline.efmi.model import IniSection
from studio.pipeline.efmi.switch_states import switch_states
from studio.pipeline.efmi.toggles import collect_defaults_and_toggle_aliases
from studio.pipeline.blender.export.conditions import simple_swapkey_condition


class SwitchDeterminismTests(unittest.TestCase):
    def test_key_and_label_allocation_across_hash_seeds(self):
        # Set iteration models incoming records whose discovery order can vary.
        code = """
import json
from studio.core.effkeys import resolve_default_eff_keys
names = {r'$\\alpha\\ui_show_coat', r'$\\beta\\ui_show_coat', '$mode2'}
rows = [dict(variable=n, source_key='K') for n in names]
resolve_default_eff_keys(rows)
print(json.dumps([(r['variable'], r['label'], r['default_eff_key']) for r in rows]))
"""
        expected = [
            ['$mode2', 'mode2', 'K'],
            [r'$\alpha\ui_show_coat', 'coat', 'CTRL+SHIFT+1'],
            [r'$\beta\ui_show_coat', 'coat_2', 'CTRL+SHIFT+2'],
        ]
        for seed in ('0', '42', '99999'):
            with self.subTest(seed=seed):
                run = subprocess.run(
                    [sys.executable, '-c', code], check=True, capture_output=True,
                    text=True, cwd=Path(__file__).resolve().parents[3],
                    env={**os.environ, 'PYTHONHASHSEED': seed},
                )
                self.assertEqual(json.loads(run.stdout), expected)

    def test_namespaced_long_labels_are_unique_and_order_independent(self):
        label = '长标签' * 10
        names = [f'$\\{namespace}\\ui_show_{label}' for namespace in ('alpha', 'beta')]

        def resolve(order):
            rows = [{'variable': name} for name in order]
            resolve_default_eff_keys(rows)
            return [(row['variable'], row['label']) for row in rows]

        expected = [(names[0], label[:19]), (names[1], label[:18] + '_2')]
        self.assertEqual(resolve(names), expected)
        self.assertEqual(resolve(reversed(names)), expected)

    def test_static_draw_flag_and_mutable_draw_flag(self):
        static = '$draw_component_static'
        mutable = '$draw_component_mutable'
        sections = [
            IniSection('Constants', lines=[f'global {static} = 1', f'global {mutable} = 1']),
            IniSection('KeyMode', lines=[f'{mutable} = 0, 1']),
        ]
        _, aliases = collect_defaults_and_toggle_aliases({}, sections)
        self.assertIsNone(simple_swapkey_condition({'efmi_conditions': static}, aliases))
        self.assertEqual(simple_swapkey_condition({'efmi_conditions': mutable}, aliases), (mutable, 1))

    def test_declared_cycle_order_precedes_additional_observed_states(self):
        self.assertEqual(
            switch_states('$mode', [3, -1, 1, 3], {2, -1, 0}, {'$mode': -1}),
            ([3, -1, 1, 0, 2], -1),
        )

    def test_single_state_uses_explicit_default_before_visibility_fallback(self):
        self.assertEqual(switch_states('$coat', [], [1], {}), ([0, 1], 1))
        self.assertEqual(switch_states('$coat', [], [1], {'$coat': 0}), ([0, 1], 0))
        self.assertEqual(switch_states('$mode', [], [-1], {}), ([-1, 0], -1))

    def test_namespaced_switch_falls_back_to_leaf_persist_default(self):
        variable = '$\\QAQM\\Persist\\Bridge_test\\show_top'
        self.assertEqual(
            switch_states(variable, [0, 1], {0, 1}, {'$show_top': 1}),
            ([0, 1], 1),
        )

    def test_indirect_cycle_follows_state_transitions(self):
        key = IniSection('KeyMode', {'key': 'ALT W', 'run': 'CommandListNext'})
        command = IniSection('CommandListNext', lines=[
            'if $mode == 2', '$mode = 7',
            'elif $mode == -1', '$mode = 2',
            'else', '$mode = -1', 'endif',
        ])
        result = collect_key_swaps([key, command])
        self.assertEqual(result['$mode']['values'], [-1, 2, 7])
        self.assertEqual(result['$mode']['key'], 'ALT W')

    def test_command_with_unrelated_write_is_not_a_cycle(self):
        key = IniSection('KeyMode', {'run': 'CommandListNext'})
        command = IniSection('CommandListNext', lines=[
            'if $mode == 0', '$mode = 1', 'else', '$hover = 0', 'endif',
        ])
        self.assertEqual(collect_key_swaps([key, command]), {})

    def test_auto_allocation_does_not_take_a_later_declared_key(self):
        bindings = [('$alpha', ''), ('$zeta', 'CTRL+SHIFT+1')]

        def resolve(items):
            switches = [dict(variable=name, source_key=key) for name, key in items]
            resolve_default_eff_keys(switches)
            return [(item['variable'], item['default_eff_key']) for item in switches]

        expected = [('$alpha', 'CTRL+SHIFT+2'), ('$zeta', 'CTRL+SHIFT+1')]
        self.assertEqual(resolve(bindings), expected)
        self.assertEqual(resolve(reversed(bindings)), expected)

    def test_order_conflicts_and_reserved_keys(self):
        bindings = [
            ('$coat', 'F9'), ('$hat', 'F10'), ('$mode2', 'K'),
            ('$part2', 'K'), ('$mode10', ''),
        ]

        def resolve(items):
            switches = [dict(variable=name, source_key=key) for name, key in items]
            resolve_default_eff_keys(switches)
            return [(item['variable'], item['default_eff_key']) for item in switches]

        expected = [
            ('$mode2', 'K'), ('$part2', 'CTRL+SHIFT+1'),
            ('$mode10', 'CTRL+SHIFT+2'), ('$coat', 'CTRL+SHIFT+3'),
            ('$hat', 'CTRL+SHIFT+4'),
        ]
        self.assertEqual(resolve(bindings), expected)
        self.assertEqual(resolve(reversed(bindings)), expected)
