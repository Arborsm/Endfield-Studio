"""Regression tests for upstream adaptations (BEM v4.4+, EFF v2.0.39–v2.0.41, EFF-blender 7a27cd4)."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock
import zipfile

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from studio.core.mod_library.activation import deactivate_mod_to_library, delete_eff_mod
from studio.core.mod_library.junctions import (
    read_allow_mod_junctions,
    set_allow_mod_junctions,
)
from studio.core.mod_library.scanner import scan_eff_library
from studio.ecosystems.bem.converter import _pack_bem_package_preview, write_bem_binary
from studio.ecosystems.bem.reader import read_bem_summary
from studio.pipeline.blender.export.textures import activate_material_alpha_cutout
from studio.pipeline.efmi.ini_rules import emit_interaction_pull_rules
from studio.pipeline.efmi.ini_parser import parse_ini
from studio.workshop.composer import _compile_workshop_sections
from studio.workshop.importer import import_existing_effects_from_ini

_TINY_PNG = (
    b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01'
    b'\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc`\x00\x00'
    b'\x00\x02\x00\x01\xe5\'\xde\xfc\x00\x00\x00\x00IEND\xaeB`\x82'
)


class _DummyPool:
    def __init__(self) -> None:
        self.payloads: list[bytes] = []

    def add(self, data: bytes) -> int:
        self.payloads.append(data)
        return len(self.payloads) - 1


class BemV44PreviewAndUiTests(unittest.TestCase):
    def test_binary_top_level_preview_zero_and_web_ui(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            mod_dir = root / 'src-mod'
            mod_dir.mkdir()
            (mod_dir / 'preview.png').write_bytes(_TINY_PNG)

            pool = _DummyPool()
            manifest = {
                'schema': 1,
                'package_id': 'demo-v44',
                'name': 'Demo v4.4',
                'author': 'Test',
                'version': '1.0',
                'required_capabilities': ['fixed-appearances'],
                'target': {'character_id': 'chr_0025_ardelia', 'components': []},
                'meshes': [],
                'textures': [],
                'appearances': [{'id': 'default', 'name': 'Default', 'components': []}],
            }
            self.assertTrue(_pack_bem_package_preview(mod_dir, manifest, pool))
            self.assertEqual(manifest['preview'], 0)
            self.assertNotIn('preview', manifest['appearances'][0])
            self.assertNotIn('preview', manifest['required_capabilities'])

            # Add an optional web UI zip payload index.
            ui_pid = pool.add(b'PK\x03\x04dummy-ui')
            manifest['ui'] = ui_pid

            bem_file = root / 'demo.bem'
            write_bem_binary(bem_file, manifest, pool.payloads, minor=0, validate=False)

            summary = read_bem_summary(bem_file, include_preview_bytes=True)
            self.assertTrue(summary['has_preview'])
            self.assertTrue(summary['has_web_ui'])
            self.assertEqual(summary['preview_bytes'], _TINY_PNG)

    def test_bem_zip_root_preview_png_and_ui_index(self):
        with tempfile.TemporaryDirectory() as td:
            zpath = Path(td) / 'demo_zip.zip'
            manifest = {
                'schema': 1,
                'package_id': 'demo-zip',
                'name': 'Demo ZIP',
                'format_version': '1.5',
                'target': {'character_id': 'chr_0025_ardelia', 'components': []},
                'meshes': [],
                'textures': [],
                'appearances': [{'id': 'default', 'name': 'Default', 'components': []}],
            }
            with zipfile.ZipFile(zpath, 'w') as zf:
                zf.writestr('manifest.json', json.dumps(manifest))
                zf.writestr('payloads/0000.bin', b'\x00\x01\x02\x03')
                zf.writestr('preview.png', _TINY_PNG)
                zf.writestr('ui/index.html', '<html><body>Custom Page</body></html>')

            summary = read_bem_summary(zpath, include_preview_bytes=True)
            self.assertTrue(summary['has_preview'])
            self.assertTrue(summary['has_web_ui'])
            self.assertEqual(summary['preview_bytes'], _TINY_PNG)


class EffV2039InteractSyntaxTests(unittest.TestCase):
    def test_efmi_pipeline_emits_v2039_early_cull_and_open_world_fields(self):
        with tempfile.TemporaryDirectory() as td:
            pkg_dir = Path(td)
            ini = pkg_dir / 'mod.ini'
            ini.write_text('[Mod]\nformat=3\nid=demo\nscript_version=3\n', encoding='utf-8')
            report = {
                'interactions': [
                    {
                        'kind': '3d_mouse_drag_compute',
                        'region': 'chest',
                        'spring_params': {'stiffness': 160, 'damping': 14},
                    }
                ]
            }
            res = emit_interaction_pull_rules(
                pkg_dir,
                report,
                official_bone_paths=['Root/Bip001_Spine2/L_breast_01_jnt', 'Root/Bip001_Spine2/R_breast_01_jnt'],
            )
            self.assertEqual(len(res['interacts']), 2)
            txt = ini.read_text(encoding='utf-8')
            self.assertIn('cursor_mode=cursor', txt)
            self.assertIn('allow_in=world, ui', txt)
            self.assertIn('block_over_ui=false', txt)
            self.assertIn('max_hit_distance=8.0', txt)
            self.assertIn('when=!game.in_combat', txt)
            self.assertNotIn('require_cursor=true', txt)

    def test_workshop_interact_roundtrip_with_side_button_and_crosshair(self):
        spec = {
            'interacts': [
                {
                    'id': 'HeadPat',
                    'label': 'Head Pat',
                    'enabled': True,
                    'scope': 'mod',
                    'shape': 'sphere',
                    'bone': 'Bip001_Head',
                    'offset': [0, 0.08, 0],
                    'radius': 0.14,
                    'button': 'left',
                    'triggerKey': 'MOUSE4',
                    'cursorMode': 'any',
                    'allowIn': 'world',
                    'blockOverUi': 'false',
                    'maxHitDistance': 6.0,
                    'dragSensitivity': 1.5,
                    'disableInCombat': True,
                    'capture': 'drag',
                    'dragSpace': 'actor',
                    'maxDistance': 0.2,
                    'springStiffness': 150,
                    'springDamping': 18,
                    'strokeDecay': 1.0,
                    'pullEnabled': True,
                    'pullTargetBone': 'Bip001_Head',
                    'pullMode': 'rotate',
                    'pullMaxAngle': 24,
                    'pullMaxTranslate': 0.05,
                    'pullWeight': 1.0,
                }
            ]
        }
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            compiled = _compile_workshop_sections(
                td_path,
                spec,
                {'parts': [], 'materials': []},
                write_files=False,
            )
            composed = '\n'.join(compiled['blocks'])
            self.assertIn('key=MOUSE4', composed)
            self.assertNotIn('button=left', composed)
            self.assertIn('cursor_mode=any', composed)
            self.assertIn('allow_in=world', composed)
            self.assertIn('max_hit_distance=6.0', composed)
            self.assertIn('drag_sensitivity=1.50', composed)
            self.assertIn('when=!game.in_combat', composed)

            ini_file = td_path / 'mod.ini'
            ini_file.write_text(composed, encoding='utf-8')
            _, sections = parse_ini(ini_file)
            imported = import_existing_effects_from_ini(sections, [])
        self.assertIsNotNone(imported)
        assert imported is not None
        self.assertEqual(len(imported['interacts']), 1)
        it = imported['interacts'][0]
        self.assertEqual(it['triggerKey'], 'MOUSE4')
        self.assertEqual(it['cursorMode'], 'any')
        self.assertEqual(it['allowIn'], 'world')
        self.assertAlmostEqual(it['maxHitDistance'], 6.0, places=2)
        self.assertAlmostEqual(it['dragSensitivity'], 1.5, places=2)
        self.assertTrue(it['disableInCombat'])


class RenderQueuePreservationTests(unittest.TestCase):
    def test_baked_alpha_test_preserves_queue_on_already_cutout_material(self):
        already_cutout_mat = {
            'eiem_float._SurfaceType': '0',
            'eiem_float._EnableAlphaTest': '1',
            'eiem_render_queue': '2460',
        }
        activate_material_alpha_cutout(already_cutout_mat, Path('/tmp/baked.dds'))
        self.assertEqual(already_cutout_mat['eiem_render_queue'], '2460')

        opaque_mat = {
            'eiem_float._SurfaceType': '0',
            'eiem_float._EnableAlphaTest': '0',
        }
        activate_material_alpha_cutout(opaque_mat, Path('/tmp/baked.dds'))
        self.assertEqual(opaque_mat['eiem_render_queue'], '2450')
        self.assertEqual(opaque_mat['eiem_float._AlphaClipThreshold'], '0.5')


class EffV2041ModJunctionTests(unittest.TestCase):
    def test_eff_ini_allow_mod_junctions_roundtrip_preserves_other_sections(self):
        with tempfile.TemporaryDirectory() as td:
            plugin_dir = Path(td) / 'plugin'
            plugin_dir.mkdir()
            ini = plugin_dir / 'eff.ini'
            ini.write_text(
                '; user config\n[General]\nhotkey=F10\n',
                encoding='utf-8',
            )
            self.assertFalse(read_allow_mod_junctions(plugin_dir))

            set_allow_mod_junctions(plugin_dir, True)
            self.assertTrue(read_allow_mod_junctions(plugin_dir))
            txt = ini.read_text(encoding='utf-8')
            self.assertIn('; user config', txt)
            self.assertIn('hotkey=F10', txt)
            self.assertIn('[Compatibility]', txt)
            self.assertIn('allow_mod_junctions=true', txt)

            set_allow_mod_junctions(plugin_dir, False)
            self.assertFalse(read_allow_mod_junctions(plugin_dir))

    def test_scanner_and_deactivate_handle_top_level_junction_safely(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            plugin_dir = root / 'plugin'
            mods_dir = plugin_dir / 'mods'
            ext_mod = root / 'external_drive' / 'MyExtMod'
            mods_dir.mkdir(parents=True)
            ext_mod.mkdir(parents=True)
            (ext_mod / 'mod.ini').write_text('[Mod]\nformat=3\nid=ext-mod\n', encoding='utf-8')
            # Create a real directory under mods/ and mock is_mod_junction to test cross-platform logic.
            link_path = mods_dir / 'MyExtMod'
            link_path.mkdir()
            (link_path / 'mod.ini').write_text('[Mod]\nformat=3\nid=ext-mod\n', encoding='utf-8')

            with (
                mock.patch(
                    'studio.core.mod_library.scanner.is_mod_junction',
                    side_effect=lambda p: Path(p) == link_path,
                ),
                mock.patch(
                    'studio.core.mod_library.scanner.resolve_mod_junction_target',
                    return_value=ext_mod,
                ),
            ):
                # Disabled by default -> junction entry skipped.
                scan_off = scan_eff_library(REPO, plugin_dir, force=True, data_root=root)
                self.assertFalse(scan_off['allow_mod_junctions'])
                self.assertEqual(scan_off['entries'], [])

                # Opt-in enabled -> junction discovered and tagged with junction_target.
                set_allow_mod_junctions(plugin_dir, True)
                scan_on = scan_eff_library(REPO, plugin_dir, force=True, data_root=root)
                self.assertTrue(scan_on['allow_mod_junctions'])
                self.assertEqual(len(scan_on['entries']), 1)
                self.assertTrue(scan_on['entries'][0]['is_junction'])
                self.assertEqual(scan_on['entries'][0]['junction_target'], str(ext_mod))

            # Deactivating/deleting a junction calls remove_mod_junction and NEVER touches ext_mod.
            with (
                mock.patch(
                    'studio.core.mod_library.activation.is_mod_junction',
                    side_effect=lambda p: Path(p) == link_path,
                ),
                mock.patch(
                    'studio.core.mod_library.activation.remove_mod_junction',
                    return_value=True,
                ) as rm_junc,
            ):
                out_name = deactivate_mod_to_library(plugin_dir, 'MyExtMod', data_root=root)
                self.assertEqual(out_name, 'MyExtMod')
                rm_junc.assert_called_once_with(link_path)
                self.assertTrue((ext_mod / 'mod.ini').is_file())

                delete_eff_mod(plugin_dir, 'MyExtMod', in_mods=True, data_root=root)
                self.assertEqual(rm_junc.call_count, 2)
                self.assertTrue((ext_mod / 'mod.ini').is_file())


if __name__ == '__main__':
    unittest.main()
