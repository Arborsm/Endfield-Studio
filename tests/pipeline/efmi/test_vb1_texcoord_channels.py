"""VB1 texcoord layouts beyond UV0, and draws written without packed frames.

Layouts verified against the official EFFMESH of the meshes the corpus mods
replace (work/archive/milestones/m17/scan_official_channels.py): a stride-16 VB1 holds UV0 plus
the game mesh's next float2 channel, a stride-20 VB1 holds UV0, UV1 and a
snorm8x4 UV2.
"""
from __future__ import annotations

import struct
import tempfile
import unittest
from pathlib import Path

import numpy as np

from studio.pipeline.efmi.buffers import decode_texcoords
from studio.pipeline.efmi.buffers import frames_missing
from studio.pipeline.efmi.buffers import texcoord_channel_moves


class DecodeTexcoordTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)

    def _decode(self, rows: list[bytes], stride: int):
        path = Path(self._tmp.name) / f'vb1_{stride}.buf'
        path.write_bytes(b''.join(rows))
        return decode_texcoords(path, stride)

    def test_stride16_second_float2_is_kept(self):
        # Liino skill_01: the second float2 equals the official UV1.
        uv, extra = self._decode([
            struct.pack('<4f', 0.1, 0.2, 0.3, 0.4),
            struct.pack('<4f', 0.5, 0.6, 0.7, 0.8),
        ], 16)
        np.testing.assert_allclose(uv, [[0.1, 0.2], [0.5, 0.6]], atol=1e-6)
        self.assertEqual(sorted(extra), [1])
        np.testing.assert_allclose(extra[1], [[0.3, 0.4], [0.7, 0.8]], atol=1e-6)

    def test_stride20_keeps_uv1_and_snorm_uv2(self):
        # lizhiyan cloth_01: float2 UV1 then a snorm8x4 UV2.
        uv, extra = self._decode([
            struct.pack('<4f4b', 0.1, 0.2, 0.3, 0.4, 127, -127, 0, 64),
        ], 20)
        np.testing.assert_allclose(uv, [[0.1, 0.2]], atol=1e-6)
        np.testing.assert_allclose(extra[1], [[0.3, 0.4]], atol=1e-6)
        np.testing.assert_allclose(extra[2], [[1.0, -1.0, 0.0, 64 / 127]], atol=1e-6)

    def test_stride8_and_12_are_unchanged(self):
        _, extra8 = self._decode([struct.pack('<2f', 0.1, 0.2)], 8)
        self.assertEqual(extra8, {})
        _, extra12 = self._decode([struct.pack('<2f4b', 0.1, 0.2, 127, 0, 0, 0)], 12)
        self.assertEqual(sorted(extra12), [2])
        self.assertEqual(extra12[2].shape, (1, 4))


class ChannelMoveTests(unittest.TestCase):
    def test_float2_moves_to_a_2d_uv2_when_the_official_mesh_has_no_uv1(self):
        # typhoea cloth_01 / chen cloth_03: official UV0 + 2D UV2.
        self.assertEqual(texcoord_channel_moves({0: 2, 1: 2}, {0: 2, 2: 2}), {1: 2})

    def test_float2_stays_uv1_when_the_official_mesh_has_uv1(self):
        self.assertEqual(texcoord_channel_moves({0: 2, 1: 2}, {0: 2, 1: 2}), {})
        self.assertEqual(texcoord_channel_moves({0: 2, 1: 2, 2: 4}, {0: 2, 1: 2, 2: 4}), {})

    def test_no_move_without_an_official_layout_or_into_a_taken_channel(self):
        self.assertEqual(texcoord_channel_moves({0: 2, 1: 2}, {}), {})
        self.assertEqual(texcoord_channel_moves({0: 2, 1: 2, 2: 4}, {0: 2, 2: 2}), {})
        # A 4D official UV2 is the snorm stream, not this float2.
        self.assertEqual(texcoord_channel_moves({0: 2, 1: 2}, {0: 2, 2: 4}), {})


class MissingFramesTests(unittest.TestCase):
    def test_all_zero_words_mean_no_frames(self):
        # hairshadow/eyeshadow overlays: every word 0 decodes to (0, 0, 1).
        self.assertTrue(frames_missing(np.zeros(40, np.uint32)))

    def test_one_written_frame_keeps_the_decoded_normals(self):
        words = np.zeros(40, np.uint32)
        words[3] = 0x40000201
        self.assertFalse(frames_missing(words))

    def test_no_words_is_not_missing(self):
        self.assertFalse(frames_missing(None))
        self.assertFalse(frames_missing(np.zeros(0, np.uint32)))


if __name__ == '__main__':
    unittest.main()
