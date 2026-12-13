"""Tests for the static HLSL classifier (roadmap 3.3 item 2).

Self-contained: every shader is a minimal text fragment and every mod tree is
written into a temporary directory, so the corpus under ``/tmp`` is not needed.
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from tests import _bootstrap  # noqa: F401

from studio.pipeline.efmi.shader_classify import (
    CATEGORIES,
    DOWNGRADE_TEXT,
    PRIVATE_SLOT_MIN,
    analyze_hlsl,
    classify_hlsl,
    classify_mod,
    strip_comments,
)

CHARACTER_PS = """
Texture2D<float4> t1 : register(t1);
SamplerState s1_s : register(s1);
void main(float4 v0 : SV_Position0, float4 v1 : TEXCOORD0, out float4 o0 : SV_Target0) {
  o0 = t1.Sample(s1_s, v1.xy);
}
"""


def _write(root: Path, rel: str, text: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')
    return path


class StripCommentsTests(unittest.TestCase):
    def test_line_and_block_comments_are_blanked(self):
        self.assertEqual(strip_comments('a // SV_Position\nb /* SV_Target0\nc */ d'), 'a \nb \n d')

    def test_block_comment_newlines_are_preserved(self):
        self.assertEqual(strip_comments('a\n/* x\ny */b').count('\n'), 2)


class AnalyzeTests(unittest.TestCase):
    def test_stage_and_register_slots(self):
        facts = analyze_hlsl(CHARACTER_PS, filename='char.hlsl')
        self.assertEqual(facts.stage, 'ps')
        self.assertEqual(facts.stages, ['ps'])
        self.assertEqual(facts.texture_slots, [1])
        self.assertEqual(facts.private_slots, [])
        self.assertEqual(facts.render_targets, 1)
        self.assertFalse(facts.writes_sv_position)
        self.assertEqual(facts.position_source, 'none')

    def test_private_slots_start_at_100(self):
        self.assertEqual(PRIVATE_SLOT_MIN, 100)
        facts = analyze_hlsl(
            'Texture2D<float4> a : register(t61);\n'
            'Texture2D<float4> b : register(t105);\n'
            'Texture2D<float4> c : register(t120);\n'
            'Texture1D<float4> IniParams : register(t120);\n'
        )
        self.assertEqual(sorted(set(facts.texture_slots)), [61])
        self.assertEqual(sorted(set(facts.private_slots)), [105, 120])

    def test_uav_register_and_write(self):
        facts = analyze_hlsl(
            'RWStructuredBuffer<Vertex> rw : register(u5);\n'
            'StructuredBuffer<Vertex> src : register(t51);\n'
            'void main(uint3 tid : SV_DispatchThreadID) { rw[tid.x] = src[tid.x]; }\n'
        )
        self.assertEqual(facts.stage, 'cs')
        self.assertEqual(facts.uav_registers, ['u5'])
        self.assertTrue(facts.uav_writes)

    def test_uav_declaration_without_write_is_not_a_write(self):
        facts = analyze_hlsl('RWBuffer<uint4> out_buf : register(u0);\nuint k = other[3] = 0;')
        self.assertEqual(facts.uav_registers, ['u0'])
        self.assertFalse(facts.uav_writes)

    def test_multiple_render_targets(self):
        facts = analyze_hlsl(
            'void main(float4 v : SV_Position0, out float4 o0 : SV_Target0,\n'
            '  out float4 o1 : SV_Target1, out float4 o2 : SV_Target2) { o0 = o1 = o2 = 0; }\n'
        )
        self.assertEqual(facts.render_targets, 3)


class VertexPositionTests(unittest.TestCase):
    def test_sv_position_in_comment_is_ignored(self):
        facts = analyze_hlsl('// writes SV_Position from POSITION0\n' + CHARACTER_PS)
        self.assertFalse(facts.writes_sv_position)
        self.assertEqual(facts.position_source, 'none')
        self.assertEqual(facts.stage, 'ps')

    def test_full_screen_quad_is_not_a_model_vertex_edit(self):
        facts = analyze_hlsl(
            'float4 main(uint id : SV_VertexID) : SV_Position {\n'
            '  float2 uv = float2((id << 1) & 2, id & 2);\n'
            '  return float4(uv * float2(2, -2) + float2(-1, 1), 0, 1);\n}\n'
        )
        self.assertTrue(facts.writes_sv_position)
        self.assertEqual(facts.position_source, 'full_screen')

    def test_vertex_id_panel_quad_is_full_screen(self):
        facts = analyze_hlsl(
            'struct V { float4 pos : SV_Position0; float2 uv : TEXCOORD0; };\n'
            'void main(out V o, uint vertex : SV_VertexID) {\n'
            '  switch (vertex) { case 0: o.pos.xy = float2(0, 0); break; }\n'
            '  o.pos.zw = float2(0, 1);\n}\n'
        )
        self.assertEqual(facts.position_source, 'full_screen')

    def test_position_input_is_a_model_vertex_edit(self):
        facts = analyze_hlsl(
            'void main(float3 v0 : POSITION0, out float4 o0 : SV_Position0) {\n'
            '  o0 = float4(v0 * 2.0, 1);\n}\n'
        )
        self.assertEqual(facts.position_source, 'model')
        self.assertEqual(facts.stage, 'vs')

    def test_pixel_stage_sv_position_is_an_input_not_a_write(self):
        # A pixel shader reading its SV_Position input does not move vertices.
        facts = analyze_hlsl(
            'Texture2D<float4> c : register(t0);\n'
            'float4 main(float4 pos : SV_Position) : SV_Target0 { return c.Load(int3(pos.xy, 0)); }\n'
        )
        self.assertFalse(facts.writes_sv_position)
        self.assertEqual(facts.position_source, 'none')


class CategoryTests(unittest.TestCase):
    def test_every_category_has_downgrade_text(self):
        self.assertEqual(set(DOWNGRADE_TEXT), set(CATEGORIES))
        self.assertTrue(all(DOWNGRADE_TEXT[c] for c in CATEGORIES))

    def test_static_texture_character_shader(self):
        result = classify_hlsl(CHARACTER_PS)
        self.assertEqual(result.category, 'static_texture')
        self.assertEqual(result.downgrade, DOWNGRADE_TEXT['static_texture'])
        self.assertEqual(result.filename, None)

    def test_vertex_deform_compute(self):
        result = classify_hlsl(
            'RWBuffer<float3> gPos : register(u0);\n'
            'void main(uint3 tid : SV_DispatchThreadID) { gPos[tid.x] = float3(0, 0, 0); }\n'
        )
        self.assertEqual(result.category, 'vertex_deform_compute')
        self.assertTrue(result.uav_writes)

    def test_time_param_anim(self):
        result = classify_hlsl(
            'Texture1D<float4> IniParams : register(t120);\n'
            'float4 main(float4 pos : SV_Position) : SV_Target0 {\n'
            '  float time = IniParams[100].x;\n'
            '  return float4(sin(time), 0, 0, 1);\n}\n'
        )
        self.assertEqual(result.category, 'time_param_anim')
        self.assertEqual(result.time_indices, [100])
        self.assertEqual(result.ini_params_reads, [100])

    def test_ini_params_row_read_without_time_is_not_time_anim(self):
        result = classify_hlsl(
            'Texture1D<float4> IniParams : register(t120);\n'
            'Texture2D<float4> m : register(t105);\n'
            'float4 main(float4 v : SV_Position0, float2 uv : TEXCOORD0) : SV_Target0 {\n'
            '  return m.Load(int3(uv * 64, 0)) * IniParams[30].x;\n}\n'
        )
        self.assertEqual(result.ini_params_reads, [30])
        self.assertEqual(result.time_indices, [])
        self.assertEqual(result.category, 'stylized_shading')

    def test_uv_anim(self):
        result = classify_hlsl(
            'Texture2D<float4> t1 : register(t1);\n'
            'SamplerState s1_s : register(s1);\n'
            'float4 main(float4 v : SV_Position0, float2 uv : TEXCOORD0) : SV_Target0 {\n'
            '  uv.xy = uv.xy + float2(sin(uv.x * 6.28), 0);\n'
            '  return t1.Sample(s1_s, uv);\n}\n'
        )
        self.assertEqual(result.category, 'uv_anim')
        self.assertTrue(result.uv_scroll)

    def test_stylized_shading_reads_private_slot(self):
        result = classify_hlsl(
            'Texture2D<float4> mask : register(t116);\n'
            'float4 main(float4 pos : SV_Position0, float2 uv : TEXCOORD0) : SV_Target0 {\n'
            '  return mask.Load(int3(uv * 100, 0));\n}\n'
        )
        self.assertEqual(result.category, 'stylized_shading')
        self.assertEqual(result.private_slots, [116])

    def test_screen_space_postprocess(self):
        result = classify_hlsl(
            'Texture2D<float4> scene : register(t0);\n'
            'float4 main(float4 pos : SV_Position) : SV_Target0 {\n'
            '  return scene.Load(int3(int2(pos.xy), 0)) * 0.5;\n}\n'
        )
        self.assertEqual(result.category, 'screen_space_postprocess')
        self.assertTrue(result.screen_addressed)

    def test_ui_panel(self):
        result = classify_hlsl(
            'Texture1D<float4> IniParams : register(t120);\n'
            'Texture2D<float4> tex : register(t100);\n'
            'struct V { float4 pos : SV_Position0; float2 uv : TEXCOORD0; };\n'
            'void main(out V o, uint vertex : SV_VertexID) {\n'
            '  o.pos = float4(IniParams[87].zw, 0, 1);\n}\n'
            'void main(V i, out float4 c : SV_Target0) { c = tex.Load(int3(i.uv, 0)); }\n'
        )
        self.assertEqual(result.category, 'ui_panel')
        self.assertEqual(result.stage, 'multi')

    def test_overlay_additive_needs_ini(self):
        overlay = (
            'Texture1D<float4> IniParams : register(t120);\n'
            'float4 main(float4 pos : SV_Position0, float2 uv : TEXCOORD0) : SV_Target0 {\n'
            '  return float4(uv, 0, 1);\n}\n'
        )
        text_only = classify_hlsl(overlay)
        self.assertNotEqual(text_only.category, 'overlay_additive')

    def test_unknown_for_text_without_shader_structure(self):
        result = classify_hlsl('float4x4 worldviewproj : register(c0);\n')
        self.assertEqual(result.category, 'unknown')
        self.assertEqual(result.stage, 'unknown')

    def test_clip_only_mask_is_static_texture(self):
        result = classify_hlsl(
            'Texture2D<float4> alpha : register(t115);\n'
            'void main(float2 uv : TEXCOORD0) { clip(alpha.Load(int3(uv * 10, 0)).a - 0.5); }\n'
        )
        self.assertEqual(result.category, 'static_texture')
        self.assertEqual(result.stage, 'ps')
        self.assertEqual(result.render_targets, 0)

    def test_filename_is_kept(self):
        result = classify_hlsl(CHARACTER_PS, filename='a/b.hlsl')
        self.assertEqual(result.filename, 'a/b.hlsl')


class ClassifyModTests(unittest.TestCase):
    def _mod(self, td: str) -> Path:
        root = Path(td)
        _write(root, 'res/overlay.hlsl',
               'Texture1D<float4> IniParams : register(t120);\n'
               'float4 main(float4 pos : SV_Position0) : SV_Target0 {\n'
               '  float t = IniParams[100].x; return sin(t);\n}\n')
        _write(root, 'res/char.hlsl', CHARACTER_PS)
        _write(root, 'mod.ini', '\n'.join([
            '[Constants]', 'global $speed = 1', '',
            '[CustomShader_Overlay]', 'ps = res/overlay.hlsl', 'blend = ADD SRC_ALPHA ONE',
            'x100 = time', 'drawindexed = 10, 20, 0', '',
            '[CommandListOne]', 'ps = res/char.hlsl', 'drawindexed = 1, 2, 0', '',
            '[CommandListTwo]', 'ps = res/char.hlsl', 'drawindexed = 3, 4, 0', '',
        ]))
        return root

    def test_overlay_additive_and_time_binding(self):
        with tempfile.TemporaryDirectory() as td:
            report = classify_mod(self._mod(td))
        overlay = next(f for f in report['files'] if f['filename'].endswith('overlay.hlsl'))
        self.assertEqual(overlay['category'], 'overlay_additive')
        self.assertTrue(overlay['ini_additive'])
        self.assertEqual(overlay['time_indices'], [100])
        self.assertEqual(overlay['ini_custom_shader'], True)
        self.assertEqual(overlay['ini_sections'], ['mod.ini:CustomShader_Overlay'])
        self.assertEqual(overlay['ini_stages'], ['ps'])

    def test_time_row_bound_in_another_section_still_counts(self):
        # IniParams rows are per-frame global state: ``yN = time`` lives in
        # [Present] while the CustomShader section that reads row N sets nothing.
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write(root, 'res/p.hlsl',
                   'Texture1D<float4> t120 : register(t120);\n'
                   'Texture2D<float4> m : register(t111);\n'
                   'float4 main(float4 v : SV_Position0, float2 uv : TEXCOORD0) : SV_Target0 {\n'
                   '  float t = t120.Load(int2(247, 0)).y;\n'
                   '  return m.Load(int3(uv * 8, 0)) * sin(t);\n}\n')
            _write(root, 'mod.ini', '\n'.join([
                '[Present]', 'y247 = time', '',
                '[CustomShaderP]', 'ps = res/p.hlsl', 'drawindexed = 1, 2, 0', '',
            ]))
            report = classify_mod(root)
        shader = report['files'][0]
        self.assertEqual(shader['ini_params_reads'], [247])
        self.assertEqual(shader['time_indices'], [247])
        self.assertEqual(shader['ini_time_rows'], [247])
        self.assertEqual(shader['category'], 'time_param_anim')

    def test_time_row_not_read_by_shader_is_not_reported(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write(root, 'res/p.hlsl', CHARACTER_PS)
            _write(root, 'mod.ini', '[Present]\nx90 = time\n[CustomShaderP]\nps = res/p.hlsl\n')
            report = classify_mod(root)
        self.assertEqual(report['files'][0]['ini_time_rows'], [90])
        self.assertEqual(report['files'][0]['time_indices'], [])
        self.assertNotEqual(report['files'][0]['category'], 'time_param_anim')

    def test_multi_pass_is_counted_per_referencing_section(self):
        with tempfile.TemporaryDirectory() as td:
            report = classify_mod(self._mod(td))
        char = next(f for f in report['files'] if f['filename'].endswith('char.hlsl'))
        self.assertEqual(char['reference_count'], 2)
        self.assertTrue(char['multi_pass'])
        self.assertFalse(char['ini_additive'])
        self.assertEqual(char['category'], 'static_texture')

    def test_summary_counts(self):
        with tempfile.TemporaryDirectory() as td:
            report = classify_mod(self._mod(td))
        self.assertEqual(report['summary']['file_count'], 2)
        self.assertEqual(report['summary']['referenced_count'], 2)
        self.assertEqual(report['summary']['multi_pass_count'], 1)
        counts = report['summary']['category_counts']
        self.assertEqual(set(counts), set(CATEGORIES))
        self.assertEqual(counts['overlay_additive'], 1)
        self.assertEqual(counts['static_texture'], 1)
        self.assertEqual(sum(counts.values()), 2)

    def test_unreferenced_shader_is_still_listed(self):
        with tempfile.TemporaryDirectory() as td:
            root = self._mod(td)
            _write(root, 'res/orphan.hlsl', 'float4 main(float4 p : SV_Position) : SV_Target0 { return 1; }\n')
            report = classify_mod(root)
        orphan = next(f for f in report['files'] if f['filename'].endswith('orphan.hlsl'))
        self.assertFalse(orphan['referenced'])
        self.assertEqual(orphan['reference_count'], 0)
        self.assertEqual(orphan['ini_sections'], [])

    def test_shader_bound_to_null_is_not_a_reference(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write(root, 'res/char.hlsl', CHARACTER_PS)
            _write(root, 'mod.ini', '[CustomShader_X]\nps = null\nvs = res/char.hlsl\n')
            report = classify_mod(root)
        char = report['files'][0]
        self.assertEqual(char['ini_stages'], ['vs'])

    def test_report_is_json_serialisable(self):
        with tempfile.TemporaryDirectory() as td:
            report = classify_mod(self._mod(td))
        json.dumps(report)


if __name__ == '__main__':
    unittest.main()
