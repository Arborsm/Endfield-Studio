"""Unit tests for Track D BEM conversion & audit fast-paths and parity."""
from __future__ import annotations

import json
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

from studio.ecosystems.bem import audits
from studio.ecosystems.bem import converter
from studio.ecosystems.bem import reader


def _reference_encode_sparse(dense_deltas: np.ndarray, *, epsilon: float = 1e-6) -> tuple[bytes, int]:
    arr = np.asarray(dense_deltas, dtype=np.float32).reshape((-1, 3))
    mag = np.linalg.norm(arr, axis=1)
    active_idx = np.flatnonzero(np.isfinite(mag) & (mag > epsilon))
    count = int(active_idx.size)
    hdr = json.dumps({'count': count, 'encoding': 'sparse-position-f32'}, separators=(',', ':')).encode('utf-8')
    out = bytearray()
    out.extend(struct.pack('<I', len(hdr)))
    out.extend(hdr)
    for vi in active_idx:
        dx, dy, dz = float(arr[vi, 0]), float(arr[vi, 1]), float(arr[vi, 2])
        out.extend(struct.pack('<I3f', int(vi), dx, dy, dz))
    return bytes(out), count


class TrackDBemPerfTests(unittest.TestCase):
    def test_encode_sparse_position_deltas_byte_identical(self):
        rng = np.random.default_rng(7)
        deltas = np.zeros((500, 3), dtype=np.float32)
        deltas[[0, 13, 42, 499]] = rng.normal(size=(4, 3)).astype(np.float32)
        deltas[100] = [1e-7, 0.0, 0.0]
        deltas[200] = [np.nan, 1.0, 0.0]
        deltas[300] = [np.inf, 0.0, 0.0]

        actual_bytes, actual_cnt = converter.encode_sparse_position_deltas(deltas)
        expected_bytes, expected_cnt = _reference_encode_sparse(deltas)
        self.assertEqual(actual_cnt, expected_cnt)
        self.assertEqual(actual_bytes, expected_bytes)

        empty_bytes, empty_cnt = converter.encode_sparse_position_deltas(np.zeros((10, 3), dtype=np.float32))
        exp_empty_bytes, exp_empty_cnt = _reference_encode_sparse(np.zeros((10, 3), dtype=np.float32))
        self.assertEqual(empty_cnt, exp_empty_cnt)
        self.assertEqual(empty_bytes, exp_empty_bytes)

    def test_audit_skips_texture_payloads_and_catches_bad_indices_and_skin(self):
        with TemporaryDirectory() as td:
            bem_path = Path(td) / 'sample.bem'
            v0 = b'\x00' * (3 * 16)
            v1 = b'\x00' * (3 * 8)
            skin_good = (
                struct.pack('<4H4B', 65535, 0, 0, 0, 0, 0, 0, 0)
                + struct.pack('<4H4B', 32768, 32767, 0, 0, 0, 1, 0, 0)
                + struct.pack('<4H4B', 65535, 0, 0, 0, 1, 0, 0, 0)
            )
            ib_good = struct.pack('<3H', 0, 1, 2)
            tex_blob = b'\xAA' * 65536
            manifest = {
                'schema': 1,
                'package_id': 'test-pkg',
                'name': 'test',
                'target': {
                    'character_id': 'chr_test',
                    'components': [{'id': 0, 'bone_names': ['root', 'spine']}],
                },
                'meshes': [{
                    'vertex_count': 3,
                    'index_count': 3,
                    'index_size': 2,
                    'indices': 3,
                    'streams': [
                        {'stride': 16, 'payload': 0},
                        {'stride': 8, 'payload': 1},
                        {'stride': 12, 'payload': 2},
                    ],
                    'bones': [
                        {'component': 0, 'index': 0, 'name': 'root'},
                        {'component': 0, 'index': 1, 'name': 'spine'},
                    ],
                }],
                'textures': [{'width': 64, 'height': 64, 'payload': 4}],
            }
            converter.write_bem_binary(bem_path, manifest, [v0, v1, skin_good, ib_good, tex_blob], minor=0)

            orig_read = reader.read_bem_payloads
            requested_ids = []

            def spy_read(path, payload_ids=None):
                requested_ids.append(None if payload_ids is None else set(payload_ids))
                return orig_read(path, payload_ids)

            with patch.object(audits, 'read_bem_payloads', side_effect=spy_read):
                report = audits.audit_bem_package(bem_path)
            self.assertTrue(report['ok'], report['errors'])
            self.assertEqual(requested_ids, [{0, 1, 2, 3}])

            # Now write corrupted skin + OOB index and confirm vectorized checks catch both.
            skin_bad = (
                struct.pack('<4H4B', 1000, 0, 0, 0, 0, 0, 0, 0)  # bad weight sum
                + struct.pack('<4H4B', 65535, 0, 0, 0, 5, 0, 0, 0)  # bad bone ref
                + struct.pack('<4H4B', 65535, 0, 0, 0, 1, 0, 0, 0)
            )
            ib_bad = struct.pack('<3H', 0, 1, 9)  # OOB vertex index
            converter.write_bem_binary(bem_path, manifest, [v0, v1, skin_bad, ib_bad, tex_blob], minor=0)
            bad_report = audits.audit_bem_package(bem_path)
            self.assertFalse(bad_report['ok'])
            self.assertEqual(bad_report['meshes'][0]['bad_weight_sums'], 1)
            self.assertEqual(bad_report['meshes'][0]['bad_bone_refs'], 1)
            self.assertTrue(any('out-of-range vertex indices' in e for e in bad_report['errors']))


if __name__ == '__main__':
    unittest.main()
