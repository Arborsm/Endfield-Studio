"""Unit and integration tests for Auto-Rig cloth physics, local AI Rigging manager, and AI-Native Workshop."""
from __future__ import annotations

import json
import math
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from studio.ai.catalog import _infer_model_vision, resolve_model_supports_vision
from studio.deps.ai_rigging import (
    detect_hardware_capabilities,
    get_ai_rigging_status,
    import_ai_rigging_model,
    remove_ai_rigging_asset,
)
from studio.server.methods import build_registry
from studio.workshop.ai_agent import run_workshop_ai_turn
from studio.workshop.autorig.colliders import fit_body_colliders, fit_sleeve_colliders, resolve_physics_preset
from studio.workshop.autorig.detect import (
    _classify_rig_status,
    _compute_drop_below_arm,
    detect_cloth_candidates,
)
from studio.workshop.autorig.evaluate import evaluate_autorig_solution
from studio.workshop.autorig.exporter import (
    _copy_package_lightweight,
    _remove_ini_sections,
    _safe_replace_file,
)
from studio.workshop.autorig.mesh_ops import LoadedPartMesh, compute_vertex_normals, weld_vertices
from studio.workshop.autorig.outfit import _ARM_BONE_RE, _NON_SKIRT_TRIM_RE
from studio.workshop.autorig.postprocess import (
    combine_and_postprocess_weights,
    transfer_weights_to_lod_mesh,
)
from studio.workshop.autorig.rig_gen import generate_cloth_chains, generate_sleeve_chains
from studio.workshop.autorig.solver import _resolve_parent_bone_path
from studio.workshop.autorig.weights_geo import solve_geometric_cloth_weights


def _make_skirt_loaded_mesh(
    *,
    n_rings: int = 12,
    n_cols: int = 32,
    slit_gap_rad: float = 0.0,
    dual_shell: bool = False,
) -> LoadedPartMesh:
    """Build a Z-up synthetic skirt mesh initially bound 100% to L/R Thigh bones."""
    z_top = 0.92
    z_bot = 0.48
    r_top = 0.16
    r_bot = 0.24

    def _build_sheet(radius_offset: float, flip_winding: bool) -> tuple[np.ndarray, np.ndarray]:
        verts = []
        closed = slit_gap_rad <= 1e-4
        for ri in range(n_rings):
            t = ri / (n_rings - 1)
            z = z_top * (1.0 - t) + z_bot * t
            r = r_top * (1.0 - t) + r_bot * t + radius_offset
            for ci in range(n_cols):
                if closed:
                    theta = (ci / n_cols) * 2.0 * math.pi
                else:
                    span = 2.0 * math.pi - slit_gap_rad
                    theta = 0.5 * slit_gap_rad + (ci / (n_cols - 1)) * span
                verts.append([r * math.cos(theta), r * math.sin(theta), z])
        tris = []
        col_end = n_cols if closed else n_cols - 1
        for ri in range(n_rings - 1):
            for ci in range(col_end):
                ci_next = (ci + 1) % n_cols
                a = ri * n_cols + ci
                b = ri * n_cols + ci_next
                c = (ri + 1) * n_cols + ci
                d = (ri + 1) * n_cols + ci_next
                if flip_winding:
                    tris.append([a, c, b])
                    tris.append([b, c, d])
                else:
                    tris.append([a, b, c])
                    tris.append([b, d, c])
        return np.asarray(verts, dtype=np.float64), np.asarray(tris, dtype=np.int32)

    outer_v, outer_t = _build_sheet(0.0, False)
    if dual_shell:
        inner_v, inner_t = _build_sheet(-0.004, True)
        inner_t = inner_t + len(outer_v)
        verts = np.vstack([outer_v, inner_v])
        tris = np.vstack([outer_t, inner_t])
    else:
        verts = outer_v
        tris = outer_t

    normals = compute_vertex_normals(verts, tris)
    n = len(verts)
    bone_paths = [
        'Root/Bip001/Bip001_Pelvis',
        'Root/Bip001/Bip001_Pelvis/Bip001_L_Thigh',
        'Root/Bip001/Bip001_Pelvis/Bip001_L_Thigh/Bip001_L_Calf',
        'Root/Bip001/Bip001_Pelvis/Bip001_R_Thigh',
        'Root/Bip001/Bip001_Pelvis/Bip001_R_Thigh/Bip001_R_Calf',
    ]
    skin_i = np.zeros((n, 4), dtype=np.int32)
    skin_w = np.zeros((n, 4), dtype=np.float32)
    skin_i[:, 0] = np.where(verts[:, 0] >= 0.0, 1, 3)
    skin_w[:, 0] = 1.0

    pos_list = [
        np.array([0.0, 0.0, 0.94], dtype=np.float64),
        np.array([0.09, 0.0, 0.88], dtype=np.float64),
        np.array([0.09, 0.0, 0.45], dtype=np.float64),
        np.array([-0.09, 0.0, 0.88], dtype=np.float64),
        np.array([-0.09, 0.0, 0.45], dtype=np.float64),
    ]
    bone_positions = {bp: pos for bp, pos in zip(bone_paths, pos_list)}
    bindposes = np.zeros((len(bone_paths), 4, 4), dtype=np.float64)
    for bi, pos in enumerate(pos_list):
        m = np.eye(4, dtype=np.float64)
        m[:3, 3] = -pos
        bindposes[bi] = m.T

    return LoadedPartMesh(
        part_id='PartSkirt_Test',
        mesh_id='Mesh_PartSkirt_Test',
        mesh_rel_path='meshes/skirt.effres',
        lod_level=0,
        replace_id='ReplaceS_actor_test_cloth_lod0',
        target_asset='S_actor_test_cloth_lod0',
        coordinate='unity-y-up-left-handed',
        vertices=verts,
        normals=normals,
        triangles=tris,
        skin_weights=skin_w,
        skin_indices=skin_i,
        bone_paths=bone_paths,
        bindposes=bindposes,
        bone_positions=bone_positions,
    )


class TestAutoRigGeometryPipeline(unittest.TestCase):
    def test_closed_cylinder_skirt_end_to_end(self) -> None:
        loaded = _make_skirt_loaded_mesh(slit_gap_rad=0.0, dual_shell=False)
        welded = weld_vertices(loaded.vertices, loaded.triangles, loaded.normals)
        self.assertEqual(welded.component_count, 1)

        sel_mask = np.ones(len(welded.positions), dtype=bool)
        axis_center = np.array([0.0, 0.0, 0.70], dtype=np.float64)
        rig = generate_cloth_chains(
            welded.positions,
            sel_mask,
            sel_mask,
            axis_center,
            loaded.bone_paths[0],
            up_axis=2,
            garment_type='skirt',
            chain_count=8,
            segments=3,
            connection_mode='closed_surface',
            waist_height=0.90,
            free_height=0.80,
        )
        self.assertEqual(len(rig.bones), 24)
        self.assertEqual(rig.connection_mode, 'closed_surface')
        self.assertEqual(sum(1 for b in rig.bones if b.role == 'FIXED'), 8)
        self.assertEqual(sum(1 for b in rig.bones if b.role == 'MOVE'), 16)

        cloth_w = solve_geometric_cloth_weights(
            welded.positions,
            welded.triangles,
            sel_mask,
            rig.bones,
            smoothness=0.62,
        )
        self.assertEqual(cloth_w.shape, (len(welded.positions), 24))
        self.assertTrue(np.all(cloth_w >= 0.0))

        post = combine_and_postprocess_weights(
            loaded,
            welded,
            sel_mask,
            sel_mask,
            [b.path for b in rig.bones],
            cloth_w,
            anchor_bone_path=loaded.bone_paths[0],
            up_axis=2,
            waist_height=0.90,
            free_height=0.80,
            strip_leg_weights=True,
            sync_inner_lining=False,
        )
        self.assertEqual(len(post['bonePaths']), len(loaded.bone_paths) + 24)
        out_w = post['skinWeights']
        out_i = post['skinIndices']
        self.assertEqual(out_w.shape, (len(loaded.vertices), 4))
        self.assertEqual(out_i.shape, (len(loaded.vertices), 4))
        np.testing.assert_allclose(np.sum(out_w, axis=1), 1.0, atol=1e-4)

        landmarks = {
            'pelvis': loaded.bone_paths[0],
            'thighL': loaded.bone_paths[1],
            'calfL': loaded.bone_paths[2],
            'thighR': loaded.bone_paths[3],
            'calfR': loaded.bone_paths[4],
        }
        colliders = fit_body_colliders(
            loaded.bone_positions,
            landmarks,
            up_axis=2,
            margin=0.008,
            include_pelvis=True,
        )
        self.assertEqual(len(colliders), 3)

        ev = evaluate_autorig_solution(
            welded=welded,
            selected_mask=sel_mask,
            outer_mask=sel_mask,
            rig=rig,
            post_result=post,
            colliders=colliders,
            physics_params=resolve_physics_preset('standard_skirt'),
        )
        self.assertLess(ev['maxNormalizationError'], 1e-3)
        self.assertTrue(ev['indicesValid'])
        self.assertAlmostEqual(ev['residualLegWeightMean'], 0.0, places=5)
        self.assertIn(ev['grade'], ('pass', 'warn'))

    def test_open_slit_skirt_prevents_cross_slit_bleed(self) -> None:
        loaded = _make_skirt_loaded_mesh(n_rings=10, n_cols=28, slit_gap_rad=0.35, dual_shell=False)
        welded = weld_vertices(loaded.vertices, loaded.triangles, loaded.normals)
        sel_mask = np.ones(len(welded.positions), dtype=bool)
        rig = generate_cloth_chains(
            welded.positions,
            sel_mask,
            sel_mask,
            np.array([0.0, 0.0, 0.70]),
            loaded.bone_paths[0],
            up_axis=2,
            garment_type='skirt',
            chain_count=8,
            segments=3,
            connection_mode='open_surface',
            waist_height=0.90,
            free_height=0.80,
        )
        self.assertEqual(rig.connection_mode, 'open_surface')
        cloth_w = solve_geometric_cloth_weights(
            welded.positions,
            welded.triangles,
            sel_mask,
            rig.bones,
            smoothness=0.65,
        )
        hem_left_idx = (10 - 1) * 28 + 0
        hem_right_idx = (10 - 1) * 28 + (28 - 1)
        wl_idx = int(welded.orig_to_welded[hem_left_idx])
        wr_idx = int(welded.orig_to_welded[hem_right_idx])
        dom_left_chain = int(np.argmax(cloth_w[wl_idx])) // 3
        dom_right_chain = int(np.argmax(cloth_w[wr_idx])) // 3
        self.assertNotEqual(dom_left_chain, dom_right_chain)
        right_bones = slice(dom_right_chain * 3, (dom_right_chain + 1) * 3)
        self.assertLess(float(np.sum(cloth_w[wl_idx, right_bones])), 0.12)

    def test_dual_shell_inner_lining_sync(self) -> None:
        loaded = _make_skirt_loaded_mesh(n_rings=8, n_cols=20, slit_gap_rad=0.0, dual_shell=True)
        welded = weld_vertices(loaded.vertices, loaded.triangles, loaded.normals)
        self.assertEqual(welded.component_count, 2)
        sel_mask = np.ones(len(welded.positions), dtype=bool)
        outer_mask = welded.component_ids == 0
        rig = generate_cloth_chains(
            welded.positions,
            sel_mask,
            outer_mask,
            np.array([0.0, 0.0, 0.70]),
            loaded.bone_paths[0],
            up_axis=2,
            garment_type='skirt',
            chain_count=6,
            segments=3,
            connection_mode='closed_surface',
            waist_height=0.90,
            free_height=0.80,
        )
        cloth_w = solve_geometric_cloth_weights(
            welded.positions,
            welded.triangles,
            outer_mask,
            rig.bones,
            smoothness=0.55,
        )
        post = combine_and_postprocess_weights(
            loaded,
            welded,
            sel_mask,
            outer_mask,
            [b.path for b in rig.bones],
            cloth_w,
            anchor_bone_path=loaded.bone_paths[0],
            up_axis=2,
            waist_height=0.90,
            free_height=0.80,
            strip_leg_weights=True,
            sync_inner_lining=True,
        )
        self.assertGreater(post['innerSyncedCount'], 0)
        out_w = post['skinWeights']
        out_i = post['skinIndices']
        half = len(loaded.vertices) // 2
        dense = np.zeros((len(loaded.vertices), len(post['bonePaths'])), dtype=np.float32)
        for k in range(4):
            dense[np.arange(len(loaded.vertices)), out_i[:, k]] += out_w[:, k]
        diff = np.abs(dense[:half] - dense[half:])
        self.assertLess(float(np.mean(diff)), 0.03)
        self.assertLess(float(np.max(diff)), 0.12)

    def test_multi_lod_weight_transfer(self) -> None:
        lod0 = _make_skirt_loaded_mesh(n_rings=10, n_cols=24)
        lod1 = _make_skirt_loaded_mesh(n_rings=6, n_cols=12)
        welded = weld_vertices(lod0.vertices, lod0.triangles, lod0.normals)
        sel_mask = np.ones(len(welded.positions), dtype=bool)
        rig = generate_cloth_chains(
            welded.positions,
            sel_mask,
            sel_mask,
            np.array([0.0, 0.0, 0.70]),
            lod0.bone_paths[0],
            up_axis=2,
            garment_type='skirt',
            chain_count=8,
            segments=3,
            connection_mode='closed_surface',
            waist_height=0.90,
            free_height=0.80,
        )
        cloth_w = solve_geometric_cloth_weights(
            welded.positions,
            welded.triangles,
            sel_mask,
            rig.bones,
        )
        post = combine_and_postprocess_weights(
            lod0,
            welded,
            sel_mask,
            sel_mask,
            [b.path for b in rig.bones],
            cloth_w,
            anchor_bone_path=lod0.bone_paths[0],
            up_axis=2,
            waist_height=0.90,
            free_height=0.80,
        )
        lod1_res = transfer_weights_to_lod_mesh(
            lod0.vertices,
            post['selectedOrigMask'],
            post['bonePaths'],
            post['skinWeights'],
            post['skinIndices'],
            lod1,
        )
        self.assertEqual(len(lod1_res['bonePaths']), len(post['bonePaths']))
        out_w1 = lod1_res['skinWeights']
        out_i1 = lod1_res['skinIndices']
        self.assertEqual(out_w1.shape, (len(lod1.vertices), 4))
        np.testing.assert_allclose(np.sum(out_w1, axis=1), 1.0, atol=1e-4)
        self.assertGreater(lod1_res['affectedVertices'], 0)
        has_cloth = np.any((out_i1 >= len(lod0.bone_paths)) & (out_w1 > 0.1))
        self.assertTrue(bool(has_cloth))

    def test_high_waisted_skirt_selects_spine_parent(self) -> None:
        loaded = _make_skirt_loaded_mesh(n_rings=10, n_cols=24)
        spine_path = 'Root/Bip001/Bip001_Pelvis/Bip001_Spine'
        pelvis_path = loaded.bone_paths[0]
        bone_paths = list(loaded.bone_paths) + [spine_path]
        spine_idx = len(bone_paths) - 1
        skin_i = loaded.skin_indices.copy()
        skin_w = loaded.skin_weights.copy()
        waist_mask = loaded.vertices[:, 2] >= 0.84
        skin_i[waist_mask, :] = 0
        skin_w[waist_mask, :] = 0.0
        skin_i[waist_mask, 0] = spine_idx
        skin_w[waist_mask, 0] = 1.0
        hi_loaded = LoadedPartMesh(
            part_id=loaded.part_id,
            mesh_id=loaded.mesh_id,
            mesh_rel_path=loaded.mesh_rel_path,
            lod_level=loaded.lod_level,
            replace_id=loaded.replace_id,
            target_asset=loaded.target_asset,
            coordinate=loaded.coordinate,
            vertices=loaded.vertices,
            normals=loaded.normals,
            triangles=loaded.triangles,
            skin_weights=skin_w,
            skin_indices=skin_i,
            bone_paths=bone_paths,
            bindposes=loaded.bindposes,
            bone_positions={**loaded.bone_positions, spine_path: np.array([0.0, 0.0, 0.98])},
        )
        welded = weld_vertices(hi_loaded.vertices, hi_loaded.triangles, hi_loaded.normals)
        sel_mask = np.ones(len(welded.positions), dtype=bool)
        landmarks = {'pelvis': pelvis_path, 'spine2': spine_path}
        resolved = _resolve_parent_bone_path(
            'skirt',
            landmarks,
            hi_loaded.bone_paths,
            loaded=hi_loaded,
            welded=welded,
            selected_mask=sel_mask,
            up_axis=2,
            waist_height=0.88,
        )
        self.assertEqual(resolved, spine_path)

        # Same geometry, different waist binding: only the spine-weighted
        # waistband should lift the pin ring above the ordinary hip cap.
        info = {'parts': [{'id': loaded.part_id, 'meshPath': loaded.mesh_rel_path}]}
        positions = {pelvis_path: np.array([0., 0., 0.77])}
        with (
            patch('studio.workshop.autorig.detect.inspect_workshop_package', return_value=info),
            patch('studio.workshop.autorig.detect.collect_package_bone_positions',
                  return_value=(positions, landmarks, 2)),
            patch('studio.workshop.autorig.detect.load_part_mesh', side_effect=[hi_loaded, loaded]),
        ):
            high = detect_cloth_candidates('.', part_id=loaded.part_id)
            low = detect_cloth_candidates('.', part_id=loaded.part_id)
        self.assertAlmostEqual(high['suggestedWaistHeight'], 0.92)
        self.assertGreater(high['suggestedFreeHeight'], low['suggestedWaistHeight'])
        self.assertAlmostEqual(low['suggestedWaistHeight'], 0.85)

    def test_trim_island_lockstep_and_waist_preservation(self) -> None:
        base = _make_skirt_loaded_mesh(n_rings=10, n_cols=24)
        # Append a tiny disconnected trim island (6 vertices) hovering 2mm outside the lower hem
        trim_v = np.array(
            [
                [0.242, 0.000, 0.52],
                [0.242, 0.010, 0.52],
                [0.242, 0.005, 0.50],
                [0.242, -0.005, 0.50],
                [0.242, 0.010, 0.49],
                [0.242, 0.000, 0.49],
            ],
            dtype=np.float64,
        )
        base_n = len(base.vertices)
        trim_t = np.array([[0, 1, 2], [2, 3, 5], [1, 4, 2]], dtype=np.int32) + base_n
        verts = np.vstack([base.vertices, trim_v])
        tris = np.vstack([base.triangles, trim_t])
        normals = compute_vertex_normals(verts, tris)

        old_cloth_bone = 'Root/Bip001/Bip001_Pelvis/Bip001_Skirt_F_01'
        bone_paths = list(base.bone_paths) + [old_cloth_bone]
        old_cloth_idx = len(bone_paths) - 1
        skin_i = np.zeros((len(verts), 4), dtype=np.int32)
        skin_w = np.zeros((len(verts), 4), dtype=np.float32)
        skin_i[:base_n] = base.skin_indices
        skin_w[:base_n] = base.skin_weights
        # Assign conflicting old cloth bone on upper waist & trim island
        skin_i[base_n:, 0] = old_cloth_idx
        skin_w[base_n:, 0] = 1.0
        waist_rows = np.flatnonzero(verts[:base_n, 2] >= 0.85)
        skin_i[waist_rows, 0] = old_cloth_idx
        skin_w[waist_rows, 0] = 1.0

        loaded = LoadedPartMesh(
            part_id=base.part_id,
            mesh_id=base.mesh_id,
            mesh_rel_path=base.mesh_rel_path,
            lod_level=base.lod_level,
            replace_id=base.replace_id,
            target_asset=base.target_asset,
            coordinate=base.coordinate,
            vertices=verts,
            normals=normals,
            triangles=tris,
            skin_weights=skin_w,
            skin_indices=skin_i,
            bone_paths=bone_paths,
            bindposes=base.bindposes,
            bone_positions={**base.bone_positions, old_cloth_bone: np.array([0.0, 0.12, 0.72])},
        )
        welded = weld_vertices(loaded.vertices, loaded.triangles, loaded.normals)
        self.assertEqual(welded.component_count, 2)
        sel_mask = np.ones(len(welded.positions), dtype=bool)
        rig = generate_cloth_chains(
            welded.positions,
            sel_mask,
            sel_mask,
            np.array([0.0, 0.0, 0.70]),
            loaded.bone_paths[0],
            up_axis=2,
            garment_type='skirt',
            chain_count=8,
            segments=3,
            connection_mode='closed_surface',
            waist_height=0.90,
            free_height=0.80,
        )
        cloth_w = solve_geometric_cloth_weights(
            welded.positions,
            welded.triangles,
            sel_mask,
            rig.bones,
            smoothness=0.60,
        )
        post = combine_and_postprocess_weights(
            loaded,
            welded,
            sel_mask,
            sel_mask,
            [b.path for b in rig.bones],
            cloth_w,
            anchor_bone_path=loaded.bone_paths[0],
            up_axis=2,
            waist_height=0.90,
            free_height=0.80,
            strip_leg_weights=True,
            sync_inner_lining=True,
        )
        out_i = post['skinIndices']
        out_w = post['skinWeights']
        # Fixed waist rows retain their authored palette and weights, including native skirt bones.
        pinned = np.flatnonzero(verts[:, 2] >= .90)
        self.assertGreater(len(pinned), 0)
        np.testing.assert_array_equal(out_i[pinned], skin_i[pinned])
        np.testing.assert_array_equal(out_w[pinned], skin_w[pinned])
        self.assertFalse(post['selectedOrigMask'][pinned].any())
        # Trim island vertices must inherit positive cloth weights from the primary outer shell
        trim_cloth_mass = np.where(out_i[base_n:] >= len(bone_paths), out_w[base_n:], 0.0).sum(axis=1)
        self.assertTrue(bool(np.all(trim_cloth_mass > 0.8)))


class TestLocalAiRiggingAndWorkshopAgent(unittest.TestCase):
    def test_ai_rigging_status_offline_import_and_remove(self) -> None:
        hw = detect_hardware_capabilities()
        self.assertTrue(
            hw['recommendedBackend'] in ('cpu', 'directml')
            or str(hw['recommendedBackend']).startswith('cuda')
        )
        self.assertIn('cpuThreads', hw)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            st0 = get_ai_rigging_status(root)
            self.assertFalse(st0['runtime']['installed'])
            self.assertEqual([m['id'] for m in st0['models']], ['unirig-skin-v1'])
            self.assertFalse(st0['models'][0]['installed'])

            src_weights = root / 'dummy_unirig.safetensors'
            src_weights.write_bytes(b'UNIRIG_TEST_WEIGHTS_PAYLOAD' * 64)
            st1 = import_ai_rigging_model('unirig-skin-v1', src_weights, data_root=root)
            m1 = next(m for m in st1['models'] if m['id'] == 'unirig-skin-v1')
            self.assertTrue(m1['installed'])
            self.assertGreater(m1['sizeBytes'], 0)
            self.assertTrue(Path(m1['path']).is_dir())

            st2 = remove_ai_rigging_asset('unirig-skin-v1', data_root=root)
            m2 = next(m for m in st2['models'] if m['id'] == 'unirig-skin-v1')
            self.assertFalse(m2['installed'])

            # Retired placeholder folders from older installs remain safely removable.
            legacy_dir = Path(m1['path']).parent / 'unirig-full-v1'
            legacy_dir.mkdir(parents=True, exist_ok=True)
            (legacy_dir / 'skin.safetensors').write_bytes(b'LEGACY')
            remove_ai_rigging_asset('unirig-full-v1', data_root=root)
            self.assertFalse(legacy_dir.exists())

    def test_ai_rigging_worker_probe_subprocess(self) -> None:
        worker = Path(__file__).resolve().parents[2] / 'studio' / 'workshop' / 'autorig' / 'worker' / 'ai_rigging_worker.py'
        cp = subprocess.run(
            [sys.executable, str(worker), '--probe'],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(cp.returncode, 0, msg=cp.stderr)
        payload = json.loads(cp.stdout.strip().splitlines()[-1])
        self.assertIn('python', payload)
        self.assertIn('torch', payload)
        self.assertIn('onnxruntime', payload)
        self.assertIn('safetensors', payload)

    def test_deps_ai_rigging_status_rpc(self) -> None:
        reg = build_registry()
        for name in (
            'deps.aiRigging.status',
            'deps.aiRigging.installRuntime',
            'deps.aiRigging.downloadModel',
            'deps.aiRigging.importModel',
            'deps.aiRigging.remove',
            'workshop.autorig.detect',
            'workshop.autorig.solve',
            'workshop.autorig.apply',
            'workshop.ai.run',
        ):
            self.assertIn(name, reg)
        with tempfile.TemporaryDirectory() as td:
            ctx = SimpleNamespace(data_root=Path(td))
            res = reg['deps.aiRigging.status'](ctx, {'probeHardware': False})
            self.assertIn('hardware', res)
            self.assertIn('runtime', res)
            self.assertIn('models', res)
            self.assertIn('mirrors', res)

    def test_workshop_ai_agent_offline_preset_and_status_plan(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pkg = Path(td) / 'sample-mod'
            pkg.mkdir()
            (pkg / 'mod.ini').write_text(
                '[Mod]\nid=sample_mod\nname=Sample Mod\ntype=character\nscript_version=3\n\n'
                '[Mesh_PartBody]\ntype=mesh\npath=meshes/body.effres\n\n'
                '[PartBody]\nmesh=Mesh_PartBody\n',
                encoding='utf-8',
            )
            res = run_workshop_ai_turn(
                pkg,
                '检查本地 AI 权重模型状态，并为当前选中部件添加霓虹流光特效。',
                current_spec={},
                selected_part='PartBody',
                auto_apply=False,
                prefer_llm=False,
                data_root=Path(td),
            )
            self.assertEqual(res['modeUsed'], 'local_planner')
            tool_names = [t['tool'] for t in res['toolTrace']]
            self.assertIn('deps_ai_rigging_status', tool_names)
            self.assertIn('workshop_apply_preset', tool_names)
            self.assertIsNotNone(res['specPatch'])
            self.assertTrue(res['reply'])

            # Unrecognized chat/noise like "1" must NEVER blindly trigger auto-rigging in local mode
            noise = run_workshop_ai_turn(
                pkg,
                '1',
                current_spec={},
                selected_part='PartBody',
                auto_apply=False,
                prefer_llm=False,
                data_root=Path(td),
            )
            self.assertEqual(noise['toolTrace'], [])
            self.assertIsNone(noise['autorigSolution'])
            self.assertIn('极速本地', noise['reply'])

            # Material/interact/effect one-click presets route cleanly to real WorkshopSpec patches
            glossy = run_workshop_ai_turn(
                pkg,
                '为当前选中部件套用油亮丝袜/漆皮高光材质，提升光滑度与反射质感。',
                current_spec={},
                selected_part='PartBody',
                auto_apply=False,
                prefer_llm=False,
                data_root=Path(td),
            )
            self.assertIn('materialOverrides', glossy['specPatch'])
            self.assertEqual(
                glossy['specPatch']['materialOverrides'][0]['staticEdits']['float._Smoothness'],
                '0.880',
            )

            look = run_workshop_ai_turn(
                pkg,
                '为角色头部添加视线跟随鼠标（LookAt）实时跟随效果。',
                current_spec={},
                selected_part='PartBody',
                auto_apply=False,
                prefer_llm=False,
                data_root=Path(td),
            )
            self.assertIn('lookAts', look['specPatch'])

    def test_vision_capability_detection_and_modalities(self) -> None:
        self.assertTrue(_infer_model_vision('deepseek-v4.1-flash', {'modalities': {'input': ['text', 'image']}}))
        self.assertTrue(_infer_model_vision('group/cheap-first', {'modalities': {'input': ['text', 'image', 'video']}}))
        self.assertFalse(_infer_model_vision('deepseek-chat', {'modalities': {'input': ['text']}}))
        self.assertTrue(_infer_model_vision('gpt-4o-mini'))
        self.assertTrue(_infer_model_vision('qwen2.5-vl-72b'))
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cache_dir = root / 'work' / 'cache' / 'ai'
            cache_dir.mkdir(parents=True, exist_ok=True)
            (cache_dir / 'models_magpie.json').write_text(
                json.dumps({
                    'models': [
                        {'id': 'group/cheap-first', 'vision': True},
                        {'id': 'text-only-model', 'vision': False},
                    ]
                }),
                encoding='utf-8',
            )
            self.assertTrue(resolve_model_supports_vision('magpie', 'group/cheap-first', data_root=root))
            self.assertFalse(resolve_model_supports_vision('magpie', 'text-only-model', data_root=root))

    def test_long_skirt_dense_bodice_hem_reach_and_synthesized_calves(self) -> None:
        # 85% dense bodice vertices in [0.95, 1.35], 15% skirt vertices down to 0.25
        rng = np.random.default_rng(42)
        n_bodice = 850
        n_skirt = 150
        th_b = rng.uniform(0.0, 2.0 * math.pi, n_bodice)
        z_b = rng.uniform(0.95, 1.35, n_bodice)
        bodice = np.column_stack([0.16 * np.cos(th_b), 0.14 * np.sin(th_b), z_b])
        th_s = rng.uniform(0.0, 2.0 * math.pi, n_skirt)
        z_s = rng.uniform(0.25, 0.94, n_skirt)
        r_s = 0.18 + 0.16 * ((0.95 - z_s) / 0.70)
        skirt = np.column_stack([r_s * np.cos(th_s), r_s * np.sin(th_s), z_s])
        pts = np.vstack([bodice, skirt])
        mask = np.ones(len(pts), dtype=bool)
        rig = generate_cloth_chains(
            pts,
            mask,
            mask,
            np.array([0.0, 0.0, 0.70]),
            'Root/Bip001/Bip001_Pelvis',
            up_axis=2,
            garment_type='long_skirt',
            chain_count=12,
            segments=5,
            waist_height=0.95,
            free_height=0.82,
        )
        min_tip_z = min(b.tail[2] for b in rig.bones)
        self.assertLess(min_tip_z, 0.35, msg=f'Long dress chains stopped too high: {min_tip_z}')
        self.assertEqual(len(rig.bones), 60)

        # Calf synthesis when calfL/R are missing from bone_positions but thigh + foot exist
        bone_pos = {
            'Root/Bip001/Bip001_Pelvis': np.array([0.0, 0.0, 0.96]),
            'Root/Bip001/Bip001_Pelvis/Bip001_L_Thigh': np.array([0.09, 0.0, 0.88]),
            'Root/Bip001/Bip001_Pelvis/Bip001_R_Thigh': np.array([-0.09, 0.0, 0.88]),
            'Root/Bip001/Bip001_Pelvis/Bip001_L_Thigh/Bip001_L_Calf/Bip001_L_Foot': np.array([0.09, 0.0, 0.08]),
            'Root/Bip001/Bip001_Pelvis/Bip001_R_Thigh/Bip001_R_Calf/Bip001_R_Foot': np.array([-0.09, 0.0, 0.08]),
        }
        landmarks = {
            'pelvis': 'Root/Bip001/Bip001_Pelvis',
            'thighL': 'Root/Bip001/Bip001_Pelvis/Bip001_L_Thigh',
            'thighR': 'Root/Bip001/Bip001_Pelvis/Bip001_R_Thigh',
            'footL': 'Root/Bip001/Bip001_Pelvis/Bip001_L_Thigh/Bip001_L_Calf/Bip001_L_Foot',
            'footR': 'Root/Bip001/Bip001_Pelvis/Bip001_R_Thigh/Bip001_R_Calf/Bip001_R_Foot',
        }
        cols = fit_body_colliders(bone_pos, landmarks, up_axis=2, include_pelvis=True, include_calves=True)
        col_ids = {c.id for c in cols}
        self.assertEqual(col_ids, {'EFF_AutoCol_Pelvis', 'EFF_AutoCol_ThighL', 'EFF_AutoCol_ThighR', 'EFF_AutoCol_CalfL', 'EFF_AutoCol_CalfR'})

    def test_bilateral_wide_sleeve_chains_and_colliders(self) -> None:
        # Build symmetric left/right hanging wide sleeves along X = ±[0.20..0.52], Z dropping [1.22..0.65]
        pts_list = []
        for sign in (1.0, -1.0):
            for ui in range(8):
                u = ui / 7.0
                x = sign * (0.20 + 0.32 * u)
                for di in range(10):
                    d = di / 9.0
                    z = 1.24 - 0.52 * d
                    for y in (-0.06, 0.06):
                        pts_list.append([x, y, z])
        pts = np.asarray(pts_list, dtype=np.float64)
        mask = np.ones(len(pts), dtype=bool)
        landmarks = {
            'pelvis': 'Root/Bip001/Bip001_Pelvis',
            'spine': 'Root/Bip001/Bip001_Pelvis/Bip001_Spine',
            'upperArmL': 'Root/Bip001/Bip001_L_UpperArm',
            'forearmL': 'Root/Bip001/Bip001_L_UpperArm/Bip001_L_Forearm',
            'upperArmR': 'Root/Bip001/Bip001_R_UpperArm',
            'forearmR': 'Root/Bip001/Bip001_R_UpperArm/Bip001_R_Forearm',
        }
        bone_pos = {
            landmarks['pelvis']: np.array([0.0, 0.0, 0.96]),
            landmarks['spine']: np.array([0.0, 0.0, 1.18]),
            landmarks['upperArmL']: np.array([0.18, 0.0, 1.28]),
            landmarks['forearmL']: np.array([0.44, 0.0, 1.22]),
            landmarks['upperArmR']: np.array([-0.18, 0.0, 1.28]),
            landmarks['forearmR']: np.array([-0.44, 0.0, 1.22]),
        }
        rig, drop_alpha, active_sides = generate_sleeve_chains(
            pts,
            mask,
            mask,
            bone_pos,
            landmarks,
            up_axis=2,
            chain_count=8,
            segments=3,
        )
        self.assertEqual(active_sides, ('L', 'R'))
        self.assertEqual(rig.connection_mode, 'chain')
        self.assertEqual(len(rig.bones), 24)
        self.assertTrue(any('Sleeve_L' in b.name for b in rig.bones))
        self.assertTrue(any('Sleeve_R' in b.name for b in rig.bones))
        self.assertTrue(any(b.parent_path in (landmarks['upperArmL'], landmarks['forearmL']) for b in rig.bones if b.role == 'FIXED'))
        self.assertTrue(any(b.parent_path in (landmarks['upperArmR'], landmarks['forearmR']) for b in rig.bones if b.role == 'FIXED'))
        self.assertEqual(drop_alpha.shape, (len(pts),))
        self.assertGreater(float(np.max(drop_alpha)), 0.9)
        self.assertLess(float(np.min(drop_alpha)), 0.1)

        scols = fit_sleeve_colliders(bone_pos, landmarks, up_axis=2, margin=0.008)
        self.assertGreaterEqual(len(scols), 4)
        self.assertIn('EFF_AutoCol_Torso', {c.id for c in scols})

    def test_exporter_ini_section_removal_and_safe_hardlink_replace(self) -> None:
        raw = '[Mod]\nid=test\n\n[ResourcePhysicsAutoCloth]\ntype=physics\npath=a.effres\n\n[KeySwitch1]\nkey=F1\n'
        cleaned = _remove_ini_sections(raw, {'ResourcePhysicsAutoCloth'})
        self.assertIn('[Mod]', cleaned)
        self.assertIn('[KeySwitch1]', cleaned)
        self.assertNotIn('[ResourcePhysicsAutoCloth]', cleaned)

        with tempfile.TemporaryDirectory() as td:
            src_pkg = Path(td) / 'src_pkg'
            dst_pkg = Path(td) / 'dst_pkg'
            (src_pkg / 'meshes').mkdir(parents=True)
            orig_file = src_pkg / 'meshes' / 'part.effres'
            orig_file.write_bytes(b'ORIGINAL_BYTES')
            _copy_package_lightweight(src_pkg, dst_pkg)

            fresh = Path(td) / 'fresh.effres'
            fresh.write_bytes(b'UPDATED_BYTES')
            _safe_replace_file(fresh, dst_pkg / 'meshes' / 'part.effres')
            # Source package must stay untouched even though lightweight copy used hardlinks
            self.assertEqual(orig_file.read_bytes(), b'ORIGINAL_BYTES')
            self.assertEqual((dst_pkg / 'meshes' / 'part.effres').read_bytes(), b'UPDATED_BYTES')

    def test_outfit_trim_guards_exclude_sleeves_pants_and_arm_bones(self) -> None:
        self.assertTrue(_ARM_BONE_RE.search('Bip001_L_Forearm'))
        self.assertTrue(_ARM_BONE_RE.search('Bip001_R_UpperArm'))
        self.assertFalse(_ARM_BONE_RE.search('clothes_skirt_L_a_01_jnt'))
        for forbidden in (
            'PartC15_Component15__draw_c15_xiuzi_001',
            'PartC3_Component3__draw_c3_kuzi',
            'PartC7_CommandList_Draw_Waist_Skin',
            'PartC3_Component3__draw_c3_siwa',
        ):
            self.assertTrue(_NON_SKIRT_TRIM_RE.search(forbidden), msg=f'Should block {forbidden}')
        self.assertIsNone(_NON_SKIRT_TRIM_RE.search('PartC1_tassel_ribbon_01'))

    def test_native_cloth_rig_guard_and_arm_polyline_drop(self) -> None:
        st_nat, need_nat, warn_nat = _classify_rig_status('long_skirt', leg_w=0.0, arm_w=0.0, cloth_w=0.82)
        self.assertEqual(st_nat, 'native_cloth_rigged')
        self.assertFalse(need_nat)
        self.assertTrue(bool(warn_nat))

        st_limb, need_limb, warn_limb = _classify_rig_status('short_skirt', leg_w=0.45, arm_w=0.0, cloth_w=0.0)
        self.assertEqual(st_limb, 'limb_bound')
        self.assertTrue(need_limb)
        self.assertEqual(warn_limb, '')

        st_fit, need_fit, _ = _classify_rig_status('fitted_sleeve', leg_w=0.0, arm_w=0.92, cloth_w=0.0)
        self.assertEqual(st_fit, 'fitted_sleeve')
        self.assertFalse(need_fit)

        # Diagonal A-pose arm: upperArm(0.16, 1.32) -> forearm(0.32, 1.16) -> hand(0.48, 0.98)
        bone_pos = {
            'uaL': np.array([0.16, 0.0, 1.32]),
            'faL': np.array([0.32, 0.0, 1.16]),
            'haL': np.array([0.48, 0.0, 0.98]),
        }
        lm = {'upperArmL': 'uaL', 'forearmL': 'faL', 'handL': 'haL'}
        # Tight opera glove hugging the diagonal arm line -> drop < 0.06m
        xs = np.linspace(0.18, 0.48, 40)
        arm_zs = np.interp(xs, [0.16, 0.32, 0.48], [1.32, 1.16, 0.98])
        glove_pts = np.column_stack([xs, np.zeros_like(xs), arm_zs - 0.03])
        self.assertLess(_compute_drop_below_arm(glove_pts, bone_pos, lm, 2, 0, 0.0, 1.35), 0.06)

        # Real hanging wide Hanfu sleeve dropping 0.45m below the forearm -> drop >= 0.35m
        sleeve_pts = np.column_stack([xs, np.zeros_like(xs), arm_zs - 0.45])
        self.assertGreater(_compute_drop_below_arm(sleeve_pts, bone_pos, lm, 2, 0, 0.0, 1.35), 0.35)

    def test_blackwell_cuda128_detection_and_unirig_catalog(self) -> None:
        from studio.deps.ai_rigging_catalog import PYTORCH_WHEEL_INDEXES, get_model_spec

        self.assertIn('cuda128', PYTORCH_WHEEL_INDEXES)
        spec = get_model_spec('unirig-skin-v1')
        self.assertIsNotNone(spec)
        assert spec is not None
        self.assertEqual(spec['files'][0]['filename'], 'skin.safetensors')
        self.assertGreaterEqual(int(spec['files'][0]['minBytes']), 100_000_000)

        fake_cp = SimpleNamespace(returncode=0, stdout='NVIDIA GeForce RTX 5070, 12227, 621.47, 12.0\n')
        with patch('studio.deps.ai_rigging.shutil.which', return_value='nvidia-smi'), \
             patch('studio.deps.ai_rigging.subprocess.run', return_value=fake_cp):
            hw = detect_hardware_capabilities()
            self.assertEqual(hw['recommendedBackend'], 'cuda128')
            self.assertTrue(hw['hasNvidia'])

    def test_resolve_preferred_skinning_engine_prioritizes_installed_unirig(self) -> None:
        from studio.deps.ai_rigging import resolve_ai_rigging_paths, resolve_preferred_skinning_engine

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # Without runtime/model -> geometry fallback
            p0 = resolve_preferred_skinning_engine(root)
            self.assertEqual(p0['engine'], 'geometry')
            self.assertFalse(p0['ready'])

            # Simulate installed runtime + unirig-skin-v1 -> prioritizes ai_skinning!
            paths = resolve_ai_rigging_paths(root)
            paths['python_exe'].parent.mkdir(parents=True, exist_ok=True)
            paths['python_exe'].write_text('stub', encoding='utf-8')
            paths['runtime_meta'].parent.mkdir(parents=True, exist_ok=True)
            paths['runtime_meta'].write_text(
                json.dumps({'ready': True, 'backend': 'cuda128', 'packages': {'cudaDevice': 'RTX 5070'}}),
                encoding='utf-8',
            )
            mdir = paths['models_dir'] / 'unirig-skin-v1'
            mdir.mkdir(parents=True, exist_ok=True)
            (mdir / 'skin.safetensors').write_bytes(b'WEIGHTS' * 64)

            p1 = resolve_preferred_skinning_engine(root)
            self.assertEqual(p1['engine'], 'ai_skinning')
            self.assertEqual(p1['modelId'], 'unirig-skin-v1')
            self.assertTrue(p1['ready'])
            self.assertEqual(p1['backend'], 'cuda128')


if __name__ == '__main__':
    unittest.main()
