"""Unit tests for Round 41 Track 1 core library scan & activation optimizations."""
from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from tests import _bootstrap  # noqa: F401

from studio.core.mod_library import activation, scanner, service
from studio.core.mod_library.efmi_scan import scan_efmi_mods_dir
from studio.paths import Work

REPO = Path(__file__).resolve().parents[2]


class PersistedFolderMetaCacheTests(unittest.TestCase):
    def setUp(self) -> None:
        scanner.invalidate_library_cache()

    def tearDown(self) -> None:
        scanner.invalidate_library_cache()

    def _make_mod(self, base: Path, name: str, *, active: bool = True, char_tok: str = 'ardelia') -> Path:
        mod = base / name
        mod.mkdir(parents=True, exist_ok=True)
        ini_name = 'mod.ini' if active else 'mod.ini.off'
        (mod / ini_name).write_text(
            f'[Mod]\nid={name}\n'
            f'[TextureOverride_0]\ntarget.path=assets/actor_{char_tok}_body\n',
            encoding='utf-8',
        )
        return mod

    def test_persisted_cache_hit_invalidation_force_and_corrupt_recovery(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            data_root = root / 'data'
            plugin = root / 'plugin'
            mod_a = self._make_mod(plugin / 'mods', 'ModA', active=True, char_tok='ardelia')
            (mod_a / 'preview.jpg').write_bytes(b'jpgdata')

            # 1. Initial scan writes library-scan-meta-v1.json
            res1 = scanner.scan_eff_library(REPO, plugin, force=False, data_root=data_root)
            self.assertEqual(len(res1['entries']), 1)
            self.assertEqual(res1['entries'][0]['char_id'], 'ardelia')
            self.assertTrue(res1['entries'][0]['preview_path'].endswith('preview.jpg'))
            cache_file = data_root / Work.CACHE / 'library-scan-meta-v1.json'
            self.assertTrue(cache_file.is_file())

            # 2. Simulate cold restart: clear in-memory cache and re-scan -> must load from disk and skip folder walk
            scanner.invalidate_library_cache()
            with mock.patch.object(
                scanner,
                '_scan_folder_fast_with_preview',
                side_effect=AssertionError('persisted cache should have been hit'),
            ):
                res2 = scanner.scan_eff_library(REPO, plugin, force=False, data_root=data_root)
            self.assertEqual(len(res2['entries']), 1)
            self.assertEqual(res2['entries'][0]['char_id'], 'ardelia')
            self.assertEqual(res2['entries'][0]['preview_path'], res1['entries'][0]['preview_path'])

            # 3. force=True bypasses cache
            with mock.patch.object(
                scanner,
                '_scan_folder_fast_with_preview',
                wraps=scanner._scan_folder_fast_with_preview,
            ) as spy_walk:
                scanner.scan_eff_library(REPO, plugin, force=True, data_root=data_root)
                self.assertEqual(spy_walk.call_count, 1)

            # 4. Modifying mod.ini invalidates persisted cache entry
            ini = mod_a / 'mod.ini'
            ini.write_text(
                '[Mod]\nid=ModA\n[TextureOverride_0]\ntarget.path=assets/actor_zhuangfy_body\n',
                encoding='utf-8',
            )
            os.utime(ini, (ini.stat().st_atime + 2, ini.stat().st_mtime + 2))
            scanner.invalidate_library_cache()
            res3 = scanner.scan_eff_library(REPO, plugin, force=False, data_root=data_root)
            self.assertEqual(res3['entries'][0]['char_id'], 'zhuangfangyi')

            # 5. Corrupt JSON cache is gracefully ignored and rewritten
            cache_file.write_text('{corrupt json!!!', encoding='utf-8')
            scanner.invalidate_library_cache()
            res4 = scanner.scan_eff_library(REPO, plugin, force=False, data_root=data_root)
            self.assertEqual(res4['entries'][0]['char_id'], 'zhuangfangyi')
            repaired = json.loads(cache_file.read_text(encoding='utf-8'))
            self.assertEqual(repaired['version'], 1)

    def test_switch_count_fast_guard_and_regex(self) -> None:
        self.assertEqual(scanner._switch_count('[Mod]\nid=x\n[KeyOther]\nkey=A\n'), 0)
        self.assertEqual(
            scanner._switch_count('[Mod]\n[KeySwitch0]\nkey=1\n[KeySwitch12]\nkey=2\n; [KeySwitch3]\n'),
            2,
        )

    def test_detect_mod_folder_char_avoids_walk_and_switch_count(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            plugin = root / 'plugin'
            mod_m = self._make_mod(plugin / 'mods', 'ManifestMod', char_tok='ardelia')
            (mod_m / '.eff-studio-export.json').write_text(
                json.dumps({'character': 'zhuangfangyi_ult'}), encoding='utf-8'
            )
            mod_i = self._make_mod(plugin / 'mods', 'IniMod', char_tok='ardelia')

            with (
                mock.patch.object(scanner, 'find_mod_inis', side_effect=AssertionError('must not walk')),
                mock.patch.object(scanner, '_switch_count', side_effect=AssertionError('must not count switches')),
            ):
                self.assertEqual(scanner.detect_mod_folder_char(REPO, mod_m), 'zhuangfangyi_ult')
                self.assertEqual(scanner.detect_mod_folder_char(REPO, mod_i), 'ardelia')

    def test_activation_hoists_ignored_folders_once_and_transfers_cache(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            data_root = root / 'data'
            plugin = root / 'plugin'
            self._make_mod(plugin / 'mods', 'Active1', active=True, char_tok='ardelia')
            self._make_mod(plugin / 'mods', 'Active2', active=True, char_tok='zhuangfy')
            self._make_mod(plugin / 'mod_library', 'Arch1', active=False, char_tok='ardelia')

            # Warm cache first
            scanner.scan_eff_library(REPO, plugin, force=False, data_root=data_root)
            from studio.core.mod_library import prefs as prefs_mod

            with mock.patch.object(
                activation, 'list_ignored_folders', wraps=prefs_mod.list_ignored_folders
            ) as spy_ignored:
                activation.archive_mods_to_library(
                    REPO, plugin, ['Active1', 'Active2'], data_root=data_root
                )
                self.assertEqual(spy_ignored.call_count, 1)

            # Both moved entries should have transferred cache entries at mod_library/*
            self.assertIn(str((plugin / 'mod_library' / 'Active1').resolve()), scanner._FOLDER_META_CACHE)
            self.assertIn(str((plugin / 'mod_library' / 'Active2').resolve()), scanner._FOLDER_META_CACHE)
            self.assertNotIn(str((plugin / 'mods' / 'Active1').resolve()), scanner._FOLDER_META_CACHE)

            # Activating Arch1 must hoist ignored list ONCE across target + mutex loop
            with mock.patch.object(
                activation, 'list_ignored_folders', wraps=prefs_mod.list_ignored_folders
            ) as spy_ignored:
                activation.activate_mod_in_library(
                    REPO, plugin, 'Arch1', data_root=data_root
                )
                self.assertEqual(spy_ignored.call_count, 1)
            self.assertIn(str((plugin / 'mods' / 'Arch1').resolve()), scanner._FOLDER_META_CACHE)

    def test_service_skips_thread_pool_when_all_thumbnails_exist(self) -> None:
        from tests.ecosystems.context import make_context

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            plugin = root / 'plugin'
            data_root = root / 'data'
            mod = self._make_mod(plugin / 'mods', 'ThumbMod')
            from PIL import Image

            Image.new('RGB', (32, 32), (10, 20, 30)).save(mod / 'preview.jpg', 'JPEG')
            ctx = make_context(data_root, {'game_dir': str(root)})

            # First scan generates the thumbnail
            res1 = service.scan_eff_library(ctx, {'force': False})
            self.assertIsNotNone(res1['entries'][0]['preview'])
            self.assertIsNotNone(res1['entries'][0]['previewFull'])

            # Second scan sees thumbnail in single os.scandir and must not create ThreadPoolExecutor
            with mock.patch.object(
                service, 'ThreadPoolExecutor', side_effect=AssertionError('pool should be skipped')
            ):
                res2 = service.scan_eff_library(ctx, {'force': False})
            self.assertEqual(res2['entries'][0]['preview'], res1['entries'][0]['preview'])
            self.assertEqual(res2['entries'][0]['previewFull'], res1['entries'][0]['previewFull'])

    def test_efmi_scan_discovers_enabled_and_disabled_mods(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            on_dir = base / 'HeroMod'
            on_dir.mkdir()
            (on_dir / 'hero.ini').write_text(
                '[TextureOverride_Body]\ndrawindexed = 10, 0, 0\nvb0 = ResourceVB0\n',
                encoding='utf-8',
            )
            off_dir = base / 'DISABLED_Group' / 'AltMod'
            off_dir.mkdir(parents=True)
            (off_dir / 'alt.ini').write_text(
                '[TextureOverride_Body]\ndrawindexed = 10, 0, 0\nib = ResourceIB\n',
                encoding='utf-8',
            )
            (off_dir / 'orfix.ini').write_text(
                '[TextureOverride_Fix]\ndrawindexed = 1, 0, 0\n',
                encoding='utf-8',
            )
            found = scan_efmi_mods_dir(base, include_disabled=True)
            by_folder = {m['folder_name']: m for m in found}
            self.assertEqual(set(by_folder), {'HeroMod', 'AltMod'})
            self.assertTrue(by_folder['HeroMod']['enabled'])
            self.assertTrue(by_folder['AltMod']['disabled'])
            self.assertEqual(by_folder['AltMod']['ini'], 'alt.ini')


if __name__ == '__main__':
    unittest.main()
