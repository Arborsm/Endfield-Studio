"""What a bound texture file's own header and pixels say about its kind."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from studio.pipeline.efmi.command_parser import _infer_ps_slot_kind
from studio.pipeline.efmi.dds_files import resolve_case_folded
from studio.pipeline.efmi.model import ResourceDef
from studio.pipeline.efmi.texture_heuristics import TextureKindInference

BC5_UNORM, BC7_UNORM_SRGB, RGBA8_UNORM = 83, 99, 28
SRGB_HINT = 'DXGI_FORMAT_BC7_UNORM_SRGB'


def _dds(dxgi: int | None, width: int = 512, height: int = 512, fourcc: bytes = b'DX10') -> bytes:
    header = bytearray(148)
    header[:4] = b'DDS '
    header[12:16] = height.to_bytes(4, 'little')
    header[16:20] = width.to_bytes(4, 'little')
    header[84:88] = fourcc
    if dxgi is not None:
        header[128:132] = dxgi.to_bytes(4, 'little')
    return bytes(header)


class _Package:
    """A temporary mod with named DDS files and canned pixel probes."""

    def __init__(self, files: dict[str, bytes]):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        for name, data in files.items():
            (self.root / name).write_bytes(data)
        resources = {Path(n).stem: ResourceDef(name=Path(n).stem, filename=n) for n in files}
        self.inference = TextureKindInference(self.root, resources)

    def close(self):
        self._tmp.cleanup()


def _stats(rgb_mean_max, nonzero_ratio, alpha_mean, trans_ratio):
    return mock.patch.object(
        TextureKindInference, 'sample_dds_rgb_stats',
        return_value=(rgb_mean_max, nonzero_ratio, alpha_mean, trans_ratio),
    )


def _pixels(width, height, left_alpha=255, right_alpha=255):
    px = np.full((32, 32, 4), 200, dtype=np.uint8)
    px[:, 0, 3] = left_alpha
    px[:, -1, 3] = right_alpha
    return mock.patch.object(
        TextureKindInference, 'sample_dds_pixels', return_value=(width, height, px),
    )


OPAQUE_BLACK = (0.002, 0.04, 1.0, 0.0)
COLOURFUL = (0.8, 1.0, 1.0, 0.0)


class DeclaredFormatAgainstModWideVoteTests(unittest.TestCase):
    """Kay Champagne Tide: a BC7_UNORM_SRGB emission map on ps-t22, voted BC5 elsewhere."""

    def setUp(self):
        self.pkg = _Package({'t041.dds': _dds(BC7_UNORM_SRGB), 't042.dds': _dds(None, fourcc=b'DXT5')})
        self.pkg.inference.slot_format_hints = {'ps-t22': 'DXGI_FORMAT_BC5_UNORM'}
        self.addCleanup(self.pkg.close)

    def _kind(self, resource, guards=()):
        with _stats(*OPAQUE_BLACK), _pixels(512, 512):
            return _infer_ps_slot_kind('ps-t22', resource, list(guards), self.pkg.inference.infer_texture_kind)

    def test_file_that_declares_its_format_overrides_the_vote(self):
        self.assertEqual(self._kind('t041'), 'Emissive')

    def test_file_without_a_declared_format_keeps_the_vote(self):
        self.assertEqual(self._kind('t042'), 'NormalMap')

    def test_guard_around_the_binding_stays_authoritative(self):
        self.assertEqual(self._kind('t041', ['ps-t22->Format == DXGI_FORMAT_BC5_UNORM']), 'NormalMap')


class ColourContainerTests(unittest.TestCase):
    """sRGB/RGBA8 files that are not base maps."""

    def setUp(self):
        self.pkg = _Package({'t024.dds': _dds(RGBA8_UNORM, 512, 1), 't027.dds': _dds(BC7_UNORM_SRGB)})
        self.addCleanup(self.pkg.close)

    def _kind(self, resource, stats, pixels):
        with _stats(*stats), pixels:
            return self.pkg.inference.infer_texture_kind(resource, format_hint=SRGB_HINT)

    def test_strip_with_the_diffuse_ramp_alpha_is_a_diffuse_ramp(self):
        self.assertEqual(self._kind('t024', COLOURFUL, _pixels(512, 1, 30, 250)), 'DiffRamp')

    def test_strip_without_it_is_no_material_map(self):
        # Kay Champagne Tide t024: alpha 66 -> 254, just outside the signature.
        self.assertIsNone(self._kind('t024', COLOURFUL, _pixels(512, 1, 66, 254)))

    def test_near_black_mostly_transparent_map_is_no_base_map(self):
        self.assertIsNone(self._kind('t027', (0.0035, 0.03, 0.009, 0.93), _pixels(512, 512)))

    def test_near_black_opaque_map_is_emission(self):
        self.assertEqual(self._kind('t027', OPAQUE_BLACK, _pixels(512, 512)), 'Emissive')

    def test_coloured_map_is_a_base_map(self):
        self.assertEqual(self._kind('t027', COLOURFUL, _pixels(512, 512)), 'Diffuse')


class CaseFoldedLookupTests(unittest.TestCase):
    """Last Rite Gratia: the INI says ``_n.dds``, the disk has ``_N.dds``."""

    def test_one_file_differing_only_in_letter_case_is_found(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / 'Hair_A_N.dds').write_bytes(b'x')
            self.assertEqual(resolve_case_folded(Path(tmp) / 'Hair_A_n.dds'), Path(tmp) / 'Hair_A_N.dds')

    def test_two_candidates_name_neither(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / 'Hair_A_N.dds').write_bytes(b'x')
            (Path(tmp) / 'HAIR_A_N.dds').write_bytes(b'x')
            if len(list(Path(tmp).iterdir())) < 2:
                self.skipTest('case-insensitive filesystem')
            self.assertIsNone(resolve_case_folded(Path(tmp) / 'hair_a_n.dds'))

    def test_missing_file_is_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(resolve_case_folded(Path(tmp) / 'absent.dds'))


if __name__ == '__main__':
    unittest.main()
