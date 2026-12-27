"""Unit tests for the three-mod root-cause fixes (v1.1.3).

Covers:
- 1A: shadow/depth-only pass guards (``rt_width == rt_height``,
  ``*->Format == DXGI_FORMAT_D16_UNORM``) prune shadow-pass draws.
- 1B: native VB0 stride=40 / VB2 stride=32 buffer decoding.
- 2A: cross-namespace ``$\\NS\\var`` assignment tracking so indirect
  ``drawindexedinstanced = $var, ...`` submissions constant-fold.
- 2B: ``ps-t112 = <mask>`` mixed-transparency binds mark the following
  draws TTL with the mask attached.
- 2C: sibling INIs registering a different ``$object_guid`` stay isolated.
- 3A: a fully commented-out ``Callback_Component_DrawCustom`` combined with
  a ``handling = skip`` draw chain hides the component instead of passing
  vanilla geometry through.
"""
import struct
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from studio.pipeline.efmi.buffers import load_mesh_buffers
from studio.pipeline.efmi.command_parser import _is_shadow_only_guard
from studio.pipeline.efmi.command_parser import _substitute_draw_vars
from studio.pipeline.efmi.component_scan import discover_component_entrypoints
from studio.pipeline.efmi.model import IniSection
from studio.pipeline.efmi.model import ResourceDef
from studio.pipeline.efmi.parser import _collect_secondary_ini_sections
from studio.pipeline.efmi.parser import _ini_object_guid
from studio.pipeline.efmi.parser import parse_mod


class ShadowGuardTests(unittest.TestCase):
    def test_shadow_guards(self):
        self.assertTrue(_is_shadow_only_guard('o0 === null'))
        self.assertTrue(_is_shadow_only_guard('rt_width == rt_height'))
        self.assertTrue(
            _is_shadow_only_guard('od->Format == DXGI_FORMAT_D16_UNORM')
        )
        self.assertTrue(
            _is_shadow_only_guard(
                '$enabled == 1 && od->Format == DXGI_FORMAT_D16_UNORM'
            )
        )

    def test_non_shadow_guards(self):
        self.assertFalse(_is_shadow_only_guard('rt_width != rt_height'))
        self.assertFalse(_is_shadow_only_guard('o0 !== null'))
        # Negated D16 conjuncts assert the *colour* pass (elif composition).
        self.assertFalse(
            _is_shadow_only_guard(
                '!(od->Format == DXGI_FORMAT_D16_UNORM) && '
                'o0->Format == DXGI_FORMAT_R11G11B10_FLOAT'
            )
        )
        self.assertFalse(
            _is_shadow_only_guard(
                'o0->Format == DXGI_FORMAT_R11G11B10_FLOAT'
            )
        )
        self.assertFalse(_is_shadow_only_guard('$swapkey0 == 0'))


class CrossNamespaceVariableTests(unittest.TestCase):
    def test_namespaced_assignment_resolves_leaf_tokens(self):
        variables = {'\\NS\\draw_count': 564, '\\NS\\draw_start': 385512}
        out = _substitute_draw_vars(
            'drawindexedinstanced = $draw_count, $instance_count, '
            '$draw_start, $draw_base, $first_instance',
            variables,
            'NS',
        )
        self.assertEqual(
            out,
            'drawindexedinstanced = 564, $instance_count, '
            '385512, $draw_base, $first_instance',
        )

    def test_unique_leaf_suffix_match_without_namespace(self):
        variables = {'\\NS\\draw_count': 564}
        out = _substitute_draw_vars(
            'drawindexed = $draw_count, 0, 0', variables, None
        )
        self.assertEqual(out, 'drawindexed = 564, 0, 0')

    def test_ambiguous_leaf_is_not_substituted(self):
        variables = {'\\A\\v': 1, '\\B\\v': 2}
        out = _substitute_draw_vars('drawindexed = $v, 0, 0', variables, 'C')
        self.assertEqual(out, 'drawindexed = $v, 0, 0')

    def test_namespaced_token_prefers_exact_key(self):
        variables = {'\\NS\\v': 7, 'v': 3}
        out = _substitute_draw_vars(
            'drawindexed = $\\NS\\v, 0, 0', variables, None
        )
        self.assertEqual(out, 'drawindexed = 7, 0, 0')


class Stride32BlendTests(unittest.TestCase):
    def test_stride40_positions_and_stride32_blend(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rows = struct.pack(
                '<20f',
                1, 2, 3, 0, 1, 0, .5, .5, .5, 1,
                4, 5, 6, 0, 0, 1, .1, .2, .3, -1,
            )
            blend = struct.pack(
                '<4f4I', .6, .3, .1, 0.0, 325, 324, 326, 323
            ) + struct.pack(
                '<4f4I', 1.0, 0, 0, 0, 340, 0, 0, 0
            )
            resources = {}
            for name, stride, fmt, data in [
                ('ib', 2, 'R16_UINT', struct.pack('<3H', 0, 1, 0)),
                ('vb0', 40, None, rows),
                ('vb1', 16, None, struct.pack('<8f', 0, 0, 1, 1, 0, 0, 0, 0)),
                ('vb2', 32, None, blend),
            ]:
                filename = name + '.buf'
                (root / filename).write_bytes(data)
                resources[name] = ResourceDef(name, filename, stride, fmt)
            result = load_mesh_buffers(
                root,
                SimpleNamespace(resources=resources),
                {name: name for name in resources},
            )
            np.testing.assert_array_equal(
                result['positions'], [[1, 2, 3], [4, 5, 6]]
            )
            np.testing.assert_array_equal(
                result['normals'], [[0, 1, 0], [0, 0, 1]]
            )
            np.testing.assert_allclose(
                result['weights'], [[.6, .3, .1, 0], [1, 0, 0, 0]]
            )
            np.testing.assert_array_equal(
                result['blend_indices'], [[325, 324, 326, 323], [340, 0, 0, 0]]
            )
            self.assertEqual(result['blend_indices'].dtype, np.uint16)
            self.assertEqual(result['blend_mode'], 'float32x4+u32index4')


class EmptyCallbackSkipTests(unittest.TestCase):
    def _entry(self, extra_runs):
        return IniSection('TextureOverride_EntryPoint_Component13', lines=[
            'hash = 5639e0f6',
            'match_index_count = 474',
            'if $mod_enabled && DRAW_TYPE == 4',
            r'    $\EFMIv1\component_id = 13',
            r'    $\EFMIv1\skip_skeleton_override = 1',
            r'    CommandList\EFMIv1\Callback_Component_DrawCustom = '
            'ref CommandList_Draw_Component13',
            *[f'    run = {r}' for r in extra_runs],
            'endif',
        ])

    def test_empty_callback_with_skip_initializer_is_hidden(self):
        entry = self._entry(['CommandList_Component_DrawInstances'])
        initializer = IniSection('CommandList_Component_DrawInstances', lines=[
            'handling = skip',
            r'$\EFMIv1\component_count = $component_count',
            r'run = CommandList\EFMIv1\Component_ReadConfig',
        ])
        callback = IniSection('CommandList_Draw_Component13', lines=[
            '; No matching objects found for this component in Blender.',
            ';run = CommandList\\EFMIv1\\OverrideTextures',
            ';drawindexed = INDEX_COUNT, FIRST_INDEX, 0',
        ])
        components, _ = discover_component_entrypoints(
            [entry, initializer, callback]
        )
        self.assertFalse(components[13].texture_only_passthrough)

    def test_empty_callback_without_skip_is_passthrough(self):
        entry = self._entry(['CommandList_Component_DrawInstances'])
        initializer = IniSection('CommandList_Component_DrawInstances', lines=[
            r'run = CommandList\EFMIv1\Component_ReadConfig',
        ])
        callback = IniSection('CommandList_Draw_Component13', lines=[
            ';drawindexed = INDEX_COUNT, FIRST_INDEX, 0',
        ])
        components, _ = discover_component_entrypoints(
            [entry, initializer, callback]
        )
        self.assertTrue(components[13].texture_only_passthrough)


class ObjectGuidIsolationTests(unittest.TestCase):
    def test_foreign_object_ini_is_excluded(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            primary = root / 'main.ini'
            primary.write_text(
                '[Constants]\nglobal $object_guid = 245997\n\n'
                '[TextureOverride_EntryPoint_Component0]\n'
                'hash = aaaa\nmatch_index_count = 10\n',
                encoding='utf-8',
            )
            foreign = root / 'other.ini'
            foreign.write_text(
                '[Constants]\nglobal $object_guid = 169596\n\n'
                '[TextureOverride_EntryPoint_Component0]\n'
                'hash = bbbb\nmatch_index_count = 20\n\n'
                '[CommandList_Draw_Component0]\n'
                'drawindexed = 3, 0, 0\n',
                encoding='utf-8',
            )
            helper = root / 'helper.ini'
            helper.write_text(
                'namespace = HelperNS\n\n[Constants]\nglobal $x = 1\n',
                encoding='utf-8',
            )
            from studio.pipeline.efmi.ini_parser import parse_ini

            _pk, primary_sections = parse_ini(primary)
            guid = _ini_object_guid(primary_sections)
            self.assertEqual(guid, 245997)
            secondary = _collect_secondary_ini_sections(root, primary, guid)
            names = [s.name for s in secondary]
            self.assertNotIn('CommandList_Draw_Component0', names)
            self.assertIn('Constants', names)
            # Only the helper's Constants survives.
            self.assertEqual(len(names), 1)

    def test_same_guid_ini_is_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            primary = root / 'main.ini'
            primary.write_text(
                '[Constants]\nglobal $object_guid = 7\n',
                encoding='utf-8',
            )
            sibling = root / 'part.ini'
            sibling.write_text(
                '[Constants]\nglobal $object_guid = 7\n\n'
                '[CommandList_Draw_Component0]\n'
                'drawindexed = 3, 0, 0\n',
                encoding='utf-8',
            )
            from studio.pipeline.efmi.ini_parser import parse_ini

            _pk, primary_sections = parse_ini(primary)
            secondary = _collect_secondary_ini_sections(
                root, primary, _ini_object_guid(primary_sections)
            )
            self.assertIn(
                'CommandList_Draw_Component0',
                [s.name for s in secondary],
            )


_PRIMARY_INI = """\
[Constants]
global $object_guid = 111
global $mod_enabled = 1
global $outer = 1
global $enabled = 1

[Key$outer]
key = VK_F8
type = cycle
$outer = 0,1

[TextureOverride_EntryPoint_Component0]
hash = f00dcafe
match_index_count = 40000
if $mod_enabled && DRAW_TYPE == 4
    $\\EFMIv1\\component_id = 0
    CommandList\\EFMIv1\\Callback_Component_DrawCustom = ref CommandList_Draw_Component0
endif

[Resource_Component0_IB]
filename = meshes/c0_ib.buf
[Resource_Component0_VB0]
stride = 16
filename = meshes/c0_vb0.buf
[Resource_Component0_VB1]
filename = meshes/c0_vb1.buf
[Resource_Component0_VB2]
stride = 16
filename = meshes/c0_vb2.buf
[Resource_Component0_Diffuse]
filename = tex/diffuse.dds

[CommandList_Draw_Component0]
ib = ref Resource_Component0_IB
vb0 = ref Resource_Component0_VB0
vb1 = ref Resource_Component0_VB1
vb2 = ref Resource_Component0_VB2
ps-t0 = Resource_Component0_Diffuse
if rt_width == rt_height
    drawindexed = 30000, 1000, 0
    run = CommandList\\NS\\Draw
endif
if rt_width != rt_height
    drawindexed = 30000, 1000, 0
endif
if $outer == 1
    run = CommandList\\NS\\Bind
    $\\NS\\part_id = 1
    $\\NS\\draw_count = 999
    $\\NS\\draw_start = 5000
    $\\NS\\draw_base = 0
    $\\NS\\instance_count = INSTANCE_COUNT
    $\\NS\\first_instance = FIRST_INSTANCE
    run = CommandList\\NS\\Draw
    run = CommandList\\NS\\Restore
endif
"""

_HELPER_INI = """\
namespace = NS

[Constants]
global $enabled = 1
global $grey_opacity_scale = 0.5

[ResourceMask]
filename = res/Mask.dds
[ResourceSavedMask]

[CommandListBind]
ResourceSavedMask = ref ps-t112
$route_active = 1
if $enabled == 1
    ps-t112 = ResourceMask
endif

[CommandListRestore]
if $route_active == 1
    ps-t112 = ref ResourceSavedMask
endif

[CommandListDraw]
if $enabled == 1
    if od->Format == DXGI_FORMAT_D16_UNORM
        run = CommandListDrawWhiteShadow
    elif o0->Format == DXGI_FORMAT_R11G11B10_FLOAT
        run = CommandListSubmit
    else
        run = CommandListSubmit
    endif
else
    run = CommandListSubmit
endif

[CommandListSubmit]
drawindexedinstanced = $draw_count, $instance_count, $draw_start, $draw_base, $first_instance

[CommandListDrawWhiteShadow]
ib = ref Resource_Component0_IB
drawindexed = 564, 200, 0
"""


_HELPER_INI_T118 = """\
namespace = NS

[Constants]
global $enabled = 1

[ResourceMask]
filename = res/Mask.dds
[ResourceSavedMask]
[ResourcePart05Depth]

[CommandListBind]
ResourceSavedMask = ref ps-t118
$route_active = 1
if $enabled == 1
    ps-t118 = ResourceMask
endif

[CommandListRestore]
if $route_active == 1
    ps-t118 = ref ResourceSavedMask
endif

[CommandListDraw]
if $enabled == 1
    if $part_id == 5
        ps-t117 = ref ResourcePart05Depth
    endif
    run = CommandListSubmit
else
    run = CommandListSubmit
endif

[CommandListSubmit]
drawindexed = $draw_count, $draw_start, $draw_base
"""


class MixedTransparencyPipelineTests(unittest.TestCase):
    def _build_mod(self, tmp: str) -> Path:
        root = Path(tmp)
        (root / 'main.ini').write_text(_PRIMARY_INI, encoding='utf-8')
        (root / 'helper.ini').write_text(_HELPER_INI, encoding='utf-8')
        return root

    def test_shadow_and_screen_passes_split(self):
        with tempfile.TemporaryDirectory() as tmp:
            parsed = parse_mod(self._build_mod(tmp))
            comp = parsed.components[0]
            direct = [
                d for d in comp.draws if (d.first, d.count) == (1000, 30000)
            ]
            # Only the ``rt_width != rt_height`` (colour pass) copy survives.
            self.assertEqual(len(direct), 1)
            self.assertEqual(list(direct[0].conditions), [])
            # The white-shadow helper draw is never emitted.
            self.assertFalse(
                any(d.first == 200 and d.count == 564 for d in comp.draws)
            )

    def test_indirect_submit_with_mask(self):
        with tempfile.TemporaryDirectory() as tmp:
            parsed = parse_mod(self._build_mod(tmp))
            comp = parsed.components[0]
            submitted = [
                d for d in comp.draws if (d.first, d.count) == (5000, 999)
            ]
            # Exactly one deduplicated submit (elif/else submit arms and the
            # !$enabled arm collapse/fold away).
            self.assertEqual(len(submitted), 1)
            draw = submitted[0]
            self.assertTrue(draw.ttl)
            self.assertEqual(draw.ttl_mask_channel, 0)
            self.assertAlmostEqual(float(draw.ttl_alpha), 0.5)
            self.assertEqual(draw.texture_refs.get('Mask'), 'ResourceMask')
            self.assertIn('$outer == 1', list(draw.conditions))

    def test_unsaved_high_slot_does_not_mark_an_opaque_draw_as_transparent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ini = _PRIMARY_INI.replace(
                'if rt_width != rt_height',
                'run = CommandListEffectData\nif rt_width != rt_height',
            )
            ini += (
                '\n[CommandListEffectData]\nps-t108 = ResourceEffectData\n'
                '[ResourceEffectData]\nfilename = res/effect.dds\n'
            )
            (root / 'main.ini').write_text(ini, encoding='utf-8')
            (root / 'helper.ini').write_text(_HELPER_INI, encoding='utf-8')
            draws = parse_mod(root).components[0].draws
            opaque = next(draw for draw in draws if draw.first == 1000)
            self.assertFalse(opaque.ttl)
            self.assertNotIn('Mask', opaque.texture_refs)

    def test_t118_mask_survives_depth_peel_reference(self):
        # ArdeliaMixed-style capture: mask binds to ``ps-t118`` while the Draw
        # helper internally feeds ``ps-t117 = ref ResourcePart05Depth``. The
        # depth-peel reference must neither clear the pending mask nor be
        # mistaken for a restore.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'main.ini').write_text(_PRIMARY_INI, encoding='utf-8')
            (root / 'helper.ini').write_text(_HELPER_INI_T118, encoding='utf-8')
            parsed = parse_mod(root)
            comp = parsed.components[0]
            submitted = [
                d for d in comp.draws if (d.first, d.count) == (5000, 999)
            ]
            self.assertEqual(len(submitted), 1)
            draw = submitted[0]
            self.assertTrue(draw.ttl)
            self.assertEqual(draw.texture_refs.get('Mask'), 'ResourceMask')


class ResourceAliasAndVb3FallbackTests(unittest.TestCase):
    def test_direct_resource_assignment_resolves_deform_rwbuffer(self):
        from studio.pipeline.blender.reconstruct import effective_draw_resources

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            parsed = SimpleNamespace(
                resources={
                    'ResourceDeformPos': ResourceDef(
                        name='ResourceDeformPos', type='RWBuffer'
                    ),
                    'ResourceOtherRW': ResourceDef(
                        name='ResourceOtherRW', type='RWBuffer'
                    ),
                    'ResourceRealPos': ResourceDef(
                        name='ResourceRealPos',
                        type='Buffer',
                        filename='Meshes/pos.buf',
                        stride=16,
                    ),
                },
                all_sections=[
                    IniSection(
                        name='CommandListDeform',
                        lines=[
                            'ResourceDeformPos = ResourceOtherRW',
                            'ResourceDeformPos = ResourceRealPos',
                            'ResourceDeformPos = null',
                            'ResourceDeformPos = copy cs-u0',
                            'ResourceDeformPos = ResourceRealPos->Region(0, 16)',
                            'ResourceDeformPos = ResourceDeformPos',
                        ],
                    )
                ],
                sections=[],
            )
            comp = SimpleNamespace(component_id=4, resources={})
            draw = SimpleNamespace(
                first=0,
                count=0,
                resources={
                    'ib': 'ResourceRealPos',
                    'vb0': 'ResourceDeformPos',
                },
            )
            eff = effective_draw_resources(root, parsed, comp, draw)
            self.assertEqual(eff['vb0'], 'ResourceRealPos')

    def test_fileless_vb0_falls_back_to_file_backed_vb3(self):
        from studio.pipeline.blender.reconstruct import effective_draw_resources

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            parsed = SimpleNamespace(
                resources={
                    'ResourceDeformPos': ResourceDef(
                        name='ResourceDeformPos', type='RWBuffer'
                    ),
                    'ResourceRestPos': ResourceDef(
                        name='ResourceRestPos',
                        type='Buffer',
                        filename='Meshes/rest.buf',
                        stride=16,
                    ),
                },
                all_sections=[],
                sections=[],
            )
            comp = SimpleNamespace(component_id=4, resources={})
            draw = SimpleNamespace(
                first=0,
                count=0,
                resources={
                    'vb0': 'ResourceDeformPos',
                    'vb3': 'ResourceRestPos',
                },
            )
            eff = effective_draw_resources(root, parsed, comp, draw)
            self.assertEqual(eff['vb0'], 'ResourceRestPos')


class FourModFixRegressionTests(unittest.TestCase):
    def test_single_line_modulo_panel_cycle_domain(self):
        from studio.pipeline.efmi.panel_cycles import panel_cycle_domains

        sections = [
            IniSection(
                name='CommandListCycleDiffuse',
                lines=['$ln_diffuse = ($ln_diffuse + 1) % 3'],
            ),
            IniSection(
                name='CommandListCycleToggle',
                lines=['$ln_flag = (1 + $ln_flag) % 2'],
            ),
        ]
        self.assertEqual(
            panel_cycle_domains(sections),
            {'$ln_diffuse': (0, 2), '$ln_flag': (0, 1)},
        )

    def test_nested_draw_free_texture_branches_and_restore_reset(self):
        from studio.pipeline.efmi.parser import parse_mod

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ('d0.dds', 'd1.dds', 'd0t.dds', 'd1t.dds', 's1.dds', 's2.dds'):
                (root / name).write_bytes(b'DDS ')
            ini = (
                '[Constants]\n'
                'global $object_guid = 999\n'
                'global $mod_enabled = 1\n'
                'global persist $trans = 0\n'
                'global persist $diff = 0\n'
                'global persist $svar = 0\n'
                '[CommandListCycleTrans]\n'
                '$trans = ($trans + 1) % 2\n'
                '[CommandListCycleDiff]\n'
                '$diff = ($diff + 1) % 2\n'
                '[CommandListCycleSvar]\n'
                '$svar = ($svar + 1) % 2\n'
                '[Resource_IB]\nfilename = ib.buf\n'
                '[Resource_D0]\nfilename = d0.dds\n'
                '[Resource_D1]\nfilename = d1.dds\n'
                '[Resource_D0T]\nfilename = d0t.dds\n'
                '[Resource_D1T]\nfilename = d1t.dds\n'
                '[Resource_S1]\nfilename = s1.dds\n'
                '[Resource_S2]\nfilename = s2.dds\n'
                '[TextureOverride_Component0]\n'
                'hash = 12345678\n'
                'match_index_count = 100\n'
                'if $mod_enabled && DRAW_TYPE == 4\n'
                '    $\\EFMIv1\\component_id = 0\n'
                '    CommandList\\EFMIv1\\Callback_Component_DrawCustom = ref CommandList_Draw_Component0\n'
                'endif\n'
                '[CommandList_Draw_Component0]\n'
                'ib = Resource_IB\n'
                'if $svar == 0\n'
                '    ps-t0 = ref Resource_S1\n'
                'else\n'
                '    ps-t0 = ref Resource_S2\n'
                'endif\n'
                'drawindexed = 60, 0, 0\n'
                'run = RestoreInitialTextures\n'
                'if $trans == 0\n'
                '    if $diff == 0\n'
                '        ps-t0 = ref Resource_D0\n'
                '    else\n'
                '        ps-t0 = ref Resource_D1\n'
                '    endif\n'
                'else\n'
                '    if $diff == 0\n'
                '        ps-t0 = ref Resource_D0T\n'
                '    else\n'
                '        ps-t0 = ref Resource_D1T\n'
                '    endif\n'
                'endif\n'
                'drawindexed = 40, 60, 0\n'
            )
            (root / 'mod.ini').write_text(ini, encoding='utf-8')
            parsed = parse_mod(root)
            draws = parsed.components[0].draws
            self.assertEqual(len(draws), 2)
            # First draw keeps its own 2 variants.
            self.assertEqual(draws[0].texture_refs.get('Diffuse'), 'Resource_S1')
            self.assertEqual(
                set(v['Diffuse'] for v in draws[0].color_bindings.values()),
                {'Resource_S1', 'Resource_S2'},
            )
            # Second draw keeps default D0, all 4 nested variants, and NO S1/S2 leak.
            self.assertEqual(draws[1].texture_refs.get('Diffuse'), 'Resource_D0')
            self.assertEqual(
                set(v['Diffuse'] for v in draws[1].color_bindings.values()),
                {'Resource_D0', 'Resource_D1', 'Resource_D0T', 'Resource_D1T'},
            )
            self.assertEqual(len(draws[1].color_bindings), 4)

    def test_glow_override_survives_output_replacement(self):
        from unittest.mock import patch
        from studio.pipeline.blender.export import textures

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            output = root / 'out'
            output.mkdir()
            pixels = np.full((4, 4, 4), 255, dtype=np.uint8)
            pixels[0, 0, 3] = 0
            (root / 'glow.dds').write_bytes(textures.rgba8_unorm_dds(pixels, srgb=True))
            from studio.pipeline.blender.export.branch_coverage import bound_texture
            inputs = {}
            with patch.object(textures, '_find_texconv', return_value=None):
                spec, _ = textures.material_texture_overrides(
                    {'textures': {'GlowMap': {'path': 'glow.dds'}}},
                    {'eiem_texture._EmissionMap': 'original.dds'}, root, output, inputs=inputs,
                )
                variant_inputs = {}
                variant = textures.prepare_material_texture(
                    root / 'glow.dds', 'Emissive', '_EmissionMap', output, [], variant_inputs,
                )
            self.assertEqual(variant, spec['_EmissionMap'])
            self.assertEqual(variant_inputs, inputs)
            self.assertEqual(bound_texture({'eiem_texture._EmissionMap': variant}, 'Emissive', inputs),
                             str(root / 'glow.dds'))
            output.rename(root / 'previous')
            output.mkdir()
            baked = textures._decode_rgba(Path(spec['_EmissionMap']))
            self.assertIsNotNone(baked)
            self.assertEqual(tuple(baked[0, 0]), (0, 0, 0, 255))
            self.assertEqual(tuple(baked[1, 1]), (255, 255, 255, 255))

    def test_bake_alpha_masked_emissive_premultiplies_rgb(self):
        import numpy as np
        from studio.pipeline.blender.export.textures import (
            _decode_rgba,
            bake_alpha_masked_emissive,
            rgba8_unorm_dds,
        )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            img = np.zeros((4, 4, 4), dtype=np.uint8)
            # Transparent pixels carry unmasked white RGB (must be masked to 0).
            img[..., :3] = 200
            img[..., 3] = 0
            # One pixel is fully opaque red (must stay bright red).
            img[0, 0] = [255, 20, 10, 255]
            src = root / 'GlowMap_test.dds'
            src.write_bytes(rgba8_unorm_dds(img, srgb=True))
            baked_path, note = bake_alpha_masked_emissive(
                src, root / 'cache', compress_bc7=False
            )
            self.assertIsNotNone(note)
            out = _decode_rgba(Path(baked_path))
            self.assertIsNotNone(out)
            self.assertEqual(tuple(out[0, 0]), (255, 20, 10, 255))
            self.assertEqual(tuple(out[2, 2]), (0, 0, 0, 255))

    def test_local_bone_indices_remap_to_component_offset(self):
        import json
        import sys
        import types
        from studio.pipeline.blender import bone_names

        class _FakeGroup:
            def __init__(self, name, index):
                self.name = name
                self.index = index

        class _FakeObj(dict):
            def __init__(self, cid, groups):
                super().__init__(efmi_component=cid)
                self.type = 'MESH'
                self.name = f'C{cid}_mesh'
                self.vertex_groups = groups

        obj_c14 = _FakeObj(
            14, [_FakeGroup('vg_0', 0), _FakeGroup('vg_1', 1)]
        )
        saved_scene = {}
        fake_bpy = types.SimpleNamespace(
            data=types.SimpleNamespace(objects=[obj_c14]),
            context=types.SimpleNamespace(scene=saved_scene),
            ops=types.SimpleNamespace(
                wm=types.SimpleNamespace(save_as_mainfile=lambda **kw: None)
            ),
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            slot_map = {
                'components': {
                    '0': {
                        'offset': 0,
                        'count': 2,
                        'slots': {
                            '0': {'local_index': 0, 'path': 'Root/Pelvis', 'leaf': 'Pelvis'},
                            '1': {'local_index': 1, 'path': 'Root/Leg', 'leaf': 'Leg'},
                        },
                    },
                    '14': {
                        'offset': 4096,
                        'count': 2,
                        'local_bone_indices': True,
                        'slots': {
                            '4096': {'local_index': 0, 'path': 'Root/EyeL', 'leaf': 'EyeL'},
                            '4097': {'local_index': 1, 'path': 'Root/EyeR', 'leaf': 'EyeR'},
                        },
                    },
                }
            }
            map_path = root / 'map.json'
            map_path.write_text(json.dumps(slot_map), encoding='utf-8')
            old_bpy = sys.modules.get('bpy')
            sys.modules['bpy'] = fake_bpy
            try:
                bone_names.main([str(map_path), str(root / 'out.blend')])
            finally:
                if old_bpy is None:
                    sys.modules.pop('bpy', None)
                else:
                    sys.modules['bpy'] = old_bpy
        self.assertEqual([g.name for g in obj_c14.vertex_groups], ['EyeL', 'EyeR'])
        self.assertEqual(
            json.loads(obj_c14['efmi_vertex_group_bone_slots_json']),
            {'EyeL': 4096, 'EyeR': 4097},
        )
        self.assertEqual(
            json.loads(obj_c14['efmi_vertex_group_bone_components_json']),
            {'EyeL': 14, 'EyeR': 14},
        )

    def test_fast_pipeline_local_bone_indices_remap_to_component_offset(self):
        import json
        import sys
        import types
        from studio.pipeline.blender import fast_pipeline

        class _FakeGroup:
            def __init__(self, name, index):
                self.name = name
                self.index = index

        class _FakeObj(dict):
            def __init__(self, cid, groups):
                super().__init__(efmi_component=cid)
                self.type = 'MESH'
                self.name = f'C{cid}_mesh'
                self.vertex_groups = groups

        obj_c14 = _FakeObj(
            14, [_FakeGroup('vg_0', 0), _FakeGroup('vg_1', 1)]
        )
        saved_scene = {}
        fake_bpy = types.SimpleNamespace(
            data=types.SimpleNamespace(objects=[obj_c14]),
            context=types.SimpleNamespace(scene=saved_scene),
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            slot_map = {
                'components': {
                    '0': {
                        'offset': 0,
                        'count': 2,
                        'slots': {
                            '0': {'local_index': 0, 'path': 'Root/ArmRibbon0', 'leaf': 'ArmRibbon0'},
                            '1': {'local_index': 1, 'path': 'Root/ArmRibbon1', 'leaf': 'ArmRibbon1'},
                        },
                    },
                    '14': {
                        'offset': 4096,
                        'count': 2,
                        'local_bone_indices': True,
                        'slots': {
                            '4096': {'local_index': 0, 'path': 'Root/EyeL', 'leaf': 'EyeL'},
                            '4097': {'local_index': 1, 'path': 'Root/EyeR', 'leaf': 'EyeR'},
                        },
                    },
                }
            }
            map_path = root / 'map.json'
            map_path.write_text(json.dumps(slot_map), encoding='utf-8')
            old_bpy = sys.modules.get('bpy')
            old_fp_bpy = getattr(fast_pipeline, 'bpy', None)
            sys.modules['bpy'] = fake_bpy
            fast_pipeline.bpy = fake_bpy
            try:
                fast_pipeline._apply_bone_names_in_memory(map_path)
            finally:
                if old_bpy is None:
                    sys.modules.pop('bpy', None)
                else:
                    sys.modules['bpy'] = old_bpy
                fast_pipeline.bpy = old_fp_bpy
        self.assertEqual([g.name for g in obj_c14.vertex_groups], ['EyeL', 'EyeR'])
        self.assertEqual(
            json.loads(obj_c14['efmi_vertex_group_bone_slots_json']),
            {'EyeL': 4096, 'EyeR': 4097},
        )
        self.assertEqual(
            json.loads(obj_c14['efmi_vertex_group_bone_components_json']),
            {'EyeL': 14, 'EyeR': 14},
        )

    def test_replay_external_draws_applies_draw_free_texture_helpers(self):
        from studio.pipeline.efmi.parser import parse_mod

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Minimal valid BC7_UNORM_SRGB / BC7_UNORM / BC5_UNORM DDS headers not needed;
            # slot-based ps-t0/ps-t1/ps-t2 inside a helper are always classified.
            for name in ('bad.dds', 'd1.dds', 'n1.dds', 'd2.dds', 'n2.dds'):
                (root / name).write_bytes(b'DDS ')
            ini = (
                '[Constants]\n'
                'global $object_guid = 888\n'
                'global $mod_enabled = 1\n'
                'global $v008 = 0\n'
                '[Resource_IB]\nfilename = ib.buf\n'
                '[Resource_Bad]\nfilename = bad.dds\n'
                '[Resource_D1]\nfilename = d1.dds\n'
                '[Resource_N1]\nfilename = n1.dds\n'
                '[Resource_D2]\nfilename = d2.dds\n'
                '[Resource_N2]\nfilename = n2.dds\n'
                '[TextureOverride_Component0]\n'
                'hash = 87654321\n'
                'match_index_count = 100\n'
                'if $mod_enabled && DRAW_TYPE == 4\n'
                '    $\\EFMIv1\\component_id = 0\n'
                '    CommandList\\EFMIv1\\Callback_Component_DrawCustom = ref CommandList_Draw_Component0\n'
                'endif\n'
                '[CommandList_Draw_Component0]\n'
                'ib = ref Resource_IB\n'
                'ps-t0 = ref Resource_Bad\n'
                'run = CommandList_External\n'
                '[CommandList_Helper1]\n'
                'if $v008 == 1\n'
                '    ps-t0 = ref Resource_D1\n'
                '    ps-t1 = ref Resource_N1\n'
                'elif $v008 == 2\n'
                '    ps-t0 = ref Resource_D1\n'
                '    ps-t1 = ref Resource_N1\n'
                'endif\n'
                '[CommandList_Helper2]\n'
                'if $v008 == 1\n'
                '    ps-t0 = ref Resource_D2\n'
                '    ps-t1 = ref Resource_N2\n'
                'elif $v008 == 2\n'
                '    ps-t0 = ref Resource_D2\n'
                '    ps-t1 = ref Resource_N2\n'
                'endif\n'
                '[CommandList_External]\n'
                'run = CommandList_Helper1\n'
                'drawindexed = 60, 0, 0\n'
                'run = CommandList_Helper2\n'
                'drawindexed = 40, 60, 0\n'
            )
            (root / 'mod.ini').write_text(ini, encoding='utf-8')
            parsed = parse_mod(root)
            draws = parsed.components[0].draws
            self.assertEqual(len(draws), 2)
            self.assertEqual(draws[0].texture_refs.get('Diffuse'), 'Resource_D1')
            self.assertEqual(draws[0].texture_refs.get('NormalMap'), 'Resource_N1')
            self.assertEqual(draws[1].texture_refs.get('Diffuse'), 'Resource_D2')
            self.assertEqual(draws[1].texture_refs.get('NormalMap'), 'Resource_N2')


if __name__ == '__main__':
    unittest.main()
