"""Packed position kernels, native control ownership and elapsed-time sampling."""
from pathlib import Path
import tempfile
import unittest

import numpy as np

from studio.core.effanim import decode_animation_samples_v1
from studio.pipeline.blender.export.shape_animation import export_shape_cycles
from studio.pipeline.blender.export.shape_bindings import extract_shape_control_specs
from studio.pipeline.efmi.ini_parser import parse_ini
from studio.pipeline.efmi.packed_shapes import export_packed_shapes, packed_draw_shapes
from studio.pipeline.efmi.parser import parse_mod


_KERNEL = '''
#define UNUSED Settings[7].x // aliases are not evidence of a live frequency
struct Row { float3 pos; uint packed; };
RWStructuredBuffer<Row> target : register(u5);
StructuredBuffer<float3> offsets : register(t51);
StructuredBuffer<int> map : register(t52);
StructuredBuffer<uint> ids : register(t53);
Texture1D<float4> Settings : register(t120);
[numthreads(2,1,1)] void main(uint3 tid : SV_DispatchThreadID) {
    uint v = tid.x;
    uint count = target.Length;
    if (v >= count) {return;}
    Row dst = target[v];
    float3 sum = float3(0,0,0);
    uint size = 2;
    uint first = v * size + 0;
    uint a = ids[first];
    if (a != 255) {
        float weight = Settings[7 + a].x;
        int idx = map[first];
        if (idx != -1) {sum += offsets[idx] * weight;}
    }
    uint next = v * size + 1;
    uint b = ids[next];
    if (b != 255) {
        float w = Settings[7 + b].x;
        int idx = map[next];
        if (idx != -1) {sum += offsets[idx] * w;}
    }
    dst.pos += sum;
    target[v] = dst;
}
'''

_INI = '''
[Constants]
global persist $Fit = 1
global persist $Height = 0.2
global persist $Run = 1
global $prev = 0
global $phase = 0
[KeyFit]
key = 1
type = cycle
$Fit = 0,1
[Present]
run = CommandListUpdate
run = CustomShaderPose
[CommandListUpdate]
local $elapsed = time - $prev
$prev = time
if $Run == 1
    $phase = $phase + $elapsed
    if $phase >= 2
        $phase = $phase - 2
    endif
    if $phase < 1
        $Height = $phase
    else
        $Height = 2 - $phase
    endif
else
    $Height = 0
endif
[CommandListClick]
if $Fit == 0
    $Fit = 1
else
    $Fit = 0
endif
[CommandListSlider]
$Height = (($pointer - $start) / $width) * 2
if $Height < 0
    $Height = 0
elif $Height > 2
    $Height = 2
endif
[CustomShaderPose]
x7 = $Fit
x8 = $Height
x9 = $Unused
cs-t51 = copy ResourceOffset
cs-t52 = copy ResourceMap
cs-t53 = copy ResourceFrequency
cs = ./motion.hlsl
cs-u5 = copy ResourceBase
ResourceOutput = ref cs-u5
Dispatch = 1, 1, 1
cs-u5 = null
x7 = $Old
[ResourceBase]
stride = 16
filename = base.buf
[ResourceOutput]
stride = 16
filename = base.buf
[ResourceOffset]
stride = 12
filename = offsets.buf
[ResourceMap]
stride = 4
filename = map.buf
[ResourceFrequency]
stride = 4
filename = ids.buf
'''

_PACKAGE = '''
[Mod]
format=3
controls=ini
[MeshOne]
path=base.buf
[PartOne]
mesh=MeshOne
shape.Height=$efmi_shape_height
[ReplaceOne]
parts=PartOne
[ParameterHeight]
variable=$efmi_shape_height
default=0.2
min=0
max=2
persist=true
public=true
'''


def _input(root, ini=_INI, kernel=_KERNEL, stride=16):
    (root / 'mod.ini').write_text(ini, encoding='utf-8')
    (root / 'motion.hlsl').write_text(kernel, encoding='utf-8')
    (root / 'base.buf').write_bytes(bytes(stride * 2))
    np.array([[1, 0, -1], [0, 2, 1], [3, 0, 0]], '<f4').tofile(root / 'offsets.buf')
    np.array([0, 1, 2, -1], '<i4').tofile(root / 'map.buf')
    np.array([1, 1, 0, 2], '<u4').tofile(root / 'ids.buf')
    return parse_mod(root)


class _ShapeObject(dict):
    name = 'One'


def _export(root, parsed):
    (root / 'mod.ini').write_text(_PACKAGE, encoding='utf-8')
    obj = _ShapeObject(efmi_shape_source=str(root / 'base.buf'), efmi_shape_keys='Fit,Height')
    payload = {
        'blend_channels': [('Height', 123, 0, 1)], 'blend_weights': [100],
        'blend_frames': [('Height', 0, 1, False, False, False)], 'vertex_count': 2,
        'blend_vertices': [(0, (1, 2, 0), (0, 0, 0), (0, 0, 0))],
    }
    return export_packed_shapes(parsed, root, lambda path: payload, [obj],
                                lambda name, slot, count: 'Mesh' + name)


class PackedShapeTests(unittest.TestCase):
    def test_sparse_frequencies_accumulate_on_both_vertex_layouts(self):
        for stride, tail in ((16, 'uint packed;'), (40, 'float3 normal; float4 tangent;')):
            with self.subTest(stride=stride), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                parsed = _input(root, _INI.replace('stride = 16', f'stride = {stride}'),
                                _KERNEL.replace('uint packed;', tail), stride)
                keys = {key: xyz for _, (key, _, xyz) in packed_draw_shapes(root, parsed.sections, parsed.resources)}
                self.assertEqual(set(keys), {'Height', 'Fit'})
                np.testing.assert_equal(keys['Height'], [[1, 2, 0], [0, 0, 0]])
                np.testing.assert_equal(keys['Fit'], [[0, 0, 0], [3, 0, 0]])

    def test_altered_math_and_incomplete_dispatch_are_not_shape_kernels(self):
        for kernel in (_KERNEL.replace('dst.pos +=', 'dst.pos -='),
                       _KERNEL.replace('ids[next]', 'ids[first]'),
                       _KERNEL.replace('numthreads(2', 'numthreads(1'),
                       _KERNEL.replace('7 + b', '8 + b')):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                parsed = _input(root, kernel=kernel)
                self.assertEqual(list(packed_draw_shapes(root, parsed.sections, parsed.resources)), [])

    def test_self_toggle_does_not_disable_the_manual_channel_or_invert_its_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            specs = extract_shape_control_specs(_input(Path(tmp)))
        self.assertIsNone(specs['Fit']['driver_var'])
        self.assertEqual(specs['Fit']['default_value'], 1.0)
        self.assertEqual(specs['Height']['max_value'], 2.0)

    def test_sampled_track_is_backed_by_a_retained_part_and_the_native_parameter(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            report, = _export(root, _input(root))
            self.assertEqual(report['channels'], ['Height'])
            self.assertEqual(report['missing'], ['Fit'])
            self.assertEqual(report['sampled'], ['Height'])
            _, output = parse_ini(root / 'mod.ini')
            sections = {s.name: s.kv for s in output}
            clip, = [s.kv for s in output if s.name.startswith('Animation')]
            self.assertEqual(clip['track.0'], '$efmi_shape_height')
            self.assertEqual(float(clip['duration']), 2)
            self.assertEqual(clip['autoplay'], '1')
            self.assertEqual(sections['ParameterHeight']['default'], '0.2')
            samples = sections[clip['samples']]
            self.assertEqual(samples['type'], 'animation-samples')
            values, = decode_animation_samples_v1((root / samples['path']).read_bytes())['scalars']
            np.testing.assert_allclose(values[::30], [0, 0.5, 1, 0.5, 0], atol=1e-6)

    def test_folded_stream_requires_identical_weights_and_buffers(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            duplicate = _INI[_INI.index('[CustomShaderPose]'):].replace('Resource', 'ResourceCopy')
            duplicate = duplicate.replace('ShaderPose', 'ShaderCopy').replace('motion.hlsl', 'lod.hlsl')
            duplicate = duplicate.replace('base.buf', 'lod.buf')
            (root / 'lod.hlsl').write_text(_KERNEL, encoding='utf-8')
            (root / 'lod.buf').write_bytes(bytes(32))
            for copy, equivalent in ((duplicate, 'motion.hlsl'),
                                     (duplicate.replace('x8 = $Height', 'x8 = $Other'), '')):
                rows = _export(root, _input(root, _INI + copy))
                folded, = [row for row in rows if row['shader'] == 'lod.hlsl']
                self.assertEqual(folded['equivalent'], equivalent)
                self.assertEqual(folded['channels'], ['Height'] if equivalent else [])

    def test_repeating_tail_omits_intro_and_preserves_multichannel_phase(self):
        source = _INI.replace('global persist $Run = 1', 'global persist $Run = 0\nglobal $age = 0')
        source = source.replace('    $phase = $phase + $elapsed', '''
    $age = $age + $elapsed
    if $age < 1
        $Height = $age
    else
        $phase = $phase + $elapsed''').replace('else\n    $Height = 0', '''
        $Fit = 1 - $Height
    endif
else
    $Height = 0''')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            parsed = _input(root, source)
            (root / 'mod.ini').write_text(_PACKAGE + '''
[ParameterFit]
variable=$efmi_shape_fit
default=1
min=0
max=1
public=true
''', encoding='utf-8')
            _, sampled, _ = export_shape_cycles(parsed, root, {'Height', 'Fit'})
            self.assertEqual(sampled, {'Height', 'Fit'})
            _, output = parse_ini(root / 'mod.ini')
            clip, = [s.kv for s in output if s.name.startswith('Animation')]
            self.assertEqual(clip['autoplay'], '0')
            samples, = [s.kv for s in output if s.name == clip['samples']]
            left, right = decode_animation_samples_v1((root / samples['path']).read_bytes())['scalars']
            self.assertEqual(len(left), 121)
            np.testing.assert_allclose(np.add(left, right), 1)

    def test_conditional_user_gates_are_not_autoplay_clocks(self):
        source = _INI.replace('run = CommandListUpdate', 'if $menu == 1\nrun = CommandListUpdate\nendif')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            parsed = _input(root, source)
            (root / 'mod.ini').write_text(_PACKAGE, encoding='utf-8')
            animated, sampled, _ = export_shape_cycles(parsed, root, {'Height'})
            self.assertEqual(animated, {'Height'})
            self.assertEqual(sampled, set())

    def test_unbounded_state_and_readonly_parameters_keep_only_the_manual_fallback(self):
        for source, package in ((_INI.replace('$phase = $phase - 2', '$phase = $phase + 1'), _PACKAGE),
                                (_INI, _PACKAGE.replace('default=0.2', 'value=$switch_state'))):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                parsed = _input(root, source)
                (root / 'mod.ini').write_text(package, encoding='utf-8')
                animated, sampled, _ = export_shape_cycles(parsed, root, {'Height'})
                self.assertEqual(animated, {'Height'})
                self.assertEqual(sampled, set())
                self.assertEqual((root / 'mod.ini').read_text(encoding='utf-8'), package)
