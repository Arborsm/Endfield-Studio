"""Regression coverage for baking an EFMI inverse atlas transform into UV0."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from studio.pipeline.efmi.atlas_uv import assign_inverse_atlas_uv
from studio.pipeline.efmi.model import ComponentDef, DrawRange, IniSection, ParsedMod, ResourceDef


class InverseAtlasUvTest(unittest.TestCase):
    def test_reference_flow_requires_matching_guard_and_split_normal(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'patch.hlsl').write_text(
                'cbuffer InverseAtlasTransform : register(b12) { float4 InverseUV; };\n'
                'RWStructuredBuffer<uint4> PatchedWindow : register(u3);\n'
                'if (id.x == 10) { row = asuint(float4(old.xy * InverseUV.xy, '
                'old.zw * InverseUV.xy + InverseUV.zw)); }\n'
            )
            sections = [
                IniSection('CustomShaderUv', {'cs': 'patch.hlsl', 'dispatch': '1, 1, 1'},
                           source_ini=root / 'mod.ini'),
                IniSection('CommandListConstants', lines=[
                    'if $mode == 0', 'cs-cb12 = reference ResourceAtlas', 'endif',
                ]),
                IniSection('ResourceAtlas', {'data': '2 3 0.5 -0.5'}),
                IniSection('CommandListTextures', lines=[
                    'if $mode == 0', 'if $variant', 'ps-t17 = ResourceDiffuse',
                    'else', 'ps-t17 = ResourceAlt', 'endif',
                    'ps-t18 = ResourceLight', 'ps-t19 = ResourceNormal', 'endif',
                ]),
                IniSection('CommandListApplyUv', lines=[
                    'run = CommandListConstants', 'cs-u3 = reference ResourcePatched',
                    'run = CustomShaderUv', 'if $applied', 'ResourceVs = copy ResourcePatched',
                    'vs-cb3 = reference ResourceVs', 'run = CommandListTextures', 'endif',
                ]),
                IniSection('CommandListDraw', lines=[
                    'if $piece', '$mode = 0', 'run = CommandListApplyUv',
                    'if $applied', 'ps-t17 = ResourceOverlay',
                    'ps-t115 = reference ps-t17', 'endif', 'endif',
                ]),
            ]
            draws = [
                DrawRange(3, 9, 0, ['$piece'], 'part', None,
                          texture_refs={'NormalMap': 'ResourceNormal'}),
                DrawRange(3, 9, 9, ['$other'], 'other', None,
                          texture_refs={'NormalMap': 'ResourceNormal'}),
                DrawRange(3, 9, 18, ['$piece'], 'atlas', None,
                          texture_refs={'NormalMap': 'ResourceAtlasNormal'}),
                DrawRange(
                    3, 9, 27, ['$piece'], 'diffuse', None,
                    texture_refs={
                        'Diffuse': 'ResourceDiffuse',
                        'NormalMap': 'BadNormal',
                        'LightMap': 'BadLight',
                    },
                ),
            ]
            resources = {
                name: ResourceDef(name)
                for name in (
                    'ResourceDiffuse',
                    'ResourceAlt',
                    'ResourceLight',
                    'ResourceNormal',
                    'ResourceOverlay',
                )
            }
            parsed = ParsedMod(root, root / 'mod.ini', {}, sections, resources,
                               {3: ComponentDef(3, draws=draws)}, {}, {},
                               all_sections=sections)
            assign_inverse_atlas_uv(parsed)
            self.assertEqual(draws[0].inverse_atlas_uv, (2.0, 3.0, 0.5, -0.5))
            self.assertIsNone(draws[1].inverse_atlas_uv)
            self.assertIsNone(draws[2].inverse_atlas_uv)
            self.assertEqual(draws[3].inverse_atlas_uv, (2.0, 3.0, 0.5, -0.5))
            self.assertEqual(draws[3].texture_refs['Diffuse'], 'ResourceOverlay')
            self.assertEqual(draws[3].texture_refs['NormalMap'], 'ResourceNormal')
            self.assertEqual(draws[3].texture_refs['LightMap'], 'ResourceLight')
