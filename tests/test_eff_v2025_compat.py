"""Regression tests for EFF v2.0.25 + EFF_Blender v0.50.42 (INI script v1) compatibility."""
from __future__ import annotations

from pathlib import Path
import tempfile
import unittest
from unittest import mock

import _bootstrap  # noqa: F401
from studio.core.mod_library.switches import load_eff_mod_switches, validate_eff_key_expr
import studio.core.update_checker as uc
from studio.deps import native_tools
from studio.pipeline.efmi.texture_variants import apply_texture_variants
from studio.viewer.package_descriptor import describe_package


class EffV2025CompatTests(unittest.TestCase):
    def test_native_tools_script_version_symbol_scan(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            np = root / 'nativepack'
            np.mkdir(parents=True)
            dll = np / 'eff_author_assets.dll'
            dll.write_bytes(b'MZ\x00\x00EFF_ControlProgram_Describe\x00')
            self.assertEqual(native_tools.script_version(root), 0)

            dll.write_bytes(b'MZ\x00\x00EFF_ControlProgram_Describe\x00EFF_ControlProgram_ScriptVersion\x00')
            self.assertEqual(native_tools.script_version(root), 1)

    def test_update_checker_flags_shared_tools_lacking_ini_v1(self):
        def fake_release(repo, timeout=10.0):
            tag = 'v2.0.25' if repo == 'ssice-a/EFF' else 'v1.0.0'
            return {'ok': True, 'repo': repo, 'tag': tag, 'url': '', 'published_at': '', 'notes': '', 'error': ''}

        with tempfile.TemporaryDirectory() as td:
            with (
                mock.patch.object(uc, '_fetch_latest_github_release', side_effect=fake_release),
                mock.patch.object(uc, '_fetch_eff_addon_continuous', side_effect=RuntimeError('offline')),
            ):
                old_env = {'shared_tools': {'ok': True, 'version': '', 'script_version': 0}}
                rep_old = uc.check_all_updates(Path(td), env_info=old_env, force=True)
                nt_old = next(m for m in rep_old['modules'] if m['key'] == 'shared_tools')
                self.assertTrue(nt_old['has_update'])
                self.assertEqual(nt_old['action'], 'install-shared-tools')

                new_env = {'shared_tools': {'ok': True, 'version': 'v2.0.25', 'script_version': 1}}
                rep_new = uc.check_all_updates(Path(td), env_info=new_env, force=True)
                nt_new = next(m for m in rep_new['modules'] if m['key'] == 'shared_tools')
                self.assertFalse(nt_new['has_update'])

    def test_viewer_describe_parses_ini_v1_parameters_and_multiline_rules(self):
        with tempfile.TemporaryDirectory() as td:
            pkg = Path(td) / 'v1-mod'
            pkg.mkdir(parents=True)
            (pkg / 'mod.ini').write_text(
                '# INI script v1 header comment\n'
                '[Mod]\n'
                'format=3\n'
                'id=v1-mod\n'
                'controls=ini\n'
                'script_version=1\n\n'
                '[Parameter_switch0]\n'
                'variable=$switch0\n'
                'type=int\n'
                'default=2\n'
                'min=0\n'
                'max=2\n'
                'persist=true\n\n'
                '[ParameterStrength]\n'
                'variable=$strength\n'
                'type=float\n'
                'default=0.45\n'
                'min=0\n'
                'max=1\n'
                'ui.type=slider\n'
                'label=Glow Strength\n\n'
                '[KeySwitch1]\n'
                'key=MOUSE4\n'
                'type=cycle\n'
                'label=Coat\n'
                '$switch0=0,1,2\n\n'
                '[RuleShortcut_switch0]\n'
                'on=parameter.changed($switch0)\n'
                'do=\n'
                '    if event.new == 2\n'
                '        $other = 1\n'
                '    else\n'
                '        $other = 0\n'
                '    endif\n\n'
                '[ReplaceBody]\n'
                'target.asset=S_actor_ardelia_body_01_lod0\n'
                'parts=PartCoat\n\n'
                '[PartCoat]\n'
                'visible=($switch0 == 2)\n',
                encoding='utf-8',
            )
            model = describe_package(pkg)
            self.assertEqual(model['actor'], 'ardelia')
            self.assertIn('$switch0', model['constants'])
            self.assertEqual(model['constants']['$switch0'], {'value': 2, 'persist': True})
            self.assertEqual(model['constants']['$strength'], {'value': 0.45, 'persist': False})
            self.assertEqual(len(model['keySwitches']), 1)
            self.assertEqual(model['keySwitches'][0]['key'], 'MOUSE4')
            self.assertEqual(len(model['shapeControls']), 1)
            self.assertEqual(model['shapeControls'][0]['variable'], '$strength')
            self.assertIn('Coat', model['parts'])
            self.assertEqual(model['parts']['Coat']['visible'], '($switch0 == 2)')

            sw = load_eff_mod_switches(pkg)
            self.assertEqual(len(sw['switches']), 1)
            self.assertEqual(sw['switches'][0]['key'], 'MOUSE4')

    def test_texture_variants_emits_parameter_section_under_script_v1(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            official = root / 'official.eff'
            (official / 'materials').mkdir(parents=True)
            (official / 'materials' / 'M_body.mat').write_text(
                'name=M_actor_body_01\n'
                'texture._BaseMap=TextureT_Base_0\n',
                encoding='utf-8',
            )
            (official / 'mod.ini').write_text(
                '[TextureT_Base_0]\npath=textures/T_Base.png\n'
                '[MaterialM_body]\npath=materials/M_body.mat\n',
                encoding='utf-8',
            )

            mod_src = root / 'efmi-mod'
            mod_src.mkdir(parents=True)
            (mod_src / 'base.dds').write_bytes(b'DDS ' + b'\x00' * 124)
            (mod_src / 'alt.dds').write_bytes(b'DDS ' + b'\x01' * 124)

            pkg = root / 'out-pkg'
            (pkg / 'textures').mkdir(parents=True)
            (pkg / 'mod.ini').write_text(
                '[Mod]\nformat=3\nid=demo\ncontrols=ini\nscript_version=1\n\n'
                '[Parameter_switch]\nvariable=$switch\ntype=int\ndefault=0\nmin=0\nmax=1\npersist=true\n\n'
                '[KeySwitch1]\nkey=F1\ntype=cycle\n$switch=0,1\nlabel=Top\n\n'
                '[MaterialM_body]\nsource.asset=M_actor_body_01\n\n'
                '[ReplaceBody]\nparts=PartBody\n\n'
                '[PartBody]\nmaterial=MaterialM_body\n',
                encoding='utf-8',
            )

            reports = apply_texture_variants(
                pkg,
                [{
                    'section': 'TextureT_Base_0',
                    'variable': '$color',
                    'values': [0, 1],
                    'default': 0,
                    'choices': {0: 'base.dds', 1: 'alt.dds'},
                    'key': 'F2',
                }],
                official,
                mod_src,
            )
            self.assertEqual(len(reports), 1)
            ini_text = (pkg / 'mod.ini').read_text(encoding='utf-8')
            self.assertIn('[Parameter_switch_2]', ini_text)
            self.assertIn('variable=$switch_2', ini_text)
            self.assertIn('persist=true', ini_text)

    def test_v2025_key_validator_vocabulary(self):
        self.assertEqual(validate_eff_key_expr('ctrl+MouseX1'), 'CTRL+MOUSE4')
        self.assertEqual(validate_eff_key_expr('wheelup'), 'WHEELUP')
        self.assertEqual(validate_eff_key_expr('numpadenter'), 'NUMPADENTER')
        self.assertEqual(validate_eff_key_expr('pad_l1'), 'PAD_LB')
        self.assertEqual(validate_eff_key_expr('Control+Shift+Slash'), 'CTRL+SHIFT+/')
        self.assertEqual(validate_eff_key_expr('joy_button12'), 'JOY_BUTTON12')
        self.assertEqual(validate_eff_key_expr('joy_axis1_pos'), 'JOY_AXIS1_POS')
        self.assertEqual(validate_eff_key_expr('joy_hat2_left'), 'JOY_HAT2_LEFT')
        self.assertEqual(validate_eff_key_expr('vk0x41'), 'VK65')
        self.assertIsNone(validate_eff_key_expr('JOY_BUTTON999'))
        self.assertIsNone(validate_eff_key_expr('CTRL+CTRL+F1'))
        self.assertIsNone(validate_eff_key_expr('NOT_A_KEY'))


if __name__ == '__main__':
    unittest.main()
