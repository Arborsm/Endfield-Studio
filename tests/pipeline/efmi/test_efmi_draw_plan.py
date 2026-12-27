"""The pure-Python draw plan: which author draws run in each switch state."""
import contextlib
import io
import tempfile
import unittest
from itertools import product
from pathlib import Path

from studio.pipeline.efmi.draw_plan import UNKNOWN, build_draw_plan, enumerate_states
from studio.pipeline.blender.export.conditions import combine_conditions
from studio.pipeline.efmi.model import ComponentDef, DrawRange, IniSection, ParsedMod


def _mod(components, **kwargs):
    """Build a ``ParsedMod`` around ready-made components."""
    kwargs.setdefault('root', None)
    kwargs.setdefault('ini_path', None)
    return ParsedMod(
        pre_kv={}, sections=[], resources={}, components=components,
        defaults=kwargs.pop('defaults', {}),
        key_swaps=kwargs.pop('key_swaps', {}),
        **kwargs,
    )


def _swap(*pairs):
    """``{variable: {'values': [...]}}`` for ``[(variable, values), ...]``."""
    return {variable: {'values': values} for variable, values in pairs}


def _draw(first, count, conditions=()):
    return DrawRange(
        component_id=0, count=count, first=first, conditions=list(conditions),
        mesh_name='Body', commented_vertex_count=None,
    )


def _comp(cid, draws, **flags):
    return ComponentDef(cid, draws=draws, hash=f'{cid:08x}', **flags)


class SingleSwitchTests(unittest.TestCase):
    def test_each_state_shows_only_its_own_draw(self):
        mod = _mod(
            {7: _comp(7, [_draw(0, 30, ['$coat == 0']), _draw(30, 60, ['$coat == 1'])])},
            key_swaps=_swap(('$coat', [0, 1])), defaults={'$coat': 1},
        )
        plan = build_draw_plan(mod)
        self.assertEqual(plan.total_state_count, 2)
        self.assertFalse(plan.truncated)
        off, on = plan.components[7].states['$coat=0'], plan.components[7].states['$coat=1']
        self.assertEqual([d.first for d in off], [0])
        self.assertEqual([d.first for d in on], [30])
        # The declared default decides which state is the default one.
        self.assertEqual(plan.default_state_key, '$coat=1')

    def test_default_state_key_snaps_an_off_domain_default_like_the_sample(self):
        # A declared default off its domain takes the nearest value when the
        # sample is drawn: ``$op = 9`` over ``[0, 10, 20]`` opens a truncated
        # sample at ``$op=10``.  The key used to be rebuilt with an exact
        # match, miss, and fall back to the first value, ``$op=0``: a state
        # that is not the default one.
        mod = _mod(
            {7: _comp(7, [
                _draw(0, 30, ['$op == 10']),
                _draw(30, 60, ['$op == 0']),
                _draw(60, 90, ['$hue == 2']),
            ])},
            key_swaps=_swap(('$op', [0, 10, 20]), ('$hue', [0, 1, 2, 3])),
            defaults={'$op': 9, '$hue': 2},
        )
        plan = build_draw_plan(mod, max_states=2)
        self.assertTrue(plan.truncated)
        self.assertEqual(plan.state_keys[0], '$hue=2,$op=10')
        self.assertEqual(plan.default_state_key, plan.state_keys[0])
        self.assertTrue(plan.components[7].states[plan.default_state_key])

    def test_default_state_key_is_the_declared_default_in_a_whole_product(self):
        # A whole product is listed in ``product`` order and opens on the
        # lowest values, which need not be the declared default.
        mod = _mod(
            {7: _comp(7, [_draw(0, 30, ['$op == 0']), _draw(30, 60, ['$op == 20'])])},
            key_swaps=_swap(('$op', [0, 10, 20])), defaults={'$op': 20},
        )
        plan = build_draw_plan(mod)
        self.assertFalse(plan.truncated)
        self.assertEqual(plan.state_keys[0], '$op=0')
        self.assertEqual(plan.default_state_key, '$op=20')

    def test_mutually_exclusive_complement_never_shows_both(self):
        mod = _mod(
            {3: _comp(3, [
                _draw(0, 10, ['$leg == -1']),
                _draw(10, 20, ['$leg == 0']),
                _draw(30, 40, ['$leg == 1']),
            ])},
            key_swaps=_swap(('$leg', [-1, 0, 1])), defaults={'$leg': -1},
        )
        plan = build_draw_plan(mod)
        self.assertEqual(plan.total_state_count, 3)
        for key, draws in plan.components[3].states.items():
            self.assertEqual(len(draws), 1, key)
        self.assertEqual(
            sorted(d.first for d in plan.components[3].states['$leg=1']), [30]
        )


class VanillaGeometryTests(unittest.TestCase):
    def test_taken_over_component_never_draws_the_original(self):
        mod = _mod(
            {7: _comp(7, [_draw(0, 30, ['$coat == 1'])], taken_over=True)},
            key_swaps=_swap(('$coat', [0, 1])), defaults={'$coat': 0},
        )
        plan = build_draw_plan(mod)
        body = plan.components[7]
        self.assertEqual(body.uncovered_states, ['$coat=0'])
        self.assertTrue(all(body.vanilla_drawn(key) is False for key in plan.state_keys))

    def test_untaken_component_draws_the_original_in_every_state(self):
        mod = _mod(
            {7: _comp(7, [_draw(0, 30, ['$coat == 1'])])},
            key_swaps=_swap(('$coat', [0, 1])), defaults={'$coat': 0},
        )
        plan = build_draw_plan(mod)
        self.assertTrue(all(
            plan.components[7].vanilla_drawn(key) is True for key in plan.state_keys
        ))

    def test_conditional_skip_reports_the_fallback_as_unknown(self):
        mod = _mod(
            {7: _comp(7, [], vanilla_fallback_conditions=['!($active == 1)'])},
        )
        plan = build_draw_plan(mod)
        self.assertEqual(plan.components[7].vanilla_drawn(plan.default_state_key), UNKNOWN)

    def test_persist_toggle_without_key_binding_is_a_switch(self):
        # A GUI-cycled ``persist`` variable has no ``[Key*]`` section; its
        # compared values still form the state space (the exporter's rule).
        mod = _mod(
            {7: _comp(7, [_draw(0, 30, ['$swapvar_toggle_1 == -1'])], taken_over=True)},
            defaults={'$swapvar_toggle_1': -1}, persist_variables={'$swapvar_toggle_1'},
        )
        plan = build_draw_plan(mod)
        self.assertEqual(plan.switch_domains, {'$swapvar_toggle_1': [-1, 0, 1]})
        body = plan.components[7]
        self.assertTrue(body.states['$swapvar_toggle_1=-1'])
        self.assertFalse(body.states['$swapvar_toggle_1=0'])


class TimeVariableTests(unittest.TestCase):
    def test_parser_carries_present_time_assignments(self):
        from studio.pipeline.efmi.parser import parse_mod

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / 'mod.ini').write_text(
                '[Constants]\nglobal $object_guid = 1\n\n[Present]\n$v127 = time\n',
                encoding='utf-8',
            )
            with contextlib.redirect_stdout(io.StringIO()):
                parsed = parse_mod(root)
        self.assertEqual(parsed.time_variables, {'$v127'})

    def test_time_gated_self_increment_is_a_time_variable(self):
        from studio.pipeline.efmi.time_variables import scan_time_variables

        section = IniSection('CommandListAnim', namespace='ns', lines=[
            'if time >= 1',
            '    $v127 = $v127 + 1',
            'endif',
        ])
        self.assertEqual(scan_time_variables([section]), {'$v127', '$\\ns\\v127'})

    def test_time_counter_comparison_matches_the_exporters_steady_state(self):
        # ``$v127`` grows without bound while static ``$v117`` stays zero, so
        # the exporter keeps this draw.  Without the shared time-variable set
        # the plan folded ``0 > 0`` and hid it.
        mod = _mod(
            {7: _comp(7, [_draw(0, 30, ['$v127 > $v117'])], taken_over=True)},
            defaults={'$v117': 0, '$v127': 0},
            time_variables={'$v127'},
        )
        plan = build_draw_plan(mod)
        self.assertTrue(plan.components[7].states[plan.default_state_key])
        self.assertEqual(plan.components[7].uncovered_states, [])
        self.assertEqual(plan.non_user.get('$v127'), 'time-driven state')

        untimed = _mod(
            {7: _comp(7, [_draw(0, 30, ['$v127 > $v117'])], taken_over=True)},
            defaults={'$v117': 0, '$v127': 0},
        )
        untimed_plan = build_draw_plan(untimed)
        self.assertEqual(
            untimed_plan.components[7].uncovered_states,
            untimed_plan.state_keys,
        )


class RuntimeGateTests(unittest.TestCase):
    def test_runtime_gate_is_not_enumerated(self):
        mod = _mod(
            {7: _comp(7, [
                _draw(0, 30, ['$coat == 1 && $jet_mode_active == 1']),
            ])},
            key_swaps=_swap(('$coat', [0, 1])),
            defaults={'$coat': 0, '$jet_mode_active': 0},
            dynamic_variables={'$jet_mode_active'},
        )
        plan = build_draw_plan(mod)
        self.assertEqual(plan.switch_domains, {'$coat': [0, 1]})
        self.assertEqual(plan.non_user, {'$jet_mode_active': 'runtime gate'})
        # Folded to its steady value (0), the jet-gated draw shows in no state.
        self.assertEqual(plan.components[7].uncovered_states, plan.state_keys)

    def test_switch_no_draw_is_gated_by_is_not_enumerated(self):
        # Enumerating it would only duplicate every state with no change.
        mod = _mod(
            {7: _comp(7, [_draw(0, 30, ['$coat == 1'])])},
            key_swaps=_swap(('$coat', [0, 1]), ('$menu', [0, 1])),
            defaults={'$coat': 0, '$menu': 0},
        )
        plan = build_draw_plan(mod)
        self.assertEqual(plan.switch_domains, {'$coat': [0, 1]})
        self.assertEqual(plan.total_state_count, 2)

    def test_unknown_render_pass_guard_keeps_the_draw(self):
        mod = _mod(
            {7: _comp(7, [_draw(0, 30, ['ps == 4'])])},
        )
        plan = build_draw_plan(mod)
        body = plan.components[7]
        self.assertTrue(body.states[plan.default_state_key])
        self.assertEqual(body.runtime_gated_states, plan.state_keys)

    def test_alias_is_expanded_to_its_source_expression(self):
        # The parser folds ``$x = ($a == -1) && ($b == 0)`` into an alias of a
        # synthesised composite variable declared nowhere; the plan must gate
        # the draw on the real switches, not on that variable.
        toggles = IniSection('CommandListProcessToggles', lines=[
            '$draw_x = (($a == -1) && ($b == 0))',
        ])
        mod = _mod(
            {7: _comp(7, [_draw(0, 30, ['$draw_x'])], taken_over=True)},
            defaults={'$a': -1, '$b': 0, '$draw_x': 1, '$swapvar_a_x_b': 1},
            persist_variables={'$a', '$b'},
            toggle_aliases={'$draw_x': ['$swapvar_a_x_b', 1]},
            all_sections=[toggles],
        )
        plan = build_draw_plan(mod)
        self.assertNotIn('$swapvar_a_x_b', plan.switch_domains)
        # ``$a`` is only ever compared with -1, so the exporter's rule pads its
        # domain with 0 and 1; ``$b`` is compared with 0 only and padded with 1.
        self.assertEqual(plan.switch_domains, {'$a': [-1, 0, 1], '$b': [0, 1]})
        body = plan.components[7]
        self.assertTrue(body.states['$a=-1,$b=0'])
        self.assertFalse(body.states['$a=0,$b=0'])
        self.assertFalse(body.states['$a=-1,$b=1'])


class ExporterAliasTests(unittest.TestCase):
    """The exporter re-reads stored condition text; compound aliases must be expanded there too."""

    #: A compound alias over two unbound persist switches, a single-switch
    #: alias, and draws gated by each (no ``[Key*]`` section binds a switch).
    INI = (
        '[Constants]\n'
        'global persist $swapvar_toggle_0 = 0\n'
        'global persist $swapvar_toggle_1 = -1\n'
        'global $draw_x = 1\n'
        'global $draw_plain = 1\n'
        '\n'
        '[CommandListProcessToggles]\n'
        '$draw_x = (($swapvar_toggle_1 == -1) && ($swapvar_toggle_0 == 0))\n'
        '$draw_plain = ($swapvar_toggle_1 == -1)\n'
        '\n'
        '[TextureOverride_EntryPoint_Component3]\n'
        'Hash = aaaaaaaaaaaa\n'
        'Match_Index_Count = 36\n'
        'CommandList\\EFMIv1\\Callback_Component_DrawCustom = ref CommandList_Draw_Component3\n'
        '\n'
        '[CommandList_Draw_Component3]\n'
        'ib = ref Resource_IB\n'
        'vb0 = ref Resource_VB0\n'
        'if $draw_x\n'
        '    drawindexed = 36, 0, 0\n'
        'endif\n'
        'if $draw_plain\n'
        '    drawindexed = 36, 36, 0\n'
        'endif\n'
        '\n'
        '[Resource_IB]\n'
        'filename = Meshes/ib.buf\n'
        '[Resource_VB0]\n'
        'filename = Meshes/vb0.buf\n'
    )

    def _parsed(self):
        from studio.pipeline.efmi.parser import parse_mod

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'mod.ini').write_text(self.INI, encoding='utf-8')
            return parse_mod(root)

    def _exporter_state(self, parsed, alias_sources):
        """Run the exporter's own synthesis and solver, as ``export/entry.py`` does."""
        from studio.pipeline.blender.export.conditions import switch_condition_alternatives
        from studio.pipeline.blender.export.entry import object_condition_text
        from studio.pipeline.blender.export.entry import synthesize_persist_switch_domains

        switch_domains = {
            var: list(meta['values'])
            for var, meta in parsed.key_swaps.items()
            if len(meta.get('values') or []) >= 2
        }
        key_swaps = dict(parsed.key_swaps)
        objects = [
            {'efmi_conditions': combine_conditions(draw.conditions), 'efmi_component': 3}
            for draw in parsed.components[3].draws
        ]
        synthesized = synthesize_persist_switch_domains(
            [object_condition_text(obj, alias_sources) for obj in objects],
            sorted(parsed.persist_variables),
            switch_domains,
            {},
            parsed.dynamic_variables,
            key_swaps,
            parsed.defaults,
        )
        alternatives = [
            switch_condition_alternatives(
                {'efmi_conditions': object_condition_text(obj, alias_sources)},
                parsed.toggle_aliases,
                switch_domains,
                parsed.defaults,
                parsed.dynamic_variables,
                compact_boxes=True,
                persist_variables=parsed.persist_variables,
            )
            for obj in objects
        ]
        return switch_domains, key_swaps, synthesized, alternatives

    def test_compound_alias_draws_are_gated_by_the_real_switches(self):
        from studio.pipeline.efmi.draw_plan import expand_toggle_aliases

        parsed = self._parsed()
        # The parser itself folds the compound alias into a variable that no
        # switch drives; that folding is what the exporter has to undo.
        self.assertEqual(parsed.toggle_aliases['$draw_x'], ['$swapvar_toggle_0_x_toggle_1', 1])

        switch_domains, key_swaps, synthesized, alternatives = self._exporter_state(
            parsed, expand_toggle_aliases(parsed)
        )

        self.assertEqual(synthesized, ['$swapvar_toggle_0', '$swapvar_toggle_1'])
        self.assertEqual(switch_domains['$swapvar_toggle_0'], [0, 1])
        self.assertEqual(switch_domains['$swapvar_toggle_1'], [-1, 0, 1])
        self.assertFalse(any('_x_' in var for var in switch_domains))
        self.assertFalse(any('_x_' in var for var in key_swaps))
        self.assertEqual(
            alternatives,
            [
                [[('$swapvar_toggle_0', 0), ('$swapvar_toggle_1', -1)]],
                [[('$swapvar_toggle_1', -1)]],
            ],
        )

    def _synthesize(self, persist, key_swaps, conditions, defaults=None, floats=None):
        from studio.pipeline.blender.export.entry import synthesize_persist_switch_domains

        switch_domains = {var: list(meta['values']) for var, meta in key_swaps.items()}
        synthesized = synthesize_persist_switch_domains(
            conditions, persist, switch_domains, floats or {}, [], key_swaps, defaults or {}
        )
        return switch_domains, synthesized

    def test_a_namespaced_condition_keeps_the_key_of_the_local_name(self):
        # main.ini (`namespace = Mod\Master`) binds the key to `$short_hair`;
        # mod.ini tests `$\Mod\Master\short_hair`.
        name = '$\\Mod\\Master\\short_hair'
        key_swaps = {'$short_hair': {'key': 'CTRL VK_OEM_COMMA', 'values': [0, 1]}}
        domains, synthesized = self._synthesize(
            {name, '$short_hair'}, key_swaps, [name + ' == 1'], {name: 0}
        )
        self.assertEqual(key_swaps[name], {'key': 'CTRL VK_OEM_COMMA', 'values': [0, 1]})
        self.assertEqual(domains[name], [0, 1])
        self.assertEqual(synthesized, [])

    def test_the_cycle_of_the_key_is_kept_and_extended(self):
        name = '$\\Mod\\style'
        key_swaps = {'$style': {'key': 'CTRL 1', 'values': [2, 0]}}
        domains, _ = self._synthesize({name}, key_swaps, [name + ' == 3', name + ' == 0'])
        self.assertEqual(domains[name], [2, 0, 3])
        self.assertEqual(key_swaps[name]['values'], [2, 0, 3])
        self.assertEqual(key_swaps['$style']['values'], [2, 0])

    def test_a_name_used_in_two_namespaces_takes_no_key(self):
        names = ['$\\A\\style', '$\\B\\style']
        key_swaps = {'$style': {'key': 'CTRL 1', 'values': [0, 1]}}
        _, synthesized = self._synthesize(set(names), key_swaps, [n + ' == 1' for n in names])
        self.assertEqual(synthesized, names)
        self.assertEqual([key_swaps[n]['key'] for n in names], ['', ''])

    def test_a_scene_saved_before_the_fix_keeps_its_behaviour(self):
        # An old .blend has no alias sources property: the conditions stay as
        # written and nothing new is synthesized (the pre-fix behaviour).
        _domains, _key_swaps, synthesized, alternatives = self._exporter_state(
            self._parsed(), {}
        )
        self.assertEqual(synthesized, [])
        self.assertEqual(
            alternatives,
            [
                [[('$swapvar_toggle_0_x_toggle_1', 1)]],
                [[('$swapvar_toggle_1', -1)]],
            ],
        )

    def test_inspect_reports_the_switches_behind_a_compound_alias(self):
        from studio.server.methods.efmi import inspect_mod

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'mod.ini').write_text(self.INI, encoding='utf-8')
            switches = {row['variable']: row for row in inspect_mod(root)['switches']}
        self.assertIn('$swapvar_toggle_0', switches)
        self.assertIn('$swapvar_toggle_1', switches)
        self.assertNotIn('$swapvar_toggle_0_x_toggle_1', switches)


class DerivedFlagAliasTests(unittest.TestCase):
    """A draw gated on a parser-derived flag is planned over the flag's switches.

    Si Ink Mist computes ``$v101 = ($v086 == 1)`` in an obfuscated per-frame
    CommandList; the parser records it as ``['expr', ...]`` and the solver
    follows it, but the plan never enumerated ``$v086``.  Every state then
    sat at ``$v086``'s default and a draw shown only when the switch is on
    was solved hidden.
    """

    def _plan(self, alias):
        mod = _mod(
            {7: _comp(7, [_draw(0, 30, ['$flag']), _draw(30, 60, ['$flag == 0'])])},
            key_swaps=_swap(('$coat', [0, 1])),
            defaults={'$coat': 0, '$flag': 0},
            toggle_aliases={'$flag': alias},
        )
        return build_draw_plan(mod)

    def test_expr_alias_switch_is_enumerated(self):
        plan = self._plan(['expr', '($coat == 1)'])
        self.assertEqual(plan.total_state_count, 2)
        states = plan.components[7].states
        self.assertEqual([d.first for d in states['$coat=1']], [0])
        self.assertEqual([d.first for d in states['$coat=0']], [30])

    def test_value_alias_switch_is_enumerated(self):
        plan = self._plan(['$coat', [1], [0, 1]])
        self.assertEqual(sorted(plan.state_keys), ['$coat=0', '$coat=1'])
        self.assertEqual([d.first for d in plan.components[7].states['$coat=1']], [0])


class StateCapTests(unittest.TestCase):
    def _wide_mod(self, condition):
        return _mod(
            {7: _comp(7, [_draw(0, 3, [condition])])},
            key_swaps=_swap(*[(f'$s{i}', [0, 1]) for i in range(9)]),
            defaults={f'$s{i}': (i % 2) for i in range(9)},
        )

    #: References all nine switches but is true in every one of their states.
    ALL_STATES = ' && '.join(
        f'($s{i} == 0 || $s{i} == 1)' for i in range(9)
    )

    def test_product_past_the_cap_is_sampled_and_recorded(self):
        plan = build_draw_plan(self._wide_mod(self.ALL_STATES))
        self.assertEqual(plan.total_state_count, 512)
        self.assertTrue(plan.truncated)
        self.assertEqual(len(plan.state_keys), 200)
        self.assertEqual(len(set(plan.state_keys)), 200)

    def test_default_state_is_always_kept(self):
        plan = build_draw_plan(self._wide_mod(self.ALL_STATES), max_states=7)
        expected = ','.join(f'$s{i}={i % 2}' for i in range(9))
        self.assertIn(expected, plan.state_keys)
        self.assertEqual(plan.default_state_key, expected)

    def test_sampling_is_deterministic(self):
        first = build_draw_plan(self._wide_mod(self.ALL_STATES), max_states=13)
        second = build_draw_plan(self._wide_mod(self.ALL_STATES), max_states=13)
        self.assertEqual(first.state_keys, second.state_keys)

    def test_always_true_condition_covers_every_state_even_when_truncated(self):
        plan = build_draw_plan(self._wide_mod(self.ALL_STATES), max_states=5)
        body = plan.components[7]
        self.assertTrue(body.always_covered)
        self.assertEqual(body.uncovered_states, [])

    def test_unconditional_draw_covers_every_state_even_when_truncated(self):
        # A second draw keeps the nine switches referenced; the unconditional
        # one is what makes coverage certain beyond the sampled states.
        mod = self._wide_mod(self.ALL_STATES)
        mod.components[7].draws.append(_draw(3, 6))
        plan = build_draw_plan(mod, max_states=5)
        body = plan.components[7]
        self.assertTrue(plan.truncated)
        self.assertTrue(body.always_covered)
        self.assertEqual(body.uncovered_states, [])
        self.assertTrue(all(
            any(d.first == 3 for d in body.states[key]) for key in plan.state_keys
        ))

    def test_switch_gated_draw_is_not_claimed_to_cover_every_state(self):
        plan = build_draw_plan(self._wide_mod('$s0 == 1'), max_states=5)
        self.assertFalse(plan.components[7].always_covered)

    def test_product_within_the_cap_is_not_truncated(self):
        plan = build_draw_plan(self._wide_mod(self.ALL_STATES), max_states=512)
        self.assertFalse(plan.truncated)
        self.assertEqual(len(plan.state_keys), 512)


class EnumerateStatesTests(unittest.TestCase):
    #: 20 binary switches: the product is 2**20, so every cap samples it.
    N = 20

    def _binary(self, count=None):
        count = self.N if count is None else count
        return (
            {f'$s{i}': [0, 1] for i in range(count)},
            {f'$s{i}': 0 for i in range(count)},
        )

    @staticmethod
    def _value_set(states, variable):
        return {state[variable] for state in states}

    def test_truncated_binary_sample_covers_both_values_of_every_switch(self):
        domains, defaults = self._binary()
        states, total = enumerate_states(domains, defaults, 4096)
        self.assertEqual(total, 2 ** self.N)
        self.assertEqual(len(states), 4096)
        for variable in domains:
            self.assertEqual(self._value_set(states, variable), {0, 1}, variable)
        self.assertEqual(states[0], defaults)
        self.assertIn({variable: values[-1] for variable, values in domains.items()}, states)

    def test_mixed_radix_sample_covers_every_value_and_has_no_duplicates(self):
        domains = {'$a': [0, 1], '$b': [0, 1, 2], '$c': [0, 1, 2, 3, 4], '$d': [0, 1, 2, 3]}
        states, total = enumerate_states(domains, {'$a': 1, '$b': 2, '$c': 4, '$d': 3}, 9)
        self.assertEqual((total, len(states)), (120, 9))
        self.assertEqual(len({tuple(sorted(s.items())) for s in states}), 9)
        for variable, values in domains.items():
            self.assertEqual(self._value_set(states, variable), set(values), variable)
        self.assertEqual(states[0], {'$a': 1, '$b': 2, '$c': 4, '$d': 3})
        self.assertEqual(states[1], {'$a': 0, '$b': 0, '$c': 0, '$d': 0})

    def test_single_variable_past_the_cap(self):
        # One variable: the coverage rows are consecutive values from the
        # default, and they use the whole budget before any other state.
        states, total = enumerate_states({'$k': list(range(10, 30))}, {'$k': 17}, 3)
        self.assertEqual((total, states), (20, [{'$k': 17}, {'$k': 18}, {'$k': 19}]))
        full, _ = enumerate_states({'$k': list(range(10, 30))}, {'$k': 17}, 20)
        self.assertEqual([s['$k'] for s in full], list(range(10, 30)))

    def test_budget_of_two_keeps_the_default_and_its_flip(self):
        domains, defaults = self._binary()
        states, _ = enumerate_states(domains, defaults, 2)
        flipped = {variable: 1 - value for variable, value in defaults.items()}
        self.assertEqual(states, [defaults, flipped])
        self.assertEqual(enumerate_states(domains, defaults, 2)[0], states)

    def test_off_domain_default_snaps_to_the_nearest_value(self):
        states, _ = enumerate_states({'$a': [0, 10, 20], '$b': [0, 1]}, {'$a': 9, '$b': 1}, 3)
        self.assertEqual(states[0], {'$a': 10, '$b': 1})
        domains, defaults = {'$a': [0, 10, 20], '$b': [0, 1]}, {'$a': 9, '$b': 1}
        self.assertEqual(enumerate_states(domains, defaults, 3)[0], states)

    def test_uneven_domains_are_covered_only_as_far_as_the_budget_allows(self):
        domains = {'$a': [0, 1], '$b': [0, 1, 2, 3, 4, 5], '$c': [0, 1, 2, 3]}
        states, _ = enumerate_states(domains, {'$a': 0, '$b': 5, '$c': 3}, 4)
        self.assertEqual(states[0], {'$a': 0, '$b': 5, '$c': 3})
        self.assertEqual(len({tuple(sorted(s.items())) for s in states}), 4)
        self.assertEqual(self._value_set(states, '$a'), {0, 1})

    def test_max_states_below_one_is_rejected(self):
        # The old walk divided by ``max_states``; a product of one state
        # with a budget of 0 must fail up front instead of hanging.
        for max_states in (0, -1):
            with self.assertRaises(ValueError):
                enumerate_states({'$a': [1, 0]}, {'$a': 1}, max_states)
            with self.assertRaises(ValueError):
                enumerate_states({'$a': [1], '$b': [2]}, {}, max_states)

    def test_huge_binary_product_is_sampled_without_overflow(self):
        # 2**1100 states: too large for a float, and every power of two, so
        # a step that shares a factor with the total would freeze variables.
        domains, defaults = self._binary(1100)
        states, total = enumerate_states(domains, defaults, 64)
        self.assertEqual(total, 2 ** 1100)
        self.assertEqual(len(states), 64)
        self.assertEqual(len({tuple(sorted(s.items())) for s in states}), 64)
        for variable in domains:
            self.assertEqual(self._value_set(states, variable), {0, 1}, variable)
        self.assertEqual(states[0], defaults)
        self.assertIn({variable: 1 for variable in domains}, states)

    def test_full_enumeration_is_the_itertools_product_in_order(self):
        domains = {'$a': [2, 1], '$b': [0, 3], '$c': [5, 6, 7]}
        expected = [
            dict(zip(domains, combo, strict=True)) for combo in product(*domains.values())
        ]
        for cap in (12, 13, 100):
            self.assertEqual(enumerate_states(domains, {}, cap), (expected, 12))


if __name__ == '__main__':
    unittest.main()
