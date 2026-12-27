"""Unit tests for EFMI switch condition translation and default visibility."""
import unittest

from tests import _bootstrap  # noqa: F401
from studio.pipeline.blender.export.conditions import FALSE
from studio.pipeline.blender.export.conditions import combine_conditions
from studio.pipeline.blender.export.conditions import condition_alternatives
from studio.pipeline.blender.export.conditions import split_top_level
from studio.pipeline.blender.export.conditions import strip_outer_parens
from studio.pipeline.efmi.command_parser import drop_shader_variant_draws
from studio.pipeline.efmi.draw_plan import build_draw_plan
from studio.pipeline.efmi.guard_variants import find_guard_variants
from studio.pipeline.efmi.guard_variants import export_report_section
from studio.pipeline.efmi.guard_variants import solved_visibility
from studio.pipeline.efmi.model import ComponentDef
from studio.pipeline.efmi.model import DrawRange
from studio.pipeline.efmi.model import IniSection
from studio.pipeline.efmi.model import ParsedMod
from studio.pipeline.efmi.switch_state import pass_through_visible
from studio.pipeline.efmi.switch_state import visible_at_defaults
from studio.pipeline.efmi.toggles import collect_defaults_and_toggle_aliases
from studio.pipeline.efmi.visibility import collect_dynamic_variables
from studio.pipeline.efmi.visibility import default_condition_visible


JK_DOMAINS = {'$shoe': [1, 0, 2], '$UP': [0, 1], '$skirt': [0, 1], '$color': [1, 0]}
JK_DEFAULTS = {'$shoe': 0, '$hb': 0, '$UP': 0, '$skirt': 0, '$color': 1}
JK_DYNAMIC = {'$mod_enabled', '$object_detected', '$lod_level'}


def translate(text, domains=None, defaults=None, dynamic=None, aliases=None):
    return condition_alternatives(
        text,
        domains if domains is not None else JK_DOMAINS,
        defaults if defaults is not None else JK_DEFAULTS,
        dynamic if dynamic is not None else JK_DYNAMIC,
        aliases or {},
    )


class ConditionTranslationTests(unittest.TestCase):
    def test_strip_and_split_respect_parentheses(self):
        self.assertEqual(strip_outer_parens('((($shoe == 1)))'), '$shoe == 1')
        self.assertEqual(split_top_level('($a == 1 || $a == 2) && $b', '&&'),
                         ['($a == 1 || $a == 2)', '$b'])

    def test_redundant_parentheses_do_not_drop_switch_condition(self):
        # JK's `if (($shoe == 2))` used to fail the single-comparison regex.
        self.assertEqual(translate('(($shoe == 2))'), [[('$shoe', 2)]])
        self.assertEqual(translate('(($UP == 0)) && !(ps == 1718.1)'), [[('$UP', 0)]])

    def test_never_written_variable_is_folded_to_its_default(self):
        # `; global persist $UP = 1` style declarations stay defaults; `$hb` is
        # declared as 0 and never written, so `$hb == 1` is dead code.
        self.assertEqual(translate('($shoe == 1 && $hb == 0)'), [[('$shoe', 1)]])
        self.assertEqual(translate('($shoe == 1 && $hb == 1)'), FALSE)

    def test_disjunction_over_one_variable_becomes_alternatives(self):
        self.assertEqual(translate('($shoe == 0 || $shoe == 2)'),
                         [[('$shoe', 0)], [('$shoe', 2)]])
        self.assertEqual(translate('$shoe != 1'), [[('$shoe', 0)], [('$shoe', 2)]])

    def test_overlapping_disjunction_is_partitioned_without_overlap(self):
        # `($a == 1) || ($b == 1)` is partitioned into pairwise-disjoint DNF terms:
        # `$shoe == 1` OR (`$shoe != 1 && $skirt == 1`).
        result = translate('($shoe == 1) || ($skirt == 1)')
        self.assertEqual(
            result,
            [
                [('$shoe', 1)],
                [('$shoe', 0), ('$skirt', 1)],
                [('$shoe', 2), ('$skirt', 1)],
            ],
        )

    def test_runtime_and_shader_guards_are_ignored(self):
        self.assertIsNone(translate('!(ps == 1718.1)'))
        self.assertIsNone(translate('($mod_enabled && $object_detected)'))
        self.assertEqual(translate('($lod_level == 0) && ($shoe == 1)'), [[('$shoe', 1)]])

    def test_conjunction_of_two_switch_variables(self):
        self.assertEqual(translate('$shoe == 1 && $skirt == 0'),
                         [[('$shoe', 1), ('$skirt', 0)]])

    def test_combined_conditions_keep_or_terms_scoped(self):
        # Bunny's cross-IB draws: runtime guard OR + dispatch alias must stay an
        # AND, otherwise the alias requirement is swallowed and the part is
        # visible in every state (overlapping boots/legs).
        text = combine_conditions(['vs == 202 || vs == 203', '$draw_jiao'])
        self.assertEqual(text, '(vs == 202 || vs == 203) && ($draw_jiao)')
        aliases = {'$draw_jiao': ['$shoe', 1]}
        self.assertEqual(translate(text, aliases=aliases), [[('$shoe', 1)]])

    def test_static_false_condition(self):
        self.assertEqual(translate('$hb == 1'), FALSE)
        self.assertIsNone(translate('$hb == 0'))

    def test_unconditional_condition_has_no_requirement(self):
        self.assertIsNone(translate(''))

    def test_alias_resolution(self):
        aliases = {'$alias': ['$shoe', 2]}
        self.assertEqual(translate('$alias', aliases=aliases), [[('$shoe', 2)]])
        self.assertEqual(translate('!$alias', aliases=aliases),
                         [[('$shoe', 0)], [('$shoe', 1)]])

    def test_multi_value_alias_stays_on_the_source_switch(self):
        aliases = {'$alias': ['$shoe', [0, 2]]}
        self.assertEqual(translate('$alias', aliases=aliases),
                         [[('$shoe', 0)], [('$shoe', 2)]])
        self.assertEqual(translate('!$alias', aliases=aliases), [[('$shoe', 1)]])


class ShaderVariantDedupeTests(unittest.TestCase):
    def _component(self, draws):
        return ComponentDef(component_id=5, draws=draws)

    def test_custom_shader_branch_is_dropped_when_plain_draw_exists(self):
        plain = DrawRange(component_id=5, count=7764, first=17559,
                          conditions=['(($shoe == 2))', '!(ps == 1718.1)'],
                          mesh_name='Component5', commented_vertex_count=None)
        custom = DrawRange(component_id=5, count=7764, first=17559,
                           conditions=['(($shoe == 2))', 'ps == 1718.1'],
                           mesh_name='CustomShaderC5Part6Depth', commented_vertex_count=None)
        other = DrawRange(component_id=5, count=738, first=0, conditions=[],
                          mesh_name='Component5', commented_vertex_count=None)
        components = {5: self._component([other, plain, custom])}
        self.assertEqual(drop_shader_variant_draws(components), 1)
        self.assertEqual([draw.first for draw in components[5].draws], [0, 17559])

    def test_shader_variants_with_different_conditions_are_kept(self):
        plain = DrawRange(component_id=5, count=100, first=0,
                          conditions=['$UP == 0', '!(ps == 1718.1)'],
                          mesh_name='Component5', commented_vertex_count=None)
        custom = DrawRange(component_id=5, count=100, first=0,
                           conditions=['$UP == 1', 'ps == 1718.1'],
                           mesh_name='CustomShaderC5Part6Depth', commented_vertex_count=None)
        components = {5: self._component([plain, custom])}
        self.assertEqual(drop_shader_variant_draws(components), 0)

    def _ttl_pair(self, library_source, borrowed_source):
        """Two draws of one range, everything equal but where TTL came from."""
        returns = {}
        for mesh_name, source in (
            ('Component5', library_source), ('Component5_borrowed', borrowed_source)
        ):
            draw = DrawRange(
                component_id=5, count=7764, first=17559, conditions=[],
                mesh_name=mesh_name, commented_vertex_count=None,
                ttl=True, ttl_source=source,
            )
            returns[mesh_name] = draw
        return returns

    def test_a_library_and_a_borrowed_ttl_draw_are_not_collapsed(self):
        # Same range, resources, textures and (stripped) conditions, but a
        # library call and a lent mask are different sources of one opacity:
        # collapsing them loses which one the report is about.
        draws = self._ttl_pair('library', 'borrowed')
        components = {5: self._component(list(draws.values()))}
        self.assertEqual(drop_shader_variant_draws(components), 0)
        self.assertEqual(
            sorted(draw.mesh_name for draw in components[5].draws),
            ['Component5', 'Component5_borrowed'],
        )

    def test_two_ttl_draws_of_one_source_still_collapse_and_are_reported(self):
        draws = self._ttl_pair('library', 'library')
        components = {5: self._component(list(draws.values()))}
        collapsed: list[dict] = []
        self.assertEqual(drop_shader_variant_draws(components, collapsed=collapsed), 1)
        self.assertEqual([draw.mesh_name for draw in components[5].draws], ['Component5'])
        self.assertEqual(collapsed, [{
            'component': 5,
            'first': 17559,
            'count': 7764,
            'kept': 'Component5',
            'dropped': 'Component5_borrowed',
            'ttl_source': 'library',
            'conditions': [],
        }])


class GuardVariantTests(unittest.TestCase):
    """Same range, same payload, different guard: reported, never merged."""

    @staticmethod
    def _draw(mesh_name, conditions, *, first=0, count=90, **payload):
        return DrawRange(
            component_id=8, count=count, first=first, conditions=list(conditions),
            mesh_name=mesh_name, commented_vertex_count=None, **payload,
        )

    def _find(self, *draws, solved_visible=None):
        return find_guard_variants({8: ComponentDef(8, draws=list(draws))}, solved_visible)

    def _lit_fallback_gbuffer(self):
        guard = '$instance_owner == $\\EFMIv1\\merged_skeleton_instance_id && od === ResourceOpaqueDepth'
        return (
            self._draw('CustomShaderLit', ['$Socks == 0', guard]),
            self._draw('CommandListDraw', ['$Socks == 0', '!(' + guard + ')']),
            self._draw('CustomShaderGBuffer', ['$Socks == 0']),
        )

    def test_draws_split_only_by_a_guard_are_reported_and_all_kept(self):
        draws = self._lit_fallback_gbuffer()
        before = [(draw.mesh_name, list(draw.conditions)) for draw in draws]
        groups = self._find(*draws, solved_visible={(8, 0): True, (8, 1): True})
        self.assertEqual(len(groups), 1)
        group = groups[0]
        self.assertEqual((group['component'], group['first'], group['count']), (8, 0, 90))
        self.assertEqual(group['guard_kind'], ['instance_owner', 'depth_identity'])
        self.assertEqual(group['relation'], 'mutually_exclusive_branches')
        self.assertEqual((group['action'], group['note'] != ''), ('kept_all', True))
        self.assertEqual(
            [(member['index'], member['draw'], member['solved_visible']) for member in group['members']],
            [(0, 'CustomShaderLit', True), (1, 'CommandListDraw', True), (2, 'CustomShaderGBuffer', None)],
        )
        self.assertEqual(
            group['members'][1]['conditions'], ['$Socks == 0', '!(' + draws[0].conditions[1] + ')'],
        )
        # The report describes the draws; it does not touch them.
        self.assertEqual([(draw.mesh_name, list(draw.conditions)) for draw in draws], before)
        self.assertEqual(len(draws), 3)

    def test_unsolved_visibility_is_none(self):
        (group,) = self._find(*self._lit_fallback_gbuffer())
        self.assertEqual([member['solved_visible'] for member in group['members']], [None] * 3)

    def test_guard_kinds_are_read_off_every_side_of_the_split(self):
        # The transparent arm carries no guard of its own; the arm it
        # alternates with does.
        (group,) = self._find(
            self._draw('Forward', ['$Socks == 2', '!($draw_count == 816)']),
            self._draw('Transparent', ['$Socks == 2']),
        )
        self.assertEqual(group['guard_kind'], ['call_parameter'])

    def test_shader_layout_kinds(self):
        (group,) = self._find(
            self._draw('A', ['$v008 == 3']),
            self._draw('B', ['vs->cb_size(0) == 82 && vs->cb_size(3) == 16']),
            self._draw('C', ['ps->cb_size[0].x == 4']),
        )
        self.assertEqual(group['guard_kind'], ['shader_layout', 'vertex_shader_layout'])

    def test_pass_id_members_are_a_different_pass_relation(self):
        (group,) = self._find(
            self._draw('Lit', ['$pass_id == 3']),
            self._draw('GBuffer', ['$pass_id == 1']),
        )
        self.assertEqual((group['guard_kind'], group['relation']), (['pass'], 'different_pass'))

    def test_a_member_without_the_pass_guard_leaves_the_relation_unknown(self):
        (group,) = self._find(
            self._draw('Lit', ['$pass_id == 3']),
            self._draw('Fallback', ['$Socks == 0']),
        )
        self.assertEqual(group['relation'], 'unknown')

    def test_a_switch_variant_is_not_a_guard_variant(self):
        # Same range and payload, but the split is a user switch: an EFF state.
        self.assertEqual(self._find(
            self._draw('Component8', ['$Socks == 0', '$SocksColor == 0']),
            self._draw('Component8', ['$Socks == 0', '$SocksColor == 1']),
        ), [])

    def test_identical_conditions_are_not_a_variant(self):
        self.assertEqual(self._find(
            self._draw('A', ['$Socks == 0']), self._draw('B', ['$Socks == 0']),
        ), [])

    def test_a_different_payload_is_not_a_variant(self):
        # Only the guard would split them, but the arms bind different textures.
        self.assertEqual(self._find(
            self._draw('A', ['$v008 == 3'], texture_refs={'ps-t0': 'Resource_A'}),
            self._draw('B', ['!($v008 == 3)'], texture_refs={'ps-t0': 'Resource_B'}),
        ), [])

    def test_a_different_range_is_not_a_variant(self):
        self.assertEqual(self._find(
            self._draw('A', ['$v008 == 3'], first=0, count=90),
            self._draw('B', ['!($v008 == 3)'], first=90, count=90),
        ), [])

    def test_draws_of_different_components_are_not_compared(self):
        guard = '$v008 == 3'
        components = {
            8: ComponentDef(8, draws=[self._draw('A', [guard])]),
            9: ComponentDef(9, draws=[self._draw('B', ['!(' + guard + ')'])]),
        }
        self.assertEqual(find_guard_variants(components), [])

    def test_groups_are_sorted_by_component_then_range(self):
        guard = '$v008 == 3'
        components = {
            9: ComponentDef(9, draws=[
                self._draw('A', [guard], first=90), self._draw('B', ['!(' + guard + ')'], first=90),
            ]),
            8: ComponentDef(8, draws=[
                self._draw('C', [guard], first=90), self._draw('D', ['!(' + guard + ')'], first=90),
                self._draw('E', [guard], first=0), self._draw('F', ['!(' + guard + ')'], first=0),
            ]),
        }
        groups = find_guard_variants(components)
        self.assertEqual([(g['component'], g['first']) for g in groups], [(8, 0), (8, 90), (9, 90)])

    def test_solved_visibility_marks_a_draw_no_state_shows(self):
        # ``$draw_count`` has no domain, so the solver folds it to its default
        # 0: the ``== 816`` arm is shown in no state, its negation in all.
        draws = [
            self._draw('C2', ['$Socks == 2', '$draw_count == 816']),
            self._draw('Forward', ['$Socks == 2', '!($draw_count == 816)']),
        ]
        components = {8: ComponentDef(8, draws=draws)}
        parsed = ParsedMod(
            root=None, ini_path=None, pre_kv={}, sections=[], resources={},
            components=components, defaults={'$draw_count': 0}, key_swaps={},
        )
        self.assertEqual(
            solved_visibility(build_draw_plan(parsed), components),
            {(8, 0): False, (8, 1): True},
        )


class ExportReportSectionTests(unittest.TestCase):
    def _parsed(self, draws, shader_variants):
        return ParsedMod(
            root=None, ini_path=None, pre_kv={}, sections=[], resources={},
            components={8: ComponentDef(8, draws=draws)}, defaults={},
            key_swaps={}, shader_variants=shader_variants,
        )

    def test_section_reports_guard_groups_and_parser_shader_variants(self):
        guard = '$instance_owner == $\\EFMIv1\\merged_skeleton_instance_id && od === ResourceOpaqueDepth'
        draws = [
            self._lit('Lit', ['$Socks == 0', guard]),
            self._lit('Plain', ['$Socks == 0', '!(' + guard + ')']),
        ]
        shader_variants = {'collapsed': [], 'dropped': [{'dropped': 'Probe'}]}
        parsed = self._parsed(draws, shader_variants)
        section = export_report_section(parsed, {(8, 0): True, (8, 1): True})
        self.assertEqual(sorted(section), ['guard_variants', 'shader_variants'])
        self.assertIs(section['shader_variants'], parsed.shader_variants)
        self.assertEqual([g['guard_kind'] for g in section['guard_variants']], [['instance_owner', 'depth_identity']])
        self.assertEqual(
            [m['solved_visible'] for g in section['guard_variants'] for m in g['members']],
            [True, True],
        )

    def test_unsolved_section_reports_every_member_unsolved(self):
        parsed = self._parsed(self._lit_fallback_gbuffer(), {'collapsed': [], 'dropped': []})
        section = export_report_section(parsed)
        self.assertEqual([m['solved_visible'] for m in section['guard_variants'][0]['members']], [None] * 3)
        self.assertEqual(section['shader_variants'], {'collapsed': [], 'dropped': []})

    @staticmethod
    def _lit(mesh_name, conditions, *, first=0, count=90, **payload):
        return DrawRange(
            component_id=8, count=count, first=first, conditions=list(conditions),
            mesh_name=mesh_name, commented_vertex_count=None, **payload,
        )

    def _lit_fallback_gbuffer(self):
        guard = '$instance_owner == $\\EFMIv1\\merged_skeleton_instance_id && od === ResourceOpaqueDepth'
        return (
            self._lit('CustomShaderLit', ['$Socks == 0', guard]),
            self._lit('CommandListDraw', ['$Socks == 0', '!(' + guard + ')']),
            self._lit('CustomShaderGBuffer', ['$Socks == 0']),
        )


class ToggleAliasTests(unittest.TestCase):
    def _aliases(self, lines):
        defaults, aliases = collect_defaults_and_toggle_aliases(
            {}, [IniSection('CommandListProcessToggles', lines=lines)])
        return defaults, aliases

    def test_single_variable_or_keeps_source_switch(self):
        # Bunny's chest groups: `$draw = ($chest == -1) || ($chest == 15) ...`
        _defaults, aliases = self._aliases([
            '$chest = 15',
            '$a = ($chest == 0) || ($chest == 1) || ($chest == 2)',
            '$e = (($chest == -1) || ($chest == 15) || ($chest == 16))',
        ])
        self.assertEqual(aliases['$a'], ['$chest', [0, 1, 2]])
        self.assertEqual(aliases['$e'], ['$chest', [-1, 15, 16]])
        self.assertFalse(any(str(value[0]).endswith('_alt') for value in aliases.values()))

    def test_multi_variable_compound_still_gets_synthetic_switch(self):
        _defaults, aliases = self._aliases([
            '$a = ($one == 1) && ($two == 0)',
            '$b = ($one == 0) && ($two == 1)',
        ])
        variables = {value[0] for value in aliases.values()}
        self.assertEqual(len(variables), 1)
        self.assertNotIn('$one', variables)

    def test_not_equal_condition_is_left_to_synthetic_path(self):
        _defaults, aliases = self._aliases([
            '$a = ($chest != 0) || ($chest != 1)',
            '$b = ($chest != 0) && ($chest != 1)',
        ])
        self.assertTrue(any(str(value[0]).endswith('_alt') for value in aliases.values()))


class DefaultVisibilityTests(unittest.TestCase):
    def test_compound_conditions_are_evaluated(self):
        self.assertFalse(default_condition_visible(['($shoe == 1 && $hb == 1)'], JK_DEFAULTS, JK_DYNAMIC))
        self.assertFalse(default_condition_visible(['(($shoe == 2))'], JK_DEFAULTS, JK_DYNAMIC))
        self.assertTrue(default_condition_visible(['($shoe == 0 || $shoe == 2)'], JK_DEFAULTS, JK_DYNAMIC))

    def test_bare_variables_use_numeric_truthiness(self):
        # A bare `if $flag` evaluates to the numeric default (int 0/1), not a
        # bool; zero must still hide the draw and non-zero must keep it.
        self.assertFalse(default_condition_visible(['$hb'], JK_DEFAULTS, JK_DYNAMIC))
        self.assertTrue(default_condition_visible(['$color'], JK_DEFAULTS, JK_DYNAMIC))
        self.assertTrue(default_condition_visible(['!$hb'], JK_DEFAULTS, JK_DYNAMIC))
        self.assertFalse(default_condition_visible(['!$color'], JK_DEFAULTS, JK_DYNAMIC))

    def test_bare_variables_inside_boolean_operators(self):
        self.assertFalse(default_condition_visible(['($hb && $shoe == 0)'], JK_DEFAULTS, JK_DYNAMIC))
        self.assertFalse(default_condition_visible(['($hb || $skirt)'], JK_DEFAULTS, JK_DYNAMIC))
        self.assertTrue(default_condition_visible(['($hb || $color)'], JK_DEFAULTS, JK_DYNAMIC))
        self.assertTrue(default_condition_visible(['($color && $shoe == 0)'], JK_DEFAULTS, JK_DYNAMIC))

    def test_unknown_runtime_values_do_not_hide_parts(self):
        self.assertTrue(default_condition_visible(['($mod_enabled && $object_detected)'], JK_DEFAULTS, JK_DYNAMIC))
        self.assertTrue(default_condition_visible(['!(ps == 1718.1)'], JK_DEFAULTS, JK_DYNAMIC))
        self.assertTrue(default_condition_visible(['$some_undeclared_flag'], JK_DEFAULTS, JK_DYNAMIC))

    def test_dynamic_variables_are_not_folded_to_defaults(self):
        sections = [
            IniSection('Constants', lines=['global persist $hb = 0', 'global $lod_level = 0']),
            IniSection('KeyDOWN', lines=['$shoe = 1,0,2']),
            IniSection('CommandListInit', lines=['$hb = 0', '; $other = 1', 'if $x == 1']),
        ]
        dynamic = collect_dynamic_variables(sections)
        self.assertEqual(dynamic, {'$hb'})


class SwitchStateVisibilityTests(unittest.TestCase):
    SWITCHES = {'$hb', '$shoe', '$skirt', '$color'}

    def test_bare_switch_default_zero_hides_pass_through(self):
        # Regression: bare `if $mask` returns int 0 at default, which is not
        # the `False` singleton — the pass-through must still count as hidden.
        self.assertFalse(visible_at_defaults(['$hb'], JK_DEFAULTS, self.SWITCHES))
        self.assertFalse(pass_through_visible([['$hb']], JK_DEFAULTS, self.SWITCHES))

    def test_bare_switch_default_nonzero_stays_visible(self):
        self.assertTrue(visible_at_defaults(['$color'], JK_DEFAULTS, self.SWITCHES))
        self.assertTrue(pass_through_visible([['$color']], JK_DEFAULTS, self.SWITCHES))

    def test_compound_switch_conditions(self):
        self.assertFalse(visible_at_defaults(['$hb && $shoe == 0'], JK_DEFAULTS, self.SWITCHES))
        self.assertTrue(visible_at_defaults(['$color && $shoe == 0'], JK_DEFAULTS, self.SWITCHES))
        self.assertFalse(pass_through_visible([['$hb || $skirt']], JK_DEFAULTS, self.SWITCHES))

    def test_unconditional_pass_through_stays_visible(self):
        self.assertTrue(pass_through_visible([['$hb'], []], JK_DEFAULTS, self.SWITCHES))

    def test_switch_state_reexport_and_blender_import_safety(self):
        import importlib

        from studio.pipeline.efmi import switch_state, switch_states

        for attr in (
            'condition_variables',
            'intersect_switch_conditions',
            'pass_through_visible',
            'switch_states',
            'visible_at_defaults',
        ):
            self.assertIs(getattr(switch_state, attr), getattr(switch_states, attr))

        for mod_name in (
            'studio.pipeline.blender.bone_slots',
            'studio.pipeline.blender.official_attach',
            'studio.pipeline.blender.bone_names',
            'studio.pipeline.blender.cloth_weights',
            'studio.pipeline.blender.physics',
            'studio.pipeline.blender.prepare_shared_tools',
            'studio.pipeline.blender.audits.exported_bone_sources',
            'studio.pipeline.blender.audits.import_geometry',
            'studio.pipeline.blender.audits.verify_import',
            'studio.pipeline.blender.export.entry',
        ):
            mod = importlib.import_module(mod_name)
            self.assertTrue(callable(getattr(mod, 'main', None)), mod_name)


class TimeVariableSteadyStateTests(unittest.TestCase):
    """``$var = time`` per-frame aliases fold comparisons to steady state so
    GUI-driven animation timers stop poisoning the switch algebra."""

    def test_variant_or_animation_timer_recovers_switch_box(self):
        from studio.pipeline.blender.export.conditions import disjoint_condition_boxes
        doms = {'$v108': (0, 1, 2)}
        tv = {'$v127'}
        boxes = disjoint_condition_boxes(
            '($v108 == 2 || $v151 > $v127)', doms, time_variables=tv
        )
        self.assertEqual(boxes, [{'$v108': (2,)}])

    def test_bare_animation_timer_is_steady_false(self):
        from studio.pipeline.blender.export.conditions import disjoint_condition_boxes
        boxes = disjoint_condition_boxes(
            '$v149 > $v127', {'$v109': (0, 1)}, time_variables={'$v127'}
        )
        self.assertEqual(boxes, FALSE)

    def test_time_on_left_is_steady_true(self):
        from studio.pipeline.blender.export.conditions import disjoint_condition_boxes
        boxes = disjoint_condition_boxes(
            '$v127 > $v149', {'$v109': (0, 1)}, time_variables={'$v127'}
        )
        self.assertIsNone(boxes)

    def test_without_time_variables_old_guard_behavior_remains(self):
        from studio.pipeline.blender.export.conditions import disjoint_condition_boxes
        boxes = disjoint_condition_boxes(
            '($v108 == 2 || $v151 > $v127)', {'$v108': (0, 1, 2)}
        )
        self.assertIsNone(boxes)

    def test_counter_frame_transition_is_steady_false(self):
        # Costume-change transition frames ($TShot == N for finite N) never
        # occur in steady state once the time-driven counter saturates.
        from studio.pipeline.blender.export.conditions import disjoint_condition_boxes
        boxes = disjoint_condition_boxes(
            '($Top == 0 && $TShot == 1)', {'$Top': (0, 1, 2, 3)},
            time_variables={'$TShot'},
        )
        self.assertEqual(boxes, FALSE)

    def test_counter_steady_frame_keeps_user_dimension(self):
        # The finished state ($TShot >= 4) is steady-true, so the visibility
        # collapses to the user-switch dimension alone.
        from studio.pipeline.blender.export.conditions import disjoint_condition_boxes
        boxes = disjoint_condition_boxes(
            '($Top == 0 && $TShot >= 4)', {'$Top': (0, 1, 2, 3)},
            time_variables={'$TShot'},
        )
        self.assertEqual(boxes, [{'$Top': (0,)}])

    def test_counter_elif_chain_steady(self):
        # elif-expanded normal-frame predicates carry negations of every
        # transition frame; all of them fold true in steady state.
        from studio.pipeline.blender.export.conditions import disjoint_condition_boxes
        boxes = disjoint_condition_boxes(
            '($Top == 2 && !($TShot == 0) && !($TShot == 1) && !($TShot == 2) && $TShot >= 4)',
            {'$Top': (0, 1, 2, 3)},
            time_variables={'$TShot'},
        )
        self.assertEqual(boxes, [{'$Top': (2,)}])

    def test_pass_guard_or_still_conservative(self):
        from studio.pipeline.blender.export.conditions import disjoint_condition_boxes
        boxes = disjoint_condition_boxes(
            '($v108 == 2 || $draw_component_x)', {'$v108': (0, 1, 2)},
            time_variables={'$v127'},
        )
        self.assertIsNone(boxes)


if __name__ == '__main__':
    unittest.main()
