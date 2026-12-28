import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from PIL import Image

from studio.ai import trial_convert
from studio.ai.context import _cross_ib_evidence


class CrossIBDiagnosisTests(unittest.TestCase):
    def test_constants_expose_observations_without_assigning_register_meanings(self):
        import struct
        from studio.ai.pixel_constants import constant_evidence
        from studio.pipeline.efmi.model import ResourceDef

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'materials').mkdir()
            (root / 'materials/metal.mat').write_text(
                'format=EFFMAT\nfloat._EdgeWidth=0.125\nvalue4._EdgeColor=1,1,1,1\n')
            (root / 'shader.buf').write_bytes(struct.pack('<8f', 0, 1, 0, 1, .125, 0, 1, 1))
            draw = SimpleNamespace(mesh_name='rim', pixel_constants={'ps-cb3': 'Resource_Values'})
            parsed = SimpleNamespace(components={7: SimpleNamespace(draws=[draw])},
                                     resources={'Resource_Values': ResourceDef('Resource_Values', 'shader.buf')})
            report = {'material_assignments': [
                {'component': 7, 'source_index': 0, 'source_material': 'Materialmetal_1'},
            ]}
            evidence = constant_evidence(root, parsed, report, root)[0]
            self.assertEqual(evidence['possible_scalar_matches'], {'c1.x': 'float._EdgeWidth'})
            self.assertEqual(evidence['float4_samples']['c0'], [0, 1, 0, 1])
            self.assertEqual(evidence['template_vectors'], {'value4._EdgeColor': '1,1,1,1'})
            self.assertFalse(evidence['applied_material_props'])
            (root / 'shader.buf').write_bytes(b'incomplete')
            self.assertNotIn('float4_samples', constant_evidence(root, parsed, report, root)[0])
            report['filtered_lod_components'] = [{'component': 7}]
            self.assertTrue(constant_evidence(root, parsed, report, root)[0]['filtered_lod'])

    def test_simulation_returns_actual_filtered_tiers_and_collision_evidence(self):
        filtered = [{'component': 5, 'lod': 1}]
        collisions = [{'component': 5, 'unique_ib_match': 'body_lod1'}]
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(trial_convert, 'resolve_official_package_for_mod', return_value=Path(tmp)),
            patch.object(trial_convert, 'validate_supplement', return_value={'valid': True}),
            patch.object(trial_convert, 'load_mod_profile', return_value=({}, None)),
            patch.object(trial_convert, 'build_actionable_gaps', return_value={'index_count_collisions': collisions}),
            patch('studio.pipeline.efmi.parser.parse_mod'),
            patch('studio.pipeline.blender.bone_slots.build_bone_slot_map', autospec=True,
                  return_value={'filtered_lod_components': filtered}),
        ):
            result = trial_convert.simulate_slot_map(tmp, {})
        self.assertTrue(result['ok'], result)
        self.assertEqual(result['filtered_lod_components'], filtered)
        self.assertEqual(result['index_count_collisions'], collisions)

    def test_old_report_uses_template_and_new_report_prefers_effective_settings(self):
        draw = SimpleNamespace(material_component_id=2, mesh_name='layer', texture_refs={'Diffuse': 'D'})
        parsed = SimpleNamespace(components={0: SimpleNamespace(draws=[draw])}, resources={'D': object()})
        hit = {'component': 0, 'object': 'mesh_layer', 'source_material': 'Materialbase_0',
               'texture_overrides': {'_BaseMap': 'diffuse.png'}}
        report = {'material_assignments': [hit]}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'materials').mkdir()
            (root / 'materials/base.mat').write_text('format=EFFMAT\nfloat._EnableAlphaTest=1\n')
            image = root / 'diffuse.png'
            Image.new('RGBA', (1, 1), (0, 0, 0, 90)).save(image)
            with patch('studio.ai.context._local', return_value=image), \
                    patch('studio.ai.context._centers', return_value=np.array([[.5, .5]])):
                old = _cross_ib_evidence(root, parsed, report, root)[0]
                self.assertTrue(old['settings_from_template'])
                self.assertTrue(old['near_total_clip'])
                hit.update(source_index=0, alpha_test={'enabled': False, 'threshold': .5})
                new = _cross_ib_evidence(root, parsed, report, root)[0]
                self.assertFalse(new['near_total_clip'])
