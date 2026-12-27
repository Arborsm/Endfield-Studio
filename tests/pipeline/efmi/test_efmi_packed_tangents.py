"""Unit tests for packed tangent decoding, sanitization, and normal baseline CRCs."""
import struct
import unittest
import zlib

import numpy as np

from studio.pipeline.efmi.buffers import (
    decode_normals_10_10_10_2,
    decode_packed_tangents,
    sanitize_authored_tangents,
)


class PackedTangentTests(unittest.TestCase):
    def test_axis_frame_preserves_source_sign_and_skips_unmarked_words(self):
        packed = 1 << 30
        words = np.array([packed, packed | (1 << 31), packed | (511 << 20), 0], dtype=np.uint32)
        normals = decode_normals_10_10_10_2(words)
        frames = decode_packed_tangents(words, normals)
        basis = np.array([-1., 1., 0.]) / np.sqrt(2.)
        np.testing.assert_allclose(frames[:3, :3], [basis, basis, -basis], atol=1e-6)
        np.testing.assert_array_equal(frames[:, 3], [-1, 1, -1, 0])
        np.testing.assert_array_equal(frames[3], np.zeros(4))

    def test_sanitize_authored_tangents_orthonormalizes_and_drops_parallel(self):
        normals = np.array([
            [0.0, 0.0, 1.0],
            [0.0, 0.0, 1.0],
            [0.0, 0.0, 1.0],
        ], dtype=np.float32)
        frames = np.array([
            [1.0, 0.0, 0.8, 1.0],   # tilted toward normal (non-orthogonal)
            [0.0, 0.0, 1.0, -1.0],  # parallel to normal (degenerate)
            [0.0, 2.0, 0.0, -0.5],  # non-unit tangent & sign
        ], dtype=np.float32)
        clean_n, clean_f = sanitize_authored_tangents(normals, frames)
        np.testing.assert_allclose(clean_n, normals, atol=1e-6)
        np.testing.assert_allclose(clean_f[0], [1.0, 0.0, 0.0, 1.0], atol=1e-6)
        np.testing.assert_array_equal(clean_f[1], [0.0, 0.0, 0.0, 0.0])
        np.testing.assert_allclose(clean_f[2], [0.0, 1.0, 0.0, -1.0], atol=1e-6)

    def test_record_normal_baseline_matches_eff_blender_crc_layout(self):
        from studio.pipeline.blender.export.transfer import normal_state_crc, record_normal_baseline

        class _FakeCollection:
            def __init__(self, attr_map, length):
                self._attr_map = attr_map
                self._length = length

            def __len__(self):
                return self._length

            def foreach_get(self, attr, out):
                out[:] = self._attr_map[attr]

        class _FakeMesh(dict):
            def __init__(self, verts, norms):
                super().__init__()
                self.loops = _FakeCollection({'vertex_index': np.asarray(verts, dtype=np.int32)}, len(verts))
                self.corner_normals = _FakeCollection(
                    {'vector': np.asarray(norms, dtype=np.float32).ravel()}, len(norms),
                )

        verts = [0, 1, 2]
        norms = [(0.0, 0.0, 1.0), (0.0, 1.0, 0.0), (1.0, 0.0, 0.0)]
        mesh = _FakeMesh(verts, norms)
        expected_crc = 0
        for v, n in zip(verts, norms):
            expected_crc = zlib.crc32(struct.pack('<I3f', v, *n), expected_crc)
        expected = '%08x' % (expected_crc & 0xFFFFFFFF)
        self.assertEqual(normal_state_crc(mesh), expected)
        self.assertEqual(record_normal_baseline(mesh), expected)
        self.assertEqual(mesh['eiem_normal_baseline_crc'], expected)
