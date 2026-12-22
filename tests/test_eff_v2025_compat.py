"""Regression tests for EFF v2.0.37 + EFF_Blender v0.50.44 (INI script v2/v3) compatibility."""
from __future__ import annotations

import base64
import json
from pathlib import Path
import tempfile
import os
import unittest
from unittest import mock
import zlib

import _bootstrap  # noqa: F401
from studio.core.mod_library.switches import load_eff_mod_switches, validate_eff_key_expr
import studio.core.update_checker as uc
from studio.deps import native_tools
from studio.pipeline.efmi.texture_variants import apply_texture_variants
from studio.viewer.package_descriptor import describe_package, parse_eff_material_import


class EffV2025CompatTests(unittest.TestCase):
    def test_native_tools_script_version_symbol_scan(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            np = root / 'nativepack'
            np.mkdir(parents=True)
            dll = np / 'eff_author_assets.dll'
            dll.write_bytes(b'MZ\x00\x00EFF_ControlProgram_Describe\x00')
            self.assertEqual(native_tools.script_version(root), 0)

            # A DLL without the export exists and reports a real 0.
            with mock.patch.object(native_tools, '_query_script_version', return_value=0):
                self.assertEqual(native_tools.script_version(root), 0)

            # The symbol only proves the export exists, not which version it returns.
            dll.write_bytes(b'MZ\x00\x00EFF_ControlProgram_Describe\x00EFF_ControlProgram_ScriptVersion\x00')
            self.assertIsNone(native_tools.script_version(root))

            # No DLL at all.
            dll.unlink()
            self.assertEqual(native_tools.script_version(root), 0)
            self.assertEqual(native_tools.script_version(None), 0)

    def test_native_tools_script_version_asks_the_dll_before_scanning(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / 'nativepack').mkdir()
            dll = root / 'nativepack' / 'eff_author_assets.dll'
            dll.write_bytes(b'MZ\x00\x00EFF_ControlProgram_ScriptVersion\x00')

            # The DLL loads and reports the real supported INI script version; the
            # absolute path is what gets loaded.
            function = mock.Mock(return_value=3)
            with mock.patch.object(native_tools, '_query_script_version', return_value=3) as query:
                self.assertEqual(native_tools.script_version(root), 3)
            query.assert_called_once_with(dll.resolve())

            # Loading fails (non-Windows host, missing dependency): the export
            # symbol exists, but the version it would return is unknown.
            with mock.patch.object(native_tools, '_query_script_version', side_effect=OSError('bad image')):
                self.assertIsNone(native_tools.script_version(root))
            # Calling the export fails as well: still unknown.
            with mock.patch.object(native_tools, '_invoke_script_version', side_effect=OSError('access violation')):
                self.assertIsNone(native_tools.script_version(root))

            # No symbol at all: the DLL cannot be asked and has nothing to scan.
            dll.write_bytes(b'MZ\x00\x00EFF_ControlProgram_Describe\x00')
            with mock.patch.object(native_tools, '_query_script_version', side_effect=OSError('bad image')):
                self.assertEqual(native_tools.script_version(root), 0)

    def test_unknown_tools_version_never_blocks_or_refreshes(self):
        with tempfile.TemporaryDirectory() as td:
            tools = Path(td) / 'tools'
            (tools / 'nativepack').mkdir(parents=True)
            (tools / 'nativepack' / 'eff_author_assets.dll').write_bytes(b'MZ\x00\x00EFF_ControlProgram_ScriptVersion\x00')

            def resolve(env):
                with mock.patch.object(uc, '_fetch_latest_github_release', return_value={'ok': False, 'tag': '', 'url': '', 'error': 'offline'}), \
                     mock.patch.object(uc, '_fetch_eff_addon_continuous', side_effect=RuntimeError('offline')):
                    report = uc.check_all_updates(Path(td), env_info=env, force=True)
                return next(m for m in report['modules'] if m['key'] == 'shared_tools')

            # update checker: unknown is not "outdated" (known-too-old still is).
            unknown = resolve({'shared_tools': {'ok': True, 'version': '', 'script_version': None}})
            self.assertFalse(unknown['has_update'])
            self.assertNotEqual(unknown['local_version'], uc.tr('updates.status.old_version'))
            old = resolve({'shared_tools': {'ok': True, 'version': '', 'script_version': 1}})
            self.assertEqual(old['local_version'], uc.tr('updates.status.old_version'))

            # addon.update_eff_addon: unknown version keeps the installed tools,
            # while outdated script_version OR installed_release < floor refreshes.
            from studio.deps.addon import AddonMixin
            mixin = AddonMixin()
            mixin.deps_dir = Path(td) / 'data' / 'dependencies'
            mixin.download_pinned_eff_addon = mock.Mock(return_value=('r' * 40, 'v0.50.44'))
            mixin.find_eff_native_tools = mock.Mock(return_value=tools)
            mixin.eff_resource_root = mock.Mock(return_value=Path(td) / 'eff-resources')
            mixin.log = mock.Mock()
            with mock.patch.object(native_tools, 'script_version', return_value=None), \
                 mock.patch.object(native_tools, 'installed_release', return_value=''), \
                 mock.patch.object(native_tools, 'install_native_tools') as install, \
                 mock.patch.object(native_tools, 'cleanup_staging'):
                mixin.update_eff_addon()
            install.assert_not_called()
            with mock.patch.object(native_tools, 'script_version', return_value=None), \
                 mock.patch.object(native_tools, 'installed_release', return_value='unknown'), \
                 mock.patch.object(native_tools, 'install_native_tools') as install, \
                 mock.patch.object(native_tools, 'cleanup_staging'):
                mixin.update_eff_addon()
            install.assert_not_called()
            with mock.patch.object(native_tools, 'script_version', return_value=1), \
                 mock.patch.object(native_tools, 'installed_release', return_value=''), \
                 mock.patch.object(native_tools, 'install_native_tools') as install, \
                 mock.patch.object(native_tools, 'cleanup_staging'):
                mixin.update_eff_addon()
            install.assert_called_once()
            with mock.patch.object(native_tools, 'script_version', return_value=3), \
                 mock.patch.object(native_tools, 'installed_release', return_value='v2.0.31'), \
                 mock.patch.object(native_tools, 'install_native_tools') as install, \
                 mock.patch.object(native_tools, 'cleanup_staging'):
                mixin.update_eff_addon()
            install.assert_called_once()
            with mock.patch.object(native_tools, 'script_version', return_value=3), \
                 mock.patch.object(native_tools, 'installed_release', return_value='v2.0.37'), \
                 mock.patch.object(native_tools, 'install_native_tools') as install, \
                 mock.patch.object(native_tools, 'cleanup_staging'):
                mixin.update_eff_addon()
            install.assert_not_called()

    def _cli_shared_tools(self, version, release=''):
        from studio.deps import cli as deps_cli
        real_init = deps_cli.DependencyResolver.__init__

        def init(self, *args, **kwargs):
            real_init(self, *args, **kwargs)
            self.find_eff_native_tools = mock.Mock(return_value=Path('/data/other/tools'))
            self.native_tools_are_reused = mock.Mock(return_value=True)

        with mock.patch.object(deps_cli.DependencyResolver, '__init__', init), \
             mock.patch.object(deps_cli, 'load_settings', return_value={}), \
             mock.patch.object(native_tools, 'script_version', return_value=version), \
             mock.patch.object(native_tools, 'installed_release', return_value=release), \
             mock.patch.object(native_tools, 'install_native_tools', return_value=Path('/data/mine/tools')) as install, \
             mock.patch.object(native_tools, 'cleanup_staging'), \
             mock.patch.object(deps_cli.DependencyResolver, 'resolve_blender', return_value=Path('/blender')), \
             mock.patch.object(deps_cli.DependencyResolver, 'resolve_eff_addon', return_value=Path('/addons')), \
             mock.patch.object(deps_cli.DependencyResolver, 'eff_resource_root', return_value=Path('/eff-resources')), \
             mock.patch.dict(os.environ):
            os.environ.pop('EFF_NATIVE_TOOLS_DIR', None)
            rc = deps_cli.cli_main(['--action', 'install-shared-tools', '--yes'])
            reused = os.environ.get('EFF_NATIVE_TOOLS_DIR')
        return rc, install, reused

    def test_cli_reuses_tools_whose_version_is_unknown(self):
        # Unknown is not "too old": no re-download.
        for release in ('', 'unknown'):
            with self.subTest(release=release):
                rc, install, reused = self._cli_shared_tools(None, release=release)
                self.assertEqual(rc, 0)
                install.assert_not_called()
                self.assertEqual(reused, '/data/other/tools')

    def test_cli_refreshes_tools_known_to_be_too_old(self):
        rc, install, _reused = self._cli_shared_tools(1)
        self.assertEqual(rc, 0)
        install.assert_called_once()

    def test_cli_refreshes_tools_whose_release_is_below_floor(self):
        rc, install, _reused = self._cli_shared_tools(3, release='v2.0.31')
        self.assertEqual(rc, 0)
        install.assert_called_once()

        rc, install, reused = self._cli_shared_tools(3, release='v2.0.37')
        self.assertEqual(rc, 0)
        install.assert_not_called()
        self.assertEqual(reused, '/data/other/tools')

    def test_material_import_record_plain_and_zlib_decode_identically(self):
        record = {
            'value': {
                'm_ValidKeywords': ['_ALPHATEST_ON'],
                'm_SavedProperties': {
                    'm_Floats': [{'first': '_Cutoff', 'second': 0.5}],
                    'm_TexEnvs': [{'first': '_BaseMap', 'second': {'m_Texture': {'path': 't'}}}],
                },
            },
            'texturePatches': [],
        }
        snapshot = json.dumps(record, separators=(',', ':'))
        plain = 'format=EFFMAT\nversion=1\n;EFF_MATERIAL_IMPORT=' + snapshot + '\n'
        packed = base64.b64encode(zlib.compress(snapshot.encode('utf-8'))).decode('ascii')
        zlib_payload = 'format=EFFMAT\nversion=1\n;EFF_MATERIAL_IMPORT_ZLIB=' + packed + '\n'
        self.assertEqual(parse_eff_material_import(zlib_payload), record)
        self.assertEqual(parse_eff_material_import(zlib_payload), parse_eff_material_import(plain))

        # A plain record is read per line: text after it (other payload
        # values, a second record) is not swallowed.
        trailing = 'format=EFFMAT\n;EFF_MATERIAL_IMPORT=' + snapshot + '\noverrides=true\nsource=a\n'
        self.assertEqual(parse_eff_material_import(trailing), record)
        # Like the upstream if/elif reader, the last record wins.
        other = dict(record, note='later')
        twice = (';EFF_MATERIAL_IMPORT=' + snapshot + '\n'
                 + ';EFF_MATERIAL_IMPORT=' + json.dumps(other) + '\n')
        self.assertEqual(parse_eff_material_import(twice), other)
        reversed_order = ';EFF_MATERIAL_IMPORT=' + json.dumps(other) + '\n;EFF_MATERIAL_IMPORT=' + snapshot + '\n'
        self.assertEqual(parse_eff_material_import(reversed_order), record)
        # A commented record inside a value is not a record.
        self.assertIsNone(parse_eff_material_import('note=;EFF_MATERIAL_IMPORT=' + snapshot + '\n'))

        # Undecodable records behave like a missing one instead of raising.
        for bad in (
            'x\n;EFF_MATERIAL_IMPORT={not json',
            'x\n;EFF_MATERIAL_IMPORT_ZLIB=@@not-base64@@',
            'x\n;EFF_MATERIAL_IMPORT_ZLIB=' + base64.b64encode(b'not zlib').decode(),
            'x\n;EFF_MATERIAL_IMPORT_ZLIB=' + base64.b64encode(zlib.compress(b'\xff\xfe')).decode(),
            'x\n;EFF_MATERIAL_IMPORT=[1, 2]',
            'x\nfloat._A=1\n',
        ):
            with self.subTest(payload=bad[:40]):
                self.assertIsNone(parse_eff_material_import(bad))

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

    def test_exported_script_version_stays_within_the_runtime_floor(self):
        # Studio emits script_version 2 for pure material bindings and
        # upgrades to 3 for surface/spring rules; shared tools and runtime must
        # meet EFF v2.0.37 (EFFMESH v7, LZ4 128KiB, ACL morph compression,
        # binary controls.effres wire-value fix).
        from studio.deps.constants import (
            EFF_ADDON_INI_SCRIPT_VERSION,
            EFF_MIN_NATIVE_TOOLS_VERSION,
            EFF_MIN_RUNTIME_VERSION,
        )
        self.assertEqual(EFF_ADDON_INI_SCRIPT_VERSION, 3)
        self.assertEqual(EFF_MIN_RUNTIME_VERSION, 'v2.0.37')
        self.assertEqual(EFF_MIN_NATIVE_TOOLS_VERSION, 'v2.0.37')
        # ``deps/detection.py`` calls it as is_newer_version(installed, floor):
        # the floor being newer than the install means "runtime too old".
        for installed in ('v2.0.37', 'v2.0.38'):
            self.assertFalse(uc.is_newer_version(installed, EFF_MIN_RUNTIME_VERSION), installed)
            self.assertFalse(native_tools.release_is_older_than(installed, EFF_MIN_NATIVE_TOOLS_VERSION), installed)
        for outdated in ('v2.0.31', 'v2.0.36'):
            self.assertTrue(uc.is_newer_version(outdated, EFF_MIN_RUNTIME_VERSION), outdated)
            self.assertTrue(native_tools.release_is_older_than(outdated, EFF_MIN_NATIVE_TOOLS_VERSION), outdated)
        for unknown in ('', 'unknown', 'UNKNOWN', None):
            self.assertFalse(native_tools.release_is_older_than(unknown, EFF_MIN_NATIVE_TOOLS_VERSION), repr(unknown))


if __name__ == '__main__':
    unittest.main()
