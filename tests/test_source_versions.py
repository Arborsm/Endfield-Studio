"""Unit tests for official EFF character source version metadata."""
import json
import tempfile
import unittest
from pathlib import Path

from studio.core.source_versions import (
    MIN_SOURCE_VERSION,
    SOURCE_INFO_NAME,
    read_source_info,
    scan_source_tree,
    source_stale_reason,
    write_source_info,
)
from studio.deps.constants import (
    ANIMESTUDIO_VERSION,
    MIN_CHARACTER_SOURCE_ANIMESTUDIO_VERSION,
)


def make_pkg(root: Path, name: str) -> Path:
    eff = root / f'{name}.eff'
    eff.mkdir(parents=True, exist_ok=True)
    (eff / 'mod.ini').write_text('[Mod]\n', encoding='utf-8')
    return eff


class SourceVersionsTest(unittest.TestCase):
    def test_roundtrip_marker(self):
        with tempfile.TemporaryDirectory() as td:
            eff = make_pkg(Path(td), 'chr_0001_x_postmodel')
            write_source_info(eff, 'assets/p.prefab')
            info = read_source_info(eff)
            self.assertEqual(info['animestudio_version'], ANIMESTUDIO_VERSION)
            self.assertEqual(ANIMESTUDIO_VERSION, '1.9.10')
            self.assertEqual(MIN_SOURCE_VERSION, MIN_CHARACTER_SOURCE_ANIMESTUDIO_VERSION)
            self.assertEqual(MIN_SOURCE_VERSION, '1.9.9')
            self.assertEqual(info['prefab'], 'assets/p.prefab')
            self.assertTrue(info['generated_at'])
            self.assertEqual(source_stale_reason(eff), '')

    def test_animestudio_199_sources_stay_current_under_1910(self):
        with tempfile.TemporaryDirectory() as td:
            eff_199 = make_pkg(Path(td), 'chr_0001_199_postmodel')
            write_source_info(eff_199, 'p', animestudio_version='1.9.9')
            self.assertEqual(source_stale_reason(eff_199), '')

            eff_198 = make_pkg(Path(td), 'chr_0001_198_postmodel')
            write_source_info(eff_198, 'p', animestudio_version='1.9.8')
            self.assertEqual(source_stale_reason(eff_198), 'outdated-v1.9.8')

    def test_missing_mod_ini(self):
        with tempfile.TemporaryDirectory() as td:
            eff = Path(td) / 'x.eff'
            eff.mkdir()
            self.assertEqual(source_stale_reason(eff), 'missing')

    def test_no_marker_is_stale(self):
        with tempfile.TemporaryDirectory() as td:
            eff = make_pkg(Path(td), 'chr_0001_x_postmodel')
            self.assertEqual(source_stale_reason(eff), 'no-version-marker')

    def test_older_version_is_stale(self):
        with tempfile.TemporaryDirectory() as td:
            eff = make_pkg(Path(td), 'chr_0001_x_postmodel')
            write_source_info(eff, 'p', animestudio_version='1.0.0')
            self.assertTrue(source_stale_reason(eff).startswith('outdated-'))

    def test_newer_version_accepted(self):
        with tempfile.TemporaryDirectory() as td:
            eff = make_pkg(Path(td), 'chr_0001_x_postmodel')
            write_source_info(eff, 'p', animestudio_version='99.0.0')
            self.assertEqual(source_stale_reason(eff), '')

    def test_corrupt_marker_is_stale(self):
        with tempfile.TemporaryDirectory() as td:
            eff = make_pkg(Path(td), 'chr_0001_x_postmodel')
            (eff / SOURCE_INFO_NAME).write_text('{broken', encoding='utf-8')
            self.assertEqual(source_stale_reason(eff), 'no-version-marker')

    def test_scan_source_tree(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            fresh = make_pkg(root, 'a_postmodel')
            write_source_info(fresh, 'p')
            compat_199 = make_pkg(root, 'c_postmodel')
            write_source_info(compat_199, 'p', animestudio_version='1.9.9')
            make_pkg(root, 'b_postmodel')  # no marker -> stale
            scan = scan_source_tree(root)
            self.assertEqual(scan['expected_version'], '1.9.9')
            self.assertEqual(scan['total'], 3)
            self.assertEqual(scan['current'], 2)
            self.assertEqual(scan['stale'], 1)
            names = {p['name'] for p in scan['packages']}
            self.assertEqual(names, {'a_postmodel.eff', 'b_postmodel.eff', 'c_postmodel.eff'})


if __name__ == '__main__':
    unittest.main()
