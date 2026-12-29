import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import time
import unittest
from unittest.mock import patch

from PIL import Image

from studio.server.context import ServerContext
from studio.server.methods import build_registry
from studio.textures.packages import project


class ReleaseJobs(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.ctx = ServerContext(Path.cwd(), self.root, io.BytesIO())
        self.rpc = build_registry()
        folder = project(self.root, 'card')
        folder.mkdir(parents=True)
        Image.new('RGBA',(8,8)).save(folder/'a.png')
        row = dict(id='a', name='a.png', source='a.png')
        rule = dict(id='test', type='Sprite', name='menu', all=1, scope='resource',
                    width=8, height=8, frames=[row])
        self.draft = dict(id='card',name='Card',rules=[rule],rows=[row])

    def start(self, **options):
        return self.rpc['textures.release'](self.ctx,dict(action='export',output=str(self.root),
                                                         draft=self.draft,id='card',**options))['jobId']

    def wait(self, job_id):
        deadline = time.monotonic()+8
        while time.monotonic()<deadline:
            job = self.rpc['job.status'](self.ctx,dict(jobId=job_id))['job']
            if job['status']!='running':
                return job, json.loads(Path(job['artifacts']['report']).read_text('utf8'))
            time.sleep(0.01)
        self.fail('timeout')

    def test_cancel_before_commit_and_retry(self):
        import shutil
        copying, resume = Event(), Event()
        original = shutil.copytree

        def copy(*args, **kwargs):
            copying.set()
            resume.wait(5)
            return original(*args,**kwargs)

        with patch('studio.server.methods.textures.shutil.copytree', side_effect=copy):
            job_id = self.start()
            try:
                self.assertTrue(copying.wait(5))
                self.assertTrue(self.ctx.jobs.cancel(job_id))
            finally:
                resume.set()
            job, report = self.wait(job_id)
        self.assertEqual(job['status'],'cancelled')
        self.assertTrue(report['cancelled'])
        self.assertFalse((self.root/'card').exists())
        job, report = self.wait(self.start())
        self.assertEqual(job['status'],'done')
        self.assertEqual(report['rows'][0]['status'],'exported')
        self.assertTrue((self.root/'card/texture.ini').is_file())

    def test_unbound_failure_has_row_report(self):
        self.draft['rows'].append(dict(id='b', name='absent', error='missing'))
        job, report = self.wait(self.start())
        self.assertEqual(job['status'],'error')
        self.assertEqual(report['rows'][1]['status'],'unbound')
        self.assertEqual(report['rows'][1]['reason'],'missing')
        self.assertFalse((self.root/'card').exists())

    def test_partial_scope_requires_exact_review_and_retains_job_report(self):
        excluded = dict(id='x', name='extra', ini='menu.ini', section='Shader', error='shader', excluded=True)
        self.draft['rows'].append(excluded)
        def check():
            return self.rpc['textures.check'](self.ctx, dict(draft=self.draft, id='card'))
        first = check()
        self.assertTrue(first['partial'])
        job, report = self.wait(self.start())
        self.assertEqual(job['status'], 'error')
        self.assertTrue(report['partial'])
        excluded['id'] = 'different'
        job, report = self.wait(self.start(confirmedScope=first['reviewScope']))
        self.assertEqual(job['status'], 'error')
        self.assertIn('重新预览', report['error'])
        self.assertFalse((self.root/'card').exists())
        job, report = self.wait(self.start(confirmedScope=check()['reviewScope']))
        self.assertEqual(job['status'], 'done')
        self.assertEqual(report['rows'][1]['status'], 'excluded')
        self.assertEqual(report['rows'][1]['reason'], 'shader')
        self.assertTrue(report['partial'])
        package_report = self.root/'card/report.json'
        self.assertEqual(json.loads(package_report.read_text('utf8')), report)
        package_report.write_text('{}')
        self.assertEqual(json.loads(Path(job['artifacts']['report']).read_text('utf8')), report)

    def test_review_detects_changed_rendered_image_before_commit(self):
        def check():
            return self.rpc['textures.check'](self.ctx, dict(draft=self.draft, id='card'))['reviewScope']

        first = check()
        self.assertEqual(check(), first)  # Generated revisions do not affect the review.
        Image.new('RGBA', (8, 8), (255, 64, 0, 255)).save(project(self.root, 'card')/'a.png')
        job, report = self.wait(self.start(confirmedScope=first))
        self.assertEqual(job['status'], 'error')
        self.assertIn('导出图片已变化', report['error'])
        self.assertFalse((self.root/'card').exists())
        job, _ = self.wait(self.start(confirmedScope=check()))
        self.assertEqual(job['status'], 'done')
        with Image.open(self.root/'card/textures/test/a.png') as image:
            self.assertEqual(image.getpixel((0, 0)), (255, 64, 0, 255))

    def test_mixed_bindings_include_frame_outcomes_and_source_trace(self):
        a = self.draft['rows'][0]
        a.update(ini='menu.ini', line=7, trace=['menu.ini:4 [Present] ResourceIcon'])
        b = dict(id='b', name='b.png', source='a.png')
        self.draft['rows'].append(b)
        rule = self.draft['rules'][0]
        rule.update(frames=[a, b], variant='fixed', fallback='b')
        self.draft['rules'].append(dict(rule, id='other', name='banner', variant='manual',
                                        frames=[dict(a, rowId='a', id='dup', fit='crop')]))
        job, report = self.wait(self.start())
        self.assertEqual(job['status'], 'done')
        first, second = report['rows']
        self.assertEqual(first['status'], 'mixed')
        self.assertEqual(first['trace'], a['trace'])
        self.assertEqual([(u['binding'], u['item'], u['status'], u['fit']) for u in first['uses']],
                         [('test','a','not_selected','contain'), ('other','dup','exported','crop')])
        self.assertEqual(second['status'], 'fixed')
        self.assertEqual(second['reason'], '手动选定单图')

    def test_only_broken_frame_marked_failed(self):
        bad = dict(id='bad', name='missing.png', source='invalid.png', ini='menu.ini', line=13)
        self.draft['rows'].append(bad)
        self.draft['rules'][0]['frames'].append(bad)
        job, report = self.wait(self.start())
        self.assertEqual(job['status'], 'error')
        other, broken = report['rows']
        self.assertEqual(other['status'], 'not_exported')
        self.assertIsNone(other['reason'])
        self.assertEqual((broken['status'], broken['line']), ('failed', 13))
        self.assertIn('missing.png', broken['reason'])
        self.assertFalse((self.root/'card').exists())

    def test_excluded_frame_cannot_be_deployed_through_a_copy(self):
        self.draft['rules'][0]['frames'] = [dict(self.draft['rows'][0], id='copy', rowId='a')]
        self.draft['rows'][0]['excluded'] = True
        job, report = self.wait(self.start())
        self.assertEqual(job['status'], 'error')
        self.assertIn('已排除', report['error'])
        self.assertFalse((self.root/'card').exists())

    def test_cancel_after_commit_boundary_is_refused(self):
        rename = Path.rename
        writing, resume = Event(), Event()

        def hold(path, target):
            if target == self.root/'card':
                writing.set()
                resume.wait(5)
            return rename(path, target)

        with patch.object(Path, 'rename', hold):
            job_id = self.start()
            try:
                self.assertTrue(writing.wait(5))
                self.assertFalse(self.ctx.jobs.cancel(job_id))
            finally:
                resume.set()
            job, _ = self.wait(job_id)
        self.assertEqual(job['status'],'done')
        self.assertTrue((self.root/'card/texture.ini').is_file())
