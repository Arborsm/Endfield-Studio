"""Blender-free unit tests for Auto-Rig capsule collider bone-local transforms."""
from __future__ import annotations

import math
import unittest

import numpy as np

from studio.pipeline.blender.autorig_apply import compute_capsule_collider_basis

# Exact basis from EFF_Blender.eiem_blender_addon.unity_transform_matrix_to_blender_basis()
_UNITY_TO_BLENDER = np.array(
    [
        [-1.0, 0.0, 0.0, 0.0],
        [0.0, 0.0, -1.0, 0.0],
        [0.0, 1.0, 0.0, 0.0],
        [0.0, 0.0, 0.0, 1.0],
    ],
    dtype=np.float64,
)


def _rot_x(deg: float) -> np.ndarray:
    rad = math.radians(deg)
    c, s = math.cos(rad), math.sin(rad)
    m = np.eye(4, dtype=np.float64)
    m[1, 1], m[1, 2] = c, -s
    m[2, 1], m[2, 2] = s, c
    return m


def _capsule_cap_distances(span: float, ra: float, rb: float) -> tuple[float, float]:
    length = span + ra + rb
    return max(length / 2.0 - ra, 0.0), max(length / 2.0 - rb, 0.0)


class AutoRigCapsuleColliderTransformTests(unittest.TestCase):
    def test_elevated_rotated_bone_places_caps_at_exact_endpoints(self) -> None:
        bone_world = _rot_x(30.0)
        bone_world[:3, 3] = np.array([0.09, -0.02, 0.85], dtype=np.float64)
        pa = np.array([0.09, 0.01, 0.84], dtype=np.float64)
        pb = np.array([0.11, -0.04, 0.48], dtype=np.float64)
        ra, rb = 0.072, 0.056

        basis, span, eff_ra, eff_rb = compute_capsule_collider_basis(bone_world, pa, pb, ra, rb)
        self.assertAlmostEqual(eff_ra, ra, places=9)
        self.assertAlmostEqual(eff_rb, rb, places=9)
        self.assertAlmostEqual(span, float(np.linalg.norm(pa - pb)), places=9)

        placed = bone_world @ basis
        rot = placed[:3, :3]
        np.testing.assert_allclose(rot.T @ rot, np.eye(3), atol=1e-9)
        self.assertAlmostEqual(float(np.linalg.det(rot)), 1.0, places=9)

        start_d, end_d = _capsule_cap_distances(span, eff_ra, eff_rb)
        start_pt = (placed @ np.array([0.0, 0.0, start_d, 1.0]))[:3]
        end_pt = (placed @ np.array([0.0, 0.0, -end_d, 1.0]))[:3]
        np.testing.assert_allclose(start_pt, pa, atol=1e-6)
        np.testing.assert_allclose(end_pt, pb, atol=1e-6)

    def test_unity_export_roundtrip_aligns_y_axis_without_offset_or_tilt(self) -> None:
        b_inv = np.linalg.inv(_UNITY_TO_BLENDER)
        bone_world_bl = _rot_x(-22.5)
        bone_world_bl[:3, 3] = np.array([-0.085, 0.03, 0.91], dtype=np.float64)
        bone_world_u = b_inv @ bone_world_bl @ _UNITY_TO_BLENDER

        pa_bl = np.array([-0.09, 0.02, 0.89], dtype=np.float64)
        pb_bl = np.array([-0.10, 0.05, 0.52], dtype=np.float64)
        ra, rb = 0.078, 0.056

        basis_bl, span, eff_ra, eff_rb = compute_capsule_collider_basis(
            bone_world_bl, pa_bl, pb_bl, ra, rb
        )
        # Matches EFF_Blender.eiem_physics_authoring.author_document()
        local_u = b_inv @ basis_bl @ _UNITY_TO_BLENDER
        collider_world_u = bone_world_u @ local_u

        start_d, end_d = _capsule_cap_distances(span, eff_ra, eff_rb)
        start_u = (collider_world_u @ np.array([0.0, start_d, 0.0, 1.0]))[:3]
        end_u = (collider_world_u @ np.array([0.0, -end_d, 0.0, 1.0]))[:3]
        pa_u = (b_inv @ np.append(pa_bl, 1.0))[:3]
        pb_u = (b_inv @ np.append(pb_bl, 1.0))[:3]
        np.testing.assert_allclose(start_u, pa_u, atol=1e-6)
        np.testing.assert_allclose(end_u, pb_u, atol=1e-6)

    def test_short_span_clamps_end_radius_and_x_axis_stays_orthonormal(self) -> None:
        bone_world = np.eye(4, dtype=np.float64)
        pa = np.array([0.20, 0.0, 0.95], dtype=np.float64)
        pb = np.array([0.19, 0.0, 0.95], dtype=np.float64)
        basis, span, eff_ra, eff_rb = compute_capsule_collider_basis(
            bone_world, pa, pb, 0.08, 0.05
        )
        self.assertAlmostEqual(eff_ra, 0.08, places=9)
        self.assertAlmostEqual(eff_rb, 0.08, places=9)
        rot = basis[:3, :3]
        np.testing.assert_allclose(rot.T @ rot, np.eye(3), atol=1e-9)
        self.assertAlmostEqual(float(np.linalg.det(rot)), 1.0, places=9)
        np.testing.assert_allclose(rot[:, 2], np.array([1.0, 0.0, 0.0]), atol=1e-9)
        np.testing.assert_allclose(basis[:3, 3], 0.5 * (pa + pb), atol=1e-9)
        self.assertAlmostEqual(span, 0.01, places=9)


if __name__ == '__main__':
    unittest.main()
