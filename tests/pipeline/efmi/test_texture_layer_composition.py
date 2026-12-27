"""Unit tests for multi-layer untinted RGBA diffuse composition."""
import unittest

import numpy as np

from studio.pipeline.efmi.texture_pixels import compose_untinted_rgba


class UntintedLayersTests(unittest.TestCase):
    def test_uv_overlay_scales_opacity_and_keeps_base_alpha(self):
        base = np.array([[[0, 0, 0, 42]]], dtype=np.uint8)
        layer = np.array([[[255, 0, 0, 128]]], dtype=np.uint8)
        result = compose_untinted_rgba(base, [layer], preserve_base_alpha=True, opacity=0.5)
        np.testing.assert_array_equal(result, [[[64, 0, 0, 42]]])

    def test_srgb_sampling_decodes_only_rgb_before_blending_to_unorm(self):
        base = np.array([[[128, 10, 255, 64]]], dtype=np.uint8)
        front = np.array([[[255, 255, 0, 128]]], dtype=np.uint8)
        np.testing.assert_array_equal(compose_untinted_rgba(base, [], srgb_inputs=True),
                                      [[[55, 1, 255, 64]]])
        np.testing.assert_array_equal(compose_untinted_rgba(base, [front], srgb_inputs=True),
                                      [[[155, 128, 127, 160]]])

    def test_source_order_and_alpha_accumulation(self):
        base = np.array([[[0, 0, 0, 0]]], dtype=np.uint8)
        red = np.array([[[255, 0, 0, 128]]], dtype=np.uint8)
        blue = np.array([[[0, 0, 255, 128]]], dtype=np.uint8)
        np.testing.assert_array_equal(compose_untinted_rgba(base, [red, None, blue]),
                                      [[[64, 0, 128, 192]]])
        np.testing.assert_array_equal(compose_untinted_rgba(base, []), base)
        np.testing.assert_array_equal(base, [[[0, 0, 0, 0]]])

    def test_incompatible_layer_is_rejected(self):
        base = np.zeros((2, 2, 4), dtype=np.uint8)
        with self.assertRaises(ValueError):
            compose_untinted_rgba(base, [base[:1]])
