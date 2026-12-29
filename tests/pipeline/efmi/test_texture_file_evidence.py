"""What a bound texture file's own header and pixels say about its kind."""
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from studio.pipeline.efmi.command_parser import _infer_ps_slot_kind
from studio.pipeline.efmi.dds_files import resolve_case_folded
from studio.pipeline.efmi.model import ResourceDef
from studio.pipeline.efmi.texture_heuristics import _probe_pixels
from studio.pipeline.efmi.texture_heuristics import TextureKindInference, TextureProbePlan, texture_probe_session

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


class ProbeSessionTests(unittest.TestCase):
    def test_cache_slot_replacement_never_returns_another_inputs_pixels(self):
        with tempfile.TemporaryDirectory() as td, mock.patch(
            'studio.pipeline.efmi.texture_heuristics.pc.run_tool'
        ) as run:
            root = Path(td)
            tool = root / 'texconv.exe'
            tool.write_bytes(b'tool')
            a, b = root / 'a.dds', root / 'b.dds'
            a.write_bytes(b'A')
            b.write_bytes(b'B')

            def decode(tool, args, timeout):
                size = int(args[args.index('-w') + 1])
                source = Path(args[-1])
                dest = Path(args[args.index('-o') + 1]) / source.name
                dest.write_bytes(_dds(RGBA8_UNORM, size, size) + source.read_bytes() * (4 * size * size))
                return mock.Mock()

            run.side_effect = decode
            with texture_probe_session(root):
                _probe_pixels(tool, a)
            slot = next(root.glob('*.rgba'))
            with texture_probe_session(root):
                _probe_pixels(tool, b)
            # Simulate eviction by a valid entry for a different source.
            other = next(f for f in root.glob('*.rgba') if f != slot)
            slot.write_bytes(other.read_bytes())
            with texture_probe_session(root):
                self.assertEqual(_probe_pixels(tool, a)[0, 0, 0], ord('A'))
                self.assertEqual(_probe_pixels(tool, b)[0, 0, 0], ord('B'))
                self.assertEqual(_probe_pixels(tool, a, 16).shape, (16, 16, 4))
            self.assertEqual(run.call_count, 4)

    def test_stage_handoff_ignores_truncated_and_stale_pixels(self):
        with tempfile.TemporaryDirectory() as td, mock.patch.object(
            TextureKindInference, '_get_texconv', return_value=Path(td) / 'texconv.exe'
        ), mock.patch('studio.pipeline.efmi.texture_heuristics.pc.run_tool') as run:
            root = Path(td)
            tool = root / 'texconv.exe'
            tool.write_bytes(b'tool-1')
            path = root / 'input.dds'
            path.write_bytes(_dds(BC7_UNORM_SRGB))

            def decode(tool, args, timeout):
                dest = Path(args[args.index('-o') + 1]) / path.name
                dest.write_bytes(_dds(RGBA8_UNORM, 32, 32) + bytes([run.call_count]) * 4096)
                return mock.Mock()

            def stage():
                with texture_probe_session(root):
                    return TextureKindInference(root, {}).sample_dds_pixels(path)[2][0, 0, 0]

            run.side_effect = decode
            self.assertEqual(stage(), 1)
            self.assertEqual(stage(), 1)
            next(root.glob('*.rgba')).write_bytes(b'incomplete')
            self.assertEqual(stage(), 2)
            self.assertEqual(stage(), 2)
            cached = next(root.glob('*.rgba'))
            cached.write_bytes(cached.read_bytes()[:-1] + b'\0')
            self.assertEqual(stage(), 3)
            path.write_bytes(_dds(BC7_UNORM_SRGB) + b'changed')
            self.assertEqual(stage(), 4)
            self.assertEqual(stage(), 4)
            for expected, source in enumerate((path, tool), 5):
                stamp = source.stat()
                source.write_bytes(source.read_bytes()[:-1] + b'2')
                os.utime(source, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
                self.assertEqual(stage(), expected)
                self.assertEqual(stage(), expected)

    def test_parallel_probes_isolate_same_named_outputs_and_retry_failure(self):
        barrier = threading.Barrier(2, timeout=5)
        with tempfile.TemporaryDirectory() as td, mock.patch.object(
            TextureKindInference, '_get_texconv', return_value=Path('texconv.exe')
        ), mock.patch('studio.pipeline.efmi.texture_heuristics.pc.run_tool') as run, texture_probe_session():
            root = Path(td)
            paths = [root / folder / 'same.dds' for folder in ('one', 'two')]
            for path in paths:
                path.parent.mkdir()
                path.write_bytes(_dds(BC7_UNORM_SRGB))
            failed = set()

            def decode(tool, args, timeout):
                path = Path(args[-1])
                if path not in failed:
                    barrier.wait()
                    if path == paths[1]:
                        failed.add(path)
                        raise OSError('temporary decode failure')
                dest = Path(args[args.index('-o') + 1]) / path.name
                dest.write_bytes(_dds(RGBA8_UNORM, 32, 32) + bytes([paths.index(path)]) * 4096)
                return mock.Mock()

            run.side_effect = decode
            inference = TextureKindInference(root, {})
            plan = TextureProbePlan(inference)
            plan.paths.update(paths)
            plan.prefetch()
            for index, path in enumerate(paths):
                self.assertTrue((inference.sample_dds_pixels(path)[2] == index).all())
            self.assertEqual(run.call_count, 3)

    def test_reuse_only_complete_unchanged_probes_within_conversion(self):
        with tempfile.TemporaryDirectory() as td, mock.patch.object(
            TextureKindInference, '_get_texconv', return_value=Path('texconv.exe')
        ), mock.patch('studio.pipeline.efmi.texture_heuristics.pc.run_tool') as run:
            root = Path(td)
            path = root / 'sample.dds'
            path.write_bytes(_dds(BC7_UNORM_SRGB))

            def decode(tool, args, timeout):
                dest = Path(args[args.index('-o') + 1]) / path.name
                data = bytes([255, 0, 0, 255]) * 1024 if run.call_count > 1 else b''
                dest.write_bytes(_dds(RGBA8_UNORM, 32, 32) + data)
                return mock.Mock()

            run.side_effect = decode
            with texture_probe_session():
                self.assertIsNone(TextureKindInference(root, {}).sample_dds_pixels(path))
                stats = TextureKindInference(root, {}).sample_dds_rgb_stats(path)
                self.assertEqual(stats, (1, 1, 1, 0))
                TextureKindInference(root, {}).sample_dds_pixels(path)[2][:] = 0
                pixels = TextureKindInference(root, {}).sample_dds_pixels(path)[2]
                self.assertEqual(pixels[0, 0].tolist(), [255, 0, 0, 255])
                self.assertEqual(run.call_count, 2)
                path.write_bytes(_dds(BC7_UNORM_SRGB) + b'update')
                TextureKindInference(root, {}).sample_dds_pixels(path)
                self.assertEqual(run.call_count, 3)
            with texture_probe_session():
                TextureKindInference(root, {}).sample_dds_pixels(path)
                self.assertEqual(run.call_count, 4)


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
