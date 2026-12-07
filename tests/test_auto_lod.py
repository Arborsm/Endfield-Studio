"""Tests for native meshoptimizer bindings and EFF Format 3 auto-LOD generator."""
from __future__ import annotations

import math
import shutil
import tempfile
import unittest
from pathlib import Path

import numpy as np

from studio.ecosystems.eff.convert_cmd import build_convert_command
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
                'autoLod': True,
                'autoLodPreset': 'performance',
                'autoLodProtectFace': False,
            },
        )
        self.assertIn('--auto-lod', cmd)
        self.assertIn('--auto-lod-preset', cmd)
        self.assertIn('performance', cmd)
        self.assertIn('--auto-lod-no-protect-face', cmd)

    def test_rpc_registry_registers_eff_lod_methods(self) -> None:
        reg = build_registry()
        self.assertIn('eff.lod.inspect', reg)
        self.assertIn('eff.lod.generate', reg)
        self.assertIn('eff.lod.revert', reg)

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
            self.assertIn('A1', desc['lodInfo']['lodParts']['1'])

    def test_real_package_lod_roundtrip_if_available(self) -> None:
        sample = Path('outputs/exports/gilberta-formal-fixed2')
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


if __name__ == '__main__':
    unittest.main()
