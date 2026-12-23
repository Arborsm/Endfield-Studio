"""Regression tests for UAV variant folding, dead-switch pruning, and CS material sliders."""
from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

import numpy as np

from studio.pipeline.adapters import AdapterContext, apply_adapters, decide_materials
from studio.pipeline.adapters.cs_material_controls import (
    bake_discrete_cs_presets,
    scan_cs_material_controls,
)
from studio.pipeline.efmi.model import ComponentDef, DrawRange, ResourceDef
from studio.pipeline.efmi.postprocess import collapse_uav_only_material_variants
from studio.pipeline.efmi.resource_dedupe import dedupe_resource_package, prune_noop_switches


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

    def test_real_xiaoyang_mod_detects_deduplicated_cs_sliders(self):
        mod_root = Path('inputs/efmi-mods/DISABLED xiaoyang-campus-jk')
        official = Path('inputs/eff-character-sources/chr_0025_ardelia_postmodel.eff')
        if not mod_root.is_dir() or not official.is_dir():
            self.skipTest('local xiaoyang-campus-jk sample not available')
        ctx = AdapterContext(mod_root=mod_root, package=None, official_package=official)
        ev = scan_cs_material_controls(ctx)
        self.assertGreaterEqual(len(ev.shaders), 2)
        self.assertGreaterEqual(len(ev.slider_groups), 2)

        decisions = decide_materials(ctx, switches={'cs_material_controls': True})
        cs_rules = [
            rule
            for dec in decisions.values()
            for rule in dec.param_rules
        ]
        target_props = {r.target_prop for r in cs_rules}
        self.assertIn('_BaseColor', target_props)
        self.assertIn('_Metallic', target_props)
        self.assertIn('_Smoothness', target_props)
        # Deduplicated: should NOT spam 168 sliders
        unique_vars = {r.variable for r in cs_rules}
        self.assertLessEqual(len(unique_vars), 16)

        reports = apply_adapters(ctx, switches={'cs_material_controls': True})
        cs_rep = next(r for r in reports if r['name'] == 'cs_material_controls')
        self.assertTrue(cs_rep['enabled'])
        self.assertIsNone(cs_rep.get('failed'))
        self.assertTrue(cs_rep['applied'])


if __name__ == '__main__':
    unittest.main()
