"""Unclaimed morph compute passes are named in the report instead of dropped."""
from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from studio.pipeline.blender.reconstruct import unclaimed_shape_warnings
from studio.pipeline.efmi.deformers import scan_linear_shape_keys
from studio.pipeline.efmi.packed_shapes import interpolated_draw_shapes
from studio.pipeline.efmi.parser import parse_mod
from studio.pipeline.efmi.shape_coverage import unclaimed_shape_passes


def _write_mod(root: Path, custom_shader: str, resources: str) -> Path:
    """Write a mod whose INI holds one ``[CustomShader*]`` and its resources."""
    root.mkdir(parents=True)
    (root / 'mod.ini').write_text(
        '[Constants]\n'
        'global persist $v148 = 0\n'
        'global persist $v149 = 0\n'
        '\n'
        '[CustomShader086]\n'
        f'{custom_shader}'
        '\n'
        f'{resources}',
        encoding='utf-8',
    )
    return root


#: The binding signature of Si Ink Mist's ``hlsl/e.hlsl``: a base vertex
#: buffer and a morph delta stream go in, the rewritten vertex buffer comes
#: out, and the weights ride on ``x0`` / ``y0``.
_SI_SIGNATURE = (
    'cs = hlsl/e.hlsl\n'
    'x0 = $v150\n'
    'y0 = $v151\n'
    'z0 = 98793\n'
    'cs-t0 = ref Resource236\n'
    'cs-t1 = ref Resource238\n'
    'cs-u0 = ref Resource240\n'
    'dispatch = 1544, 1, 1\n'
    'cs-u0 = null\n'
    'cs-t0 = null\n'
    'cs-t1 = null\n'
)

#: Zhuang's binding signature: t50/t51 pairs whose knot weight rides on ``z88``.
_INTERP_SIGNATURE = (
    'cs = res/breast_morph.hlsl\n'
    'if $swapvar_toggle_breast < 0.5\n'
    '    cs-t50 = ref Resource_Key0\n'
    '    cs-t51 = ref Resource_Key1\n'
    '    z88 = $swapvar_toggle_breast * 2 - 0\n'
    'else\n'
    '    cs-t50 = ref Resource_Key1\n'
    '    cs-t51 = ref Resource_Key2\n'
    '    z88 = $swapvar_toggle_breast * 2 - 1\n'
    'endif\n'
    'cs-u5 = ref Resource_Work\n'
    'dispatch = 1157, 1, 1\n'
)

_INTERP_RESOURCES = ''.join(
    f'[Resource_Key{i}]\ntype = Buffer\nformat = R32G32B32A32_FLOAT\n'
    f'stride = 16\nfilename = Meshes/slider/Component0_{i}.buf\n'
    for i in range(3)
) + (
    '[Resource_Work]\ntype = RWBuffer\nformat = R32_UINT\nstride = 16\n'
    'bind_flags = vertex_buffer unordered_access\n'
)


_SI_RESOURCES = (
    '[Resource236]\n'
    'type = Buffer\n'
    'format = R32_UINT\n'
    'stride = 16\n'
    'filename = Buffer/Component3_VB0.buf\n'
    '\n'
    '[Resource238]\n'
    'type = Buffer\n'
    'format = R32G32B32A32_FLOAT\n'
    'stride = 16\n'
    'filename = Buffer/Component3_Morph.buf\n'
    '\n'
    '[Resource240]\n'
    'type = RWBuffer\n'
    'format = R32_UINT\n'
    'stride = 16\n'
    'array = 98793\n'
    'bind_flags = vertex_buffer shader_resource unordered_access\n'
)


def _passes(root: Path) -> list[dict[str, str]]:
    parsed = parse_mod(root)
    return unclaimed_shape_passes(parsed.all_sections, parsed.resources)


class UnclaimedShapePassTests(unittest.TestCase):
    def test_a_morph_pass_no_extractor_claims_is_reported_with_its_source(self):
        with tempfile.TemporaryDirectory() as td:
            root = _write_mod(Path(td) / 'mod', _SI_SIGNATURE, _SI_RESOURCES)
            passes = _passes(root)

        self.assertEqual(len(passes), 1)
        self.assertEqual(passes[0]['where'], 'mod.ini:CustomShader086')
        self.assertEqual(passes[0]['shader'], 'hlsl/e.hlsl')
        self.assertEqual(
            passes[0]['reads'], 'Buffer/Component3_Morph.buf, Buffer/Component3_VB0.buf'
        )
        self.assertEqual(passes[0]['writes'], 'Resource240')

    def test_the_warning_names_where_the_pass_is_and_what_it_loses(self):
        with tempfile.TemporaryDirectory() as td:
            root = _write_mod(Path(td) / 'mod', _SI_SIGNATURE, _SI_RESOURCES)
            warnings = unclaimed_shape_warnings(parse_mod(root))

        self.assertEqual(len(warnings), 1)
        self.assertIn('mod.ini:CustomShader086', warnings[0])
        self.assertIn('cs=hlsl/e.hlsl', warnings[0])
        self.assertIn('Buffer/Component3_Morph.buf', warnings[0])
        self.assertIn('not exported as shape keys', warnings[0])

    def test_a_pass_bound_to_a_buffer_that_is_not_a_vertex_buffer_is_not_a_morph(self):
        # The same shader signature writing a plain scratch buffer: nothing
        # drawn is deformed, so there is no shape channel to lose.
        with tempfile.TemporaryDirectory() as td:
            root = _write_mod(
                Path(td) / 'mod', _SI_SIGNATURE,
                _SI_RESOURCES.replace(
                    'bind_flags = vertex_buffer shader_resource unordered_access',
                    'bind_flags = shader_resource unordered_access',
                ),
            )
            self.assertEqual(_passes(root), [])

    def test_a_pass_that_only_reads_its_vertex_buffers_is_not_a_morph(self):
        # Index, blend-weight and bone remaps read integer buffers only; the
        # morph stream is the float buffer that distinguishes a shape pass.
        with tempfile.TemporaryDirectory() as td:
            root = _write_mod(
                Path(td) / 'mod', _SI_SIGNATURE,
                _SI_RESOURCES.replace(
                    'format = R32G32B32A32_FLOAT', 'format = R32_UINT'
                ),
            )
            self.assertEqual(_passes(root), [])

    def test_the_packed_stream_signature_is_left_to_its_own_extractor(self):
        # Typhoeus / Arcane: t51-t53 and u5 are ``packed_draw_shapes``' section.
        packed = (
            'cs = ./res/shapekey_anim_0.hlsl\n'
            'cs-t51 = copy Resource_PackedPosDelta\n'
            'cs-t52 = copy Resource_Map\n'
            'cs-t53 = copy Resource_FreqIndices\n'
            'cs-u5 = copy Resource_Position0\n'
            'x100 = $breasts_cow_weight\n'
            'Dispatch = 5421, 1, 1\n'
        )
        resources = (
            '[Resource_PackedPosDelta]\ntype = Buffer\nformat = R32G32B32A32_FLOAT\n'
            'stride = 16\nfilename = Meshes/packed_pos_delta.buf\n'
            '[Resource_Map]\ntype = Buffer\nfilename = Meshes/map.buf\n'
            '[Resource_FreqIndices]\ntype = Buffer\nfilename = Meshes/freq.buf\n'
            '[Resource_Position0]\ntype = Buffer\nstride = 16\n'
            'bind_flags = vertex_buffer\nfilename = Meshes/position.buf\n'
        )
        with tempfile.TemporaryDirectory() as td:
            self.assertEqual(_passes(_write_mod(Path(td) / 'mod', packed, resources)), [])

    def test_the_interpolation_pair_signature_is_left_to_its_own_extractor(self):
        # Zhuang: consecutive t50/t51 pairs under a knot-weight line are
        # ``interpolated_draw_shapes``' section.
        interpolated = (
            'cs = res/breast_morph.hlsl\n'
            'if $swapvar_toggle_breast < 0.5\n'
            '    cs-t50 = ref Resource_Key0\n'
            '    cs-t51 = ref Resource_Key1\n'
            '    z88 = $swapvar_toggle_breast * 2 - 0\n'
            'else\n'
            '    cs-t50 = ref Resource_Key1\n'
            '    cs-t51 = ref Resource_Key2\n'
            '    z88 = $swapvar_toggle_breast * 2 - 1\n'
            'endif\n'
            'cs-u5 = ref Resource_Work\n'
            'dispatch = 1157, 1, 1\n'
        )
        resources = ''.join(
            f'[Resource_Key{i}]\ntype = Buffer\nformat = R32G32B32A32_FLOAT\n'
            f'stride = 16\nfilename = Meshes/slider/Component0_{i}.buf\n'
            for i in range(3)
        ) + (
            '[Resource_Work]\ntype = RWBuffer\nformat = R32_UINT\nstride = 16\n'
            'bind_flags = vertex_buffer unordered_access\n'
        )
        with tempfile.TemporaryDirectory() as td:
            self.assertEqual(
                _passes(_write_mod(Path(td) / 'mod', interpolated, resources)), []
            )

    def test_a_linear_shape_shader_is_left_to_its_own_extractor(self):
        # ``scan_linear_shape_keys`` claims a section by its shader's name.
        linear = _SI_SIGNATURE.replace('cs = hlsl/e.hlsl', 'cs = ./res/AdvShapeKey.hlsl')
        with tempfile.TemporaryDirectory() as td:
            self.assertEqual(_passes(_write_mod(Path(td) / 'mod', linear, _SI_RESOURCES)), [])
    def _interpolated_shapes(self, root: Path) -> list:
        parsed = parse_mod(root)
        return list(interpolated_draw_shapes(root, parsed.all_sections, parsed.resources))

    def _linear_keys(self, root: Path) -> list:
        parsed = parse_mod(root)
        return scan_linear_shape_keys(parsed.all_sections, parsed.resources)

    def test_a_linear_shader_rebound_before_the_dispatch_is_claimed_as_the_extractor_claims_it(self):
        # ``scan_linear_shape_keys`` tests the section's first ``cs =`` line
        # and does not stop at ``dispatch``; a later rebinding does not
        # unclaim it.  Checked against it: with ``cs-t51`` bound the same
        # INI yields one linear key.
        rebound = _SI_SIGNATURE.replace(
            'cs = hlsl/e.hlsl\n',
            'cs = ./res/AdvShapeKey.hlsl\ncs-t51 = ref Resource238\ncs = hlsl/e.hlsl\n',
        )
        with tempfile.TemporaryDirectory() as td:
            root = _write_mod(Path(td) / 'mod', rebound, _SI_RESOURCES)
            self.assertEqual(len(self._linear_keys(root)), 1)
            self.assertEqual(_passes(root), [])

    def test_a_linear_shader_bound_only_after_the_dispatch_is_not_a_claim_for_either(self):
        # The same rule the other way round: the extractor tests the first
        # ``cs =`` line, which here is the dispatched ``e.hlsl``, so it claims
        # nothing (checked: no key even with ``cs-t51`` bound) and the pass is
        # reported.  The linear line after ``dispatch`` is a binding for a
        # later pass that this INI never dispatches.
        later = _SI_SIGNATURE + 'cs = ./res/AdvShapeKey.hlsl\n'
        with tempfile.TemporaryDirectory() as td:
            root = _write_mod(Path(td) / 'mod', later, _SI_RESOURCES)
            text = (root / 'mod.ini').read_text(encoding='utf-8')
            (root / 'mod.ini').write_text(
                text.replace('cs-t1 = ref Resource238\n', 'cs-t1 = ref Resource238\ncs-t51 = ref Resource238\n'),
                encoding='utf-8',
            )
            self.assertEqual(self._linear_keys(root), [])
            self.assertEqual(len(_passes(root)), 1)

    def test_an_interpolated_pass_whose_weight_line_precedes_its_pair_is_reported(self):
        # ``interpolated_draw_shapes`` pairs a weight line with the t50/t51
        # bound before it: with the weight line first no pair is in force, so
        # the extractor yields nothing and the pass is unclaimed.
        early = (
            'cs = res/breast_morph.hlsl\n'
            'z88 = $swapvar_toggle_breast * 2 - 0\n'
            'cs-t50 = ref Resource_Key0\n'
            'cs-t51 = ref Resource_Key1\n'
            'cs-u5 = ref Resource_Work\n'
            'dispatch = 1157, 1, 1\n'
        )
        with tempfile.TemporaryDirectory() as td:
            root = _write_mod(Path(td) / 'mod', early, _INTERP_RESOURCES)
            self.assertEqual(self._interpolated_shapes(root), [])
            self.assertEqual(len(_passes(root)), 1)

    def test_an_interpolated_pass_whose_pair_has_no_file_is_reported(self):
        # The extractor needs both sides of the pair file-backed.
        fileless = _INTERP_RESOURCES.replace(
            'filename = Meshes/slider/Component0_1.buf\n', ''
        )
        with tempfile.TemporaryDirectory() as td:
            root = _write_mod(Path(td) / 'mod', _INTERP_SIGNATURE, fileless)
            self.assertEqual(self._interpolated_shapes(root), [])
            self.assertEqual(len(_passes(root)), 1)

    def test_a_pass_without_shader_vertex_output_or_stream_is_not_reported(self):
        # This module's own gates, which no extractor stands behind (each
        # leaves nothing any extractor could read): no shader, a shader that
        # is not ``.hlsl``, no vertex buffer overwritten, no float stream.
        no_flags = _SI_RESOURCES.replace(
            'bind_flags = vertex_buffer shader_resource unordered_access\n', ''
        )
        cases = (
            ('null input', 'cs-t1 = ref Resource238', 'cs-t1 = null', _SI_RESOURCES),
            ('undefined input', 'cs-t1 = ref Resource238', 'cs-t1 = ref Resource999', _SI_RESOURCES),
            ('no bind_flags', 'bind_flags = vertex_buffer shader_resource unordered_access\n', '', no_flags),
            ('no format', 'format = R32G32B32A32_FLOAT\n', '', _SI_RESOURCES.replace(
                'format = R32G32B32A32_FLOAT\n', '')),
            ('non-hlsl shader', 'cs = hlsl/e.hlsl', 'cs = hlsl/e.fx', _SI_RESOURCES),
            ('no shader', 'cs = hlsl/e.hlsl\n', '', _SI_RESOURCES),
        )
        for label, old, new, resources in cases:
            with self.subTest(label), tempfile.TemporaryDirectory() as td:
                self.assertEqual(
                    _passes(_write_mod(Path(td) / 'mod', _SI_SIGNATURE.replace(old, new), resources)),
                    [],
                )

    def test_empty_sections_and_resources_report_nothing(self):
        self.assertEqual(unclaimed_shape_passes([], {}), [])

    def test_unbinding_lines_after_the_dispatch_do_not_change_the_result(self):
        # The lines after ``dispatch`` only unbind or rebind the slots; the
        # pass that ran is the one bound before it.
        rebound = _SI_SIGNATURE + 'cs-t1 = ref Resource238\ncs-u0 = ref Resource240\ncs = null\n'
        with tempfile.TemporaryDirectory() as td:
            root = _write_mod(Path(td) / 'mod', rebound, _SI_RESOURCES)
            passes = _passes(root)
        self.assertEqual(len(passes), 1)
        self.assertEqual(
            passes[0]['reads'], 'Buffer/Component3_Morph.buf, Buffer/Component3_VB0.buf'
        )
        self.assertEqual(passes[0]['writes'], 'Resource240')

    def test_sections_are_reported_in_their_ini_order(self):
        # Three passes declared out of numeric order: reported as declared.
        with tempfile.TemporaryDirectory() as td:
            root = _write_mod(Path(td) / 'mod', _SI_SIGNATURE, _SI_RESOURCES)
            text = (root / 'mod.ini').read_text(encoding='utf-8')
            (root / 'mod.ini').write_text(
                text.replace(
                    '[CustomShader086]\n',
                    ''.join(f'[CustomShader0{n}]\n{_SI_SIGNATURE}' for n in (90, 88, 87)),
                ),
                encoding='utf-8',
            )
            self.assertEqual(
                [pass_['section'] for pass_ in _passes(root)],
                ['CustomShader090', 'CustomShader088', 'CustomShader087'],
            )

    def test_bind_flags_and_format_are_matched_case_insensitively(self):
        upper = _SI_RESOURCES.replace(
            'bind_flags = vertex_buffer shader_resource unordered_access',
            'BIND_FLAGS = Vertex_Buffer Shader_Resource Unordered_Access',
        ).replace('format = R32G32B32A32_FLOAT', 'Format = R32G32B32A32_Float')
        with tempfile.TemporaryDirectory() as td:
            self.assertEqual(len(_passes(_write_mod(Path(td) / 'mod', _SI_SIGNATURE, upper))), 1)


if __name__ == '__main__':
    unittest.main()
