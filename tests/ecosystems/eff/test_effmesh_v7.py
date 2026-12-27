"""Tests for EFFMESH v7 (zlib-wrapped v6) full-stack Python support."""
from __future__ import annotations

import ctypes
import hashlib
import struct
import tempfile
import unittest
import zlib
from pathlib import Path

import numpy as np

from studio.core.characters import _official_live_ib_hashes, _official_lod0_index_counts
from studio.core.effmesh_io import (
    EFFMESH_MAX_UNCOMPRESSED,
    MAGIC_EFFMESH,
    is_effmesh_v7,
    read_effmesh_bone_paths,
    read_effmesh_skin_metadata,
    unwrap_effmesh_bytes,
    wrap_effmesh_v7,
)
from studio.ecosystems.eff.atlas_repacker import (
    _extract_uv_clusters_from_meshes,
    _parse_effmesh_uv0_indices,
    _read_mesh_uv0_indices,
)
from studio.ecosystems.eff.lod_generator import (
    _encode_effmesh_v7,
    _export_typed_meshes_chunked,
    _read_format3_mesh_snapshot,
)
from studio.pipeline.blender.bone_slots import read_effmesh_slot_metadata
from studio.pipeline.efmi.resource_dedupe import _author_digest, dedupe_mesh_resources
from studio.pipeline.efmi.vanilla_base import _authored_mesh_info, _native_mesh_bounds
from studio.viewer.npcs import _effmesh_bone_table

_ENVELOPE = struct.Struct('<16sIIQQ32s')


def _varint(n: int) -> bytes:
    out = bytearray()
    v = int(n)
    while True:
        b = v & 0x7F
        v >>= 7
        if v:
            out.append(b | 0x80)
        else:
            out.append(b)
            break
    return bytes(out)


def _str(s: str) -> bytes:
    raw = s.encode('utf-8')
    return _varint(len(raw)) + raw


def _f32_arr(vals: list[float]) -> bytes:
    buf = bytearray(struct.pack('<i', len(vals)))
    if vals:
        buf.extend(struct.pack(f'<{len(vals)}f', *vals))
    return bytes(buf)


def _build_effmesh(
    *,
    version: int = 6,
    name: str = 'S_actor_test_body_01_lod0',
    num_tris: int = 1,
    z_values: tuple[float, float, float] = (0.5, 1.0, 1.5),
    bone_paths: list[str] | None = None,
    bone_hashes: list[int] | None = None,
) -> bytes:
    """Build a complete valid EFFMESH v1/v6 payload."""
    if bone_paths is None:
        bone_paths = ['Root/Bip001', 'Root/Bip001/Bip001_Spine']
    if bone_hashes is None:
        bone_hashes = [101 + i for i in range(len(bone_paths))]
    vcount = num_tris * 3
    verts: list[float] = []
    norms: list[float] = []
    uv0: list[float] = []
    for t in range(num_tris):
        z0, z1, z2 = z_values
        verts.extend([0.0, 0.0, z0, 0.25, 0.0, z1, 0.0, 0.25, z2])
        norms.extend([0.0, 0.0, 1.0] * 3)
        uv0.extend([0.1, 0.1, 0.4, 0.1, 0.1, 0.4])
    indices = list(range(vcount))

    out = bytearray()
    out.extend(MAGIC_EFFMESH)
    out.extend(struct.pack('<i', version))
    out.extend(_str('unity-y-up-left-handed'))
    out.extend(_str('unit-test'))
    out.extend(_str(name))
    out.extend(struct.pack('<i', vcount))
    out.extend(_f32_arr(verts))
    out.extend(_f32_arr(norms))
    out.extend(_f32_arr([]))  # tangents
    out.extend(_f32_arr([]))  # colors
    out.extend(_f32_arr(uv0))
    for _ in range(7):
        out.extend(_f32_arr([]))
    out.extend(struct.pack('<i', len(indices)))
    out.extend(struct.pack(f'<{len(indices)}I', *indices))
    out.extend(struct.pack('<i', 1))  # 1 submesh
    out.extend(struct.pack('<i5I', 0, 0, len(indices), 0, 0, vcount))
    # Skin
    out.extend(struct.pack('<i', vcount))
    for _ in range(vcount):
        out.extend(struct.pack('<4f4I', 1.0, 0.0, 0.0, 0.0, 0, 0, 0, 0))
    # Bindposes (identity 4x4 each)
    eye = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]
    out.extend(struct.pack('<i', len(bone_paths)))
    for _ in bone_paths:
        out.extend(struct.pack('<16f', *eye))
    # Bone hashes
    out.extend(struct.pack('<i', len(bone_hashes)))
    if bone_hashes:
        out.extend(struct.pack(f'<{len(bone_hashes)}I', *bone_hashes))
    # Bone paths + bone_index_paths
    out.extend(struct.pack('<i', len(bone_paths)))
    for p in bone_paths:
        out.extend(_str(p))
    out.extend(struct.pack('<i', len(bone_paths)))
    for p in bone_paths:
        out.extend(_str(p))
    # bone_sources + bone_source_candidates
    out.extend(struct.pack('<i', 0))
    out.extend(struct.pack('<i', len(bone_paths)))
    for _ in bone_paths:
        out.extend(struct.pack('<i', 0))
    # blend_vertices, blend_frames, blend_channels, blend_weights, additional
    out.extend(struct.pack('<iiiii', 0, 0, 0, 0, 0))
    return bytes(out)


def _pack_meta_val(value: int | str) -> bytes:
    if isinstance(value, int):
        return struct.pack('<Q', value)
    raw = value.encode('utf-8')
    return struct.pack('<Q', len(raw)) + raw


def _write_format3_effres(
    path: Path,
    author_data: bytes,
    *,
    part: str = 'PartBody',
    vertex_count: int = 3,
    index_count: int = 3,
    bone_paths: list[str] | None = None,
    native_bytes: bytes = b'NATIVE_CAB_DATA',
) -> Path:
    if bone_paths is None:
        bone_paths = ['Root/Bip001', 'Root/Bip001/Bip001_Spine']
    meta = bytearray()
    meta.extend(_pack_meta_val('EFF_AUTHOR_RESOURCE_METADATA/3'))
    meta.extend(_pack_meta_val(1))
    for field in (part, f'meshes/{path.name}', 'assets/test/body.asset', 'marker', '0' * 64, 'MaterialBody'):
        meta.extend(_pack_meta_val(field))
    meta.extend(_pack_meta_val(vertex_count))
    meta.extend(_pack_meta_val(index_count))
    meta.extend(_pack_meta_val(len(bone_paths)))
    for bp in bone_paths:
        meta.extend(_pack_meta_val(bp))
    meta.extend(_pack_meta_val(0))  # shape_names
    meta.extend(_pack_meta_val(0))  # binding hashes
    meta.extend(_pack_meta_val(0))  # bone bounds
    meta.extend(_pack_meta_val(0))  # selected native fields
    meta.extend(_pack_meta_val(len(native_bytes)))
    meta.extend(_pack_meta_val(len(author_data)))
    meta.extend(_pack_meta_val(hashlib.sha256(author_data).hexdigest().upper()))
    meta_bytes = bytes(meta)
    payload = native_bytes + author_data
    header = _ENVELOPE.pack(
        b'EFF_AUTHOR_FILE3', 3, 1, len(meta_bytes), len(payload), hashlib.sha256(meta_bytes).digest()
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(header + meta_bytes + payload)
    return path


class TestEffMeshV7Codec(unittest.TestCase):
    def test_v6_v7_roundtrip_and_passthrough(self) -> None:
        v6 = _build_effmesh(version=6, num_tris=12)
        v1 = _build_effmesh(version=1, num_tris=4)

        self.assertFalse(is_effmesh_v7(v6))
        self.assertFalse(is_effmesh_v7(v1))
        self.assertEqual(unwrap_effmesh_bytes(v6), v6)
        self.assertEqual(unwrap_effmesh_bytes(v1), v1)

        v7 = wrap_effmesh_v7(v6)
        self.assertTrue(is_effmesh_v7(v7))
        self.assertEqual(v7[:8], MAGIC_EFFMESH)
        self.assertEqual(struct.unpack_from('<i', v7, 8)[0], 7)
        self.assertEqual(struct.unpack_from('<I', v7, 12)[0], len(v6))
        self.assertLess(len(v7), len(v6))
        self.assertEqual(unwrap_effmesh_bytes(v7), v6)

    def test_wrap_rejects_non_v6(self) -> None:
        v1 = _build_effmesh(version=1)
        v6 = _build_effmesh(version=6)
        v7 = wrap_effmesh_v7(v6)
        for bad in (b'', b'BADMAGIC\x06\x00\x00\x00', MAGIC_EFFMESH, v1, v7):
            with self.assertRaises(ValueError):
                wrap_effmesh_v7(bad)

    def test_unwrap_rejects_corrupt_truncated_trailing_and_wrong_inner_version(self) -> None:
        v6 = _build_effmesh(version=6, num_tris=10)
        v7 = wrap_effmesh_v7(v6)

        # Bad magic / too short
        with self.assertRaises(ValueError):
            unwrap_effmesh_bytes(b'NOT_MESH\x06\x00\x00\x00')
        with self.assertRaises(ValueError):
            unwrap_effmesh_bytes(b'EFFMESH\x00\x07')
        # Truncated v7 header (<16 bytes)
        with self.assertRaises(ValueError):
            unwrap_effmesh_bytes(v7[:14])
        # Invalid raw_len (<12 or > EFFMESH_MAX_UNCOMPRESSED)
        with self.assertRaises(ValueError):
            unwrap_effmesh_bytes(MAGIC_EFFMESH + struct.pack('<iI', 7, 11) + v7[16:])
        with self.assertRaises(ValueError):
            unwrap_effmesh_bytes(
                MAGIC_EFFMESH + struct.pack('<iI', 7, EFFMESH_MAX_UNCOMPRESSED + 1) + v7[16:]
            )
        # Empty compressed payload
        with self.assertRaises(ValueError):
            unwrap_effmesh_bytes(v7[:16])
        # Corrupted zlib bytes
        corrupt = bytearray(v7)
        corrupt[20] ^= 0xFF
        with self.assertRaises(ValueError):
            unwrap_effmesh_bytes(bytes(corrupt))
        # Truncated zlib stream (missing adler32 trailer & mid-stream)
        with self.assertRaises(ValueError):
            unwrap_effmesh_bytes(v7[:-2])
        with self.assertRaises(ValueError):
            unwrap_effmesh_bytes(v7[: 16 + max(1, (len(v7) - 16) // 2)])
        # Trailing garbage after complete zlib stream
        with self.assertRaises(ValueError):
            unwrap_effmesh_bytes(v7 + b'\x00')
        # Declared raw_len mismatch (smaller and larger than actual)
        with self.assertRaises(ValueError):
            unwrap_effmesh_bytes(MAGIC_EFFMESH + struct.pack('<iI', 7, len(v6) - 1) + v7[16:])
        with self.assertRaises(ValueError):
            unwrap_effmesh_bytes(MAGIC_EFFMESH + struct.pack('<iI', 7, len(v6) + 1) + v7[16:])
        # Wrong inner version (v1 compressed inside v7 wrapper)
        v1 = _build_effmesh(version=1, num_tris=10)
        bad_inner_ver = MAGIC_EFFMESH + struct.pack('<iI', 7, len(v1)) + zlib.compress(v1, 6)
        with self.assertRaises(ValueError):
            unwrap_effmesh_bytes(bad_inner_ver)
        # Wrong inner magic
        bad_magic_raw = b'BADMAGIC' + struct.pack('<i', 6) + b'\x00' * 32
        bad_inner_magic = (
            MAGIC_EFFMESH + struct.pack('<iI', 7, len(bad_magic_raw)) + zlib.compress(bad_magic_raw, 6)
        )
        with self.assertRaises(ValueError):
            unwrap_effmesh_bytes(bad_inner_magic)

    def test_skin_metadata_and_bone_paths_v6_vs_v7(self) -> None:
        v6 = _build_effmesh(version=6, num_tris=4)
        v7 = wrap_effmesh_v7(v6)
        with tempfile.TemporaryDirectory() as td:
            p6 = Path(td) / 'mesh_v6.mesh'
            p7 = Path(td) / 'mesh_v7.mesh'
            p6.write_bytes(v6)
            p7.write_bytes(v7)
            m6 = read_effmesh_skin_metadata(p6)
            m7 = read_effmesh_skin_metadata(p7)
            self.assertEqual(m6['name'], m7['name'])
            self.assertEqual(m6['vertex_count'], m7['vertex_count'])
            self.assertEqual(m6['index_count'], m7['index_count'])
            self.assertEqual(m6['bone_paths'], m7['bone_paths'])
            np.testing.assert_array_equal(m6['bindposes'], m7['bindposes'])
            self.assertEqual(read_effmesh_bone_paths(p6), read_effmesh_bone_paths(p7))


class TestEffMeshV7Integrations(unittest.TestCase):
    def test_bone_slots_reads_raw_and_format3_v7_with_decoy_native_magic(self) -> None:
        v6 = _build_effmesh(version=6, num_tris=5)
        v7 = wrap_effmesh_v7(v6)
        decoy_native = b'CAB_HDR' + MAGIC_EFFMESH + b'GARBAGE_DECOY_BYTES'
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            raw6 = root / 'raw6.mesh'
            raw7 = root / 'raw7.mesh'
            res6 = root / 'res6.effres'
            res7 = root / 'res7.effres'
            raw6.write_bytes(v6)
            raw7.write_bytes(v7)
            _write_format3_effres(res6, v6, vertex_count=15, index_count=15, native_bytes=decoy_native)
            _write_format3_effres(res7, v7, vertex_count=15, index_count=15, native_bytes=decoy_native)

            expected = read_effmesh_slot_metadata(raw6, need_indices=True)
            self.assertEqual(expected['vertex_count'], 15)
            self.assertEqual(expected['index_count'], 15)
            self.assertEqual(expected['indices'], list(range(15)))
            self.assertEqual(expected['bone_paths'], ['Root/Bip001', 'Root/Bip001/Bip001_Spine'])
            for path in (raw7, res6, res7):
                self.assertEqual(read_effmesh_slot_metadata(path, need_indices=True), expected)
                no_idx = read_effmesh_slot_metadata(path, need_indices=False)
                self.assertEqual(no_idx['bone_paths'], expected['bone_paths'])
                self.assertEqual(no_idx['index_count'], 15)

    def test_resource_dedupe_v6_and_v7_produce_identical_digests_and_merge(self) -> None:
        v6 = _build_effmesh(version=6, num_tris=6)
        v7 = wrap_effmesh_v7(v6)
        decoy_native = b'UNITY_NATIVE' + MAGIC_EFFMESH + b'\x01\x02\x03\x04'
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            a = _write_format3_effres(
                root / 'meshes' / 'a.effres', v6, part='PartA', vertex_count=18, index_count=18,
                native_bytes=decoy_native,
            )
            b = _write_format3_effres(
                root / 'meshes' / 'b.effres', v7, part='PartB', vertex_count=18, index_count=18,
                native_bytes=b'DIFFERENT_NATIVE_PADDING',
            )
            self.assertEqual(_author_digest(a), _author_digest(b))
            self.assertEqual(_author_digest(a), hashlib.sha256(v6).digest())

            # Corrupted v7 returns None
            bad_v7 = bytearray(v7)
            bad_v7[20] ^= 0xFF
            bad = _write_format3_effres(
                root / 'meshes' / 'bad.effres', bytes(bad_v7), part='PartBad',
                vertex_count=18, index_count=18,
            )
            self.assertIsNone(_author_digest(bad))

            # Full dedupe_mesh_resources merges v6 + v7 into a single shared mesh
            (root / 'mod.ini').write_text(
                '\n'.join([
                    '[Mod]', 'format=3', 'id=v7dedupe', '',
                    '[MeshA]', 'path=meshes/a.effres', '',
                    '[MeshB]', 'path=meshes/b.effres', '',
                    '[PartA]', 'mesh=MeshA', 'material=Mat1', 'visible=1', '',
                    '[PartB]', 'mesh=MeshB', 'material=Mat2', 'visible=1', '',
                ]),
                encoding='utf-8',
            )
            report = dedupe_mesh_resources(root)
            self.assertEqual(len(report), 1)
            self.assertEqual(report[0]['unique_meshes'], 1)
            self.assertEqual(report[0]['removed_meshes'], 1)
            self.assertFalse((root / 'meshes' / 'b.effres').exists())

    def test_atlas_repacker_parses_v7_mesh_and_effres(self) -> None:
        v6 = _build_effmesh(version=6, num_tris=3)
        v7 = wrap_effmesh_v7(v6)
        uv6, idx6, vc6, ic6 = _parse_effmesh_uv0_indices(v6)
        uv7, idx7, vc7, ic7 = _parse_effmesh_uv0_indices(v7)
        self.assertEqual((vc6, ic6), (vc7, ic7))
        np.testing.assert_array_equal(uv6, uv7)
        np.testing.assert_array_equal(idx6, idx7)

        class FailFullDecode:
            def read_format3_mesh_resource(self, _path):
                raise AssertionError('direct v7 UV reader should succeed without addon fallback')

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            mpath = _write_format3_effres(
                root / 'meshes' / 'v7.effres', v7, vertex_count=9, index_count=9
            )
            uv_res, idx_res = _read_mesh_uv0_indices(mpath)
            np.testing.assert_array_equal(uv_res, uv6)
            np.testing.assert_array_equal(idx_res, idx6)

            info = _extract_uv_clusters_from_meshes(
                root, ['meshes/v7.effres'], FailFullDecode(), grid_size=64, use_backup=False
            )
            self.assertFalse(info['wrapUnsafe'])
            self.assertEqual(info['meshTris'], 3)
            self.assertEqual(len(info['clusters']), 1)

    def test_lod_generator_reads_v7_on_legacy_addon_and_falls_back_on_legacy_dll(self) -> None:
        v6 = _build_effmesh(version=6, num_tris=20)
        v7 = wrap_effmesh_v7(v6)

        class LegacyEiemFormat:
            def encode_mesh(self, _author_dict):
                return v6

            def decode_mesh(self, raw: bytes):
                if is_effmesh_v7(raw):
                    raise ValueError('legacy addon cannot decode v7')
                return {'vertex_count': 60, 'indices': list(range(60)), 'version': 6}

            def read_format3_mesh_resource(self, _path):
                raise ValueError('legacy addon read_format3 fails on v7')

        legacy_fmt = LegacyEiemFormat()
        encoded = _encode_effmesh_v7(legacy_fmt, {})
        self.assertTrue(is_effmesh_v7(encoded))
        self.assertEqual(unwrap_effmesh_bytes(encoded), v6)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            effres_path = _write_format3_effres(
                root / 'meshes' / 'lod0.effres', v7, vertex_count=60, index_count=60
            )
            decoded = _read_format3_mesh_snapshot(legacy_fmt, effres_path)
            self.assertEqual(decoded['vertex_count'], 60)
            self.assertEqual(decoded['part'], 'PartBody')

            # Simulate an older eff_author_assets.dll rejecting v7 with 'snapshot signature/version'
            calls: list[bytes] = []

            class FakeLegacyDll:
                def EFF_AuthorAssetsAbi(self) -> int:
                    return 3

                def EFF_AuthorAssets_ExportTypedW(self, ptr, size, _out_dir, resp, _resp_len) -> int:
                    payload = ctypes.string_at(ptr, size)
                    calls.append(payload)
                    if b'EFFMESH\x00\x07\x00\x00\x00' in payload:
                        msg = b'format-3 Mesh snapshot signature/version differs'
                        ctypes.memmove(resp, msg, len(msg) + 1)
                        return 1
                    msg = b'OK'
                    ctypes.memmove(resp, msg, len(msg) + 1)
                    return 0

            tpl = [{
                'kind': 'Mesh',
                'path': 'assets/test/body.asset',
                'asset': 'S_body_lod1',
                'cab': 'CAB-test',
                'pathId': 1,
                'file': str(root / 'snap.bin'),
                'sha256': '0' * 64,
            }]
            meshes = [
                {
                    'partId': f'Part_{i}',
                    'meshId': f'Mesh_{i}',
                    'path': f'meshes/m{i}.effres',
                    'material': 'Mat1',
                    'targetPath': 'assets/test/body.asset',
                    'targetAsset': 'S_body_lod1',
                    'vertices': 60,
                    'indices': 60,
                    'bonePaths': [],
                    'shapeNames': [],
                    'fieldData': {},
                    'authorData': encoded,
                }
                for i in range(2)
            ]
            # Force 2 chunks (max_chunk_bytes=1) so chunk 1 tests fallback and chunk 2 reuses it
            written = _export_typed_meshes_chunked(
                FakeLegacyDll(), 'testmod', tpl, meshes, root, max_chunk_bytes=1
            )
            self.assertEqual(written, ['meshes/m0.effres', 'meshes/m1.effres'])
            # Call 0: chunk 0 with v7 (rejected) -> Call 1: chunk 0 with v6 (ok)
            # Call 2: chunk 1 directly with v6 (ok)
            self.assertEqual(len(calls), 3)
            self.assertIn(b'EFFMESH\x00\x07\x00\x00\x00', calls[0])
            self.assertNotIn(b'EFFMESH\x00\x07\x00\x00\x00', calls[1])
            self.assertIn(b'EFFMESH\x00\x06\x00\x00\x00', calls[1])
            self.assertNotIn(b'EFFMESH\x00\x07\x00\x00\x00', calls[2])
            self.assertIn(b'EFFMESH\x00\x06\x00\x00\x00', calls[2])

    def test_characters_npcs_and_vanilla_base_handle_v7(self) -> None:
        v6 = _build_effmesh(version=6, num_tris=40, z_values=(0.42, 0.9, 1.75))
        v7 = wrap_effmesh_v7(v6)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            dir6 = root / 'chr_test6'
            dir7 = root / 'chr_test7'
            (dir6 / 'meshes').mkdir(parents=True)
            (dir7 / 'meshes').mkdir(parents=True)
            m6 = dir6 / 'meshes' / 'S_actor_test_body_01_lod0.mesh'
            m7 = dir7 / 'meshes' / 'S_actor_test_body_01_lod0.mesh'
            m6.write_bytes(v6)
            m7.write_bytes(v7)

            # characters.py
            self.assertEqual(_official_lod0_index_counts(dir6), {120})
            self.assertEqual(_official_lod0_index_counts(dir7), {120})
            self.assertEqual(_official_live_ib_hashes(dir6), _official_live_ib_hashes(dir7))
            self.assertEqual(len(_official_live_ib_hashes(dir7)), 1)

            # npcs.py
            self.assertEqual(_effmesh_bone_table(m6), _effmesh_bone_table(m7))
            self.assertEqual(
                _effmesh_bone_table(m7),
                {'101': 'Root/Bip001', '102': 'Root/Bip001/Bip001_Spine'},
            )

            # vanilla_base.py
            b6 = _native_mesh_bounds(m6)
            b7 = _native_mesh_bounds(m7)
            self.assertIsNotNone(b6)
            self.assertEqual(b6, b7)
            assert b7 is not None
            self.assertAlmostEqual(b7[0], 0.42, places=5)
            self.assertAlmostEqual(b7[1], 1.75, places=5)

            res7 = _write_format3_effres(
                root / 'pkg' / 'meshes' / 'body.effres', v7, vertex_count=120, index_count=120
            )
            info = _authored_mesh_info(res7, mesh_reader=None)
            self.assertIsNotNone(info)
            assert info is not None
            self.assertAlmostEqual(info[0], 0.42, places=5)
            self.assertAlmostEqual(info[1], 1.75, places=5)
            self.assertEqual(info[2], 40)


if __name__ == '__main__':
    unittest.main()
