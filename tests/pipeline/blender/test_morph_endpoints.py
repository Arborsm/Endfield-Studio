from __future__ import annotations

from collections import Counter
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

import numpy as np

from studio.core.effkeys import switch_control_id
from studio.pipeline.blender.export.cutouts import assign_pixel_cutout_material
from studio.pipeline.blender.export.endpoint_controls import rewrite_endpoint_controls
from studio.pipeline.blender.export.morph_proof import _endpoint_mesh_matches
from studio.pipeline.blender.reconstruct import EndpointDraws
from studio.pipeline.efmi.expressions import eval_condition_default
from studio.pipeline.efmi.packed_shapes import bind_interpolated_channels
from studio.pipeline.efmi.ini_parser import parse_ini
from studio.pipeline.efmi.material_decisions import MaterialDecision
from studio.pipeline.efmi.model import ComponentDef, DrawRange, ParsedMod
from studio.pipeline.efmi.morph_endpoints import discover_morph_endpoints
from studio.pipeline.efmi.resources import collect_resources
from tests.pipeline.blender.test_morph_proof import _DISPATCH, _KERNEL, _Part


class MorphEndpointTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / 'fx').mkdir()
        (self.root / 'fx/fit.hlsl').write_text(_KERNEL)
        self.ini = self.root / 'source.ini'
        self.source = _DISPATCH + '\n' + '''
[Present]
run = CommandListBind
[CommandListBind]
if $Fit == 1
    ResourcePositions = ref ResourceEnd
    ResourceIB = ref ResourceIBEnd
    ResourceAlbedo = ref ResourceAlbedoEnd
else
    ResourcePositions = ref Resource0
    ResourceIB = ref ResourceIBRest
    ResourceAlbedo = ref ResourceAlbedoRest
endif
if $Fit > 0 && $Fit < 1
    run = CustomShaderFit
    ResourcePositions = ref ResourceOut
endif
[ResourcePositions]
[ResourceIB]
[ResourceAlbedo]
[ResourceEnd]
stride=16
filename=end.buf
[ResourceIBEnd]
filename=end.ib
[ResourceIBRest]
filename=rest.ib
[ResourceAlbedoEnd]
filename=end.dds
[ResourceAlbedoRest]
filename=rest.dds
''' + ''.join(f'[Resource{i}]\nstride=16\nfilename={i}.buf\n' for i in range(3))
        self.pos = np.array([[0, 0, 0, 0], [1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0]], dtype='<f4')
        self.pos[:, 3].view('<u4')[:] = 1 << 30
        self.pos[:3].tofile(self.root / '0.buf')
        self.pos[:3].tofile(self.root / '1.buf')
        last = self.pos[:3].copy()
        last[1, 0] = 2
        last.tofile(self.root / '2.buf')
        self.pos.tofile(self.root / 'end.buf')
        for name in ('rest.ib', 'end.ib', 'rest.dds', 'end.dds'):
            (self.root / name).write_text(name)

    def parsed(self, source=None):
        self.ini.write_text(source or self.source)
        _, sections = parse_ini(self.ini)
        return ParsedMod(self.root, self.ini, {}, sections, collect_resources(sections), {}, {'$Fit': 0}, {})

    def test_cross_component_draw_keeps_input_and_rebuilds_endpoint(self):
        p = self.parsed()
        endpoint, = discover_morph_endpoints(p)
        self.assertEqual(endpoint.full['resourcepositions'], 'ResourceEnd')
        component = ComponentDef(9, resources={'vb0': 'ResourcePositions', 'ib': 'ResourceIB'})
        draw = DrawRange(9, 3, 0, ['($coat == 0 || $coat == 2) && $Fit >= 0'], 'cross', None,
                         texture_refs={'Diffuse': 'ResourceAlbedo'})
        bindings = dict(component.resources)
        loader_calls = []

        def load(names):
            loader_calls.append(names)
            return self.buffers(names['vb0'] == 'ResourceEnd')

        rest, full = EndpointDraws(p).variants_for(draw, component, bindings, None, load)
        self.assertEqual(loader_calls, [{'vb0': 'Resource0', 'ib': 'ResourceIBRest'},
                                        {'vb0': 'ResourceEnd', 'ib': 'ResourceIBEnd'}])
        self.assertEqual(rest[0].conditions, [*draw.conditions, '$fit == 0'])
        self.assertEqual(full[0].conditions, [*draw.conditions, '$fit == 1'])
        self.assertEqual(full[1].component_id, 9)
        self.assertEqual(full[0].texture_refs, {'Diffuse': 'ResourceAlbedoEnd'})
        self.assertEqual(full[4], {'Fit'})
        self.assertEqual(draw.texture_refs, {'Diffuse': 'ResourceAlbedo'})
        self.assertEqual(component.resources, bindings)

    def buffers(self, full=False, *, equivalent=False):
        path = self.root / ('2.buf' if equivalent else 'end.buf' if full else '0.buf')
        pos = np.fromfile(path, '<f4').reshape(-1, 4)
        count = len(pos)
        return {'ib': np.array([0, 1, 2] if equivalent or not full else [0, 2, 3]),
                'positions': pos[:, :3], 'position_path': str(path), 'frame_words': pos[:, 3].view('<u4'),
                'uv': np.zeros((count, 2)), 'weights': np.zeros((count, 4)),
                'blend_indices': np.zeros((count, 4)), 'blend_mode': 'skinned'}

    def test_equivalent_knot_reuses_mesh_and_non_morph_handoff_swaps(self):
        p = self.parsed()
        component = ComponentDef(9, resources={'vb0': 'ResourcePositions', 'ib': 'ResourceIB'})
        draw = DrawRange(9, 3, 0, [], 'draw', None)
        decision = MaterialDecision(9, 1, 'adapter', textures={'Diffuse': 'ResourceAlbedo'})
        rest, full = EndpointDraws(p).variants_for(
            draw, component, component.resources, decision,
            lambda names: self.buffers(equivalent=names['vb0'] == 'ResourceEnd'),
        )
        self.assertEqual(full[2], rest[2])
        self.assertFalse(full[4])
        self.assertEqual(full[3].textures, {'Diffuse': 'ResourceAlbedoEnd'})
        self.assertEqual(decision.textures, {'Diffuse': 'ResourceAlbedo'})
        other = {'vb0': 'Other', 'ib': 'OtherIB'}
        rest, full = EndpointDraws(p).variants_for(draw, component, other, decision, lambda _: self.fail('loaded mesh'))
        self.assertEqual(full[2], rest[2])
        self.assertEqual(full[3].textures, {'Diffuse': 'ResourceAlbedoEnd'})

    def test_finite_switch_selects_endpoint_texture_without_multiplying_other_draws(self):
        source = self.source.replace('    ResourceAlbedo = ref ResourceAlbedoEnd', '''
    if $coat == 1
        ResourceAlbedo = ref ResourceAlbedoAlt
    else
        ResourceAlbedo = ref ResourceAlbedoEnd
    endif''')
        source += '\n[ResourceAlbedoAlt]\nfilename=alt.dds\n'
        (self.root / 'alt.dds').write_bytes(b'alt')
        p = self.parsed(source)
        p.key_swaps = {'$coat': {'values': [0, 1, 2]}, '$unused': {'values': [0, 1]}}
        component = ComponentDef(9, resources={'vb0': 'Unrelated', 'ib': 'OtherIB'})
        draw = DrawRange(9, 3, 0, [], 'hair', None, texture_refs={'Diffuse': 'ResourceAlbedo'})
        plan = EndpointDraws(p)
        states = list(plan.variants_for(draw, component, component.resources, None, None))
        for coat in (0, 1, 2):
            for fit in (0, 1):
                env = {'$coat': coat, '$fit': fit}
                selected = [b.texture_refs['Diffuse'] for b, *_ in states
                            if all(eval_condition_default(c, env) for c in b.conditions)]
                self.assertEqual(selected, ['ResourceAlbedo' + ('Rest' if not fit else 'Alt' if coat == 1 else 'End')])
        draw.texture_refs.clear()
        [(unchanged, *_)] = plan.variants_for(draw, component, component.resources, None, None)
        self.assertIs(unchanged, draw)

    def test_fractional_user_default_does_not_round_up_to_endpoint(self):
        out = self.root / 'mod.ini'
        out.write_text('[Mod]\nformat=3\n[PartTextureOnly]\nvisible=$efmi_shape_fit >= 1\n')
        bind_interpolated_channels(self.root, set(), None, defaults={'Fit': .9999999}, endpoint_channels={'Fit'})
        _, sections = parse_ini(out)
        param, = [s.kv for s in sections if s.name.startswith('Parameter')]
        self.assertEqual(float(param['default']), .9999999)
        self.assertFalse(eval_condition_default(sections[1].kv['visible'], {param['variable']: float(param['default'])}))

    def test_native_evidence_requires_the_selected_ib_and_vb_after_corner_remap(self):
        p = self.parsed()
        p.resources['ResourceIBEnd'].format = 'R16_UINT'
        np.asarray([0, 1, 2, 0, 2, 1], dtype='<u2').tofile(self.root / 'end.ib')
        obj = _Part('P', self.root / '0.buf')
        obj.update(efmi_morph_endpoint_streams_json=json.dumps({'ib': 'end.ib', 'vb0': 'end.buf'}),
                   efmi_draw_first=0, efmi_draw_count=6, efmi_cutout_applied=True)
        mesh = {'vertex_count': 3, 'vertices': self.pos[[2, 0, 1], :3].ravel(), 'indices': [0, 1, 2]}
        self.assertTrue(_endpoint_mesh_matches(obj, mesh, p, {}))
        mesh['indices'] = [0, 2, 1]
        self.assertFalse(_endpoint_mesh_matches(obj, mesh, p, {}))
        mesh['indices'] = [0, 1, 2]
        mesh['vertices'][0] = 2.5
        self.assertFalse(_endpoint_mesh_matches(obj, mesh, p, {}))

    def test_unmasked_copy_reverts_first_variants_alpha_and_texture_but_not_its_other_slots(self):
        class Variant(dict):
            pass

        source = Variant()
        body = {'_BaseMap': 'big/body.dds', '_BumpMap': 'big/N.dds', '_EnableAlphaTest': 0}
        baked = {**body, '_BaseMap': 'cutout.dds', '_EnableAlphaTest': 1}
        source.data = SimpleNamespace(materials=['overlay', body])
        assign_pixel_cutout_material(source, 1, body, baked)
        clone = Variant(source)
        clone.data = SimpleNamespace(materials=source.data.materials.copy())
        assign_pixel_cutout_material(clone, 1, body, None)
        self.assertEqual(clone.data.materials, ['overlay', body])
        self.assertNotIn('efmi_cutout_applied', clone)
        self.assertEqual(source.data.materials, ['overlay', baked])
        self.assertTrue(source['efmi_cutout_applied'])

    def test_replay_rejects_over_budget_traces_instead_of_partial_results(self):
        deep = ''.join(f'\n[CommandList{i}]\nrun = CommandList{i + 1}\n' for i in range(48))
        p = self.parsed(self.source.replace('[Present]', '[Present]\nrun = CommandList0') + deep)
        self.assertFalse(discover_morph_endpoints(p))
        guard = ' && '.join(f'$coat{i} == 0' for i in range(12))
        p = self.parsed(self.source.replace('if $Fit == 1', f'if $Fit == 1 && {guard}'))
        p.key_swaps = {f'$coat{i}': {'values': [0, 1]} for i in range(12)}
        self.assertFalse(discover_morph_endpoints(p))

    def test_replay_rejects_ambiguous_runtime_geometry(self):
        p = self.parsed(self.source.replace('if $Fit == 1', 'if $Fit == 1 && $unknown == 1'))
        self.assertEqual(discover_morph_endpoints(p), [])
        p = self.parsed(self.source.replace('run = CustomShaderFit', '; run = CustomShaderFit'))
        self.assertEqual(discover_morph_endpoints(p), [])
        p = self.parsed(self.source.replace('run = CustomShaderFit', 'if $unknown\nrun = CustomShaderFit\nendif'))
        self.assertEqual(discover_morph_endpoints(p), [])
        p = self.parsed(self.source.replace('if $Fit == 1', 'if $Fit >= 0.5'))
        self.assertEqual(discover_morph_endpoints(p), [])

    def test_complement_remains_exclusive_at_knots_and_return(self):
        switch = '$switch_' + switch_control_id('sample', '$fit')
        slider = '$efmi_shape_fit'
        out = self.root / 'mod.ini'
        out.write_text(f'''[ReplaceBody]
parts=PartA,PartB,PartC
[PartA]
visible=(($coat == 0 || $coat == 2) && {switch} == 0)
[PartB]
visible=(($coat == 0 || $coat == 2) && {switch} == 1)
[PartC]
visible=($coat == 1 && {switch} != 0)
[ParameterSwitch]
variable={switch}
default=0
[KeySwitch]
{switch}=0,1
''')
        self.assertEqual(rewrite_endpoint_controls(out, 'sample', {'$fit': 'Fit'}), {'$fit': slider})
        _pre, sections = parse_ini(out)
        self.assertNotIn(switch, out.read_text())
        vis = {s.name: s.kv['visible'] for s in sections if s.name.startswith('Part')}
        for value in (0, .25, .5, .999999, 1, .7, 0):
            for coat in (0, 1, 2):
                active = Counter(part for part, expr in vis.items()
                                 if eval_condition_default(expr, {'$coat': coat, slider: value}))
                wanted = ('PartC' if value == 1 else None) if coat == 1 else ('PartB' if value == 1 else 'PartA')
                self.assertEqual(active, Counter([wanted] if wanted else []))
