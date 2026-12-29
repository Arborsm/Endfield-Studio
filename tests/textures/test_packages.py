from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PIL import Image

from studio.textures.manifest import render, validate
from studio.textures.packages import install, inventory, prepare, toggle
from studio.textures.sources import import_sources


class TexturePackages(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.plugin = self.root/'plugin'
        self.plugin.mkdir()
        self.out = self.root/'out'
        self.image = Image.new('RGBA', (6, 4), (100, 10, 40, 128))
        self.image.save(self.root/'source.png')
        self.rule = dict(id='menu', type='Sprite', scope='resource', all=1, name='menu', width=90, height=90,
                         frames=[dict(id='a', source='source.png')])
        self.draft = dict(id='example', name='Example', rules=[self.rule])

    def test_frames_and_isolation(self):
        self.rule['frames'] = [dict(id=str(i), source='source.png') for i in range(100)]
        prepare(self.root, self.draft, self.out)
        model = self.plugin/'mods/character/mod.ini'
        model.parent.mkdir(parents=True)
        model.write_text('model')
        install(self.plugin, self.out)
        toggle(self.plugin, 'example', False)
        self.assertTrue((self.plugin/'disabled_mods/.textures/example/texture.ini').is_file())
        toggle(self.plugin, 'example', True)
        self.assertEqual(len(next(inventory(self.plugin))['rules'][0]['files']), 100)
        self.assertEqual(model.read_text(), 'model')
        with self.assertRaises(FileExistsError):
            install(self.plugin, self.out)
        for name in ['Mod.InI.Off', 'mod.ini', 'texture.ini']:
            nested = self.out/'textures'/name
            nested.touch()
            with self.assertRaises(ValueError):
                install(self.plugin, self.out, update=True)
            nested.unlink()

    def test_legacy_migration_retains_source_and_disabled_conflict(self):
        source = self.plugin/'texture_mods/legacy'
        source.parent.mkdir()
        prepare(self.root, self.draft, source)
        before = (source/'texture.ini').read_bytes()
        self.assertIsNone(next(inventory(self.plugin))['active'])
        install(self.plugin, source)
        toggle(self.plugin, 'example', False)
        with self.assertRaises(FileExistsError):
            install(self.plugin, source)
        self.assertEqual([item['active'] for item in inventory(self.plugin)], [False, None])
        self.assertEqual((source/'texture.ini').read_bytes(), before)
        self.assertEqual((self.plugin/'disabled_mods/.textures/example/texture.ini').read_bytes(), before)

    def test_rollback(self):
        old = prepare(self.root, self.draft, self.out)
        install(self.plugin, self.out)
        rename = Path.rename

        def fail_commit(src, dst):
            if src.name == 'package':
                raise PermissionError(src)
            return rename(src, dst)

        with patch.object(Path, 'rename', fail_commit), self.assertRaises(PermissionError):
            install(self.plugin, self.out, update=True, priority=12)
        self.assertEqual(next(inventory(self.plugin))['revision'], old['revision'])

    def test_enable_requires_current_conflict_confirmation(self):
        from types import SimpleNamespace
        from studio.server.methods.textures import dispatch
        (self.root/'Endfield.exe').touch()
        ctx = SimpleNamespace(resource_root=Path.cwd(), data_root=self.root, settings=lambda: dict(game_dir=str(self.root)))
        prepare(self.root, self.draft, self.out)
        install(self.plugin, self.out)
        rival = install(self.plugin, self.out, new_id='second', priority=1)
        toggle(self.plugin, 'second', False)
        args = dict(id='second', enabled=True)
        with self.assertRaises(ValueError):
            dispatch(ctx, 'package', args)
        path = self.plugin/'disabled_mods/.textures'/rival['folder']
        preview = dispatch(ctx, 'package', dict(path=str(path), inspect=True))
        self.assertEqual(preview['conflicts'][0]['winner'], 'second')
        install(self.plugin, self.out, update=True, priority=2)
        with self.assertRaises(ValueError):
            dispatch(ctx, 'package', dict(args, confirmed=preview['conflicts']))
        self.assertTrue(path.exists())
        current = dispatch(ctx, 'package', dict(path=str(path), inspect=True))
        dispatch(ctx, 'package', dict(args, confirmed=current['conflicts']))
        self.assertFalse(path.exists())

    def test_boundaries(self):
        prepare(self.root, self.draft, self.out)
        path = self.out/'texture.ini'
        original = path.read_text()
        for field in ['file = ../source.png', 'file = C:/source.png', 'interval_seconds = 0',
                      'border = 50,0,50,0', 'border = 0,51,0,40', 'pivot = nan,0', 'ppu = -1', 'uv = 0,1,0', 'scope = control', 'frame.1 = source.png', 'all = 0']:
            key = field.split()[0]
            path.write_text('\n'.join(l for l in original.splitlines() if not l.startswith(key+' ='))+'\n'+field)
            with self.subTest(field=field), self.assertRaises(ValueError):
                validate(self.out)

    def test_sources(self):
        for ext in ['png', 'tga', 'webp', 'dds']:
            path = self.root/('image.'+ext)
            self.image.save(path)
            for fit in ['contain', 'crop', 'stretch']:
                result = render(path, (10, 10), fit)
                self.assertEqual(result.getpixel((5, 5))[3], 128)
                self.assertEqual(result.getpixel((0, 0))[3], 0 if fit == 'contain' else 128)
        (self.root/'one.ini').write_text('[ResourcePanel]\nfilename=source.png')
        (self.root/'two.ini').write_text('[Present]\nif $toggle == 1\nResourceX = ref ResourcePanel\nendif')
        rows = import_sources(self.root/'draft', [self.root], True)
        self.assertEqual(rows[0]['condition'], '$toggle == 1')
        self.assertEqual(rows[0]['alias'], 'ResourceX')
        self.assertNotIn('target', rows[0])
        self.assertTrue(all(r['unreferenced'] for r in rows[1:]))
    def test_sync_rows_share_master_ids_not_source_names(self):
        self.rule.update(group='daily', master=1, order='shuffle')
        self.draft['rules'].append(dict(self.rule, master=0, id='banner', name='banner',
                                        frames=[dict(original=True, id='b')]))
        info = prepare(self.root, self.draft, self.out)
        self.assertEqual(info['rules'][1]['items'], ['a'])
        self.assertEqual(info['rules'][1]['files'], ['@original'])
        self.draft['rules'][1]['frames'].clear()
        with self.assertRaises(ValueError):
            prepare(self.root, self.draft, self.root/'broken')
    def test_linked_pair_rolls_back_when_texture_destination_taken(self):
        from studio.textures.packages import link_model, linked_toggle
        prepare(self.root, self.draft, self.out)
        install(self.plugin, self.out)
        model = self.plugin/'mods/example-model/mod.ini'
        model.parent.mkdir()
        model.write_text('model')
        link_model(self.plugin, 'example', 'example-model')
        collision = self.plugin/'disabled_mods/.textures/example'
        collision.mkdir(parents=True)
        with self.assertRaises(FileExistsError):
            linked_toggle(self.plugin, 'example', False)
        self.assertTrue(model.exists())
        self.assertTrue((self.plugin/'mods/.textures/example/texture.ini').exists())
        collision.rmdir()
        linked_toggle(self.plugin, 'example', False)
        self.assertTrue((self.plugin/'disabled_mods/example-model/mod.ini').exists())
        link_model(self.plugin, 'example', '')
        linked_toggle(self.plugin, 'example', True)
        self.assertFalse(model.exists())
    def test_conditions_use_branch_order_not_resource_order(self):
        src = self.root/'efmi'
        src.mkdir()
        self.image.save(src/'a.png')
        self.image.save(src/'b.png')
        (src/'mod.ini').write_text('''[Constants]
global persist $style = 0
[ResourceA]
filename=a.png
[ResourceB]
filename=b.png
[Present]
if $style == 0
ResourceX = ref ResourceB
else
ResourceX = ref ResourceA
endif
''')
        rows = import_sources(self.root, [src], True)
        self.assertEqual([r['activeDefault'] for r in rows], [False, True])
        self.rule.update(frames=rows, variant='conditions', values={'$style': 0})
        result = prepare(self.root, self.draft, self.out)
        self.assertEqual(result['rules'][0]['items'], [rows[1]['id']])
        self.rule['values'] = {'$other': 0}
        with self.assertRaises(ValueError):
            prepare(self.root, self.draft, self.root/'broken')

    def test_asymmetric_nine_slice_preserves_all_cells_and_alpha(self):
        from studio.textures.manifest import sliced_preview
        original = Image.new('RGBA', (12, 10))
        expected = Image.new('RGBA', (22, 19))
        for image in (original, expected):
            xs, ys = [0, 2, image.width-4, image.width], [0, 3, image.height-1, image.height]
            for x in range(3):
                for y in range(3):
                    color = (x*60, y*70, 111, 20+x*60+y*25)
                    image.paste(color, (xs[x], ys[y], xs[x+1], ys[y+1]))
        preview = sliced_preview(original, '2,1,4,3', expected.size)
        self.assertEqual(preview.tobytes(), expected.tobytes())
        for size, axis in [((5, 10), 'horizontal'), ((12, 3), 'vertical')]:
            with self.assertRaisesRegex(ValueError, axis):
                sliced_preview(original, '2,1,4,3', size)

    def test_geometry_survives_edit_and_numeric_uv_overlaps(self):
        from studio.textures.packages import edit_package, overlaps
        self.rule.update(border='3,4,5,6', pivot=[.25, .75], ppu=125, textureWidth=92, textureHeight=92)
        prepare(self.root, self.draft, self.out)
        restored = edit_package(self.root, self.out)['rules'][0]
        for key in ('border', 'pivot', 'ppu', 'textureWidth', 'textureHeight'):
            self.assertEqual(restored[key], self.rule[key])
        raw = dict(type='RawImage', name='banner', scope='resource', width=90, height=90, uv='.1,.8,.5,-.4')
        self.assertTrue(overlaps(raw, dict(raw, uv='0.10000001, 0.8, 0.50, -0.40000')))
        self.assertFalse(overlaps(raw, dict(raw, uv='.1,.8,.5,.4')))

    def test_nine_slice_and_atlas_orientation(self):
        from studio.textures.manifest import sliced_preview
        self.image.putpixel((0, 0), (255, 0, 0, 255))
        self.image.putpixel((5, 3), (0, 255, 0, 255))
        self.image.save(self.root/'atlas.png')
        image = render(self.root/'atlas.png', region={'rect': [0, 0, 6, 4], 'rotation': 90,
                                                     'offset': [1, 1], 'canvas': [6, 8]})
        self.assertEqual(image.getpixel((1, 6)), (255, 0, 0, 255))
        self.assertEqual(image.getpixel((0, 0))[3], 0)
        large = sliced_preview(image, '2,2,2,2', (60, 80))
        self.assertEqual(large.getpixel((1, 78)), (255, 0, 0, 255))
        self.assertEqual(large.getpixel((58, 1)), (0, 255, 0, 255))
    def test_portable_roundtrip_and_conflicts(self):
        from studio.textures.packages import conflicts, edit_package, project
        original = prepare(self.root, self.draft, self.out)
        restored = edit_package(self.root, self.out)
        with self.assertRaises(FileExistsError):
            edit_package(self.root, self.out)
        again = prepare(project(self.root, 'example'), restored, self.root/'roundtrip')
        self.assertEqual(original['rules'], again['rules'])
        local = dict(original['rules'][0], scope='control', control='HUD/Icon', page='HUD')
        rival = dict(id='specific', active=True, priority=0, rules=[local])
        self.assertEqual(conflicts(original, [rival])[0]['winner'], 'specific')
        self.assertEqual(conflicts(dict(original, priority=2), [rival])[0]['winner'], 'example')
        self.assertFalse(conflicts(original, [dict(rival, active=False)]))
        self.assertIsNone(conflicts(original, [dict(original, id='another', active=True)])[0]['winner'])
        ranked = dict(original, id='ranked', active=True,
                      rules=[dict(original['rules'][0], rank=3, id='front')])
        warning, = conflicts(original, [ranked])
        self.assertEqual((warning['winner'], warning['winningBinding']), ('ranked', 'front'))
        self.assertEqual(conflicts(dict(ranked, priority=0), [rival])[0]['winner'], 'specific')
