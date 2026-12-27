"""Screen placement and texture cropping are separate, shader-defined mappings."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from studio.pipeline.efmi.ui_canvas_shader import shader_draw

_HEADER = '''
Texture1D<float4> IniParams : register(t120);
#define SIZE IniParams[87].xy
#define OFFSET IniParams[87].zw
struct Out { float4 pos : SV_Position0; float2 uv : TEXCOORD1; };
'''
_SWITCH = '''
#ifdef VERTEX_SHADER
void main(out Out o, uint i : SV_VertexID) {
    float2 delta, origin;
    origin.x = OFFSET.x * 2 - 1;
    origin.y = (1 - OFFSET.y) * 2 - 1;
    delta.xy = float2((2 * SIZE.x), (2 * (-SIZE.y)));
    switch(i) {
        case 0: o.pos.xy=float2(delta.x+origin.x,delta.y+origin.y); o.uv=float2(1,0); break;
        case 1: o.pos.xy=float2(delta.x+origin.x,0+origin.y); o.uv=float2(1,1); break;
        case 2: o.pos.xy=float2(origin.x,delta.y+origin.y); o.uv=float2(0,0); break;
        case 3: o.pos.xy=float2(origin.x,origin.y); o.uv=float2(0,1); break;
        default: o.pos.xy=0; o.uv=0; break;
    }
    o.pos.zw = float2(0,1);
}
#endif
'''
_IMAGE = '''
#ifdef PIXEL_SHADER
Texture2D<float4> art : register(t100);
void main(Out input, out float4 result : SV_Target0) {
    float2 dims;
    art.GetDimensions(dims.x, dims.y);
    input.uv.y = 1.0 - input.uv.y;
    result = art.Load(int3(input.uv.xy * dims.xy, 0));
}
#endif
'''
_ATLAS = '''
#define CELL IniParams[89]
#define LEFT IniParams[88].z
#define RIGHT IniParams[88].w
#ifdef VERTEX_SHADER
void main(out Out output, uint vertex : SV_VertexID) {
    float2 uv = float2(vertex == 0 || vertex == 1, vertex == 0 || vertex == 2);
    output.pos = float4((OFFSET.x+uv.x*SIZE.x)*2-1,1-(OFFSET.y+(1-uv.y)*SIZE.y)*2,0,1);
    output.uv = float2(uv.x, 1-uv.y);
}
#endif
#ifdef PIXEL_SHADER
Texture2D<float4> page : register(t100);
float4 main(Out input) : SV_Target0 {
    float screen_x = OFFSET.x + input.uv.x * SIZE.x;
    if (screen_x < LEFT || screen_x > RIGHT) discard;
    uint width, height;
    page.GetDimensions(width, height);
    float2 uv = CELL.xy + saturate(input.uv) * CELL.zw;
    float2 position = uv * float2(width, height) - 0.5;
    return page.Load(int3(floor(position), 0));
}
#endif
'''
_ENV = dict(x87=0.5, y87=0.1, z87=0.125, w87=0.2)
_RECT = (0.125, 0.2, 0.5, 0.1)


class CanvasShaderTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)

    def shader(self, body: str, name: str = 'a.hlsl') -> Path:
        path = self.root / name
        path.write_text(_HEADER + body, encoding='utf-8-sig')
        return path

    def test_screen_origin_is_not_uv_and_cached_program_uses_current_registers(self):
        path = self.shader(_SWITCH + _IMAGE)
        registers = dict(_ENV, x89=1, y89=2, z89=3, w89=4)
        self.assertEqual(shader_draw(path, path, registers), ('image', _RECT, None))
        registers.update(z87=-0.05, w87=0.4)
        self.assertEqual(shader_draw(path, path, registers),
                         ('image', (-0.05, 0.4, 0.5, 0.1), None))

    def test_procedural_slider_overrides_image_stage_even_with_stale_texture(self):
        vs = self.shader(_SWITCH + _IMAGE)
        ps = self.shader('''
            float4 main(float2 uv : TEXCOORD0) : SV_Target {
                float2 p = uv * float2(320, 48);
                float center = 12 + 296 * saturate(IniParams[88].z);
                float knob = saturate(9.5 - length(p - float2(center, 24)));
                float rail = saturate(3.5 - length(p - float2(clamp(p.x, 12, 308), 24)));
                return float4(1, 1, 1, max(rail, knob));
            }
        ''', 'b.hlsl')
        self.assertEqual(shader_draw(vs, ps, dict(_ENV, z88=0.4)), ('slider', _RECT, None))
        self.assertIsNone(shader_draw(ps, vs, _ENV))

    def test_procedural_widgets_share_top_left_vertex_transform(self):
        vertex = '''
            #define HUE IniParams[88].x
            #define COLOR IniParams[88]
            #ifdef VERTEX_SHADER
            void main(uint vertex : SV_VertexID, out Out output) {
                float2 base = float2(2.0 * SIZE.x, -2.0 * SIZE.y);
                float2 offset = float2(OFFSET.x * 2.0 - 1.0, (1.0 - OFFSET.y) * 2.0 - 1.0);
                if (vertex==0) { output.pos.xy=float2(base.x+offset.x,base.y+offset.y);
                                 output.uv=float2(1,1); }
                else if (vertex==1) { output.pos.xy=float2(base.x+offset.x,offset.y);
                                      output.uv=float2(1,0); }
                else if (vertex==2) { output.pos.xy=float2(offset.x,base.y+offset.y);
                                      output.uv=float2(0,1); }
                else { output.pos.xy=float2(offset.x,offset.y); output.uv=float2(0,0); }
                output.pos.zw=float2(0,1);
            }
            #endif
            #ifdef PIXEL_SHADER
            float4 main(Out input):SV_Target0 {
        '''
        for kind, pixel in (
            ('color_picker', 'float3 rgb=lerp(float3(1,1,1),HueToRGB(HUE),input.uv.x)'
                             '*(1-input.uv.y); return float4(rgb,1);'),
            ('color_hue', 'return float4(HueToRGB(input.uv.x), 1);'),
            ('shape', 'float coverage=1-smoothstep(0.96,1.0,length(input.uv*2-1));'
                      'return float4(COLOR.rgb, COLOR.a*coverage);'),
        ):
            with self.subTest(kind=kind):
                path = self.shader(vertex + pixel + '}\n#endif', kind + '.hlsl')
                self.assertEqual(shader_draw(path, path, _ENV), (kind, _RECT, None))

    def test_atlas_uses_xywh_and_screen_clip_crops_the_same_uv_fraction(self):
        path = self.shader(_ATLAS)
        env = dict(_ENV, x89=0.25, y89=0.5, z89=0.5, w89=0.25)
        self.assertEqual(shader_draw(path, path, env), ('image', _RECT, (0.25, 0.5, 0.5, 0.25)))
        env.update(z88=0.25, w88=0.5)
        self.assertEqual(shader_draw(path, path, env),
                         ('image', (0.25, 0.2, 0.25, 0.1), (0.375, 0.5, 0.25, 0.25)))
        env.update(z88=0.75, w88=1)
        self.assertIsNone(shader_draw(path, path, env))

    def test_watch_clip_is_screen_endpoints_not_texel_coordinates(self):
        ps = '''
            #ifdef PIXEL_SHADER
            #define SCREEN_SIZE IniParams[90].xy
            #define CLIP_RECT IniParams[89]
            Texture2D<float4> tex : register(t100);
            float4 SampleFiltered(float2 uv, uint2 dims, uint mips) {
                return tex.Load(int3(uv * dims, 0));
            }
            float4 main(Out input): SV_Target0 {
                uint width, height, mipCount;
                tex.GetDimensions(0,width,height,mipCount);
                if (SCREEN_SIZE.x > 0 && SCREEN_SIZE.y > 0) {
                    float2 screenPosition = input.pos.xy / SCREEN_SIZE;
                    if (screenPosition.x < CLIP_RECT.x || screenPosition.x > CLIP_RECT.z ||
                        screenPosition.y < CLIP_RECT.y || screenPosition.y > CLIP_RECT.w) {
                        discard;
                    }
                }
                input.uv.y = 1 - input.uv.y;
                return SampleFiltered(input.uv, uint2(width,height), mipCount);
            }
            #endif
        '''
        path = self.shader(_SWITCH + ps)
        env = dict(_ENV, y87=0.5, w87=0.25, x89=0, y89=0.5, z89=1, w89=1)
        self.assertEqual(shader_draw(path, path, env), ('image', (0.125, 0.25, 0.5, 0.5), None))
        env.update(x90=1920, y90=1080)
        self.assertEqual(shader_draw(path, path, env),
                         ('image', (0.125, 0.5, 0.5, 0.25), (0, 0.5, 1, 0.5)))

    def test_window_quad_requires_proven_anchor_and_bound_register(self):
        for anchor, rect in [('o.uv', _RECT), ('(o.uv-0.5)', (0, 0.125, 0.5, 0.25))]:
            code = '''
                #ifdef VERTEX_SHADER
                Out main(uint id:SV_VertexID) {
                    Out o;
                    float4 window = IniParams[91];
                    o.uv = float2(id & 1u, id >> 1u);
                    float2 screen = window.zw + window.xy * CORNER;
                    o.pos = float4(screen.x * 2 - 1, 1 - screen.y * 2, 0, 1);
                    return o;
                }
                #endif
                #ifdef PIXEL_SHADER
                Texture2D<float4> panel : register(t100);
                SamplerState samp;
                float4 main(Out input):SV_Target { return panel.Sample(samp, input.uv); }
                #endif
            '''
            with self.subTest(anchor=anchor):
                path = self.shader(code.replace('CORNER', anchor))
                self.assertIsNone(shader_draw(path, path, _ENV))
                env = dict(x91=0.5, y91=0.25, z91=0.25, w91=0.25)
                if anchor == 'o.uv':
                    env.update(y91=0.1, z91=0.125, w91=0.2)
                self.assertEqual(shader_draw(path, path, env), ('image', rect, None))

    def test_bad_or_incomplete_atlas_is_not_treated_as_whole_image(self):
        path = self.shader(_ATLAS)
        self.assertIsNone(shader_draw(path, path, _ENV))
        for width in (-1, 0, 0.8, float('nan'), float('inf')):
            with self.subTest(width=width):
                env = dict(_ENV, x89=0.25, y89=0, z89=width, w89=1)
                self.assertIsNone(shader_draw(path, path, env))

    def test_unknown_or_unrepresentable_draws_are_not_guessed_from_filename(self):
        for code in (
            '/*' + _SWITCH + _IMAGE + '*/',
            _SWITCH.replace('-SIZE.y', 'SIZE.y') + _IMAGE,
            _SWITCH.replace('OFFSET.x *', 'OFFSET.x +') + _IMAGE,
            _SWITCH + _IMAGE.replace('t100', 't101'),
            _SWITCH + _IMAGE.replace('1.0 - input.uv.y', 'input.uv.y'),
            _ATLAS.replace('CELL.zw', '(CELL.zw - CELL.xy)'),
        ):
            with self.subTest(code=code):
                path = self.shader(code, 'draw_2d.hlsl')
                self.assertIsNone(shader_draw(path, path, _ENV))

    def test_missing_or_degenerate_screen_geometry_is_rejected(self):
        path = self.shader(_SWITCH + _IMAGE)
        for env in ({}, dict(_ENV, x87=0), dict(_ENV, y87=-1), dict(_ENV, w87=float('nan'))):
            with self.subTest(env=env):
                self.assertIsNone(shader_draw(path, path, env))
        path.unlink()
        self.assertIsNone(shader_draw(path, path, _ENV))
