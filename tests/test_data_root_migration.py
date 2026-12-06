"""Unit tests for configurable data_root pointer and legacy data migration."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))
from studio import paths as studio_paths


class DataRootPointerAndMigrationTests(unittest.TestCase):
    def test_pointer_roundtrip_and_reset(self):
        with tempfile.TemporaryDirectory() as td:
            roaming = Path(td) / 'Roaming'
            custom = Path(td) / 'CustomData'
            with patch.object(studio_paths, '_default_data_base', return_value=roaming):
                self.assertIsNone(studio_paths.read_configured_data_root())
                saved = studio_paths.write_configured_data_root(custom)
                self.assertEqual(saved, custom.resolve())
                self.assertEqual(studio_paths.read_configured_data_root(), custom.resolve())
                self.assertTrue(studio_paths.data_root_pointer_path().is_file())

                # Resetting to default removes the pointer file cleanly.
                reset = studio_paths.write_configured_data_root(None)
                self.assertEqual(reset, studio_paths.default_data_root())
                self.assertIsNone(studio_paths.read_configured_data_root())
                self.assertFalse(studio_paths.data_root_pointer_path().exists())

    def test_frozen_data_root_prefers_configured_pointer(self):
        with tempfile.TemporaryDirectory() as td:
            roaming = Path(td) / 'Roaming'
            custom = Path(td) / 'D_Data'
            with (
                patch.object(studio_paths, '_default_data_base', return_value=roaming),
                patch.object(studio_paths, 'is_frozen', return_value=True),
                patch.dict('os.environ', {}, clear=False),
            ):
                studio_paths.write_configured_data_root(custom)
                with patch.dict(
                    'os.environ',
                    {studio_paths.DATA_ROOT_ENV: '', studio_paths.ALT_DATA_ROOT_ENV: ''},
                ):
                    self.assertEqual(studio_paths.data_root(), custom.resolve())

    def test_migrate_data_root_is_non_destructive(self):
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / 'old_data'
            dst = Path(td) / 'new_data'
            (src / 'work').mkdir(parents=True)
            (src / 'outputs').mkdir(parents=True)
            (src / 'work' / 'gui-settings.json').write_text('{"theme":"dark"}', encoding='utf-8')
            (src / 'outputs' / 'mod.txt').write_text('legacy', encoding='utf-8')

            # Pre-existing file in target must NOT be overwritten.
            (dst / 'work').mkdir(parents=True)
            (dst / 'work' / 'gui-settings.json').write_text('{"theme":"light"}', encoding='utf-8')

            report = studio_paths.migrate_data_root(src, dst)
            self.assertEqual(report['errors'], [])
            self.assertEqual(report['copiedFiles'], 1)
            self.assertEqual(report['skippedFiles'], 1)
            self.assertEqual(
                (dst / 'work' / 'gui-settings.json').read_text(encoding='utf-8'),
                '{"theme":"light"}',
            )
            self.assertEqual(
                (dst / 'outputs' / 'mod.txt').read_text(encoding='utf-8'),
                'legacy',
            )


if __name__ == '__main__':
    unittest.main()
