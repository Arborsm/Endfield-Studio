"""Round 41 Track 4 tests: zero-roundtrip EFFMESH v6/v7, meshopt arrays, atlas/diagnostics core."""
from __future__ import annotations

import math
import struct
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from studio.core.effmesh_io import (
    EFFMESH_BLEND_VERTEX_DTYPE,
    EFFMESH_SKIN_DTYPE,
    MAGIC_EFFMESH,
    decode_effmesh_fast,
    encode_effmesh_fast,
    is_effmesh_v7,
    unwrap_effmesh_bytes,
)
from studio.ecosystems.eff.atlas_bindings import build_split_check_index, can_split_materials
from studio.ecosystems.eff.atlas_repacker import (
    _inside,
    _resize_mask_bilinear_nonzero,
    pack_clusters_bitmap,
)
from studio.ecosystems.eff.package_budget import package_budget
from studio.ecosystems.eff.texture_graph import _SectionKvCache, _kv, analyze_graph
from studio.pipeline.efmi.vanilla_base import _Section
from studio.pipeline.shared.meshopt import is_meshopt_available, simplify_effmesh_dict


def _build_full_author_dict(*, version: int = 6, with_shapes: bool = True) -> dict:
    vcount = 6
    verts = [
        0.0, 0.0, 0.0,
        1.0, 0.0, 0.0,
        0.0, 1.0, 0.0,
        1.0, 1.0, 0.0,
        0.5, 0.5, 0.5,
        0.2, 0.8, 0.1,
    ]
    norms = [0.0, 0.0, 1.0] * vcount
    tans = [1.0, 0.0, 0.0, 1.0] * vcount
    cols = [1.0, 0.5, 0.25, 1.0] * vcount
    uv0 = [0.0, 0.0, 1.0, 0.0, 0.0, 1.0, 1.0, 1.0, 0.5, 0.5, 0.2, 0.8]
    uv2 = [0.1, 0.2, 0.3, 0.4] * vcount
    uvs = [uv0, [], uv2, [], [], [], [], []]
    indices = [0, 1, 2, 1, 3, 2, 0, 4, 1, 2, 5, 3]
    submeshes = [(0, 0, 6, 0, 0, 4), (0, 6, 6, 0, 0, 6)]
    skin = [
        ([0.75, 0.25, 0.0, 0.0], [0, 1, 0, 0]),
        ([1.0, 0.0, 0.0, 0.0], [1, 0, 0, 0]),
        ([0.5, 0.5, 0.0, 0.0], [0, 1, 0, 0]),
        ([0.25, 0.75, 0.0, 0.0], [0, 1, 0, 0]),
        ([0.6, 0.4, 0.0, 0.0], [0, 1, 0, 0]),
        ([0.1, 0.9, 0.0, 0.0], [0, 1, 0, 0]),
    ]
    eye = [1.0, 0.0, 0.0, 0.0,
           0.0, 1.0, 0.0, 0.0,
           0.0, 0.0, 1.0, 0.0,
           0.0, 0.0, 0.0, 1.0]
    bindposes = [eye, [x if i % 5 == 0 else (0.5 if i == 12 else 0.0) for i, x in enumerate(eye)]]
    bone_hashes = [111, 222]
    bone_paths = ['Root/Hips', 'Root/Hips/Spine']
    bone_index_paths = ['Root/Hips', 'Root/Hips/Spine']
    bone_sources = [('assets/src.fbx', 'hips', 0), ('assets/src.fbx', 'spine', 1)]
    bone_source_candidates = [
        [('assets/src.fbx', 'hips', 0)],
        [('assets/src.fbx', 'spine', 1), ('assets/alt.fbx', 'spine2', 2)],
    ]
    if with_shapes:
        blend_vertices = [
            (0, (0.01, 0.02, 0.03), (0.0, 0.0, 0.0), (0.0, 0.0, 0.0)),
            (4, (-0.02, 0.0, 0.05), (0.1, 0.0, 0.0), (0.0, 0.1, 0.0)),
        ]
        blend_frames = [('Blink', 0, 2, True, True, False)]
        blend_channels = [('Blink', 999, 0, 1)]
        blend_weights = [100.0]
        additional = [(0.0, 1.0, 0.0), (1.0, 0.0, 0.0)]
    else:
        blend_vertices = []
        blend_frames = []
        blend_channels = []
        blend_weights = []
        additional = []
    return {
        'version': version,
        'coordinate': 'unity-y-up-left-handed',
        'source': 'unit-test',
        'name': 'FullMesh_LOD0',
        'vertex_count': vcount,
        'vertices': verts,
        'normals': norms,
        'tangents': tans,
        'colors': cols,
        'uvs': uvs,
        'indices': indices,
        'submeshes': submeshes,
        'skin': skin,
        'bindposes': bindposes,
        'bone_hashes': bone_hashes,
        'bone_paths': bone_paths,
        'bone_index_paths': bone_index_paths,
        'bone_sources': bone_sources,
        'bone_source_candidates': bone_source_candidates,
        'blend_vertices': blend_vertices,
        'blend_frames': blend_frames,
        'blend_channels': blend_channels,
        'blend_weights': blend_weights,
        'additional': additional,
    }


def _build_grid_mesh(nx: int = 24, ny: int = 24) -> dict:
    verts: list[float] = []
    norms: list[float] = []
    tans: list[float] = []
    cols: list[float] = []
    uv0: list[float] = []
    skin: list[tuple[list[float], list[int]]] = []
    for y in range(ny + 1):
        for x in range(nx + 1):
            u = x / float(nx)
            v = y / float(ny)
            z = 0.05 * math.sin(u * math.pi * 2.0) * math.cos(v * math.pi * 2.0)
            verts.extend([u, v, z])
            norms.extend([0.0, 0.0, 1.0])
            tans.extend([1.0, 0.0, 0.0, 1.0])
            cols.extend([u, v, 0.5, 1.0])
            uv0.extend([u, v])
            w0 = 0.25 + 0.5 * u
            skin.append(([w0, 1.0 - w0, 0.0, 0.0], [0, 1, 0, 0]))
    indices: list[int] = []
    row = nx + 1
    for y in range(ny):
        for x in range(nx):
            i0 = y * row + x
            i1 = i0 + 1
            i2 = i0 + row
            i3 = i2 + 1
            indices.extend([i0, i1, i2, i1, i3, i2])
    eye = [1.0 if r == c else 0.0 for r in range(4) for c in range(4)]
    vcount = row * (ny + 1)
    return {
        'version': 6,
        'coordinate': 'unity-y-up-left-handed',
        'source': 'unit-test',
        'name': 'Grid',
        'vertex_count': vcount,
        'vertices': verts,
        'normals': norms,
        'tangents': tans,
        'colors': cols,
        'uvs': [uv0, [], [], [], [], [], [], []],
        'indices': indices,
        'submeshes': [(0, 0, len(indices), 0, 0, vcount)],
        'skin': skin,
        'bindposes': [eye, eye],
        'bone_hashes': [1, 2],
        'bone_paths': ['Root', 'Root/Child'],
        'bone_index_paths': ['Root', 'Root/Child'],
        'bone_sources': [],
        'bone_source_candidates': [[], []],
        'blend_vertices': [],
        'blend_frames': [],
        'blend_channels': [],
        'blend_weights': [],
        'additional': [],
    }


class TestEffmeshFastCodec(unittest.TestCase):
    def test_roundtrip_all_fields_v6_and_v7(self) -> None:
        payload = _build_full_author_dict(version=6, with_shapes=True)
        v6 = encode_effmesh_fast(payload, compress=False)
        self.assertEqual(v6[:8], MAGIC_EFFMESH)
        self.assertEqual(struct.unpack_from('<i', v6, 8)[0], 6)

        decoded = decode_effmesh_fast(v6)
        self.assertTrue(decoded['_effmesh_arrays'])
        self.assertEqual(decoded['skin'].dtype, EFFMESH_SKIN_DTYPE)
        self.assertEqual(decoded['blend_vertices'].dtype, EFFMESH_BLEND_VERTEX_DTYPE)
        self.assertEqual(decoded['bone_paths'], payload['bone_paths'])
        self.assertEqual(decoded['bone_sources'], payload['bone_sources'])
        self.assertEqual(decoded['bone_source_candidates'], payload['bone_source_candidates'])
        self.assertEqual(decoded['blend_frames'], payload['blend_frames'])
        self.assertEqual(decoded['blend_channels'], payload['blend_channels'])
        self.assertEqual(decoded['submeshes'], payload['submeshes'])
        self.assertEqual(decoded['additional'].shape, (2, 3))

        reencoded_v6 = encode_effmesh_fast(decoded, compress=False)
        self.assertEqual(reencoded_v6, v6)

        v7 = encode_effmesh_fast(decoded, compress=True)
        self.assertTrue(is_effmesh_v7(v7))
        self.assertEqual(unwrap_effmesh_bytes(v7), v6)
        self.assertEqual(encode_effmesh_fast(decode_effmesh_fast(v7), compress=False), v6)

    def test_matches_installed_eiem_format_byte_for_byte(self) -> None:
        try:
            from studio.ecosystems.eff.lod_generator import _load_eff_authoring_runtime

            eiem = _load_eff_authoring_runtime()['eiem_format']
        except FileNotFoundError:
            self.skipTest('EFF_Blender addon not installed')

        for with_shapes in (False, True):
            payload = _build_full_author_dict(version=6, with_shapes=with_shapes)
            stock_v6 = eiem.encode_mesh(payload, compress=False)
            stock_v7 = eiem.encode_mesh(payload, compress=True)
            fast_v6 = encode_effmesh_fast(payload, compress=False)
            fast_v7 = encode_effmesh_fast(payload, compress=True)
            self.assertEqual(fast_v6, stock_v6)
            self.assertEqual(fast_v7, stock_v7)

            dec = decode_effmesh_fast(stock_v7)
            self.assertEqual(encode_effmesh_fast(dec, compress=False), stock_v6)
            self.assertEqual(encode_effmesh_fast(dec, compress=True), stock_v7)

    def test_unknown_version_uses_fallback(self) -> None:
        payload = _build_full_author_dict(version=1, with_shapes=False)
        raw = encode_effmesh_fast(payload, compress=False)
        sentinel = {'fallback': True}
        self.assertIs(decode_effmesh_fast(raw, fallback=lambda _b: sentinel), sentinel)
        with self.assertRaises(ValueError):
            decode_effmesh_fast(raw)


class TestMeshoptReturnArrays(unittest.TestCase):
    def test_return_arrays_parity(self) -> None:
        if not is_meshopt_available():
            self.skipTest('eff_meshopt native library not available')
        mesh = _build_grid_mesh()
        out_list, st_list = simplify_effmesh_dict(
            mesh, 0.5, min_triangles=16, return_arrays=False
        )
        out_arr, st_arr = simplify_effmesh_dict(
            mesh, 0.5, min_triangles=16, return_arrays=True
        )
        self.assertTrue(st_list['simplified'])
        self.assertEqual(st_arr, st_list)
        self.assertIsInstance(out_arr['vertices'], np.ndarray)
        self.assertIsInstance(out_arr['indices'], np.ndarray)
        self.assertEqual(out_arr['skin'].dtype, EFFMESH_SKIN_DTYPE)
        np.testing.assert_array_equal(out_arr['vertices'], np.asarray(out_list['vertices'], dtype='<f4'))
        np.testing.assert_array_equal(out_arr['normals'], np.asarray(out_list['normals'], dtype='<f4'))
        np.testing.assert_array_equal(out_arr['tangents'], np.asarray(out_list['tangents'], dtype='<f4'))
        np.testing.assert_array_equal(out_arr['colors'], np.asarray(out_list['colors'], dtype='<f4'))
        np.testing.assert_array_equal(out_arr['uvs'][0], np.asarray(out_list['uvs'][0], dtype='<f4'))
        np.testing.assert_array_equal(out_arr['indices'], np.asarray(out_list['indices'], dtype='<u4'))
        self.assertEqual(out_arr['submeshes'], out_list['submeshes'])
        self.assertEqual(encode_effmesh_fast(out_arr, compress=False), encode_effmesh_fast(out_list, compress=False))


class TestDiagnosticsAndAtlasCore(unittest.TestCase):
    def test_can_split_materials_index_parity(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / 'materials').mkdir()
            (root / 'materials' / 'm1.effres').write_bytes(b'ok')
            (root / 'materials' / 'm2.effres').write_bytes(b'ok')
            sections = [
                _Section('Mod', ['format=3', 'controls=ini']),
                _Section('MaterialA', ['path=materials/m1.effres']),
                _Section('MaterialB', ['path=materials/m2.effres']),
                _Section('Part1', ['material=MaterialA', '; comment MaterialB']),
                _Section('Part2', ['material=MaterialA']),
                _Section('Part3', ['material=MaterialB']),
                _Section('Rule1', ['target=Part3', 'do=foo(MaterialB)']),
            ]
            idx = build_split_check_index(root, sections)
            rec_a_both = [
                {'partIds': ['Part1'], 'materials': {'MaterialA'}},
                {'partIds': ['Part2'], 'materials': {'MaterialA'}},
            ]
            rec_a_one = [
                {'partIds': ['Part1'], 'materials': {'MaterialA'}},
                {'partIds': ['Part3'], 'materials': {'MaterialB'}},
            ]
            self.assertEqual(
                can_split_materials(root, sections, rec_a_both, index=idx),
                can_split_materials(root, sections, rec_a_both),
            )
            self.assertTrue(can_split_materials(root, sections, rec_a_both, index=idx))
            self.assertEqual(
                can_split_materials(root, sections, rec_a_one, index=idx),
                can_split_materials(root, sections, rec_a_one),
            )
            self.assertFalse(can_split_materials(root, sections, rec_a_one, index=idx))
            # Unrelated group referencing MaterialA only inside Part1+Part2
            rec_a_partial = [
                {'partIds': ['Part1'], 'materials': {'MaterialA'}},
                {'partIds': ['PartX'], 'materials': set()},
            ]
            self.assertEqual(
                can_split_materials(root, sections, rec_a_partial, index=idx),
                can_split_materials(root, sections, rec_a_partial),
            )
            self.assertFalse(can_split_materials(root, sections, rec_a_partial, index=idx))

    def test_inside_rejects_traversal_and_symlink(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve() / 'pkg'
            outside = Path(td).resolve() / 'out'
            (root / 'textures').mkdir(parents=True)
            outside.mkdir(parents=True)
            (root / 'textures' / 'a.dds').write_bytes(b'x')
            (outside / 'b.dds').write_bytes(b'y')
            cache: dict[str, bool] = {}
            self.assertTrue(_inside(root, 'textures/a.dds', _root_resolved_ok=True, _cache=cache))
            self.assertTrue(_inside(root, 'textures/missing.dds', _root_resolved_ok=True, _cache=cache))
            for bad in ('', '../out/b.dds', 'textures/../a.dds', 'C:/x.dds', '/abs/a.dds', 'a/./b.dds'):
                self.assertFalse(_inside(root, bad, _root_resolved_ok=True, _cache=cache), bad)
            try:
                (root / 'textures' / 'link.dds').symlink_to(outside / 'b.dds')
            except OSError:
                return
            self.assertFalse(_inside(root, 'textures/link.dds', _root_resolved_ok=True, _cache=cache))

    def test_texture_graph_kv_cache_parity(self) -> None:
        sec = _Section('TextureA', [
            '; ignored=1',
            'dds = textures/a.dds ; inline comment',
            'DDS = textures/other.dds',
            'Linear = true',
        ])
        orig_lines = list(sec.lines)
        cache = _SectionKvCache()
        for key in ('dds', 'DDS', 'linear', 'Linear', 'missing'):
            self.assertEqual(_kv(sec, key, cache), _kv(sec, key))
        self.assertEqual(sec.lines, orig_lines)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / 'mod.ini').write_text('[Mod]\nformat=3\n', encoding='utf-8')
            g = analyze_graph(root, [_Section('Mod', ['format=3']), sec])
            self.assertIn('textures/a.dds', g['blocked'])

    def test_package_budget_accepts_preparsed_sections(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / 'textures').mkdir()
            (root / 'textures' / 'plain.dds').write_bytes(b'x' * 16)
            ini_text = '[Mod]\nformat=3\n[TexturePlain]\ndds=textures/plain.dds\n'
            (root / 'mod.ini').write_text(ini_text, encoding='utf-8')
            parsed = [
                _Section('Mod', ['format=3']),
                _Section('TexturePlain', ['dds=textures/plain.dds']),
            ]
            from_disk = package_budget(root)
            from_mem = package_budget(root, sections=parsed, graph={})
            self.assertEqual(from_mem, from_disk)

    def test_pack_clusters_bitmap_cache_and_mask_resize_parity(self) -> None:
        rng = np.random.default_rng(42)
        m1 = np.zeros((64, 48), dtype=bool)
        m1[4:56, 6:42] = rng.random((52, 36)) > 0.35
        m2 = np.zeros((40, 40), dtype=bool)
        m2[2:38, 2:38] = True
        clusters = [
            {'id': 0, 'u0': 0.0, 'v0': 0.0, 'u1': 0.25, 'v1': 0.25, 'mask': m1},
            {'id': 1, 'u0': 0.5, 'v0': 0.5, 'u1': 0.75, 'v1': 0.75, 'mask': m2},
        ]
        # Verify mask resampling matches PIL(BILINEAR) > 0 across several sizes
        for pw, ph in ((1, 1), (4, 5), (12, 16), (48, 64), (70, 50)):
            pil_mask = np.asarray(
                Image.fromarray((m1 * 255).astype(np.uint8)).resize((pw, ph), Image.Resampling.BILINEAR)
            ) > 0
            np_mask = _resize_mask_bilinear_nonzero(m1, pw, ph)
            np.testing.assert_array_equal(np_mask, pil_mask)

        uncached = pack_clusters_bitmap(clusters, 1024, 1024, 512, 512, 0.8, cell_px=16, margin_px=8)
        bb_cache: dict = {}
        cached_1 = pack_clusters_bitmap(
            clusters, 1024, 1024, 512, 512, 0.8, cell_px=16, margin_px=8, _bitboard_cache=bb_cache
        )
        cached_2 = pack_clusters_bitmap(
            clusters, 1024, 1024, 512, 512, 0.8, cell_px=16, margin_px=8, _bitboard_cache=bb_cache
        )
        self.assertIsNotNone(uncached)
        self.assertEqual(
            [(p['cluster']['id'], p['dstX0'], p['dstY0']) for p in cached_1],
            [(p['cluster']['id'], p['dstX0'], p['dstY0']) for p in uncached],
        )
        self.assertEqual(
            [(p['cluster']['id'], p['dstX0'], p['dstY0']) for p in cached_2],
            [(p['cluster']['id'], p['dstX0'], p['dstY0']) for p in uncached],
        )


if __name__ == '__main__':
    unittest.main()
