"""Dense interleaved VB0 morphs: source proof, slider aliases and native frames."""
from pathlib import Path
import tempfile
import unittest

import numpy as np

from studio.ecosystems.bem.converter import _shared_stream_indices, remap_vb2_to_bem
from studio.ecosystems.eff.post_export import summarize_export_health
from studio.pipeline.blender.reconstruct import _has_native_delta, load_draw_shape_keys, unclaimed_shape_warnings
from studio.pipeline.efmi.parser import parse_mod
from studio.pipeline.efmi.shape_coverage import unclaimed_shape_passes


_KERNEL = '''
Texture1D<float4> Settings : register(t120);
Buffer<uint> Rest : register(t4);
Buffer<float4> Offsets : register(t7);
RWBuffer<uint> Target : register(u3);
float3 ref_axis(float3 n) { return normalize(float3(n.y-n.z,n.z-n.x,n.x-n.y)); }
float3 unit(float3 v, float3 fallback) { return dot(v,v)>0 ? normalize(v) : fallback; }
void decode(uint word, out float3 n, out float3 tangent) {
    float3 f = float3(int(word<<22)>>22,int(word<<12)>>22,int(word<<2)>>22)/511.0;
    n = unit(float3(f.xy,1-abs(f.x)-abs(f.y)),float3(0,0,1));
    float3 r = ref_axis(n), bitangent = cross(r,n);
    float c = 2.0 * abs(f.z) - 1.0;
    float2 cs = normalize(float2(c,sign(f.z)*(1.0-abs(c))));
    tangent = unit(r*cs.x + bitangent*cs.y, r);
}
uint encode(float3 n, float3 t, uint bits) {
    float3 r = ref_axis(n);
    float c = dot(r,t), s = dot(cross(r,n),t);
    float angle = (c/(abs(c)+abs(s))+1)*0.5*sign(s);
    float2 xy = n.xy / dot(abs(n),float3(1,1,1));
    int3 q = int3(round(float3(xy,angle)*511));
    return (q.x&1023)|((q.y&1023)<<10)|((q.z&1023)<<20)|(bits&0xc0000000u);
}
[numthreads(2,1,1)]
void main(uint3 thread : SV_DispatchThreadID) {
    uint id = thread.x, size = (uint)Settings[9].z;
    if(id >= size) return;
    uint start = id * 4;
    uint4 input = uint4(Rest[start],Rest[start+1],Rest[start+2],Rest[start+3]);
    float left = saturate(Settings[9].x), right = saturate(Settings[9].y);
    uint j = id * 6;
    float3 first = Offsets[j].xyz, second = Offsets[j+1].xyz;
    float3 dn = left*Offsets[j+2].xyz + right*Offsets[j+3].xyz;
    float3 dt = left*Offsets[j+4].xyz + right*Offsets[j+5].xyz;
    float3 p = asfloat(input.xyz);
    p = p + left*first + right*second;
    uint word = input.w;
    float3 normal, t; decode(word,normal,t);
    float3 nn = unit(normal+dn,normal);
    float3 tt = t+dt;
    tt = unit(tt-nn*dot(nn,tt),ref_axis(nn));
    word = encode(nn,tt,word);
    uint3 bits = asuint(p);
    Target[start]=bits.x; Target[start+1]=bits.y; Target[start+2]=bits.z;
    Target[start+3]=word;
}
'''

_INI = r'''
[Constants]
global persist $Height = 0.25
global persist $Width = 2
global $temp = 0
[CommandListInputs]
$temp = $Height
if $temp < 0
    $temp = 0
elif $temp > 1
    $temp = 1
endif
[TextureOverride_Component0]
hash = 11112222
match_index_count = 6
run = CommandList_Draw_Component0
[CommandList_Draw_Component0]
run = CommandListInputs
run = CustomShaderResize
vb0 = ref ResourceWork
vb3 = ref ResourceWork
ib = ref ResourceIB
drawindexed = 6, 0, 0
[CustomShaderResize]
cs = src\adjust.hlsl
x9 = $temp
y9 = $Width
z9 = 3
cs-t4 = ref ResourceRest
cs-t7 = reference ResourceStreams
cs-u3 = res ResourceWork
dispatch = 2,1,1
cs-u3 = null
cs-t7 = null
x9 = $old
[ResourceRest]
format = R32_UINT
stride = 16
filename = source.buf
[ResourceStreams]
format = DXGI_FORMAT_R32G32B32A32_FLOAT
stride = 16
filename = adjustment.buf
[ResourceWork]
type = RWBuffer
format = R32_UINT
stride = 16
array = 3
bind_flags = vertex_buffer unordered_access
[ResourceIB]
filename = source.ib
'''


class DenseMorphTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.shader = self.root / 'src/adjust.hlsl'
        self.shader.parent.mkdir()
        self.shader.write_text(_KERNEL)
        self.ini = self.root / 'mod.ini'
        self.ini.write_text(_INI)
        self.rest = self.root / 'source.buf'
        self.rest.write_bytes(bytes(3 * 16))
        self.stream = self.root / 'adjustment.buf'
        self.data = np.arange(3 * 6 * 4, dtype='<f4').reshape(3, 6, 4)
        self.data[:, :, 3] = np.nan  # Unused fourth lanes are not deltas.
        self.data.tofile(self.stream)

    def test_native_frame_threshold_uses_vector_length_not_largest_lane(self):
        self.assertFalse(_has_native_delta(np.array([[3e-6, -4e-6, 2e-6]], dtype=np.float32)))
        self.assertTrue(_has_native_delta(np.array([[8e-6, -8e-6, 0]], dtype=np.float32)))

    def test_health_counts_shared_native_parameters_not_part_references(self):
        self.ini.write_text(
            '[Parameter_efmi_shape_a]\nvariable=$efmi_shape_a\npublic=true\n'
            '[Parameter_efmi_shape_b]\nvariable=$efmi_shape_b\npublic=true\n'
            '[Parameter_switch_123]\nvariable=$switch_123\n'
            '[Part1]\nshape.a=$efmi_shape_a\nshape.b=$efmi_shape_b\n'
            '[Part2]\nshape.b=$efmi_shape_b\n'
        )
        self.assertEqual(summarize_export_health(self.root)['controls'], 2)

    def test_six_interleaved_lanes_and_forwarded_controls(self):
        parsed = parse_mod(self.root)
        self.assertEqual(set(parsed.shape_controls), {'$Height', '$Width'})
        self.assertEqual(parsed.shape_controls['$Height'].default_value, 0.25)
        self.assertEqual(parsed.shape_controls['$Width'].default_value, 1)
        draw = parsed.components[0].draws[0]
        self.assertEqual(draw.resources['vb0'], 'ResourceRest')
        self.assertEqual(draw.resources['vb3'], 'ResourceRest')
        self.assertIsNone(parsed.resources['ResourceWork'].filename)
        self.assertEqual(unclaimed_shape_warnings(parsed), [])
        self.assertEqual(unclaimed_shape_passes(parsed.all_sections, parsed.resources), [])
        shapes = load_draw_shape_keys(self.root, parsed)[self.rest.resolve()]
        self.assertEqual([(s[0], s[1]) for s in shapes], [('Height', 'Height'), ('Width', 'Width')])
        for lane, (_, _, frame) in enumerate(shapes):
            np.testing.assert_array_equal(frame.positions, self.data[:, lane, :3])
            np.testing.assert_array_equal(frame.normals, self.data[:, 2 + lane, :3])
            np.testing.assert_array_equal(frame.tangents, -self.data[:, 4 + lane, :3])

    def test_similar_but_incompatible_kernels_stay_unclaimed(self):
        for wrong in (
            _KERNEL.replace('id * 6', 'id * 8') + '// uint j = id * 6;',
            _KERNEL.replace('left*first', 'right*first'),
            _KERNEL.replace('cross(r,n)', 'cross(n,r)'),
            _KERNEL.replace('Offsets[j+5]', 'Offsets[j+4]'),
            _KERNEL.replace('Target[start+1]=bits.y', 'Target[start+1]=bits.z'),
        ):
            with self.subTest(shader=wrong):
                self.shader.write_text(wrong)
                parsed = parse_mod(self.root)
                self.assertFalse(load_draw_shape_keys(self.root, parsed))
                self.assertEqual(len(unclaimed_shape_warnings(parsed)), 1)
                self.assertFalse(parsed.shape_controls)

    def test_short_uv_stream_compacts_only_selected_vertex_and_palette_rows(self):
        chunks = [(np.array([4, 1, 2]), True), (np.array([2, 1, 3]), False)]
        ids = _shared_stream_indices(chunks, (6, 5, 6))
        np.testing.assert_array_equal(ids, [1, 2, 3, 4])
        np.testing.assert_array_equal(np.searchsorted(ids, chunks[0][0]), [3, 0, 1])
        # The other component's unreferenced rows use a different palette.
        skin = self.root / 'skin.buf'
        np.array([99, 0, 1, 1, 0, 99], dtype='<u4').tofile(skin)
        raw, stride, _ = remap_vb2_to_bem(
            skin, 4, 1, {'id': 0, 'bone_names': ['L', 'R']}, {}, source_ids=ids,
        )
        self.assertEqual(stride, 4)
        self.assertEqual(list(raw[::4]), [0, 1, 1, 0])
        with self.assertRaisesRegex(ValueError, 'outside shared stream'):
            _shared_stream_indices(chunks, (6, 4, 6))

    def test_dispatch_must_cover_the_exact_vertex_domain(self):
        for wrong in ('dispatch = 1,1,1', 'dispatch = 2,2,1', 'dispatch = 0,1,1'):
            with self.subTest(dispatch=wrong):
                self.ini.write_text(_INI.replace('dispatch = 2,1,1', wrong))
                self.assertFalse(parse_mod(self.root).dense_morphs)
        self.ini.write_text(_INI.replace('array = 3', 'array = 4'))
        self.assertFalse(parse_mod(self.root).dense_morphs)

    def test_invalid_size_and_nonfinite_active_values_never_reach_mesh(self):
        parsed = parse_mod(self.root)
        for path in (self.rest, self.stream):
            raw = path.read_bytes()
            for changed in (raw[:-1], raw + bytes(16)):
                path.write_bytes(changed)
                with self.assertRaisesRegex(ValueError, 'CustomShaderResize'):
                    load_draw_shape_keys(self.root, parsed)
            path.write_bytes(raw)
        self.data[-1, 5, 1] = np.inf
        self.data.tofile(self.stream)
        with self.assertRaisesRegex(ValueError, 'non-finite'):
            load_draw_shape_keys(self.root, parsed)

    def test_duplicate_pass_is_not_added_twice_and_conflicts_are_not_stacked(self):
        copy = '[CustomShaderCopy]' + _INI.split('[CustomShaderResize]')[1].split('[ResourceRest]')[0]
        self.ini.write_text(_INI + copy)
        parsed = parse_mod(self.root)
        shapes = load_draw_shape_keys(self.root, parsed)[self.rest.resolve()]
        self.assertEqual([s[0] for s in shapes], ['Height', 'Width'])
        self.ini.write_text(_INI + copy.replace('y9 = $Width', 'y9 = $Other'))
        parsed = parse_mod(self.root)
        self.assertFalse(parsed.dense_morphs)
        self.assertEqual(len(unclaimed_shape_warnings(parsed)), 2)
