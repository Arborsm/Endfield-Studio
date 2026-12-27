"""Tests for the safe EFF texture transaction, backup and revert layer."""
from __future__ import annotations

import json
import multiprocessing as mp
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from studio.ecosystems.eff import texture_transaction as txmod
from studio.ecosystems.eff.texture_transaction import (
    AUDIT_DIR,
    JOURNAL_DIR,
    LEGACY_BACKUP_DIR,
    TEX_BACKUP_DIR,
    TEX_OPT_META_FILE,
    TRANSACTION_MANIFEST_NAME,
    ConcurrentModificationError,
    TextureTransaction,
    TextureTransactionBusy,
    TextureTransactionError,
    TextureTransactionRollbackError,
    UnsafePackageError,
    clear_transaction_backup,
    has_transaction_backup,
    revert_transaction,
)


def _write_package(root: Path, *, disabled: bool = False) -> None:
    (root / 'textures').mkdir(parents=True)
    (root / 'meshes').mkdir()
    (root / 'materials').mkdir()
    (root / 'textures' / 'a.dds').write_bytes(b'ORIG_A')
    (root / 'textures' / 'old.dds').write_bytes(b'ORIG_OLD')
    (root / 'meshes' / 'm.effres').write_bytes(b'ORIG_MESH')
    (root / 'materials' / 'x.mat').write_bytes(b'ORIG_MAT')
    ini_name = 'mod.ini.off' if disabled else 'mod.ini'
    (root / ini_name).write_text('[Mod]\nformat=3\nid=test\n', encoding='utf-8')
    (root / 'state.ini').write_text('[Values]\n$switch=1\n', encoding='utf-8')
    (root / 'credits.txt').write_text('credits', encoding='utf-8')


def _tree_bytes(path: Path) -> int:
    return sum(item.stat().st_size for item in path.rglob('*') if item.is_file())


def _manifest(root: Path) -> dict:
    return json.loads((root / TEX_BACKUP_DIR / TRANSACTION_MANIFEST_NAME).read_text('utf-8'))


def _symlink_available() -> bool:
    if not hasattr(os, 'symlink'):
        return False
    with tempfile.TemporaryDirectory() as td:
        try:
            os.symlink(Path(td) / 'target', Path(td) / 'link')
        except OSError:
            return False
    return True


def _hold_transaction_child(root: str, ready: object, release: object) -> None:
    with TextureTransaction(Path(root), backup=False, restore_original=False):
        ready.set()  # type: ignore[attr-defined]
        release.wait(10)  # type: ignore[attr-defined]


class TestTextureTransaction(unittest.TestCase):
    def test_stage_is_writable_complete_copy_without_links_or_artifacts(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / 'pkg'
            _write_package(root)
            (root / 'textures' / 'ro.dds').write_bytes(b'READONLY')
            os.chmod(root / 'textures' / 'ro.dds', 0o444)
            (root / TEX_OPT_META_FILE).write_text('{"old": true}\n', encoding='utf-8')
            (root / TEX_BACKUP_DIR / 'textures').mkdir(parents=True)
            (root / TEX_BACKUP_DIR / 'textures' / 'orig.dds').write_bytes(b'BACKUP')
            (root / AUDIT_DIR).mkdir()
            (root / AUDIT_DIR / 'old.png').write_bytes(b'AUDIT')
            (root / LEGACY_BACKUP_DIR).mkdir()
            (root / LEGACY_BACKUP_DIR / 'legacy.dds').write_bytes(b'LEGACY')
            (root / '.auto-lod.json').write_text('{}', encoding='utf-8')
            (root / '.hidden').mkdir()
            (root / '.hidden' / 'secret').write_text('no', encoding='utf-8')

            with TextureTransaction(root, backup=False, restore_original=False) as tx:
                stage = tx.stage
                self.assertNotEqual(stage, root)
                self.assertEqual(stage.name, root.name)
                self.assertEqual((stage / 'textures' / 'a.dds').read_bytes(), b'ORIG_A')
                self.assertEqual((stage / 'meshes' / 'm.effres').read_bytes(), b'ORIG_MESH')
                self.assertEqual((stage / 'materials' / 'x.mat').read_bytes(), b'ORIG_MAT')
                self.assertEqual(
                    (stage / 'mod.ini').read_text(encoding='utf-8'),
                    (root / 'mod.ini').read_text(encoding='utf-8'),
                )
                self.assertEqual(
                    (stage / 'state.ini').read_text(encoding='utf-8'),
                    (root / 'state.ini').read_text(encoding='utf-8'),
                )
                self.assertEqual((stage / 'credits.txt').read_text(encoding='utf-8'), 'credits')
                self.assertTrue((stage / '.studio-tex-opt.json').is_file())
                self.assertFalse((stage / TEX_BACKUP_DIR).exists())
                self.assertFalse((stage / LEGACY_BACKUP_DIR).exists())
                self.assertFalse((stage / AUDIT_DIR).exists())
                self.assertFalse((stage / '.auto-lod.json').exists())
                self.assertFalse((stage / '.hidden').exists())
                self.assertNotEqual(
                    (stage / 'textures' / 'a.dds').stat().st_ino,
                    (root / 'textures' / 'a.dds').stat().st_ino,
                )
                self.assertTrue((stage / 'textures' / 'ro.dds').stat().st_mode & stat.S_IWUSR)
            self.assertFalse(stage.exists())

    def test_commit_installs_managed_files_and_revert_counts_content_only(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / 'pkg'
            _write_package(root)
            state_before = (root / 'state.ini').read_bytes()
            credits_before = (root / 'credits.txt').read_bytes()

            with TextureTransaction(root, backup=True, restore_original=False) as tx:
                stage = tx.stage
                (stage / 'textures' / 'a.dds').write_bytes(b'OPT_A')
                (stage / 'textures' / 'new.dds').write_bytes(b'NEW_A')
                (stage / 'textures' / 'old.dds').unlink()
                (stage / 'meshes' / 'm.effres').write_bytes(b'OPT_MESH')
                (stage / 'materials' / 'x.mat').write_bytes(b'OPT_MAT')
                (stage / 'mod.ini').write_text('[Mod]\nformat=3\nid=opt\n', encoding='utf-8')
                (stage / '.studio-tex-opt.json').write_text('{"opt": 1}\n', encoding='utf-8')
                (stage / AUDIT_DIR).mkdir()
                (stage / AUDIT_DIR / 'new.png').write_bytes(b'NEW_AUDIT')
                (stage / 'state.ini').write_text('[Values]\n$switch=999\n', encoding='utf-8')
                (stage / 'credits.txt').write_text('changed', encoding='utf-8')
                result = tx.commit()

            self.assertTrue(result['changed'])
            self.assertEqual(result['installed'], 7)
            self.assertEqual(result['deleted'], 1)
            self.assertEqual(result['backedUp'], 5)
            self.assertEqual((root / 'textures' / 'a.dds').read_bytes(), b'OPT_A')
            self.assertEqual((root / 'textures' / 'new.dds').read_bytes(), b'NEW_A')
            self.assertFalse((root / 'textures' / 'old.dds').exists())
            self.assertEqual((root / 'meshes' / 'm.effres').read_bytes(), b'OPT_MESH')
            self.assertEqual((root / 'materials' / 'x.mat').read_bytes(), b'OPT_MAT')
            self.assertIn('id=opt', (root / 'mod.ini').read_text(encoding='utf-8'))
            self.assertEqual(
                (root / '.studio-tex-opt.json').read_text(encoding='utf-8'), '{"opt": 1}\n',
            )
            self.assertEqual((root / AUDIT_DIR / 'new.png').read_bytes(), b'NEW_AUDIT')
            self.assertEqual((root / 'state.ini').read_bytes(), state_before)
            self.assertEqual((root / 'credits.txt').read_bytes(), credits_before)
            self.assertFalse((root / JOURNAL_DIR).exists())
            self.assertTrue(has_transaction_backup(root))

            manifest = _manifest(root)
            self.assertIn('textures/a.dds', manifest['originals'])
            self.assertIn('textures/old.dds', manifest['originals'])
            self.assertIn('meshes/m.effres', manifest['originals'])
            self.assertIn('materials/x.mat', manifest['originals'])
            self.assertIn('mod.ini', manifest['originals'])
            self.assertIn('textures/new.dds', manifest['created'])
            self.assertIn('.studio-tex-opt.json', manifest['created'])
            self.assertIn(f'{AUDIT_DIR}/new.png', manifest['created'])
            self.assertFalse((root / TEX_BACKUP_DIR / '.studio-tex-opt.json').exists())

            self.assertEqual(revert_transaction(root), 5)
            self.assertEqual((root / 'textures' / 'a.dds').read_bytes(), b'ORIG_A')
            self.assertEqual((root / 'textures' / 'old.dds').read_bytes(), b'ORIG_OLD')
            self.assertEqual((root / 'meshes' / 'm.effres').read_bytes(), b'ORIG_MESH')
            self.assertEqual((root / 'materials' / 'x.mat').read_bytes(), b'ORIG_MAT')
            self.assertIn('id=test', (root / 'mod.ini').read_text(encoding='utf-8'))
            self.assertFalse((root / 'textures' / 'new.dds').exists())
            self.assertFalse((root / '.studio-tex-opt.json').exists())
            self.assertFalse((root / AUDIT_DIR / 'new.png').exists())
            self.assertEqual((root / 'state.ini').read_bytes(), state_before)
            self.assertEqual((root / 'credits.txt').read_bytes(), credits_before)
            self.assertFalse((root / TEX_BACKUP_DIR).exists())
            self.assertFalse(has_transaction_backup(root))

    def test_no_actual_changes_creates_no_backup_and_does_not_migrate_legacy(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / 'pkg'
            _write_package(root)
            (root / TEX_BACKUP_DIR / 'textures').mkdir(parents=True)
            legacy = root / TEX_BACKUP_DIR / 'textures' / 'legacy.dds'
            legacy.write_bytes(b'LEGACY')
            (root / 'textures' / '_studio_backups').mkdir()
            nested = root / 'textures' / '_studio_backups' / 'stale.dds'
            nested.write_bytes(b'STALE')
            state_before = (root / 'state.ini').read_bytes()

            with TextureTransaction(root, backup=True, restore_original=False) as tx:
                (tx.stage / 'state.ini').write_text('[Values]\n$switch=2\n', encoding='utf-8')
                (tx.stage / 'credits.txt').write_text('ignored', encoding='utf-8')
                result = tx.commit()

            self.assertFalse(result['changed'])
            self.assertIsNone(result['backup'])
            self.assertEqual((root / 'state.ini').read_bytes(), state_before)
            self.assertEqual((root / 'credits.txt').read_text(encoding='utf-8'), 'credits')
            self.assertEqual(legacy.read_bytes(), b'LEGACY')
            self.assertEqual(nested.read_bytes(), b'STALE')
            self.assertFalse((root / TEX_BACKUP_DIR / TRANSACTION_MANIFEST_NAME).exists())
            self.assertFalse((root / JOURNAL_DIR).exists())
            self.assertFalse(has_transaction_backup(root))

    def test_repeated_optimization_restores_originals_and_cleans_generated(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / 'pkg'
            _write_package(root)
            with TextureTransaction(root, backup=True, restore_original=False) as tx:
                (tx.stage / 'textures' / 'a.dds').write_bytes(b'OPT1_A')
                (tx.stage / 'textures' / 'new.dds').write_bytes(b'NEW')
                (tx.stage / 'textures' / 'old.dds').unlink()
                (tx.stage / AUDIT_DIR).mkdir()
                (tx.stage / AUDIT_DIR / 'a.png').write_bytes(b'AUD1')
                tx.commit()

            self.assertEqual((root / 'textures' / 'new.dds').read_bytes(), b'NEW')
            self.assertFalse((root / 'textures' / 'old.dds').exists())

            with TextureTransaction(root, backup=True, restore_original=True) as tx:
                stage = tx.stage
                self.assertEqual((stage / 'textures' / 'a.dds').read_bytes(), b'ORIG_A')
                self.assertEqual((stage / 'textures' / 'old.dds').read_bytes(), b'ORIG_OLD')
                self.assertFalse((stage / 'textures' / 'new.dds').exists())
                self.assertFalse((stage / AUDIT_DIR).exists())

                (stage / 'textures' / 'a.dds').write_bytes(b'OPT2_A')
                (stage / 'textures' / 'old.dds').unlink()
                (stage / AUDIT_DIR).mkdir()
                (stage / AUDIT_DIR / 'a.png').write_bytes(b'AUD2')
                result = tx.commit()

            self.assertTrue(result['changed'])
            self.assertEqual((root / 'textures' / 'a.dds').read_bytes(), b'OPT2_A')
            self.assertFalse((root / 'textures' / 'new.dds').exists())
            self.assertFalse((root / 'textures' / 'old.dds').exists())
            self.assertEqual((root / AUDIT_DIR / 'a.png').read_bytes(), b'AUD2')
            self.assertEqual(
                (root / TEX_BACKUP_DIR / 'textures' / 'old.dds').read_bytes(), b'ORIG_OLD',
            )

            self.assertEqual(revert_transaction(root), 2)
            self.assertEqual((root / 'textures' / 'a.dds').read_bytes(), b'ORIG_A')
            self.assertEqual((root / 'textures' / 'old.dds').read_bytes(), b'ORIG_OLD')
            self.assertFalse((root / 'textures' / 'new.dds').exists())
            self.assertFalse((root / AUDIT_DIR / 'a.png').exists())
            self.assertFalse((root / TEX_BACKUP_DIR).exists())

    def test_legacy_backup_revert_rebinds_disabled_manifest_and_counts_ini(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / 'pkg'
            _write_package(root, disabled=True)
            (root / 'textures' / 'a.dds').write_bytes(b'OPT_A')
            (root / 'meshes' / 'm.effres').write_bytes(b'OPT_MESH')
            (root / 'mod.ini.off').write_text('[Mod]\nformat=3\nid=opt\n', encoding='utf-8')
            (root / '.studio-tex-opt.json').write_text('{}', encoding='utf-8')
            (root / AUDIT_DIR).mkdir()
            (root / AUDIT_DIR / 'old.png').write_bytes(b'OLD_AUDIT')
            (root / TEX_BACKUP_DIR / 'textures').mkdir(parents=True)
            (root / TEX_BACKUP_DIR / 'meshes').mkdir()
            (root / TEX_BACKUP_DIR / 'textures' / 'a.dds').write_bytes(b'ORIG_A')
            (root / TEX_BACKUP_DIR / 'meshes' / 'm.effres').write_bytes(b'ORIG_MESH')
            (root / TEX_BACKUP_DIR / 'mod.ini').write_text(
                '[Mod]\nformat=3\nid=orig\n', encoding='utf-8',
            )
            self.assertFalse(has_transaction_backup(root))

            self.assertEqual(revert_transaction(root), 3)
            self.assertFalse((root / 'mod.ini').exists())
            self.assertIn('id=orig', (root / 'mod.ini.off').read_text(encoding='utf-8'))
            self.assertEqual((root / 'textures' / 'a.dds').read_bytes(), b'ORIG_A')
            self.assertEqual((root / 'meshes' / 'm.effres').read_bytes(), b'ORIG_MESH')
            self.assertFalse((root / '.studio-tex-opt.json').exists())
            self.assertEqual((root / AUDIT_DIR / 'old.png').read_bytes(), b'OLD_AUDIT')
            self.assertFalse((root / TEX_BACKUP_DIR).exists())

    def test_concurrent_live_edit_is_rejected_without_backup(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / 'pkg'
            _write_package(root)
            with TextureTransaction(root, backup=True, restore_original=False) as tx:
                (tx.stage / 'textures' / 'a.dds').write_bytes(b'OPT_A')
                (root / 'textures' / 'a.dds').write_bytes(b'EXTERNAL')
                with self.assertRaises(ConcurrentModificationError):
                    tx.commit()
            self.assertEqual((root / 'textures' / 'a.dds').read_bytes(), b'EXTERNAL')
            self.assertFalse((root / TEX_BACKUP_DIR).exists())
            self.assertFalse((root / JOURNAL_DIR).exists())

    def test_path_tricks_symlinks_and_hardlinks_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / 'pkg'
            _write_package(root)
            os.link(root / 'textures' / 'a.dds', root / 'textures' / 'b.dds')
            with self.assertRaises(UnsafePackageError):
                TextureTransaction(root, backup=False, restore_original=False).__enter__()

        if _symlink_available():
            with tempfile.TemporaryDirectory() as td:
                root = Path(td) / 'pkg'
                _write_package(root)
                outside = Path(td) / 'outside.dds'
                outside.write_bytes(b'OUTSIDE')
                os.symlink(outside, root / 'textures' / 'link.dds')
                with self.assertRaises(UnsafePackageError):
                    TextureTransaction(root, backup=False, restore_original=False).__enter__()

            with tempfile.TemporaryDirectory() as td:
                root = Path(td) / 'pkg'
                _write_package(root)
                with TextureTransaction(root, backup=False, restore_original=False) as tx:
                    (tx.stage / AUDIT_DIR).mkdir()
                    outside = Path(td) / 'outside.png'
                    outside.write_bytes(b'OUTSIDE')
                    os.symlink(outside, tx.stage / AUDIT_DIR / 'evil.png')
                    with self.assertRaises(UnsafePackageError):
                        tx.commit()
                self.assertFalse((root / AUDIT_DIR / 'evil.png').exists())

        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / 'pkg'
            _write_package(root)
            outside = Path(td) / 'escape'
            outside.write_bytes(b'SAFE')
            (root / TEX_BACKUP_DIR).mkdir()
            (root / TEX_BACKUP_DIR / TRANSACTION_MANIFEST_NAME).write_text(json.dumps({
                'version': 1,
                'originals': {'../escape': {'size': 1, 'mode': 420, 'mtimeNs': 1}},
                'created': [],
                'generated': [],
            }), encoding='utf-8')
            self.assertTrue(has_transaction_backup(root))
            with self.assertRaises(UnsafePackageError):
                revert_transaction(root)
            self.assertEqual(outside.read_bytes(), b'SAFE')

    def test_commit_failure_rolls_back_and_removes_new_backup(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / 'pkg'
            _write_package(root)
            original_apply = txmod._apply_operation
            calls: list[str] = []

            def flaky(*args: object, **kwargs: object) -> None:
                entry = args[3]
                calls.append(entry.rel)
                if len(calls) == 2:
                    raise OSError('injected apply failure')
                original_apply(*args, **kwargs)  # type: ignore[arg-type]

            with TextureTransaction(root, backup=True, restore_original=False) as tx:
                (tx.stage / 'textures' / 'a.dds').write_bytes(b'OPT_A')
                (tx.stage / 'meshes' / 'm.effres').write_bytes(b'OPT_MESH')
                with patch.object(txmod, '_apply_operation', side_effect=flaky):
                    with self.assertRaises(OSError):
                        tx.commit()

            self.assertEqual((root / 'textures' / 'a.dds').read_bytes(), b'ORIG_A')
            self.assertEqual((root / 'meshes' / 'm.effres').read_bytes(), b'ORIG_MESH')
            self.assertFalse((root / TEX_BACKUP_DIR).exists())
            self.assertFalse((root / JOURNAL_DIR).exists())

    def test_rollback_failure_keeps_journal_then_recovery_restores_live(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / 'pkg'
            _write_package(root)
            original_apply = txmod._apply_operation
            calls: list[str] = []

            def flaky_apply(*args: object, **kwargs: object) -> None:
                entry = args[3]
                calls.append(entry.rel)
                if len(calls) == 2:
                    raise OSError('injected apply failure')
                original_apply(*args, **kwargs)  # type: ignore[arg-type]

            with TextureTransaction(root, backup=True, restore_original=False) as tx:
                (tx.stage / 'textures' / 'a.dds').write_bytes(b'OPT_A')
                (tx.stage / 'meshes' / 'm.effres').write_bytes(b'OPT_MESH')
                with (
                    patch.object(txmod, '_apply_operation', side_effect=flaky_apply),
                    patch.object(txmod, '_rollback_operation', side_effect=OSError('blocked')),
                ):
                    with self.assertRaises(TextureTransactionRollbackError):
                        tx.commit()

            self.assertTrue((root / JOURNAL_DIR).exists())
            self.assertTrue((root / TEX_BACKUP_DIR / TRANSACTION_MANIFEST_NAME).exists())
            with self.assertRaises(TextureTransactionError):
                clear_transaction_backup(root)
            self.assertEqual(revert_transaction(root), 0)
            self.assertEqual((root / 'textures' / 'a.dds').read_bytes(), b'ORIG_A')
            self.assertEqual((root / 'meshes' / 'm.effres').read_bytes(), b'ORIG_MESH')
            self.assertFalse((root / JOURNAL_DIR).exists())
            self.assertFalse((root / TEX_BACKUP_DIR).exists())

    def test_disabled_package_rebinds_temp_mod_ini_to_mod_ini_off(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / 'pkg'
            _write_package(root, disabled=True)
            with TextureTransaction(root, backup=True, restore_original=False) as tx:
                (tx.stage / 'textures' / 'a.dds').write_bytes(b'OPT_A')
                (tx.stage / 'mod.ini').write_text(
                    '[Mod]\nformat=3\nid=rebound\n', encoding='utf-8',
                )
                result = tx.commit()

            self.assertTrue(result['changed'])
            self.assertFalse((root / 'mod.ini').exists())
            self.assertIn('id=rebound', (root / 'mod.ini.off').read_text(encoding='utf-8'))
            self.assertEqual((root / 'textures' / 'a.dds').read_bytes(), b'OPT_A')
            manifest = _manifest(root)
            self.assertIn('mod.ini.off', manifest['originals'])
            self.assertNotIn('mod.ini', manifest['originals'])
            self.assertFalse((root / TEX_BACKUP_DIR / 'mod.ini').exists())

            self.assertEqual(revert_transaction(root), 2)
            self.assertFalse((root / 'mod.ini').exists())
            self.assertIn('id=test', (root / 'mod.ini.off').read_text(encoding='utf-8'))
            self.assertEqual((root / 'textures' / 'a.dds').read_bytes(), b'ORIG_A')

    def test_enabled_package_rebind_from_stage_mod_ini_off_stays_enabled(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / 'pkg'
            _write_package(root)
            with TextureTransaction(root, backup=True, restore_original=False) as tx:
                (tx.stage / 'mod.ini').rename(tx.stage / 'mod.ini.off')
                (tx.stage / 'mod.ini.off').write_text(
                    '[Mod]\nformat=3\nid=rebound\n', encoding='utf-8',
                )
                result = tx.commit()

            self.assertTrue(result['changed'])
            self.assertTrue((root / 'mod.ini').is_file())
            self.assertFalse((root / 'mod.ini.off').exists())
            self.assertIn('id=rebound', (root / 'mod.ini').read_text(encoding='utf-8'))
            manifest = _manifest(root)
            self.assertIn('mod.ini', manifest['originals'])

            self.assertEqual(revert_transaction(root), 1)
            self.assertTrue((root / 'mod.ini').is_file())
            self.assertFalse((root / 'mod.ini.off').exists())
            self.assertIn('id=test', (root / 'mod.ini').read_text(encoding='utf-8'))

    def test_clear_transaction_backup_removes_new_and_legacy_and_returns_bytes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / 'pkg'
            _write_package(root)
            with TextureTransaction(root, backup=True, restore_original=False) as tx:
                (tx.stage / 'textures' / 'a.dds').write_bytes(b'OPT_A')
                tx.commit()
            (root / LEGACY_BACKUP_DIR / 'textures').mkdir(parents=True)
            (root / LEGACY_BACKUP_DIR / 'textures' / 'old.dds').write_bytes(b'LEGACY')
            expected = _tree_bytes(root / TEX_BACKUP_DIR) + _tree_bytes(root / LEGACY_BACKUP_DIR)

            self.assertEqual(clear_transaction_backup(root), expected)
            self.assertFalse((root / TEX_BACKUP_DIR).exists())
            self.assertFalse((root / LEGACY_BACKUP_DIR).exists())
            self.assertEqual((root / 'textures' / 'a.dds').read_bytes(), b'OPT_A')
            self.assertFalse(has_transaction_backup(root))

    def test_host_lock_rejects_other_processes_and_clear(self) -> None:
        methods = mp.get_all_start_methods()
        ctx = mp.get_context('fork' if 'fork' in methods else 'spawn')
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / 'pkg'
            _write_package(root)
            ready = ctx.Event()
            release = ctx.Event()
            process = ctx.Process(
                target=_hold_transaction_child, args=(str(root), ready, release),
            )
            process.start()
            try:
                self.assertTrue(ready.wait(10), 'child did not acquire the transaction lock')
                with self.assertRaises(TextureTransactionBusy):
                    TextureTransaction(root, backup=False, restore_original=False).__enter__()
                with self.assertRaises(TextureTransactionBusy):
                    clear_transaction_backup(root)
            finally:
                release.set()
                process.join(10)
            self.assertEqual(process.exitcode, 0)
            with TextureTransaction(root, backup=False, restore_original=False):
                pass
            self.assertEqual(clear_transaction_backup(root), 0)


if __name__ == '__main__':
    unittest.main()
