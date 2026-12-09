"""Unit tests for interactive toggle-panel cycle extraction."""
import unittest

from studio.pipeline.efmi.model import IniSection
from studio.pipeline.efmi.panel_cycles import panel_cycle_domains


class PanelCycleTests(unittest.TestCase):
    def test_explicit_cycle_preserves_undrawn_zero_state(self):
        lines = ['if $part == 1', '$part = 2', 'elif $part == 2', '$part = 3',
                 'elif $part == 3', '$part = 0', 'else', '$part = 1', 'endif']
        self.assertEqual(
            panel_cycle_domains([IniSection('Present', lines=lines)]),
            {'$part': (0, 3)},
        )
        lines[1] = '$part = 1'
        self.assertEqual(panel_cycle_domains([IniSection('Present', lines=lines)]), {})

    def test_signed_step_wrap_uses_both_bounds(self):
        lines = [
            '$style = $style + $direction', 'if $style > 2', '$style = 0',
            'elif $style < 0', '$style = 2', 'endif',
        ]
        self.assertEqual(
            panel_cycle_domains([IniSection('Present', lines=lines)]),
            {'$style': (0, 2)},
        )
        lines[-2] = '$style = 1'
        self.assertEqual(panel_cycle_domains([IniSection('Present', lines=lines)]), {})

    def test_wrap_domain_is_independent_of_command_order(self):
        def cycle(section, var, first, last):
            return IniSection(section, lines=[
                f'if {var} == {last}', f'{var} = {first}', 'else',
                f'{var} = {var} + 1', 'endif',
            ])

        sections = [
            cycle('CommandListSleeve', '$sleeve', -1, 1),
            cycle('Present', '$outfit', 0, 6),
            cycle('CommandListRepeat', '$sleeve', -1, 1),
            cycle('CommandListSmall', '$ambiguous', 0, 2),
            cycle('CommandListLarge', '$ambiguous', 0, 3),
            cycle('ResourcePanelImage', '$image', 0, 1),
        ]
        expected = {'$sleeve': (-1, 1), '$outfit': (0, 6)}
        self.assertEqual(panel_cycle_domains(sections), expected)
        self.assertEqual(panel_cycle_domains(reversed(sections)), expected)

    def test_grid_domain_requires_selection_writeback(self):
        def panel(name, variable, count, writeback=True):
            lines = ['run = CommandListReset', f'$choice = {variable}']
            for i in range(count):
                lines.extend([f'ps-t9 = ResourceIcon{i}', 'run = CommandListButton'])
            if writeback:
                lines.append(f'{variable} = $choice')
            return IniSection(name, lines=lines)

        sections = [
            IniSection('CommandListReset', lines=['$x = 0', '$y = 0']),
            IniSection('CommandListButton', lines=[
                'local $i = $y * $columns + $x', 'if $clicked == 1',
                '$choice = $i', 'endif', '$x = $x + 1', 'if $x == $columns',
                '$x = 0', '$y = $y + 1', 'endif',
            ]),
            panel('CommandListPalette', '$palette', 4),
            panel('CommandListOverlay', '$overlay', 6),
            panel('CommandListPreview', '$preview', 3, writeback=False),
        ]
        expected = {'$palette': (0, 3), '$overlay': (0, 5)}
        self.assertEqual(panel_cycle_domains(sections), expected)
        self.assertEqual(panel_cycle_domains(reversed(sections)), expected)

    def test_directional_cycle_state_machine(self):
        """Tangtang-style bidirectional cycle: assignments nested inside a
        direction guard (``if $v106 >= 0`` forward / ``else`` backward),
        itself inside per-state branches and an outer slot guard."""
        lines = [
            'if $v107 == 0 && $v105 == 1',
            '    if $v039 == 0',
            '        if $v106 >= 0',
            '            $v039 = 1',
            '        else',
            '            $v039 = 4',
            '        endif',
            '    elif $v039 == 1',
            '        if $v106 >= 0',
            '            $v039 = 2',
            '        else',
            '            $v039 = 0',
            '        endif',
            '    elif $v039 == 2',
            '        if $v106 >= 0',
            '            $v039 = 3',
            '        else',
            '            $v039 = 1',
            '        endif',
            '    elif $v039 == 3',
            '        if $v106 >= 0',
            '            $v039 = 4',
            '        else',
            '            $v039 = 2',
            '        endif',
            '    elif $v039 == 4',
            '        if $v106 >= 0',
            '            $v039 = 0',
            '        else',
            '            $v039 = 3',
            '        endif',
            '    else',
            '        $v039 = 0',
            '    endif',
            'endif',
        ]
        self.assertEqual(
            panel_cycle_domains([IniSection('CommandList054', lines=lines)]),
            {'$v039': (0, 4)},
        )

    def test_directional_cycle_incomplete_ring_rejected(self):
        """A forward chain that does not close the ring (missing the wrap-back
        edge) must not be treated as a cycle."""
        lines = [
            'if $v107 == 0 && $v105 == 1',
            '    if $v039 == 0',
            '        if $v106 >= 0',
            '            $v039 = 1',
            '        else',
            '            $v039 = 2',
            '        endif',
            '    elif $v039 == 1',
            '        if $v106 >= 0',
            '            $v039 = 2',
            '        else',
            '            $v039 = 0',
            '        endif',
            '    endif',
            'endif',
        ]
        self.assertEqual(
            panel_cycle_domains([IniSection('CommandList054', lines=lines)]),
            {},
        )

    def test_expr_translation_layer_aliases(self):
        """Unconditional per-frame boolean translations in any CommandList
        become expr aliases referencing cycle-domain variables."""
        from studio.pipeline.efmi.toggles import collect_defaults_and_toggle_aliases
        sections = [
            IniSection('Constants', lines=['global $v039 = 0']),
            IniSection('CommandList054', lines=[
                'if $v107 == 0 && $v105 == 1',
                '    if $v039 == 0',
                '        if $v106 >= 0',
                '            $v039 = 1',
                '        else',
                '            $v039 = 2',
                '        endif',
                '    elif $v039 == 1',
                '        if $v106 >= 0',
                '            $v039 = 2',
                '        else',
                '            $v039 = 0',
                '        endif',
                '    elif $v039 == 2',
                '        if $v106 >= 0',
                '            $v039 = 0',
                '        else',
                '            $v039 = 1',
                '        endif',
                '    else',
                '        $v039 = 0',
                '    endif',
                'endif',
            ]),
            IniSection('CommandList068', lines=[
                '$v035 = $v039 == 2',
                '$v036 = $v039 == 0',
                '$v025 = $v035 && $v036',
            ]),
        ]
        defaults, aliases = collect_defaults_and_toggle_aliases({}, sections)
        self.assertEqual(aliases.get('$v035'), ['expr', '$v039 == 2'])
        self.assertEqual(aliases.get('$v036'), ['expr', '$v039 == 0'])
        # chained derivation through other aliases
        self.assertEqual(aliases.get('$v025'), ['expr', '$v035 && $v036'])
        # default state: v039 = 0 -> v036 true, v035 false, v025 false
        self.assertEqual(defaults.get('$v036'), 1)
        self.assertEqual(defaults.get('$v035'), 0)
        self.assertEqual(defaults.get('$v025'), 0)

    def test_expr_translation_rejects_conditional_writes(self):
        """Variables with any conditional write must not become aliases."""
        from studio.pipeline.efmi.toggles import collect_defaults_and_toggle_aliases
        sections = [
            IniSection('Constants', lines=['global $v039 = 0']),
            IniSection('CommandList054', lines=[
                'if $v107 == 0 && $v105 == 1',
                '    if $v039 == 0',
                '        if $v106 >= 0',
                '            $v039 = 1',
                '        else',
                '            $v039 = 2',
                '        endif',
                '    elif $v039 == 1',
                '        if $v106 >= 0',
                '            $v039 = 2',
                '        else',
                '            $v039 = 0',
                '        endif',
                '    elif $v039 == 2',
                '        if $v106 >= 0',
                '            $v039 = 0',
                '        else',
                '            $v039 = 1',
                '        endif',
                '    else',
                '        $v039 = 0',
                '    endif',
                'endif',
            ]),
            IniSection('CommandList068', lines=[
                '$v099 = $v039 == 1',
                'if $v050',
                '    $v099 = 0',
                'endif',
            ]),
        ]
        _defaults, aliases = collect_defaults_and_toggle_aliases({}, sections)
        self.assertNotIn('$v099', aliases)
