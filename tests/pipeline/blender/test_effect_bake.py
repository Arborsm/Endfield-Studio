"""Unit tests for pure-NumPy offline baking, shell/hull geometry, and cutout helpers."""
from __future__ import annotations

import unittest

import numpy as np

from studio.pipeline.blender.export.cutouts import (
    gradient_cutout_diagnostic,
    should_block_cutout_for_gradient,
    threshold_to_uint8_cutoff,
)
from studio.pipeline.blender.export.effect_bake import (
    apply_static_vertex_displacement,
    bake_diffuse_with_mask,
    blend_normals_rnm,
    build_inverted_hull_mesh_data,
    build_shell_mesh_data,
)
from studio.pipeline.efmi.shader_probe import analyze_mask_histogram


class NormalBlendRnmTests(unittest.TestCase):
    def test_flat_detail_preserves_base_and_alpha(self):
        base = np.zeros((4, 4, 4), dtype=np.uint8)
        # Use a unit-length tangent-space normal: (0.28, 0.0, 0.96) -> norm = 1.0.
        base[..., 0] = int(round((0.28 * 0.5 + 0.5) * 255.0))
        base[..., 1] = 128
        base[..., 2] = int(round((0.96 * 0.5 + 0.5) * 255.0))
        base[..., 3] = 77
        flat_detail = np.zeros((4, 4, 4), dtype=np.uint8)
        flat_detail[..., 0] = 128
        flat_detail[..., 1] = 128
        flat_detail[..., 2] = 255
        flat_detail[..., 3] = 255

        out = blend_normals_rnm(base, flat_detail, strength=1.0)
        self.assertEqual(out.dtype, np.uint8)
        self.assertTrue(np.all(out[..., 3] == 77))
        self.assertTrue(np.allclose(out[..., :3].astype(np.float32), base[..., :3].astype(np.float32), atol=3.0))

    def test_angled_detail_rotates_base_and_strength_zero_is_identity(self):
        base = np.zeros((2, 2, 4), dtype=np.uint8)
        base[..., 0] = 128
        base[..., 1] = 128
        base[..., 2] = 255
        base[..., 3] = 200
        detail = np.zeros((2, 2, 4), dtype=np.uint8)
        detail[..., 0] = 220
        detail[..., 1] = 128
        detail[..., 2] = 200
        detail[..., 3] = 255

        rotated = blend_normals_rnm(base, detail, strength=1.0)
        self.assertGreater(int(rotated[0, 0, 0]), 180)
        self.assertEqual(int(rotated[0, 0, 3]), 200)

        ident = blend_normals_rnm(base, detail, strength=0.0)
        self.assertTrue(np.array_equal(ident, base))

    def test_mask_attenuates_detail_blend(self):
        base = np.full((2, 2, 4), [128, 128, 255, 255], dtype=np.uint8)
        detail = np.full((2, 2, 4), [220, 128, 200, 255], dtype=np.uint8)
        mask = np.array([[0.0, 1.0], [0.0, 1.0]], dtype=np.float32)

        out = blend_normals_rnm(base, detail, strength=1.0, mask=mask)
        self.assertEqual(int(out[0, 0, 0]), 128)
        self.assertGreater(int(out[0, 1, 0]), 180)


class BakeDiffuseWithMaskTests(unittest.TestCase):
    def test_clamp_threshold_0995_maps_above_to_255_and_keeps_intermediates(self):
        base = np.full((10, 10, 4), [200, 150, 100, 255], dtype=np.uint8)
        mask = np.zeros((10, 10), dtype=np.float32)
        flat = mask.ravel()
        flat[:9] = 0.50     # 9% intermediate values
        flat[9:50] = 0.996  # >= 0.995 -> clamped to 1.0 -> 255
        flat[50:] = 0.0

        out = bake_diffuse_with_mask(base, mask, clamp_threshold=0.995)
        alpha = out[..., 3].ravel()
        self.assertTrue(np.all(alpha[:9] == 128))
        self.assertTrue(np.all(alpha[9:50] == 255))
        self.assertTrue(np.all(alpha[50:] == 0))

    def test_resize_mismatch_and_hsv_adjust(self):
        base = np.full((8, 8, 4), [255, 0, 0, 255], dtype=np.uint8)
        small_mask = np.full((2, 2), 0.5, dtype=np.float32)
        out = bake_diffuse_with_mask(
            base,
            small_mask,
            hsv_adjust=(120.0, 1.0, 0.5),
        )
        self.assertEqual(out.shape, (8, 8, 4))
        # Red shifted +120 deg -> green; value 0.5 -> ~128.
        self.assertLess(int(out[0, 0, 0]), 5)
        self.assertAlmostEqual(int(out[0, 0, 1]), 128, delta=2)
        self.assertAlmostEqual(int(out[0, 0, 3]), 128, delta=2)


class StaticDisplacementAndMeshShellTests(unittest.TestCase):
    def test_apply_static_vertex_displacement_shifts_and_recomputes_normals(self):
        positions = np.array([
            [0.0, 0.0, 0.0],
            [1.0, 0.0, 0.0],
            [0.0, 1.0, 0.0],
        ], dtype=np.float32)
        triangles = np.array([[0, 1, 2]], dtype=np.int32)
        deltas = np.array([
            [0.0, 0.0, 0.0],
            [0.0, 0.0, 0.0],
            [0.0, 0.0, 1.0],
        ], dtype=np.float32)

        new_pos, new_nrm = apply_static_vertex_displacement(positions, triangles, deltas)
        self.assertTrue(np.allclose(new_pos, positions + deltas))
        lengths = np.linalg.norm(new_nrm, axis=-1)
        self.assertTrue(np.allclose(lengths, 1.0, atol=1e-5))
        # Tilted plane has positive Y and positive Z normal components.
        self.assertLess(float(new_nrm[0, 1]), 0.0)
        self.assertGreater(float(new_nrm[0, 2]), 0.0)

    def test_build_shell_mesh_data_preserves_winding(self):
        positions = np.array([
            [0.0, 0.0, 0.0],
            [1.0, 0.0, 0.0],
            [0.0, 1.0, 0.0],
        ], dtype=np.float32)
        normals = np.array([
            [0.0, 0.0, 2.0],
            [0.0, 0.0, 1.0],
            [0.0, 0.0, 1.0],
        ], dtype=np.float32)
        triangles = np.array([[0, 1, 2]], dtype=np.int32)

        shell_pos, shell_tri = build_shell_mesh_data(positions, normals, triangles, offset=0.01)
        self.assertTrue(np.allclose(shell_pos[:, 2], 0.01, atol=1e-5))
        self.assertTrue(np.array_equal(shell_tri, triangles))

    def test_build_inverted_hull_averages_coincident_normals_and_flips_winding(self):
        # Vertices 0 and 3 are coincident with perpendicular split normals.
        positions = np.array([
            [0.0, 0.0, 0.0],
            [1.0, 0.0, 0.0],
            [0.0, 1.0, 0.0],
            [0.0, 0.0, 0.0],
        ], dtype=np.float32)
        normals = np.array([
            [1.0, 0.0, 0.0],
            [0.0, 1.0, 0.0],
            [0.0, 0.0, 1.0],
            [0.0, 1.0, 0.0],
        ], dtype=np.float32)
        triangles = np.array([[0, 1, 2]], dtype=np.int32)

        hull_pos, hull_tri = build_inverted_hull_mesh_data(positions, normals, triangles, thickness=0.1)
        # Coincident vertices move to the exact same position (no seam crack).
        self.assertTrue(np.allclose(hull_pos[0], hull_pos[3], atol=1e-6))
        expected_dir = np.array([1.0, 1.0, 0.0], dtype=np.float32)
        expected_dir /= np.linalg.norm(expected_dir)
        self.assertTrue(np.allclose(hull_pos[0], expected_dir * 0.1, atol=1e-5))
        self.assertTrue(np.array_equal(hull_tri, np.array([[0, 2, 1]], dtype=np.int32)))


class CutoutHelperTests(unittest.TestCase):
    def test_threshold_to_uint8_cutoff(self):
        self.assertEqual(threshold_to_uint8_cutoff(0.995), 254)
        self.assertEqual(threshold_to_uint8_cutoff(0.5), 128)
        self.assertEqual(threshold_to_uint8_cutoff(None), 128)

    def test_should_block_cutout_for_gradient(self):
        grad_mask = np.zeros((100, 100), dtype=np.uint8)
        grad_mask.ravel()[:900] = 128   # 9% intermediate gradient pixels
        grad_mask.ravel()[900:5000] = 255
        blocked, ratio = should_block_cutout_for_gradient(grad_mask)
        self.assertTrue(blocked)
        self.assertAlmostEqual(ratio, 0.09, places=3)

        binary_mask = np.zeros((100, 100), dtype=np.uint8)
        binary_mask[:, 50:] = 255
        blocked_bin, ratio_bin = should_block_cutout_for_gradient(binary_mask)
        self.assertFalse(blocked_bin)
        self.assertEqual(ratio_bin, 0.0)

    def test_same_intermediate_share_fringe_vs_translucent_patch(self):
        # Same histogram, but only the fringe is adjacent to binary texels.
        plane = np.zeros((90, 90), dtype=np.uint8)
        plane[:, 45:] = 254
        plane[:, 44] = 128
        blocked, ratio = should_block_cutout_for_gradient(plane)
        self.assertFalse(blocked)
        self.assertAlmostEqual(ratio, 1 / 90)
        plane[:, 44] = 0
        plane[10:19, 20:30] = 128
        blocked, patch_ratio = should_block_cutout_for_gradient(plane)
        self.assertTrue(blocked)
        self.assertEqual(patch_ratio, ratio)
        self.assertAlmostEqual(analyze_mask_histogram(plane).interior_ratio, 56 / 90)

    def test_dense_partial_pattern_and_one_sided_stripe_stay_blocked(self):
        mask = np.full((80, 80), 255, dtype=np.uint8)
        mask[:, 5] = 100
        self.assertTrue(should_block_cutout_for_gradient(mask)[0])
        mask[:, 0] = 0
        mask[:, 1::3] = 100
        self.assertTrue(should_block_cutout_for_gradient(mask)[0])

    def test_uv_fringe_uses_texture_neighbours_and_counts_each_texel_once(self):
        mask = np.full((8, 128, 4), 255, dtype=np.uint8)
        mask[3, :45, 3] = 3
        mask[3, 45, 3] = 120
        mask[5:, :, 3] = 100  # uncovered gradient elsewhere on the atlas
        # 90 unique point samples plus repeated faces on the fringe. Only
        # unsampled texels above and below the fringe are opaque in its column.
        centres = np.column_stack(((np.arange(90) + 0.5) / 128, np.full(90, 3.5 / 8)))
        centres = np.vstack((centres, np.repeat(centres[45:46], 500, axis=0)))
        triangles = np.repeat(centres[:, None], 3, axis=1)
        hist = analyze_mask_histogram(mask, triangles)
        self.assertEqual(hist.total_pixels, 90)
        self.assertAlmostEqual(hist.intermediate_ratio, 1 / 90)
        self.assertAlmostEqual(hist.transparent_ratio, 0.5)
        self.assertEqual(hist.interior_ratio, 0.0)
        self.assertTrue(hist.is_edge_antialiased)
        self.assertFalse(should_block_cutout_for_gradient(mask[..., 3], triangles)[0])
        mask[2:5, 44:47, 3] = 120
        self.assertTrue(should_block_cutout_for_gradient(mask[..., 3], triangles)[0])

    def test_gradient_diagnostic_preserves_prior_opacity_bake(self):
        diag = gradient_cutout_diagnostic('Draw', 'ResourceMask', 0.47)
        self.assertEqual(diag['tier'], 'unsupported')
        self.assertIn('ResourceMask', diag['effect_summary'])
        self.assertIn('47.00%', diag['why_not_exact'])
        self.assertIn('layer compositing', diag['what_is_lost'])
        self.assertIn('any baked opacity', diag['applied_fallback'])
        self.assertIn('no additional alpha test', diag['applied_fallback'])


if __name__ == '__main__':
    unittest.main()
