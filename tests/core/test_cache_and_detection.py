"""Regression tests for startup probe fast-path, unified official sources,
character fingerprint auto-detection, and cache lifecycle management."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from studio.core.cache_manager import (
    cache_summary,
    clear_cache_buckets,
    migrate_legacy_official_characters,
    trim_viewer_tex_cache,
)
from studio.core.characters import auto_detect_character
from studio.core.mod_library.drop import STAGED_MARKER
from studio.core.official_sources import (
    canonical_package_path,
    find_official_character_source,
    legacy_hashed_package_path,
)
from studio.deps.resolver import DependencyResolver


class TestNativeToolsFastPath(unittest.TestCase):
    def test_find_eff_native_tools_skips_legacy_scan_when_installed_locally(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            tools = root / 'dependencies' / 'eff-resources' / 'tools' / 'abc'
            (tools / 'nativepack').mkdir(parents=True)
            for name in ('eff_author_assets.dll', 'eff_author_core.dll', 'texconv.exe'):
                (tools / 'nativepack' / name).write_bytes(b'MZ')
            resolver = DependencyResolver(root, interactive=False, allow_download=False)
            with mock.patch.dict(os.environ, {'EFF_RESOURCE_ROOT': str(root / 'dependencies' / 'eff-resources')}, clear=False):
                with mock.patch('studio.deps.native_tools.legacy_toolchains', side_effect=AssertionError('should not scan legacy dirs')):
                    found = resolver.find_eff_native_tools()
            self.assertEqual(found, tools.resolve())


class TestSharedToolsOutdatedHint(unittest.TestCase):
    def _probe(self, addon_version: str, script_version, release: str = ''):
        with tempfile.TemporaryDirectory() as td:
            parent = Path(td) / 'addons' / 'EFF_Blender'
            parent.mkdir(parents=True)
            (parent / '__init__.py').write_text(
                'bl_info = {"version": (%d, %d, %d)}\n' % tuple(map(int, addon_version.split('.'))), encoding='utf-8'
            )
            for rel in ('eiem_format.py', 'eiem_native_export.py', 'nativepack/author_source.py'):
                target = parent / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text('# stub\n', encoding='utf-8')
            tools = Path(td).resolve() / 'dependencies' / 'eff-resources' / 'tools' / 'abc'
            tools.mkdir(parents=True)
            resolver = DependencyResolver(Path(td), interactive=False, allow_download=False)
            from studio.deps import native_tools
            from studio.deps.constants import EFF_MIN_NATIVE_TOOLS_VERSION
            from studio.i18n import tr
            with mock.patch.object(DependencyResolver, 'find_eff_native_tools', return_value=tools), \
                 mock.patch.object(native_tools, 'script_version', return_value=script_version), \
                 mock.patch.object(native_tools, 'installed_release', return_value=release):
                info = resolver.probe_all(explicit_addon=str(parent.parent))['shared_tools']
        sv_outdated = script_version is not None and script_version < 3
        rel_outdated = native_tools.release_is_older_than(release, EFF_MIN_NATIVE_TOOLS_VERSION)
        self.assertEqual(info['ok'], not (sv_outdated or rel_outdated))
        if sv_outdated:
            self.assertEqual(info['hint'], tr('deps.hint.shared_tools_outdated', required=3))
        elif rel_outdated:
            self.assertEqual(
                info['hint'],
                tr('deps.hint.shared_tools_release_outdated', current=release, required=EFF_MIN_NATIVE_TOOLS_VERSION),
            )
        else:
            self.assertNotEqual(info['hint'], tr('deps.hint.shared_tools_outdated', required=3))

    def test_pinned_addon_requires_script_version_3(self):
        self._probe('0.50.44', 1)
        self._probe('0.50.44', 2)
        self._probe('0.50.44', 3)
        self._probe('0.50.44', None)

    def test_shared_tools_enforces_minimum_release_floor_gracefully(self):
        self._probe('0.50.44', 3, release='v2.0.31')
        self._probe('0.50.44', None, release='v2.0.36')
        self._probe('0.50.44', 3, release='v2.0.41')
        self._probe('0.50.44', None, release='unknown')
        self._probe('0.50.44', 3, release='')


class TestOfficialSourcesUnification(unittest.TestCase):
    def test_character_prefabs_resolve_to_canonical_dir_and_weapons_stay_hashed(self):
        root = Path('/tmp/studio-test')
        chr_prefab = 'assets/beyond/dynamicassets/gameplay/actors/postmodels/characters/chr_0036_jsspsi_postmodel.prefab'
        wpn_prefab = 'assets/beyond/dynamicassets/gameplay/prefabs/weapons/wpn_sword_0001.prefab'
        self.assertEqual(
            canonical_package_path(root, chr_prefab),
            root / 'inputs' / 'eff-character-sources' / 'chr_0036_jsspsi_postmodel.eff',
        )
        self.assertEqual(
            canonical_package_path(root, wpn_prefab),
            legacy_hashed_package_path(root, wpn_prefab),
        )

    def test_find_official_character_source_falls_back_to_legacy_viewer_dir(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            prefab = 'assets/beyond/dynamicassets/gameplay/actors/postmodels/characters/chr_0036_jsspsi_postmodel.prefab'
            legacy = legacy_hashed_package_path(root, prefab)
            (legacy / 'textures').mkdir(parents=True)
            (legacy / 'mod.ini').write_text('[Mod]\n', encoding='utf-8')

            found = find_official_character_source(root, internal='chr_0036_jsspsi', actor='jsspsi')
            self.assertEqual(found, legacy.resolve())

            migrated = migrate_legacy_official_characters(root)
            self.assertEqual(migrated, 1)
            canonical = root / 'inputs' / 'eff-character-sources' / 'chr_0036_jsspsi_postmodel.eff'
            self.assertTrue((canonical / 'mod.ini').is_file())
            self.assertFalse(legacy.exists())


class TestCharacterAutoDetection(unittest.TestCase):
    def test_detects_by_static_ib_hashes_without_unpacked_eff(self):
        with tempfile.TemporaryDirectory() as td:
            mod_dir = Path(td) / 'Velvet Reverie'
            mod_dir.mkdir()
            # chr_0003_endminf verified IB hashes
            (mod_dir / 'Velvet Reverie.ini').write_text(
                '[TextureOverride0]\nhash = 638e0992\nmatch_index_count = 27615\n'
                '[TextureOverride1]\nhash = 4eabed4f\nmatch_index_count = 9000\n'
                '[TextureOverride2]\nhash = 827a29bc\nmatch_index_count = 20577\n',
                encoding='utf-8',
            )
            char_id, _reason = auto_detect_character(None, mod_dir)
            self.assertEqual(char_id, 'endminf')

    def test_crossib_classifier_ini_never_matches_rossi(self):
        with tempfile.TemporaryDirectory() as td:
            mod_dir = Path(td) / 'UnknownMod'
            mod_dir.mkdir()
            (mod_dir / 'CrossIBClassifier.ini').write_text('; helper\n', encoding='utf-8')
            (mod_dir / 'mod.ini').write_text('; empty\n', encoding='utf-8')
            char_id, _reason = auto_detect_character(None, mod_dir)
            self.assertIsNone(char_id)

    def test_zhuang_fangyi_with_space_and_ultimate_variant(self):
        with tempfile.TemporaryDirectory() as td:
            # Name with space (no hashes) -> zhuangfangyi
            spaced = Path(td) / 'Zhuang Fangyi Ink Cheongsam full ver 5.3'
            spaced.mkdir()
            (spaced / 'Zhuang Fangyi.ini').write_text('; empty\n', encoding='utf-8')
            char_id, _ = auto_detect_character(None, spaced)
            self.assertEqual(char_id, 'zhuangfangyi')

            # Ultimate variant index counts -> zhuangfangyi_ult even with overlapping face hashes
            ult = Path(td) / 'Zhuang Fangyi Ultimate1.4'
            ult.mkdir()
            ult_counts = [120, 957, 1032, 3234, 5088, 8532, 11346, 11469, 52332, 75147]
            lines = ['[TextureOverrideFace0]\nhash = fe47dc61\n', '[TextureOverrideFace1]\nhash = 0f9e1087\n']
            for idx, cnt in enumerate(ult_counts):
                lines.append(f'[TextureOverrideU{idx}]\nmatch_index_count = {cnt}\n')
            (ult / 'mod.ini').write_text('\n'.join(lines), encoding='utf-8')
            ult_id, _ = auto_detect_character(None, ult)
            self.assertEqual(ult_id, 'zhuangfangyi_ult')


class TestCacheManager(unittest.TestCase):
    def test_cache_summary_and_clear_safe_buckets(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            staged = root / 'work' / 'jobs' / 'dropped-efmi' / 'modA'
            staged.mkdir(parents=True)
            (staged / STAGED_MARKER).write_text('src.zip', encoding='utf-8')
            (staged / 'payload.bin').write_bytes(b'x' * 4096)

            official = root / 'inputs' / 'eff-character-sources' / 'chr_0004_pelica_postmodel.eff'
            official.mkdir(parents=True)
            (official / 'mod.ini').write_text('[Mod]\n', encoding='utf-8')

            protected = [root / 'work' / name / 'saved.json' for name in ('config', 'corpus', 'archive')]
            for path in protected:
                path.parent.mkdir(parents=True)
                path.write_text('keep')
            summary = cache_summary(root)
            self.assertGreaterEqual(summary['reclaimableBytes'], 4096)

            res = clear_cache_buckets(root)
            self.assertIn('dropped_efmi', res['cleared'])
            self.assertFalse((staged / 'payload.bin').exists())
            for path in protected:
                self.assertEqual(path.read_text(), 'keep')
            # Safe clean must never delete official character sources
            self.assertTrue((official / 'mod.ini').is_file())

    def test_trim_viewer_tex_cache_removes_v1_and_enforces_cap(self):
        with tempfile.TemporaryDirectory() as td:
            work = Path(td) / 'work' / 'cache' / 'textures'
            v1 = work / 'viewer-tex'
            v1.mkdir(parents=True)
            (v1 / 'old.png').write_bytes(b'0' * 100)
            v2 = work / 'viewer-tex-v2'
            v2.mkdir(parents=True)
            for idx in range(5):
                f = v2 / f'{idx}.png'
                f.write_bytes(b'1' * 1000)
                os.utime(f, (1000 + idx, 1000 + idx))

            with mock.patch('studio.core.cache_manager._LAST_TEX_TRIM', 0.0):
                removed = trim_viewer_tex_cache(v2, max_bytes=2500)
            self.assertFalse(v1.exists())
            self.assertGreaterEqual(removed, 3)


class TestPipelineOptimizations(unittest.TestCase):
    def test_numpy_crc32c_matches_scalar_on_large_unaligned_buffers(self):
        from studio.pipeline.efmi.texture_hash import _crc32c_scalar, crc32c_append

        # Test multiple lengths > 16384 (exact multiple of 4096 and unaligned tails)
        for length, seed in ((16384, 0), (20003, 0), (65537, 0x12345678)):
            payload = bytes((i * 131 + 17) & 0xFF for i in range(length))
            self.assertEqual(crc32c_append(seed, payload), _crc32c_scalar(seed, payload))

    def test_index_verified_stamp_invalidates_on_game_exe_change(self):
        from studio.cli.convert import _index_recently_verified, _record_index_verified

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            workspace = root / 'ws'
            (workspace / 'index').mkdir(parents=True)
            (workspace / 'index' / 'endfield_assets.eidx').write_bytes(b'EIDX')
            game = root / 'game'
            game.mkdir()
            exe = game / 'Endfield.exe'
            exe.write_bytes(b'MZ' + b'\x00' * 16)

            self.assertFalse(_index_recently_verified(workspace, game))
            _record_index_verified(workspace, game)
            self.assertTrue(_index_recently_verified(workspace, game))

            # Updating Endfield.exe (game update) must invalidate the stamp
            exe.write_bytes(b'MZ' + b'\x01' * 32)
            self.assertFalse(_index_recently_verified(workspace, game))


if __name__ == '__main__':
    unittest.main()
