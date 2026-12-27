"""Native morph settlement needs the source dispatch and all live EFF Parts."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

import numpy as np

from studio.pipeline.blender.export.morph_proof import (
    reconcile_interpolated_morphs, verified_shape_bindings,
)
from studio.pipeline.efmi.ini_parser import parse_ini
from studio.pipeline.efmi.model import ParsedMod
from studio.pipeline.efmi.packed_shapes import bind_interpolated_channels, interpolated_draw_shapes
from studio.pipeline.efmi.resources import collect_resources


_KERNEL = '''
struct Vertex { float3 position; uint tbn; };
StructuredBuffer<Vertex> key_from:register(t50);
StructuredBuffer<Vertex> key_to:register(t51);
Texture1D<float4> IniParams:register(t120);
RWBuffer<uint4> output:register(u3);
#define MIX IniParams[88].z
[numthreads(3,1,1)] void main(uint3 id: SV_DispatchThreadID) {
    uint i=id.x; Vertex a=key_from[i]; Vertex b=key_to[i];
    float f=saturate(MIX);
    Vertex o;
    o.position=lerp(a.position,b.position,f);
    o.tbn=a.tbn == b.tbn ? a.tbn : blend_tbn(a.tbn,b.tbn,f);
    output[i]=uint4(asuint(o.position),o.tbn);
}
'''

_DISPATCH = r'''
[CustomShaderFit]
cs = fx/fit.hlsl
if $Fit < 0.5
    cs-t50 = ref Resource0
    cs-t51 = ref Resource1
    z88 = $Fit * 2 - 0
else
    cs-t50 = ref Resource1
    cs-t51 = ref Resource2
    z88 = $Fit * 2 - 1
endif
cs-u3 = ref ResourceOut
dispatch = 1, 1, 1
cs-u3 = null
[ResourceOut]
type = RWBuffer
format = R32G32B32A32_UINT
array = 3
'''

_PACKAGE = '''[Mod]
format=3
[ReplaceBody]
parts=PartA,PartB
[MeshShared]
path=shared.effres
[PartA]
mesh=MeshShared
[PartB]
mesh=MeshShared
'''
_ZERO = (0., 0., 0.)


class _Part(dict):
    def __init__(self, name, base):
        super().__init__(efmi_shape_source=str(base), efmi_interpolated_channels=json.dumps(['Fit']))
        self.name = name
        attr = SimpleNamespace(domain='POINT', data=SimpleNamespace(
            foreach_get=lambda _key, dest: np.copyto(dest, np.array([2, 0, 1], dtype=np.int32)),
        ))
        self.data = SimpleNamespace(vertices=range(3), attributes={'efmi_morph_vertex': attr})


class MorphProofTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / 'fx').mkdir()
        self.shader = self.root / 'fx/fit.hlsl'
        self.shader.write_text(_KERNEL)
        self.source = self.root / 'source.ini'
        self.source.write_text(_DISPATCH + ''.join(
            f'[Resource{i}]\nstride = 16\nfilename = {i}.buf\n' for i in range(3)
        ))
        _, sections = parse_ini(self.source)
        self.parsed = ParsedMod(self.root, self.source, {}, sections, collect_resources(sections), {}, {}, {})
        self.base = np.array([[0, 0, 0, 0], [1, 0, 0, 0], [0, 1, 0, 0]], dtype='<f4')
        self.base[:, 3].view('<u4')[:] = 1 << 30
        self.base.tofile(self.root / '0.buf')
        key = self.base.copy()
        key[0, 1] = -0.25
        key.tofile(self.root / '1.buf')
        self.base.tofile(self.root / '2.buf')  # authored return to rest
        self.objects = [_Part(name, self.root / '0.buf') for name in 'AB']
        self.ini = self.root / 'mod.ini'
        self.ini.write_text(_PACKAGE)
        (self.root / 'shared.effres').touch()
        self.mesh = {
            'vertex_count': 3, 'vertices': [0, 1, 0, 0, 0, 0, 1, 0, 0],
            'blend_channels': [('Other', 11, 0, 1), ('Fit', 12, 1, 2)],
            'blend_frames': [('Other', 0, 1, False, False, False), ('Fit', 1, 1, False, False, False),
                             ('Fit', 2, 0, False, False, False)],
            'blend_weights': [100., 50., 100.],
            'blend_vertices': [(0, (-1., 0., 0.), _ZERO, _ZERO), (1, (0., -0.25, 0.), _ZERO, _ZERO)],
        }
        bind_interpolated_channels(self.root, {'Fit'}, lambda _: self.mesh, defaults={'Fit': 0.4})

    def _report(self):
        rows = [{'draw_name': name, 'layer': 'pass', 'capability': 'vertex_displacement',
                 'tier': 'unsupported', 'evidence': ['stage=cs'], 'applied_fallback': 'omit'}
                for name in ('fx/fit.hlsl', 'unused/fit.hlsl')]
        report = {'name': 'effect_diagnostics', 'enabled': True, 'evidence': {'diagnostics': rows}}
        reconcile_interpolated_morphs(
            [report], [], self.root, self.parsed, lambda _: self.mesh, self.objects,
            lambda name, *_: 'Mesh' + name, defaults={'Fit': 0.4},
        )
        return report

    def test_negative_motion_and_return_to_rest_on_two_parts_using_one_mesh(self):
        report = self._report()
        self.assertEqual(report['evidence']['tier_counts'], {'approximate': 1, 'unsupported': 1})
        self.assertEqual(len(report['warnings']), 1)
        self.assertIn('unused/fit.hlsl', report['warnings'][0])
        frame, = report['diagnostics'][0]['morph_frames']
        self.assertEqual(frame['weights'], [50, 100])
        self.assertEqual(frame['parts'], ['PartA', 'PartB'])
        self.assertIn('default=0.4', self.ini.read_text())

    def test_one_missing_or_miswired_control_invalidates_the_shader(self):
        original = self.ini.read_text()
        for old, new in [('part=PartB', 'part=PartA'), ('parts=PartA,PartB', 'parts=PartA'),
                         ('value=$efmi_shape_fit', 'value=$orphan'), ('max=1', 'max=0.5'),
                         ('public=true', 'public=false'), ('default=0.4', 'default=0')]:
            with self.subTest(old=old):
                self.ini.write_text(original.replace(old, new))
                self.assertEqual(self._report()['diagnostics'][0]['tier'], 'unsupported')

    def test_wrong_offsets_ids_knot_values_and_zero_frames_are_not_evidence(self):
        for key, value in [
            ('blend_weights', [100, 75, 100]), ('blend_channels', [('Fit', 12, 0, 2)]),
            ('blend_vertices', [(0, _ZERO, _ZERO, _ZERO)]),
            ('blend_vertices', [(0, _ZERO, _ZERO, _ZERO), (1, _ZERO, _ZERO, _ZERO)]),
            ('blend_vertices', [(0, _ZERO, _ZERO, _ZERO), (1, (0., 0.25, 0.), _ZERO, _ZERO)]),
            ('blend_vertices', [(0, _ZERO, _ZERO, _ZERO), (3, (0., -0.25, 0.), _ZERO, _ZERO)]),
        ]:
            with self.subTest(key=key, value=value):
                original = self.mesh[key]
                self.mesh[key] = value
                self.assertEqual(self._report()['diagnostics'][0]['tier'], 'unsupported')
                self.mesh[key] = original

    def test_an_unconverted_dispatch_using_the_same_shader_keeps_the_warning(self):
        self.source.write_text(self.source.read_text() + _DISPATCH.replace('Fit * 2', 'Fit * 3'))
        _, self.parsed.sections = parse_ini(self.source)
        self.assertEqual(self._report()['diagnostics'][0]['tier'], 'unsupported')

    def test_exact_endpoint_resource_swap_is_reported_even_if_a_part_is_missing(self):
        self.source.write_text(self.source.read_text() + '''
[ResourceActive]
[ResourceMax]
filename=alternate.buf
[Present]
if $Fit == 1
    ResourceActive = ref ResourceMax
else
    ResourceActive = ref Resource0
endif
''')
        (self.root / 'alternate.buf').write_bytes(bytes(4 * 16))
        _, self.parsed.sections = parse_ini(self.source)
        for tier in ('approximate', 'unsupported'):
            row = self._report()['diagnostics'][0]
            self.assertEqual(row['tier'], tier)
            self.assertIn('alternate.buf (3 → 4 vertices)', row['what_is_lost'])
            self.ini.write_text(self.ini.read_text().replace('parts=PartA,PartB', 'parts=PartA'))

    def test_tangent_and_normal_keys_are_decoded_even_without_position_motion(self):
        key = self.base.copy()
        key[2, 3:].view('<u4')[0] |= (100 << 20) | 40
        key.tofile(self.root / '1.buf')
        frames = list(interpolated_draw_shapes(self.root, self.parsed.sections, self.parsed.resources))
        first = frames[0][1][2]
        np.testing.assert_equal(first.positions, np.zeros((3, 3)))
        self.assertGreater(np.linalg.norm(first.tangents[2]), 0.1)
        self.assertGreater(np.linalg.norm(first.normals[2]), 0.01)
        self.assertEqual(self._report()['diagnostics'][0]['tier'], 'unsupported')

    def test_unrelated_code_and_commented_lerp_do_not_prove_a_morph(self):
        for shader in (_KERNEL.replace('o.position=lerp', '// o.position=lerp'),
                       _KERNEL.replace('asuint(o.position)', 'asuint(a.position)'),
                       _KERNEL.replace('numthreads(3', 'numthreads(2')):
            with self.subTest(shader=shader):
                self.shader.write_text(shader)
                self.assertEqual(list(interpolated_draw_shapes(
                    self.root, self.parsed.sections, self.parsed.resources,
                )), [])

    def test_single_frame_proof_rejects_unbound_and_nonfinite_channels(self):
        self.ini.write_text(_PACKAGE.replace('[PartA]', '[PartA]\nshape.Other=$v') +
                            '[ParameterOther]\nvariable=$v\nmin=0\nmax=1\ndefault=0\npublic=true\n')
        def bindings():
            return verified_shape_bindings(self.root, {'Other'}, lambda _: self.mesh)
        self.assertEqual(bindings(), {'Other': {'PartA': '$v'}})
        self.mesh['blend_vertices'][0] = (0, (float('nan'), 0., 0.), _ZERO, _ZERO)
        self.assertFalse(bindings())
