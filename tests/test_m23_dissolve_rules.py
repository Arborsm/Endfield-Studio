"""M23 A2: DissolveMap binding, spring dissolve and standalone logic pack."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from studio.cli.analyze import check_ini_rules
from studio.pipeline.blender.export.textures import resolve_material_slot_for_kind
from studio.pipeline.efmi.ini_rules import (
    apply_ini_rules,
    build_logic_dissolve_ini,
)
from studio.pipeline.efmi.texture_heuristics import TextureKindInference
from studio.pipeline.efmi.model import ResourceDef


class DissolveTests(unittest.TestCase):
    def test_dissolvemap_heuristic_and_material_slot(self):
        inf = TextureKindInference(Path('/tmp'), {})
        self.assertEqual(
            inf.infer_texture_kind('Resource_DissolveMap'), 'DissolveMap'
        )
        mat = {'eiem_texture._DissolveTex': 'd.dds'}
        self.assertEqual(
            resolve_material_slot_for_kind(
                'DissolveMap', mat, Path('d.dds')
            ),
            ('_DissolveTex', None),
        )
        prop, warn = resolve_material_slot_for_kind(
            'DissolveMap', {'eiem_texture._BaseMap': 'b.dds'}, Path('d.dds')
        )
        self.assertIsNone(prop)
        self.assertIn('_DissolveTex', warn)

    def test_mod_local_spring_dissolve_emits_valid_v3_rule(self):
        with tempfile.TemporaryDirectory() as td:
            pkg = Path(td) / 'pkg'
            pkg.mkdir()
            (pkg / 'materials').mkdir()
            (pkg / 'materials' / 'm.effres').write_bytes(b'not-a-real-effres')
            (pkg / 'mod.ini').write_text(
                '[Mod]\nformat=3\nid=Pkg\ncontrols=ini\nscript_version=2\n\n'
                '[PartCoat]\nmesh=MeshCoat\nvisible=($style == 1)\n'
                'material=MaterialM\n\n'
                '[MaterialM]\npath=materials/m.effres\n',
                encoding='utf-8',
            )
            report = apply_ini_rules(
                pkg, mod_root=Path(td) / 'mod', material_reports=[],
                material_ids={}, dissolve_transitions=True,
            )
            text = (pkg / 'mod.ini').read_text(encoding='utf-8')
            checked = check_ini_rules(pkg)
        self.assertTrue(report['dissolve']['springs'])
        self.assertIn('script_version=3', text)
        self.assertIn('[SpringEfmiDissolve_PartCoat]', text)
        self.assertIn('input=(($style == 1))', text)
        self.assertIn('target.material.keyword.VFX_CHARACTER_DISSOLVE = true', text)
        self.assertIn('_DissolveScheduleOffset = 1 - $efmi_dissolve_partcoat', text)
        self.assertIn('visible=(($style == 1)) || $efmi_dissolve_partcoat > 0.001', text)
        self.assertEqual(checked['status'], 'ok', checked)

    def test_logic_dissolve_pack_is_standalone_v2_and_valid(self):
        text = build_logic_dissolve_ini()
        self.assertIn('type=logic', text)
        self.assertIn('script_version=2', text)
        self.assertIn('scope=global', text)
        self.assertIn('on=part.visibility.changed', text)
        self.assertIn('target=event.part.material_slots', text)
        self.assertIn('seconds=0.88', text)
        self.assertIn('texture._DissolveTex=game:assets/', text)
        with tempfile.TemporaryDirectory() as td:
            pkg = Path(td)
            (pkg / 'mod.ini').write_text(text, encoding='utf-8')
            checked = check_ini_rules(pkg)
        self.assertEqual(checked['status'], 'ok', checked)

    def test_transition_seconds_and_texture_prefix_are_checked(self):
        text = build_logic_dissolve_ini().replace(
            'seconds=0.88', 'seconds=4.0'
        ).replace('texture._DissolveTex=game:assets/', 'texture._DissolveTex=')
        with tempfile.TemporaryDirectory() as td:
            pkg = Path(td)
            (pkg / 'mod.ini').write_text(text, encoding='utf-8')
            result = check_ini_rules(pkg)
        self.assertEqual(result['status'], 'fail')
        joined = '\n'.join(result['failures'])
        self.assertIn('seconds out of range', joined)
        self.assertIn('game:assets/', joined)


if __name__ == '__main__':
    unittest.main()
