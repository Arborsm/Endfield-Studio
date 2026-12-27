"""Unit tests for uncompressed RGBA8 linear and sRGB DDS encoding."""
from io import BytesIO
import struct
import unittest

import numpy as np
from PIL import Image

from studio.pipeline.efmi.linear_dds import rgba8_unorm_dds


class LinearDdsTests(unittest.TestCase):
    def test_round_trip_noncontiguous_rgba(self):
        pixels = np.arange(48, dtype=np.uint8).reshape(3, 4, 4)[:, ::-1]
        encoded = rgba8_unorm_dds(pixels)
        self.assertEqual(struct.unpack_from('<I', encoded, 128)[0], 28)
        self.assertEqual(struct.unpack_from('<I', encoded, 20)[0], 16)
        with Image.open(BytesIO(encoded)) as image:
            self.assertEqual(image.size, (4, 3))
            np.testing.assert_array_equal(np.asarray(image.convert('RGBA')), pixels)
