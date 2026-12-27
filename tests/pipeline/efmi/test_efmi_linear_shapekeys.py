"""Tests for GIMI-style linear shape key parsing (KatTheDev framework)."""
from __future__ import annotations

import unittest
from dataclasses import dataclass, field
from pathlib import Path
import tempfile

import numpy as np

from tests import _bootstrap  # noqa: F401

from studio.pipeline.efmi.deformers import extract_linear_delta, scan_linear_shape_keys


@dataclass
class FakeSection:
    name: str = ''
    lines: list[str] = field(default_factory=list)


@dataclass
class FakeResource:
    name: str = ''
    filename: str = ''


def make_vb0(path: Path, positions: np.ndarray, stride: int = 16):
    rows = np.zeros((len(positions), stride), dtype=np.uint8)
    flat = positions.astype('<f4').tobytes()
    row_bytes = positions.astype('<f4')
    for i in range(len(positions)):
        rows[i, :12] = np.frombuffer(row_bytes[i].tobytes(), dtype=np.uint8)
    rows.tofile(str(path))


class LinearScanTests(unittest.TestCase):
    def make_sections(self):
        shader = FakeSection(name='CustomShaderUpdateShapeBody', lines=[
            'cs = ../Shader/AdvShapeKey.hlsl',
            'x88 = $\\FangyiVar\\Boobs * $\\FangyiVar\\shapeKeyLimit',
            'x90 = $\\FangyiVar\\Pregnant',
            'cs-u5 = copy Resource_Component4_VB0',
            'cs-t50 = copy Resource_Component4_VB0',
            'cs-t51 = copy ResourceBoobs_Blend        ',
            'cs-t53 = copy ResourcePregnant_Blend        ',
            'cs-t51 = null',
            'cs-t53 = null',
            'cs-t50 = null',
        ])
        return [shader]

    def test_scan_extracts_bindings_and_weights(self):
        resources = {
            'ResourceBoobs_Blend': FakeResource('ResourceBoobs_Blend', '../Meshes/Component4_VB0_BOOBS.buf'),
            'ResourcePregnant_Blend': FakeResource('ResourcePregnant_Blend', '../Meshes/Component4_VB0_PREGNANT.buf'),
            'Resource_Component4_VB0': FakeResource('Resource_Component4_VB0', 'Meshes/Component4_VB0.buf'),
        }
        keys = scan_linear_shape_keys(self.make_sections(), resources)
        self.assertEqual(len(keys), 2)
        boobs = next(k for k in keys if k.part == 'BOOBS')
        self.assertEqual(boobs.component, 4)
        self.assertEqual(boobs.variable, 'Boobs')
        self.assertTrue(boobs.exaggerated)
        self.assertEqual(boobs.weight_index, 88)
        self.assertTrue(boobs.multi_key)
        preg = next(k for k in keys if k.part == 'PREGNANT')
        self.assertFalse(preg.exaggerated)
        self.assertEqual(preg.weight_index, 90)

    def test_null_cleanup_lines_do_not_erase_bindings(self):
        keys = scan_linear_shape_keys(self.make_sections(), {})
        self.assertTrue(all(k.blend_resource != 'null' for k in keys))
        self.assertEqual(len(keys), 2)

    def test_non_shapekey_shader_sections_ignored(self):
        other = FakeSection(name='CustomShaderFoo', lines=['cs = ../Shader/Other.hlsl', 'x88 = 1'])
        self.assertEqual(scan_linear_shape_keys([other], {}), [])

    def test_single_key_linear_shader(self):
        single = FakeSection(name='CustomShaderUpdateShapeBody2', lines=[
            'cs = ../Shader/position_shape_linear_ENDFIELD.hlsl',
            'x88 = $\\FangyiVar\\Thigh * $\\FangyiVar\\shapeKeyLimit',
            'cs-t50 = copy Resource_Component0_VB0',
            'cs-t51 = copy ResourceThigh_Blend2',
            'cs-t51 = null',
        ])
        resources = {'ResourceThigh_Blend2': FakeResource('ResourceThigh_Blend2', '../Meshes/Component0_VB0_THIGH.buf')}
        keys = scan_linear_shape_keys([single], resources)
        self.assertEqual(len(keys), 1)
        self.assertFalse(keys[0].multi_key)
        self.assertEqual(keys[0].component, 0)
        self.assertEqual(keys[0].part, 'THIGH')


class LinearDeltaTests(unittest.TestCase):
    def test_delta_is_blend_minus_base(self):
        with tempfile.TemporaryDirectory() as td:
            base = np.random.default_rng(1).standard_normal((50, 3)).astype(np.float32)
            blend = base.copy()
            blend[10] += [0.5, -0.25, 0.125]
            bp, lp = Path(td) / 'base.buf', Path(td) / 'blend.buf'
            make_vb0(bp, base)
            make_vb0(lp, blend)
            delta = extract_linear_delta(bp, lp)
            self.assertEqual(delta.shape, (50, 3))
            np.testing.assert_allclose(delta[10], [0.5, -0.25, 0.125], atol=1e-6)
            self.assertEqual(np.abs(delta[:10]).max(), 0.0)

    def test_size_mismatch_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            make_vb0(Path(td) / 'a.buf', np.zeros((10, 3), dtype=np.float32))
            make_vb0(Path(td) / 'b.buf', np.zeros((11, 3), dtype=np.float32))
            with self.assertRaises(ValueError):
                extract_linear_delta(Path(td) / 'a.buf', Path(td) / 'b.buf')


if __name__ == '__main__':
    unittest.main()
