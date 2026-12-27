"""Custom PS fallback reporting must use the actual Part, never a package-wide donor."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from studio.pipeline.adapters import AdapterContext
from studio.pipeline.adapters.effect_diagnostics import _evidence
from studio.pipeline.efmi.command_parser import drop_shader_variant_draws
from studio.pipeline.efmi.model import ComponentDef, DrawRange, ParsedMod

_SHADER = '''
Texture2D<float4> clipMask : register(t61);
SamplerState s : register(s0);
cbuffer Scene : register(b1) { float3 sunDirection; };
float3 finish(float3 colour, float3 n, float3 t, float3 h) {
    float3 b = cross(n, t);
    float x = dot(t, h);
    float y = dot(b, h);
    const float a = 0.31;
    const float c = 0.67;
    float radius = x*x / (a*a) + y*y / (c*c);
    return colour * pow(1.0 + radius, -2.0);
}
void main(float2 uv : TEXCOORD0, float3 n : NORMAL0, float3 t : TANGENT0,
          out float4 rgb : SV_Target0) {
    float opacity = clipMask.Sample(s, uv).a;
    if (opacity < 1.0) discard;
    rgb = float4(sunDirection, 1.0);
    rgb.xyz = finish(rgb.xyz, n, t, normalize(sunDirection + n));
}
'''


class _Block(dict):
    pass


class ShaderLightingTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        ini = self.root / 'mod.ini'
        ini.write_text('[CustomShaderFinish]\nps = shade.hlsl\ndrawindexed = 3,12,0\n',
                       encoding='utf-8')
        self.shader = self.root / 'shade.hlsl'
        self.shader.write_text(_SHADER, encoding='utf-8')
        self.draw = DrawRange(4, 3, 12, ['$style == 2', '!(ps == 101)'], 'Plain', None,
                              texture_refs={'FXMap': 'ResourceClip'})
        custom = DrawRange(4, 3, 12, ['$style == 2', 'ps == 101'], 'CustomShaderFinish', None)
        self.component = ComponentDef(4, draws=[custom, self.draw])
        parsed = ParsedMod(self.root, ini, {}, [], {}, {4: self.component}, {}, {})
        drop_shader_variant_draws(parsed.components, dropped_rows=parsed.shader_variants['dropped'])
        self.active = {'eiem_section': 'MaterialActive', 'eiem_float._SilkStockings': '0',
                       'eiem_float._UseSpecRampMap': '0'}
        self.obj = _Block(efmi_component=4, efmi_draw_count=3, efmi_draw_first=12,
                          efmi_mesh_name='Plain', efmi_texture_overrides_json=(
                              '{"FXMap":{"resource":"ResourceClip"}}'))
        self.obj.data = _Block()
        self.obj.data.polygons = [SimpleNamespace(material_index=1)]
        self.obj.data.loops = range(3)
        self.obj.data.uv_layers = {}
        self.obj.material_slots = [
            SimpleNamespace(material={'eiem_section': 'Other', 'eiem_float._SilkStockings': '1'}),
            SimpleNamespace(material=self.active),
        ]
        self.ctx = AdapterContext(self.root, None, None, parsed=parsed, extras={
            'export_objects': [self.obj],
            'cutout_plane_cache': {'ResourceClip': np.array([[0, 255]], dtype=np.uint8)},
        })

    def _diagnostic(self, capability):
        return next(d for d in _evidence(self.ctx)['diagnostics'] if d['capability'] == capability)

    def test_final_rgb_uses_directional_lobe_not_a_spec_ramp(self):
        row = self._diagnostic('light_angle_toon')
        self.assertEqual(row['tier'], 'unsupported')
        self.assertIn('anisotropic', row['effect_summary'])
        self.assertIn('SV_Target0.rgb axis widths: (0.31, 0.67)', row['evidence'])
        self.assertIn('_SilkStockings=0', row['evidence'])
        self.assertIn('MaterialActive', row['applied_fallback'])
        self.assertNotIn('bake_ramp', row['applied_fallback'])
        self.assertEqual(self.active['eiem_float._SilkStockings'], '0')

    def test_dead_helper_and_overwritten_lobe_are_not_evidence(self):
        for replacement in ('', 'rgb.xyz = sunDirection;'):
            with self.subTest(replacement=replacement):
                source = _SHADER.replace('rgb.xyz = finish', 'float3 unused = finish')
                if replacement:
                    source = _SHADER.replace(' + n));', ' + n)); ' + replacement)
                self.shader.write_text(source, encoding='utf-8')
                row = self._diagnostic('light_angle_toon')
                self.assertNotIn('anisotropic', row['effect_summary'])

    def test_equal_axis_widths_do_not_establish_directional_sheen(self):
        self.shader.write_text(_SHADER.replace('0.67', '0.31'), encoding='utf-8')
        self.assertNotIn('anisotropic', self._diagnostic('light_angle_toon')['effect_summary'])

    def test_native_stocking_switch_is_not_proof_of_equivalent_final_lighting(self):
        self.active['eiem_float._SilkStockings'] = '1'
        row = self._diagnostic('light_angle_toon')
        self.assertIn('_SilkStockings=1', row['evidence'])
        self.assertEqual(row['tier'], 'unsupported')
        self.assertIn('stocking albedo dye', row['why_not_exact'])

    def test_same_range_on_another_component_does_not_authorize_a_donor(self):
        self.obj['efmi_component'] = 8
        self.assertNotIn('MaterialActive', self._diagnostic('light_angle_toon')['applied_fallback'])

    def test_ambiguous_survivor_is_not_reported_as_a_material_match(self):
        self.component.draws.append(DrawRange(4, 3, 12, [], 'OtherIB', None))
        self.assertNotIn('MaterialActive', self._diagnostic('light_angle_toon')['applied_fallback'])

    def test_alpha_threshold_is_observed_on_the_selected_material(self):
        self.obj['efmi_cutout_applied'] = True
        self.active.update({'eiem_float._EnableAlphaTest': '1',
                            'eiem_float._AlphaClipThreshold': '0.4'})
        row = self._diagnostic('alpha_test')
        self.assertIn('_AlphaClipThreshold=0.4', row['applied_fallback'])
        self.assertIn('discard.threshold=1', row['evidence'])
        self.assertIn('t61.w=ResourceClip', row['evidence'])

    def test_clip_provenance_does_not_cross_resources(self):
        self.obj['efmi_texture_overrides_json'] = '{"FXMap":{"resource":"ResourceOther"}}'
        row = self._diagnostic('alpha_test')
        self.assertNotIn('t61.w=ResourceClip', row['evidence'])
        self.assertNotIn('no additional pixel cutout', row['applied_fallback'])

    def test_no_pixel_bake_does_not_claim_a_threshold_or_exactness(self):
        row = self._diagnostic('alpha_test')
        self.assertEqual(row['tier'], 'approximate')
        self.assertIn('no additional pixel cutout', row['applied_fallback'])
        self.assertNotIn('_AlphaClipThreshold', row['applied_fallback'])
