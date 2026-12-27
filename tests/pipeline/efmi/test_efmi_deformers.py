"""Tests for EFMI pose/shape-key deformer parsing (studio/pipeline/efmi/deformers.py).

Synthetic buffers are constructed to nahida-desktop's reverse-engineered byte layout.
"""
from __future__ import annotations

import struct
import unittest
from dataclasses import dataclass, field

import numpy as np

from tests import _bootstrap  # noqa: F401

from studio.pipeline.efmi.deformers import (
    POSE_STRIDE,
    SHAPE_CONFIG_BYTES,
    apply_shape_key,
    decode_pose_frames,
    extract_shape_key_delta,
    parse_shape_key_config,
    pose_frame_counts_equal,
    scan_shape_key_passes,
)


def make_pose_buffer(frames: int, bones: int, seed: int = 0) -> bytes:
    rng = np.random.default_rng(seed)
    arr = rng.standard_normal((frames, bones, 14), dtype=np.float32)
    return arr.astype('<f4').tobytes()


def make_shape_config(batch_start: int, ranges: list[tuple[int, int]]) -> bytes:
    """ranges: list of (start, end) per key id; others zero. Table holds absolute
    offsets minus batch_start, as the runtime stores batch-relative entries."""
    buf = bytearray(SHAPE_CONFIG_BYTES)
    struct.pack_into('<I', buf, 32, batch_start)
    table = [0] * 129
    for key, (start, end) in ranges:
        table[key] = start - batch_start
        table[key + 1] = end - batch_start
    for i in range(128):
        struct.pack_into('<I', buf, 48 + i * 4, table[i] & 0xFFFFFFFF)
    return bytes(buf)


def make_ids_deltas(entries: list[tuple[int, tuple[float, float, float]]]) -> tuple[bytes, bytes]:
    ids = b''.join(struct.pack('<I', vid) for vid, _ in entries)
    deltas = b''.join(
        np.array(xyz, dtype='<f2').tobytes() for _, xyz in entries
    )
    return ids, deltas


class PoseDecodeTests(unittest.TestCase):
    def test_decode_layout_frame_major(self):
        data = make_pose_buffer(frames=3, bones=5, seed=1)
        arr = decode_pose_frames(data, bone_count=5)
        self.assertEqual(arr.shape, (3, 5, 14))
        src = np.frombuffer(data, dtype='<f4').reshape(3, 5, 14)
        np.testing.assert_array_equal(arr, src)

    def test_decode_single_frame(self):
        data = make_pose_buffer(frames=1, bones=100, seed=2)
        arr = decode_pose_frames(data, bone_count=100)
        self.assertEqual(arr.shape, (1, 100, 14))

    def test_decode_rejects_inconsistent_size(self):
        data = make_pose_buffer(frames=2, bones=5) + b'\x00' * 10
        with self.assertRaises(ValueError):
            decode_pose_frames(data, bone_count=5)

    def test_decode_rejects_bad_bone_count(self):
        with self.assertRaises(ValueError):
            decode_pose_frames(b'\x00' * POSE_STRIDE, bone_count=0)

    def test_frame_count_equality_constraint(self):
        # 4 frames of 10 bones vs 4 frames of 20 bones -> merge allowed
        self.assertTrue(pose_frame_counts_equal(
            [10 * POSE_STRIDE * 4, 20 * POSE_STRIDE * 4], [10, 20]))
        # 4 frames vs 3 frames -> merge abandoned
        self.assertFalse(pose_frame_counts_equal(
            [10 * POSE_STRIDE * 4, 20 * POSE_STRIDE * 3], [10, 20]))
        # truncated buffer -> rejected
        self.assertFalse(pose_frame_counts_equal([10 * POSE_STRIDE * 4 + 8], [10]))


class ShapeKeyTests(unittest.TestCase):
    def setUp(self):
        # 10 entries; key 0 -> entries [2, 5), key 3 -> entries [5, 6)
        self.entries = [(i * 7, (0.1 * i, -0.2 * i, 0.3 * i)) for i in range(10)]
        self.ids, self.deltas = make_ids_deltas(self.entries)
        self.config = make_shape_config(batch_start=2, ranges=[(0, (2, 5)), (3, (5, 6))])

    def test_config_roundtrip(self):
        batch_start, table = parse_shape_key_config(self.config)
        self.assertEqual(batch_start, 2)
        self.assertEqual(int(table[0]), 0)   # key0 start rel
        self.assertEqual(int(table[1]), 3)   # key0 end / key1 start rel
        self.assertEqual(int(table[4]), 4)   # key3 end rel

    def test_config_rejects_wrong_size(self):
        with self.assertRaises(ValueError):
            parse_shape_key_config(self.config[:-4])

    def test_extract_key0(self):
        delta = extract_shape_key_delta(self.config, self.ids, self.deltas, 0)
        self.assertIsNotNone(delta)
        self.assertEqual(delta.count, 3)
        np.testing.assert_array_equal(delta.vertex_ids, [14, 21, 28])
        np.testing.assert_allclose(delta.xyz[0], [0.2, -0.4, 0.6], atol=1e-3)

    def test_extract_key3_single_entry(self):
        delta = extract_shape_key_delta(self.config, self.ids, self.deltas, 3)
        self.assertIsNotNone(delta)
        self.assertEqual(delta.count, 1)
        np.testing.assert_array_equal(delta.vertex_ids, [35])

    def test_extract_empty_key_is_none(self):
        self.assertIsNone(extract_shape_key_delta(self.config, self.ids, self.deltas, 1))

    def test_extract_rejects_out_of_range_key(self):
        self.assertIsNone(extract_shape_key_delta(self.config, self.ids, self.deltas, 127))
        self.assertIsNone(extract_shape_key_delta(self.config, self.ids, self.deltas, -1))

    def test_extract_rejects_inconsistent_buffer_sizes(self):
        self.assertIsNone(extract_shape_key_delta(
            self.config, self.ids, self.deltas[:-2], 0))

    def test_apply_sparse_delta(self):
        delta = extract_shape_key_delta(self.config, self.ids, self.deltas, 0)
        positions = np.zeros((100, 3), dtype=np.float32)
        out = apply_shape_key(positions, delta, weight=1.0)
        self.assertGreater(abs(out[14]).sum(), 0)
        self.assertEqual(abs(out[0]).sum(), 0.0)  # untouched vertex
        # weight scaling
        half = apply_shape_key(positions, delta, weight=0.5)
        np.testing.assert_allclose(half[14], out[14] * 0.5, atol=1e-4)


@dataclass
class FakeSection:
    name: str = ''
    lines: list[str] = field(default_factory=list)


class ShapeKeyScanTests(unittest.TestCase):
    def test_scan_pass_with_pools_in_any_order(self):
        run = FakeSection(lines=[
            '$componentid = 3',
            '$shapekeyid = 0',
            '$shapekeyvalue = (sin($breath+1.5)+1)/2',
        ])
        bind = FakeSection(lines=[
            '$componentid = 3',
            'PoolShapeKeyBatchConfigs[0] = Resource_Component3_SKC',
            'PoolShapeKeyVertexIds[0] = Resource_Component3_IDS',
            'PoolShapeKeyVertexOffsets[0] = Resource_Component3_DEL',
            'PoolVertexPositions[0] = Resource_Component3_VB0',
        ])
        # pass section first, pool section second: order must not matter
        passes = scan_shape_key_passes([run, bind])
        self.assertEqual(len(passes), 1)
        p = passes[0]
        self.assertEqual(p.component, '3')
        self.assertEqual(p.key_id, 0)
        self.assertEqual(p.variable, 'breath')
        self.assertAlmostEqual(p.offset, 1.5)
        self.assertEqual(p.ids_resource, 'Resource_Component3_IDS')
        self.assertEqual(p.deltas_resource, 'Resource_Component3_DEL')

    def test_scan_negative_offset(self):
        run = FakeSection(lines=[
            '$componentid = 1',
            '$shapekeyid = 5',
            '$shapekeyvalue = (sin($blink-0.25)+1)/2',
        ])
        passes = scan_shape_key_passes([run])
        self.assertEqual(len(passes), 1)
        self.assertAlmostEqual(passes[0].offset, -0.25)

    def test_scan_ignores_non_shape_sections(self):
        other = FakeSection(lines=['$componentid = 2', 'drawindexed = 1000'])
        self.assertEqual(scan_shape_key_passes([other]), [])


if __name__ == '__main__':
    unittest.main()
