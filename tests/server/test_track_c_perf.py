"""Tests for Track C performance optimizations: lazy RPC registry, settings/roots cache,
GameBanana TTL cache & locked throttle, single-extract drop/import, BEM/EFMI scan caches,
and batched profile apply / library drop notifications.
"""
from __future__ import annotations

import importlib
import io
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
import zipfile

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))


def _make_ctx(tmp: Path):
    from studio.server.context import ServerContext

    class _Sink(io.RawIOBase):
        def writable(self):
            return True

        def write(self, b):
            return len(b)

    ctx = ServerContext(REPO, tmp, _Sink())
    ctx.notifications = []

    def spy(method, params=None):
        ctx.notifications.append((method, params))

    ctx.notify = spy  # type: ignore[assignment]
    return ctx


class LazyRegistryTest(unittest.TestCase):
    def test_build_registry_defers_heavy_imports(self):
        script = (
            'import sys; '
            'from studio.server.methods import build_registry; '
            'reg = build_registry(); '
            'heavy = [m for m in ("studio.server.methods.eff_lod", "studio.server.methods.workshop", '
            '"studio.server.methods.ai", "studio.server.methods.texture_perf", '
            '"studio.server.methods.gamebanana", "studio.server.methods.viewer") if m in sys.modules]; '
            'assert len(reg) >= 140, len(reg); '
            'assert not heavy, f"heavy modules imported eagerly: {heavy}"; '
            'print("ok", len(reg))'
        )
        cp = subprocess.run([sys.executable, '-c', script], capture_output=True, text=True, cwd=str(REPO), timeout=30)
        self.assertEqual(cp.returncode, 0, cp.stderr or cp.stdout)
        self.assertIn('ok ', cp.stdout)

    def test_module_methods_match_actual_register_keys(self):
        from studio.server.methods import _MODULE_METHODS

        for mod_name, declared in _MODULE_METHODS.items():
            actual: dict = {}
            importlib.import_module(f'studio.server.methods.{mod_name}').register(actual)
            self.assertEqual(
                set(declared),
                set(actual.keys()),
                f'lazy registry mismatch for module {mod_name}',
            )

    def test_settings_cache_invalidates_on_merge_and_file_change(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = _make_ctx(Path(td))
            with mock.patch('studio.core.settings.load_settings', wraps=__import__('studio.core.settings', fromlist=['load_settings']).load_settings) as spy:
                s1 = ctx.settings()
                s2 = ctx.settings()
                self.assertEqual(s1, s2)
                self.assertEqual(spy.call_count, 1)
                # Mutating returned dict must not corrupt cache.
                s1['theme'] = 'mutated'
                self.assertNotEqual(ctx.settings().get('theme'), 'mutated')

                ctx.merge_settings({'theme': 'light'})
                calls_after_merge = spy.call_count
                self.assertEqual(ctx.settings().get('theme'), 'light')
                self.assertEqual(spy.call_count, calls_after_merge)

                # External file write with different size/content invalidates cache.
                settings_path = Path(td) / 'work' / 'config' / 'gui-settings.json'
                settings_path.write_text(json.dumps({'theme': 'dark', 'extra_key': '12345'}), encoding='utf-8')
                os.utime(settings_path, (time.time() + 2, time.time() + 2))
                s3 = ctx.settings()
                self.assertEqual(s3.get('theme'), 'dark')
                self.assertEqual(spy.call_count, calls_after_merge + 1)

    def test_fsroots_avoids_snapshot_on_register_dynamic_and_ref_for_path(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / 'sample'
            root.mkdir()
            f = root / 'a.png'
            f.write_bytes(b'x')
            ctx = _make_ctx(Path(td))
            with mock.patch.object(ctx, 'emit_roots'):
                rid1 = ctx.register_dynamic_root('test', root)
            with mock.patch.object(ctx.roots, 'snapshot', side_effect=AssertionError('snapshot() must not be called')):
                rid2 = ctx.register_dynamic_root('test', root)
                self.assertEqual(rid1, rid2)
                ref = ctx.roots.ref_for_path(f)
                self.assertEqual(ref, {'rootId': rid1, 'relativePath': 'a.png'})


class GameBananaCacheTest(unittest.TestCase):
    def test_feed_detail_categories_ttl_cache_and_force_bypass(self):
        from studio.server.methods import gamebanana as gb

        gb.clear_gb_cache()
        self.addCleanup(gb.clear_gb_cache)
        reg: dict = {}
        gb.register(reg)
        with tempfile.TemporaryDirectory() as td:
            ctx = _make_ctx(Path(td))
            calls = []

            def fake_get_json(path, params=None):
                calls.append((path, params))
                if path == '/Mod/Index':
                    return {'_aRecords': [], '_aMetadata': {'_nRecordCount': 0, '_nPerpage': 30, '_bIsComplete': True}}
                if path.endswith('/ProfilePage'):
                    return {'_idRow': 42, '_sModelName': 'Mod', '_sName': 'Demo'}
                return []

            with mock.patch.object(gb, '_get_json', side_effect=fake_get_json):
                reg['gb.feed'](ctx, {'page': 1, 'sort': 'default', 'categoryId': 0})
                reg['gb.feed'](ctx, {'page': 1, 'sort': 'default', 'categoryId': 0})
                self.assertEqual(len(calls), 1)
                reg['gb.feed'](ctx, {'page': 1, 'sort': 'default', 'categoryId': 0, 'force': True})
                self.assertEqual(len(calls), 2)

                reg['gb.detail'](ctx, {'id': 42, 'model': 'Mod'})
                reg['gb.detail'](ctx, {'id': 42, 'model': 'Mod'})
                self.assertEqual(len(calls), 3)
                reg['gb.detail'](ctx, {'id': 42, 'model': 'Mod', 'force': True})
                self.assertEqual(len(calls), 4)

    def test_throttle_is_thread_safe(self):
        from studio.server.methods import gamebanana as gb

        with mock.patch.object(gb, 'RATE_LIMIT_SECONDS', 0.03):
            gb._last_request_ts = 0.0
            stamps: list[float] = []
            lock = threading.Lock()

            def worker():
                gb._throttle()
                with lock:
                    stamps.append(time.monotonic())

            threads = [threading.Thread(target=worker) for _ in range(3)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=5)
            stamps.sort()
            self.assertEqual(len(stamps), 3)
            self.assertGreaterEqual(stamps[-1] - stamps[0], 0.05)


class DropAndImporterTest(unittest.TestCase):
    def test_eff_archive_drop_extracts_once_and_emits_once(self):
        from studio.server.methods import library as lib_methods

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            game_dir = root / 'game'
            (game_dir / 'plugin' / 'mods').mkdir(parents=True)
            (game_dir / 'plugin' / 'mod_library').mkdir(parents=True)
            ctx = _make_ctx(root)
            ctx.merge_settings({'game_dir': str(game_dir)})

            z1 = root / 'mod_a.zip'
            z2 = root / 'mod_b.zip'
            for zp, mod_id in ((z1, 'mod-a'), (z2, 'mod-b')):
                with zipfile.ZipFile(zp, 'w') as zf:
                    zf.writestr(f'{mod_id}/mod.ini', f'[Mod]\nformat=3\nid={mod_id}\n')

            reg: dict = {}
            lib_methods.register(reg)
            ctx.notifications.clear()

            from studio.core.mod_library import drop as drop_mod
            from studio.core.mod_library import importer as imp

            with (
                mock.patch.object(drop_mod, 'safe_extract_archive', wraps=drop_mod.safe_extract_archive) as spy_drop,
                mock.patch.object(imp, 'safe_extract_archive', wraps=imp.safe_extract_archive) as spy_imp,
            ):
                res = reg['library.drop'](ctx, {'paths': [str(z1), str(z2)]})
                self.assertEqual([o['kind'] for o in res['outcomes']], ['eff', 'eff'])
                # Each archive must be extracted only once (during classification), not twice!
                self.assertEqual(spy_drop.call_count + spy_imp.call_count, 2)

            mods_changed = [n for n in ctx.notifications if n[0] == 'mods.changed']
            self.assertEqual(len(mods_changed), 1)
            self.assertTrue((game_dir / 'plugin' / 'mod_library' / 'mod-a' / 'mod.ini.off').is_file())
            self.assertTrue((game_dir / 'plugin' / 'mod_library' / 'mod-b' / 'mod.ini.off').is_file())
            # No leftover staged wrapper folders.
            staging = root / 'inputs' / 'efmi-mods' / '_staging'
            self.assertEqual(list(staging.iterdir()), [])

    def test_7z_prefers_native_binary_before_py7zr(self):
        from studio.core.mod_library import importer as imp

        with tempfile.TemporaryDirectory() as td:
            arc = Path(td) / 'sample.7z'
            arc.write_bytes(b'7z\xbc\xaf\x27\x1c')
            out = Path(td) / 'out'
            order: list[str] = []

            def fake_ext(*_a, **_kw):
                order.append('7z')
                return True, 0, ''

            def fake_py(*_a, **_kw):
                order.append('py7zr')
                return True

            with (
                mock.patch.object(imp, '_iter_7z_candidates', return_value=[Path('7z.exe')]),
                mock.patch.object(imp, '_try_external_backend', side_effect=fake_ext),
                mock.patch.object(imp, '_extract_7z_py', side_effect=fake_py),
            ):
                imp.safe_extract_archive(arc, out)
            self.assertEqual(order, ['7z'])


class BemAndEfmiCacheTest(unittest.TestCase):
    def _make_fake_bem(self, path: Path, pkg_id: str, char_id: str = 'chr_0025_ardelia') -> None:
        meta = json.dumps({
            'id': pkg_id,
            'name': pkg_id,
            'character_id': char_id,
            'format_version': '1.0',
        }).encode('utf-8')
        path.write_bytes(b'BEM\x00' + struct.pack('<I', len(meta)) + meta)

    def test_bem_scan_cache_and_force_and_batched_profile_apply(self):
        from studio.ecosystems.bem import library as bem_lib
        from studio.core.mod_profiles import save_mod_profile
        from studio.server.methods import library as lib_methods

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bem_root = root / 'bem'
            pkg_dir = bem_root / 'packages'
            pkg_dir.mkdir(parents=True)
            f1 = pkg_dir / 'pkg_a.bem'
            f2 = pkg_dir / 'pkg_b.bem'
            self._make_fake_bem(f1, 'pkg_a')
            self._make_fake_bem(f2, 'pkg_b')

            ctx = _make_ctx(root)
            ctx.merge_settings({'bem_dir': str(bem_root)})
            bem_lib._invalidate_bem_cache()

            def fake_summary(path: Path, include_preview_bytes: bool = False):
                return {
                    'path': str(path),
                    'package_id': path.stem,
                    'name': path.stem,
                    'author': '',
                    'version': '1.0',
                    'format_version': '1.0',
                    'character_id': 'chr_0025_ardelia',
                    'capabilities': [],
                    'appearances': [],
                    'option_groups': [],
                    'parameter_count': 0,
                    'driver_count': 0,
                    'drivers': [],
                    'size_mb': 0.01,
                    'preview_bytes': None,
                }

            with mock.patch.object(bem_lib, 'read_bem_summary', side_effect=fake_summary) as spy:
                bem_lib.scan_bem_library(ctx, force=True)
                self.assertEqual(spy.call_count, 2)
                # Warm scan must hit cache and skip read_bem_summary!
                bem_lib.scan_bem_library(ctx, force=False)
                self.assertEqual(spy.call_count, 2)
                # force=True must bypass cache!
                bem_lib.scan_bem_library(ctx, force=True)
                self.assertEqual(spy.call_count, 4)

                # Disable skips peer scan (stops at matching package).
                spy.reset_mock()
                bem_lib.set_bem_mod_enabled(ctx, 'pkg_a', False)
                self.assertEqual(spy.call_count, 0)

            # Profile apply batches patch_runtime_ini into a single write and single event.
            prof = save_mod_profile(root, name='Both', ecosystem='bem', active_mods=['pkg_a', 'pkg_b'])
            reg: dict = {}
            lib_methods.register(reg)
            ctx.notifications.clear()
            with (
                mock.patch.object(bem_lib, 'read_bem_summary', side_effect=fake_summary),
                mock.patch.object(bem_lib, 'patch_runtime_ini', wraps=bem_lib.patch_runtime_ini) as spy_patch,
            ):
                res = reg['library.profiles.apply'](ctx, {'id': prof['id']})
                self.assertTrue(res['ok'])
                self.assertEqual(set(res['activated']), {'pkg_a', 'pkg_b'})
                self.assertEqual(spy_patch.call_count, 1)
            eco_changed = [n for n in ctx.notifications if n[0] == 'ecosystem.mods.changed']
            self.assertEqual(len(eco_changed), 1)

    def test_efmi_scan_cache_and_force_refresh(self):
        from studio.ecosystems.efmi import library as efmi_lib

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            mods_root = root / 'efmi-mods'
            mod_dir = mods_root / 'DemoMod'
            mod_dir.mkdir(parents=True)
            (mod_dir / 'mod.ini').write_text(
                '[TextureOverride_Component0]\nhash = deadbeef\n'
                '[CommandList_Draw_0]\ndrawindexed = 3, 0, 0\nvb0 = ResourceVB0\nib = ResourceIB\n',
                encoding='utf-8',
            )
            (mod_dir / 'mesh.buf').write_bytes(b'\x00' * 16)

            ctx = _make_ctx(root)
            ctx.merge_settings({'efmi_mods_dir': str(mods_root)})
            with mock.patch.object(efmi_lib, 'auto_detect_character', return_value=('ardelia', 'test')) as spy:
                efmi_lib.scan_efmi_library(ctx, force=True)
                self.assertEqual(spy.call_count, 1)
                efmi_lib.scan_efmi_library(ctx, force=False)
                self.assertEqual(spy.call_count, 1)
                efmi_lib.scan_efmi_library(ctx, force=True)
                self.assertEqual(spy.call_count, 2)


if __name__ == '__main__':
    unittest.main()
