"""Regression & parity tests for Track E performance optimizations."""
from __future__ import annotations

import copy
import hashlib
import math
import os
import struct
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from studio.core.effmesh_io import write_effmesh
from studio.core.effres import HEADER_STRUCT, MAGIC_ENVELOPE
from studio.ecosystems.eff.atlas_repacker import _dilate_rgba
from studio.ecosystems.eff.package_budget import _duplicate_base_vertices, package_budget
from studio.ecosystems.eff.texture_graph import analyze_graph
from studio.pipeline.efmi.texture_heuristics import TextureKindInference
from studio.pipeline.efmi.vanilla_base import _Section
from studio.pipeline.shared.meshopt import (
    is_meshopt_available,
    prepare_effmesh_lod_context,
    simplify_effmesh_dict,
)


def _reference_dilate_rgba(canvas: np.ndarray, alpha_mask: np.ndarray, iterations: int = 8) -> np.ndarray:
    if iterations <= 0 or alpha_mask.all() or not alpha_mask.any():
        return canvas.copy()
    filled = np.pad(np.ascontiguousarray(alpha_mask, dtype=bool), 1)
    stride = filled.shape[1]
    rgba = np.ascontiguousarray(canvas).view(np.uint32).reshape(alpha_mask.shape)
    pixels = np.pad(rgba, 1).ravel()
    next_mask = filled.copy()
    for _ in range(iterations):
        edge = next_mask[1:-1, 1:-1]
        np.logical_or(filled[:-2, 1:-1], filled[1:-1, :-2], out=edge)
        edge |= filled[2:, 1:-1]
        edge |= filled[1:-1, 2:]
        edge |= filled[1:-1, 1:-1]
        live = filled.ravel()
        reached = next_mask.ravel()
        dst = np.flatnonzero(reached ^ live)
        if not dst.size:
            break
        src = np.where(live[dst - stride], dst - stride,
                       np.where(live[dst - 1], dst - 1,
                                np.where(live[dst + stride], dst + stride, dst + 1)))
        pixels[dst] = pixels[src]
        filled, next_mask = next_mask, filled
    out = pixels.reshape(filled.shape)[1:-1, 1:-1]
    return np.ascontiguousarray(out.view(np.uint8).reshape(canvas.shape))


def _reference_skin_loop(raw_skin, used_verts, palette: int):
    out = []
    for old_vi in used_verts:
        w, b = raw_skin[old_vi]
        wf = [float(v) if np.isfinite(v) and v > 0.0 else 0.0 for v in w]
        s = sum(wf)
        if s <= 1e-8:
            wf = [1.0, 0.0, 0.0, 0.0]
        else:
            wf = [v / s for v in wf]
        bi = [
            int(idx_v) if (palette <= 0 or 0 <= int(idx_v) < palette) else 0
            for idx_v in b
        ]
        out.append((wf, bi))
    return out


class TestTrackEParity(unittest.TestCase):
    def test_frontier_dilate_matches_reference_exact(self) -> None:
        rng = np.random.default_rng(1234)
        cases = [
            ('empty', np.zeros((16, 16), dtype=bool), 8),
            ('full', np.ones((16, 16), dtype=bool), 8),
            ('zero_iter', rng.random((17, 13)) > 0.5, 0),
            ('single_center', np.pad(np.ones((1, 1), dtype=bool), 7), 8),
            ('checkerboard', (np.indices((31, 29)).sum(axis=0) % 2 == 0), 4),
            ('edges_and_corners', np.pad(np.zeros((18, 22), dtype=bool), 1, constant_values=True), 8),
            ('sparse_islands', rng.random((64, 48)) > 0.92, 8),
        ]
        for name, mask, iters in cases:
            with self.subTest(name=name):
                h, w = mask.shape
                canvas = rng.integers(0, 256, (h, w, 4), dtype=np.uint8)
                canvas[~mask] = 0
                expected = _reference_dilate_rgba(canvas, mask, iterations=iters)
                actual = _dilate_rgba(canvas, mask, iterations=iters)
                np.testing.assert_array_equal(actual, expected)

    @unittest.skipUnless(is_meshopt_available(), 'native eff_meshopt library not built')
    def test_meshopt_vectorized_skin_context_and_copy_unchanged(self) -> None:
        nx, ny = 24, 24
        n = nx * ny
        xs = np.linspace(-1.0, 1.0, nx, dtype=np.float32)
        ys = np.linspace(-1.0, 1.0, ny, dtype=np.float32)
        verts, norms, tangs, uv0, skin = [], [], [], [], []
        for j in range(ny):
            for i in range(nx):
                x, y = float(xs[i]), float(ys[j])
                verts.extend([x, y, 0.1 * math.sin(x * 3.0) * math.cos(y * 3.0)])
                norms.extend([0.0, 0.0, 1.0])
                tangs.extend([1.0, 0.0, 0.0, 1.0])
                uv0.extend([i / (nx - 1), j / (ny - 1)])
                k = j * nx + i
                if k % 17 == 0:
                    skin.append(([float('nan'), -0.5, 0.0, 0.0], [5, -1, 1, 0]))
                elif k % 13 == 0:
                    skin.append(([0.0, float('inf'), 0.25, 0.75], [0, 1, 1, 9]))
                else:
                    skin.append(([0.6, 0.3, 0.1, 0.0], [0, 1, 0, 1]))
        indices = []
        for j in range(ny - 1):
            for i in range(nx - 1):
                a = j * nx + i
                indices.extend([a, a + 1, a + nx + 1, a, a + nx + 1, a + nx])
        author = {
            'version': 6,
            'coordinate': 'unity-y-up-left-handed',
            'source': '',
            'name': 'skin_parity',
            'vertex_count': n,
            'vertices': verts,
            'normals': norms,
            'tangents': tangs,
            'colors': [],
            'uvs': [uv0, [], [], [], [], [], [], []],
            'indices': indices,
            'submeshes': [(0, 0, len(indices), 0, 0, n)],
            'skin': skin,
            'bindposes': [[1.0 if r == c else 0.0 for r in range(4) for c in range(4)]] * 2,
            'bone_hashes': [1, 2],
            'bone_paths': ['root', 'root/a'],
            'bone_index_paths': [],
            'bone_sources': [],
            'bone_source_candidates': [[], []],
            'blend_vertices': [],
            'blend_frames': [],
            'blend_channels': [],
            'blend_weights': [],
            'additional': [],
        }

        same_obj, stats_p = simplify_effmesh_dict(author, 1.0, copy_unchanged=False)
        self.assertIs(same_obj, author)
        self.assertFalse(stats_p['simplified'])

        copied_obj, _ = simplify_effmesh_dict(author, 1.0, copy_unchanged=True)
        self.assertIsNot(copied_obj, author)

        ctx = prepare_effmesh_lod_context(author)
        r1, s1 = simplify_effmesh_dict(author, 0.5, min_triangles=10, context=ctx)
        r2, s2 = simplify_effmesh_dict(copy.deepcopy(author), 0.5, min_triangles=10)
        self.assertTrue(s1['simplified'])
        self.assertEqual(s1, s2)
        self.assertEqual(r1['indices'], r2['indices'])
        self.assertEqual(r1['skin'], r2['skin'])
        self.assertEqual(r1['vertex_count'], r2['vertex_count'])
        # Confirm every surviving skin tuple matches the scalar reference logic.
        pos_map = {(round(verts[i * 3], 6), round(verts[i * 3 + 1], 6), round(verts[i * 3 + 2], 6)): i for i in range(n)}
        used_vis = [
            pos_map[(round(r1['vertices'][i * 3], 6), round(r1['vertices'][i * 3 + 1], 6), round(r1['vertices'][i * 3 + 2], 6))]
            for i in range(r1['vertex_count'])
        ]
        self.assertEqual(used_vis, sorted(used_vis))
        expected_skin = _reference_skin_loop(skin, used_vis, palette=2)
        self.assertEqual(len(r1['skin']), len(expected_skin))
        for (gw, gb), (ew, eb) in zip(r1['skin'], expected_skin):
            self.assertEqual(gb, eb)
            np.testing.assert_allclose(gw, ew, rtol=0.0, atol=1e-15)

    def test_duplicate_base_vertices_matches_direct_sort(self) -> None:
        rng = np.random.default_rng(99)
        verts = 200
        pos = rng.integers(0, 4, (verts, 12), dtype=np.uint8)
        nrm = rng.integers(0, 4, (verts, 12), dtype=np.uint8)
        # Ensure real duplicates exist
        pos[50:80] = pos[0:30]
        nrm[50:80] = nrm[0:30]
        streams = [memoryview(pos.tobytes()), memoryview(nrm.tobytes())]
        got_dups, got_bytes = _duplicate_base_vertices(verts, streams)
        keys = np.hstack([pos, nrm])
        rows = np.ascontiguousarray(keys).view('V24').ravel()
        rows.sort()
        exp_dups = int(np.count_nonzero(rows[1:] == rows[:-1]))
        self.assertEqual((got_dups, got_bytes), (exp_dups, exp_dups * 24))

    def test_package_budget_cache_invalidates_on_same_size_same_mtime_change(self) -> None:
        def _pack(path: Path, uv_val: float) -> bytes:
            raw_path = path.with_suffix('.raw')
            write_effmesh(
                raw_path,
                name='Body',
                vertices=np.array([[0, 0, 1], [1, 0, 1], [0, 1, 1]], dtype=np.float32),
                uvs=(np.array([[0, 0], [uv_val, 0], [0, 1]], dtype=np.float32),),
                indices=np.array([0, 1, 2], dtype=np.uint32),
                submeshes=[(0, 0, 3, 0, 0, 3)],
            )
            raw = raw_path.read_bytes()
            raw_path.unlink()
            author = raw[:8] + struct.pack('<i', 6) + raw[12:]
            native = b'CAB'
            def u64(v: int) -> bytes:
                return struct.pack('<Q', v)
            def s(val: str) -> bytes:
                b = val.encode()
                return u64(len(b)) + b
            meta = b''.join((
                s('EFF_AUTHOR_RESOURCE_METADATA/3'), u64(1), s('PartBody'),
                s('body.effres'), s('assets/body.asset'), s('marker'),
                s(hashlib.sha256(native).hexdigest()), s('MaterialBody'),
                u64(3), u64(3), u64(0), u64(0),
                u64(0), u64(0), u64(0), u64(len(native)), u64(len(author)),
                s(hashlib.sha256(author).hexdigest()),
            ))
            payload = HEADER_STRUCT.pack(
                MAGIC_ENVELOPE, 3, 1, len(meta), len(native) + len(author), hashlib.sha256(meta).digest(),
            ) + meta + native + author
            path.write_bytes(payload)
            return payload

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            mesh = root / 'meshes' / 'body.effres'
            mesh.parent.mkdir(parents=True)
            p1 = _pack(mesh, 0.0)
            st1 = mesh.stat()
            (root / 'mod.ini').write_text('[Mod]\nformat=3\n[MeshB]\npath=meshes/body.effres\n', encoding='utf-8')
            r1 = package_budget(root, detailed=True)
            self.assertEqual(r1['warnings'], [])
            self.assertEqual(r1['detail']['duplicateBaseVerticesUpperBound'], 0)

            p2 = _pack(mesh, 0.5)
            self.assertEqual(len(p1), len(p2))
            os.utime(mesh, ns=(st1.st_atime_ns, st1.st_mtime_ns))
            r2 = package_budget(root, detailed=True)
            self.assertEqual(r2['warnings'], [])

            # Corrupt one payload byte without updating metadata hash.
            bad = bytearray(p2)
            bad[-1] ^= 0xFF
            mesh.write_bytes(bytes(bad))
            os.utime(mesh, ns=(st1.st_atime_ns, st1.st_mtime_ns))
            r3 = package_budget(root, detailed=True)
            self.assertTrue(any('checksum differs' in w for w in r3['warnings']))

    def test_texture_graph_deduplicated_eval_matches_states_and_namespaces(self) -> None:
        from tests.ecosystems.eff.test_texture_symmetry import _dds, _rgba

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / 'textures').mkdir(parents=True)
            (root / 'meshes').mkdir(parents=True)
            _dds(root / 'textures/a.dds', 128, 128, _rgba([[11] * 128] * 128))
            _dds(root / 'textures/b.dds', 128, 128, _rgba([[22] * 128] * 128))
            _dds(root / 'textures/c.dds', 256, 256, _rgba([[33] * 256] * 256))
            sa = (root / 'textures/a.dds').stat().st_size
            sb = (root / 'textures/b.dds').stat().st_size
            sc = (root / 'textures/c.dds').stat().st_size
            for name in ('a', 'b', 'c'):
                (root / f'meshes/{name}.effres').write_bytes(b'm')
            (root / 'state.ini').write_text('[Values]\n$ns\\sw=1\n', encoding='utf-8')
            sections = [
                _Section('Mod', ['format=3', 'id=g']),
                _Section('TextureA', ['dds=textures/a.dds']),
                _Section('TextureB', ['dds=textures/b.dds']),
                _Section('TextureC', ['dds=textures/c.dds']),
                _Section('MaterialA', ['texture._BaseMap=TextureA']),
                _Section('MaterialB', ['texture._BaseMap=TextureB']),
                _Section('MaterialC', ['texture._BaseMap=TextureC']),
                _Section('MeshA', ['path=meshes/a.effres']),
                _Section('MeshB', ['path=meshes/b.effres']),
                _Section('MeshC', ['path=meshes/c.effres']),
                _Section('PartA1', ['mesh=MeshA', 'material=MaterialA', 'visible=1']),
                _Section('PartB1', ['mesh=MeshB', 'material=MaterialB', 'visible=($sw == 0)']),
                _Section('PartB2', ['mesh=MeshB', 'material=MaterialB', 'visible=($sw == 0)']),
                _Section('PartC1', ['mesh=MeshC', 'material=MaterialC', 'visible=($sw == 1)']),
                _Section('KeySwitch', ['$ns\\sw=0,1']),
            ]
            graph = analyze_graph(root, sections, detailed=False)
            self.assertEqual(graph['budget']['declaredBytes'], sa + sb + sc)
            # In state.ini $ns\sw=1 so A and C are active (B is off).
            self.assertEqual(graph['budget']['currentBytes'], sa + sc)
            self.assertEqual(graph['budget']['worstBytes'], sa + sc)
            # With a declared default of 0, default is A+B while current is A+C.
            sections_with_default = [
                _Section('Constants', ['global persist $ns\\sw = 0']),
                *sections,
            ]
            graph2 = analyze_graph(root, sections_with_default, detailed=False)
            self.assertEqual(graph2['budget']['declaredBytes'], sa + sb + sc)
            self.assertEqual(graph2['budget']['defaultBytes'], sa + sb)
            self.assertEqual(graph2['budget']['currentBytes'], sa + sc)
            self.assertEqual(graph2['budget']['worstBytes'], sa + sc)

    def test_sample_dds_rgb_stats_reuses_pixels_cache(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            dds = Path(td) / 'tex.dds'
            hdr = bytearray(128)
            hdr[:4] = b'DDS '
            hdr[12:16] = (32).to_bytes(4, 'little')
            hdr[16:20] = (32).to_bytes(4, 'little')
            dds.write_bytes(bytes(hdr))
            fake_px = np.full((32, 32, 4), 128, dtype=np.uint8)
            inf = TextureKindInference(Path(td), {})
            inf._texconv_bin = [Path(td) / 'texconv.exe']
            with mock.patch(
                'studio.pipeline.efmi.texture_heuristics._probe_pixels',
                return_value=fake_px,
            ) as probe_mock:
                px = inf.sample_dds_pixels(dds)
                stats = inf.sample_dds_rgb_stats(dds)
                self.assertIsNotNone(px)
                self.assertIsNotNone(stats)
                self.assertEqual(probe_mock.call_count, 1)

            # Reverse order: stats first, then pixels -> still only 1 probe call!
            inf2 = TextureKindInference(Path(td), {})
            inf2._texconv_bin = [Path(td) / 'texconv.exe']
            with mock.patch(
                'studio.pipeline.efmi.texture_heuristics._probe_pixels',
                return_value=fake_px,
            ) as probe_mock:
                stats2 = inf2.sample_dds_rgb_stats(dds)
                px2 = inf2.sample_dds_pixels(dds)
                self.assertIsNotNone(stats2)
                self.assertIsNotNone(px2)
                self.assertEqual(probe_mock.call_count, 1)


if __name__ == '__main__':
    unittest.main()
