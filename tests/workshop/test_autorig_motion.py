import json
import tempfile
import unittest
from pathlib import Path

from studio.paths import Work
from studio.workshop.autorig.exporter import apply_autorig_solution
from studio.workshop.autorig.quality import evaluate_motion, package_stamp
from studio.workshop.package_io import restore_backup_snapshot


class MotionAcceptance(unittest.TestCase):
    def setUp(self):
        self.solution = dict(solveId='trial', layers=[
            dict(meshPath='coat', affectedVertices=5), dict(meshPath='body', affectedVertices=0)])
        self.motion = dict(panels=['coat', 'body'])
        for name, frames in [('sprint', [0,3,5,7,8,11,13,15]), ('overview', [0,12,25,38,48,60,75,90])]:
            self.motion[name] = dict(file=name, samples=[
                dict(frame=f, before=dict(coat=2, body=100, strain=.07), after=dict(coat=2, body=30, strain=.03))
                for f in frames])

    def test_body_improvement_cannot_hide_worse_coat_or_missing_motion(self):
        self.motion['sprint']['samples'][0]['after']['coat'] += 1
        self.assertFalse(evaluate_motion(self.motion, self.solution)['passed'])
        self.motion['overview']['samples'].pop()
        with self.assertRaises(ValueError):
            evaluate_motion(self.motion, self.solution)
        with self.assertRaises(ValueError):
            apply_autorig_solution('solution.json')

    def test_reject_stale_or_regressed_candidate_and_restore_new_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            job = root / Work.AUTO_RIG_JOBS / 'apply_1_1'
            merged = job / 'merged'
            merged.mkdir(parents=True)
            pkg = root / 'source'
            pkg.mkdir()
            self.motion.update(source=str(pkg),candidate=str(merged))
            ini = pkg / 'mod.ini'
            ini.write_text('old')
            (merged / 'mod.ini').write_text('new')
            (merged / 'cloth').write_text('physics')
            sol = root / 'solution.json'
            sol.write_text(json.dumps(self.solution))
            (job / 'candidate.json').write_text(json.dumps(dict(
                packageDir=str(pkg), solveId='trial', candidateId=job.name, stamp=package_stamp(merged),
                sourceStamp=package_stamp(pkg), applyReport=dict(merge=dict(copiedFiles=['mod.ini','cloth'])))))
            def apply():
                return apply_autorig_solution(sol, candidate_id=job.name, motion=self.motion, data_root=root)
            row = self.motion['overview']['samples'][0]['after']
            row['strain'] = .9
            self.assertFalse(apply()['ok'])
            self.assertEqual(ini.read_text(), 'old')
            row['strain'] = .03
            backup = apply()['backup']
            self.assertEqual(ini.read_text(), 'new')
            with self.assertRaises(ValueError):
                apply()
            restore_backup_snapshot(pkg, backup['id'])
            self.assertEqual(ini.read_text(), 'old')
            self.assertFalse((pkg / 'cloth').exists())
            (merged / 'cloth').write_text('other')
            with self.assertRaises(ValueError):
                apply()
