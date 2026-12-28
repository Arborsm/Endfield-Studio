"""Unit tests for unified shader IR and per-lane dataflow analysis."""
from __future__ import annotations

from pathlib import Path
import json
import tempfile
import unittest
from unittest import mock

import numpy as np

from studio.pipeline.efmi import _d3d11_eval_worker
from studio.pipeline.efmi import shader_probe
from studio.pipeline.efmi.shader_ir import (
    AlphaOrigin,
    CoordSpace,
    ShaderStage,
    analyze_dxbc_asm,
    analyze_hlsl,
    analyze_shader_file,
    analyze_shader_regex,
    to_json_dict,
)

_REPO_ROOT = Path(__file__).resolve().parents[3]
_EFMITTL_SHADERS = _REPO_ROOT / 'upstream' / 'EFMITTL' / 'EFMITTL' / 'shaders'


class ShaderReuseTests(unittest.TestCase):
    @mock.patch.dict('os.environ', EFMI_USE_D3DCOMPILER='0')
    def test_host_analysis_roundtrip_and_changed_source(self):
        from threading import Event
        from studio.pipeline.efmi.shader_prefetch import _prepare, read_prefetch

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / 'mod.ini').write_text('[CustomShaderTest]\nps = test.hlsl\n')
            shader = root / 'test.hlsl'
            shader.write_text("""
                Texture2D<float4> mask : register(t100);
                SamplerState samp : register(s0);
                float4 main(float2 uv : TEXCOORD0) : SV_Target {
                    float4 c = mask.Sample(samp, uv);
                    clip(c.a - 0.5);
                    return c;
                }
            """)
            dest = root / 'facts.json'
            _prepare(root, dest, Event())
            cache = read_prefetch(dest)
            self.assertEqual(len(cache), 1)
            restored = next(iter(cache.values()))
            self.assertEqual(restored, analyze_shader_file(shader))
            self.assertIsInstance(restored.samples[0].coord_space, CoordSpace)
            self.assertIs(restored, analyze_shader_file(shader, cache=cache))
            shader.write_text('float4 main() : SV_Target { return 1; }')
            self.assertFalse(analyze_shader_file(shader, cache=cache).samples)
            dest.write_text('[')
            self.assertEqual(read_prefetch(dest), {})

    @mock.patch.dict('os.environ', EFMI_USE_D3DCOMPILER='0')
    def test_cache_tracks_includes_labels_and_job_boundary(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'main.hlsl'
            include = path.with_name('body.hlsli')
            path.write_text('#include "body.hlsli"\n', encoding='utf8')
            include.write_text('float4 main() : SV_Target { return 1; }\n', encoding='utf8')
            cache = {}
            first = analyze_shader_file(path, cache=cache)
            self.assertIs(first, analyze_shader_file(path, cache=cache))
            self.assertIsNot(first, analyze_shader_file(path, cache={}))
            other = analyze_shader_file(path, filename='sub/main.hlsl', cache=cache)
            self.assertEqual(other.filename, 'sub/main.hlsl')
            include.write_text('float4 main() : SV_Target { return 0; }\n', encoding='utf8')
            self.assertIsNot(first, analyze_shader_file(path, cache=cache))

    def test_nested_branch_writes_survive_outer_else(self):
        result = analyze_dxbc_asm("""
        ps_5_0
        dcl_output o0.xyzw
        sample r0.xyzw, v0.xyxx, t100.xyzw, s0
        if_nz v0.x
            if_nz v0.y
                sample r0.xyzw, v0.xyxx, t101.xyzw, s0
            endif
        else
            sample r0.xyz, v0.xyxx, t102.xyzw, s0
        endif
        mov o0.xyzw, r0.xyzw
        ret
        """)
        self.assertEqual(result.outputs[0].alpha_slots, (100, 101))


class HlslPerLaneIsolationTests(unittest.TestCase):
    def test_rgb_lighting_does_not_pollute_alpha_uv_mask(self):
        hlsl = """
        Texture2D<float4> AlbedoTex : register(t0);
        Texture2D<float4> MaskTex : register(t100);
        SamplerState LinearSamp : register(s0);
        cbuffer Lighting : register(b0) {
            float3 lightDir;
            float3 viewPos;
        };

        float4 main(float2 uv : TEXCOORD0, float3 normal : NORMAL0) : SV_Target0
        {
            float3 n = normalize(normal);
            float ndotl = saturate(dot(n, lightDir));
            float3 albedo = AlbedoTex.Sample(LinearSamp, uv).xyz;
            float4 mask = MaskTex.Sample(LinearSamp, uv);
            float4 r;
            r.xyz = albedo * ndotl + viewPos;
            r.w = mask.a;
            return r;
        }
        """
        res = analyze_hlsl(hlsl, filename='isolated_lanes.hlsl')
        self.assertEqual(res.stage, ShaderStage.PS)
        self.assertEqual(len(res.outputs), 1)
        out = res.outputs[0]
        self.assertIn(AlphaOrigin.TEXTURE_UV, out.alpha_origins)
        self.assertEqual(out.alpha_slots, (100,))
        self.assertNotIn(AlphaOrigin.COMPUTED_VIEW_DEPTH, out.alpha_origins)
        self.assertNotIn(AlphaOrigin.COMPUTED_TIME, out.alpha_origins)
        self.assertTrue(out.depends_on_light)
        self.assertNotIn('light', out.alpha_sources)
        self.assertFalse(out.depends_on_screen)
        self.assertFalse(out.depends_on_depth)


class CoordSpaceClassificationTests(unittest.TestCase):
    def test_manual_uv_bilinear_load_with_get_dimensions_is_uv_not_screen(self):
        hlsl = """
        Texture2D<float4> Mask : register(t100);

        float4 main(float4 position : SV_Position, float2 uv : TEXCOORD0) : SV_Target0
        {
            uint w, h, levels;
            Mask.GetDimensions(0, w, h, levels);
            int2 coord = int2(uv * float2(w, h));
            float4 m = Mask.Load(int3(coord, 0));
            return m;
        }
        """
        res = analyze_hlsl(hlsl, filename='manual_bilinear.hlsl')
        self.assertTrue(res.uses_resinfo)
        self.assertTrue(res.samples)
        for sample in res.samples:
            self.assertEqual(sample.coord_space, CoordSpace.UV)
            self.assertNotEqual(sample.coord_space, CoordSpace.SCREEN)
        self.assertFalse(res.outputs[0].depends_on_screen)

    def test_sv_position_int3_load_is_screen(self):
        hlsl = """
        Texture2D<float4> SceneColor : register(t100);

        float4 main(float4 position : SV_Position) : SV_Target0
        {
            int3 p = int3(position.xy, 0);
            return SceneColor.Load(p);
        }
        """
        res = analyze_hlsl(hlsl, filename='svpos_load.hlsl')
        self.assertEqual(len(res.samples), 1)
        self.assertEqual(res.samples[0].coord_space, CoordSpace.SCREEN)
        self.assertTrue(res.outputs[0].depends_on_screen)

    def test_sv_position_scaled_by_inv_screen_sample_is_screen(self):
        hlsl = """
        Texture2D<float4> BgTex : register(t101);
        SamplerState Samp : register(s0);
        cbuffer ScreenCB : register(b0) {
            float2 inv_screen;
        };

        float4 main(float4 position : SV_Position) : SV_Target0
        {
            float2 screenUv = position.xy * inv_screen;
            return BgTex.Sample(Samp, screenUv);
        }
        """
        res = analyze_hlsl(hlsl, filename='svpos_sample.hlsl')
        self.assertEqual(len(res.samples), 1)
        self.assertEqual(res.samples[0].coord_space, CoordSpace.SCREEN)
        self.assertTrue(res.outputs[0].depends_on_screen)

    def test_clip_pos_divide_by_w_sample_is_screen(self):
        hlsl = """
        Texture2D<float4> RefractTex : register(t102);
        SamplerState Samp : register(s0);

        float4 main(float4 clipPos : TEXCOORD1) : SV_Target0
        {
            float2 ndc = clipPos.xy / clipPos.w;
            return RefractTex.Sample(Samp, ndc * 0.5 + 0.5);
        }
        """
        res = analyze_hlsl(hlsl, filename='clip_pos.hlsl')
        self.assertEqual(len(res.samples), 1)
        self.assertEqual(res.samples[0].coord_space, CoordSpace.SCREEN)
        self.assertTrue(res.outputs[0].depends_on_screen)

    def test_lut_detection_for_ndotl_scalar_lookup(self):
        hlsl = """
        Texture2D<float4> RampTex : register(t2);
        SamplerState RampSamp : register(s0);
        cbuffer LightCB : register(b0) {
            float3 lightDir;
        };

        float4 main(float3 normal : NORMAL0) : SV_Target0
        {
            float ndotl = dot(normalize(normal), lightDir) * 0.5 + 0.5;
            return RampTex.Sample(RampSamp, float2(ndotl, 0.5));
        }
        """
        res = analyze_hlsl(hlsl, filename='toon_lut.hlsl')
        self.assertEqual(len(res.samples), 1)
        self.assertEqual(res.samples[0].coord_space, CoordSpace.LUT)
        self.assertIn('light', res.samples[0].coord_sources)

    def test_mixed_detection_for_uv_plus_depth(self):
        hlsl = """
        Texture2D<float4> EffectTex : register(t100);
        Texture2D<float> DepthMap : register(t101);
        SamplerState Samp : register(s0);

        float4 main(float4 position : SV_Position, float2 uv : TEXCOORD0) : SV_Target0
        {
            float depthVal = DepthMap.Load(int3(position.xy, 0)).x;
            float2 mixedUv = uv + float2(depthVal, depthVal);
            return EffectTex.Sample(Samp, mixedUv);
        }
        """
        res = analyze_hlsl(hlsl, filename='mixed_uv_depth.hlsl')
        by_slot = {s.slot: s for s in res.samples}
        self.assertEqual(by_slot[101].coord_space, CoordSpace.SCREEN)
        self.assertEqual(by_slot[100].coord_space, CoordSpace.MIXED)


class ThresholdAndModeSplitTests(unittest.TestCase):
    def test_five_layer_stocking_dual_mode_hlsl(self):
        hlsl = """
        Texture2D<float4> StockingMask : register(t100);
        Texture1D<float4> IniParams : register(t120);
        SamplerState Samp : register(s0);

        float4 main(float2 uv : TEXCOORD0) : SV_Target0
        {
            float mask = StockingMask.Sample(Samp, uv).a;
            float clamped = mask >= 0.995 ? 1.0 : mask;
            if (IniParams[180].x == 0 && clamped < 1.0)
                discard;
            return float4(0.8, 0.8, 0.8, clamped);
        }
        """
        res = analyze_hlsl(hlsl, filename='stocking_dual_mode.hlsl')
        self.assertEqual(len(res.outputs), 1)
        out = res.outputs[0]
        self.assertTrue(out.is_binary_clamped)
        self.assertAlmostEqual(out.clamp_threshold, 0.995, places=4)
        self.assertIsNotNone(res.discard)
        self.assertTrue(res.discard.present)
        self.assertAlmostEqual(res.discard.threshold, 1.0, places=4)
        self.assertIsNotNone(res.discard.mode_gate_var)
        self.assertIn('180', res.discard.mode_gate_var)

    def test_clip_expression_extracts_exact_threshold(self):
        hlsl = """
        Texture2D<float4> CutoutTex : register(t100);
        SamplerState Samp : register(s0);

        float4 main(float2 uv : TEXCOORD0) : SV_Target0
        {
            float4 c = CutoutTex.Sample(Samp, uv);
            clip(c.a - 0.995);
            return c;
        }
        """
        res = analyze_hlsl(hlsl, filename='clip_cutout.hlsl')
        self.assertIsNotNone(res.discard)
        self.assertTrue(res.discard.present)
        self.assertAlmostEqual(res.discard.threshold, 0.995, places=4)

    def test_dxbc_asm_ge_movc_lt_discard_nz(self):
        asm = """
        ps_5_0
        dcl_sampler s0, mode_default
        dcl_resource_texture2d (float,float,float,float) t100
        dcl_input_ps linear v0.xy
        dcl_output o0.xyzw
        dcl_temps 2
        sample r0.xyzw, v0.xyxx, t100.xyzw, s0
        ge r1.x, r0.w, l(0.995000)
        movc r0.w, r1.x, l(1.000000), r0.w
        lt r1.y, r0.w, l(1.000000)
        discard_nz r1.y
        mov o0.xyzw, r0.xyzw
        ret
        """
        res = analyze_dxbc_asm(asm, filename='stocking_cutout.asm')
        self.assertEqual(res.stage, ShaderStage.PS)
        self.assertIsNotNone(res.discard)
        self.assertTrue(res.discard.present)
        self.assertAlmostEqual(res.discard.threshold, 1.0, places=4)
        self.assertEqual(res.discard.comparator, '<')
        out = res.outputs[0]
        self.assertTrue(out.is_binary_clamped)
        self.assertAlmostEqual(out.clamp_threshold, 0.995, places=4)


class RealEfmittlShaderTests(unittest.TestCase):
    def setUp(self):
        if not _EFMITTL_SHADERS.is_dir():
            self.skipTest(f'EFMITTL shaders directory missing: {_EFMITTL_SHADERS}')

    def test_alpha_hlsl_is_uv_with_resinfo(self):
        res = analyze_shader_file(_EFMITTL_SHADERS / 'alpha.hlsl')
        self.assertEqual(res.stage, ShaderStage.PS)
        self.assertTrue(res.uses_resinfo)
        self.assertTrue(res.samples)
        for sample in res.samples:
            self.assertEqual(sample.coord_space, CoordSpace.UV)
        self.assertIn(180, res.ini_params_reads)

    def test_composite_ps_bin_is_screen_and_depth_dependent(self):
        res = analyze_shader_file(_EFMITTL_SHADERS / 'composite.ps_5_0.8000.bin')
        self.assertEqual(res.stage, ShaderStage.PS)
        self.assertTrue(res.samples)
        for sample in res.samples:
            self.assertEqual(sample.coord_space, CoordSpace.SCREEN)
        self.assertTrue(res.outputs[0].depends_on_depth)
        self.assertTrue(res.outputs[0].depends_on_screen)

    def test_composite_vs_bin_is_full_screen(self):
        res = analyze_shader_file(_EFMITTL_SHADERS / 'composite.vs_5_0.8000.bin')
        self.assertEqual(res.stage, ShaderStage.VS)
        self.assertIsNotNone(res.vertex)
        self.assertTrue(res.vertex.writes_sv_position)
        self.assertEqual(res.vertex.position_source, 'full_screen')


class ShaderRegexAnalysisTests(unittest.TestCase):
    def test_static_material_input_patch_is_bakeable(self):
        ra = analyze_shader_regex(
            'ShaderRegexStaticTint',
            pattern_lines=[
                r'sample r0.xyzw, v1.xyxx, t0.xyzw, s0',
            ],
            replace_lines=[
                r'\1',
                'sample r1.xyzw, v1.xyxx, t100.xyzw, s0',
                'mul r0.xyz, r0.xyzx, r1.xyzx',
            ],
            decl_lines=[
                'dcl_resource_texture2d (float,float,float,float) t100',
            ],
        )
        self.assertEqual(ra.hook_stage, 'material_input')
        self.assertEqual(ra.added_slots, (100,))
        self.assertTrue(ra.is_static_bakeable)
        self.assertFalse(ra.modifies_lighting_or_blend)

    def test_view_dependent_ndotv_patch_is_not_static(self):
        ra = analyze_shader_regex(
            'ShaderRegexRimFresnel',
            pattern_lines=[
                'sample r0.xyzw, v1.xyxx, t0.xyzw, s0',
            ],
            replace_lines=[
                'dp3 r1.x, v2.xyzx, cb0[4].xyzx',  # camera/view dir
                'add r0.xyz, r0.xyzx, r1.xxxx',
            ],
            decl_lines=[
                'dcl_constantbuffer cb0[8], immediateIndexed',
                '// view_dir in cb0[4]',
            ],
        )
        self.assertTrue(ra.depends_on_view)
        self.assertFalse(ra.is_static_bakeable)
        self.assertTrue(ra.modifies_lighting_or_blend)

    def test_post_lighting_rewrite_is_classified_as_post_lighting(self):
        ra = analyze_shader_regex(
            'ShaderRegexTonemap',
            pattern_lines=[
                'mov o0.xyzw, r0.xyzw',
            ],
            replace_lines=[
                'mul r0.xyz, r0.xyzx, l(1.200000, 1.200000, 1.200000, 1.000000)',
                'mov o0.xyzw, r0.xyzw',
            ],
        )
        self.assertEqual(ra.hook_stage, 'post_lighting')
        self.assertTrue(ra.modifies_lighting_or_blend)
        self.assertFalse(ra.is_static_bakeable)


    def test_match_only_shader_regex_is_not_bakeable(self):
        ra = analyze_shader_regex(
            'ShaderRegexCrossIBClassifier',
            pattern_lines=[
                'sample r0.xyzw, v1.xyxx, t0.xyzw, s0',
            ],
            replace_lines=[],
            decl_lines=[],
        )
        self.assertEqual(ra.hook_stage, 'match_only')
        self.assertFalse(ra.is_static_bakeable)


class JsonSerializationAndPurePythonFrontendTests(unittest.TestCase):
    def test_analyze_hlsl_runs_pure_python_and_serializes(self):
        hlsl = """
        Texture2D<float4> BaseTex : register(t0);
        SamplerState Samp : register(s0);
        float4 main(float2 uv : TEXCOORD0) : SV_Target0
        {
            return BaseTex.Sample(Samp, uv);
        }
        """
        res = analyze_hlsl(hlsl, filename='simple.hlsl')
        payload = to_json_dict(res)
        self.assertEqual(payload['stage'], 'ps')
        self.assertEqual(payload['samples'][0]['coord_space'], 'uv')
        self.assertEqual(payload['outputs'][0]['alpha_origins'], ['texture_uv'])

    def test_optional_d3dcompiler_graceful_fallback(self):
        hlsl = """
        Texture2D<float4> BaseTex : register(t0);
        SamplerState Samp : register(s0);
        float4 main(float2 uv : TEXCOORD0) : SV_Target0
        {
            return BaseTex.Sample(Samp, uv);
        }
        """
        res = analyze_hlsl(hlsl, filename='fallback.hlsl', use_d3dcompiler=True)
        self.assertEqual(res.stage, ShaderStage.PS)
        self.assertEqual(res.samples[0].coord_space, CoordSpace.UV)

    def test_nested_mode_gate_and_cbuffer_member_taints(self):
        nested_ps = """
        cbuffer PerFrame : register(b0) { float mode_flag; float3 viewPos; };
        Texture2D<float4> FXMap : register(t61);
        SamplerState Samp : register(s0);
        float4 main(float2 uv : TEXCOORD0, float3 nrm : NORMAL) : SV_Target0
        {
            float m = FXMap.Sample(Samp, uv).a;
            float clamped = m >= 0.995 ? 1.0 : m;
            if (mode_flag < 0.5) {
                if (clamped < 1.0) discard;
            }
            float ndotv = dot(nrm, viewPos);
            return float4(ndotv, ndotv, ndotv, clamped);
        }
        """
        res = analyze_hlsl(nested_ps, filename='nested.hlsl')
        self.assertIsNotNone(res.discard)
        self.assertIsNotNone(res.discard.mode_gate_var)
        self.assertTrue(res.outputs[0].depends_on_view)
        self.assertTrue(res.outputs[0].is_binary_clamped)

        lut_ps = """
        cbuffer LightCB : register(b0) { float3 lightDir; };
        Texture2D<float4> RampTex : register(t2);
        SamplerState Samp : register(s0);
        float4 main(float3 nrm : NORMAL) : SV_Target0
        {
            float ndotl = dot(nrm, lightDir);
            return RampTex.Sample(Samp, float2(ndotl, 0.5));
        }
        """
        lut_res = analyze_hlsl(lut_ps, filename='lut.hlsl')
        self.assertEqual(lut_res.samples[0].coord_space, CoordSpace.LUT)
        self.assertTrue(lut_res.outputs[0].depends_on_light)

        time_vs = """
        cbuffer FrameCB : register(b0) { float g_time; };
        float4 main(float3 pos : POSITION) : SV_Position
        {
            float3 p = pos + float3(0, sin(g_time), 0);
            return float4(p, 1.0);
        }
        """
        vs_res = analyze_hlsl(time_vs, filename='wave_vs.hlsl')
        self.assertIsNotNone(vs_res.vertex)
        self.assertTrue(vs_res.vertex.depends_on_time)
        self.assertFalse(vs_res.vertex.is_static_displacement)


class D3D11WorkerAndProbeTests(unittest.TestCase):
    def test_analyze_alpha_ramp_binary_0995_discard(self):
        row = np.full((256, 4), -1.0, dtype=np.float32)
        for i in range(256):
            t = i / 255.0
            if t >= 0.995:
                row[i] = (1.0, 1.0, 1.0, 1.0)
        threshold, is_continuous = _d3d11_eval_worker.analyze_alpha_ramp_readback(row.tobytes(), 256)
        self.assertIsNotNone(threshold)
        self.assertAlmostEqual(threshold, 0.995, delta=0.004)
        self.assertFalse(is_continuous)

    def test_analyze_alpha_ramp_continuous_gradient(self):
        t = np.linspace(0.0, 1.0, 256, dtype=np.float32)
        row = np.stack([np.ones_like(t), np.ones_like(t), np.ones_like(t), t], axis=-1)
        threshold, is_continuous = _d3d11_eval_worker.analyze_alpha_ramp_readback(row.tobytes(), 256)
        self.assertIsNone(threshold)
        self.assertTrue(is_continuous)

    def test_classify_coord_space_from_frames(self):
        w, h = 8, 8
        const_frame = np.full((h, w, 4), 0.25, dtype=np.float32)
        ys, xs = np.meshgrid(np.linspace(0.0, 1.0, h), np.linspace(0.0, 1.0, w), indexing='ij')
        linear_frame = np.stack([xs, ys, np.zeros_like(xs), np.ones_like(xs)], axis=-1).astype(np.float32)

        self.assertEqual(
            _d3d11_eval_worker.classify_coord_space_from_frames(const_frame.tobytes(), linear_frame.tobytes(), w, h),
            'uv',
        )
        self.assertEqual(
            _d3d11_eval_worker.classify_coord_space_from_frames(linear_frame.tobytes(), linear_frame.tobytes(), w, h),
            'screen',
        )
        self.assertEqual(
            _d3d11_eval_worker.classify_coord_space_from_frames(const_frame.tobytes(), const_frame.tobytes(), w, h),
            'constant',
        )

    def test_evaluate_and_probe_graceful_fallback_when_unavailable(self):
        with (
            mock.patch.object(shader_probe.platform_compat, 'NATIVE_WINDOWS', False),
            mock.patch.object(shader_probe.platform_compat, 'find_wine', return_value=None),
        ):
            self.assertFalse(shader_probe.d3d11_offscreen_available())
            eval_res = shader_probe.evaluate_uv_shader_d3d11(
                'float4 main(float2 uv : TEXCOORD0) : SV_Target0 { return float4(uv, 0, 1); }',
                width=4,
                height=4,
            )
            self.assertIsNone(eval_res.rgba)
            self.assertEqual(eval_res.driver_type, 'none')
            self.assertEqual(eval_res.backend, 'unavailable')
            self.assertTrue(eval_res.error)

            probe_res = shader_probe.probe_shader_d3d11(
                'float4 main(float2 uv : TEXCOORD0) : SV_Target0 { return float4(uv, 0, 1); }',
                mask_slot=100,
            )
            self.assertIsNone(probe_res.coord_space)
            self.assertIsNone(probe_res.discard_threshold)
            self.assertIsNone(probe_res.alpha_is_continuous)
            self.assertEqual(probe_res.driver_type, 'none')
            self.assertEqual(probe_res.backend, 'unavailable')

    def test_evaluate_uv_shader_round_trip_and_cache_hit(self):
        expected = np.linspace(0.0, 1.0, 4 * 2 * 4, dtype=np.float32).reshape((2, 4, 4))
        src = 'float4 main(float2 uv : TEXCOORD0) : SV_Target0 { return float4(uv, 0, 1); }'

        def _fake_worker(job, *, tmp_dir, result_path, timeout_seconds):
            self.assertEqual(job['mode'], 'bake_uv_ps')
            self.assertEqual(job['width'], 4)
            self.assertEqual(job['height'], 2)
            self.assertEqual(job['ini_params']['180'], [1.0, 0.0, 0.0, 0.0])
            self.assertEqual(len(job['textures']), 1)
            self.assertEqual(job['textures'][0]['slot'], 100)
            Path(job['output_raw_path']).write_bytes(expected.tobytes())
            payload = {'ok': True, 'driver_type': 'hardware'}
            result_path.write_text(json.dumps(payload), encoding='utf-8')
            return payload, 'd3d11_wine', ''

        with tempfile.TemporaryDirectory() as cache_dir:
            cdir = Path(cache_dir)
            tex = np.full((2, 2, 3), 0.5, dtype=np.float32)
            with mock.patch.object(shader_probe, '_invoke_d3d11_worker', side_effect=_fake_worker) as m_invoke:
                res1 = shader_probe.evaluate_uv_shader_d3d11(
                    src,
                    width=4,
                    height=2,
                    textures={100: tex},
                    ini_params={180: (1.0, 0.0, 0.0, 0.0)},
                    cache_dir=cdir,
                )
                self.assertEqual(m_invoke.call_count, 1)
                self.assertFalse(res1.cached)
                self.assertEqual(res1.driver_type, 'hardware')
                self.assertEqual(res1.backend, 'd3d11_wine')
                self.assertIsNotNone(res1.rgba)
                np.testing.assert_allclose(res1.rgba, expected)

                res2 = shader_probe.evaluate_uv_shader_d3d11(
                    src,
                    width=4,
                    height=2,
                    textures={100: tex},
                    ini_params={180: (1.0, 0.0, 0.0, 0.0)},
                    cache_dir=cdir,
                )
                self.assertEqual(m_invoke.call_count, 1)
                self.assertTrue(res2.cached)
                self.assertEqual(res2.backend, 'cache')
                np.testing.assert_allclose(res2.rgba, expected)

    def test_probe_shader_round_trip_and_cache_hit(self):
        dxbc = b'DXBC' + b'\x00' * 16

        def _fake_worker(job, *, tmp_dir, result_path, timeout_seconds):
            self.assertEqual(job['mode'], 'probe_uv_and_alpha')
            self.assertEqual(job['mask_slot'], 100)
            self.assertIn('shader_dxbc_path', job)
            payload = {
                'ok': True,
                'driver_type': 'warp',
                'coord_space': 'uv',
                'discard_threshold': 0.9941,
                'alpha_is_continuous': False,
            }
            result_path.write_text(json.dumps(payload), encoding='utf-8')
            return payload, 'd3d11_native', ''

        with tempfile.TemporaryDirectory() as cache_dir:
            cdir = Path(cache_dir)
            with mock.patch.object(shader_probe, '_invoke_d3d11_worker', side_effect=_fake_worker) as m_invoke:
                res1 = shader_probe.probe_shader_d3d11(dxbc, mask_slot=100, cache_dir=cdir)
                self.assertEqual(m_invoke.call_count, 1)
                self.assertFalse(res1.cached)
                self.assertEqual(res1.coord_space, 'uv')
                self.assertAlmostEqual(res1.discard_threshold, 0.9941, places=4)
                self.assertFalse(res1.alpha_is_continuous)
                self.assertEqual(res1.driver_type, 'warp')
                self.assertEqual(res1.backend, 'd3d11_native')

                res2 = shader_probe.probe_shader_d3d11(dxbc, mask_slot=100, cache_dir=cdir)
                self.assertEqual(m_invoke.call_count, 1)
                self.assertTrue(res2.cached)
                self.assertEqual(res2.backend, 'cache')
                self.assertEqual(res2.coord_space, 'uv')
                self.assertAlmostEqual(res2.discard_threshold, 0.9941, places=4)
                self.assertFalse(res2.alpha_is_continuous)


    def test_draw_2d_panel_extracts_ini_params_row_87(self):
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
        res = analyze_hlsl(hlsl, filename='draw_2d.hlsl')
        self.assertIn(87, res.ini_params_reads)
        self.assertIsNotNone(res.vertex)
        self.assertEqual(res.vertex.position_source, 'full_screen')


if __name__ == '__main__':
    unittest.main()
