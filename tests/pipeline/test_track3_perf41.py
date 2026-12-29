"""Unit tests for Round 41 Track 3 pipeline optimizations and native CRC32C."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from studio.paths import Work
from studio.pipeline.adapters import ini_lines
from studio.pipeline.blender.export import colour_snapshots
from studio.pipeline.blender.export import materials as export_materials
from studio.pipeline.blender.export import textures as export_textures
from studio.pipeline.blender.export import writer_fastpaths
from studio.pipeline.efmi import component_scan
from studio.pipeline.efmi import expressions
from studio.pipeline.efmi import postprocess
from studio.pipeline.efmi import texture_hash
from studio.pipeline.efmi import texture_heuristics
from studio.pipeline.efmi.linear_dds import rgba8_unorm_dds
from studio.pipeline.efmi.model import IniSection, ResourceDef


def _naive_section_line_offsets(sections):
    texts = {}
    offsets = {}
    for section in sections:
        source_ini = getattr(section, 'source_ini', None)
        if source_ini is None:
            offsets[id(section)] = 0
            continue
        path = Path(source_ini)
        if path not in texts:
            texts[path] = path.read_text(encoding='utf-8-sig', errors='replace').splitlines()
        lines = texts[path]
        header = f'[{section.name}]'
        for number in range(len(lines)):
            if lines[number].strip() == header and lines[number + 1:number + 2] == section.lines[:1]:
                offsets[id(section)] = number + 1
                break
    return offsets


class Track3Perf41Tests(unittest.TestCase):
    def test_ini_lines_preindex_parity_and_invalidation(self):
        with TemporaryDirectory() as td:
            ini = Path(td) / 'mod.ini'
            text = (
                '\ufeff[Constants]\n'
                'global $x = 0\n'
                '  [TextureOverrideDup]  \n'
                'hash = 11111111\n'
                '[TextureOverrideDup]\n'
                'hash = 22222222\n'
                '[EmptySection]\n'
            )
            ini.write_text(text, encoding='utf-8')
            s_const = SimpleNamespace(name='Constants', lines=['global $x = 0'], source_ini=ini)
            s_dup1 = SimpleNamespace(name='TextureOverrideDup', lines=['hash = 11111111'], source_ini=ini)
            s_dup2 = SimpleNamespace(name='TextureOverrideDup', lines=['hash = 22222222'], source_ini=ini)
            s_empty = SimpleNamespace(name='EmptySection', lines=[], source_ini=ini)
            s_miss = SimpleNamespace(name='Missing', lines=['a = 1'], source_ini=ini)
            s_none = SimpleNamespace(name='NoSource', lines=[], source_ini=None)
            secs = [s_const, s_dup1, s_dup2, s_empty, s_miss, s_none]

            ini_lines._INI_INDEX_CACHE.clear()
            got_first = ini_lines.section_line_offsets(td, secs)
            expected = _naive_section_line_offsets(secs)
            self.assertEqual(got_first, expected)
            # Second call hits cache and returns identical offsets.
            with patch.object(Path, 'read_text', side_effect=AssertionError('should hit cache')):
                got_cached = ini_lines.section_line_offsets(td, secs)
            self.assertEqual(got_cached, expected)

            # Mutating file size invalidates cache cleanly.
            ini.write_text('\n\n' + text, encoding='utf-8')
            got_updated = ini_lines.section_line_offsets(td, secs)
            self.assertEqual(got_updated, _naive_section_line_offsets(secs))
            self.assertEqual(got_updated[id(s_dup2)], expected[id(s_dup2)] + 2)

    def test_component_scan_section_map_casefold_and_mutation(self):
        s1 = IniSection(name='CommandListFoo', lines=[], namespace='ns\\a')
        s2 = IniSection(name='CommandListBar', lines=[], namespace='ns\\b')
        s3 = IniSection(name='CustomShaderOnlyTail', lines=[], namespace=None)
        smap = component_scan.build_section_map([s1, s2, s3])
        self.assertIs(component_scan.resolve_section_name(smap, 'CommandListFoo'), s1)
        self.assertIs(component_scan.resolve_section_name(smap, 'commandlistfoo'), s1)
        self.assertIs(
            component_scan.resolve_section_name(smap, r'CommandList\NS\A\Foo'), s1
        )
        self.assertIs(
            component_scan.resolve_section_name(smap, r'CustomShader\Other\OnlyTail'), s3
        )
        # Mutation invalidates cached indices safely.
        s4 = IniSection(name='CommandListBaz', lines=[], namespace=None)
        smap['CommandListBaz'] = s4
        self.assertIs(component_scan.resolve_section_name(smap, 'commandlistbaz'), s4)
        copied = smap.copy()
        smap.pop('CommandListBar')
        self.assertIsNone(component_scan.resolve_section_name(smap, 'commandlistbar'))
        self.assertIs(component_scan.resolve_section_name(copied, 'commandlistbar'), s2)
        smap.clear()
        self.assertIsNone(component_scan.resolve_section_name(smap, 'commandlistfoo'))

    def test_expressions_lru_cache_and_lazy_values_cf(self):
        expressions._compile_default_expression.cache_clear()
        expr = '$a == 1 && !($\\Ns\\Toggle == 0) || $b > 2'
        self.assertTrue(expressions.eval_default_expression(expr, {'$a': 1, '$\\Ns\\Toggle': 1, '$b': 0}))
        self.assertTrue(expressions.eval_default_expression(expr, {'$A': 0, '$b': 3}))
        self.assertTrue(expressions.eval_default_expression(expr, {'$a': 1, '$toggle': 1}))
        self.assertIsNone(expressions.eval_default_expression('invalid ===', {'$a': 1}))
        # Prefix `!` must work after caching.
        self.assertTrue(expressions.eval_default_expression('!$flag', {'$flag': 0}))
        self.assertFalse(expressions.eval_default_expression('!$flag', {'$flag': 1}))
        info = expressions._compile_default_expression.cache_info()
        self.assertGreaterEqual(info.hits, 2)

    def test_postprocess_official_hash_roles_disk_cache_and_corruption(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            sources = root / 'inputs' / 'eff-character-sources'
            pkg = sources / 'chr_test'
            (pkg / 'source').mkdir(parents=True)
            (pkg / 'materials').mkdir(parents=True)
            (pkg / 'source' / '.texture-hashes.json').write_text(
                json.dumps({'hashes': {'deadbeef': 'TextureHero_D'}}),
                encoding='utf-8',
            )
            (pkg / 'materials' / 'hero.mat').write_text(
                'texture._BaseMap = TextureHero_D\n', encoding='utf-8'
            )
            with patch.object(postprocess, 'data_root', return_value=root):
                postprocess._OFFICIAL_HASH_ROLES_CACHE = None
                roles1 = postprocess._official_hash_shader_roles()
                self.assertEqual(roles1, {'deadbeef': {'_BaseMap'}})
                cache_file = postprocess._official_hash_roles_cache_path()
                self.assertTrue(cache_file.is_file())

                # Cold memory cache should reload from disk cache without re-reading .mat.
                postprocess._OFFICIAL_HASH_ROLES_CACHE = None
                with patch.object(postprocess, 'official_texture_hashes', side_effect=AssertionError('should hit disk')):
                    roles2 = postprocess._official_hash_shader_roles()
                self.assertEqual(roles2, {'deadbeef': {'_BaseMap'}})

                # Corrupt JSON must gracefully recompute.
                cache_file.write_text('{bad json', encoding='utf-8')
                postprocess._OFFICIAL_HASH_ROLES_CACHE = None
                roles3 = postprocess._official_hash_shader_roles()
                self.assertEqual(roles3, {'deadbeef': {'_BaseMap'}})

    def test_texture_probe_plan_warm_hit_vs_cold_miss(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            dds = root / 'tex.dds'
            dds.write_bytes(rgba8_unorm_dds(np.full((4, 4, 4), 128, dtype=np.uint8)))
            tool = root / 'texconv.exe'
            tool.write_bytes(b'fake-tool')
            shared = root / 'probes'
            shared.mkdir()
            resources = {
                f'Resource{i}': ResourceDef(
                    name=f'Resource{i}', type='Texture2D', filename='tex.dds'
                )
                for i in range(4)
            }
            src = texture_heuristics.TextureKindInference(root, resources)
            src._texconv_bin = [tool]
            px = np.full((32, 32, 4), 200, dtype=np.uint8)

            # Cold session: sample_dds_pixels records uncached_paths and returns None.
            with texture_heuristics.texture_probe_session(shared):
                plan_cold = texture_heuristics.TextureProbePlan(src)
                self.assertIsNone(plan_cold.sample_dds_pixels(dds))
                self.assertIn(dds, plan_cold.uncached_paths)

                # Seed disk cache entry directly using the exact schema.
                tool_dig = hashlib.sha256(tool.read_bytes()).digest()
                src_dig = hashlib.sha256(dds.read_bytes()).digest()
                identity = hashlib.sha256(b'rgba32-v2\0' + tool_dig + src_dig).digest()
                entry = shared / (identity.hex()[:3] + '.rgba')
                raw = px.tobytes()
                entry.write_bytes(hashlib.sha256(identity + raw).digest() + raw)

            # Fresh warm session: reads straight from disk cache with empty uncached_paths!
            with texture_heuristics.texture_probe_session(shared):
                plan_warm = texture_heuristics.TextureProbePlan(src)
                got = plan_warm.sample_dds_pixels(dds)
                self.assertIsNotNone(got)
                self.assertEqual(got[:2], (4, 4))
                self.assertTrue(np.array_equal(got[2], px))
                stats = plan_warm.sample_dds_rgb_stats(dds)
                self.assertIsNotNone(stats)
                self.assertEqual(plan_warm.uncached_paths, set())

    def test_ttl_shared_cache_same_size_same_mtime_and_prune(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            expected_default = root / Work.CACHE / 'textures' / 'ttl-v1'
            with patch.object(export_textures, '_data_root', return_value=root):
                self.assertEqual(export_textures.default_ttl_cache_dir(), expected_default)

            base = root / 'base.dds'
            mask = root / 'mask.dds'
            cache = root / 'custom-cache'
            img1 = np.full((4, 4, 4), [10, 20, 30, 255], dtype=np.uint8)
            img2 = np.full((4, 4, 4), [40, 50, 60, 255], dtype=np.uint8)
            mask_img = np.full((4, 4, 4), 255, dtype=np.uint8)
            base.write_bytes(rgba8_unorm_dds(img1))
            mask.write_bytes(rgba8_unorm_dds(mask_img))
            st = base.stat()

            with patch.object(export_textures, '_find_texconv', return_value=None):
                out1 = export_textures.bake_ttl_diffuse(base, mask, 0, 1.0, cache, compress_bc7=False)
                self.assertTrue(out1.is_file())
                self.assertEqual(out1.parent, cache)

                # Same size AND same mtime_ns edit MUST invalidate!
                base.write_bytes(rgba8_unorm_dds(img2))
                os.utime(base, ns=(st.st_atime_ns, st.st_mtime_ns))
                out2 = export_textures.bake_ttl_diffuse(base, mask, 0, 1.0, cache, compress_bc7=False)
                self.assertNotEqual(out1, out2)

            # Prune test
            for i in range(5):
                f = cache / f'TTL_000000000{i}.dds'
                f.write_bytes(b'x' * 100)
                os.utime(f, ns=(1000 + i * 10, 1000 + i * 10))
            export_textures._prune_ttl_cache(cache, max_bytes=10_000, max_entries=3)
            remaining = sorted(p.name for p in cache.glob('TTL_*.dds'))
            self.assertEqual(len(remaining), 3)

    def test_colour_snapshots_weight_packing_exact(self):
        class _Arr:
            def __init__(self, data):
                self._data = np.asarray(data)

            def __len__(self):
                return len(self._data)

            def foreach_get(self, _field, out):
                out[:] = self._data.ravel()

        class _Mesh(dict):
            def __init__(self, verts):
                super().__init__(eiem_asset='Hero')
                self.attributes = []
                self.vertices = verts
                self.edges = _Arr(np.zeros((0, 2), dtype=np.int32))
                self.loops = _Arr(np.zeros((0,), dtype=np.int32))
                self.polygons = _Arr(np.zeros((0,), dtype=np.int32))
                self.corner_normals = _Arr(np.zeros((0, 3), dtype=np.float32))
                self.shape_keys = None

        verts = []
        ref_rows = []
        for ng in (0, 1, 2, 3, 4, 6):
            groups = [SimpleNamespace(group=i, weight=0.1 * (i + 1)) for i in range(ng)]
            verts.append(SimpleNamespace(groups=groups))
            raw = bytearray(struct.pack('<I', ng))
            for g in groups:
                raw.extend(struct.pack('<If', g.group, g.weight))
            ref_rows.append(bytes(raw))

        class _Verts(list):
            def foreach_get(self, _field, out):
                out[:] = np.zeros(len(self) * 3, dtype=np.float32)

        obj = SimpleNamespace(
            data=_Mesh(_Verts(verts)),
            modifiers=[],
            vertex_groups=[],
            keys=lambda: [],
        )
        got_rows = []
        key = colour_snapshots._geometry_key(obj, got_rows)
        self.assertIsNotNone(key)
        self.assertEqual(got_rows, ref_rows)

    def test_materials_vectorized_match_exact_parity(self):
        off_co_q = np.array([
            [0, 0, 0],
            [1, 0, 0],
            [0, 1, 0],
            [0, 0, 0],  # duplicate key (ambiguous)
            [2, 0, 0],
            [2, 0, 0],  # same pos, diff uv, identical frames
        ], dtype=np.int64)
        off_uv_q = np.array([
            [0, 0],
            [1, 0],
            [0, 1],
            [0, 0],
            [5, 5],
            [6, 6],
        ], dtype=np.int64)
        off_tris = np.array([[0, 1, 2], [3, 2, 1]], dtype=np.int64)
        off_frames = np.array([
            [1.0, 0.0, 0.0],
            [0.0, 1.0, 0.0],
            [0.0, 0.0, 1.0],
            [-1.0, 0.0, 0.0],
            [0.0, 1.0, 0.0],
            [0.0, 1.0, 0.0],
        ], dtype=np.float64)
        ef_co_q = np.array([
            [1, 0, 0],  # exact
            [0, 0, 0],  # ambiguous corner -> 0
            [2, 0, 0],  # position-only -> 4 or 5 (both have same frame)
            [9, 9, 9],  # unmatched
        ], dtype=np.int64)
        ef_uv_q = np.array([
            [1, 0],
            [0, 0],
            [99, 99],
            [0, 0],
        ], dtype=np.int64)
        ef_tris = np.array([[1, 0, 2], [1, 0, 3]], dtype=np.int64)

        ref_m, ref_c = export_materials.match_official_vertices(
            ef_co_q, ef_uv_q, ef_tris, off_co_q, off_uv_q, off_tris, off_frames
        )
        off_key_arr = np.concatenate([off_co_q, off_uv_q], axis=1)
        class _Tris:
            def __len__(self):
                return len(off_tris)

            def foreach_get(self, _f, out):
                out[:] = off_tris.ravel()

        off_mesh = SimpleNamespace(loop_triangles=_Tris())
        idx_obj = export_materials._OfficialVertexIndex(
            off_mesh, len(off_co_q), None, None, None, off_frames, {},
            off_key_arr=off_key_arr, off_co_q=off_co_q,
        )
        got_m, got_c = export_materials._match_with_official_index(
            ef_co_q, ef_uv_q, ef_tris, idx_obj
        )
        self.assertTrue(np.array_equal(got_m, ref_m))
        self.assertEqual(got_c, ref_c)

    def test_writer_fastpaths_tangents_exact_and_fallback(self):
        n = 8
        vecs = np.tile(np.array([[1.0, 0.0, 0.0]], dtype=np.float32), (n, 1))
        signs = np.array([1.0, -1.0] * (n // 2), dtype=np.float32)
        normals = np.tile(np.array([[0.0, 0.0, 1.0]], dtype=np.float32), (n, 1))

        class _Buf:
            def __init__(self, arr):
                self._arr = arr

            def __len__(self):
                return len(self._arr)

            def foreach_get(self, _field, out):
                out[:] = self._arr.ravel()

        mesh = SimpleNamespace(
            vertices=[None] * n,
            attributes={
                'Tangent': SimpleNamespace(domain='POINT', data_type='FLOAT_VECTOR', data=_Buf(vecs)),
                'TangentSign': SimpleNamespace(domain='POINT', data_type='FLOAT', data=_Buf(signs)),
            },
        )

        def fake_resolve(_m, _d, semantic, _t):
            return 'Tangent' if semantic == 'tangent' else 'TangentSign'

        called = []

        def fake_writer(m, sn, nc, pn):
            called.append(True)
            return [('fallback',)], [0]

        fake_writer.__globals__['resolve_author_attribute'] = fake_resolve
        with patch.object(writer_fastpaths, '_verified', return_value=True):
            pts, missing = writer_fastpaths.export_tangents_fast(fake_writer, mesh, normals, [], True)
            self.assertEqual(missing, [])
            self.assertEqual(len(pts), n)
            self.assertEqual(pts[0], (1.0, 0.0, 0.0, 1.0))
            self.assertEqual(pts[1], (1.0, 0.0, 0.0, -1.0))
            self.assertEqual(called, [])

            # Non-orthogonal tangent must fall back.
            vecs[0] = [0.0, 0.0, 1.0]
            pts2, missing2 = writer_fastpaths.export_tangents_fast(fake_writer, mesh, normals, [], True)
            self.assertEqual(pts2, [('fallback',)])
            self.assertEqual(missing2, [0])
            self.assertEqual(len(called), 1)

    def test_native_crc32c_parity_and_fallback(self):
        native_fn = texture_hash._get_native_crc32c()
        if native_fn is None:
            self.skipTest('native eff_meshopt crc32c unavailable on this platform')
        buffers = [
            b'',
            b'a',
            b'1234567',
            b'123456789',
            b'\x00\x01\x00\x02\x00\xff\x00',
            os.urandom(65536),
        ]
        for buf in buffers:
            for seed in (0, 0x12345678, 0xFFFFFFFF):
                nat = texture_hash.crc32c_append(seed, buf)
                ref = texture_hash._crc32c_scalar(seed, buf)
                self.assertEqual(nat, ref)
        self.assertEqual(texture_hash.crc32c_append(0, b'123456789'), 0xE3069283)
        # bytearray and memoryview support
        raw = bytearray(b'hello\x00world1234567')
        self.assertEqual(texture_hash.crc32c_append(0, raw), texture_hash._crc32c_scalar(0, bytes(raw)))
        self.assertEqual(
            texture_hash.crc32c_append(0, memoryview(bytes(raw))),
            texture_hash._crc32c_scalar(0, bytes(raw)),
        )
        # Fallback when native disabled
        big = os.urandom(32768)
        nat_big = texture_hash.crc32c_append(0, big)
        with patch.object(texture_hash, '_get_native_crc32c', return_value=None):
            np_big = texture_hash.crc32c_append(0, big)
        self.assertEqual(nat_big, np_big)


if __name__ == '__main__':
    unittest.main()
