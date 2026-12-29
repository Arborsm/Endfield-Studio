from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from PIL import Image

from studio.textures.packages import prepare, select_variant
from studio.textures.sources import import_sources


class VariantSources(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.src = self.root/'src'
        self.src.mkdir()
        for i in (0, 1):
            Image.new('RGBA', (4, 4), (i*255, 0, 0, 255)).save(self.src/f'{i}.png')

    def test_local_and_qualified_uses_do_not_fan_out_across_lod_files(self):
        for n in (0, 1):
            (self.src/f'{n}.ini').write_text(f'''namespace=level{n}
[Constants]
global $style = {n}
[ResourcePanel]
filename={n}.png
[Present]
if $style == 0
ps-t0=ResourcePanel
endif
''')
        (self.src/'ui.ini').write_text(r'''[Present]
if $\level1\style == 1
ps-t1=Resource\level1\Panel
endif
ps-t2=ResourcePanel
''')
        rows = import_sources(self.root, [self.src], True)
        local = [r for r in rows if r.get('alias') == 'ps-t0']
        self.assertEqual([(r['file'], r['activeDefault']) for r in local], [('0.png', True), ('1.png', False)])
        qualified, = [r for r in rows if r.get('alias') == 'ps-t1']
        self.assertEqual((qualified['ini'], qualified['resourceIni'], qualified['line']), ('ui.ini','1.ini',3))
        self.assertIn('→ 3: ps-t1=', qualified['excerpt'])
        self.assertTrue(qualified['activeDefault'])
        ambiguous, = [r for r in rows if r.get('alias') == 'ps-t2']
        self.assertIn('不唯一', ambiguous['error'])
        self.assertNotIn('source', ambiguous)

    def test_nested_disjunction_requires_inner_arm_and_rejects_unknowns(self):
        (self.src/'model.ini').write_text('''[Constants]
global $a = 1
global $b = 0
[ResourcePanel]
filename=0.png
[Present]
if $a == 1 || $a == 2
if $b
ps-t0=ResourcePanel
endif
endif
if $notdeclared == 0
ps-t1=ResourcePanel
endif
''')
        rows = import_sources(self.root,[self.src],True)
        outer, unknown = rows[:2]
        self.assertFalse(outer['activeDefault'])
        self.assertIsNone(unknown['activeDefault'])
        rule = dict(variant='conditions', frames=[outer], values={'$a':1,'$b':0}, fallback='@original')
        self.assertTrue(select_variant(rule)['original'])
        rule['values']['$b'] = 1
        self.assertEqual(select_variant(rule)['id'], outer['id'])
        with self.assertRaises(ValueError):
            select_variant(dict(rule, frames=[dict(unknown, variables=[])]))

    def test_run_chain_carries_alias_guards_and_source_across_namespace(self):
        (self.src/'main.ini').write_text(r"""[Constants]
global $style = 1
[ResourceA]
filename=0.png
[ResourceB]
filename=1.png
[Present]
Resource\ui\Icon = reference ResourceA
if $style == 1
Resource\ui\Icon = ref ResourceB
endif
run = CommandList\ui\Show
Resource\ui\Icon = null
run = CommandList\ui\Show
""")
        (self.src/'helper.ini').write_text(r"""namespace=ui
[Constants]
global $visible = 1
[CommandListShow]
if $visible
ResourceCurrent = copy ResourceIcon
run = CommandListBind
endif
[CommandListBind]
ps-t1 = res ResourceCurrent
""")
        rows = import_sources(self.root, [self.src], True)
        self.assertEqual(len(rows), 2)
        for row in rows:
            self.assertEqual((row['ini'], row['line'], row['alias']), ('helper.ini', 10, 'ps-t1'))
            self.assertEqual(row['resourceIni'], 'main.ini')
            self.assertIn('main.ini:12', row['trace'][1])
            self.assertIn('helper.ini:6', row['trace'][2])
            self.assertNotIn('target', row)
        self.assertEqual([r['activeDefault'] for r in rows], [False, True])
        rule = dict(variant='conditions', frames=rows, fallback='@original')
        for style in (0, 1):
            values = {'$visible':1, '$style':style}
            self.assertEqual(select_variant(dict(rule, values=values))['file'], f'{style}.png')
            values['$visible'] = 0
            self.assertTrue(select_variant(dict(rule, values=values))['original'])

    def test_alias_cleared_in_branch_does_not_leak_into_next_call(self):
        (self.src/'main.ini').write_text("""[Constants]
global $style = 1
[ResourceA]
filename=0.png
[ResourceB]
filename=1.png
[Present]
if $style
ResourceTmp = ref ResourceA
run = CommandListBind
ResourceTmp = null
endif
ResourceTmp = ref ResourceB
run = CommandListBind
[CommandListBind]
ps-t1 = ResourceTmp
run = CommandListBind
""")
        rows = import_sources(self.root, [self.src], True)
        uses = [r for r in rows if r.get('alias') == 'ps-t1']
        self.assertEqual([r['file'] for r in uses], ['0.png', '1.png'])
        self.assertEqual([r['condition'] for r in uses], ['$style', ''])
        self.assertTrue(any('循环' in r.get('error', '') and r['line'] == 17 for r in rows))

    def test_conditional_override_preserves_file_backed_default(self):
        (self.src/'main.ini').write_text("""[Constants]
global $alt = 0
[resourceA]
filename=0.png
[ResourceB]
filename=1.png
[Present]
if $alt
ResourceA = ref ResourceB
endif
ps-t3 = ResourceA
""")
        rows = import_sources(self.root, [self.src], True)
        self.assertEqual([(r['file'], r['activeDefault']) for r in rows], [('0.png', True), ('1.png', False)])
        self.assertTrue(all(r['alias'] == 'ps-t3' for r in rows))

    def test_fixed_preserves_alternatives_and_original_is_portable(self):
        frames = [dict(id=f'f{i}', source=f'{i}.png', condition=f'$style == {i}', defaults={'$style':0})
                  for i in (0,1)]
        rule = dict(id='icon', scope='resource', type='Sprite', all=1, name='icon', width=4, height=4,
                    frames=frames, variant='fixed', fallback='f1')
        draft = dict(id='sample', name='Sample', rules=[rule])
        info = prepare(self.src, draft, self.root/'fixed')
        self.assertEqual(info['rules'][0]['items'], ['f1'])
        self.assertEqual(len(rule['frames']),2)
        rule.update(variant='conditions', values={'$style':2}, fallback='@original')
        info = prepare(self.src, draft, self.root/'original')
        self.assertEqual(info['rules'][0]['files'], ['@original'])
        self.assertFalse(list((self.root/'original').rglob('*.png')))
        rule.pop('variant')
        with self.assertRaises(ValueError):
            prepare(self.src, draft, self.root/'implicit-carousel')
