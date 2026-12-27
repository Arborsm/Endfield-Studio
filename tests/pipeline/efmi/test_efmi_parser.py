"""Unit tests for EFMI INI parsing, expressions, and binary buffer decoding."""
import tempfile
import unittest
from pathlib import Path

import numpy as np

from tests import _bootstrap  # noqa: F401
import studio.pipeline.efmi.parser as emr


class IniAndExpressionTests(unittest.TestCase):
    def test_parse_ini_collects_pre_section_and_preserves_first_repeated_key(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'mod.ini'
            path.write_text(
                'author=tester\n'
                '[ResourceVB0]\n'
                'filename=Buffers/a.buf\n'
                'stride=16\n'
                '[CommandList]\n'
                'vb0=first\n'
                'vb0=second\n',
                encoding='utf-8',
            )
            pre, sections = emr.parse_ini(path)
        self.assertEqual(pre['author'], 'tester')
        self.assertEqual([s.name for s in sections], ['ResourceVB0', 'CommandList'])
        self.assertEqual(sections[1].kv['vb0'], 'first')
        self.assertEqual(sections[1].lines, ['vb0=first', 'vb0=second'])

    def test_eval_default_expression_supports_efmi_boolean_operators(self):
        values = {'$mode': 2, '$flag': 0, '$other': 5}
        self.assertTrue(emr.eval_default_expression('$mode == 2 && !$flag', values))
        self.assertTrue(emr.eval_default_expression('$mode == 1 || $other >= 5', values))
        self.assertEqual(emr.eval_default_expression('$mode + 3', values), 5)

    def test_apply_command_defaults_follows_if_elif_else(self):
        section = emr.IniSection(
            'CommandListInit',
            lines=[
                'if $mode == 1',
                '$out = 10',
                'elif $mode == 2',
                '$out = 20',
                'else',
                '$out = 30',
                'endif',
            ],
        )
        defaults = {'$mode': 2, '$out': 0}
        emr.apply_command_defaults([section], 'CommandListInit', defaults)
        self.assertEqual(defaults['$out'], 20)

    def test_constants_defaults_ignore_commented_globals(self):
        # JK declares `; global persist $UP = 1` inside [Constants]: a disabled
        # declaration must leave the d3dx default (0) in place.
        section = emr.IniSection(
            'Constants',
            lines=[
                '; global persist $UP = 1',
                '  global persist $shoe = 0',
                'global $flag = 1',
            ],
        )
        defaults, _aliases = emr.collect_defaults_and_toggle_aliases({}, [section])
        self.assertNotIn('$UP', defaults)
        self.assertEqual(defaults['$shoe'], 0)
        self.assertEqual(defaults['$flag'], 1)

    def test_default_condition_visible(self):
        defaults = {'$hidden': 0, '$shown': 1, '$mode': 2}
        self.assertFalse(emr.default_condition_visible(['$hidden == 1'], defaults))
        self.assertTrue(emr.default_condition_visible(['$shown == 1 && $mode >= 2'], defaults))
        self.assertTrue(emr.default_condition_visible(['$slot_pass == 200'], defaults))


class IbSkipRuleTests(unittest.TestCase):
    def test_this_null_registers_a_skip_component(self):
        from studio.pipeline.efmi.model import IniSection
        from studio.pipeline.efmi.postprocess import apply_ib_skip_components

        sections = [
            IniSection('TextureOverride_IB_98aa3cf8',
                       kv={'hash': '0c94b618', 'match_index_count': '15138', 'this': 'null'},
                       lines=['hash = 0c94b618', 'match_index_count = 15138', 'this = null']),
            IniSection('TextureOverride_IB_unrelated',
                       kv={'hash': 'deadbeef', 'match_index_count': '12'},
                       lines=['hash = deadbeef', 'match_index_count = 12']),
        ]
        components = {}
        with tempfile.TemporaryDirectory() as td:
            apply_ib_skip_components(Path(td), Path(td) / 'mod.ini', sections, components)
        self.assertEqual([(c.match_index_count, c.hash) for c in components.values()],
                         [(15138, '0c94b618')])


class BinaryDecodeTests(unittest.TestCase):
    def test_decode_indices_uses_declared_r16_or_r32_format(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            p16 = root / 'ib16.buf'
            p32 = root / 'ib32.buf'
            np.array([1, 2, 3], dtype='<u2').tofile(p16)
            np.array([4, 5, 6], dtype='<u4').tofile(p32)
            np.testing.assert_array_equal(
                emr.decode_indices(p16, emr.ResourceDef('ib', format='R16_UINT')),
                np.array([1, 2, 3], dtype='<u2'),
            )
            np.testing.assert_array_equal(
                emr.decode_indices(p32, emr.ResourceDef('ib', format='DXGI_FORMAT_R32_UINT')),
                np.array([4, 5, 6], dtype='<u4'),
            )

    def test_decode_positions_and_zero_normal(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'vb0.buf'
            rows = np.zeros((2, 16), dtype=np.uint8)
            rows[:, :12] = np.array([[1.0, 2.0, 3.0], [4.0, 5.0, 6.0]], dtype='<f4').view(np.uint8).reshape(2, 12)
            rows.tofile(path)
            pos, encoded = emr.decode_positions(path, 16)
            normals = emr.decode_normals_10_10_10_2(encoded)
        np.testing.assert_allclose(pos, [[1.0, 2.0, 3.0], [4.0, 5.0, 6.0]])
        np.testing.assert_allclose(normals, [[0.0, 0.0, 1.0], [0.0, 0.0, 1.0]], atol=1e-6)

    def test_decode_blend_stride4_rigid(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'blend.buf'
            np.array([7, 8], dtype='<u4').tofile(path)
            weights, indices, mode = emr.decode_blend(path, 4)
        self.assertEqual(mode, 'u32index-rigid')
        np.testing.assert_array_equal(indices[:, 0], [7, 8])
        np.testing.assert_allclose(weights[:, 0], [1.0, 1.0])

    def test_decode_blend_stride32_float_weights_u32_indices(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'blend.buf'
            rows = np.zeros((2, 32), dtype=np.uint8)
            rows[:, :16] = np.array([[0.75, 0.25, 0.0, 0.0], [1.0, 0.0, 0.0, 0.0]],
                                    dtype='<f4').view(np.uint8).reshape(2, 16)
            rows[:, 16:32] = np.array([[10, 11, 24, 8], [3, 0, 0, 0]],
                                      dtype='<u4').view(np.uint8).reshape(2, 16)
            rows.tofile(path)
            weights, indices, mode = emr.decode_blend(path, 32)
        self.assertEqual(mode, 'float32x4+u32index4')
        np.testing.assert_allclose(weights, [[0.75, 0.25, 0.0, 0.0], [1.0, 0.0, 0.0, 0.0]])
        np.testing.assert_array_equal(indices, [[10, 11, 24, 8], [3, 0, 0, 0]])

    def test_compact_range_reindexes_only_used_vertices(self):
        positions = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [9, 9, 9]], dtype=np.float32)
        uv = positions[:, :2].copy()
        normals = np.tile(np.array([[0, 0, 1]], dtype=np.float32), (4, 1))
        weights = np.tile(np.array([[1, 0, 0, 0]], dtype=np.float32), (4, 1))
        blend_indices = np.zeros((4, 4), dtype=np.uint16)
        ib = np.array([2, 1, 0], dtype=np.uint32)
        out = emr.compact_range(positions, uv, normals, weights, blend_indices, ib, 0, 3)
        np.testing.assert_array_equal(out['src_ids'], [0, 1, 2])
        np.testing.assert_array_equal(out['faces'], [[2, 1, 0]])
        self.assertEqual(len(out['positions']), 3)

    def test_draw_helper_saves_switches_and_restores_caller_buffers(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / 'mod.ini').write_text('''
[TextureOverride_Component0]
hash = 11112222
match_index_count = 120
run = CommandList_Draw_Component0
[CommandList_Draw_Component0]
ib = ref ResourceIB
vb0 = ref ResourceBase
run = CommandListOuter
drawindexed = 12, 0, 0
[CommandListOuter]
run = CommandListInner
drawindexed = 15, 0, 0
[CommandListInner]
run = CommandListSave
ib = ref ResourceAltIB
drawindexed = 18, 0, 0
vb0 = ref ResourceAlt
drawindexed = 21, 0, 0
run = CommandListRestore
[CommandListSave]
Resource099 = ref vb0
Resource098 = ref ib
[CommandListRestore]
vb0 = ref Resource099
ib = ref Resource098
drawindexed = 24, 0, 0
[Resource099]
[Resource098]
[ResourceIB]
filename = base.ib
[ResourceBase]
filename = base.vb
[ResourceAltIB]
filename = alt.ib
[ResourceAlt]
filename = alt.vb
''', encoding='utf-8')
            comp = emr.parse_mod(root).components[0]
        self.assertEqual({d.count: (d.resources['ib'], d.resources['vb0']) for d in comp.draws}, {
            12: ('ResourceIB', 'ResourceBase'), 15: ('ResourceIB', 'ResourceBase'),
            18: ('ResourceAltIB', 'ResourceBase'), 21: ('ResourceAltIB', 'ResourceAlt'),
            24: ('ResourceIB', 'ResourceBase'),
        })

    def test_helper_commandlist_mesh_buffer_bindings_and_mid_callback_switch(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / 'mod.ini').write_text(
                '\n'.join([
                    '[Constants]',
                    'global $mod_enabled = 1',
                    '',
                    '[CommandList_BindMeshC0]',
                    'ib = ref Resource_C0_IB',
                    'vb0 = ref Resource_C0_VB0',
                    'vb1 = ref Resource_C0_VB1',
                    'vb2 = ref Resource_C0_VB2',
                    '',
                    '[CommandList_BindMeshC4]',
                    'ib = ref Resource_C4_IB',
                    'vb0 = ref Resource_C4_VB0',
                    'vb1 = ref Resource_C4_VB1',
                    'vb2 = ref Resource_C4_VB2',
                    '',
                    '[CommandList_Draw_Component4]',
                    'run = CommandList_BindMeshC4',
                    'drawindexed = 120, 0, 0',
                    'if rt_width != rt_height',
                    '    run = CommandList_BindMeshC0',
                    '    drawindexed = 240, 12, 0',
                    'endif',
                    '',
                    '[TextureOverride_EntryPoint_Component4]',
                    'hash = fe47dc61',
                    'match_index_count = 7014',
                    'if DRAW_TYPE == 4',
                    '    $\\EFMIv1\\component_id = 4',
                    '    CommandList\\EFMIv1\\Callback_Component_DrawCustom = ref CommandList_Draw_Component4',
                    'endif',
                    '',
                    '[Resource_C0_IB]',
                    'type = Buffer',
                    'format = DXGI_FORMAT_R32_UINT',
                    'filename = Meshes/C0_IB.buf',
                    '[Resource_C0_VB0]',
                    'type = Buffer',
                    'stride = 16',
                    'filename = Meshes/C0_VB0.buf',
                    '[Resource_C0_VB1]',
                    'type = Buffer',
                    'stride = 8',
                    'filename = Meshes/C0_VB1.buf',
                    '[Resource_C0_VB2]',
                    'type = Buffer',
                    'stride = 16',
                    'filename = Meshes/C0_VB2.buf',
                    '[Resource_C4_IB]',
                    'type = Buffer',
                    'format = DXGI_FORMAT_R32_UINT',
                    'filename = Meshes/C4_IB.buf',
                    '[Resource_C4_VB0]',
                    'type = Buffer',
                    'stride = 16',
                    'filename = Meshes/C4_VB0.buf',
                    '[Resource_C4_VB1]',
                    'type = Buffer',
                    'stride = 8',
                    'filename = Meshes/C4_VB1.buf',
                    '[Resource_C4_VB2]',
                    'type = Buffer',
                    'stride = 16',
                    'filename = Meshes/C4_VB2.buf',
                ]),
                encoding='utf-8',
            )
            parsed = emr.parse_mod(root)
        comp = parsed.components[4]
        self.assertEqual(comp.resources['ib'], 'Resource_C4_IB')
        self.assertEqual(comp.resources['vb2'], 'Resource_C4_VB2')
        self.assertEqual(len(comp.draws), 2)
        self.assertEqual(comp.draws[0].resources['ib'], 'Resource_C4_IB')
        self.assertEqual(comp.draws[1].resources['ib'], 'Resource_C0_IB')
        self.assertEqual(comp.draws[1].resources['vb2'], 'Resource_C0_VB2')


if __name__ == '__main__':
    unittest.main()
