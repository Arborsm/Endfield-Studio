import tempfile
import unittest
from pathlib import Path

from studio.ai.material_audit import verify_material_edits
from studio.ai.pixel_constants import _vector_candidates
from studio.ai.trial_convert import _resolve_convert_argv
from studio.pipeline.blender.export.textures import resolve_material_slot_for_kind


class MaterialTrialTests(unittest.TestCase):
    def test_exact_slot_and_semantic_alias_require_template_support(self):
        mat = {'eiem_texture._HairBrowMask': 'old'}
        for kind in ('HairBrowMask', '_HairBrowMask', 'DiscardMap'):
            self.assertEqual(resolve_material_slot_for_kind(kind, mat, Path('mask.dds')), ('_HairBrowMask', None))
        self.assertIsNone(resolve_material_slot_for_kind('_BaseMap', mat, Path('color.dds'))[0])

    def test_candidate_requires_related_anchors_and_absent_template_color(self):
        props = {'value4._BorderColor': '0.5,0.4,0.3,1'}
        samples = {3: [1, 0, 0, 1], 4: [.4, 1, 0, 0], 5: [.2, 0, 0, 0]}
        matches = {'c4.x': 'float._BorderWidth'}
        self.assertFalse(_vector_candidates(samples, matches, props))
        matches['c5.x'] = 'float._BorderFalloff'
        self.assertEqual(_vector_candidates(samples, matches, props)[0]['material_props'],
                         {'value4._BorderColor': '1,0,0,1'})
        samples[7] = [.5, .4, .3, 1]
        self.assertFalse(_vector_candidates(samples, matches, props))

    def test_offline_trial_omits_game_and_extraction(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'mod.ini').touch()
            cmd = _resolve_convert_argv(mod_path=root, profile_path=root/'test.json', out_dir=root,
                                        work_dir=root, reports_dir=root, official_package=root,
                                        settings={'game_dir': 'game', 'animestudio_path': 'tool'})
            self.assertIn('--offline-source', cmd)
            self.assertNotIn('--game', cmd)
            self.assertNotIn('--animestudio', cmd)

    def test_audit_checks_written_override_and_texture_on_each_pass_after_dedupe(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'mod.ini').write_text('[Part1]\nmaterial=Mat\n[Mat]\npath=edit.mat\n'
                                        'texture._BaseMap=T\n[T]\ndds=tex.dds\n')
            (root/'tex.dds').touch()
            (root/'edit.mat').write_text('format=EFFMAT\nfloat._Gain=0.30\n')
            row = dict(component=1, source_index=0, exported_material='copy',
                       bound_resources={'_BaseMap': 'ResourceColor'})
            report = {'material_assignments': [row], 'material_ids': {'copy': 'old'},
                      'resource_dedupe': {'materials': {'remapped': {'old': 'Mat'}}}}
            edits = [dict(component=1, source_index=0, textures={'Diffuse': 'ResourceColor'},
                          material_props={'float._Gain': '0.3'})]
            self.assertEqual(verify_material_edits(root, None, report, edits)['status'], 'ok')
            report['material_assignments'].append(dict(row, bound_resources={}))
            audit = verify_material_edits(root, None, report, edits)
            self.assertEqual(audit['failed'], 1)
            self.assertEqual(audit['checks'][0]['missing'], ['Diffuse'])
            (root/'edit.mat').write_text('format=EFFMAT\nfloat._Gain=0.1\n')
            self.assertEqual(verify_material_edits(root, None, report, edits)['failed'], 2)
