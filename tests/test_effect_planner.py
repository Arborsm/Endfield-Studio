"""Unit tests for cross-pass graph, capability planner, caps, crossib, and diagnostics."""
from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

import numpy as np

from studio.pipeline.adapters import AdapterContext, apply_adapters
from studio.pipeline.adapters.rabbitfx_textures import decide_rabbitfx_draws
from studio.pipeline.efmi.effect_planner import (
    analyze_mod_effects,
    mod_effect_plan_to_json,
    plan_regex_effect,
    plan_shader_effects,
)
from studio.pipeline.efmi.material_decisions import EffectTier, TransparencyMode
from studio.pipeline.efmi.model import ComponentDef, DrawRange
from studio.pipeline.efmi.official_mat_caps import (
    find_transparent_donor,
    load_official_material_caps,
    validate_effmat_edits,
)
from studio.pipeline.efmi.pass_graph import BlendSpec, PassNode, ShaderRegexEntry, build_pass_graph
from studio.pipeline.efmi.raw_crossib import (
    classify_crossib_skeleton,
    collapse_missing_bone_weights,
)
from studio.pipeline.efmi.shader_ir import (
    AlphaOrigin,
    CoordSpace,
    DiscardFact,
    OutputChannelFact,
    ShaderAnalysis,
    ShaderStage,
    TextureSampleFact,
    VertexOutputFact,
    analyze_hlsl,
)
from studio.pipeline.efmi.shader_probe import analyze_mask_histogram

_REPO_ROOT = Path(__file__).resolve().parent.parent
_EFMITTL_ROOT = _REPO_ROOT / 'reference' / 'upstream' / 'EFMITTL' / 'EFMITTL'
_OFFICIAL_ARDELIA = _REPO_ROOT / 'inputs' / 'eff-character-sources' / 'chr_0025_ardelia_postmodel.eff'


class PassGraphTests(unittest.TestCase):
    def test_synthetic_five_layer_capture_to_composite(self):
        ini_parts = []
        for idx in range(5):
            ini_parts.append(
                f'[CustomShaderLayer{idx}]\n'
                f'blend = disable\n'
                f'o0 = set_viewport ref ResourceLayerRT{idx}\n'
                f'ps = layer.hlsl\n'
                f'drawindexed = 300, {idx * 300}, 0\n'
            )
        comp_reads = '\n'.join(f'ps-t{100 + idx} = ref ResourceLayerRT{idx}' for idx in range(5))
        ini_parts.append(
            '[CustomShaderComposite]\n'
            'blend = ADD ONE INV_SRC_ALPHA\n'
            f'{comp_reads}\n'
            'vs = composite.hlsl\n'
            'ps = composite.hlsl\n'
            'draw = 3, 0\n'
        )
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / 'mod.ini').write_text('\n'.join(ini_parts), encoding='utf-8')
            (root / 'layer.hlsl').write_text(
                'Texture2D<float4> Base : register(t0);\n'
                'SamplerState S : register(s0);\n'
                'float4 main(float2 uv : TEXCOORD0) : SV_Target0 { return Base.Sample(S, uv); }\n',
                encoding='utf-8',
            )
            (root / 'composite.hlsl').write_text(
                'void main(uint id : SV_VertexID, out float4 p : SV_Position) {\n'
                '    p = float4(id == 2 ? 3.0 : -1.0, id == 1 ? 3.0 : -1.0, 0.0, 1.0);\n'
                '}\n',
                encoding='utf-8',
            )
            graph = build_pass_graph(root)
        self.assertEqual(len(graph.multi_layer_groups), 1)
        group = graph.multi_layer_groups[0]
        self.assertEqual(group.layer_count, 5)
        self.assertTrue(group.composite_blend.is_premultiplied_alpha)
        self.assertEqual(len(group.shared_resources), 5)

    def test_real_efmittl_pass_graph_resolves_aliases_and_alpha_merges(self):
        if not _EFMITTL_ROOT.is_dir():
            self.skipTest(f'EFMITTL root missing: {_EFMITTL_ROOT}')
        graph = build_pass_graph(_EFMITTL_ROOT)
        self.assertTrue(graph.nodes)
        self.assertTrue(graph.alias_map)
        self.assertTrue(graph.multi_layer_groups)
        group = next(
            (g for g in graph.multi_layer_groups if g.same_layer_alpha_merges),
            None,
        )
        self.assertIsNotNone(group, 'expected EFMITTL mask[0]=8 alpha pass merge')
        # Merged alpha-only passes must not double-count layers.
        self.assertLess(group.layer_count, len(group.layer_pass_ids))


class StockingDualModeAndPolicyTests(unittest.TestCase):
    def _build_gradient_mask(self, *, intermediate_ratio: float = 0.09) -> np.ndarray:
        """Build a 100x100 uint8 mask with ~9% intermediate gradient pixels."""
        mask = np.zeros((100, 100), dtype=np.uint8)
        total = mask.size
        n_inter = int(round(total * intermediate_ratio))
        flat = mask.ravel()
        flat[:n_inter] = 128  # 0.50 intermediate alpha
        flat[n_inter:n_inter + 5000] = 255
        return mask

    def test_dual_mode_stocking_9pct_gradient_preserves_0995_and_blocks_05(self):
        hlsl = """
        Texture2D<float4> StockingMask : register(t100);
        Texture1D<float4> IniParams : register(t120);
        SamplerState Samp : register(s0);

        float4 main(float2 uv : TEXCOORD0) : SV_Target0
        {
            float mode_flag = IniParams[180].x;
            float mask = StockingMask.Sample(Samp, uv).a;
            float clamped = mask >= 0.995 ? 1.0 : mask;
            if (mode_flag < 0.5) {
                if (clamped < 1.0)
                    discard;
            }
            return float4(0.9, 0.9, 0.9, clamped);
        }
        """
        analysis = analyze_hlsl(hlsl, filename='stocking_dual.hlsl')
        hist = analyze_mask_histogram(self._build_gradient_mask(intermediate_ratio=0.09))
        self.assertAlmostEqual(hist.intermediate_ratio, 0.09, places=3)
        self.assertFalse(hist.is_binary)

        # Case A: Mode split plan with approximate layered alpha allowed.
        plan = plan_shader_effects(analysis, mask_histogram=hist, allow_approximate_layered_alpha=True)
        self.assertIsNotNone(plan.transparency)
        variants = plan.transparency.mode_variants
        self.assertEqual(len(variants), 2)
        binary_var, smooth_var = variants
        # Binary branch retains exact extracted threshold (1.0 from clamped < 1.0 discard), NEVER hardcoded 0.5!
        self.assertEqual(binary_var['mode'], TransparencyMode.ALPHA_TEST.value)
        self.assertNotAlmostEqual(binary_var['threshold'], 0.5, places=2)
        self.assertGreater(binary_var['threshold'], 0.9)
        # Smooth branch NEVER degrades to alpha_test.
        self.assertNotEqual(smooth_var['mode'], TransparencyMode.ALPHA_TEST.value)
        # No tag.RenderType=Transparent emitted anywhere.
        self.assertNotIn('tag.RenderType', plan.material_props)
        # Extreme threshold diagnostic must mention pending in-game verification.
        extreme_diags = [
            d for d in plan.diagnostics
            if d.capability == 'alpha_test' and '待实机验证' in d.why_not_exact
        ]
        self.assertTrue(extreme_diags)

        # Case B: Exact threshold 0.995 via clip(a - 0.995) with extreme threshold diagnostic.
        clip_hlsl = """
        Texture2D<float4> Mask : register(t100);
        Texture1D<float4> IniParams : register(t120);
        SamplerState Samp : register(s0);
        float4 main(float2 uv : TEXCOORD0) : SV_Target0
        {
            float a = Mask.Sample(Samp, uv).a;
            if (IniParams[180].x == 0 && a < 0.995)
                discard;
            return float4(1, 1, 1, a);
        }
        """
        clip_plan = plan_shader_effects(
            analyze_hlsl(clip_hlsl, filename='stocking_clip.hlsl'),
            mask_histogram=hist,
            allow_approximate_layered_alpha=False,
        )
        self.assertAlmostEqual(clip_plan.transparency.threshold, 0.995, places=4)
        self.assertEqual(clip_plan.transparency.mode_variants[1]['mode'], TransparencyMode.UNSUPPORTED.value)
        self.assertNotIn('tag.RenderType', clip_plan.material_props)
        self.assertTrue(any('0.995' in d.effect_summary and 'pending in-game verification' in d.effect_summary
                            for d in clip_plan.diagnostics))

        # Case C: Continuous gradient mask WITHOUT mode split hard-blocks alpha_test completely.
        smooth_only_hlsl = """
        Texture2D<float4> Mask : register(t100);
        SamplerState Samp : register(s0);
        float4 main(float2 uv : TEXCOORD0) : SV_Target0
        {
            float a = Mask.Sample(Samp, uv).a;
            return float4(1, 1, 1, a);
        }
        """
        blocked_plan = plan_shader_effects(
            analyze_hlsl(smooth_only_hlsl, filename='stocking_smooth.hlsl'),
            mask_histogram=hist,
            allow_approximate_layered_alpha=False,
        )
        self.assertEqual(blocked_plan.transparency.mode, TransparencyMode.UNSUPPORTED.value)
        self.assertNotIn('float._AlphaClipThreshold', blocked_plan.material_props)
        self.assertNotIn('tag.RenderType', blocked_plan.material_props)

    def test_hlsl_prioritized_over_sibling_bin(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / 'mod.ini').write_text(
                '[CustomShaderTest]\n'
                'ps = effect.hlsl\n'
                'drawindexed = 30, 0, 0\n',
                encoding='utf-8',
            )
            (root / 'effect.hlsl').write_text(
                'Texture2D<float4> Base : register(t0);\n'
                'SamplerState S : register(s0);\n'
                'float4 main(float2 uv : TEXCOORD0) : SV_Target0 { return Base.Sample(S, uv); }\n',
                encoding='utf-8',
            )
            # Sibling compiled DXBC stub with the same stem.
            (root / 'effect.ps_5_0.8000.bin').write_bytes(b'DXBC' + b'\x00' * 40)
            mod_plan = analyze_mod_effects(root)
        names = [s.filename for s in mod_plan.shaders]
        self.assertIn('effect.hlsl', names)
        self.assertNotIn('effect.ps_5_0.8000.bin', names)


class SpeculativeMappingPolicyTests(unittest.TestCase):
    def test_unverified_effects_stay_unsupported_with_no_speculative_props(self):
        # 1. Additive 1/1 overlay
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / 'mod.ini').write_text(
                '[CustomShaderGlow]\n'
                'blend = ADD ONE ONE\n'
                'ps = glow.hlsl\n'
                'drawindexed = 30, 0, 0\n',
                encoding='utf-8',
            )
            (root / 'glow.hlsl').write_text(
                'float4 main(float2 uv : TEXCOORD0) : SV_Target0 { return float4(1, 0.5, 0, 1); }\n',
                encoding='utf-8',
            )
            mod_plan = analyze_mod_effects(root, allow_experimental_approximations=False)
        add_plan = mod_plan.shaders[0]
        self.assertEqual(add_plan.overall_tier, EffectTier.UNSUPPORTED.value)
        self.assertEqual(add_plan.material_props, {})
        self.assertTrue(any('待实机验证' in d.applied_fallback for d in add_plan.diagnostics))

        # 2. Dynamic time color
        time_hlsl = """
        Texture1D<float4> IniParams : register(t120);
        float4 main(float2 uv : TEXCOORD0) : SV_Target0
        {
            float t = IniParams[100].x;
            return float4(sin(t), cos(t), 1.0, 1.0);
        }
        """
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / 'mod.ini').write_text(
                '[Constants]\n'
                '[CustomShaderTime]\n'
                'x100 = time\n'
                'ps = time.hlsl\n'
                'drawindexed = 30, 0, 0\n',
                encoding='utf-8',
            )
            (root / 'time.hlsl').write_text(time_hlsl, encoding='utf-8')
            time_plan = analyze_mod_effects(root, allow_experimental_approximations=False).shaders[0]
        self.assertEqual(time_plan.overall_tier, EffectTier.UNSUPPORTED.value)
        self.assertEqual(time_plan.material_props, {})
        self.assertTrue(any(d.capability == 'dynamic_time_color' for d in time_plan.diagnostics))

        # 3. View-angle effect (no speculative _SilkStockings / _EnableStylizedFresnel)
        view_hlsl = """
        cbuffer ViewCB : register(b0) {
            float3 cameraPos;
        };
        float4 main(float3 normal : NORMAL0, float3 worldPos : TEXCOORD1) : SV_Target0
        {
            float3 v = normalize(cameraPos - worldPos);
            float rim = pow(1.0 - saturate(dot(normalize(normal), v)), 3.0);
            return float4(rim, rim, rim, 1.0);
        }
        """
        fake_caps = None
        if _OFFICIAL_ARDELIA.is_dir():
            fake_caps = load_official_material_caps(_OFFICIAL_ARDELIA)
        view_plan = plan_shader_effects(
            analyze_hlsl(view_hlsl, filename='view_rim.hlsl'),
            official_caps=fake_caps,
            allow_experimental_approximations=False,
        )
        self.assertEqual(view_plan.overall_tier, EffectTier.UNSUPPORTED.value)
        self.assertNotIn('float._SilkStockings', view_plan.material_props)
        self.assertNotIn('float._EnableStylizedFresnel', view_plan.material_props)
        self.assertTrue(any(d.capability == 'view_angle_effect' for d in view_plan.diagnostics))

        # 4. Time-driven vertex animation via IniParams time row (verified path)
        va_hlsl = """
        Texture1D<float4> IniParams : register(t120);
        float4 main(float3 pos : POSITION0) : SV_Position
        {
            pos.y += sin(IniParams[100].x + pos.x);
            return float4(pos, 1.0);
        }
        """
        va_plan = plan_shader_effects(
            analyze_hlsl(va_hlsl, filename='vertex_wave.hlsl'),
            file_time_rows={100},
            official_caps=fake_caps,
            allow_experimental_approximations=False,
        )
        self.assertEqual(va_plan.overall_tier, EffectTier.UNSUPPORTED.value)
        self.assertNotIn('float._VertexAnimationEnable', va_plan.material_props)
        self.assertTrue(any(d.capability == 'vertex_displacement' for d in va_plan.diagnostics))


class OfficialMatCapsTests(unittest.TestCase):
    def test_validate_effmat_edits_rejects_bad_keys_and_accepts_valid(self):
        edits = {
            'linear._BaseMap': '0',
            'bogus._Foo': '1',
            'render_queue': '5001',
            'float._EnableAlphaTest': '1',
            'float._AlphaClipThreshold': '0.995',
            'keyword._EMISSION': '1',
            'color._EmissionColor': '1, 0.5, 0.25, 1',
        }
        safe, rejected = validate_effmat_edits(edits)
        self.assertNotIn('linear._BaseMap', safe)
        self.assertNotIn('bogus._Foo', safe)
        self.assertNotIn('render_queue', safe)
        self.assertEqual(safe['float._EnableAlphaTest'], '1')
        self.assertEqual(safe['float._AlphaClipThreshold'], '0.995')
        self.assertEqual(safe['keyword._EMISSION'], '1')
        self.assertEqual(safe['color._EmissionColor'], '1, 0.5, 0.25, 1')
        self.assertEqual(len(rejected), 3)

    def test_find_transparent_donor_on_real_official_package(self):
        if not _OFFICIAL_ARDELIA.is_dir():
            self.skipTest(f'Official package missing: {_OFFICIAL_ARDELIA}')
        caps = load_official_material_caps(_OFFICIAL_ARDELIA)
        self.assertTrue(caps)
        donor = find_transparent_donor(caps)
        self.assertIsNotNone(donor)
        self.assertTrue(donor.is_transparent)


class CrossibSkeletonTests(unittest.TestCase):
    def test_classify_crossib_skeleton_tiers(self):
        exact = classify_crossib_skeleton(['root', 'spine'], ['root', 'spine', 'head'])
        self.assertEqual(exact['tier'], EffectTier.EXACT.value)
        self.assertIsNone(exact['diagnostic'])

        approx = classify_crossib_skeleton(
            ['root', 'spine', 'skirt_01'],
            ['root', 'spine'],
            same_character=True,
        )
        self.assertEqual(approx['tier'], EffectTier.APPROXIMATE.value)
        self.assertIsNotNone(approx['diagnostic'])
        self.assertEqual(approx['missing_bones'], ['skirt_01'])

        unsupported = classify_crossib_skeleton(
            ['a', 'b', 'c', 'd'],
            ['a'],
        )
        self.assertEqual(unsupported['tier'], EffectTier.UNSUPPORTED.value)
        self.assertIsNotNone(unsupported['diagnostic'])

        dual_rig = classify_crossib_skeleton(
            ['root', 'spine'],
            ['root', 'spine'],
            has_runtime_dual_rig=True,
        )
        self.assertEqual(dual_rig['tier'], EffectTier.UNSUPPORTED.value)
        self.assertEqual(dual_rig['diagnostic'].capability, 'crossib_dual_rig')

    def test_collapse_missing_bone_weights_ancestor_walk_and_cycle_guard(self):
        weights = {
            'pelvis': 0.4,
            'skirt_tip': 0.3,
            'skirt_mid': 0.2,
            'cycle_a': 0.1,
        }
        missing = {'skirt_tip', 'skirt_mid', 'cycle_a', 'cycle_b'}
        parent_map = {
            'skirt_tip': 'skirt_mid',
            'skirt_mid': 'pelvis',
            'pelvis': None,
            'cycle_a': 'cycle_b',
            'cycle_b': 'cycle_a',
        }
        collapsed, log = collapse_missing_bone_weights(weights, missing, parent_map)
        self.assertEqual(list(collapsed.keys()), ['pelvis'])
        self.assertAlmostEqual(sum(collapsed.values()), 1.0, places=6)
        self.assertTrue(any('dropped' in line for line in log))
        self.assertTrue(any('skirt_tip' in line and 'pelvis' in line for line in log))


class RabbitFxDiagnosticsTests(unittest.TestCase):
    def test_pure_texture_replacement_emits_zero_loss_diagnostics(self):
        from types import SimpleNamespace
        from studio.pipeline.adapters.rabbitfx_textures import HandoffDecision

        comp = ComponentDef(component_id=0)
        comp.draws.append(DrawRange(
            component_id=0,
            count=30,
            first=0,
            conditions=[],
            mesh_name='body_draw',
            commented_vertex_count=None,
            handoffs=(('mod.ini', 'CommandList0', 10, 'Diffuse', 'ResourceDiff'),),
        ))
        parsed = SimpleNamespace(components={0: comp})
        verdicts = [HandoffDecision(
            label='mod.ini:CommandList0:10: Diffuse',
            kind='Diffuse',
            bound='ResourceDiff',
            material_kind='Diffuse',
            source_file='mod.ini',
            section='CommandList0',
            file='textures/diff.dds',
        )]
        decisions = decide_rabbitfx_draws(parsed, verdicts, evidence={'runs': [], 'dynamic_effects': {}})
        self.assertEqual(len(decisions), 1)
        self.assertEqual(decisions[0].diagnostics, ())

    def test_rainmap_dynamic_time_and_run_emit_structured_diagnostics(self):
        from types import SimpleNamespace
        from studio.pipeline.adapters.rabbitfx_textures import HandoffDecision

        comp = ComponentDef(component_id=0)
        comp.draws.append(DrawRange(
            component_id=0,
            count=30,
            first=0,
            conditions=[],
            mesh_name='rain_draw',
            commented_vertex_count=None,
            handoffs=(('mod.ini', 'CommandListRain', 10, 'RainMap', 'ResourceRain'),),
        ))
        parsed = SimpleNamespace(components={0: comp})
        verdicts = [HandoffDecision(
            label='mod.ini:CommandListRain:10: RainMap',
            kind='RainMap',
            bound='ResourceRain',
            material_kind=None,
            source_file='mod.ini',
            section='CommandListRain',
            reason='no HGRP/CharacterNPR texture slot',
        )]
        evidence = {
            'runs': [{'file': 'mod.ini', 'section': 'CommandListRain', 'line': 12, 'draws_after_run': 1}],
            'brightness_values': [5.0],
            'dynamic_effects': {
                'mod.ini::CommandListRain': {
                    'brightness_exprs': ['sin(time) * 10'],
                    'hsv_exprs': [],
                },
            },
        }
        decisions = decide_rabbitfx_draws(parsed, verdicts, evidence=evidence)
        self.assertEqual(len(decisions), 1)
        diags = decisions[0].diagnostics
        self.assertGreaterEqual(len(diags), 3)
        summaries = ' '.join(d.effect_summary for d in diags)
        self.assertIn('RainMap', summaries)
        self.assertIn('Run', summaries)
        self.assertIn('brightness', summaries.lower())


class EffectDiagnosticsAdapterEndToEndTests(unittest.TestCase):
    def test_adapter_reports_custom_shader_and_shader_regex(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            mod = root / 'mod'
            mod.mkdir()
            (mod / 'mod.ini').write_text(
                '[CustomShaderPost]\n'
                'ps = post.hlsl\n'
                'draw = 3, 0\n'
                '\n'
                '[ShaderRegexRim]\n'
                'shader_model = ps_5_0\n'
                '[ShaderRegexRim.Pattern]\n'
                'mov o0.xyzw, r0.xyzw\n'
                '[ShaderRegexRim.Pattern.replace]\n'
                'dp3 r1.x, v2.xyzx, cb0[4].xyzx\n'
                'mov o0.xyzw, r0.xyzw\n'
                '[ShaderRegexRim.InsertDeclarations]\n'
                'dcl_constantbuffer cb0[8], immediateIndexed\n',
                encoding='utf-8',
            )
            (mod / 'post.hlsl').write_text(
                'Texture2D<float4> Scene : register(t100);\n'
                'float4 main(float4 pos : SV_Position) : SV_Target0 {\n'
                '    return Scene.Load(int3(pos.xy, 0));\n'
                '}\n',
                encoding='utf-8',
            )
            ctx = AdapterContext(mod_root=mod, package=root / 'pkg', official_package=root / 'off')
            reports = apply_adapters(ctx)
        report = next(r for r in reports if r['name'] == 'effect_diagnostics')
        self.assertTrue(report['enabled'])
        self.assertTrue(report['preconditions']['has_shader_or_regex_effects'])
        self.assertEqual(report['evidence']['shader_count'], 1)
        self.assertEqual(report['evidence']['regex_count'], 1)
        self.assertGreaterEqual(report['evidence']['diagnostic_count'], 2)
        self.assertTrue(report['downgrade'])
        self.assertTrue(report['warnings'])
        # Ensure JSON serialization helper works cleanly.
        plan_json = mod_effect_plan_to_json(ctx.extras['effect_plan'])
        self.assertEqual(plan_json['summary']['shader_count'], 1)
        self.assertEqual(plan_json['summary']['regex_count'], 1)


class CorpusAccuracyRegressionTests(unittest.TestCase):
    def test_draw_2d_panel_emits_ui_panel_without_screen_or_alpha_test(self):
        hlsl = """
        #define SIZE IniParams[87].xy
        Texture1D<float4> IniParams : register(t120);
        Texture2D<float4> PanelTex : register(t100);
        SamplerState Samp : register(s0);

        #ifdef VERTEX_SHADER
        void main(uint id : SV_VertexID, out float4 pos : SV_Position, out float2 uv : TEXCOORD0)
        {
            float2 corner = float2((id << 1) & 2, id & 2);
            pos = float4(corner * SIZE - 1.0, 0.0, 1.0);
            uv = corner;
        }
        #endif

        #ifdef PIXEL_SHADER
        float4 main(float4 pos : SV_Position, float2 uv : TEXCOORD0) : SV_Target0
        {
            uint2 dims;
            PanelTex.GetDimensions(dims.x, dims.y);
            if (!dims.x || !dims.y) discard;
            return PanelTex.Sample(Samp, uv);
        }
        #endif
        """
        plan = plan_shader_effects(analyze_hlsl(hlsl, filename='draw_2d.hlsl'))
        kinds = {c.kind for c in plan.capabilities}
        self.assertIn('ui_panel', kinds)
        self.assertNotIn('screen_space_effect', kinds)
        self.assertNotIn('alpha_test', kinds)
        self.assertEqual(plan.overall_tier, EffectTier.UNSUPPORTED.value)

    def test_custom_menu_hlsl_using_non87_iniparams_is_ui_panel(self):
        hlsl = """
        Texture1D<float4> IniParams : register(t120);
        struct Varyings { float4 pos : SV_Position; float2 uv : TEXCOORD0; };
        #ifdef VERTEX_SHADER
        void main(uint id : SV_VertexID, out Varyings o) {
            float2 uv = float2(id & 1, (id >> 1) & 1);
            float2 screen = IniParams[91].zw + uv * IniParams[91].xy;
            o.pos = float4(screen.x * 2 - 1, 1 - screen.y * 2, 0, 1);
            o.uv = uv;
        }
        #endif
        #ifdef PIXEL_SHADER
        Texture2D<float4> Thumbnails : register(t100);
        float4 main(Varyings i) : SV_Target0 {
            return Thumbnails.Load(int3(i.uv * 128, 0));
        }
        #endif
        """
        plan = plan_shader_effects(analyze_hlsl(hlsl, filename='UI/Menu.hlsl'))
        kinds = {c.kind for c in plan.capabilities}
        self.assertIn('ui_panel', kinds)
        self.assertNotIn('screen_space_effect', kinds)
        self.assertNotIn('per_pixel_alpha', kinds)

    def test_rwtexture_compute_shader_without_time_is_bakeable_static_color(self):
        hlsl = """
        Texture2D<float4> SrcTex : register(t0);
        RWTexture2D<float4> DstTex : register(u0);

        [numthreads(8, 8, 1)]
        void main(uint3 tid : SV_DispatchThreadID)
        {
            float4 c = SrcTex.Load(int3(tid.xy, 0));
            DstTex[tid.xy] = c * float4(1.0, 0.9, 0.8, 1.0);
        }
        """
        analysis = analyze_hlsl(hlsl, filename='component_color.hlsl')
        plan = plan_shader_effects(analysis)
        kinds = {c.kind for c in plan.capabilities}
        self.assertIn('static_color_tex_op', kinds)
        self.assertNotIn('vertex_displacement', kinds)
        cap = next(c for c in plan.capabilities if c.kind == 'static_color_tex_op')
        self.assertEqual(cap.tier, EffectTier.BAKE.value)
        self.assertEqual(cap.eff_lowering, 'bake_uv_cs')

    def test_match_only_shader_regex_is_exact_with_no_loss_diagnostic(self):
        entry = ShaderRegexEntry(
            ini_file='mod.ini',
            section='ShaderRegexCrossIBClassifier',
            target_hashes=(),
            pattern_lines=('sample r0.xyzw, v1.xyxx, t0.xyzw, s0',),
            replace_lines=(),
            decl_lines=(),
        )
        rplan = plan_regex_effect(entry)
        self.assertEqual(rplan['hook_stage'], 'match_only')
        self.assertEqual(rplan['tier'], EffectTier.EXACT.value)
        self.assertEqual(rplan['bake_recipes'], [])
        self.assertEqual(rplan['diagnostics'], [])
        self.assertEqual(rplan['diagnostic_objects'], ())

    def test_pure_vs_never_emits_pixel_transparency_or_blend_state(self):
        vs_analysis = ShaderAnalysis(
            filename='extract_cb1_vs.hlsl',
            stage=ShaderStage.VS,
            stages=('vs',),
            texture_slots=(100,),
            private_slots=(100,),
            uav_registers=(),
            uav_writes=False,
            ini_params_reads=(),
            text_time_indices=(),
            time_names=(),
            samples=(),
            discard=DiscardFact(
                present=True,
                threshold=0.5,
                condition_sources=('t100.w',),
                mode_gate_var=None,
                comparator='<',
            ),
            outputs=(
                OutputChannelFact(
                    target=0,
                    alpha_origins=(AlphaOrigin.TEXTURE_UV,),
                    alpha_slots=(100,),
                    rgb_sources=('t100.x',),
                    alpha_sources=('t100.w',),
                ),
            ),
            vertex=VertexOutputFact(
                writes_sv_position=True,
                position_source='model',
            ),
            render_targets=0,
        )
        blend_node = PassNode(
            id='CustomShaderVS',
            ini_file='mod.ini',
            section='CustomShaderVS',
            kind='custom_shader',
            phase=0,
            shader_files={'vs': 'extract_cb1_vs.hlsl'},
            blend=BlendSpec(enabled=True, op='MAX', src='ONE', dst='ONE', raw='MAX ONE ONE'),
            write_masks={},
            rt_writes={},
            depth_write=(),
            uav_writes={},
            tex_reads={},
            copies=(),
            ini_params_writes={},
            draw_calls=1,
            draw_ranges=((3, 0),),
            guards=(),
        )
        plan = plan_shader_effects(vs_analysis, pass_nodes=(blend_node,))
        kinds = {c.kind for c in plan.capabilities}
        self.assertNotIn('per_pixel_alpha', kinds)
        self.assertNotIn('alpha_test', kinds)
        self.assertNotIn('blend_state', kinds)
        self.assertIsNone(plan.transparency)

    def test_decompiled_character_ps_with_vanilla_low_slot_screen_load_not_screen_space(self):
        char_ps = ShaderAnalysis(
            filename='ardelia_005_silk.hlsl',
            stage=ShaderStage.PS,
            stages=('ps',),
            texture_slots=(0, 3),
            private_slots=(),
            uav_registers=(),
            uav_writes=False,
            ini_params_reads=(),
            text_time_indices=(),
            time_names=(),
            samples=(
                TextureSampleFact(
                    slot=0,
                    resource_name='BaseTex',
                    op='sample',
                    coord_space=CoordSpace.UV,
                    coord_sources=('TEXCOORD0',),
                    channels_used='xyzw',
                ),
                TextureSampleFact(
                    slot=3,
                    resource_name='ShadowTex',
                    op='ld',
                    coord_space=CoordSpace.SCREEN,
                    coord_sources=('SV_Position',),
                    channels_used='x',
                ),
            ),
            discard=DiscardFact(
                present=True,
                threshold=None,
                condition_sources=('resinfo:t0', 'dims.x', 'SV_Position.x', 'depth', 'const'),
                mode_gate_var=None,
            ),
            outputs=(
                OutputChannelFact(
                    target=0,
                    alpha_origins=(AlphaOrigin.CONSTANT,),
                    alpha_slots=(),
                    rgb_sources=('t0.x', 't3.x'),
                    alpha_sources=('const',),
                    depends_on_screen=True,
                ),
            ),
            vertex=None,
            render_targets=1,
            uses_resinfo=True,
        )
        plan = plan_shader_effects(char_ps)
        kinds = {c.kind for c in plan.capabilities}
        self.assertNotIn('screen_space_effect', kinds)
        self.assertNotIn('alpha_test', kinds)

    def test_stem_deduplication_prefers_bin_over_asm(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / 'mod.ini').write_text(
                '[CustomShaderFoo]\n'
                'vs = Foo.asm\n'
                'drawindexed = 30, 0, 0\n',
                encoding='utf-8',
            )
            (root / 'Foo.asm').write_text(
                'vs_5_0\n'
                'dcl_input v0.xyz\n'
                'dcl_output_siv o0.xyzw, position\n'
                'mov o0.xyzw, v0.xyzx\n'
                'ret\n',
                encoding='utf-8',
            )
            (root / 'Foo.vs_5_0.8000.bin').write_bytes(b'DXBC' + b'\x00' * 40)
            mod_plan = analyze_mod_effects(root)
        names = [s.filename for s in mod_plan.shaders]
        self.assertIn('Foo.vs_5_0.8000.bin', names)
        self.assertNotIn('Foo.asm', names)

    def test_uav_helper_ps_with_constant_alpha_is_not_reported_as_alpha_blend(self):
        helper_ps = ShaderAnalysis(
            filename='hlsl/extract_cb1_ps.hlsl',
            stage=ShaderStage.PS,
            stages=('ps',),
            texture_slots=(),
            private_slots=(),
            uav_registers=('u0',),
            uav_writes=True,
            uav_texture_writes=False,
            uav_buffer_writes=True,
            ini_params_reads=(),
            text_time_indices=(),
            time_names=(),
            samples=(),
            discard=None,
            outputs=(
                OutputChannelFact(
                    target=0,
                    alpha_origins=(AlphaOrigin.CONSTANT,),
                    alpha_slots=(),
                    rgb_sources=('const',),
                    alpha_sources=('const',),
                ),
            ),
            vertex=None,
            render_targets=1,
        )
        node = PassNode(
            id='CustomShaderExtractCB1',
            ini_file='mod.ini',
            section='CustomShaderExtractCB1',
            kind='custom_shader',
            phase=0,
            shader_files={'ps': 'hlsl/extract_cb1_ps.hlsl'},
            blend=BlendSpec.parse('ADD SRC_ALPHA INV_SRC_ALPHA'),
            write_masks={},
            rt_writes={},
            depth_write=(),
            uav_writes={0: ('ResourceCB1',)},
            tex_reads={},
            copies=(),
            ini_params_writes={},
            draw_calls=1,
            draw_ranges=(),
            guards=(),
        )
        plan = plan_shader_effects(helper_ps, pass_nodes=[node])
        self.assertNotIn('per_pixel_alpha', {c.kind for c in plan.capabilities})
        self.assertIsNone(plan.transparency)


if __name__ == '__main__':
    unittest.main()
