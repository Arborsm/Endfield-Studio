"""Cross-file controller identity from raw INI to the user-visible key and cycle."""
import tempfile
import unittest
from pathlib import Path

from studio.core.effkeys import switch_control_id
from studio.ecosystems.bem.converter import _analyze_switch_groups
from studio.pipeline.blender.reconstruct import extract_float_key_swaps
from studio.pipeline.efmi.draw_plan import build_draw_plan, synthesize_persist_switch_domains
from studio.pipeline.efmi.parser import parse_mod
from studio.server.methods.efmi import inspect_mod


class ScopedSwitchTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def controller(self, ns, key, values='2,0', *, name='style', default='0'):
        (self.root / (ns.replace('\\', '-') + '.ini')).write_text(
            f'namespace = {ns}\n[Constants]\nglobal persist ${name} = {default}\n'
            f'[KeyStyle]\nkey = {key}\ntype = cycle\n${name} = {values}\n', encoding='utf-8')

    def parse(self, *guards, namespace=''):
        draws = ''.join(f'if {expr}\ndrawindexed = 6, {6*i}, 0\nendif\n' for i, expr in enumerate(guards))
        (self.root / 'mod.ini').write_text(
            (f'namespace = {namespace}\n' if namespace else '') +
            '[TextureOverride_EntryPoint_Component0]\nhash = 11223344\nmatch_index_count = 12\n'
            'handling = skip\nrun = CommandList_Draw_Component0\n'
            '[CommandList_Draw_Component0]\nib = ResourceIndex\n' + draws +
            '[ResourceIndex]\nfilename = meshes/$style.ib\n', encoding='utf-8')
        return parse_mod(self.root, apply_supplement=False)

    def test_original_key_and_control_id_with_extra_menu_state(self):
        self.controller(r'Zhuangfangyi\Master', 'CTRL VK_OEM_COMMA', name='draw_short_hair', default='2')
        full = r'$\Zhuangfangyi\Master\draw_short_hair'
        parsed = self.parse(full + ' == 3', full.upper() + ' == 0')
        self.assertEqual(set(parsed.key_swaps), {full})
        self.assertEqual(parsed.key_swaps[full]['values'], [2, 0, 3])
        plan = build_draw_plan(parsed)
        self.assertEqual(plan.switch_domains, {full: [2, 0, 3]})
        self.assertEqual(plan.default_state_key, full + '=2')
        self.assertEqual([d.first for d in plan.components[0].states[full + '=3']], [0])
        switch, = inspect_mod(self.root)['switches']
        self.assertEqual(switch['default_eff_key'], 'CTRL+COMMA')
        self.assertFalse(switch['key_auto_mapped'])
        self.assertEqual(switch_control_id('mod', switch['variable']), switch_control_id('mod', full))
        _, groups = _analyze_switch_groups(parsed, {0: {}})
        self.assertEqual(set(groups), {full})
        self.assertEqual(groups[full]['default'], 2)

    def test_mixed_spellings_form_one_axis_and_local_id_stays_stable(self):
        self.controller('A', 'ALT 1', name='Style')
        parsed = self.parse('$style == 0', r'$\a\STYLE == 2', namespace='A')
        self.assertEqual(build_draw_plan(parsed).switch_domains, {'$Style': [2, 0]})
        self.assertEqual(parsed.resources['ResourceIndex'].filename, 'meshes/$style.ib')
        self.assertEqual(parsed.switch_aliases[r'$\a\style'], '$Style')
        self.assertEqual([d.conditions for d in parsed.components[0].draws], [['$Style == 0'], ['$Style == 2']])

    def test_disjoint_owners_keep_independent_defaults_cycles_and_keys(self):
        self.controller('A', '1', default='2')
        self.controller('B', '2', '0,1')
        a, b = r'$\A\style', r'$\B\style'
        parsed = self.parse(a + ' == 0', b + ' == 1')
        self.assertEqual({k: v['key'] for k, v in parsed.key_swaps.items()}, {a: '1', b: '2'})
        self.assertNotIn('$style', parsed.switch_aliases)
        self.assertEqual([parsed.defaults[k] for k in (a, b)], [2, 0])
        plan = build_draw_plan(parsed)
        self.assertEqual(plan.total_state_count, 4)
        self.assertFalse(plan.components[0].states[plan.default_state_key])
        self.assertEqual([d.first for d in plan.components[0].states[a + '=0,' + b + '=1']], [0, 6])
        self.controller('A', '2', '0,1')
        same_key = self.parse(a + ' == 0', b + ' == 1')
        self.assertEqual(set(same_key.key_swaps), {a, b})

    def test_qualified_key_and_local_draw_preserve_local_spelling(self):
        (self.root / 'bindings.ini').write_text(
            '[KeyStyle]\nkey = ALT 9\ntype = cycle\n$\\Actor\\style = 2,0\n', encoding='utf-8')
        parsed = self.parse('$style == 2', namespace='Actor')
        self.assertEqual(set(parsed.key_swaps), {'$style'})
        self.assertEqual(parsed.key_swaps['$style']['key'], 'ALT 9')
        self.assertEqual(build_draw_plan(parsed).switch_domains, {'$style': [2, 0]})

    def test_unrelated_namespace_cannot_reuse_an_authored_key(self):
        self.controller('A', 'ALT 7')
        (self.root / 'B.ini').write_text('namespace = B\n[Constants]\nglobal persist $style = 1\n')
        parsed = self.parse(r'$\B\style == 0')
        self.assertEqual(set(parsed.key_swaps), {r'$\A\style'})
        self.assertEqual(build_draw_plan(parsed).switch_domains, {r'$\B\style': [0, 1]})
        self.assertFalse(inspect_mod(self.root)['switches'][0]['source_key'])

    def test_float_key_preserves_exact_values_and_nearest_default(self):
        self.controller('A', 'CTRL 8', '1,0.85,0.4', default='0.85')
        full = r'$\A\style'
        parsed = self.parse(full + ' == 0.85', full + ' == 0.4')
        self.assertEqual(extract_float_key_swaps(parsed), {full: [1.0, 0.85, 0.4]})
        self.assertEqual(parsed.key_swaps[full]['key'], 'CTRL 8')
        plan = build_draw_plan(parsed)
        self.assertEqual(plan.switch_domains, {full: [1.0, 0.85, 0.4]})
        self.assertEqual([draw.first for draw in plan.components[0].states[plan.default_state_key]], [0])

    def test_legacy_scene_only_reuses_unique_integer_owner(self):
        full = r'$\Mod\Style'
        for ambiguous in (True, False):
            with self.subTest(ambiguous=ambiguous):
                swaps = {'$style': {'key': 'CTRL 1', 'values': [2, 0]}}
                if ambiguous:
                    swaps[r'$\Other\style'] = {'key': '3', 'values': [0, 1]}
                domains = {var: meta['values'] for var, meta in swaps.items()}
                new = synthesize_persist_switch_domains([full + ' == 3'], [full], domains, {}, [], swaps, {})
                self.assertEqual(new, [full] if ambiguous else [])
                self.assertEqual(swaps[full]['key'], '' if ambiguous else 'CTRL 1')
                self.assertEqual(domains[full], [0, 1, 3] if ambiguous else [2, 0, 3])
                self.assertEqual(domains['$style'], [2, 0])

    def test_single_state_and_unbound_persist_keep_boolean_complement(self):
        self.controller('A', 'X', '1')
        full = r'$\A\style'
        parsed = self.parse(full + ' == 1')
        self.assertEqual(build_draw_plan(parsed).switch_domains[full], [1, 0])
        domains = {}
        swaps = {}
        names = [r'$\A\style', r'$\B\style']
        self.assertEqual(synthesize_persist_switch_domains(names, names, domains, {}, [], swaps, {}), names)
        self.assertEqual(domains, {var: [0, 1] for var in names})
