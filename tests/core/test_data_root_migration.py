"""Unit tests for configurable data_root pointer and legacy data migration."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[2]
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
                (dst / 'work' / 'config' / 'gui-settings.json').read_text(encoding='utf-8'),
                '{"theme":"light"}',
            )
            self.assertEqual(
                (dst / 'outputs' / 'mod.txt').read_text(encoding='utf-8'),
                'legacy',
            )

    def test_legacy_trash_survives_root_copy_and_in_place_upgrade(self):
        with tempfile.TemporaryDirectory() as td:
            src, dst = Path(td) / 'old', Path(td) / 'new'
            rel = Path('efmi/entry/Wrapper/Mod/mod.ini')
            old = src / 'trash/library' / rel
            old.parent.mkdir(parents=True)
            old.write_bytes(b'original')
            studio_paths.migrate_data_root(src, dst)
            self.assertEqual((dst / studio_paths.Work.LIBRARY_TRASH / rel).read_bytes(), b'original')
            self.assertEqual(old.read_bytes(), b'original')
            current = src / studio_paths.Work.LIBRARY_TRASH / rel
            current.parent.mkdir(parents=True)
            current.write_bytes(b'current')
            studio_paths.migrate_work_layout(src)
            self.assertEqual(current.read_bytes(), b'current')
            backup = src / 'work/archive/legacy-conflicts/trash/library' / rel
            self.assertEqual(backup.read_bytes(), b'original')

    def test_explicit_root_upgrades_only_the_selected_workspace(self):
        with tempfile.TemporaryDirectory() as td:
            first, chosen = Path(td) / 'first', Path(td) / 'chosen'
            for root in (first, chosen):
                (root / 'work/convert/item').mkdir(parents=True)
                (root / 'work/convert/item/job.json').write_text('job')
            with patch.dict('os.environ', {studio_paths.ALT_DATA_ROOT_ENV: str(first)}):
                studio_paths.export_data_root_env(chosen)
                self.assertEqual(studio_paths.data_root(), chosen.resolve())
            self.assertEqual((first / 'work/convert/item/job.json').read_text(), 'job')
            self.assertEqual((chosen / 'work/jobs/convert/item/job.json').read_text(), 'job')

    def test_upgrade_merges_subtrees_and_preserves_conflicts_and_unknown_files(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            work = root / 'work'
            old = work / 'mod-profiles'
            new = work / 'config/mod-profiles'
            old.mkdir(parents=True)
            new.mkdir(parents=True)
            (old / 'a.json').write_text('old')
            (new / 'a.json').write_text('current')
            (old / 'b.json').write_text('keep')
            (work / 'user.txt').write_text('personal')
            (work / 'gui-settings.json').write_text('{"theme":"dark"}')
            for _ in range(2):
                studio_paths.migrate_work_layout(root)
            self.assertEqual((new / 'a.json').read_text(), 'current')
            self.assertEqual((new / 'b.json').read_text(), 'keep')
            self.assertEqual((work / 'config/gui-settings.json').read_text(), '{"theme":"dark"}')
            self.assertEqual((work / 'user.txt').read_text(), 'personal')
            backup = work / 'archive/legacy-conflicts/work/mod-profiles/a.json'
            self.assertEqual(backup.read_text(), 'old')
            self.assertFalse(old.exists())

    def test_import_prefers_modern_source_and_never_mutates_old_root(self):
        with tempfile.TemporaryDirectory() as td:
            src, dst = Path(td) / 'src', Path(td) / 'dst'
            (src / 'work/config').mkdir(parents=True)
            (src / 'work/gui-settings.json').write_text('old')
            (src / 'work/config/gui-settings.json').write_text('new')
            (src / 'work/ai-providers.json').write_text('providers')
            report = studio_paths.migrate_data_root(src, dst)
            self.assertFalse(report['errors'])
            self.assertEqual((dst / 'work/config/gui-settings.json').read_text(), 'new')
            self.assertEqual((dst / 'work/config/ai/ai-providers.json').read_text(), 'providers')
            self.assertFalse((dst / 'work/gui-settings.json').exists())
            self.assertEqual((src / 'work/gui-settings.json').read_text(), 'old')
            self.assertEqual((src / 'work/ai-providers.json').read_text(), 'providers')

    def test_startup_keeps_wallpaper_and_download_usable_after_upgrade(self):
        import io
        import json
        from studio.server.context import ServerContext
        from studio.server.downloads import DownloadManager
        from studio.server.methods.settings import register

        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            work = root / 'work'
            (work / 'wallpaper').mkdir(parents=True)
            (work / 'wallpaper/sky.png').write_bytes(b'sky')
            (work / 'gui-settings.json').write_text('{"ui_wallpaper_path":"wallpaper/sky.png"}')
            old = work / 'gb-downloads'
            old.mkdir()
            (old / 'item.zip').write_bytes(b'archive')
            (old / 'downloads.json').write_text(json.dumps([
                {'id': '1', 'path': str(old / 'item.zip'), 'fallbackPath': str(old / 'item.zip')},
            ]))
            ctx = ServerContext(root, root, io.BytesIO())
            registry = {}
            register(registry)
            ref = registry['settings.get'](ctx, {})['wallpaperRef']
            self.assertEqual((ctx.roots.path_for(ref['rootId']) / ref['relativePath']).read_bytes(), b'sky')
            record = DownloadManager(ctx).list()[0]
            for field in ('path', 'fallbackPath'):
                self.assertEqual(Path(record[field]).read_bytes(), b'archive')
            self.assertFalse(old.exists())


if __name__ == '__main__':
    unittest.main()
