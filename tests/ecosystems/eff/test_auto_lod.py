"""Tests for native meshoptimizer bindings and EFF Format 3 auto-LOD generator."""
from __future__ import annotations

import json
import math
import shutil
import tempfile
import unittest
from pathlib import Path

import numpy as np

from studio.ecosystems.eff.convert_cmd import build_convert_command
from studio.paths import data_root
from studio.pipeline.shared.meshopt import (
    classify_part_category,
    effective_part_ratio,
    is_meshopt_available,
    meshopt_version,
    simplify_effmesh_dict,
)
from studio.server.methods import build_registry
from studio.viewer.package_descriptor import describe_package


def _make_grid_effmesh(nx: int = 24, ny: int = 24, *, two_submeshes: bool = False) -> dict:
    """Build a synthetic skinned EFFMESH v6 grid for deterministic simplification tests."""
    xs = np.linspace(-1.0, 1.0, nx, dtype=np.float32)
    ys = np.linspace(-1.0, 1.0, ny, dtype=np.float32)
    verts = []
    norms = []
    tangs = []
    uv0 = []
    skin = []
    for j in range(ny):
        for i in range(nx):
            x = float(xs[i])
            y = float(ys[j])
            z = 0.08 * math.sin(x * 3.0) * math.cos(y * 3.0)
            verts.extend([x, y, z])
            norms.extend([0.0, 0.0, 1.0])
            tangs.extend([1.0, 0.0, 0.0, 1.0])
            uv0.extend([i / (nx - 1), j / (ny - 1)])
            skin.append(([0.75, 0.25, 0.0, 0.0], [0, 1, 0, 0]))
    indices_a: list[int] = []
    indices_b: list[int] = []
    for j in range(ny - 1):
        for i in range(nx - 1):
            a = j * nx + i
            b = a + 1
            c = a + nx
            d = c + 1
            target = indices_b if (two_submeshes and j >= ny // 2) else indices_a
            target.extend([a, b, d, a, d, c])
    if two_submeshes:
        indices = indices_a + indices_b
        submeshes = [
            (0, 0, len(indices_a), 0, 0, nx * ny),
            (0, len(indices_a), len(indices_b), 0, 0, nx * ny),
        ]
    else:
        indices = indices_a
        submeshes = [(0, 0, len(indices), 0, 0, nx * ny)]
    identity_mat = [
        1.0, 0.0, 0.0, 0.0,
        0.0, 1.0, 0.0, 0.0,
        0.0, 0.0, 1.0, 0.0,
        0.0, 0.0, 0.0, 1.0,
    ]
    return {
        'version': 6,
        'coordinate': 'unity-y-up-left-handed',
        'source': '',
        'name': 'synthetic_grid',
        'vertex_count': nx * ny,
        'vertices': verts,
        'normals': norms,
        'tangents': tangs,
        'colors': [],
        'uvs': [uv0, [], [], [], [], [], [], []],
        'indices': indices,
        'submeshes': submeshes,
        'skin': skin,
        'bindposes': [identity_mat, identity_mat],
        'bone_hashes': [1001, 1002],
        'bone_paths': ['root', 'root/spine'],
        'bone_index_paths': [],
        'bone_sources': [],
        'bone_source_candidates': [[], []],
        'blend_vertices': [(0, [0.0, 0.0, 0.1], [0.0, 0.0, 0.0], [0.0, 0.0, 0.0])],
        'blend_frames': [('shape0', 0, 1, False, False, False)],
        'blend_channels': [('shape0', 123, 0, 1)],
        'blend_weights': [100.0],
        'additional': [],
    }


class TestMeshoptAndAutoLod(unittest.TestCase):
    def test_shared_lod_path_is_section_local_and_numbered_path_wins(self):
        from studio.ecosystems.eff.lod_generator import _parse_replace_lods, _Section

        section = _Section('ReplaceBody', [
            'lod.1.asset=Body_lod1', 'lod.2.path=other.fbx', 'lod.path=shared.fbx',
            'lod.2.asset=Body_lod2', 'lod.1.bundle=body.ab',
        ])
        self.assertEqual(_parse_replace_lods(section), {
            1: {'asset': 'Body_lod1', 'path': 'shared.fbx', 'bundle': 'body.ab'},
            2: {'asset': 'Body_lod2', 'path': 'other.fbx'},
        })
        self.assertEqual(_parse_replace_lods(_Section('ReplaceHair', ['lod.path=a.fbx'])), {})

    def test_category_classification_and_ratios(self) -> None:
        self.assertEqual(classify_part_category('S_actor_chen_face_01_lod0'), 'face')
        self.assertEqual(classify_part_category('S_actor_chen_iris_01_lod0'), 'face')
        self.assertEqual(classify_part_category('S_actor_chen_hair_01_lod0'), 'hair')
        self.assertEqual(classify_part_category('S_actor_chen_body_01_lod0'), 'body')
        self.assertEqual(classify_part_category('S_actor_chen_cloth_01_lod0'), 'cloth')
        self.assertEqual(classify_part_category('S_wpn_sword_0001_lod0'), 'weapon')

        self.assertEqual(effective_part_ratio('face', 1, 0.55, protect_face=True), 1.0)
        self.assertLess(effective_part_ratio('face', 1, 0.55, protect_face=False), 1.0)
        self.assertGreater(
            effective_part_ratio('hair', 1, 0.55, protect_hair=True),
            0.55,
        )

    def test_convert_cmd_forwards_auto_lod_flags(self) -> None:
        class _DummyCtx:
            resource_root = Path('.')
            def settings(self):
                return {}

        cmd = build_convert_command(
            _DummyCtx(),
            {
                'modDir': 'C:/mods/sample',
                'optimizeTextures': True,
                'textureTier': '2k',
                'textureGenerateMips': False,
                'textureCompressRgba': False,
                'autoLod': True,
                'autoLodPreset': 'performance',
                'autoLodProtectFace': False,
                'autoLodProtectHair': False,
                'autoLodLockBorder': False,
            },
        )
        self.assertIn('--optimize-textures', cmd)
        self.assertIn('--texture-tier', cmd)
        self.assertIn('2k', cmd)
        self.assertIn('--texture-mips', cmd)
        self.assertIn('keep', cmd)
        self.assertIn('--no-texture-compress', cmd)
        self.assertNotIn('--no-texture-mips', cmd)
        self.assertIn('--auto-lod', cmd)
        self.assertIn('--auto-lod-preset', cmd)
        self.assertIn('performance', cmd)
        self.assertIn('--auto-lod-no-protect-face', cmd)
        self.assertIn('--auto-lod-no-protect-hair', cmd)
        self.assertIn('--auto-lod-no-lock-border', cmd)

    def test_rpc_registry_registers_eff_lod_methods(self) -> None:
        reg = build_registry()
        self.assertIn('eff.lod.inspect', reg)
        self.assertIn('eff.lod.generate', reg)
        self.assertIn('eff.lod.revert', reg)

    def test_lod_native_tools_uses_explicit_data_root(self) -> None:
        import os
        from unittest import mock

        from studio.deps import native_tools
        from studio.ecosystems.eff import lod_generator

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            data = base / 'custom-data'
            digest = 'd' * 64
            tools = data / 'dependencies' / 'eff-resources' / 'tools' / digest
            (tools / 'nativepack').mkdir(parents=True)
            for name in native_tools.NATIVE_TOOL_FILES:
                (tools / 'nativepack' / name).write_bytes(b'MZ')
            empty = base / 'empty'
            empty.mkdir()
            env = {
                'EFMI2EFF_DEPS_DIR': '',
                'ENDFIELD_STUDIO_DEPS_DIR': '',
                'EFF_NATIVE_TOOLS_DIR': '',
                'EFF_RESOURCE_ROOT': str(empty),
                'LOCALAPPDATA': str(empty),
                'XDG_DATA_HOME': str(empty),
            }
            with (
                mock.patch.dict(os.environ, env),
                mock.patch.object(native_tools, 'legacy_toolchains', return_value=[]),
            ):
                found = lod_generator._find_native_tools_dir(data_root=data)
            self.assertEqual(found, tools.resolve())

    @unittest.skipUnless(is_meshopt_available(), 'native eff_meshopt library not built')
    def test_simplify_effmesh_dict_single_and_multi_submesh(self) -> None:
        self.assertGreaterEqual(meshopt_version(), 1030)
        author = _make_grid_effmesh(24, 24, two_submeshes=False)
        orig_tris = len(author['indices']) // 3
        out, stats = simplify_effmesh_dict(author, 0.4, min_triangles=100)
        self.assertTrue(stats['simplified'])
        self.assertLess(stats['new_tris'], orig_tris)
        self.assertLess(stats['new_verts'], author['vertex_count'])
        self.assertEqual(len(out['blend_channels']), 0)
        self.assertEqual(len(out['skin']), out['vertex_count'])
        for w, b in out['skin']:
            self.assertAlmostEqual(sum(w), 1.0, places=5)
            self.assertTrue(all(0 <= bi < 2 for bi in b))

        # Multi-submesh keeps contiguous ordered submesh coverage
        author2 = _make_grid_effmesh(24, 24, two_submeshes=True)
        out2, stats2 = simplify_effmesh_dict(author2, 0.45, min_triangles=100)
        self.assertTrue(stats2['simplified'])
        self.assertEqual(len(out2['submeshes']), 2)
        covered = sum(row[2] for row in out2['submeshes'])
        self.assertEqual(covered, len(out2['indices']))

    def test_package_descriptor_separates_non_lod0_replace_rules(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'mod.ini').write_text(
                '\n'.join([
                    '[Mod]',
                    'format=3',
                    'id=test_lod_split',
                    '',
                    '[Mesh_A0]',
                    'path=meshes/a0.effres',
                    '[PartA0]',
                    'mesh=Mesh_A0',
                    'visible=1',
                    '',
                    '[Mesh_A1]',
                    'path=meshes/a1.effres',
                    '[PartA1]',
                    'mesh=Mesh_A1',
                    'visible=1',
                    '',
                    '[ReplaceS_actor_chen_cloth_01_lod0]',
                    'target.path=assets/beyond/arts/entity/actor/girl/chen/models/s_actor_chen_cloth_01_lod0.asset',
                    'target.asset=S_actor_chen_cloth_01_lod0',
                    'parts=PartA0',
                    '',
                    '[ReplaceS_actor_chen_cloth_01_lod1]',
                    'target.path=assets/beyond/arts/entity/actor/girl/chen/models/sk_actor_chen_01.fbx',
                    'target.asset=S_actor_chen_cloth_01_lod1',
                    'parts=PartA1',
                ]),
                encoding='utf-8',
            )
            desc = describe_package(root)
            self.assertIn('A0', desc['parts'])
            self.assertNotIn('A1', desc['parts'])
            self.assertTrue(desc['lodInfo']['hasRealLods'])
            self.assertEqual(desc['lodInfo']['levels'], [0, 1])
            self.assertIn('A0', desc['lodInfo']['baseParts'])
            self.assertNotIn('A1', desc['lodInfo']['baseParts'])
            self.assertIn('A1', desc['lodInfo']['lodParts']['1'])

    def test_real_package_lod_roundtrip_if_available(self) -> None:
        sample = data_root() / 'outputs' / 'exports' / 'gilberta-formal-fixed2'
        if not (sample / 'mod.ini').is_file() or not is_meshopt_available():
            self.skipTest('local gilberta-formal-fixed2 sample or eff_meshopt unavailable')
        from studio.ecosystems.eff.lod_generator import (
            generate_package_lods,
            inspect_package_lods,
            revert_package_lods,
        )
        with tempfile.TemporaryDirectory() as tmp:
            pkg = Path(tmp) / 'gilberta-test'
            shutil.copytree(sample, pkg)
            res = generate_package_lods(pkg, levels=[1, 2], preset='balanced')
            self.assertGreater(res['generatedMeshes'], 0)
            self.assertIn('FORMAT3-DECLARATIONS-VALID', res['validation'])
            after = inspect_package_lods(pkg)
            self.assertTrue(after['hasAutoLod'])
            self.assertFalse(after['currentLodStats']['1']['sharedWithLod0'])
            self.assertLess(
                after['currentLodStats']['1']['triangles'],
                after['currentLodStats']['0']['triangles'],
            )
            rev = revert_package_lods(pkg)
            self.assertTrue(rev['reverted'])
            self.assertTrue(rev['valid'])

    def test_queue_defaults_enable_optimization_and_quality_lod(self) -> None:
        from types import SimpleNamespace
        from studio.server.methods.queue import SessionQueue

        queue = SessionQueue(SimpleNamespace(notify=lambda *_a, **_kw: None))
        added, _duplicates = queue.add_detailed([
            {'modDir': '/mods/a', 'targetEcosystem': 'eff'},
            {'modDir': '/mods/b', 'targetEcosystem': 'bem'},
            {
                'modDir': '/mods/c',
                'targetEcosystem': 'eff',
                'optimizeTextures': False,
                'autoLod': False,
                'autoLodPreset': 'performance',
            },
        ])
        by_dir = {item['modDir']: item for item in added}

        eff_item = by_dir['/mods/a']
        self.assertTrue(eff_item['optimizeTextures'])
        self.assertEqual(eff_item['textureTier'], 'smart')
        self.assertEqual(eff_item['textureMipPolicy'], 'auto')
        self.assertNotIn('textureGenerateMips', eff_item)
        self.assertTrue(eff_item['textureCompressRgba'])
        self.assertTrue(eff_item['autoLod'])
        self.assertEqual(eff_item['autoLodPreset'], 'quality')
        self.assertTrue(eff_item['autoLodProtectFace'])
        self.assertTrue(eff_item['autoLodProtectHair'])
        self.assertTrue(eff_item['autoLodLockBorder'])

        bem_item = by_dir['/mods/b']
        self.assertNotIn('optimizeTextures', bem_item)
        self.assertNotIn('autoLod', bem_item)

        custom_item = by_dir['/mods/c']
        self.assertFalse(custom_item['optimizeTextures'])
        self.assertFalse(custom_item['autoLod'])
        self.assertEqual(custom_item['autoLodPreset'], 'performance')

    def test_queue_migrates_legacy_generate_mips_bool(self) -> None:
        from types import SimpleNamespace
        from studio.server.methods.queue import SessionQueue

        queue = SessionQueue(SimpleNamespace(notify=lambda *_a, **_kw: None))
        added, _duplicates = queue.add_detailed([
            {'modDir': '/mods/keep', 'textureGenerateMips': False},
            {'modDir': '/mods/full', 'textureGenerateMips': True},
            {'modDir': '/mods/explicit', 'textureGenerateMips': False, 'textureMipPolicy': 'auto'},
            {'modDir': '/mods/tier', 'textureTier': 'lossless'},
        ])
        by_dir = {item['modDir']: item for item in added}
        self.assertEqual(by_dir['/mods/keep']['textureMipPolicy'], 'keep')
        self.assertEqual(by_dir['/mods/full']['textureMipPolicy'], 'full')
        self.assertEqual(by_dir['/mods/explicit']['textureMipPolicy'], 'auto')
        self.assertNotIn('textureGenerateMips', by_dir['/mods/keep'])
        # Legacy tier ids survive in the queue item and normalize in the CLI builder.
        self.assertEqual(by_dir['/mods/tier']['textureTier'], 'lossless')

    def test_convert_cmd_normalizes_legacy_tiers_and_mip_policy(self) -> None:
        class _DummyCtx:
            resource_root = Path('.')

            def settings(self):
                return {}

        cmd = build_convert_command(
            _DummyCtx(),
            {
                'modDir': 'C:/mods/sample',
                'optimizeTextures': True,
                'textureTier': 'tight4k',
                'textureMipPolicy': 'full',
            },
        )
        self.assertEqual(cmd[cmd.index('--texture-tier') + 1], '4k')
        self.assertEqual(cmd[cmd.index('--texture-mips') + 1], 'full')

        legacy = build_convert_command(
            _DummyCtx(),
            {'modDir': 'C:/mods/sample', 'optimizeTextures': True, 'textureTier': 'lossless'},
        )
        self.assertEqual(legacy[legacy.index('--texture-tier') + 1], 'strict')
        self.assertNotIn('--texture-mips', legacy)

    def test_texopt_cli_batch_lod_invokes_generator_and_skips_authored_lods(self) -> None:
        from unittest import mock
        from studio.core.texture_optimizer import run_texopt_cli

        with tempfile.TemporaryDirectory() as tmp:
            mod_shared = Path(tmp) / 'mod_shared'
            mod_authored = Path(tmp) / 'mod_authored'
            mod_shared.mkdir()
            mod_authored.mkdir()
            spec = Path(tmp) / 'mods.json'
            spec.write_text(json.dumps([str(mod_shared), str(mod_authored)]), encoding='utf-8')

            def fake_inspect(md, **_kw):
                if Path(md).name == 'mod_authored':
                    return {
                        'hasOfficialSource': True,
                        'hasAutoLod': False,
                        'hasRealLods': True,
                        'availableLodLevels': [0, 1, 2],
                        'targetLodLevels': [1, 2],
                        'currentLodStats': {
                            '0': {'sharedWithLod0': False},
                            '1': {'sharedWithLod0': False},
                        },
                    }
                return {
                    'hasOfficialSource': True,
                    'hasAutoLod': False,
                    'hasRealLods': False,
                    'availableLodLevels': [0, 1, 2, 3],
                    'targetLodLevels': [1, 2, 3],
                    'currentLodStats': {
                        '0': {'sharedWithLod0': False},
                        '1': {'sharedWithLod0': True},
                    },
                }

            generated: list[tuple[str, dict]] = []

            def fake_generate(md, **kw):
                generated.append((Path(md).name, kw))
                return {'generatedMeshes': 6}

            with (
                mock.patch('studio.ecosystems.eff.lod_generator.inspect_package_lods', side_effect=fake_inspect),
                mock.patch('studio.ecosystems.eff.lod_generator.generate_package_lods', side_effect=fake_generate),
            ):
                rc = run_texopt_cli([
                    '--mods', str(spec),
                    '--skip-textures',
                    '--generate-lods',
                    '--lod-preset', 'quality',
                    '--no-lod-protect-hair',
                    '--delete-mods-file',
                ])

            self.assertEqual(rc, 0)
            self.assertFalse(spec.exists())
            self.assertEqual(len(generated), 1)
            self.assertEqual(generated[0][0], 'mod_shared')
            self.assertEqual(generated[0][1]['levels'], [1, 2, 3])
            self.assertEqual(generated[0][1]['preset'], 'quality')
            self.assertTrue(generated[0][1]['protect_face'])
            self.assertFalse(generated[0][1]['protect_hair'])

    def test_texopt_cli_batch_lod_real_package_if_available(self) -> None:
        sample = data_root() / 'outputs' / 'exports' / 'gilberta-formal-fixed2'
        if not (sample / 'mod.ini').is_file() or not is_meshopt_available():
            self.skipTest('local gilberta-formal-fixed2 sample or eff_meshopt unavailable')
        from studio.core.texture_optimizer import run_texopt_cli
        from studio.ecosystems.eff.lod_generator import inspect_package_lods

        with tempfile.TemporaryDirectory() as tmp:
            pkg = Path(tmp) / 'gilberta-batch-lod'
            shutil.copytree(sample, pkg)
            spec = Path(tmp) / 'mods.json'
            spec.write_text(json.dumps([str(pkg)]), encoding='utf-8')
            rc = run_texopt_cli([
                '--mods', str(spec),
                '--skip-textures',
                '--generate-lods',
                '--lod-preset', 'quality',
                '--backup',
            ])
            self.assertEqual(rc, 0)
            after = inspect_package_lods(pkg)
            self.assertTrue(after['hasAutoLod'])
            self.assertTrue(after['hasRealLods'])
            self.assertFalse(after['currentLodStats']['1']['sharedWithLod0'])

    def test_typed_mesh_export_chunks_large_batches_below_limit(self) -> None:
        from studio.ecosystems.eff.lod_generator import (
            _chunk_typed_meshes,
            _export_typed_meshes_chunked,
        )

        def _make_mesh(idx: int, blob_size: int) -> dict:
            return {
                'partId': f'PartA{idx}',
                'meshId': f'MeshA{idx}',
                'path': f'meshes/a{idx}.effres',
                'material': 'MaterialA',
                'targetPath': 'assets/chr',
                'targetAsset': f'body_LOD{(idx % 2) + 1}',
                'vertices': 10,
                'indices': 12,
                'bonePaths': [],
                'shapeNames': [],
                'fieldData': {'m_VertexData': b'x' * blob_size},
                'authorData': b'y' * blob_size,
            }

        templates = [
            {
                'kind': 'Mesh',
                'path': 'assets/chr',
                'asset': 'body_LOD1',
                'cab': 'CAB-1',
                'pathId': 1,
                'file': 'snap1',
                'sha256': 'aa',
            },
            {
                'kind': 'Mesh',
                'path': 'assets/chr',
                'asset': 'body_LOD2',
                'cab': 'CAB-2',
                'pathId': 2,
                'file': 'snap2',
                'sha256': 'bb',
            },
        ]
        meshes = [_make_mesh(i, 50_000) for i in range(5)]
        chunks = _chunk_typed_meshes(meshes, max_chunk_bytes=220_000)
        self.assertEqual([len(c) for c in chunks], [2, 2, 1])

        calls: list[int] = []

        class FakeDll:
            def EFF_AuthorAssetsAbi(self) -> int:
                return 3

            def EFF_AuthorAssets_ExportTypedW(self, _ptr, size, _out, resp, _cap) -> int:
                calls.append(int(size))
                resp.value = b'OK'
                return 0

        written = _export_typed_meshes_chunked(
            FakeDll(),
            'test_mod',
            templates,
            meshes,
            Path('.'),
            max_chunk_bytes=220_000,
        )
        self.assertEqual(len(calls), 3)
        self.assertEqual(len(written), 5)
        self.assertTrue(all(sz < 250_000 for sz in calls))

    def test_lod_native_pack_decodes_author_data_and_encodes_raw_field_bytes(self) -> None:
        import base64
        import struct
        import zlib
        from types import SimpleNamespace
        from unittest import mock
        from studio.pipeline.blender import lod_native_pack

        fake_v6 = b'EFFMESH\0' + struct.pack('<i', 6) + b'payload-bytes'
        fake_v7 = b'EFFMESH\0' + struct.pack('<iI', 7, len(fake_v6)) + zlib.compress(fake_v6)
        seen_decoded: list[bytes] = []
        seen_payloads: list[bytes] = []

        fake_eiem = SimpleNamespace(
            decode_mesh=lambda raw: (seen_decoded.append(raw), {'vertex_count': 3})[1]
        )

        class FakeAuthorSource:
            def __init__(self, _pkg, _core) -> None:
                self.rows = {'CAB-1': {'snapshot': {'file': 'snap1.bin', 'sha256': 'aa'}}}

            def resolve(self, _kind, _path, _asset):
                return {'native': {'cab': 'CAB-1', 'pathId': 1}}

            def tree(self, _res):
                return {'m_VertexData': {}}

        fake_mods = {
            'author_source': SimpleNamespace(AuthorCore=lambda _p: object(), AuthorSource=FakeAuthorSource),
            'mesh': SimpleNamespace(
                native_mesh=lambda _tpl, author, _name: (
                    {'m_VertexData': b'vertex-blob-' + str(author['vertex_count']).encode()},
                    {},
                )
            ),
            'type_tree': SimpleNamespace(encode=lambda v: bytes(v)),
            'delta_apply': SimpleNamespace(GEOMETRY_FIELDS=('m_VertexData',)),
        }

        class FakeAssetsDll:
            def __init__(self) -> None:
                self.calls = 0

            def EFF_AuthorAssetsAbi(self) -> int:
                return 3

            def EFF_AuthorAssets_ExportTypedW(self, ptr, size, _out, resp, _cap) -> int:
                import ctypes
                blob = ctypes.string_at(ptr, size)
                seen_payloads.append(blob)
                self.calls += 1
                if self.calls == 1:
                    resp.value = b'snapshot signature/version mismatch'
                    return 1
                resp.value = b'OK'
                return 0

            def EFF_AuthorAssets_ValidateManifestW(self, _root, _ptr, _size, resp, _cap) -> int:
                resp.value = b'FORMAT3-DECLARATIONS-VALID'
                return 0

        with tempfile.TemporaryDirectory() as tmp:
            mod_root = Path(tmp) / 'mod'
            mod_root.mkdir()
            (mod_root / 'mod.ini').write_text('[Mod]\nformat=3\nid=test_mod\n', encoding='utf-8')
            job_path = Path(tmp) / 'job.json'
            result_path = Path(tmp) / 'result.json'
            job_path.write_text(
                json.dumps({
                    'addonDir': str(tmp),
                    'toolsDir': str(tmp),
                    'sourcePackage': str(tmp),
                    'modRoot': str(mod_root),
                    'modId': 'test_mod',
                    'meshes': [
                        {
                            'partId': 'PartA',
                            'meshId': 'MeshA',
                            'path': 'meshes/a_lod1.effres',
                            'material': 'MatA',
                            'targetPath': 'assets/chr',
                            'targetAsset': 'body_LOD1',
                            'vertices': 3,
                            'indices': 3,
                            'bonePaths': [],
                            'shapeNames': [],
                            'fieldData': {},
                            'authorData': base64.b64encode(fake_v7).decode('ascii'),
                        }
                    ],
                }),
                encoding='utf-8',
            )
            with (
                mock.patch.object(lod_native_pack, '_load_assets_dll', return_value=FakeAssetsDll()),
                mock.patch.object(lod_native_pack, '_load_eiem_format', return_value=fake_eiem),
                mock.patch.object(lod_native_pack, '_load_nativepack', return_value=fake_mods),
            ):
                res = lod_native_pack.run(str(job_path), str(result_path))

        self.assertTrue(res['ok'])
        self.assertEqual(res['validationStatus'], 0)
        self.assertEqual(res['validation'], 'FORMAT3-DECLARATIONS-VALID')
        self.assertEqual(seen_decoded, [fake_v6])
        self.assertEqual(len(seen_payloads), 2)
        self.assertIn(b'vertex-blob-3', seen_payloads[0])
        self.assertIn(fake_v7, seen_payloads[0])
        self.assertIn(fake_v6, seen_payloads[1])
        self.assertNotIn(fake_v7, seen_payloads[1])


if __name__ == '__main__':
    unittest.main()
