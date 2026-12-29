from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
import json

from PIL import Image

from studio.server.methods.textures import dispatch
from studio.textures.packages import install, prepare, toggle


class UpdateReview(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.plugin = self.root/'plugin'
        self.plugin.mkdir()
        (self.root/'Endfield.exe').touch()
        self.ctx = SimpleNamespace(data_root=self.root, settings=lambda: {'game_dir':str(self.root)})
        self.source = self.root/'incoming'
        self.live = self.plugin/'mods/.textures/menu'
        self.progress = self.plugin/'ui_texture_state/progress/menu'
        Image.new('RGBA', (8, 8), 'blue').save(self.root/'image.png')

    def build(self, folder, rules):
        prepare(self.root, dict(id='menu', name='Menu', rules=rules), folder)

    def rule(self, name, items='abc', **options):
        return dict(id=name, name=name, width=8, height=8, scope='resource', all=1, type='Sprite',
                    frames=[dict(id=i, source='image.png') for i in items], **options)

    def record(self, key, current):
        file = self.progress/(key+'.txt')
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(f'{current} 450 0 0\n0\n0\n0\n3 a b c\n')
        return file

    def call(self, **args):
        return dispatch(self.ctx, 'package', dict(path=str(self.source), **args))

    def test_progress_by_item_and_group_survives_disabled_update(self):
        self.build(self.root/'old', [self.rule('a'), self.rule('b'), self.rule('c'),
                   self.rule('d', group='sync', master=1), self.rule('e', group='sync', master=0)])
        install(self.plugin, self.root/'old')
        toggle(self.plugin, 'menu', False)
        files = [self.record(key, 'b') for key in ['b/a', 'b/b', 'b/c', 'g/sync']]
        before = [p.read_bytes() for p in files]
        self.build(self.source, [self.rule('a','bac'), self.rule('b','ac'), self.rule('added'),
                   self.rule('d',group='sync',master=1), self.rule('e',group='sync',master=0)])
        review = self.call(inspect=True)['updateReview']
        self.assertEqual({c['id']: c['kind'] for c in review['changes']},
                         dict(a='modified', b='modified', c='removed', added='added', d='unchanged', e='unchanged'))
        self.assertEqual([(p['key'], p['effect'], p['after']) for p in review['progress']],
                         [('b/a','retained',1), ('b/b','removed',None), ('b/c','detached',None), ('g/sync','retained',2)])
        result = self.call(update=True, confirmedUpdate=review['token'])
        self.assertFalse(result['active'])
        self.assertEqual(result['rules'][0]['items'], list('bac'))
        self.assertEqual([p.read_bytes() for p in files], before)

    def test_updated_png_without_manifest_edit_and_stale_confirmation(self):
        self.build(self.source, [self.rule('background')])
        install(self.plugin, self.source)
        file = 'textures/background/a.png'
        original = (self.live/file).read_bytes()
        preview = self.call(inspect=True)['updateReview']
        Image.new('RGBA',(8,8),'red').save(self.source/file)
        with self.assertRaisesRegex(ValueError, '重新预览'):
            self.call(update=True, confirmedUpdate=preview['token'])
        self.assertEqual((self.live/file).read_bytes(), original)
        current = self.call(inspect=True)['updateReview']
        self.assertEqual(current['changes'][0]['kind'], 'modified')
        Image.new('RGBA',(8,8),'green').save(self.live/file)
        with self.assertRaisesRegex(ValueError, '重新预览'):
            self.call(update=True, confirmedUpdate=current['token'])
        with Image.open(self.live/file) as image:
            self.assertEqual(image.getpixel((0,0)), (0,128,0,255))

    def test_same_revision_replacement_renews_receipt_and_priority_review(self):
        self.build(self.source, [self.rule('icon')])
        installed = install(self.plugin, self.source)
        review = self.call(inspect=True, priority=25)['updateReview']
        with self.assertRaisesRegex(ValueError, '重新预览'):
            self.call(update=True, priority=26, confirmedUpdate=review['token'])
        updated = self.call(update=True, priority=25, confirmedUpdate=review['token'])
        self.assertNotEqual(updated['revision'], installed['revision'])
        self.assertEqual(updated['priority'], 25)
        review = self.call(inspect=True)['updateReview']
        toggle(self.plugin, 'menu', False)
        with self.assertRaisesRegex(ValueError, '重新预览'):
            self.call(update=True, confirmedUpdate=review['token'])

    def test_save_as_disabled_does_not_override_or_copy_progress(self):
        self.build(self.source, [self.rule('background')])
        (self.source/'report.json').write_text(json.dumps({'package':'menu','revision':'exported'}))
        install(self.plugin, self.source)
        self.record('b/background','a')
        result = self.call(newId='other', disabled=True)
        self.assertFalse(result['active'])
        self.assertEqual(result['id'], 'other')
        receipt = json.loads((Path(result['path'])/'report.json').read_text())
        self.assertEqual(receipt, {'package':'other', 'revision':result['revision']})
        self.assertTrue((self.plugin/'disabled_mods/.textures/other/texture.ini').exists())
        self.assertTrue((self.live/'texture.ini').exists())
        self.assertFalse((self.progress.parent/'other').exists())
        with self.assertRaisesRegex(ValueError, '冲突'):
            dispatch(self.ctx, 'package', dict(id='other', enabled=True))
