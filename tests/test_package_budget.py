from __future__ import annotations

import hashlib
import json
import struct
import tempfile
import unittest
from pathlib import Path

import numpy as np

from studio.core.effmesh_io import wrap_effmesh_v7, write_effmesh
from studio.core.effres import HEADER_STRUCT, MAGIC_ENVELOPE
from studio.ecosystems.eff.package_budget import package_budget


def _mesh(path: Path, *, morph: bool = False) -> bytes:
    # 0 and 1 match exactly, 2 differs only in skin weights, 3 only in UV7,
    # and 4 only in bone indices. Unused index slots must not mark 0 as used.
    vertices = np.array([[0, 0, 1]] * 5, dtype=np.float32)
    uvs = np.array([[0, 0], [0, 0], [0, 0], [0, 1], [0, 0]], dtype=np.float32)
    weights = np.array([[1, 0, 0, 0]] * 5, dtype=np.float32)
    weights[2] = [0.5, 0.5, 0, 0]
    bones = np.zeros((5, 4), dtype=np.uint32)
    bones[4, 0] = 1
    write_effmesh(
        path, name='Body', vertices=vertices, uvs=(None,) * 7 + (uvs,),
        indices=np.array([0, 0, 1, 2], dtype=np.uint32),
        submeshes=[(0, 1, 3, 1, 1, 3)],
        skin_weights=weights, skin_bones=bones, bone_paths=('A', 'B'),
        bindposes=[np.eye(4), np.eye(4)],
        blend_frames=[('Shape', [(1, 0.1, 0, 0), (2, 0.2, 0, 0)])] if morph else None,
    )
    return path.read_bytes()


def _envelope(author: bytes, *, native: bytes, shapes: tuple[str, ...] = ()) -> bytes:
    def u64(value: int) -> bytes:
        return struct.pack('<Q', value)

    def string(value: str) -> bytes:
        raw = value.encode()
        return u64(len(raw)) + raw

    meta = b''.join((
        string('EFF_AUTHOR_RESOURCE_METADATA/3'), u64(1), string('PartBody'),
        string('body.effres'), string('assets/body.asset'), string('marker'),
        string(hashlib.sha256(native).hexdigest()), string('MaterialBody'),
        u64(5), u64(4), u64(0), u64(len(shapes)), *(string(shape) for shape in shapes),
        u64(0), u64(0), u64(0), u64(len(native)), u64(len(author)),
        string(hashlib.sha256(author).hexdigest()),
    ))
    return HEADER_STRUCT.pack(
        MAGIC_ENVELOPE, 3, 1, len(meta), len(native) + len(author), hashlib.sha256(meta).digest(),
    ) + meta + native + author


class PackageBudgetTest(unittest.TestCase):
    def test_budget_groups_paths_once_and_details_respect_skin_and_base_vertex(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            body = root / 'meshes/body.effres'
            # The studio writer emits the same record schema as v6 in its raw v1 header.
            raw = _mesh(body, morph=True)
            author = wrap_effmesh_v7(raw[:8] + struct.pack('<i', 6) + raw[12:])
            payload = _envelope(author, native=b'CAB data', shapes=('Shape',))
            body.write_bytes(payload)
            lod1 = root / 'custom/lower.effres'
            lod1_raw = _mesh(lod1)
            lod1_payload = _envelope(lod1_raw, native=b'another CAB')
            lod1.write_bytes(lod1_payload)
            unused = _mesh(root / 'meshes/unused.mesh')
            ini = '''[TextureTTL_named]
    dds = custom/faded.dds
[Mod]
format=3
[MeshBody]
path=meshes/body.effres
[MeshAlias]
path=meshes/body.effres
[MeshLower]
path=custom/lower.effres
[PartBody]
mesh=MeshBody
material=MaterialBody
[PartAlias]
mesh=MeshAlias
material=MaterialBody
[PartLower]
mesh=MeshLower
material=MaterialBody
[ReplaceBody]
target.path=assets/body.fbx
target.asset=Body_LOD0
parts=PartBody
lod.path=assets/body.fbx
lod.2.asset=Body_LOD2
[ReplaceBodyLOD3]
target.path=assets/body.fbx
target.asset=Body_LOD3
parts=PartAlias
[ReplaceLower]
target.path=assets/cloth.fbx
target.asset=Cloth_LOD1
parts=PartLower
[TextureAlias]
dds=custom/faded.dds
'''
            ini_bytes = ini.encode('utf-8-sig')
            (root / 'mod.ini.off').write_bytes(ini_bytes)
            for name, size in (
                ('textures/Cutout_a.dds', 4), ('custom/faded.dds', 8),
                ('textures/GLOWMASK_b.dds', 5), ('textures/LayerMix_a.dds', 2),
                ('textures/plain.dds', 7), ('textures/readme.txt', 11), ('preview.jpg', 9),
            ):
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b'x' * size)

            brief = package_budget(root)
            self.assertNotIn('detail', brief)
            report = package_budget(root, detailed=True)
            detail = report.pop('detail')
            self.assertEqual(brief, report)
            self.assertEqual(report['warnings'], [])
            self.assertEqual(report['textureBytesByKind'], {
                'all': 26, 'cutout': 4, 'ttl': 8, 'glow': 5, 'layerMix': 2, 'other': 7,
            })
            self.assertEqual(report['lodBytes'], {
                'lod0': 0, 'lod1': len(lod1_payload), 'lod2': 0, 'lod3': 0,
                'shared': len(payload), 'unassigned': len(unused),
            })
            self.assertEqual(report['nativeBytes'], 19)
            self.assertEqual(report['authorBytes'], len(author) + len(lod1_raw) + len(unused))
            self.assertEqual(report['morphMeshBytes'], len(payload))
            self.assertEqual(report['morphMeshCount'], 1)
            self.assertEqual(report['vertexCount'], 15)
            self.assertEqual(report['indexCount'], 12)
            self.assertEqual(report['otherBytes'], len(ini_bytes) + 11 + 9)
            self.assertEqual(report['totalBytes'], len(payload) + len(lod1_payload) + len(unused)
                             + len(ini_bytes) + 46)
            self.assertEqual(detail, {
                'analyzedMeshes': 3, 'analyzedVertices': 15,
                'duplicateBaseVerticesUpperBound': 3, 'duplicateBaseVertexBytesUpperBound': 156,
                'orphanVertices': 6, 'sparseShapeRecords': 2, 'sparseShapeBytes': 80,
                'shapeFrames': 1,
            })
            json.dumps(report | {'detail': detail})

    def test_explicit_shared_lod_targets_need_no_distinct_mesh_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mesh = _mesh(root / 'meshes/body.mesh')
            ini = '''[Mod]
format=3
[MeshBody]
path=meshes/body.mesh
[PartBody]
mesh=MeshBody
[ReplaceBody]
target.path=assets/body.fbx
target.asset=Body_LOD0
parts=PartBody
lod.path=assets/body.fbx
lod.2.asset=Body_LOD2
'''
            (root / 'mod.ini').write_text(ini, encoding='utf-8')
            report = package_budget(root)
            self.assertEqual(report['lodBytes']['shared'], len(mesh))
            self.assertEqual(report['lodBytes']['lod0'], 0)
            self.assertEqual(report['lodBytes']['lod2'], 0)

    def test_external_references_and_links_are_not_package_payload(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            parent = Path(tmp)
            root = parent / 'pkg'
            root.mkdir()
            outside = parent / 'outside'
            outside.mkdir()
            (outside / 'mod.ini').write_text('[Texture]\ndds=outside.dds\n', encoding='utf-8')
            (outside / 'outside.dds').write_bytes(b'outside')
            try:
                (root / 'mod.ini').symlink_to(outside / 'mod.ini')
                (root / 'textures').symlink_to(outside, target_is_directory=True)
                (root / 'outside.dds').symlink_to(outside / 'outside.dds')
                (parent / 'linked-package').symlink_to(root, target_is_directory=True)
            except OSError as exc:
                self.skipTest(f'symlinks unavailable: {exc}')
            backup = root / '.studio-tex-backup' / 'textures'
            backup.mkdir(parents=True)
            (backup / 'backup.dds').write_bytes(b'backup')
            (root / '.auto-lod-backup.ini').write_bytes(b'backup ini')
            ini = '[TextureA]\ndds=../outside/outside.dds\n[TextureB]\ndds=textures/outside.dds\n'
            (root / 'mod.ini.off').write_text(ini, encoding='utf-8', newline='\n')
            report = package_budget(root)
            self.assertEqual(report['fileCount'], 1)
            self.assertEqual(report['totalBytes'], len(ini))
            self.assertEqual(report['textureBytes'], 0)
            self.assertEqual(package_budget(parent / 'linked-package')['totalBytes'], 0)

    def test_invalid_snapshot_keeps_on_disk_bytes_and_warns_in_detail(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mesh = root / 'meshes/body.effres'
            raw = _mesh(mesh)
            payload = _envelope(raw, native=b'native')
            mesh.write_bytes(payload[:-1] + bytes([payload[-1] ^ 1]))
            report = package_budget(root, detailed=True)
            self.assertEqual(report['meshBytes'], len(payload))
            self.assertEqual(report['authorBytes'], len(raw))
            self.assertEqual(report['vertexCount'], 5)
            self.assertEqual(report['detail']['analyzedVertices'], 0)
            self.assertIn('editable snapshot checksum differs', report['warnings'][0])
