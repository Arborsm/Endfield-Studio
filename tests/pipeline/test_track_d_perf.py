"""Unit tests for Track D conversion pipeline performance optimizations and parity."""
from __future__ import annotations

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from studio.pipeline.blender import bone_slots
from studio.pipeline.blender import reconstruct
from studio.pipeline.blender.export import entry as export_entry
from studio.pipeline.blender.export import materials as export_materials
from studio.pipeline.blender.export import textures as export_textures
from studio.pipeline.efmi import parser
from studio.pipeline.efmi import resource_dedupe
from studio.pipeline.efmi import texture_hash
from studio.pipeline.efmi.linear_dds import rgba8_unorm_dds


class _FakeDictObj(dict):
    def __init__(self, name: str, props: dict | None = None, **attrs):
        super().__init__(props or {})
        self.name = name
        for k, v in attrs.items():
            setattr(self, k, v)


class _FakePolygons:
    def __init__(self, mat_indices: list[int]):
        self._indices = np.array(mat_indices, dtype=np.int32)

    def __len__(self) -> int:
        return len(self._indices)

    def foreach_get(self, attr: str, out: np.ndarray) -> None:
        assert attr == 'material_index'
        out[:] = self._indices


class _FakeArrayProp:
    def __init__(self, arr: np.ndarray, field: str):
        self._arr = np.asarray(arr)
        self._field = field
        self.reads = 0

    def __len__(self) -> int:
        return len(self._arr)

    def foreach_get(self, field: str, out: np.ndarray) -> None:
        assert field == self._field
        self.reads += 1
        out[:] = self._arr.ravel()

    def foreach_set(self, field: str, data: np.ndarray) -> None:
        assert field == self._field
        arr = np.asarray(data, dtype=np.float32)
        if self._arr.ndim == 2:
            self._arr = arr.reshape((-1, self._arr.shape[1])).copy()
        else:
            self._arr = arr.copy()


class _FakeAttribute:
    def __init__(self, name: str, domain: str, data_type: str, arr: np.ndarray):
        self.name = name
        self.domain = domain
        self.data_type = data_type
        field = 'vector' if data_type == 'FLOAT_VECTOR' else 'value'
        self.data = _FakeArrayProp(arr, field)


class _FakeAttributes(dict):
    def new(self, name: str, type: str, domain: str):
        shape = (0, 3) if type == 'FLOAT_VECTOR' else (0,)
        attr = _FakeAttribute(name, domain, type, np.zeros(shape, dtype=np.float32))
        self[name] = attr
        return attr

    def remove(self, attr) -> None:
        self.pop(attr.name, None)


class _FakeMesh:
    def __init__(self, coords, uvs, tris, *, attrs=None, ptr=1):
        coords = np.asarray(coords, dtype=np.float32)
        uvs = np.asarray(uvs, dtype=np.float32)
        tris = np.asarray(tris, dtype=np.int64)
        self._ptr = ptr
        self.vertices = _FakeArrayProp(coords, 'co')
        self.vertices_normal = np.zeros_like(coords)
        self.loops = _FakeArrayProp(tris.ravel().astype(np.int32), 'vertex_index')
        loop_uvs = uvs[tris.ravel()]
        self.uv_layers = {'UV0': SimpleNamespace(data=_FakeArrayProp(loop_uvs, 'uv'))}
        self.loop_triangles = _FakeArrayProp(tris, 'vertices')
        self.attributes = _FakeAttributes(attrs or {})
        self.custom_normals = None

    def as_pointer(self) -> int:
        return self._ptr

    def calc_loop_triangles(self) -> None:
        pass

    def normals_split_custom_set_from_vertices(self, normals) -> None:
        self.custom_normals = np.asarray(normals, dtype=np.float32).copy()

    def update(self) -> None:
        pass


class TrackDPipelineTests(unittest.TestCase):
    def test_mod_parse_session_key_canonicalization_and_copy_false(self):
        with patch.object(parser, '_parse_mod', return_value={'draws': [[]]}) as parse:
            with parser.mod_parse_session():
                a = parser.parse_mod('mod', profile=None, adapter_switches=None)
                b = parser.parse_mod('mod', profile={}, adapter_switches={})
                c = parser.parse_mod('mod', profile={}, adapter_switches={'body_base': True, 'x': True})
                self.assertEqual(parse.call_count, 1)
                a['draws'][0].append('mutated')
                self.assertEqual(b['draws'], [[]])
                self.assertEqual(c['draws'], [[]])

                ro1 = parser.parse_mod('mod', copy=False)
                ro2 = parser.parse_mod('mod', profile={}, adapter_switches={'body_base': True}, copy=False)
                self.assertIs(ro1, ro2)
                self.assertEqual(parse.call_count, 1)

                parser.parse_mod('mod', adapter_switches={'body_base': False})
                self.assertEqual(parse.call_count, 2)
                parser.parse_mod('mod', profile={'character': 'seraph'})
                self.assertEqual(parse.call_count, 3)

    def test_assign_stable_material_ids_skips_singleton_sections_and_memoizes_paths(self):
        with TemporaryDirectory() as td:
            tex = Path(td) / 'shared.dds'
            tex.write_bytes(b'DDS fake texture payload')

            mat_unique = _FakeDictObj('UniqueMat', {'eiem_section': 'Unique', 'eiem_texture._BaseMap': str(tex)})
            mat_dup1 = _FakeDictObj('DupA', {'eiem_section': 'Shared', 'eiem_texture._BaseMap': str(tex)})
            mat_dup2 = _FakeDictObj('DupB', {'eiem_section': 'Shared', 'eiem_texture._BaseMap': str(tex)})
            mat_named = _FakeDictObj('Named.001', {'eiem_texture._BaseMap': str(tex)})

            obj = SimpleNamespace(
                name='Obj1',
                data=SimpleNamespace(polygons=_FakePolygons([0, 1, 2, 3])),
                material_slots=[
                    SimpleNamespace(material=mat_unique),
                    SimpleNamespace(material=mat_dup1),
                    SimpleNamespace(material=mat_dup2),
                    SimpleNamespace(material=mat_named),
                ],
            )
            calls = []
            orig_items = export_entry.material_content_items
            orig_sha = export_entry.file_sha256

            def tracked_items(props, path_id):
                calls.append(props.get('eiem_section', '<named>'))
                return orig_items(props, path_id)

            sha_calls = []

            def tracked_sha(path):
                sha_calls.append(path)
                return orig_sha(path)

            with patch.object(export_entry, 'material_content_items', side_effect=tracked_items), \
                    patch.object(export_entry, 'file_sha256', side_effect=tracked_sha):
                ids = export_entry.assign_stable_material_ids([obj])

            self.assertNotIn('UniqueMat', ids)
            self.assertIn('DupA', ids)
            self.assertIn('DupB', ids)
            self.assertIn('Named.001', ids)
            self.assertNotEqual(ids['DupA'], ids['DupB'])
            self.assertNotIn('Unique', calls)
            self.assertEqual(len(sha_calls), 1)

    def test_transfer_author_channels_cached_index_parity_and_single_read(self):
        coords = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [1, 1, 0], [0.5, 0.5, 0]], dtype=np.float32)
        uvs = np.array([[0, 0], [1, 0], [0, 1], [1, 1], [0.5, 0.5]], dtype=np.float32)
        tris = np.array([[0, 1, 2], [1, 3, 2]], dtype=np.int64)
        tan = np.tile(np.array([[1.0, 0.0, 0.0]], dtype=np.float32), (5, 1))
        sign = np.ones(5, dtype=np.float32)
        norm = np.tile(np.array([[0.0, 0.0, 1.0]], dtype=np.float32), (5, 1))

        def make_off():
            attrs = {
                'Tangent': _FakeAttribute('Tangent', 'POINT', 'FLOAT_VECTOR', tan.copy()),
                'TangentSign': _FakeAttribute('TangentSign', 'POINT', 'FLOAT', sign.copy()),
                'SourceNormal': _FakeAttribute('SourceNormal', 'POINT', 'FLOAT_VECTOR', norm.copy()),
            }
            return SimpleNamespace(name='off', data=_FakeMesh(coords, uvs, tris, attrs=attrs, ptr=999))

        def make_ef():
            return _FakeDictObj('ef', {}, data=_FakeMesh(coords, uvs, tris, ptr=100))

        off_uncached = make_off()
        ef_uncached = make_ef()
        with patch('studio.pipeline.blender.export.transfer.record_normal_baseline'):
            res_uncached = export_materials.transfer_author_channels(ef_uncached, off_uncached)

        off_cached = make_off()
        ef_cached1 = make_ef()
        ef_cached2 = make_ef()
        cache: dict[int, object] = {}
        with patch('studio.pipeline.blender.export.transfer.record_normal_baseline'):
            res_c1 = export_materials.transfer_author_channels(ef_cached1, off_cached, official_cache=cache)
            res_c2 = export_materials.transfer_author_channels(ef_cached2, off_cached, official_cache=cache)

        self.assertEqual(res_c1, res_uncached)
        self.assertEqual(res_c2, res_uncached)
        self.assertEqual(off_cached.data.attributes['Tangent'].data.reads, 1)
        self.assertEqual(off_cached.data.attributes['TangentSign'].data.reads, 1)
        self.assertEqual(off_cached.data.attributes['SourceNormal'].data.reads, 1)
        np.testing.assert_allclose(ef_cached2.data.custom_normals, ef_uncached.data.custom_normals)

    def test_bone_slots_metadata_cache_hit_invalidation_and_corrupt_recovery(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            pkg = root / 'chr_test_postmodel.eff'
            mesh = pkg / 'meshes' / 'body_lod0.mesh'
            mesh.parent.mkdir(parents=True)
            mesh.write_bytes(b'initial-data')
            cache_file = bone_slots._slot_meta_cache_path(pkg, data_root=root)

            sample_meta = {
                'name': 'body_lod0',
                'vertex_count': 10,
                'index_count': 12,
                'indices': [],
                'submeshes': [(0, 0, 12, 0, 0, 10)],
                'bone_paths': ['root/hips'],
                'bone_index_paths': ['root/hips'],
            }
            entries = bone_slots._load_slot_meta_cache(cache_file)
            with patch.object(bone_slots, '_read_mesh_slot_meta', return_value=sample_meta) as reader:
                meta1, dirty1 = bone_slots._read_mesh_slot_meta_cached(mesh, None, entries, need_indices=False)
                self.assertTrue(dirty1)
                self.assertEqual(reader.call_count, 1)
                bone_slots._save_slot_meta_cache(cache_file, entries)

                reloaded = bone_slots._load_slot_meta_cache(cache_file)
                meta2, dirty2 = bone_slots._read_mesh_slot_meta_cached(mesh, None, reloaded, need_indices=False)
                self.assertFalse(dirty2)
                self.assertEqual(reader.call_count, 1)
                self.assertEqual(meta2, meta1)
                self.assertIsInstance(meta2['submeshes'][0], tuple)

                mesh.write_bytes(b'modified-size-data!!')
                meta3, dirty3 = bone_slots._read_mesh_slot_meta_cached(mesh, None, reloaded, need_indices=False)
                self.assertTrue(dirty3)
                self.assertEqual(reader.call_count, 2)
                self.assertEqual(meta3, sample_meta)

            cache_file.write_text('{corrupt json', encoding='utf-8')
            self.assertEqual(bone_slots._load_slot_meta_cache(cache_file), {})

    def test_add_vertex_groups_vectorized_parity(self):
        class _FakeGroup:
            def __init__(self, name: str):
                self.name = name
                self.calls: list[tuple[list[int], float, str]] = []

            def add(self, ids, w, mode):
                self.calls.append((list(ids), float(w), mode))

        class _FakeGroupMgr:
            def __init__(self):
                self.groups: dict[str, _FakeGroup] = {}

            def new(self, name: str):
                g = _FakeGroup(name)
                self.groups[name] = g
                return g

        weights = np.array([
            [0.5, 0.5, 0.0, 0.0],
            [0.0, 0.0, 0.0, 0.0],
            [1.0, 0.0, 0.0, 0.0],
            [1e-6, 0.0, 0.0, 0.0],
            [0.25, 0.75, 0.0, 0.0],
        ], dtype=np.float32)
        indices = np.array([
            [2, 5, 0, 0],
            [9, 0, 0, 0],
            [2, 0, 0, 0],
            [5, 0, 0, 0],
            [5, 2, 0, 0],
        ], dtype=np.uint16)

        obj = _FakeDictObj('mesh', {}, vertex_groups=_FakeGroupMgr())
        reconstruct.add_vertex_groups(obj, weights, indices)
        self.assertEqual(obj['unweighted_verts_repaired'], 2)
        self.assertEqual(obj['efmi_vertex_group_count'], 2)
        self.assertIn('vg_002', obj.vertex_groups.groups)
        self.assertIn('vg_005', obj.vertex_groups.groups)
        # Vert 1 had fallback bone 9 not in {2, 5} -> repaired to min bone 2 with weight 1.0
        # Vert 3 had fallback bone 5 in {2, 5} -> repaired to bone 5 with weight 1.0
        v2_full = [c for c in obj.vertex_groups.groups['vg_002'].calls if abs(c[1] - 1.0) < 1e-6]
        v5_full = [c for c in obj.vertex_groups.groups['vg_005'].calls if abs(c[1] - 1.0) < 1e-6]
        self.assertEqual(v2_full[0][0], [1, 2])
        self.assertEqual(v5_full[0][0], [3])

    def test_crc32c_append_contiguous_transpose_parity(self):
        rng = np.random.default_rng(42)
        payload = rng.integers(0, 256, size=100_000, dtype=np.uint8).tobytes()
        self.assertEqual(
            texture_hash.crc32c_append(0, payload),
            texture_hash._crc32c_scalar(0, payload),
        )
        self.assertEqual(
            texture_hash.crc32c_append(0x12345678, payload),
            texture_hash._crc32c_scalar(0x12345678, payload),
        )

    def test_ttl_decode_session_reuses_and_clears_buffers(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            base = root / 'b.dds'
            mask = root / 'm.dds'
            base.write_bytes(rgba8_unorm_dds(np.full((4, 4, 4), [10, 20, 30, 255], dtype=np.uint8), srgb=True))
            mask.write_bytes(rgba8_unorm_dds(np.full((2, 2, 4), [128, 0, 0, 255], dtype=np.uint8), srgb=False))
            cache = root / 'ttl'

            with export_textures.ttl_decode_session():
                orig_decode = export_textures._decode_rgba
                with patch.object(export_textures, '_decode_rgba', wraps=orig_decode) as dec:
                    p1 = export_textures.bake_ttl_diffuse(base, mask, 0, 0.5, cache, compress_bc7=False)
                    p2 = export_textures.bake_ttl_diffuse(base, mask, 0, 0.8, cache, compress_bc7=False)
                    self.assertNotEqual(p1, p2)
                    # Only 1 decode of base + 1 decode of mask across both opacity variants.
                    self.assertEqual(dec.call_count, 2)
                self.assertGreater(len(export_textures._TTL_DECODE_CACHE), 0)
                self.assertGreater(len(export_textures._TTL_RESIZE_CACHE), 0)
                # Baked file digest must be seeded into _FILE_SHA256_CACHE.
                st = p1.stat()
                self.assertIn((str(p1), st.st_size, st.st_mtime_ns), export_textures._FILE_SHA256_CACHE)
            self.assertEqual(len(export_textures._TTL_DECODE_CACHE), 0)
            self.assertEqual(len(export_textures._TTL_RESIZE_CACHE), 0)
            self.assertEqual(len(export_textures._TTL_TOOL_DIGEST_CACHE), 0)

    def test_resource_dedupe_single_pass_remap(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            import hashlib, struct
            header = struct.Struct('<16sIIQQ32s')
            mesh_payload = b'EFFMESH\x00test-same-geometry'
            digest = hashlib.sha256(mesh_payload).digest()
            env = header.pack(b'EFF_AUTHOR_FILE3', 1, 1, 0, len(mesh_payload), digest) + mesh_payload
            (root / 'm1.effres').write_bytes(env)
            (root / 'm2.effres').write_bytes(env)
            (root / 'mod.ini').write_text(
                '[MeshA]\npath=m1.effres\nskeleton=S\n\n'
                '[MeshB]\npath=m2.effres\nskeleton=S\n\n'
                '[Part1]\nmesh=MeshB\n\n'
                '[Part2]\nmesh=MeshB\n',
                encoding='utf-8',
            )
            res = resource_dedupe.dedupe_mesh_resources(root)
            self.assertEqual(res[0]['removed_meshes'], 1)
            self.assertEqual(res[0]['rewritten_parts'], 2)
            ini_text = (root / 'mod.ini').read_text(encoding='utf-8')
            self.assertEqual(ini_text.count('mesh=MeshA'), 2)


if __name__ == '__main__':
    unittest.main()
