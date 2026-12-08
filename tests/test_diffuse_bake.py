"""Unit tests for untinted and TTL diffuse texture baking."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

from studio.pipeline.blender.export import textures as export_textures
from studio.pipeline.blender.export.textures import bake_ttl_diffuse, bake_untinted_diffuse
from studio.pipeline.efmi.linear_dds import rgba8_unorm_dds


class DiffuseBakeTests(unittest.TestCase):
    def test_linear_midgray_keeps_its_value_and_reuses_output(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / 'source.dds'
            pixels = np.array([[[128, 64, 32, 255]]], dtype=np.uint8)
            source.write_bytes(rgba8_unorm_dds(pixels))
            cache = root / 'cache'
            result = bake_untinted_diffuse(source, [], cache)
            with Image.open(result) as image:
                np.testing.assert_array_equal(np.asarray(image.convert('RGBA')), pixels)
            self.assertEqual(bake_untinted_diffuse(source, [None], cache), result)
            self.assertEqual(list(cache.iterdir()), [result])

    def test_ttl_diffuse_bakes_straight_alpha_without_pil(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            base = root / 'diffuse.dds'
            mask = root / 'mask.dds'
            base_pixels = np.array([
                [[10, 20, 30, 255], [40, 50, 60, 255]],
                [[70, 80, 90, 255], [100, 110, 120, 255]],
            ], dtype=np.uint8)
            mask_pixels = np.array([
                [[76, 0, 0, 255], [255, 0, 0, 255]],
            ], dtype=np.uint8)
            base.write_bytes(rgba8_unorm_dds(base_pixels, srgb=True))
            mask.write_bytes(rgba8_unorm_dds(mask_pixels, srgb=False))
            cache = root / 'ttl'
            # Simulate Blender's bundled Python where PIL is unavailable.
            with patch.object(export_textures, 'load_rgba', return_value=None):
                out = bake_ttl_diffuse(base, mask, 0, 0.7 / 0.3, cache, compress_bc7=False)
                inv = bake_ttl_diffuse(base, mask, 0, 1.0, cache, invert=True, compress_bc7=False)
                flat = bake_ttl_diffuse(base, None, 0, 0.5, cache, compress_bc7=False)
            decoded = export_textures._read_uncompressed_rgba8_dds(out)
            self.assertIsNotNone(decoded)
            self.assertTrue(export_textures._dds_is_srgb(out))
            np.testing.assert_array_equal(decoded[..., :3], base_pixels[..., :3])
            np.testing.assert_array_equal(decoded[..., 3], np.array([[177, 255], [177, 255]], dtype=np.uint8))

            inv_decoded = export_textures._read_uncompressed_rgba8_dds(inv)
            np.testing.assert_array_equal(inv_decoded[..., 3], np.array([[179, 0], [179, 0]], dtype=np.uint8))

            flat_decoded = export_textures._read_uncompressed_rgba8_dds(flat)
            np.testing.assert_array_equal(flat_decoded[..., 3], np.full((2, 2), 128, dtype=np.uint8))
