"""Serialize a single linear RGBA8 compute output as a DX10 DDS texture."""
import struct

import numpy as np


def rgba8_unorm_dds(pixels, *, srgb=False):
    return b''.join(rgba8_dds_parts(pixels, srgb=srgb))


def rgba8_dds_parts(pixels, *, srgb=False) -> tuple[bytes, memoryview]:
    """Return the DDS header and a borrowed, row-major view of the pixels."""
    if pixels.dtype != np.uint8 or pixels.ndim != 3 or pixels.shape[2] != 4:
        raise ValueError('expected HxWx4 uint8 pixels')
    height, width = pixels.shape[:2]
    if not width or not height:
        raise ValueError('empty DDS texture')
    # DDSD_CAPS | HEIGHT | WIDTH | PITCH | PIXELFORMAT, one 2D surface.
    header = struct.pack('<7I11I', 124, 0x100F, height, width, width * 4, 0, 0, *([0] * 11))
    pixel_format = struct.pack('<II4s5I', 32, 4, b'DX10', 0, 0, 0, 0, 0)
    caps = struct.pack('<5I', 0x1000, 0, 0, 0, 0)
    dx10 = struct.pack('<5I', 29 if srgb else 28, 3, 0, 1, 0)
    return b'DDS ' + header + pixel_format + caps + dx10, memoryview(np.ascontiguousarray(pixels)).cast('B')
