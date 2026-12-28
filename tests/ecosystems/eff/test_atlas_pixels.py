"""Focused tests for native block-exact atlas moves and decoded-image gates."""
from __future__ import annotations

import struct
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from studio.ecosystems.eff.atlas_pixels import (
    _RowReader,
    _parse_dds,
    move_blocks,
    overlay_raw,
    validate_block_layout,
    verify_pixels,
)
from tests.ecosystems.eff.test_texture_symmetry import _bc7_mode6, _dds


def _bc7_blocks(blocks_x: int, blocks_y: int, seed: int = 0) -> bytes:
    return b''.join(
        _bc7_mode6([(seed + bx + by * 7 + i) % 16 for i in range(16)])
        for by in range(blocks_y) for bx in range(blocks_x)
    )


def _bc_block(fmt: str, seed: int) -> bytes:
    if fmt == 'bc1':
        return struct.pack('<HHI', 0x001F, 0x7C00, (0x12345678 + seed) & 0xFFFFFFFF)
    if fmt == 'bc2':
        return bytes.fromhex('0123456789ABCDEF') + struct.pack('<HHI', 0x001F, 0x7C00, 0x12345678)
    if fmt == 'bc3':
        return bytes((0, 255)) + bytes(6) + struct.pack('<HHI', 0x001F, 0x7C00, 0x12345678 + seed)
    if fmt == 'bc4':
        return bytes((0, 255)) + bytes(6)
    if fmt == 'bc5':
        return bytes((0, 255)) + bytes(6) + bytes((30, 200)) + bytes(6)
    if fmt == 'bc7':
        return _bc7_mode6([(seed + i) % 16 for i in range(16)])
    raise AssertionError(fmt)


def _format_payload(fmt: str, blocks_x: int, blocks_y: int) -> tuple[int, bytes]:
    if fmt == 'rgba8':
        raw = np.arange(blocks_x * 4 * blocks_y * 4 * 4, dtype=np.uint32)
        raw = (raw * 37 + 11) & 0xFF
        return 28, raw.astype(np.uint8).tobytes()
    code = {'bc1': 72, 'bc2': 75, 'bc3': 78, 'bc4': 80, 'bc5': 83, 'bc7': 99}[fmt]
    payload = b''.join(_bc_block(fmt, bx + by * 13) for by in range(blocks_y) for bx in range(blocks_x))
    return code, payload


def _placement(src: tuple[int, int, int, int], dst: tuple[int, int, int, int], scale: float = 1.0,
               cid: int = 0) -> dict:
    return {
        'cluster': {'id': cid},
        'srcX0': src[0], 'srcY0': src[1], 'srcX1': src[2], 'srcY1': src[3],
        'dstX0': dst[0], 'dstY0': dst[1], 'scale': scale,
    }


def _sample(u: float = 0.5, v: float = 0.5, index: int = 0) -> np.ndarray:
    return np.array([[u, v, index]], dtype=np.float64)


class AtlasPixelsRawMoveTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.src = self.root / 'src.dds'
        self.dst = self.root / 'dst.dds'

    def _write(self, fmt: str, blocks_x: int = 4, blocks_y: int = 4, mips: int = 1) -> None:
        code, payload = _format_payload(fmt, blocks_x, blocks_y)
        sizes = [(blocks_x * 4, blocks_y * 4)]
        for level in range(1, mips):
            sizes.append((max(1, sizes[0][0] >> level), max(1, sizes[0][1] >> level)))
        payloads = [payload]
        for width, height in sizes[1:]:
            _, data = _format_payload(fmt, (width + 3) // 4, (height + 3) // 4)
            payloads.append(data)
        _dds(self.src, sizes[0][0], sizes[0][1], *payloads, fmt=code)

    def test_unordered_bilinear_taps_cross_block_rows_and_clamp_edges(self) -> None:
        self._write('bc7', blocks_y=12)
        dds = _parse_dds(self.src)
        with self.src.open('rb') as stream:
            reader = _RowReader(dds, 16, 48, mip=dds.mips[0], stream=stream)
            frame = np.vstack([reader._native(i) for i in range(12)])
            uv = [(0, 1), (0.27, 4 / 48), (1, 0), (0.61, 44 / 48), (0.27, 4 / 48)]
            expected = []
            for u, v in uv:
                x, y = u * 16 - 0.5, v * 48 - 0.5
                i, j = int(x // 1), int(y // 1)
                fx, fy = x - i, y - j
                left, right = max(0, i), min(15, i + 1)
                top, bottom = max(0, j), min(47, j + 1)
                expected.append(
                    (frame[top, left] * (1 - fx) + frame[top, right] * fx) * (1 - fy)
                    + (frame[bottom, left] * (1 - fx) + frame[bottom, right] * fx) * fy
                )
            np.testing.assert_array_equal(reader.bilinear_batch(*np.asarray(uv).T), expected)

    def test_raw_formats_copy_native_blocks_and_pass_sample_gate(self) -> None:
        for fmt in ('bc1', 'bc2', 'bc3', 'bc4', 'bc5', 'bc7', 'rgba8'):
            with self.subTest(fmt=fmt):
                self._write(fmt)
                placement = _placement((4, 4, 12, 12), (4, 4, 12, 12))
                result = move_blocks(self.src, self.dst, [placement], (16, 16), (16, 16),
                                     samples=_sample(0.5, 0.5))
                self.assertTrue(result['ok'])
                self.assertEqual(result['format'], fmt)
                self.assertEqual(result['samples']['maxSampleError'], 0.0)
                self.assertEqual(result['perMip'][0]['level'], 0)
                if fmt != 'rgba8':
                    # Unit=4 means the one-block gutter ring covers this whole
                    # 16x16 canvas, so the payload is byte-identical.
                    self.assertEqual(self.src.read_bytes()[128 + (20 if fmt == 'bc7' else 0):],
                                     self.dst.read_bytes()[128 + (20 if fmt == 'bc7' else 0):])

    def test_destination_offset_regression_uses_destination_block_coords(self) -> None:
        self._write('bc7', blocks_x=16, blocks_y=16)
        placement = _placement((16, 16, 48, 48), (24, 24, 56, 56))
        self.assertTrue(validate_block_layout(self.src, [placement], (64, 64), (64, 64)))
        result = move_blocks(self.src, self.dst, [placement], (64, 64), (64, 64),
                             samples=_sample(0.5, 0.5))
        self.assertTrue(result['ok'])
        source = self.src.read_bytes()[148:]
        target = self.dst.read_bytes()[148:]

        def block(data: bytes, bx: int, by: int) -> bytes:
            offset = (by * 16 + bx) * 16
            return data[offset:offset + 16]

        # Source core blocks 4..12 land at destination core blocks 6..14.
        for by in range(6, 14):
            for bx in range(6, 14):
                self.assertEqual(block(target, bx, by), block(source, bx - 2, by - 2))
        # And the destination ring uses the source ring, not the source core.
        self.assertEqual(block(target, 5, 5), block(source, 3, 3))

    def test_multimip_chain_is_preserved_when_every_level_is_aligned(self) -> None:
        self._write('bc7', blocks_x=16, blocks_y=16, mips=3)
        placement = _placement((8, 8, 24, 24), (8, 8, 24, 24))
        self.assertTrue(validate_block_layout(self.src, [placement], (64, 64), (64, 64)))
        result = move_blocks(self.src, self.dst, [placement], (64, 64), (64, 64),
                             samples=_sample(0.25, 0.25))
        self.assertEqual(result['targetMips'], 3)
        self.assertEqual([item['maxError'] for item in result['samples']['perMip']], [0.0, 0.0, 0.0])
        parsed = _parse_dds(self.dst)
        self.assertEqual([mip.width for mip in parsed.mips], [64, 32, 16])

    def test_unaligned_mip_offset_is_rejected_exactly(self) -> None:
        self._write('bc7', blocks_x=16, blocks_y=16, mips=3)
        aligned = _placement((8, 8, 24, 24), (8, 8, 24, 24))
        unaligned = _placement((8, 8, 24, 24), (12, 12, 28, 28))
        self.assertTrue(validate_block_layout(self.src, [aligned], (64, 64), (64, 64)))
        self.assertFalse(validate_block_layout(self.src, [unaligned], (64, 64), (64, 64)))
        with self.assertRaises(ValueError) as caught:
            move_blocks(self.src, self.dst, [unaligned], (64, 64), (64, 64),
                        samples=_sample(0.2, 0.2))
        self.assertEqual(getattr(caught.exception, 'reason', None), 'mip-block-phase')
        self.assertFalse(self.dst.exists())

    def test_scaled_placements_take_the_decoded_path(self) -> None:
        self._write('bc1')
        placement = _placement((4, 4, 12, 12), (2, 2, 6, 6), scale=0.5)
        self.assertFalse(validate_block_layout(self.src, [placement], (16, 16), (8, 8)))
        with self.assertRaises(ValueError) as caught:
            move_blocks(self.src, self.dst, [placement], (16, 16), (8, 8),
                        samples=_sample(0.5, 0.5))
        self.assertEqual(getattr(caught.exception, 'reason', None), 'placement-scale')

    def test_destination_overlap_and_gutter_clip_are_rejected(self) -> None:
        self._write('bc7', blocks_x=16, blocks_y=16)
        first = _placement((8, 8, 16, 16), (8, 8, 16, 16))
        second = _placement((16, 8, 24, 16), (12, 8, 20, 16))
        self.assertFalse(validate_block_layout(self.src, [first, second], (64, 64), (64, 64)))
        with self.assertRaises(ValueError):
            move_blocks(self.src, self.dst, [first, second], (64, 64), (64, 64),
                        samples=_sample(0.5, 0.5))

        edge = _placement((0, 8, 8, 16), (8, 8, 16, 16))
        self.assertFalse(validate_block_layout(self.src, [edge], (64, 64), (64, 64)))
        with self.assertRaises(ValueError) as caught:
            move_blocks(self.src, self.dst, [edge], (64, 64), (64, 64),
                        samples=_sample(0.1, 0.2))
        self.assertEqual(getattr(caught.exception, 'reason', None), 'gutter-clip')

    def test_shared_source_blocks_are_audited_but_not_fatal(self) -> None:
        self._write('bc7', blocks_x=16, blocks_y=16)
        first = _placement((16, 16, 24, 24), (16, 16, 24, 24), cid=0)
        second = _placement((20, 20, 28, 28), (32, 32, 40, 40), cid=1)
        self.assertTrue(validate_block_layout(self.src, [first, second], (64, 64), (64, 64)))
        samples = np.array([[0.28, 0.28, 0], [0.36, 0.36, 1]], dtype=np.float64)
        result = move_blocks(self.src, self.dst, [first, second], (64, 64), (64, 64),
                             samples=samples)
        self.assertGreaterEqual(result['sourceSharedBlocks'], 1)
        self.assertEqual(result['samples']['maxSampleError'], 0.0)

    def test_sample_outside_placement_and_wrong_source_size_are_unsafe(self) -> None:
        self._write('bc7', blocks_x=16, blocks_y=16)
        placement = _placement((16, 16, 24, 24), (16, 16, 24, 24))
        with self.assertRaises(ValueError) as caught:
            move_blocks(self.src, self.dst, [placement], (64, 64), (64, 64),
                        samples=_sample(0.9, 0.9))
        self.assertEqual(getattr(caught.exception, 'reason', None), 'sample-mapping')
        with self.assertRaises(ValueError) as caught:
            move_blocks(self.src, self.dst, [placement], (32, 32), (64, 64),
                        samples=_sample(0.3, 0.3))
        self.assertEqual(getattr(caught.exception, 'reason', None), 'source-size')

    def test_overlay_raw_writes_downsampled_png(self) -> None:
        self._write('bc7')
        placement = _placement((4, 4, 12, 12), (4, 4, 12, 12))
        samples = _sample(0.5, 0.5)
        move_blocks(self.src, self.dst, [placement], (16, 16), (16, 16), samples=samples)
        out = self.root / 'raw_overlay.png'
        info = overlay_raw(self.src, self.dst, [placement], (16, 16), (16, 16), samples, out)
        self.assertTrue(out.is_file())
        self.assertEqual(info['sampleMismatches'], 0)
        with Image.open(out) as image:
            self.assertEqual(image.format, 'PNG')
            self.assertGreater(image.width, 0)


class VerifyPixelsTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def _image(self, size: int, value: int = 100) -> Image.Image:
        return Image.new('RGBA', (size, size), (value, value, value, value))

    def _full(self, size: int) -> list[dict]:
        return [_placement((0, 0, size, size), (0, 0, size, size))]

    def test_pre_gate_exact_and_alpha_channel(self) -> None:
        rng = np.random.default_rng(4)
        before = Image.fromarray(rng.integers(0, 255, (16, 16, 4), dtype=np.uint8), 'RGBA')
        after = before.copy()
        placements = self._full(16)
        samples = np.array([[8.5 / 16, 8.5 / 16, 0]], dtype=np.float64)
        ok = verify_pixels(before, after, placements, (16, 16), (16, 16), 1.0, samples,
                           encoded=False)
        self.assertTrue(ok['ok'])
        self.assertEqual(ok['checked'], 1)
        self.assertEqual(ok['channelErrors']['a']['max'], 0.0)

        broken = np.asarray(after, dtype=np.uint8).copy()
        broken[8, 8, 3] = 0 if broken[8, 8, 3] else 255
        failed = verify_pixels(before, Image.fromarray(broken, 'RGBA'), placements,
                               (16, 16), (16, 16), 1.0, samples, encoded=False)
        self.assertFalse(failed['ok'])
        self.assertGreater(failed['channelErrors']['a']['max'], 1.0)

    def test_scaled_pre_gate_is_mapping_only_not_pixel_exact(self) -> None:
        before = self._image(32, 10)
        after = self._image(16, 250)  # deliberately unrelated pixels
        placement = _placement((8, 8, 24, 24), (4, 4, 12, 12), scale=0.5)
        result = verify_pixels(before, after, [placement], (32, 32), (16, 16), 0.5,
                               _sample(0.5, 0.5), encoded=False)
        self.assertTrue(result['mappingOnly'])
        self.assertTrue(result['ok'])
        self.assertEqual(result['checked'], 0)
        self.assertIn('mapping-only', ' '.join(result['notes']))

        outside = verify_pixels(before, after, [placement], (32, 32), (16, 16), 0.5,
                                _sample(0.9, 0.9), encoded=False)
        self.assertFalse(outside['ok'])
        self.assertGreater(outside['mappingFailures'], 0)

    def test_post_gate_thresholds_and_overlay(self) -> None:
        pre = Image.fromarray(np.full((16, 16, 4), 100, dtype=np.uint8), 'RGBA')
        noise = np.random.default_rng(8).integers(-2, 3, (16, 16, 4))
        after = Image.fromarray(np.clip(np.asarray(pre, dtype=np.int16) + noise, 0, 255).astype(np.uint8), 'RGBA')
        overlay = self.root / 'post.png'
        passed = verify_pixels(pre, after, self._full(16), (16, 16), (16, 16), 1.0,
                               _sample(0.5, 0.5), encoded=True, fmt='bc7', overlay=overlay)
        self.assertTrue(passed['ok'])
        self.assertTrue(overlay.is_file())
        self.assertIn('a', passed['channelErrors'])

        broken = Image.new('RGBA', (16, 16), (250, 250, 250, 250))
        failed = verify_pixels(pre, broken, self._full(16), (16, 16), (16, 16), 1.0,
                               _sample(0.5, 0.5), encoded=True, fmt='bc7')
        self.assertFalse(failed['ok'])
        self.assertGreater(failed['maxError'], failed['limits']['rgb']['max'])

    def test_post_gate_requires_preencoded_target_layout(self) -> None:
        before = self._image(32, 10)
        after = self._image(16, 10)
        with self.assertRaises(ValueError):
            verify_pixels(before, after, [_placement((8, 8, 24, 24), (4, 4, 12, 12), 0.5)],
                          (32, 32), (16, 16), 0.5, _sample(0.5, 0.5), encoded=True)

    def test_bc5_normal_angle_gate(self) -> None:
        placements = self._full(16)
        samples = _sample(0.5, 0.5)
        before = Image.new('RGBA', (16, 16), (128, 128, 0, 255))
        slight = Image.new('RGBA', (16, 16), (130, 128, 0, 255))
        passed = verify_pixels(before, slight, placements, (16, 16), (16, 16), 1.0, samples,
                               encoded=True, bc5=True)
        self.assertTrue(passed['ok'])
        self.assertIn('normalAngle', passed)

        wrong = Image.new('RGBA', (16, 16), (0, 0, 0, 255))
        failed = verify_pixels(before, wrong, placements, (16, 16), (16, 16), 1.0, samples,
                               encoded=True, bc5=True)
        self.assertFalse(failed['ok'])
        self.assertGreater(failed['normalAngle']['maxDeg'], failed['limits']['normal']['maxDeg'])

    def test_invalid_sample_contracts_raise(self) -> None:
        image = self._image(16)
        with self.assertRaises(ValueError):
            verify_pixels(image, image, self._full(16), (16, 16), (16, 16), 1.0,
                          np.zeros((1, 2)), encoded=False)
        with self.assertRaises(ValueError):
            verify_pixels(image, image, self._full(16), (16, 16), (16, 16), 1.0,
                          _sample(0.5, 0.5, 3), encoded=False)


if __name__ == '__main__':
    unittest.main()
