import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as Obj

from PIL import Image

from studio.ai.context import inspect_conversion_report
from studio.ai.material_audit import verify_material_edits
from studio.ai.trial_convert import _summarize_trial_report
from studio.pipeline.texture_parity import check_texture_parity


class TextureParityTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.src = Path(temp.name)
        self.out = self.src / 'export'
        self.out.mkdir()
        self.draw = Obj(texture_refs={'Diffuse': 'R'}, ttl=False, cutout_refs=[], color_bindings={})
        self.parsed = Obj(components={1: Obj(texture_refs={}, draws=[self.draw])},
                          resources={'R': Obj(normalized_filename='a.png')})
        self.row = dict(component=1, source_index=0, object='Example', exported_material='M',
                        bound_resources={'_BaseMap': 'R'})
        self.report = {'material_assignments': [self.row]}
        self.ini = '[PartExample]\nmaterial=M\n[M]\ntexture._BaseMap=T\n[T]\ndds=a.png\n'
        self.img = Image.new('RGBA', (4, 4), (10, 20, 30, 200))
        self.img.save(self.src / 'a.png')
        self.img.save(self.out / 'a.png')

    def check(self):
        (self.out / 'mod.ini').write_text(self.ini)
        audit = check_texture_parity(self.src, self.out, self.parsed, self.report)
        self.report['texture_parity'] = audit
        return audit

    def verify(self):
        edits = [dict(component=1, source_index=0, textures={'Diffuse': 'R'})]
        return verify_material_edits(self.out, None, self.report, edits)['status']

    def test_alpha_only_change_with_same_name_reaches_ai_and_fails_proposed_edit(self):
        self.img.putalpha(0)
        self.img.save(self.out / 'a.png')
        self.assertEqual(self.check()['issues'][0]['mean_abs_rgba'], [0, 0, 0, 200])
        self.assertEqual(self.verify(), 'fail')
        summary = _summarize_trial_report(self.report)['texture_parity']
        self.assertEqual(summary['counts'], {'changed': 1})
        path = self.src / 'report.json'
        path.write_text(json.dumps(self.report))
        result = inspect_conversion_report(path, section='texture_parity', filter_text='PartExample')
        self.assertEqual(result['items'][0]['slot'], '_BaseMap')
        self.draw.ttl = True
        self.assertEqual(self.check()['counts'], {'variant_or_bake': 1})

    def test_renamed_reencoded_and_missing_second_pass(self):
        self.img.save(self.out / 'new.png', compress_level=0)
        self.ini = self.ini.replace('a.png', 'new.png')
        self.assertEqual(self.check()['counts'], {'same_pixels': 1})
        self.ini += '[PartSecond_mat1]\nmaterial=Other\n[Other]\ntexture._BumpMap=T\n'
        self.report['material_assignments'].append(dict(self.row, object='Second', material_slot=1))
        self.assertEqual(self.check()['counts'], {'same_pixels': 1, 'missing_slot': 1})
        self.assertEqual(self.verify(), 'fail')

    def test_unknown_semantic_and_package_escape(self):
        self.draw.texture_refs = {'Mask': 'R'}
        self.row['bound_resources'] = {}
        self.assertEqual(self.check()['checks'][0]['slot_evidence'], 'content_only')
        self.ini = self.ini.replace('a.png', '../a.png')
        self.assertEqual(self.check()['counts'], {'unmapped': 1})
        self.draw.texture_refs = {'Diffuse': 'R'}
        self.assertEqual(self.check()['counts'], {'missing_dds': 1})
