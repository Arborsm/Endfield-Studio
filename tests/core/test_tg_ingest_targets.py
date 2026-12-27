"""Comprehensive unit and corpus tests for Subsystem A (ingest, targets, keys, health)."""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
from unittest import mock
import zipfile

from tests import _bootstrap  # noqa: F401
from studio.cli.convert import mod_stem as cli_mod_stem
from studio.core.characters import auto_detect_character
from studio.core.characters import list_characters
from studio.core.characters import mod_stem
from studio.core.characters import resolve_character
from studio.core.effkeys import allocate_switch_key
from studio.core.effkeys import format_eff_key_display
from studio.core.effkeys import normalize_switch_chord
from studio.core.effkeys import validate_eff_key
from studio.core.mod_library.drop import classify_and_prepare_drop
from studio.core.mod_library.efmi_scan import scan_efmi_mods_dir
from studio.core.mod_library.importer import _assert_safe_member
from studio.core.mod_library.importer import _poll_dir_growth
from studio.core.mod_library.importer import _validate_extracted_tree
from studio.core.mod_library.importer import safe_extract_archive
from studio.core.official_sources import find_official_character_source
from studio.ecosystems.eff.post_export import summarize_export_health
from studio.ecosystems.eff.source_gen import generate_eff_source
from studio.ecosystems.efmi.library import import_efmi_mod
from studio.i18n import set_language
from studio.pipeline.efmi.keymap import normalize_key_token
from studio.pipeline.efmi.keymap import split_key_chord

ROOT = Path(__file__).resolve().parents[2]
TG_DOWNLOADS = Path(r'E:\Downloads\Telegram Desktop')


class ArchiveExtractionAndSecurityTests(unittest.TestCase):
    """Verify multi-backend archive extraction and traversal/symlink defenses."""

    def test_assert_safe_member_blocks_traversal_drive_and_ads(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            for unsafe in (
                '../escape.ini',
                'sub/../../escape.ini',
                r'C:\Windows\win.ini',
                '/etc/passwd',
                r'\Windows\win.ini',
                'folder/file.txt:zone',
                'bad\x00name.txt',
            ):
                with self.assertRaises(RuntimeError, msg=unsafe):
                    _assert_safe_member(base, unsafe)
            _assert_safe_member(base, './ModFolder/mod.ini')

    def test_zip_unix_symlink_entry_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            arc = td_path / 'symlink.zip'
            with zipfile.ZipFile(arc, 'w') as zf:
                info = zipfile.ZipInfo('evil_link')
                info.external_attr = 0o120777 << 16
                zf.writestr(info, '/etc/passwd')
            out = td_path / 'out'
            with self.assertRaises(RuntimeError):
                safe_extract_archive(arc, out)

    def test_post_extract_tree_audit_rejects_symlinks(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            outside = td_path / 'outside.txt'
            outside.write_text('secret', encoding='utf-8')
            stage = td_path / 'stage'
            stage.mkdir()
            link = stage / 'sym.txt'
            try:
                os.symlink(outside, link)
            except (OSError, NotImplementedError) as exc:
                self.skipTest(f'OS symlink creation unavailable without privilege: {exc}')
            with self.assertRaises(RuntimeError):
                _validate_extracted_tree(stage)

    def test_dir_growth_monitor_drops_report_after_stop(self) -> None:
        stop = threading.Event()
        reports: list[tuple[int, int]] = []

        def slow_scan(_target: Path) -> int:
            stop.set()
            return 123

        def report(done: int, total: int) -> None:
            reports.append((done, total))

        with mock.patch('studio.core.mod_library.importer._dir_bytes', side_effect=slow_scan):
            _poll_dir_growth(Path('.'), 1000, report, stop)
        self.assertEqual(reports, [])

    def test_rar_falls_back_to_system_bsdtar_when_7z_unavailable_or_lacks_rar_dll(self) -> None:
        rar_file = TG_DOWNLOADS / '管理员 基石 v1.1.rar'
        if not rar_file.is_file():
            self.skipTest(f'Telegram RAR sample not present at {rar_file}')
        with tempfile.TemporaryDirectory() as td:
            out_default = Path(td) / 'default_extract'
            safe_extract_archive(rar_file, out_default)
            inis_default = list(out_default.rglob('*.ini'))
            self.assertTrue(inis_default)

            # Force 7-Zip candidates empty so Windows System32\tar.exe (bsdtar) handles RAR5.
            out_tar = Path(td) / 'tar_extract'
            with mock.patch(
                'studio.core.mod_library.importer._iter_7z_candidates',
                return_value=[],
            ):
                safe_extract_archive(rar_file, out_tar)
            inis_tar = list(out_tar.rglob('*.ini'))
            self.assertEqual(len(inis_tar), len(inis_default))
            det_id, _ = auto_detect_character(ROOT, inis_tar[0].parent)
            self.assertEqual(det_id, 'endminf')

    def test_external_backend_empty_output_falls_through_to_working_backend(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            src_zip = td_path / 'payload.tar'
            payload_dir = td_path / 'payload_src'
            payload_dir.mkdir()
            (payload_dir / 'hello.txt').write_text('ok', encoding='utf-8')
            sys_tar = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32' / 'tar.exe'
            if not sys_tar.is_file():
                self.skipTest('System32 tar.exe not present')
            subprocess.run(
                [str(sys_tar), '-cf', str(src_zip), '-C', str(payload_dir), 'hello.txt'],
                check=True,
            )
            fake_7z = td_path / 'fake7z.exe'
            fake_7z.write_bytes(b'MZ')

            real_try = __import__(
                'studio.core.mod_library.importer', fromlist=['_try_external_backend']
            )._try_external_backend

            def fake_try(cmd, target_dir, **kwargs):
                if Path(cmd[0]).name == 'fake7z.exe':
                    return False, 2, 'Unsupported Method'
                return real_try(cmd, target_dir, **kwargs)

            out = td_path / 'extracted'
            with (
                mock.patch(
                    'studio.core.mod_library.importer._iter_7z_candidates',
                    return_value=[fake_7z],
                ),
                mock.patch(
                    'studio.core.mod_library.importer._try_external_backend',
                    side_effect=fake_try,
                ),
            ):
                safe_extract_archive(src_zip, out)
            self.assertEqual((out / 'hello.txt').read_text(encoding='utf-8'), 'ok')


class MultiModNamespaceAndScanTests(unittest.TestCase):
    """Verify shared-namespace preservation, DISABLED scan recursion, and mod_stem."""

    def test_ancestor_controller_namespace_copied_into_split_submods(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            arc = td_path / 'DualPack.zip'
            with zipfile.ZipFile(arc, 'w') as zf:
                zf.writestr(
                    'PackRoot/SharedMenu.ini',
                    'namespace = PackShared\n'
                    '[Constants]\n'
                    'global persist $shared_toggle = 1\n'
                    '[ResourceMenuBg]\n'
                    'filename = UI/bg.png\n',
                )
                zf.writestr('PackRoot/UI/bg.png', b'\x89PNG\r\n\x1a\n' + b'\x00' * 32)
                for sub in ('SubModA', 'SubModB'):
                    zf.writestr(
                        f'PackRoot/{sub}/mod.ini',
                        '[TextureOverride_EntryPoint_Component0]\n'
                        'hash = 638e0992\n'
                        'match_index_count = 27615\n'
                        'run = CommandList_Draw_Component0\n'
                        '[CommandList_Draw_Component0]\n'
                        'ib = ref Resource_IB\n'
                        'vb0 = ref Resource_VB0\n'
                        'if $\\PackShared\\shared_toggle == 1\n'
                        '  drawindexed = 300, 0, 0\n'
                        'endif\n',
                    )

            staging = td_path / 'staging'
            kind, targets, reason = classify_and_prepare_drop(arc, staging)
            self.assertEqual(kind, 'efmi')
            self.assertEqual(reason, '')
            self.assertEqual(len(targets), 2)
            for mod_root in targets:
                shared_inis = list((mod_root / '_shared_ns').rglob('SharedMenu.ini'))
                self.assertEqual(len(shared_inis), 1)
                shared_assets = list((mod_root / '_shared_ns').rglob('bg.png'))
                self.assertEqual(len(shared_assets), 1)

    def test_sibling_character_namespace_synthesizes_pure_stub_without_draw_bleed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            arc = td_path / 'SiblingPack.zip'
            with zipfile.ZipFile(arc, 'w') as zf:
                zf.writestr(
                    'Wrapper/BaseForm/Base.ini',
                    'namespace = MySharedRig\n'
                    '[Constants]\n'
                    'global $object_guid = 245997\n'
                    'global persist $swapvar_toggle_breast = 0\n'
                    '[KeyBreast]\n'
                    'key = F6\n'
                    'type = cycle\n'
                    '$swapvar_toggle_breast = 0,1\n'
                    '[TextureOverride_EntryPoint_Component0]\n'
                    'hash = 0f9e1087\n'
                    'match_index_count = 156318\n'
                    'drawindexed = 156318, 0, 0\n',
                )
                zf.writestr(
                    'Wrapper/UltForm/mod.ini',
                    '[Constants]\n'
                    'global $object_guid = 169596\n'
                    '[TextureOverride_Component2]\n'
                    'hash = 12345678\n'
                    'match_index_count = 75147\n'
                    'if $\\MySharedRig\\swapvar_toggle_breast == 1\n'
                    '  vb0 = ref Resource_VB0_Big\n'
                    'endif\n'
                    'drawindexed = 10434, 0, 0\n',
                )

            from tests.ecosystems.context import make_context

            mods_dir = td_path / 'EFMI_Mods'
            ctx = make_context(td_path / 'data', {'efmi_mods_dir': str(mods_dir)})
            imported = import_efmi_mod(ctx, arc, explicit_dir=str(mods_dir))
            self.assertEqual(len(imported), 2)
            ult_dir = next(Path(p) for p in imported if Path(p).name == 'UltForm')
            stub = ult_dir / '_shared_ns' / 'mysharedrig_shared.ini'
            self.assertTrue(stub.is_file())
            stub_txt = stub.read_text(encoding='utf-8')
            self.assertIn('namespace = MySharedRig', stub_txt)
            self.assertIn('global persist $swapvar_toggle_breast = 0', stub_txt)
            self.assertIn('[KeyBreast]', stub_txt)
            self.assertNotIn('TextureOverride', stub_txt)
            self.assertNotIn('drawindexed', stub_txt)
            self.assertNotIn('object_guid', stub_txt)

    def test_real_zhuang_fangyi_multimod_zip_preserves_namespace(self) -> None:
        z11 = TG_DOWNLOADS / 'Zhuang Fangyi Ink Cheongsam full ver 5.3_llx4.zip'
        if not z11.is_file():
            self.skipTest(f'Archive #11 not present at {z11}')
        with tempfile.TemporaryDirectory() as td:
            kind, targets, _ = classify_and_prepare_drop(z11, Path(td) / 'staging')
            self.assertEqual(kind, 'efmi')
            self.assertEqual(len(targets), 2)
            ult_dir = next(p for p in targets if 'ultimate' in p.name.lower())
            stub = ult_dir / '_shared_ns' / 'zhuangfangyiinkcheongsam_shared.ini'
            self.assertTrue(stub.is_file())
            stub_txt = stub.read_text(encoding='utf-8')
            self.assertIn('namespace = ZhuangFangyiInkCheongsam', stub_txt)
            self.assertIn('$swapvar_toggle_breast', stub_txt)

    def test_disabled_wrappers_and_libertas_gui_folder_scan_cleanly(self) -> None:
        efmi_ini = (
            '[TextureOverride_EntryPoint_Component0]\n'
            'hash = 2eb37e43\n'
            'match_index_count = 65130\n'
            'ib = ref Resource_IB\n'
            'vb0 = ref Resource_VB0\n'
            'drawindexed = 65130, 0, 0\n'
        )
        with tempfile.TemporaryDirectory() as td:
            mods_root = Path(td) / 'Mods'
            m3 = mods_root / 'DISABLED Arcane Competitive Swimwear Mod By FengliS'
            m3.mkdir(parents=True)
            (m3 / 'mod.ini').write_text(efmi_ini, encoding='utf-8')

            m4 = (
                mods_root
                / 'DISABLED_Arcane：Libertas & Gui_Animation_llx4'
                / 'Arcane：Libertas & Gui_Animation_inkUpdate'
            )
            m4.mkdir(parents=True)
            (m4 / 'Arcane.ini').write_text(efmi_ini, encoding='utf-8')

            m5 = mods_root / 'Laevatain Red Rosa by LunarBun 1.40 FIX' / '42'
            m5.mkdir(parents=True)
            (m5 / 'mod.ini').write_text(efmi_ini, encoding='utf-8')

            found = scan_efmi_mods_dir(mods_root)
            by_path = {Path(item['path']).resolve(): item for item in found}
            self.assertIn(m3.resolve(), by_path)
            self.assertIn(m4.resolve(), by_path)
            self.assertIn(m5.resolve(), by_path)

            self.assertFalse(by_path[m3.resolve()]['enabled'])
            self.assertTrue(by_path[m3.resolve()]['disabled'])
            self.assertEqual(
                by_path[m3.resolve()]['name'],
                'Arcane Competitive Swimwear Mod By FengliS',
            )

            self.assertFalse(by_path[m4.resolve()]['enabled'])
            self.assertTrue(by_path[m4.resolve()]['disabled'])

            self.assertTrue(by_path[m5.resolve()]['enabled'])
            self.assertFalse(by_path[m5.resolve()]['disabled'])
            self.assertEqual(
                by_path[m5.resolve()]['name'],
                'Laevatain Red Rosa by LunarBun 1.40 FIX',
            )

            self.assertEqual(
                mod_stem(m5),
                'Laevatain_Red_Rosa_by_LunarBun_1.40_FIX',
            )
            self.assertEqual(cli_mod_stem(m5), mod_stem(m5))
            self.assertEqual(
                mod_stem(m3),
                'Arcane_Competitive_Swimwear_Mod_By_FengliS',
            )


class QueueIngestDuplicateTests(unittest.TestCase):
    """A recognized EFMI mod already pending in the queue is a duplicate, not unknown content."""

    def test_reingesting_same_pending_mod_reports_duplicate_not_unknown(self) -> None:
        import io

        from studio.server.context import ServerContext
        from studio.server.methods import queue as queue_methods

        efmi_ini = (
            '[TextureOverride_EntryPoint_Component0]\n'
            'hash = 2eb37e43\n'
            'match_index_count = 65130\n'
            'ib = ref Resource_IB\n'
            'vb0 = ref Resource_VB0\n'
            'drawindexed = 65130, 0, 0\n'
        )
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            mod_dir = td_path / 'DuplicateTestMod'
            mod_dir.mkdir()
            (mod_dir / 'mod.ini').write_text(efmi_ini, encoding='utf-8')
            ctx = ServerContext(ROOT, td_path / 'data', io.BytesIO())
            registry: dict = {}
            queue_methods.register(registry)
            params = {'paths': [str(mod_dir)], 'generateStudioPanel': False}

            first = registry['queue.ingest'](ctx, params)
            second = registry['queue.ingest'](ctx, params)

            self.assertEqual(len(first['added']), 1)
            self.assertIs(first['added'][0]['generateStudioPanel'], False)
            self.assertEqual(first['unknown'], [])
            self.assertEqual(len(second['added']), 0)
            self.assertEqual(second['unknown'], [])
            self.assertEqual(len(second.get('duplicates', [])), 1)
            self.assertEqual(second['duplicates'][0].get('reason'), 'already_queued')


class WeaponTargetsAndOfficialSourcesTests(unittest.TestCase):
    """Verify general weapon catalog, fingerprints, auto-detection, and source resolution."""

    def test_weapon_catalog_and_localized_names_offline(self) -> None:
        old = set_language('zh-CN')
        try:
            roster_zh = {e['id']: e for e in list_characters(ROOT)}
            self.assertIn('wpn_pistol_0008', roster_zh)
            self.assertIn('wpn_pistol_0010', roster_zh)
            self.assertEqual(roster_zh['wpn_pistol_0008']['kind'], 'weapon')
            self.assertEqual(roster_zh['wpn_pistol_0008']['display_name'], '楔子')
            self.assertEqual(roster_zh['wpn_pistol_0010']['display_name'], '艺术暴君')

            set_language('en-US')
            roster_en = {e['id']: e for e in list_characters(ROOT)}
            self.assertEqual(roster_en['wpn_pistol_0008']['display_name'], 'Wedge')
            self.assertEqual(roster_en['wpn_pistol_0010']['display_name'], 'Artzy Tyrannical')

            resolved = resolve_character(ROOT, '楔子')
            self.assertEqual(resolved['id'], 'wpn_pistol_0008')
            self.assertEqual(
                resolved['prefab'],
                'assets/beyond/dynamicassets/gameplay/prefabs/weapons/wpn_pistol_0008.prefab',
            )
        finally:
            set_language(old)

    def test_wedge_weapon_mod_auto_detects_wpn_pistol_0008(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            # Folder contains BOTH 楔子 (wpn_pistol_0008) and 艺术暴君 (wpn_pistol_0010)!
            wrapper = Path(td) / '楔子替换艺术暴君'
            mod_dir = wrapper / 'Wedge-ArtfulTyrant'
            mod_dir.mkdir(parents=True)
            (mod_dir / 'Wedge.ini').write_text(
                '[TextureOverride_EntryPoint_Component0]\n'
                'hash = b12f268d\n'
                'match_index_count = 23793\n'
                '[TextureOverride_EntryPoint_Component0_LOD0]\n'
                'hash = 9a900ab2\n'
                'match_index_count = 14490\n'
                '[TextureOverride_EntryPoint_Component0_LOD1]\n'
                'hash = 51afa4ba\n'
                'match_index_count = 5964\n'
                '[TextureOverride_ComponentSight_65e0164b]\n'
                'hash = 65e0164b\n'
                'match_index_count = 60\n',
                encoding='utf-8',
            )
            det_id, reason = auto_detect_character(ROOT, mod_dir)
            self.assertEqual(det_id, 'wpn_pistol_0008')
            self.assertTrue(reason)

            # Even a single unique IB hash on a 1-mesh weapon mod detects cleanly.
            single_dir = Path(td) / 'CustomPistolMod'
            single_dir.mkdir()
            (single_dir / 'mod.ini').write_text(
                '[TextureOverride0]\nhash = b12f268d\n',
                encoding='utf-8',
            )
            single_id, _ = auto_detect_character(ROOT, single_dir)
            self.assertEqual(single_id, 'wpn_pistol_0008')

            # Name-only replacement pattern (`A替换B`) prioritizes target `A` over skin `B`.
            name_only = Path(td) / '楔子替换艺术暴君_empty'
            name_only.mkdir()
            (name_only / 'mod.ini').write_text('; no hashes\n', encoding='utf-8')
            name_id, _ = auto_detect_character(ROOT, name_only)
            self.assertEqual(name_id, 'wpn_pistol_0008')

        z12 = TG_DOWNLOADS / '楔子替换艺术暴君.zip'
        if z12.is_file():
            with tempfile.TemporaryDirectory() as td2:
                kind, targets, _ = classify_and_prepare_drop(z12, Path(td2) / 'staging')
                self.assertEqual(kind, 'efmi')
                self.assertEqual(len(targets), 1)
                det_real, _ = auto_detect_character(ROOT, targets[0])
                self.assertEqual(det_real, 'wpn_pistol_0008')

    def test_official_source_dir_and_eff_source_vfs_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # 1. Explicit official_source_dir
            cfg_src = root / 'inputs' / 'eff-source' / 'zhuangfangyi-official'
            cfg_src.mkdir(parents=True)
            (cfg_src / 'mod.ini').write_text('[Mod]\n', encoding='utf-8')
            found_cfg = find_official_character_source(
                root,
                internal='chr_0030_zhuangfy',
                actor='zhuangfangyi',
                configured_dir='inputs/eff-source/zhuangfangyi-official',
            )
            self.assertEqual(found_cfg, cfg_src.resolve())

            # 2. VFS-tree inputs/eff-source/assets/.../<stem>.eff
            vfs_src = (
                root
                / 'inputs'
                / 'eff-source'
                / 'assets/beyond/dynamicassets/gameplay/actors/postmodels/characters'
                / 'chr_0016_laevat_postmodel.eff'
            )
            vfs_src.mkdir(parents=True)
            (vfs_src / 'mod.ini').write_text('[Mod]\n', encoding='utf-8')
            found_vfs = find_official_character_source(
                root,
                internal='chr_0016_laevat',
                actor='laevatain',
                prefab=(
                    'assets/beyond/dynamicassets/gameplay/actors/postmodels/characters/'
                    'chr_0016_laevat_postmodel.prefab'
                ),
            )
            self.assertEqual(found_vfs, vfs_src.resolve())

    def test_generate_eff_source_supports_weapon_prefab_and_autoprobes_game_dir(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            fake_game = td_path / 'EndfieldGame'
            (fake_game / 'Endfield_Data').mkdir(parents=True)
            (fake_game / 'Endfield.exe').write_bytes(b'MZ')
            fake_as = td_path / 'AnimeStudio.GUI.exe'
            fake_as.write_bytes(b'MZ')
            ws = td_path / 'ws'
            (ws / 'index').mkdir(parents=True)
            (ws / 'index' / 'endfield_assets.eidx').write_bytes(b'EIDX')

            prefab = 'assets/beyond/dynamicassets/gameplay/prefabs/weapons/wpn_pistol_0008.prefab'
            target = td_path / 'out' / 'wpn_pistol_0008.eff'
            work = td_path / 'work'
            log = td_path / 'logs' / 'gen.log'

            def fake_cli_export(exe, args, log_p, dry=False, **kwargs):
                del exe, log_p, dry, kwargs
                staging_arg = Path(args[4])
                out_pkg = staging_arg / Path(prefab).with_suffix('.eff')
                out_pkg.mkdir(parents=True, exist_ok=True)
                (out_pkg / 'mod.ini').write_text('[Prefabwpn_pistol_0008_0]\n', encoding='utf-8')

            with (
                mock.patch(
                    'studio.deps.detection.DetectionMixin.detect_endfield_game_dirs',
                    return_value=[('probe', fake_game)],
                ),
                mock.patch(
                    'studio.ecosystems.eff.source_gen.load_settings',
                    return_value={'animestudio_path': str(fake_as), 'game_dir': ''},
                ),
                mock.patch(
                    'studio.ecosystems.eff.source_gen.index_recently_verified',
                    return_value=True,
                ),
                mock.patch(
                    'studio.ecosystems.eff.source_gen.pc.NATIVE_WINDOWS',
                    False,
                ),
                mock.patch(
                    'studio.ecosystems.eff.source_gen.run_windows_tool',
                    side_effect=fake_cli_export,
                ),
            ):
                produced = generate_eff_source(
                    None,
                    None,
                    prefab,
                    target,
                    work,
                    log,
                    workspace=ws,
                )
            self.assertEqual(produced, target.resolve())
            self.assertTrue((target / 'mod.ini').is_file())


class OemKeymapAndExportHealthTests(unittest.TestCase):
    """Verify complete OEM/punctuation key mapping, no_* modifiers, and .effres health counts."""

    def test_oem_and_punctuation_keys_map_to_valid_eff_chords(self) -> None:
        cases = [
            ('no_modifiers VK_OEM_MINUS', 'NUMPADMINUS'),
            ('-', 'NUMPADMINUS'),
            ('MINUS', 'NUMPADMINUS'),
            ('=', 'NUMPADPLUS'),
            ('+', 'NUMPADPLUS'),
            ('VK_OEM_PLUS', 'NUMPADPLUS'),
            ('EQUALS', 'NUMPADPLUS'),
            ('PLUS', 'NUMPADPLUS'),
            ('ctrl +', 'CTRL+NUMPADPLUS'),
            ('CTRL++', 'CTRL+NUMPADPLUS'),
            ('ctrl alt no_shift VK_OEM_PERIOD', 'CTRL+ALT+NUMPADDECIMAL'),
            ('.', 'NUMPADDECIMAL'),
            ('PERIOD', 'NUMPADDECIMAL'),
            ('no_modifiers /', '/'),
            ('shift /', 'SHIFT+/'),
            ('VK_OEM_2', '/'),
            ('`', 'TILDE'),
            ('~', 'TILDE'),
            ('VK_OEM_3', 'TILDE'),
            ('no_ctrl no_alt vk_up', 'UP'),
            ('VK_DOWN no_ctrl no_shift', 'DOWN'),
            ('no_ctrl no_Shift alt 7', 'ALT+7'),
        ]
        for raw, expected in cases:
            with self.subTest(raw=raw):
                self.assertEqual(validate_eff_key(raw), expected)

        self.assertEqual(format_eff_key_display('CTRL+ALT+NUMPADDECIMAL'), 'Ctrl+Alt+Numpad.')
        self.assertEqual(format_eff_key_display('NUMPADPLUS'), 'Numpad+')
        self.assertEqual(format_eff_key_display('NUMPADMINUS'), 'Numpad-')

    def test_oem_punctuation_keys_map_to_eff_input_keys_def_names(self) -> None:
        expected_tokens = {
            'VK_OEM_COMMA': 'COMMA',
            ',': 'COMMA',
            'COMMA': 'COMMA',
            'VK_OEM_4': 'LEFTBRACKET',
            '[': 'LEFTBRACKET',
            'VK_OEM_6': 'RIGHTBRACKET',
            ']': 'RIGHTBRACKET',
            'VK_OEM_1': 'SEMICOLON',
            ';': 'SEMICOLON',
            'VK_OEM_7': 'QUOTE',
            "'": 'QUOTE',
            'VK_OEM_5': 'BACKSLASH',
            '\\': 'BACKSLASH',
        }
        used: set[str] = set()
        for raw, canon in expected_tokens.items():
            with self.subTest(raw=raw):
                self.assertEqual(normalize_key_token(raw), canon)
                _, key = split_key_chord(f'no_modifiers {raw}')
                self.assertEqual(key, canon)
                # The canonical name is a real EFF key, so the chord validates as-is.
                self.assertEqual(validate_eff_key(normalize_switch_chord(raw)), canon)
                allocated = allocate_switch_key(raw, used, validate_eff_key)
                self.assertEqual(validate_eff_key(allocated), allocated)

    def test_summarize_export_health_counts_format3_effres_meshes_only(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pkg = Path(td) / 'demo-eff'
            (pkg / 'meshes').mkdir(parents=True)
            (pkg / 'materials').mkdir(parents=True)
            (pkg / 'textures').mkdir(parents=True)
            (pkg / 'physics').mkdir(parents=True)
            (pkg / 'mod.ini').write_text(
                '[Mod]\nformat=3\n[KeySwitch0]\nkey=F4\n[Control0]\n$a=0\n',
                encoding='utf-8',
            )
            for idx in range(5):
                (pkg / 'meshes' / f'part_{idx}.effres').write_bytes(b'EFF3')
            (pkg / 'meshes' / 'legacy_extra.mesh').write_bytes(b'EFFMESH\x00')
            # Materials and physics also use .effres in Format 3 — must NOT inflate mesh count!
            for idx in range(3):
                (pkg / 'materials' / f'mat_{idx}.effres').write_bytes(b'EFFMAT')
            (pkg / 'physics' / 'phys.effres').write_bytes(b'PHYS')
            (pkg / 'textures' / 'albedo.dds').write_bytes(b'DDS ')
            (pkg / 'preview.jpg').write_bytes(b'\xff\xd8\xff')
            (pkg / '.studio-tex-audit').mkdir()
            (pkg / '.studio-tex-audit' / 'uvg.png').write_bytes(b'overlay')
            (pkg / '.studio-tex-backup').mkdir()
            (pkg / '.studio-tex-backup' / 'old.dds').write_bytes(b'DDS ')
            (pkg / '.studio-tex-backup' / 'old.mesh').write_bytes(b'EFFMESH\x00')

            health = summarize_export_health(pkg)
            self.assertEqual(health['meshes'], 6)
            self.assertEqual(health['textures'], 1)
            self.assertEqual(health['switches'], 1)
            self.assertEqual(health['controls'], 1)
            self.assertTrue(health['hasPreview'])


if __name__ == '__main__':
    unittest.main()
