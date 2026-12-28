"""Package INIs are normalized to LF so switch labels carry no stray CR."""
import tempfile
import unittest
from pathlib import Path

from studio.pipeline.efmi.package_ini import (
    inherit_official_material_params,
    normalize_package_ini,
    promote_shape_control_sections,
)
from studio.pipeline.efmi.vanilla_base import _read_ini, _write_ini


class PackageIniTests(unittest.TestCase):
    def test_lod_ini_roundtrip_preserves_indented_script_assignments(self):
        script = (
            '    if $mode == 0\n'
            '        target.color._BaseColor.r = 1\n'
            '    else\n; keep the next assignment in the same block\n\n'
            '        target.color._BaseColor.r = $red\n'
            '    endif\n'
        )
        with tempfile.TemporaryDirectory() as tmp:
            ini = Path(tmp) / 'mod.ini'
            ini.write_text(
                '[RuleTint]\ntarget = MaterialHair\ndo =\n' + script +
                '[ActionReset]\ncode =\n\t$mode = 0\n[MeshHair]\n  path = hair.effres\n'
            )
            _write_ini(ini, *_read_ini(ini))
            self.assertEqual(
                ini.read_text(),
                '[RuleTint]\ntarget=MaterialHair\ndo=\n' + script +
                '[ActionReset]\ncode=\n\t$mode = 0\n[MeshHair]\npath=hair.effres\n',
            )

    def test_author_highlights_survive_official_inheritance_and_explicit_ini_wins(self):
        from studio.pipeline.efmi.texture_variants import _build_material_envelope

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sources = root / 'sources'
            mats = sources / 'chr_0001_demo_postmodel.eff/materials'
            mats.mkdir(parents=True)
            (mats / 'M_cloth.mat').write_text('float._UseSpecRampMap=1\nfloat._ClearCoat=1\n'
                                              'float._Smoothness=0.9\nkeyword._SPEC_RAMP_ON=1\n')
            package = root / 'test'
            (package / 'materials').mkdir(parents=True)
            source = 'assets/actor/girl/demo/materials/m_cloth.mat'
            section = 'MaterialSleeve'
            path = 'materials/sleeve.effres'
            (package / path).write_bytes(_build_material_envelope(
                ['EFF_AUTHOR_MATERIAL_EDITS/1', section, path, source, 'M_cloth'],
                b'format=EFFMAT\nfloat._UseSpecRampMap=0\nfloat._ClearCoat=0\nkeyword._SPEC_RAMP_ON=0\n'
                b'keyword._CLEARCOAT=0\nfloat._Smoothness=0.3\n'))
            ini = package / 'mod.ini'
            ini.write_text(f'[{section}]\npath={path}\nsource.path={source}\nsource.asset=M_cloth\n'
                           'float._Smoothness = 0.7\n\n[MaterialGlasses]\nsource.asset=M_cloth\n')
            inherit_official_material_params(package, sources)
            sleeve, glasses = ini.read_text().split('[MaterialGlasses]')
            for key in ('float._UseSpecRampMap', 'float._ClearCoat', 'keyword._SPEC_RAMP_ON'):
                self.assertIn(key + '=0\n', sleeve)
                self.assertIn(key + '=1\n', glasses)
            self.assertIn('keyword._CLEARCOAT=0\n', sleeve)
            self.assertEqual(sleeve.count('float._Smoothness'), 1)
            self.assertIn('float._Smoothness = 0.7', sleeve)
            self.assertEqual(inherit_official_material_params(package, sources)['patched'], 0)

    def test_crlf_and_double_cr_are_normalized(self):
        with tempfile.TemporaryDirectory() as td:
            package = Path(td)
            (package / 'mod.ini').write_bytes(
                b'[KeySwitch1]\r\nkey=0\r\ntype=cycle\r\nlabel=arm_style\r\r\n'
            )
            (package / 'state.ini').write_bytes(b'[Values]\r\n$switch=1\r\n')
            report = normalize_package_ini(package)
            self.assertEqual(sorted(report['normalized']), ['mod.ini', 'state.ini'])
            self.assertEqual(
                (package / 'mod.ini').read_bytes(),
                b'[KeySwitch1]\nkey=0\ntype=cycle\nlabel=arm_style\n',
            )
            self.assertEqual((package / 'state.ini').read_bytes(),
                             b'[Values]\n$switch=1\n')

    def test_lf_files_are_left_untouched(self):
        with tempfile.TemporaryDirectory() as td:
            package = Path(td)
            payload = b'[KeySwitch1]\nlabel=belts\n'
            (package / 'mod.ini').write_bytes(payload)
            report = normalize_package_ini(package)
            self.assertEqual(report['normalized'], [])
            self.assertEqual((package / 'mod.ini').read_bytes(), payload)

    def test_disabled_package_is_normalized_too(self):
        with tempfile.TemporaryDirectory() as td:
            package = Path(td)
            (package / 'mod.ini.off').write_bytes(b'[KeySwitch1]\r\nlabel=x\r\n')
            normalize_package_ini(package)
            self.assertEqual((package / 'mod.ini.off').read_bytes(),
                             b'[KeySwitch1]\nlabel=x\n')

    def test_legacy_control_sections_are_promoted(self):
        with tempfile.TemporaryDirectory() as td:
            package = Path(td)
            payload = (
                b'[Mod]\nformat=3\ncontrols=ini\n'
                b'[Constants]\npersist $efmi_shape_boobsize=1\n'
                b'[Control1]\nvariable=$efmi_shape_boobsize\n'
                b'label=Boobsize\nmin=0\nmax=1\n'
                b'[PartBody]\nshape.boobs=$efmi_shape_boobsize\n'
            )
            (package / 'mod.ini').write_bytes(payload)
            report = promote_shape_control_sections(package)
            self.assertEqual(report['promoted'], {'mod.ini': ['Control1']})
            text = (package / 'mod.ini').read_text(encoding='utf-8')
            self.assertIn('[ShapeControl1]', text)
            self.assertNotIn('[Control1]', text)

    def test_unrelated_control_section_is_not_promoted(self):
        with tempfile.TemporaryDirectory() as td:
            package = Path(td)
            payload = (
                b'[Mod]\nformat=3\ncontrols=ini\n'
                b'[Control0]\nname=chest\n'
            )
            (package / 'mod.ini').write_bytes(payload)
            report = promote_shape_control_sections(package)
            self.assertEqual(report['promoted'], {})
            self.assertEqual((package / 'mod.ini').read_bytes(), payload)

    def test_control_section_kept_without_controls_ini(self):
        with tempfile.TemporaryDirectory() as td:
            package = Path(td)
            payload = (
                b'[Mod]\nformat=3\n'
                b'[Control1]\nvariable=$size\nmin=0\nmax=1\n'
            )
            (package / 'mod.ini').write_bytes(payload)
            report = promote_shape_control_sections(package)
            self.assertEqual(report['promoted'], {})
            self.assertEqual((package / 'mod.ini').read_bytes(), payload)

    def test_official_material_params_fill_missing_values_only(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sources = root / 'sources'
            mats = sources / 'chr_0001_tester_postmodel.eff' / 'materials'
            mats.mkdir(parents=True)
            (mats / 'M_actor_tester_body_01.mat').write_text(
                'format=EFFMAT\n'
                'float._SilkStockings=1\n'
                'float._SilkStockingsSpecularInt=5\n'
                'int._TesterInt=2\n'
                'color._TesterColor=1,0.5,0.25,1\n'
                'value4._BaseColor=1,1,1,1\n'
                'keyword._TESTER_KEYWORD=1\n'
                'texture._BaseMap=TextureT_actor_tester_body_01_D_0\n',
                encoding='utf-8',
            )
            package = root / 'package'
            package.mkdir()
            (package / 'mod.ini').write_text(
                '[Mod]\nformat=3\n\n'
                '[TextureT_actor_tester_body_01_D]\n'
                'source.path=assets/beyond/arts/entity/actor/girl/tester/textures/x.tga\n'
                'source.asset=T_actor_tester_body_01_D\n\n'
                '[MaterialM_actor_tester_body_01_0]\n'
                'path=materials/M_actor_tester_body_01.effres\n'
                'source.asset=M_actor_tester_body_01\n'
                'float._SilkStockings=0.25\n',
                encoding='utf-8',
            )

            report = inherit_official_material_params(package, sources)
            text = (package / 'mod.ini').read_text(encoding='utf-8')

            self.assertEqual(report, {'patched': 1, 'injected': 5})
            self.assertEqual(text.count('float._SilkStockings='), 1)
            self.assertIn('float._SilkStockings=0.25\n', text)
            self.assertIn('float._SilkStockingsSpecularInt=5\n', text)
            self.assertIn('int._TesterInt=2\n', text)
            self.assertIn('color._TesterColor=1,0.5,0.25,1\n', text)
            self.assertIn('value4._BaseColor=1,1,1,1\n', text)
            self.assertIn('keyword._TESTER_KEYWORD=1\n', text)
            self.assertNotIn('texture._BaseMap=', text)


if __name__ == '__main__':
    unittest.main()
