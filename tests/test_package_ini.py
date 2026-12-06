"""Package INIs are normalized to LF so switch labels carry no stray CR."""
import tempfile
from pathlib import Path
import unittest

from studio.pipeline.efmi.package_ini import (
    normalize_package_ini,
    promote_shape_control_sections,
)


class PackageIniTests(unittest.TestCase):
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


if __name__ == '__main__':
    unittest.main()
