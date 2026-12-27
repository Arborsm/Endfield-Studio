"""Viewer skeleton discovery must not depend on `[Skeleton*]` INI sections.

Converted packages deliberately ship `.skeleton` sidecars without INI
registration: the game runtime parses declared skeletons as Format-3 kind-8
enveloped resources and rejects the whole Mod otherwise. The viewer therefore
scans the `skeletons/` directory directly.
"""
import tempfile
import unittest
from pathlib import Path

from studio.server.methods.viewer import describe_package


class ViewerSkeletonScanTests(unittest.TestCase):
    def test_undeclared_skeleton_files_are_discovered_from_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            package = Path(tmp)
            (package / 'skeletons').mkdir()
            (package / 'skeletons' / 'chr_0099_demo_postmodel.skeleton').write_bytes(b'EFFSKEL\x00')
            (package / 'mod.ini').write_text('[Mod]\nformat=3\nid=test\n', encoding='utf-8')
            model = describe_package(package)
        self.assertEqual(
            model['skeletons'],
            {'Skeletonchr_0099_demo_postmodel_0': {'path': 'skeletons/chr_0099_demo_postmodel.skeleton'}},
        )

    def test_declared_skeleton_is_not_duplicated_by_directory_scan(self):
        with tempfile.TemporaryDirectory() as tmp:
            package = Path(tmp)
            (package / 'skeletons').mkdir()
            (package / 'skeletons' / 'chr_0099_demo.skeleton').write_bytes(b'EFFSKEL\x00')
            (package / 'mod.ini').write_text(
                '[Mod]\nformat=3\nid=test\n'
                '[Skeleton0]\npath=skeletons/chr_0099_demo.skeleton\n',
                encoding='utf-8',
            )
            model = describe_package(package)
        self.assertEqual(model['skeletons'], {'Skeleton0': {'path': 'skeletons/chr_0099_demo.skeleton'}})

    def test_package_without_skeletons_stays_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            package = Path(tmp)
            (package / 'mod.ini').write_text('[Mod]\nformat=3\nid=test\n', encoding='utf-8')
            model = describe_package(package)
        self.assertEqual(model['skeletons'], {})


if __name__ == '__main__':
    unittest.main()
