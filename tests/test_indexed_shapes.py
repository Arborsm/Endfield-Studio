"""Gated indexed deltas remain independent of other shape keys on the same stream."""
from pathlib import Path
import tempfile
import unittest

import numpy as np

from studio.pipeline.blender.export.indexed_shape_proof import indexed_shape_evidence
from studio.pipeline.blender.export.shape_bindings import bind_switch_driven_shapes_in_ini, extract_shape_control_specs
from studio.pipeline.blender.reconstruct import load_draw_shape_keys
from studio.pipeline.efmi.parser import parse_mod


_KERNEL = '''
struct Record { float3 p; uint tangent; };
RWStructuredBuffer<Record> data : register(u3);
StructuredBuffer<int> ids : register(t6);
StructuredBuffer<float3> offsets : register(t8);
Texture1D<float4> Settings : register(t120);
#define SWITCH Settings[32].z
#define UNUSED Settings[31].x
#define COUNT 2u
[numthreads(2, 1, 1)] void main(uint3 thread : SV_DispatchThreadID) {
    uint row = thread.x;
    if (row >= COUNT) { return; }
    if (SWITCH != 2.0) { return; }
    uint v = (uint)ids[row];
    Record result = data[v];
    result.p += offsets[row];
    data[v] = result;
}
'''
_INI = '''
[Constants]
global persist $mode = 2
[KeyClothing]
key = J
type = cycle
$mode = 0, 2, 3
[TextureOverride_Component0]
hash = 11112222
match_index_count = 3
run = CommandList_Draw_Component0
[CommandList_Draw_Component0]
vb0 = ResourceCurrent
ib = ResourceIB
if $mode == 2
 drawindexed = 3, 0, 0
endif
[Present]
run = CustomShaderBase
run = CustomShaderAdd
[CustomShaderBase]
cs-u7 = copy ResourceBase
ResourceCurrent = ref cs-u7
dispatch = 1,1,1
[CustomShaderAdd]
cs = offset.hlsl
x31 = $unused
z32 = $mode
cs-t6 = ResourceIds
cs-t8 = ResourceAdd
cs-u3 = ResourceCurrent
dispatch = 1,1,1
cs-t6 = null
cs-u3 = null
[ResourceIB]
filename = source.ib
[ResourceBase]
stride = 16
filename = base.buf
[ResourceCurrent]
stride = 16
filename = base.buf
[ResourceIds]
stride = 4
filename = ids.buf
[ResourceAdd]
stride = 12
filename = offsets.buf
'''


class IndexedShapeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ini = self.root / 'mod.ini'
        self.ini.write_text(_INI)
        self.shader = self.root / 'offset.hlsl'
        self.shader.write_text(_KERNEL)
        self.base = self.root / 'base.buf'
        np.ones((4, 4), dtype='<f4').tofile(self.base)
        np.array([2, 0], dtype='<i4').tofile(self.root / 'ids.buf')
        np.array([[1, 2, 3], [-2, 0, 1]], dtype='<f4').tofile(self.root / 'offsets.buf')

    def test_only_live_gate_controls_sparse_native_space_delta(self):
        parsed = parse_mod(self.root)
        [(channel, variable, delta)] = load_draw_shape_keys(self.root, parsed)[self.base.resolve()]
        np.testing.assert_array_equal(delta, [[-2, 0, 1], [0, 0, 0], [1, 2, 3], [0, 0, 0]])
        spec = extract_shape_control_specs(parsed)[variable]
        self.assertEqual(spec['driver_var'], '$mode')
        self.assertEqual(spec['driver_values'], {'0': 0.0, '2': 1.0, '3': 0.0})
        self.assertEqual(spec['default_value'], 1)
        self.assertEqual(channel, variable)

    def test_accumulating_or_nonadditive_writes_are_not_native_shapes(self):
        for code, ini in (
            (_KERNEL.replace('+=', '='), _INI),
            (_KERNEL.replace('offsets[row]', 'offsets[v]'), _INI),
            (_KERNEL.replace('SWITCH != 2.0', 'SWITCH != 2.0 || UNUSED > 0'), _INI),
            (_KERNEL, _INI.replace('run = CustomShaderBase', '')),
            (_KERNEL, _INI.replace('dispatch = 1,1,1', 'dispatch = 1,2,1')),
            (_KERNEL, _INI.replace('stride = 12', 'stride = 16')),
        ):
            with self.subTest(code=code, ini=ini):
                self.ini.write_text(ini)
                self.shader.write_text(code)
                parsed = parse_mod(self.root)
                self.assertFalse(load_draw_shape_keys(self.root, parsed))

    def test_rejects_racing_or_out_of_bounds_writes(self):
        for indices in ([1, 1], [-1, 1], [1, 4]):
            with self.subTest(indices=indices):
                np.array(indices, dtype='<i4').tofile(self.root / 'ids.buf')
                with self.assertRaisesRegex(ValueError, 'indexed position'):
                    load_draw_shape_keys(self.root, parse_mod(self.root))

    def test_native_proof_requires_reindexed_switch_and_retained_frame(self):
        parsed = parse_mod(self.root)
        channel = parsed.indexed_shapes[0].channel
        spec = extract_shape_control_specs(parsed)[channel]
        package = self.root / 'package'
        package.mkdir()
        ini = package / 'mod.ini'
        ini.write_text('[Constants]\npersist $switch_s=1\n[KeySwitch1]\nlabel=Sleeve\n$switch_s=0,1,2\n'
                       '[ReplaceBody]\nparts=PartBody\n[PartBody]\nmesh=MeshBody\n[MeshBody]\npath=body.effres\n')
        (package / 'body.effres').touch()
        mesh = {'vertex_count': 4, 'blend_channels': [(channel, 0, 0, 1)], 'blend_weights': [100.0],
                'blend_frames': [(channel, 0, 1, False, False, False)],
                'blend_vertices': [(2, (1, 2, 3), (0, 0, 0), (0, 0, 0))]}
        reports = bind_switch_driven_shapes_in_ini(
            package, {channel: spec}, [{'variable': '$mode', 'label': 'Sleeve', 'values': [0, 2, 3]}], lambda _: mesh,
        )

        class Body(dict):
            name = 'Body'

        body = Body(efmi_shape_source=str(self.base), efmi_shape_keys=channel)

        def proof():
            return indexed_shape_evidence(parsed, package, lambda _: mesh, reports, [body], lambda n, *_: 'Mesh' + n)[0]

        self.assertEqual(proof()['parts'], ['PartBody'])
        self.assertIn('value=($switch_s == 1)', ini.read_text())
        ini.write_text(ini.read_text().replace('$switch_s == 1', '$switch_s == 2'))
        self.assertFalse(proof()['verified'])
        ini.write_text(ini.read_text().replace('$switch_s == 2', '$switch_s == 1'))
        mesh['blend_vertices'] = []
        self.assertFalse(proof()['verified'])
