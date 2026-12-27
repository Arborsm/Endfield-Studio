"""Regression tests for Cutout UV deduplication, resolution capping, and geometry culling."""
from __future__ import annotations

import struct
import tempfile
import unittest
from pathlib import Path

import numpy as np

from studio.ecosystems.eff.convert_cmd import build_convert_command
from studio.pipeline.blender.export.cutouts import (
    AUTO_CUTOUT_MULTI_VARIANT_MAX_DIM,
    cutout_mask_is_triangle_clean,
    cutout_masks_equivalent_on_mesh,
    partition_pixel_cutout_states,
    resolve_cutout_bake_max_dim,
)
from studio.pipeline.blender.export.textures import (
    _scaled_bc7_dims,
    bake_cutout_diffuse,
    rgba8_unorm_dds,
)


def _quad_tris(u0: float, v0: float, u1: float, v1: float) -> np.ndarray:
    return np.array(
        [
            [[u0, v0], [u1, v0], [u1, v1]],
            [[u0, v0], [u1, v1], [u0, v1]],
        ],
        dtype=np.float32,
    )


class CutoutOptimizationTests(unittest.TestCase):
    def test_uv_equivalent_masks_coalesce_in_pixel_partition(self) -> None:
        # Mesh only occupies the top-left quadrant [0.05, 0.45] x [0.05, 0.45].
        tri_uv = _quad_tris(0.05, 0.05, 0.45, 0.45)

        mask_a = np.full((64, 64), 255, dtype=np.uint8)
        mask_a[8:20, 8:20] = 0  # inside mesh UV

        mask_b = mask_a.copy()
        mask_b[40:60, 40:60] = 0  # differs ONLY outside mesh UV!

        mask_c = mask_a.copy()
        mask_c[20:26, 8:20] = 0  # differs INSIDE mesh UV

        self.assertTrue(cutout_masks_equivalent_on_mesh(tri_uv, mask_a, mask_b))
        self.assertFalse(cutout_masks_equivalent_on_mesh(tri_uv, mask_a, mask_c))

        planes = {'MaskA': mask_a, 'MaskB': mask_b, 'MaskC': mask_c}
        groups = partition_pixel_cutout_states(
            draw_boxes=[{}],
            cutout_refs=[
                ('$sw == 0', 'MaskA'),
                ('$sw == 1', 'MaskB'),
                ('$sw == 2', 'MaskC'),
            ],
            tri_uv=tri_uv,
            resolve_mask_plane=lambda name: planes.get(name),
            switch_domains={'$sw': [0, 1, 2]},
        )
        # MaskA ($sw==0) and MaskB ($sw==1) must coalesce into a single baked variant.
        by_res = {res: boxes for boxes, res in groups}
        self.assertEqual(len(by_res), 2)
        self.assertIn('MaskC', by_res)
        canon = next(k for k in by_res if k != 'MaskC')
        vals = sorted({v for box in by_res[canon] for v in box.get('$sw', ())})
        self.assertEqual(vals, [0, 1])

    def test_triangle_clean_detection_distinguishes_clean_vs_straddling(self) -> None:
        # Two disjoint UV quads: left [0.05, 0.40], right [0.60, 0.95].
        tri_uv = np.concatenate(
            [
                _quad_tris(0.05, 0.10, 0.40, 0.90),
                _quad_tris(0.60, 0.10, 0.95, 0.90),
            ],
            axis=0,
        )
        # Clean mask: masks entire left half (u < 0.5), leaves right half untouched.
        clean_mask = np.full((64, 64), 255, dtype=np.uint8)
        clean_mask[:, :32] = 0
        self.assertTrue(cutout_mask_is_triangle_clean(tri_uv, clean_mask))

        # Straddling mask: cuts right across the middle of the left quad.
        straddle_mask = np.full((64, 64), 255, dtype=np.uint8)
        straddle_mask[:, :14] = 0
        self.assertFalse(cutout_mask_is_triangle_clean(tri_uv, straddle_mask))

    def test_resolve_cutout_bake_max_dim_policy(self) -> None:
        self.assertEqual(resolve_cutout_bake_max_dim(0, 1), 0)
        self.assertEqual(resolve_cutout_bake_max_dim(0, 3), 0)
        self.assertEqual(
            resolve_cutout_bake_max_dim(0, 4), AUTO_CUTOUT_MULTI_VARIANT_MAX_DIM
        )
        self.assertEqual(resolve_cutout_bake_max_dim(-1, 24), 0)
        self.assertEqual(resolve_cutout_bake_max_dim(1024, 1), 1024)

    def test_bake_cutout_diffuse_respects_max_dim_and_bc7_alignment(self) -> None:
        self.assertEqual(_scaled_bc7_dims(6144, 6144, 2048), (2048, 2048))
        self.assertEqual(_scaled_bc7_dims(100, 200, 100), (48, 100))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src_rgba = np.full((64, 64, 4), 200, dtype=np.uint8)
            base_dds = root / 'base.dds'
            base_dds.write_bytes(rgba8_unorm_dds(src_rgba, srgb=True))
            mask = np.full((64, 64), 255, dtype=np.uint8)
            mask[:32, :] = 0

            full_out = bake_cutout_diffuse(
                base_dds, mask, root / 'cache', compress_bc7=False, max_dim=0
            )
            cap_out = bake_cutout_diffuse(
                base_dds, mask, root / 'cache', compress_bc7=False, max_dim=32
            )
            self.assertNotEqual(full_out.name, cap_out.name)
            h_full, w_full = struct.unpack_from('<II', full_out.read_bytes(), 12)
            h_cap, w_cap = struct.unpack_from('<II', cap_out.read_bytes(), 12)
            self.assertEqual((h_full, w_full), (64, 64))
            self.assertEqual((h_cap, w_cap), (32, 32))

    def test_convert_cmd_wires_cutout_mode_and_max_dim(self) -> None:
        from types import SimpleNamespace

        ctx = SimpleNamespace(
            resource_root=Path('.'),
            data_root=Path('.'),
            settings=lambda: {},
        )
        cmd_default = build_convert_command(
            ctx, {'modDir': '/tmp/m', 'cutoutMode': 'auto', 'cutoutMaxDim': 0}
        )
        self.assertNotIn('--cutout-mode', cmd_default)
        self.assertNotIn('--cutout-max-dim', cmd_default)

        cmd_custom = build_convert_command(
            ctx,
            {'modDir': '/tmp/m', 'cutoutMode': 'geometry', 'cutoutMaxDim': 2048},
        )
        self.assertIn('--cutout-mode', cmd_custom)
        self.assertEqual(cmd_custom[cmd_custom.index('--cutout-mode') + 1], 'geometry')
        self.assertIn('--cutout-max-dim', cmd_custom)
        self.assertEqual(cmd_custom[cmd_custom.index('--cutout-max-dim') + 1], '2048')


if __name__ == '__main__':
    unittest.main()
