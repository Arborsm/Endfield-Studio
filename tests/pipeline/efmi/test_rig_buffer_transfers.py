"""Pair integer capture passes with their actual vertex-stage consumers."""
from pathlib import Path
import tempfile
import unittest

from studio.pipeline.efmi.effect_planner import analyze_mod_effects


_FIELDS = '''
struct Pack {
    float4 raster : SV_Position;
    nointerpolation uint index : TEXCOORD3;
    nointerpolation uint4 words : TEXCOORD5;
};
'''
_VS = _FIELDS + '''
cbuffer Original : register(b4) { float4 block[256]; };
Pack main(uint k : SV_VertexID) {
    Pack v;
    float x = (k % 16) / 16.0;
    float y = (k / 16) / 16.0;
    v.raster = float4(x,y,0,1);
    v.index = k;
    v.words = asuint(block[k]);
    return v;
}
'''
_PS = _FIELDS + '''
RWStructuredBuffer<uint4> staging : register(u6);
float4 main(Pack row) : SV_Target0 {
    staging[row.index] = row.words;
    return float4(0,0,0,0);
}
'''
_COMMON = '''
Buffer<float> start : register(t8);
StructuredBuffer<uint4> pointers : register(t2);
RWStructuredBuffer<uint4> dst : register(u4);
'''
_COPY = _COMMON + '''
StructuredBuffer<uint4> matrices : register(t3);
[numthreads(32,1,1)] void main(uint3 thread : SV_DispatchThreadID) {
    uint k = thread.x; if (k >= 64) return;
    uint base = (uint)start[0];
    uint a = pointers[7].x; uint b = pointers[7].y;
    uint today = (a + k) % 8192;
    uint last = (b + k) % 8192;
    dst[base + k] = matrices[today];
    dst[base + 512 + k] = matrices[last];
}
'''
_REDIRECT = _COMMON + '''
[numthreads(32,1,1)] void main(uint3 thread : SV_DispatchThreadID) {
    uint k = thread.x; if (k >= 256) return;
    uint4 value = pointers[k];
    if (k == 7) {
        uint address = (uint)start[0];
        value.x = address; value.y = address + 512;
    }
    dst[k] = value;
}
'''
_INI = '''
[CustomShaderPoints]
vs = a.hlsl
ps = b.hlsl
topology = point_list
depth_enable = false
blend = ADD SRC_ALPHA INV_SRC_ALPHA
ps-u6 = ResourceCapture
draw = 256, 0
ps-u6 = null
ResourceInput = copy ResourceCapture
[CustomShaderRows]
cs = c.hlsl
cs-t2 = ResourceInput
cs-t3 = vs-t3
cs-u4 = ResourceRows
dispatch = 2, 1, 1
cs-u4 = null
ResourcePalette = copy ResourceRows
[CustomShaderAddresses]
cs = d.hlsl
cs-t2 = ResourceInput
cs-u4 = ResourceNew
dispatch = 8, 1, 1
cs-u4 = null
ResourceTable = copy ResourceNew
[TextureOverrideBody]
run = CustomShaderPoints
cs-t8 = ResourceOffset
run = CustomShaderRows
run = CustomShaderAddresses
vs-t3 = ResourcePalette
vs-cb4 = ResourceTable
drawindexed = 24, 0, 0
'''


class RigBufferTransferTests(unittest.TestCase):
    def plan(self, ini=_INI, ps=_PS, copy=_COPY, redirect=_REDIRECT):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / 'mod.ini').write_text(ini, encoding='utf-8')
            for name, code in zip('abcd', (_VS, ps, copy, redirect)):
                (root / f'{name}.hlsl').write_text(code, encoding='utf-8')
            return analyze_mod_effects(root)

    def test_transparent_point_draw_preserves_raw_palette_without_surface_edits(self):
        plan = self.plan()
        self.assertEqual({(h['shader'], h['role']) for h in plan.summary['rig_helpers']}, {
            ('a.hlsl', 'cbuffer_points'), ('b.hlsl', 'cbuffer_capture'),
            ('c.hlsl', 'palette_copy'), ('d.hlsl', 'palette_redirect'),
        })
        self.assertFalse(plan.diagnostics)
        self.assertTrue(all(not s.material_props and not s.geometry_ops for s in plan.shaders))

    def test_visible_draw_changed_payload_or_unrelated_consumer_cannot_be_certified(self):
        for change in (
            {'ps': _PS.replace('float4(0,0,0,0)', 'float4(1,0,0,1)')},
            {'ini': _INI.replace('ADD SRC_ALPHA INV_SRC_ALPHA', 'ADD ONE ZERO')},
            {'ini': _INI.replace('vs-t3 = ResourcePalette', 'vb0 = ResourcePalette')},
            {'ini': _INI + '\nps-t7 = ResourceTable\n'},
            {'copy': _COPY.replace('matrices[last]', 'matrices[last] + 1')},
            {'redirect': _REDIRECT.replace('k == 7', 'k == 3')},
        ):
            with self.subTest(change=list(change)):
                plan = self.plan(**change)
                self.assertFalse(plan.summary['rig_helpers'])
                self.assertEqual({'a.hlsl', 'b.hlsl'}, {
                    d.draw_name for d in plan.diagnostics if d.draw_name in ('a.hlsl', 'b.hlsl')
                    and d.capability == 'auxiliary_pass' and d.tier == 'unsupported'
                })
                self.assertNotIn('screen_space_effect', {d.capability for d in plan.diagnostics})
                if 'copy' in change:
                    self.assertIn(('c.hlsl', 'vertex_displacement'), {(d.draw_name, d.capability) for d in plan.diagnostics})

    def test_reusing_point_vs_in_another_draw_preserves_screen_diagnostic(self):
        plan = self.plan(ini=_INI + '\n[CustomShaderOverlay]\nvs = a.hlsl\ndraw = 3, 0\n')
        self.assertIn(('a.hlsl', 'screen_space_effect'), {(d.draw_name, d.capability) for d in plan.diagnostics})
