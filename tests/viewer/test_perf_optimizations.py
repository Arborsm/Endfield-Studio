"""Regression tests for viewer performance optimizations."""
from __future__ import annotations

import hashlib
import io
import json
import os
import struct
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from studio.core.effres import (
    HEADER_STRUCT,
    KIND_MATERIAL,
    KIND_MESH,
    MAGIC_ENVELOPE,
    EffresError,
    read_material_resource,
    read_mesh_resource_meta,
)
from studio.server.context import ServerContext
from studio.server.methods import viewer as viewer_methods
from studio.viewer import local_anim_glb
from studio.viewer.package_descriptor import (
    describe_package,
    extract_material_props,
    resolve_toon_textures,
)


def _pack_str(text: str) -> bytes:
    raw = text.encode('utf-8')
    return struct.pack('<Q', len(raw)) + raw


def _build_mesh_effres(part: str = 'body', payload_bytes: int = 32) -> bytes:
    meta = b''.join([
        _pack_str('EFF_AUTHOR_RESOURCE_METADATA/3'),
        struct.pack('<Q', 1),
        _pack_str(part),
        _pack_str('body.effmesh'),
        _pack_str('logical/body'),
        _pack_str('marker'),
        _pack_str('0' * 64),
        _pack_str('Material0'),
        struct.pack('<QQ', 10, 12),  # vertex_count, index_count
        struct.pack('<Q', 0),  # bone_paths
        struct.pack('<Q', 0),  # shape_names
        struct.pack('<Q', 0),  # binding hashes
        struct.pack('<Q', 0),  # bone bounds
        struct.pack('<Q', 0),  # selected native fields
        struct.pack('<QQ', 12, payload_bytes - 12),
        _pack_str('A' * 64),
    ])
    digest = hashlib.sha256(meta).digest()
    header = HEADER_STRUCT.pack(MAGIC_ENVELOPE, 3, KIND_MESH, len(meta), payload_bytes, digest)
    return header + meta + (b'\x00' * payload_bytes)


def _build_mat_effres(text: str) -> bytes:
    payload = text.encode('utf-8')
    meta = b'meta'
    digest = hashlib.sha256(meta).digest()
    header = HEADER_STRUCT.pack(MAGIC_ENVELOPE, 3, KIND_MATERIAL, len(meta), len(payload), digest)
    return header + meta + payload


class EffresSingleOpenTests(unittest.TestCase):
    def test_reads_raw_and_enveloped_mesh_and_material(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw_mesh = root / 'raw.mesh'
            raw_mesh.write_bytes(b'EFFMESH\x00' + b'\x01' * 20)
            meta = read_mesh_resource_meta(raw_mesh)
            self.assertEqual(meta.author_offset, 0)
            self.assertEqual(meta.author_bytes, 28)

            env_mesh = root / 'env.effres'
            env_mesh.write_bytes(_build_mesh_effres('coat', 40))
            meta2 = read_mesh_resource_meta(env_mesh)
            self.assertEqual(meta2.part, 'coat')
            self.assertEqual(meta2.vertex_count, 10)
            self.assertEqual(meta2.author_bytes, 28)

            plain_mat = root / 'plain.effmat'
            plain_mat.write_text('format=EFFMAT\nname=TestMat\n', encoding='utf-8')
            mm = read_material_resource(plain_mat)
            self.assertIn('name=TestMat', mm.effmat_text)
            mm_no = read_material_resource(plain_mat, include_payload=False)
            self.assertEqual(mm_no.effmat_text, '')
            self.assertEqual(mm_no.payload_bytes, plain_mat.stat().st_size)

            env_mat = root / 'mat.effres'
            env_mat.write_bytes(_build_mat_effres('format=EFFMAT\nname=EnvMat\n'))
            em = read_material_resource(env_mat)
            self.assertIn('name=EnvMat', em.effmat_text)

            bad = root / 'bad.effres'
            bad.write_bytes(_build_mesh_effres('coat', 40)[:-1])
            with self.assertRaises(EffresError):
                read_mesh_resource_meta(bad)


class ViewerDescribePerfTests(unittest.TestCase):
    def test_parsed_imports_reused_and_scandir_resolves_toon_textures(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src_dir = root / 'inputs' / 'eff-character-sources' / 'chr_0001_demo_postmodel.eff'
            tex_dir = src_dir / 'textures'
            tex_dir.mkdir(parents=True)
            (tex_dir / 'T_demo_ramp.png').write_bytes(b'png')
            (tex_dir / 'T_demo_imported.png').write_bytes(b'png')
            import_doc = {
                'value': {'m_SavedProperties': {'m_Floats': [{'first': '_Specular', 'second': 0.5}], 'm_TexEnvs': []}},
                'textures': {'_ShadowLutTex': {'importedFile': 'C:/x/T_demo_imported.png'}},
            }
            payload = (
                'format=EFFMAT\n'
                'source=assets/beyond/arts/entity/actor/hero/demo/M_demo.mat\n'
                'texture._DiffRampMap=TextureT_demo_ramp_0\n'
                f';EFF_MATERIAL_IMPORT={json.dumps(import_doc)}\n'
            )
            parsed_imports: dict = {}
            with mock.patch(
                'studio.viewer.package_descriptor.parse_eff_material_import',
                wraps=__import__(
                    'studio.viewer.package_descriptor', fromlist=['parse_eff_material_import']
                ).parse_eff_material_import,
            ) as spy:
                props = extract_material_props(
                    {'Material0': payload},
                    parsed_imports=parsed_imports,
                )
                self.assertEqual(spy.call_count, 1)
                ctx = ServerContext(stdout=io.BytesIO(), data_root=root, resource_root=root)
                with mock.patch(
                    'studio.viewer.package_descriptor.find_official_character_source',
                    return_value=src_dir,
                ):
                    toon = resolve_toon_textures(
                        ctx,
                        {'actor': 'demo', 'materialPayloads': {'Material0': payload}},
                        parsed_imports=parsed_imports,
                    )
                self.assertEqual(spy.call_count, 1)
            self.assertEqual(props['Material0']['effmatTextures']['_DiffRampMap'], 'TextureT_demo_ramp_0')
            self.assertIn('_DiffRampMap', toon['Material0'])
            self.assertIn('_ShadowLutTex', toon['Material0'])

    def test_viewer_describe_strips_payloads_while_describe_package_keeps_them(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pkg = Path(tmp) / 'pkg'
            (pkg / 'materials').mkdir(parents=True)
            (pkg / 'materials' / 'm0.effmat').write_text(
                'format=EFFMAT\nname=M0\ntexture._BaseMap=TexBase\n', encoding='utf-8'
            )
            (pkg / 'mod.ini').write_text(
                '[Mod]\nid=demo\nformat=3\n[Material0]\npath=materials/m0.effmat\n',
                encoding='utf-8',
            )
            py_desc = describe_package(pkg)
            self.assertIn('materialPayloads', py_desc)
            self.assertIn('Material0', py_desc['materialPayloads'])

            ctx = ServerContext(stdout=io.BytesIO(), data_root=Path(tmp), resource_root=Path(tmp))
            reg: dict = {}
            viewer_methods.register(reg)
            rpc_res = reg['viewer.describe'](ctx, {'path': str(pkg)})
            self.assertNotIn('materialPayloads', rpc_res)
            self.assertEqual(rpc_res['materialProps']['Material0']['effmatTextures']['_BaseMap'], 'TexBase')

    def test_base_description_cache_isolates_copies_and_invalidates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / 'base'
            base.mkdir()
            ini = base / 'mod.ini'
            ini.write_text('[Mod]\nid=base_v1\nformat=3\n', encoding='utf-8')
            viewer_methods._BASE_DESC_CACHE.clear()

            d1, _ = viewer_methods._describe_official_base_cached(base)
            self.assertEqual(d1['id'], 'base_v1')
            d1['parts']['injected'] = {}

            d2, _ = viewer_methods._describe_official_base_cached(base)
            self.assertNotIn('injected', d2['parts'])

            # Modify mod.ini size/mtime to force cache invalidation.
            ini.write_text('[Mod]\nid=base_v2_longer\nformat=3\n', encoding='utf-8')
            st = ini.stat()
            os.utime(ini, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
            d3, _ = viewer_methods._describe_official_base_cached(base)
            self.assertEqual(d3['id'], 'base_v2_longer')

    def test_base_description_shallow_clone_isolates_top_level_containers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / 'base_iso'
            base.mkdir()
            (base / 'mod.ini').write_text('[Mod]\nid=base_iso\nformat=3\n', encoding='utf-8')
            viewer_methods._BASE_DESC_CACHE.clear()

            d1, _ = viewer_methods._describe_official_base_cached(base)
            for field in ('parts', 'toonTextures', 'materialPayloads', 'materialProps', 'materials', 'textures'):
                if isinstance(d1.get(field), dict):
                    d1[field]['__poison__'] = {'bad': True}
            d1['rootId'] = 'mutated'

            d2, _ = viewer_methods._describe_official_base_cached(base)
            self.assertNotIn('rootId', d2)
            for field in ('parts', 'toonTextures', 'materialPayloads', 'materialProps', 'materials', 'textures'):
                if isinstance(d2.get(field), dict):
                    self.assertNotIn('__poison__', d2[field])

    def test_clip_file_id_regex_parity(self) -> None:
        samples = [
            ('idle_stand-01', 12345),
            ('chr/0036:attack (loop)!!', -99),
            ('动作_测试-éà²', 7),
            ('a' * 100, 0),
            ('', 42),
            ('a.b c/d\\e:f*g?h"i<j>k|l', 1024),
        ]
        for name, pid in samples:
            expected_safe = ''.join(ch if (ch.isalnum() or ch in '_-') else '_' for ch in name)[:64]
            digest = hashlib.sha1(f'{name}|{pid}'.encode('utf-8'), usedforsecurity=False).hexdigest()[:12]
            expected = f'{expected_safe}_{digest}.glb'
            self.assertEqual(local_anim_glb.clip_file_id(name, pid), expected)

    def test_floats_from_csharp_helper(self) -> None:
        self.assertEqual(local_anim_glb._floats_from_csharp(None).size, 0)
        self.assertEqual(local_anim_glb._floats_from_csharp([]).size, 0)
        arr = local_anim_glb._floats_from_csharp([1.0, 2.5, -3.0])
        self.assertEqual(arr.dtype.name, 'float32')
        self.assertEqual(arr.tolist(), [1.0, 2.5, -3.0])


if __name__ == '__main__':
    unittest.main()
