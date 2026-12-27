from __future__ import annotations

import json
import math
import struct
import tempfile
import tracemalloc
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from studio.ecosystems.eff.texture_symmetry import compact_dds, inspect_dds


def _dds(path: Path, width: int, height: int, *mips: bytes, fmt: int | bytes = 28,
         dx10_misc: int = 0, dx10_array: int = 1, alpha_mode: int = 0) -> Path:
    header = bytearray(128)
    header[:4] = b'DDS '
    rgba = fmt in (28, 29)
    flags = 0x1007 | (8 if rgba else 0x80000) | (0x20000 if len(mips) > 1 else 0)
    struct.pack_into('<7I', header, 4, 124, flags, height, width,
                     width * 4 if rgba else len(mips[0]), 0, len(mips))
    struct.pack_into('<II4s', header, 76, 32, 4, b'DX10' if isinstance(fmt, int) else fmt)
    struct.pack_into('<I', header, 108, 0x401008 if len(mips) > 1 else 0x1000)
    if isinstance(fmt, int):
        header.extend(struct.pack('<5I', fmt, 3, dx10_misc, dx10_array, alpha_mode))
    path.write_bytes(header + b''.join(mips))
    return path


def _rgba(alphas: list[list[int]]) -> bytes:
    return b''.join(bytes((34, 50, 92, a)) for row in alphas for a in row)


def _bc_scalar(a: int, b: int, indices: list[int]) -> bytes:
    return bytes((a, b)) + sum(i << (3 * p) for p, i in enumerate(indices)).to_bytes(6, 'little')


def _bc7_mode6(indices: list[int]) -> bytes:
    # RGB endpoints equal (0/0), alpha endpoints 0/254, p-bits 0.
    # The anchor texel uses a 3-bit index instead of 4 bits.
    packed = (1 << 6) | (127 << 56) | (indices[0] << 65)
    for p, i in enumerate(indices[1:]):
        packed |= i << (68 + 4 * p)
    return packed.to_bytes(16, 'little')


def _sample(im: Image.Image, u: float, v: float, wrap: str, linear: bool) -> tuple[float, ...]:
    def address(i: int, n: int) -> int:
        if wrap == 'repeat':
            return i % n
        if wrap == 'mirror':
            i %= 2 * n
            return min(i, 2 * n - 1 - i)
        return max(0, min(i, n - 1))

    def texel(x: int, y: int) -> tuple[int, ...]:
        return im.getpixel((address(x, im.width), address(y, im.height)))

    if not linear:
        return texel(math.floor(u * im.width), math.floor(v * im.height))
    x, y = u * im.width - 0.5, v * im.height - 0.5
    a, b = math.floor(x), math.floor(y)
    sx, sy = x - a, y - b
    return tuple((p * (1 - sx) + q * sx) * (1 - sy) + (r * (1 - sx) + s * sx) * sy
                 for p, q, r, s in zip(texel(a, b), texel(a + 1, b), texel(a, b + 1), texel(a + 1, b + 1)))


class TextureSymmetryTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'texture.dds'

    def assert_samples_match(self, before: Image.Image, after: Image.Image) -> None:
        for wrap in ('repeat', 'mirror', 'clamp'):
            for linear in (False, True):
                for u in (-1.3, -0.05, 0, 0.03, 0.125, 0.24, 0.5, 0.99, 1, 1.35):
                    for v in (-0.4, 0, 0.08, 0.125, 0.49, 0.95, 1, 2.7):
                        for a, b in zip(_sample(before, u, v, wrap, linear), _sample(after, u, v, wrap, linear)):
                            self.assertAlmostEqual(a, b)

    def test_alpha_only_reflection_does_not_allow_a_fold(self) -> None:
        data = _rgba([[1, 17, 70, 17, 1], [2, 3, 12, 3, 2], [4, 9, 50, 9, 4]])
        _dds(self.path, 5, 3, data)
        info = inspect_dds(self.path)
        self.assertEqual(info, {
            'mirrorX': True, 'mirrorY': False, 'constant': False,
            'repeatedRows': False, 'repeatedColumns': False,
            'width': 5, 'height': 3, 'targetWidth': 5, 'targetHeight': 3,
            'savedBytes': 0, 'reason': 'mirror-only-no-fold',
        })
        self.assertEqual(compact_dds(self.path, info), 0)
        self.assertEqual(self.path.read_bytes()[148:], data)

    def test_rgba_repeated_rows_and_columns_preserve_point_and_bilinear(self) -> None:
        rows = [[1, 43, 98, 83, 37]] * 7
        for alphas, target in ((rows, (5, 1)), (list(zip(*rows)), (1, 5))):
            with self.subTest(target=target):
                _dds(self.path, len(alphas[0]), len(alphas), _rgba(alphas), fmt=29, alpha_mode=1)
                with Image.open(self.path) as image:
                    original = image.copy()
                info = inspect_dds(self.path)
                self.assertEqual((info['targetWidth'], info['targetHeight']), target)
                self.assertEqual(info['repeatedRows'], target[1] == 1)
                self.assertEqual(info['repeatedColumns'], target[0] == 1)
                size = self.path.stat().st_size
                self.assertEqual(compact_dds(self.path, json.loads(json.dumps(info))), 120)
                self.assertEqual(self.path.stat().st_size, size - 120)
                self.assertEqual(struct.unpack_from('<5I', self.path.read_bytes(), 128), (29, 3, 0, 1, 1))
                with Image.open(self.path) as image:
                    self.assert_samples_match(original, image)

    def test_lower_mip_breaks_reflection_and_repeat(self) -> None:
        _dds(self.path, 8, 4, _rgba([[1, 2, 3, 4, 4, 3, 2, 1]] * 4),
             _rgba([[1, 2, 3, 4], [7, 6, 5, 8]]))
        info = inspect_dds(self.path)
        for key in ('mirrorX', 'mirrorY', 'repeatedRows', 'constant'):
            self.assertFalse(info[key], key)
        self.assertEqual(info['savedBytes'], 0)

    def test_multi_mip_nonconstant_and_mip_varying_colors_are_not_compacted(self) -> None:
        for top, lower in ((_rgba([[4] * 8] * 4), _rgba([[7] * 4] * 2)),
                           (_rgba([list(range(8))] * 4), _rgba([list(range(4))] * 2))):
            _dds(self.path, 8, 4, top, lower)
            info = inspect_dds(self.path)
            self.assertTrue(info['repeatedRows'])
            self.assertFalse(info['constant'])
            self.assertEqual((info['savedBytes'], info['reason']), (0, 'mip-sampling'))

    def test_constant_across_all_mips_copies_one_mip(self) -> None:
        color = _rgba([[131]])
        _dds(self.path, 4, 2, color * 8, color * 2, color)
        self.assertEqual(inspect_dds(self.path, preserve_longest=True)['targetWidth'], 1)
        info = inspect_dds(self.path)
        self.assertTrue(info['constant'])
        self.assertEqual(compact_dds(self.path, info), (8 + 2) * 4)
        raw = self.path.read_bytes()
        self.assertEqual(struct.unpack_from('<6I', raw, 8), (0x100F, 1, 1, 4, 0, 1))
        self.assertEqual(struct.unpack_from('<I', raw, 108)[0], 0x1000)
        self.assertEqual(raw[148:], color)

    def test_bc1_bc2_bc3_and_bc4_decoded_flags(self) -> None:
        bc1 = struct.pack('<HHI', 0, 0, 0b00111100 * 0x01010101)
        color = struct.pack('<HHI', 65535, 0, 0)
        bc2 = bytes.fromhex('e11e') * 4 + color
        bc3 = _bc_scalar(0, 255, [0, 1, 1, 0] * 4) + color
        bc4 = _bc_scalar(0, 255, [0, 1, 1, 0] * 4)
        for fmt, block in ((72, bc1), (75, bc2), (78, bc3), (80, bc4)):
            with self.subTest(fmt=fmt):
                _dds(self.path, 4, 8, block * 2, fmt=fmt)
                info = inspect_dds(self.path)
                self.assertEqual(tuple(info[k] for k in ('mirrorX', 'mirrorY', 'repeatedRows', 'repeatedColumns')),
                                 (True, True, True, False))
                self.assertFalse(info['constant'])
                self.assertEqual(info['savedBytes'], 0 if fmt == 75 else len(block))

    def test_bc5_does_not_round_away_channel_differences(self) -> None:
        # BC5 endpoints 1 and 0, with interpolations 1/7 and 2/7. Both
        # round down to zero if decoded to UNORM8; neither may be ignored.
        green = _bc_scalar(1, 0, [6, 7, 1, 1] * 4)
        red = _bc_scalar(133, 0, [0] * 16)
        _dds(self.path, 4, 4, red + green, fmt=b'BC5U')
        info = inspect_dds(self.path)
        self.assertTrue(info['repeatedRows'])
        self.assertFalse(info['mirrorX'])
        self.assertFalse(info['constant'])
        self.assertFalse(info['repeatedColumns'])

    def test_bc5_rejects_unequal_gpu_palette_operations(self) -> None:
        # These two operations have the same ideal value (1/7 scaled by
        # endpoint range), but GPU interpolation need not round identically.
        green_a = _bc_scalar(7, 0, [7] * 16)
        green_b = _bc_scalar(1, 0, [0] * 16)
        red = _bc_scalar(133, 0, [0] * 16)
        _dds(self.path, 4, 8, red + green_a + red + green_b, fmt=83)
        info = inspect_dds(self.path)
        self.assertTrue(info['constant'])
        self.assertEqual((info['savedBytes'], info['reason']), (0, 'bc-sampling'))

    def test_bc7_repeated_row_compaction_keeps_original_blocks(self) -> None:
        a = _bc7_mode6([0, 3, 7, 15] * 4)
        b = _bc7_mode6([2, 1, 12, 5] * 4)
        _dds(self.path, 8, 8, (a + b) * 2, fmt=99)
        with Image.open(self.path) as image:
            original = image.copy()
        info = inspect_dds(self.path)
        self.assertTrue(info['mirrorY'])
        self.assertFalse(info['mirrorX'])
        self.assertEqual((info['targetWidth'], info['targetHeight']), (8, 4))
        self.assertEqual(compact_dds(self.path, info), 32)
        self.assertEqual(self.path.read_bytes()[148:], a + b)
        with Image.open(self.path) as image:
            self.assert_samples_match(original, image)

    def test_bc7_equivalent_block_encodings_and_partial_mips_are_constant(self) -> None:
        # Both valid mode-6 blocks choose endpoint zero at every visible
        # texel; they differ only in how endpoint one is encoded.
        a = _bc7_mode6([0] * 16)
        b = (1 << 6).to_bytes(16, 'little')
        _dds(self.path, 8, 4, a + b, a, b, a, fmt=98)
        info = inspect_dds(self.path)
        self.assertTrue(info['constant'])
        self.assertEqual((info['targetWidth'], info['targetHeight']), (4, 4))
        self.assertEqual(compact_dds(self.path, info), 64)
        self.assertEqual(self.path.read_bytes()[148:], a)

    def test_bc7_reserved_block_does_not_match_opaque_black(self) -> None:
        # Opaque black in mode 5 differs from reserved mode 8, which is
        # transparent black in D3D11 (but opaque black to Pillow).
        opaque = (0x20 | (255 << 50) | (255 << 58)).to_bytes(16, 'little')
        reserved = bytes(16)
        _dds(self.path, 8, 8, (opaque + reserved) * 2, fmt=98)
        info = inspect_dds(self.path)
        self.assertFalse(info['mirrorX'])
        self.assertFalse(info['constant'])
        self.assertEqual((info['targetWidth'], info['targetHeight']), (8, 4))
        self.assertEqual(compact_dds(self.path, info), 32)
        self.assertEqual(self.path.read_bytes()[148:], opaque + reserved)

    def test_bc7_vertical_reflection_at_partial_block_boundary(self) -> None:
        pattern = [[1, 3, 5, 7], [2, 4, 6, 8], [3, 5, 7, 9]]
        a = _bc7_mode6(sum(pattern + [[4, 6, 8, 10]], []))
        b = _bc7_mode6(sum(pattern[::-1] + [[0, 0, 0, 0]], []))
        _dds(self.path, 5, 7, (a + a) + (b + b), fmt=98)
        info = inspect_dds(self.path)
        self.assertTrue(info['mirrorY'])
        self.assertFalse(info['repeatedRows'])
        self.assertFalse(info['mirrorX'])
        self.assertEqual(info['savedBytes'], 0)
        # Alter one corresponding bottom-row texel, not the padding.
        c = _bc7_mode6(sum([pattern[2], pattern[1], [0, 3, 5, 7], [0, 0, 0, 0]], []))
        _dds(self.path, 5, 7, (a + a) + (b + c), fmt=98)
        self.assertFalse(inspect_dds(self.path)['mirrorY'])

    def test_preserve_longest_preserves_cap_behavior(self) -> None:
        p = _rgba([[123]])
        _dds(self.path, 8, 8, p * 64)
        info = inspect_dds(self.path, mirror=False, preserve_longest=True)
        self.assertEqual((info['targetWidth'], info['targetHeight']), (8, 1))
        self.assertEqual(compact_dds(self.path, info), 8 * 7 * 4)
        self.assertEqual(self.path.read_bytes()[148:], p * 8)
        _dds(self.path, 8, 4, _rgba([[a] * 8 for a in (3, 112, 245, 34)]))
        info = inspect_dds(self.path, preserve_longest=True)
        self.assertEqual((info['savedBytes'], info['reason']), (0, 'size-cap'))

    def test_constant_chain_keeps_last_native_bc_mip_cap_not_sub_block_tail(self) -> None:
        block = _bc7_mode6([0] * 16)
        _dds(self.path, 32, 8, block * 16, block * 4, block * 2, block, block, block, fmt=98)
        plan = inspect_dds(self.path, preserve_longest=True)
        # 16x4 can become base; 8x2 cannot, even if a player caps DDS at 8.
        self.assertEqual((plan['targetWidth'], plan['targetHeight']), (16, 4))
        self.assertEqual(compact_dds(self.path, plan), 21 * 16)
        self.assertEqual(self.path.read_bytes()[148:], block * 4)

    def test_stale_or_failed_write_leaves_original_untouched(self) -> None:
        _dds(self.path, 4, 4, _rgba([[2] * 4] * 4))
        info = inspect_dds(self.path)
        with patch('studio.ecosystems.eff.texture_symmetry.os.replace', side_effect=PermissionError):
            self.assertEqual(compact_dds(self.path, info), 0)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])
        self.assertEqual(self.path.read_bytes()[148:], _rgba([[2] * 4] * 4))
        changed = _rgba([[a + b for a in range(4)] for b in range(4)])
        _dds(self.path, 4, 4, changed)
        self.assertEqual(compact_dds(self.path, info), 0)
        self.assertEqual(self.path.read_bytes()[148:], changed)

    def test_non_2d_or_malformed_inputs_have_no_plan(self) -> None:
        for extra in ({'dx10_misc': 4}, {'dx10_array': 2}, {'fmt': 97}):
            _dds(self.path, 4, 4, b'\0' * 64, **extra)
            self.assertEqual(inspect_dds(self.path)['reason'], 'unsupported-dds')
        _dds(self.path, 4, 4, b'\0' * 63)
        self.assertEqual(inspect_dds(self.path)['reason'], 'invalid-dds')
        self.assertEqual(inspect_dds(self.path.parent / 'missing.dds')['reason'], 'unreadable')

    def test_scan_memory_is_bounded_for_large_constant_dds(self) -> None:
        _dds(self.path, 1024, 1024, _rgba([[123]]) * 1024**2)
        tracemalloc.start()
        try:
            info = inspect_dds(self.path)
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        self.assertTrue(info['constant'])
        self.assertLess(peak, 1024 * 1024)


if __name__ == '__main__':
    unittest.main()
