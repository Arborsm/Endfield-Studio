"""Tests for converter milestones, EFMI source archive, mod metadata ledger, and detail/batch RPCs."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import time
import unittest
import zipfile

from studio.core.export_manifest import (
    CURRENT_CONVERTER_REV,
    compute_efmi_fingerprint,
    effective_converter_rev,
    export_status_from_manifest,
    missed_converter_milestones,
    write_export_manifest,
)
from studio.core.mod_library.meta_store import (
    ensure_imported_at_batch,
    get_mod_meta,
    logical_mod_key,
    record_mod_import,
    rename_mod_meta,
    resolve_efmi_source,
    update_mod_meta,
)
from studio.core.mod_library.source_archive import (
    archive_efmi_source_file,
    clear_source_archive,
    enforce_source_archive_quota,
    find_archived_source,
    remove_archived_source,
    source_archive_summary,
)


class ConverterMilestonesTests(unittest.TestCase):
    def test_legacy_studio_version_infers_missed_milestones(self) -> None:
        legacy = {
            'export_format_version': 1,
            'studio_version': '1.7.2',
            'exported_at': '2026-12-27 10:00:00',
        }
        self.assertEqual(effective_converter_rev(legacy), 0)
        missed = missed_converter_milestones(legacy, lang='zh-CN')
        self.assertEqual(len(missed), CURRENT_CONVERTER_REV)
        status = export_status_from_manifest(legacy, lang='zh-CN')
        self.assertEqual(status['state'], 'upgrade_available')
        self.assertEqual(status['severity'], 'upgrade')

        # Dismissing up to current rev clears the notice cleanly.
        dismissed_status = export_status_from_manifest(
            legacy, dismissed_rev=CURRENT_CONVERTER_REV, lang='zh-CN'
        )
        self.assertEqual(dismissed_status['state'], 'current')
        self.assertEqual(dismissed_status['severity'], '')
        self.assertEqual(dismissed_status['missed_milestones'], [])

    def test_current_manifest_has_no_missed_milestones(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pkg = Path(td)
            write_export_manifest(
                pkg,
                character='chen',
                imported_at='2026-12-20 08:00:00',
                source_info={'efmi_name': 'ChenMod', 'origin': 'local_dir'},
                convert_options={'textureTier': 'smart', 'autoLod': True},
                features=['physics', 'switches'],
            )
            mf = json.loads((pkg / '.eff-studio-export.json').read_text(encoding='utf-8'))
            self.assertEqual(mf['converter_rev'], CURRENT_CONVERTER_REV)
            self.assertEqual(mf['imported_at'], '2026-12-20 08:00:00')
            self.assertEqual(mf['features'], ['physics', 'switches'])
            status = export_status_from_manifest(mf)
            self.assertEqual(status['state'], 'current')
            self.assertEqual(status['missed_milestones'], [])

    def test_third_party_mod_without_manifest_never_warns(self) -> None:
        status = export_status_from_manifest(None)
        self.assertEqual(status['state'], 'unknown')
        self.assertEqual(status['severity'], '')
        self.assertEqual(status['missed_milestones'], [])


class SourceArchiveTests(unittest.TestCase):
    def _make_zip(self, path: Path, payload: bytes) -> Path:
        with zipfile.ZipFile(path, 'w', compression=zipfile.ZIP_STORED) as zf:
            zf.writestr('mod/chen.ini', payload)
        return path

    def test_archive_dedupe_smart_lru_eviction_and_quota(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            data_root = root / 'data'
            src_dir = root / 'src'
            src_dir.mkdir()

            gb_zip = self._make_zip(src_dir / 'gb_mod.zip', b'A' * (400 * 1024))
            local_zip = self._make_zip(src_dir / 'local_mod.zip', b'B' * (400 * 1024))
            new_zip = self._make_zip(src_dir / 'new_mod.zip', b'C' * (400 * 1024))

            # Cap ~0.00095 GiB (~1 MB) so storing 3 x ~400 KB files triggers eviction of 1 entry.
            cap_gb = (950 * 1024) / (1024 ** 3)
            settings = {'efmi_source_archive_max_gb': cap_gb}

            # Local archive added earlier than GB archive, yet GB archive should be evicted first.
            e_local = archive_efmi_source_file(
                data_root, local_zip, mod_name='LocalMod', fingerprint='fp_local', settings=settings
            )
            self.assertIsNotNone(e_local)
            time.sleep(0.02)
            e_gb = archive_efmi_source_file(
                data_root, gb_zip, mod_name='GbMod', fingerprint='fp_gb', gb_mod_id=12345, settings=settings
            )
            self.assertIsNotNone(e_gb)

            # Re-archiving identical file reuses existing archive id without duplication.
            e_local_dup = archive_efmi_source_file(
                data_root, local_zip, mod_name='LocalMod', fingerprint='fp_local', settings=settings
            )
            self.assertEqual(e_local_dup['id'], e_local['id'])

            # Adding a third ~400 KB archive exceeds the ~950 KB cap and evicts GB entry first.
            e_new = archive_efmi_source_file(
                data_root, new_zip, mod_name='NewMod', fingerprint='fp_new', settings=settings
            )
            self.assertIsNotNone(e_new)
            self.assertIsNone(find_archived_source(data_root, archive_id=e_gb['id']))
            self.assertIsNotNone(find_archived_source(data_root, archive_id=e_local['id']))
            self.assertIsNotNone(find_archived_source(data_root, archive_id=e_new['id']))

            # Remove one entry and verify summary updates.
            rem = remove_archived_source(data_root, e_local['id'])
            self.assertTrue(rem['removed'])
            summary = source_archive_summary(data_root, settings)
            self.assertEqual(summary['count'], 1)

            # Disabling quota (0) clears remaining entries.
            enforce_source_archive_quota(data_root, {'efmi_source_archive_max_gb': 0})
            self.assertEqual(source_archive_summary(data_root, {'efmi_source_archive_max_gb': 0})['count'], 0)
            self.assertEqual(clear_source_archive(data_root)['cleared'], 0)


class MetaStoreAndSourceResolutionTests(unittest.TestCase):
    def test_logical_key_survives_eff_archive_and_efmi_disabled_toggle(self) -> None:
        k1 = logical_mod_key('eff', r'C:\Game\plugin\mods\MyMod')
        k2 = logical_mod_key('eff', r'C:\Game\plugin\mod_library\MyMod')
        k3 = logical_mod_key('eff', r'C:\Game\plugin\disabled_mods\MyMod')
        self.assertEqual(k1, k2)
        self.assertEqual(k2, k3)

        e1 = logical_mod_key('efmi', r'C:\XXMI\Mods\ChenSkin')
        e2 = logical_mod_key('efmi', r'C:\XXMI\Mods\DISABLED ChenSkin')
        self.assertEqual(e1, e2)

    def test_import_backfill_notes_rename_and_four_tier_source_resolution(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            data_root = root / 'data'
            efmi_root = root / 'efmi_mods'
            efmi_mod = efmi_root / 'DISABLED ChenDress'
            efmi_mod.mkdir(parents=True)
            (efmi_mod / 'chen.ini').write_text(
                '[TextureOverrideComponent0]\n'
                'hash = 12345678\n'
                'vb0 = ResourceVB0\n'
                'ib = ResourceIB\n'
                'drawindexed = 3, 0, 0\n'
                '[ResourceVB0]\n'
                'type = Buffer\n'
                'stride = 40\n'
                'filename = test.vb\n'
                '[ResourceIB]\n'
                'type = Buffer\n'
                'format = DXGI_FORMAT_R32_UINT\n'
                'filename = test.ib\n',
                encoding='utf-8',
            )
            (efmi_mod / 'test.vb').write_bytes(b'\x00' * 120)
            (efmi_mod / 'test.ib').write_bytes(b'\x00' * 12)
            fp = compute_efmi_fingerprint(efmi_mod)
            self.assertTrue(len(fp) == 16)

            eff_path = root / 'plugin' / 'mods' / 'ChenDress'
            eff_path.mkdir(parents=True)
            record_mod_import(data_root, 'eff', eff_path, origin='converted', imported_at=1700000000.0)
            update_mod_meta(data_root, 'eff', str(eff_path), {
                'note': 'favorite dress',
                'tags': ['fav', 'clean'],
                'dismissedConverterRev': 2,
            })

            # Batch backfill must preserve existing imported_at instead of overwriting it.
            batch = ensure_imported_at_batch(data_root, [{
                'ecosystem': 'eff',
                'path': str(eff_path),
                'manifest_exported_at': '2026-12-30 01:00:00',
            }])
            k = logical_mod_key('eff', str(eff_path))
            self.assertEqual(batch[k]['imported_at'], 1700000000.0)

            # Rename migrates note, tags, and imported_at.
            new_eff = root / 'plugin' / 'mods' / 'ChenDressV2'
            rename_mod_meta(data_root, 'eff', eff_path, new_eff)
            migrated = get_mod_meta(data_root, 'eff', str(new_eff))
            self.assertEqual(migrated['note'], 'favorite dress')
            self.assertEqual(migrated['imported_at'], 1700000000.0)

            # Tier 1: DISABLED-prefix tolerance on recorded original path.
            res1 = resolve_efmi_source(
                data_root,
                manifest={'source': {'efmi_path': str(efmi_root / 'ChenDress'), 'efmi_name': 'ChenDress'}},
                meta=migrated,
            )
            self.assertEqual(res1['status'], 'available')
            self.assertTrue(res1['canOneClickReconvert'])

            # Tier 3: moved into EFMI library, matched by fingerprint.
            res3 = resolve_efmi_source(
                data_root,
                manifest={'source': {'efmi_path': str(root / 'gone'), 'efmi_fingerprint': fp}},
                meta={},
                efmi_mods_dir=efmi_root,
                scan_efmi_library_fallback=True,
            )
            self.assertEqual(res3['status'], 'efmi_library')
            self.assertTrue(res3['canOneClickReconvert'])

            # Tier 4: GameBanana fallback when local source is gone.
            res4 = resolve_efmi_source(
                data_root,
                manifest={'source': {'efmi_path': str(root / 'gone'), 'gb_mod_id': 987654}},
                meta={},
                scan_efmi_library_fallback=False,
            )
            self.assertEqual(res4['status'], 'gamebanana')
            self.assertFalse(res4['canOneClickReconvert'])
            self.assertEqual(res4['gbUrl'], 'https://gamebanana.com/mods/987654')


if __name__ == '__main__':
    unittest.main()
