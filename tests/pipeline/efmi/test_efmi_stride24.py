"""Unit tests for stride-24 and custom vertex buffer layout decoding."""
import struct
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from studio.pipeline.efmi.buffers import load_mesh_buffers
from studio.pipeline.efmi.model import ResourceDef


class VertexLayoutTests(unittest.TestCase):
    def test_float_position_normal_and_float_weights_with_wide_indices(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            resources = {}
            for name, stride, fmt, data in [
                ('ib', 2, 'R16_UINT', struct.pack('<3H', 0, 1, 0)),
                ('vb0', 24, 'R32G32B32_FLOAT', struct.pack(
                    '<12f', 2, 3, -5, 0, 1, 0, -7, 11, 13, -1, 0, 0)),
                ('vb1', 8, None, struct.pack('<4f', 0, 0, 1, 1)),
                ('vb2', 24, None, struct.pack('<4f4H', .75, .25, 0, 0, 257, 3, 0, 0)
                 + struct.pack('<4f4H', 1, 0, 0, 0, 1025, 0, 0, 0)),
            ]:
                filename = name + '.buf'
                (root / filename).write_bytes(data)
                resources[name] = ResourceDef(name, filename, stride, fmt)
            result = load_mesh_buffers(root, SimpleNamespace(resources=resources),
                                       {name: name for name in resources})
            self.assertEqual(Path(result['position_path']), (root / 'vb0.buf').resolve())
            np.testing.assert_array_equal(result['positions'], [[2, 3, -5], [-7, 11, 13]])
            np.testing.assert_array_equal(result['normals'], [[0, 1, 0], [-1, 0, 0]])
            np.testing.assert_array_equal(result['weights'], [[.75, .25, 0, 0], [1, 0, 0, 0]])
            np.testing.assert_array_equal(result['blend_indices'], [[257, 3, 0, 0], [1025, 0, 0, 0]])
            self.assertNotIn('tangents', result)

    def test_stride24_without_format_key_decodes_when_normals_are_unit(self):
        # Chen Qianyu Salt Line component 6: VB0 stride 24 with no `format`
        # key in the INI, bytes are float3 position + float3 normal.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            resources = {}
            for name, stride, fmt, data in [
                ('ib', 2, 'R16_UINT', struct.pack('<3H', 0, 1, 0)),
                ('vb0', 24, None, struct.pack(
                    '<12f', 2, 3, -5, 0, 1, 0, -7, 11, 13, -1, 0, 0)),
                ('vb1', 8, None, struct.pack('<4f', 0, 0, 1, 1)),
                ('vb2', 24, None, struct.pack('<4f4H', .75, .25, 0, 0, 257, 3, 0, 0)
                 + struct.pack('<4f4H', 1, 0, 0, 0, 1025, 0, 0, 0)),
            ]:
                filename = name + '.buf'
                (root / filename).write_bytes(data)
                resources[name] = ResourceDef(name, filename, stride, fmt)
            result = load_mesh_buffers(root, SimpleNamespace(resources=resources),
                                       {name: name for name in resources})
            np.testing.assert_array_equal(result['positions'], [[2, 3, -5], [-7, 11, 13]])
            np.testing.assert_array_equal(result['normals'], [[0, 1, 0], [-1, 0, 0]])
            self.assertNotIn('tangents', result)

    def test_stride24_without_format_key_rejects_non_normal_bytes(self):
        # Packed or unrelated 24-byte rows must not be misread as float normals.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            resources = {}
            junk = bytes(range(24)) * 2
            for name, stride, fmt, data in [
                ('ib', 2, 'R16_UINT', struct.pack('<3H', 0, 1, 0)),
                ('vb0', 24, None, junk),
                ('vb1', 8, None, struct.pack('<4f', 0, 0, 1, 1)),
                ('vb2', 24, None, struct.pack('<4f4H', .75, .25, 0, 0, 257, 3, 0, 0)
                 + struct.pack('<4f4H', 1, 0, 0, 0, 1025, 0, 0, 0)),
            ]:
                filename = name + '.buf'
                (root / filename).write_bytes(data)
                resources[name] = ResourceDef(name, filename, stride, fmt)
            with self.assertRaises(ValueError):
                load_mesh_buffers(root, SimpleNamespace(resources=resources),
                                  {name: name for name in resources})

    def test_stride44_position_normal_tangent_with_trailing_scalar(self):
        # chengqianyu CorpusMods sample: stride-44 position stream is the
        # stride-40 layout (pos3 + normal3 + tangent4) plus four trailing
        # per-vertex bytes the pipeline does not consume.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            resources = {}
            v0 = struct.pack('<11f', 1, 2, 3, 0, 1, 0, 1, 0, 0, 1, 2.13)
            v1 = struct.pack('<11f', 4, 5, 6, 0, 0, 1, 0, 1, 0, -1, 2.02)
            for name, stride, fmt, data in [
                ('ib', 2, 'R16_UINT', struct.pack('<3H', 0, 1, 0)),
                ('vb0', 44, None, v0 + v1),
                ('vb1', 8, None, struct.pack('<4f', 0, 0, 1, 1)),
                ('vb2', 24, None, struct.pack('<4f4H', .75, .25, 0, 0, 257, 3, 0, 0)
                 + struct.pack('<4f4H', 1, 0, 0, 0, 1025, 0, 0, 0)),
            ]:
                filename = name + '.buf'
                (root / filename).write_bytes(data)
                resources[name] = ResourceDef(name, filename, stride, fmt)
            result = load_mesh_buffers(root, SimpleNamespace(resources=resources),
                                       {name: name for name in resources})
            np.testing.assert_array_equal(result['positions'], [[1, 2, 3], [4, 5, 6]])
            np.testing.assert_array_equal(result['normals'], [[0, 1, 0], [0, 0, 1]])
            np.testing.assert_array_equal(result['tangents'], [[1, 0, 0, 1], [0, 1, 0, -1]])
