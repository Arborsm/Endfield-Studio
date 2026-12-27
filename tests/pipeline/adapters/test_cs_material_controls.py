"""Regression tests for UAV variant folding, dead-switch pruning, and CS material sliders."""
from __future__ import annotations

from dataclasses import asdict, replace
from pathlib import Path
import tempfile
import unittest

import numpy as np

from studio.core.studio_panel import panel_controls
from studio.paths import data_root
from studio.pipeline.adapters import AdapterContext, adapter_names, apply_adapters, decide_materials, load_adapters
from studio.pipeline.adapters.cs_material_controls import (
    bake_discrete_cs_presets,
    scan_cs_material_controls,
)
from studio.pipeline.adapters.effect_diagnostics import reconcile_cs_sliders
from studio.pipeline.blender.export.studio_panel import _rgb_groups
from studio.pipeline.efmi.dense_morphs import DenseMorphPass
from studio.pipeline.efmi.ini_rules import apply_ini_rules
from studio.pipeline.efmi.material_decisions import (
    MaterialDecision, MaterialParamRule, merge_material_decisions, serialize_material_decision,
)
from studio.pipeline.efmi.model import ComponentDef, DrawRange, IniSection, ParsedMod, ResourceDef
from studio.pipeline.efmi.postprocess import collapse_uav_only_material_variants
from studio.pipeline.efmi.resource_dedupe import dedupe_resource_package, prune_noop_switches
from studio.pipeline.efmi.ui_canvas_math import evaluate
from studio.viewer.package_descriptor import _viewer_bindings, parse_package_ini


class UavVariantFoldingTests(unittest.TestCase):
    def test_collapses_uav_only_material_variant_pair_and_drops_dead_var(self):
        resources = {
            'ResourceRealDiff': ResourceDef(name='ResourceRealDiff', filename='d.dds'),
            'ResourceSuperColor001': ResourceDef(name='ResourceSuperColor001', filename=''),
        }
        d_off = DrawRange(
            component_id=0,
            first=0,
            count=300,
            mesh_name='Body',
            commented_vertex_count=100,
            conditions=['$swapkey1 == 1', '!($est_color_use001 == 1)'],
            texture_refs={'Diffuse': 'ResourceRealDiff'},
            material_variant=True,
            geometry_conditions=['$swapkey1 == 1'],
        )
        d_on_same = DrawRange(
            component_id=0,
            first=0,
            count=300,
            mesh_name='Body',
            commented_vertex_count=100,
            conditions=['$swapkey1 == 1', '$est_color_use001 == 1'],
            texture_refs={'Diffuse': 'ResourceRealDiff', 'LightMap': 'ResourceSuperColor001'},
            material_variant=True,
            geometry_conditions=['$swapkey1 == 1'],
        )
        comp = ComponentDef(component_id=0, hash='abcd1234', draws=[d_on_same, d_off])
        key_swaps = {
            '$swapkey1': {'key': 'Alt 1', 'section': 'Key1', 'values': [0, 1]},
            '$est_color_use001': {'key': '', 'section': '', 'values': [0, 1]},
        }
        summary = collapse_uav_only_material_variants(
            {0: comp}, resources, key_swaps=key_swaps
        )
        self.assertEqual(summary['collapsed_draws'], 1)
        self.assertEqual(len(comp.draws), 1)
        self.assertEqual(comp.draws[0].conditions, ['$swapkey1 == 1'])
        self.assertNotIn('$est_color_use001', key_swaps)
        self.assertIn('$swapkey1', key_swaps)

    def test_refuses_to_collapse_distinct_file_backed_textures(self):
        resources = {
            'ResA': ResourceDef(name='ResA', filename='a.dds'),
            'ResB': ResourceDef(name='ResB', filename='b.dds'),
        }
        comp = ComponentDef(
            component_id=0,
            hash='abcd1234',
            draws=[
                DrawRange(
                    component_id=0,
                    first=0, count=300, mesh_name='Body',
                    commented_vertex_count=100,
                    conditions=['$color == 0'], texture_refs={'Diffuse': 'ResA'},
                    material_variant=True, geometry_conditions=[],
                ),
                DrawRange(
                    component_id=0,
                    first=0, count=300, mesh_name='Body',
                    commented_vertex_count=100,
                    conditions=['$color == 1'], texture_refs={'Diffuse': 'ResB'},
                    material_variant=True, geometry_conditions=[],
                ),
            ],
        )
        summary = collapse_uav_only_material_variants({0: comp}, resources)
        self.assertEqual(summary['collapsed_draws'], 0)
        self.assertEqual(len(comp.draws), 2)

    def test_refuses_to_collapse_distinct_index_buffers_sharing_first_count(self):
        resources = {
            'ResDiffuse': ResourceDef(name='ResDiffuse', filename='body_d.dds'),
            'IB_Stocking': ResourceDef(name='IB_Stocking', filename='body_stocking.ib'),
            'IB_Plain': ResourceDef(name='IB_Plain', filename='body_plain.ib'),
        }
        comp = ComponentDef(
            component_id=4,
            hash='abcd1234',
            draws=[
                DrawRange(
                    component_id=4,
                    first=0, count=131100, mesh_name='Body',
                    commented_vertex_count=40000,
                    conditions=['$stockings_mode == 0'],
                    texture_refs={'Diffuse': 'ResDiffuse'},
                    resources={'ib': 'IB_Stocking', 'vb0': 'VB0'},
                ),
                DrawRange(
                    component_id=4,
                    first=0, count=131100, mesh_name='Body',
                    commented_vertex_count=40000,
                    conditions=['!($stockings_mode == 0)'],
                    texture_refs={'Diffuse': 'ResDiffuse'},
                    resources={'ib': 'IB_Plain', 'vb0': 'VB0'},
                ),
            ],
        )
        summary = collapse_uav_only_material_variants({4: comp}, resources)
        self.assertEqual(summary['collapsed_draws'], 0)
        self.assertEqual(len(comp.draws), 2)
        self.assertEqual(
            [d.resources['ib'] for d in comp.draws],
            ['IB_Stocking', 'IB_Plain'],
        )


class PruneNoopSwitchesTests(unittest.TestCase):
    def test_prunes_dead_switch_and_preserves_real_switch(self):
        ini = """[Mod]
name=TestMod

[MeshA]
path=meshes/a.effres

[MeshB]
path=meshes/b.effres

[MaterialA]
path=materials/a.effres

[Parameter_switch_dead]
variable=$switch_dead
type=int
default=0

[Parameter_switch_real]
variable=$switch_real
type=int
default=0

[KeySwitch1]
key=CTRL+ALT+1
type=cycle
$switch_dead=0,1
label=est_lightmap_use001

[KeySwitch2]
key=ALT+1
type=cycle
$switch_real=0,1
label=Outfit

[UI_Dead]
variable=$switch_dead
type=dropdown

[Part1]
mesh=MeshA
material=MaterialA
visible=$switch_real == 0 && $switch_dead == 0

[Part2]
mesh=MeshA
material=MaterialA
visible=$switch_real == 0 && $switch_dead == 1

[Part3]
mesh=MeshB
material=MaterialA
visible=$switch_real == 1

[Replace1]
target=body
parts=Part1,Part2,Part3
"""
        with tempfile.TemporaryDirectory() as td:
            pkg = Path(td)
            (pkg / 'mod.ini').write_text(ini, encoding='utf-8')
            report = prune_noop_switches(pkg)
            self.assertEqual(len(report['pruned_switches']), 1)
            self.assertEqual(report['pruned_switches'][0]['variable'], '$switch_dead')
            text = (pkg / 'mod.ini').read_text(encoding='utf-8')
            self.assertNotIn('$switch_dead', text)
            self.assertNotIn('[KeySwitch1]', text)
            self.assertNotIn('[UI_Dead]', text)
            self.assertIn('$switch_real', text)
            self.assertIn('[KeySwitch2]', text)

            # Idempotent second pass + full dedupe_resource_package integration
            again = dedupe_resource_package(pkg)
            self.assertEqual(again['switches']['pruned_switches'], [])


class CsMaterialControlsTests(unittest.TestCase):
    def test_bake_discrete_cs_presets_analytical_tint_and_lightmap(self):
        base = np.full((4, 4, 4), [200, 100, 50, 255], dtype=np.uint8)
        tint_out = bake_discrete_cs_presets(
            Path('dummy_color.hlsl'),
            base,
            {0: (1.0, 0.0, 0.0, 1.0), 1: (0.0, 1.0, 0.0, 1.0)},
            kind='uniform_tint',
        )
        self.assertEqual(set(tint_out), {0, 1})
        self.assertAlmostEqual(float(tint_out[0][0, 0, 0]), 0.46137, places=3)
        self.assertAlmostEqual(float(tint_out[0][0, 0, 1]), 0.0, places=5)
        self.assertAlmostEqual(float(tint_out[0][0, 0, 3]), 1.0, places=5)
        self.assertAlmostEqual(float(tint_out[1][0, 0, 1]), 0.46137, places=3)
        self.assertAlmostEqual(float(tint_out[1][0, 0, 0]), 0.0, places=5)

        lm_out = bake_discrete_cs_presets(
            Path('dummy_lightmap.hlsl'),
            base,
            {0: (0.5, 0.5, 0.5, 0.5), 1: (1.0, 0.0, 0.5, 1.0)},
            kind='uniform_lightmap',
        )
        # Mode 0 with 0.5 neutral control leaves base unchanged
        np.testing.assert_allclose(lm_out[0], base.astype(np.float32) / 255.0, atol=1e-5)
        self.assertAlmostEqual(float(lm_out[1][0, 0, 0]), 1.0, places=5)
        self.assertAlmostEqual(float(lm_out[1][0, 0, 1]), 0.0, places=5)

    def test_bake_honors_exact_tint_equality_and_packed_alpha(self):
        base = np.array([[[0.25, 0.25, 0.25, 0.3], [0.75, 0.75, 0.75, 0.9]]], dtype=np.float32)
        tint = bake_discrete_cs_presets(
            Path('absent.hlsl'), base,
            {i: {61: (0.1, 0.5, 0.9, mode)} for i, mode in enumerate((2, 3, 4, 2.9))},
        )
        np.testing.assert_allclose(tint[0][0], [[0, 0.25, 1, 0.3], [0, 0.75, 1, 0.9]], atol=1e-6)
        np.testing.assert_allclose(tint[1][0], [[0.05, 0.25, 0.45, 0.3], [0.55, 0.75, 0.95, 0.9]], atol=1e-6)
        np.testing.assert_allclose(tint[2][0, :, 0], [0.325, 0.775], atol=1e-6)
        # HLSL compares MODE directly; it does not round fractional modes.
        np.testing.assert_allclose(tint[3][0, :, 0], [0.025, 0.075], atol=1e-6)
        lm = bake_discrete_cs_presets(Path('absent.hlsl'), base, {
            0: {61: (0.5, 0.5, 0.6, 0.3), 62: (0.49, 0, 0, 0)},
            1: {61: (0.5, 0.5, 0.6, 0.3), 62: (0.5, 0, 0, 0)},
        }, kind='uniform_lightmap')
        np.testing.assert_allclose(lm[0][0, :, 2:], [[0.45, 0], [0.95, 0.5]], atol=1e-6)
        np.testing.assert_allclose(lm[1][0, :, 2:], [[0.6, 0.3], [0.6, 0.3]], atol=1e-6)
        np.testing.assert_allclose(base[0, :, 3], [0.3, 0.9])

    def test_real_xiaoyang_mod_detects_deduplicated_cs_sliders(self):
        mod_root = data_root() / 'inputs' / 'efmi-mods' / 'DISABLED xiaoyang-campus-jk'
        official = data_root() / 'inputs' / 'eff-character-sources' / 'chr_0025_ardelia_postmodel.eff'
        if not mod_root.is_dir() or not official.is_dir():
            self.skipTest('local xiaoyang-campus-jk sample not available')
        ctx = AdapterContext(mod_root=mod_root, package=None, official_package=official)
        ev = scan_cs_material_controls(ctx)
        self.assertGreaterEqual(len(ev.shaders), 2)
        self.assertGreaterEqual(len(ev.slider_groups), 2)
        self.assertEqual({b.profile for b in ev.slider_groups}, {'gray_blend', 'packed_offset'})

        # As in Blender, decide before loading the donor and settle only after
        # it is known. A package-wide capability check used to drop G here.
        decisions = decide_materials(AdapterContext(mod_root, None, None, parsed=ctx.parse()),
                                     switches={'cs_material_controls': True})
        cs_rules = [
            rule
            for dec in decisions.values()
            for rule in dec.param_rules
        ]
        target_props = {r.target_prop for r in cs_rules}
        self.assertIn('_BaseColor', target_props)
        self.assertIn('_Metallic', target_props)
        self.assertIn('_Smoothness', target_props)
        self.assertIn('_Specular', target_props)
        self.assertTrue(all('lightmap_a' in r.variable for r in cs_rules if r.target_prop == '_Smoothness'))
        # Deduplicated: should NOT spam 168 sliders
        unique_vars = {r.variable for r in cs_rules}
        self.assertLessEqual(len(unique_vars), 16)

        candidates = {}
        ctx.extras['cs_slider_candidates'] = candidates
        reports = apply_adapters(ctx, switches={'cs_material_controls': True})
        cs_rep = next(r for r in reports if r['name'] == 'cs_material_controls')
        self.assertTrue(cs_rep['enabled'])
        self.assertIsNone(cs_rep.get('failed'))
        self.assertFalse(cs_rep['applied'])  # no package was written

        materials = {f'C{cid}': f'MaterialC{cid}' for cid, _ in decisions}
        emitted = {}
        with tempfile.TemporaryDirectory() as td:
            package = Path(td)
            (package / 'mod.ini').write_text(
                '[Mod]\nscript_version=2\n' + ''.join(
                    f'[{mid}]\nsource.asset=M_actor_ardelia_cloth_01\n' for mid in materials.values()
                ),
                encoding='utf-8',
            )
            apply_ini_rules(
                package, mod_root=mod_root, material_ids=materials, emitted_cs_sliders=emitted,
                cs_slider_candidates=candidates, official_package=official,
                material_reports=[{
                    'exported_material': f'C{cid}',
                    'material_decision': serialize_material_decision(decision),
                } for (cid, _), decision in decisions.items()],
            )
            sections = parse_package_ini(package / 'mod.ini')
            controls = panel_controls(sections)
            self.assertEqual(len(_rgb_groups(sections, controls)), 2)
            self.assertTrue(controls['$efmi_est_color_filter_mode'].integer)
            self.assertEqual(controls['$efmi_est_color_filter_mode'].default, 0)
            self.assertEqual(controls['$efmi_est_color_filter_mode'].maximum, 4)
            self.assertNotIn('$efmi_est_lightmap_b001', controls)
            self.assertIn('$efmi_est_lightmap_g001', controls)
        pending = [asdict(d) for decision in decisions.values() for d in decision.diagnostics]
        reconcile_cs_sliders(reports, pending, candidates, emitted)
        lightmaps = [d for d in pending if d['capability'] == 'detail_normal_specular']
        self.assertTrue(lightmaps)
        for row in lightmaps:
            self.assertIn('_Specular', row['applied_fallback'])
            self.assertNotIn('Planned', row['applied_fallback'])
        self.assertEqual(cs_rep['evidence']['emitted_slider_group_count'], 4)
        effects = next(r for r in reports if r['name'] == 'effect_diagnostics')
        rows = {row['draw_name']: row for row in effects['diagnostics']}
        self.assertIn('Overlay', rows['res/component_color.hlsl']['applied_fallback'])
        self.assertIn('Override', rows['res/component_lightmap.hlsl']['applied_fallback'])
        self.assertIn('B occlusion', rows['res/component_lightmap.hlsl']['what_is_lost'])
        for name in ('res/component_color.hlsl', 'res/component_lightmap.hlsl'):
            self.assertEqual(rows[name]['tier'], 'approximate')
            self.assertIn('Live EFF', rows[name]['applied_fallback'])
            self.assertFalse(any(name in line for line in effects['warnings']))


class CsSliderExportTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name) / 'mod'
        root.mkdir()
        package = root.parent / 'package'
        package.mkdir()
        self.ini = package / 'mod.ini'
        self.ini.write_text('[Mod]\nscript_version=2\n[MaterialBody]\npath=body.mat\n', encoding='utf-8')
        kernel = '''
            Texture2D<float4> Src : register(t0);
            RWTexture2D<float4> Dst : register(u0);
            Texture1D<float4> IniParams : register(t120);
            [numthreads(8,8,1)]
            void main(uint3 tid : SV_DispatchThreadID) {
                Dst[tid.xy] = Src[tid.xy] * IniParams[87];
            }
        '''
        (root / 'other').mkdir()
        for name in ('tint.hlsl', 'lightmap.hlsl', 'other/tint.hlsl'):
            (root / name).write_text(kernel, encoding='utf-8')
        parsed = ParsedMod(
            root, root / 'mod.ini', {}, [
                IniSection('CustomShaderTint', lines=['cs = tint.hlsl']),
                IniSection('CustomShaderLightmap', lines=['cs = lightmap.hlsl']),
                IniSection('CommandListSet', lines=[
                    'x87 = $shared', 'y87 = $green', 'run = CustomShaderTint',
                    'y87 = $gloss', 'run = CustomShaderLightmap',
                ]),
                IniSection('CommandList_Draw_Component0', lines=[
                    'run = CommandListSet', 'drawindexed = 3, 0, 0',
                ]),
            ], {}, {0: ComponentDef(0, draws=[DrawRange(0, 3, 0, [], 'Body', None)])}, {}, {},
        )
        self.candidates = {}
        self.ctx = AdapterContext(root, package, None, parsed=parsed,
                                  extras={'cs_slider_candidates': self.candidates})
        load_adapters()
        self.switches = {name: name in ('cs_material_controls', 'effect_diagnostics')
                         for name in adapter_names()}

    def _export(self, *, disable=False, other_writer=False):
        decision = decide_materials(self.ctx, self.switches)[0, 0]
        if other_writer:
            decision = replace(decision, kind_sources={'param:_BaseColor': 'other'})
        reports = apply_adapters(self.ctx, {**self.switches, 'cs_material_controls': not disable})
        emitted = {}
        apply_ini_rules(
            self.ctx.package, mod_root=self.ctx.mod_root,
            material_reports=[{'exported_material': 'body',
                               'material_decision': serialize_material_decision(decision)}],
            material_ids={'body': 'MaterialBody'}, emitted_cs_sliders=emitted,
            cs_slider_candidates=self.candidates, official_package=self.ctx.official_package,
        )
        draw_rows = [asdict(d) for d in decision.diagnostics]
        reconcile_cs_sliders(reports, draw_rows, self.candidates, emitted)
        adapters = {r['name']: r for r in reports}
        return adapters['effect_diagnostics'], adapters['cs_material_controls'], draw_rows

    def test_unrelated_kernel_cannot_be_baked_as_grayscale_by_filename(self):
        from unittest.mock import patch

        with patch('studio.pipeline.efmi.shader_probe.d3d11_offscreen_available', return_value=False):
            with self.assertRaisesRegex(ValueError, 'No verified analytical'):
                bake_discrete_cs_presets(self.ctx.mod_root / 'tint.hlsl',
                                         np.ones((1, 1, 4), dtype=np.float32), {0: (1, 1, 1, 3)})

    def test_only_winning_slider_channels_settle_their_own_pass(self):
        with self.ini.open('a', encoding='utf-8') as f:
            f.write('[RuleExisting]\ntarget=MaterialBody\ndo=target.float._Smoothness = 1\n')
        effects, cs, draw_rows = self._export()
        self.assertIn('target.float._Metallic = clamp($efmi_shared', self.ini.read_text(encoding='utf-8'))
        self.assertEqual(cs['evidence']['emitted_slider_group_count'], 2)
        self.assertEqual(effects['evidence']['tier_counts'], {'approximate': 2, 'unsupported': 1})
        self.assertEqual(effects['diagnostics'], effects['evidence']['diagnostics'])
        rows = {d['draw_name']: d for d in effects['diagnostics']}
        self.assertEqual(rows['other/tint.hlsl']['tier'], 'unsupported')
        self.assertIn('planned:bake_uv_cs', rows['other/tint.hlsl']['applied_fallback'])
        self.assertIn('_BaseColor.g', rows['tint.hlsl']['applied_fallback'])
        self.assertIn('grayscale', rows['tint.hlsl']['what_is_lost'])
        self.assertIn('_Metallic', rows['lightmap.hlsl']['applied_fallback'])
        self.assertIn('offset', rows['lightmap.hlsl']['what_is_lost'])
        for row in [*draw_rows, *cs['diagnostics'], *effects['diagnostics']]:
            if row['tier'] == 'approximate':
                self.assertNotIn('_Smoothness', row['applied_fallback'])
                self.assertNotIn('planned:', row['applied_fallback'])
        self.assertEqual(len(effects['warnings']), 1)
        self.assertIn('other/tint.hlsl', effects['warnings'][0])

    def test_suppressed_controls_are_not_published(self):
        with self.ini.open('a', encoding='utf-8') as f:
            for i, prop in enumerate(('color._BaseColor.r', 'color._BaseColor.g',
                                      'float._Metallic', 'float._Smoothness')):
                f.write(f'[Rule{i}]\ntarget=MaterialBody\ndo=target.{prop} = 0\n')
        effects, cs, draw_rows = self._export()
        self.assertNotIn('variable=$efmi_green', self.ini.read_text(encoding='utf-8'))
        self.assertFalse(cs['applied'])
        self.assertFalse(draw_rows)
        self.assertEqual(effects['evidence']['tier_counts'], {'unsupported': 3})

    def test_disabled_adapter_cannot_use_cached_decisions(self):
        effects, cs, _ = self._export(disable=True)
        self.assertFalse(cs['enabled'])
        self.assertEqual(effects['evidence']['tier_counts'], {'unsupported': 3})

    def test_another_adapters_rule_is_not_a_cs_fallback(self):
        effects, _, _ = self._export(other_writer=True)
        rows = {row['draw_name']: row for row in effects['diagnostics']}
        self.assertEqual(rows['tint.hlsl']['tier'], 'unsupported')
        self.assertEqual(rows['lightmap.hlsl']['tier'], 'approximate')

    def test_independent_alpha_writer_survives_cs_switch_and_material_merge(self):
        cs = decide_materials(self.ctx, self.switches)[0, 0]
        opacity = MaterialDecision(component_id=0, source_index=0, source='efmittl_translucency',
                                   param_rules=(MaterialParamRule('_BaseColor', 'color', '$opacity',
                                                                 '$opacity', 'a'),))
        self._export()
        for pair in ((cs, opacity), (opacity, cs)):
            merged = merge_material_decisions(pair)[0, 0]
            for enabled in (True, False):
                self.ini.write_text('[Mod]\nscript_version=2\n[MaterialBody]\npath=body.mat\n')
                emitted = {}
                apply_ini_rules(
                    self.ctx.package, mod_root=self.ctx.mod_root, material_ids={'body': 'MaterialBody'},
                    material_reports=[{'exported_material': 'body',
                                       'material_decision': serialize_material_decision(merged)}],
                    emitted_cs_sliders=emitted, cs_slider_candidates=self.candidates if enabled else {},
                )
                text = self.ini.read_text()
                self.assertIn('target.color._BaseColor.a = $efmi_opacity', text)
                self.assertEqual('target.color._BaseColor.g' in text, enabled)
                self.assertEqual(any(r.component == 'g' for _, r in emitted), enabled)
                self.assertFalse(any(r.component == 'a' for _, r in emitted))

    def test_native_tint_modes_project_clipped_hlsl_and_leave_alpha_untouched(self):
        (self.ctx.mod_root / 'tint.hlsl').write_text('''
            Texture2D<float4> Src : register(t0);
            RWTexture2D<float4> Result : register(u0);
            Texture1D<float4> IniParams : register(t120);
            #define RGB IniParams[12].xyz
            #define M IniParams[12].w
            [numthreads(8,8,1)]
            void main(uint3 p : SV_DispatchThreadID) {
                float4 col = Src[p.xy];
                float lum = dot(col.rgb, float3(0.2126,0.7152,0.0722));
                float3 a = lum.xxx;
                float3 b;
                if (M == 1) b = a * RGB;
                else if (M == 2) b = a + 2.0 * RGB - 1.0;
                else if (M == 3) b = (lum < 0.5) ? 2.0 * a * RGB : 1.0 - 2.0 * (1.0 - a) * (1.0 - RGB);
                else if (M == 4) b = 1.0 - (1.0 - a) * (1.0 - RGB);
                else b = a * RGB;
                Result[p.xy] = float4(saturate(b), col.a);
            }
        ''', encoding='utf-8')
        self.ctx.parsed.sections[2].lines = [
            'if $enabled == 1 && $active == 1', 'x12 = $red', 'y12 = $green', 'z12 = $blue',
            'w12 = $blend', 'run = CustomShaderTint', 'endif',
        ]
        self.ctx.parsed.defaults.update({'$enabled': 0, '$active': 1, '$blend': 3})
        (self.ctx.package / 'body.mat').write_text('format=EFFMAT\nvalue4._BaseColor=0.8,0.75,1,0.3\n')
        effects, _, _ = self._export()
        sections = parse_package_ini(self.ini)
        controls = panel_controls(sections)
        self.assertEqual(controls['$efmi_blend'].default, 0)
        self.assertEqual(_rgb_groups(sections, controls), [('$efmi_red', '$efmi_green', '$efmi_blue')])
        lines = next(s['do'] for name, s in sections.items() if name.startswith('Rule')
                     and 'target.color._BaseColor.r' in s['do'])
        expressions = [line.split('=', 1)[1].strip() for line in lines.splitlines()
                       if line.strip().startswith('target.color._BaseColor.r')]
        self.assertEqual(len(expressions), 5)
        self.assertEqual(evaluate(expressions[0], {}), 0.8)
        self.assertNotIn('target.color._BaseColor.a', self.ini.read_text())
        x = (np.arange(256, dtype=np.float32) + 0.5) / 256
        ramp = np.broadcast_to(x[None, :, None], (1, 256, 3))
        for t in (0.15, 0.5, 0.78):
            outputs = bake_discrete_cs_presets(Path('absent.hlsl'), ramp,
                                               {i: (t, t, t, i) for i in range(1, 5)})
            for mode, pixels in outputs.items():
                expected = 0.8 * np.dot(x, pixels[0, :, 0]) / np.dot(x, x)
                actual = evaluate(expressions[mode], {'$efmi_red': t})
                self.assertAlmostEqual(actual, expected, places=4)
        diag = next(d for d in effects['diagnostics'] if d['draw_name'] == 'tint.hlsl')
        self.assertIn('Screen', diag['applied_fallback'])
        self.assertNotIn('Screen', diag['what_is_lost'])
        self.assertIn('grayscale', diag['what_is_lost'])

    def _packed_shader(self, lines):
        # A renamed shader on different rows, with a deliberately misleading filename.
        (self.ctx.mod_root / 'tint.hlsl').write_text('''
            Texture2D<float4> Tex : register(t0);
            RWTexture2D<float4> Write : register(u0);
            Texture1D<float4> IniParams : register(t120);
            #define P IniParams[43]
            #define Kind IniParams[44].x
            [numthreads(8,8,1)]
            void main(uint3 tid : SV_DispatchThreadID) {
                float4 rgba = Tex[tid.xy];
                float4 data = (Kind < 0.5) ? saturate(rgba + (P * 2 - 1)) : saturate(P);
                Write[tid.xy] = data;
            }
        ''', encoding='utf-8')
        self.ctx.parsed.sections[2].lines = lines
        self.ctx.parsed.defaults.update({'$rough': 0.5, '$metal': 0.5, '$lm_mode': 0, '$preset': 1})
        official = self.ctx.mod_root.parent / 'donor'
        (official / 'materials').mkdir(parents=True)
        (official / 'materials/body.mat').write_text(
            'format=EFFMAT\nfloat._Metallic=0.3\nfloat._Smoothness=0.27\n', encoding='utf-8',
        )
        (official / 'materials/other.mat').write_text('float._Specular=1\n', encoding='utf-8')
        self.ctx.official_package = official
        (self.ctx.package / 'body.mat').write_text(
            'format=EFFMAT\nsource=actor/BODY.mat\nfloat._Metallic=0.15\n', encoding='utf-8',
        )

    def test_packed_modes_use_real_donor_and_override_values_and_ignore_missing_slots(self):
        self._packed_shader([
            'x43 = $metal', 'y43 = $shine', 'z43 = $ao', 'w43 = $rough', 'x44 = $lm_mode',
            'run = CustomShaderTint',
        ])
        effects, cs, draws = self._export()
        sections = parse_package_ini(self.ini)
        controls = panel_controls(sections)
        self.assertEqual(set(controls), {'$efmi_metal', '$efmi_rough', '$efmi_lm_mode'})
        self.assertTrue(controls['$efmi_lm_mode'].integer)
        self.assertEqual(controls['$efmi_rough'].default, 0.5)
        bindings = _viewer_bindings(sections)['viewerBindings']['materials']['MaterialBody']
        exprs = {b['property']: b['value'] for b in bindings}
        self.assertIn('0.15 + 2 * $efmi_metal - 1', exprs['_Metallic'])
        self.assertIn('0.27 + 2 * $efmi_rough - 1', exprs['_Smoothness'])
        self.assertIn('clamp($efmi_rough, 0, 1)', exprs['_Smoothness'])
        self.assertIn('$efmi_lm_mode == 0', exprs['_Smoothness'])
        self.assertEqual(cs['evidence']['emitted_slider_group_count'], 1)
        self.assertNotIn('_Specular', draws[0]['applied_fallback'])
        self.assertIn('Offset', draws[0]['applied_fallback'])
        self.assertNotIn('Override', draws[0]['what_is_lost'])
        self.assertIn('No winning rule for _Specular', draws[0]['what_is_lost'])
        self.assertFalse(any('tint.hlsl' == d['draw_name'] and d['tier'] == 'unsupported'
                             for d in effects['diagnostics']))

    def test_complete_literal_preset_branches_have_a_live_consumer(self):
        self._packed_shader([
            'if $preset == 0', 'x43 = 0.3', 'y43 = 0.5', 'z43 = 0.5', 'w43 = 0.6', 'x44 = 0',
            'run = CustomShaderTint', 'elif $preset == 1',
            'x43 = 0.8', 'y43 = 0.9', 'z43 = 1', 'w43 = 0.1', 'x44 = 1',
            'run = CustomShaderTint', 'endif',
        ])
        _, cs, _ = self._export()
        sections = parse_package_ini(self.ini)
        controls = panel_controls(sections)
        self.assertEqual(set(controls), {'$efmi_preset'})
        self.assertTrue(controls['$efmi_preset'].integer)
        self.assertEqual(controls['$efmi_preset'].default, 1)
        expressions = _viewer_bindings(sections)['viewerBindings']['materials']['MaterialBody']
        smooth = next(row['value'] for row in expressions if row['property'] == '_Smoothness')
        self.assertIn('$efmi_preset == 0', smooth)
        self.assertIn('0.27 + 2 * 0.6 - 1', smooth)
        self.assertIn('clamp(0.1, 0, 1)', smooth)
        self.assertEqual(cs['evidence']['emitted_preset_selectors'], ['$efmi_preset'])

    def test_partial_presets_do_not_reuse_previous_branch_lanes(self):
        self._packed_shader([
            'if $preset == 0', 'x43 = 0.3', 'y43 = 0.5', 'z43 = 0.5', 'w43 = 0.6', 'x44 = 0',
            'run = CustomShaderTint', 'elif $preset == 1', 'x43 = 0.8', 'run = CustomShaderTint', 'endif',
        ])
        self.assertFalse(decide_materials(self.ctx, self.switches))

    def test_external_dense_morph_cannot_claim_local_namesake_or_block_sibling(self):
        root = self.ctx.mod_root
        kernel = '''
            RWBuffer<float> OutPos : register(u0);
            [numthreads(64,1,1)]
            void main(uint3 tid : SV_DispatchThreadID) { OutPos[tid.x] = 1.0; }
        '''
        for name in ('outside.hlsl', 'local.hlsl'):
            (root / name).write_text(kernel, encoding='utf-8')
        self.ctx.parsed.dense_morphs = [
            DenseMorphPass(IniSection('CS'), path, 'base', 'morph', 'out', 1, ('$a', '$b'))
            for path in (root.parent / 'outside.hlsl', root / 'other/../local.hlsl')
        ]
        self.ctx.extras['dense_shape_keys'] = {'Body': ['a', 'b']}
        reports = apply_adapters(self.ctx, self.switches)
        effects = next(r for r in reports if r['name'] == 'effect_diagnostics')
        self.assertNotIn('failed', effects)
        rows = {d['draw_name']: d for d in effects['diagnostics']}
        self.assertEqual(rows['outside.hlsl']['tier'], 'unsupported')
        self.assertEqual(rows['local.hlsl']['tier'], 'approximate')


if __name__ == '__main__':
    unittest.main()
