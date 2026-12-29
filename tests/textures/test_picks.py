from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock

from studio.textures.packages import write_json
from studio.textures.picks import records, pick_source


class PickTest(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.folder = self.root/'ui_texture_state/picks'
        self.record = dict(id='42', name='menu', page='main', control='main/button', type='Sprite',
                           texture='atlas', textureWidth=92, textureHeight=92, width=90, height=90,
                           rect='1,1,90,90', exportRequested=True)

    def test_reconnect_is_idempotent_and_bad_record_isolated(self):
        write_json(self.folder/'42.json', dict(self.record, source='ignore', scope='resource', all=1))
        write_json(self.folder/'43.json', self.record)
        (self.folder/'44.json').write_text('{')
        items, errors = records(self.root)
        self.assertEqual(len(items), 1)
        self.assertEqual(len(errors), 2)
        self.assertEqual(items[0], dict(self.record, scope='control', frames=[]))
        self.assertEqual(records(self.root), (items, errors))

    def test_geometry_disambiguates_pick_and_invalid_records_are_isolated(self):
        catalog = Mock()
        picked = dict(self.record, border='3,4,5,6', pivot=[.25, .75], ppu=125, uv='')
        write_json(self.folder/'42.json', picked)
        write_json(self.folder/'43.json', dict(picked, id='43', pivot=[1]))
        items, errors = records(self.root)
        self.assertEqual(len(errors), 1)
        args = dict(assetId=1, version='v')
        detail = dict(picked, kind='Sprite', border='3.0,4.0,5.0,6.0')
        catalog.detail.return_value = detail
        self.assertEqual(pick_source(catalog, self.root, items[0], args), detail)
        for fields in [dict(border='3,5,4,6'), dict(pivot=[.5,.5]), dict(ppu=100)]:
            catalog.detail.return_value = dict(detail, **fields)
            with self.assertRaises(ValueError):
                pick_source(catalog, self.root, items[0], args)

    def test_same_name_is_not_a_binding_or_export(self):
        catalog = Mock()
        catalog.search.return_value = [{'assetId':1}, {'assetId':2}]
        self.assertEqual(pick_source(catalog, self.root, self.record, {}), catalog.search.return_value)
        catalog.detail.assert_not_called()
        src = self.root/'source.png'
        src.write_bytes(b'original')
        args = dict(assetId=2, version='v', output=str(self.root))
        detail = dict(self.record, original=str(src), kind='Sprite', assetId=2)
        for fields in [dict(rect='0,0,90,90'), dict(texture='other'), dict(textureWidth=93), dict(kind='Texture2D')]:
            catalog.detail.return_value = dict(detail, **fields)
            with self.assertRaises(ValueError):
                pick_source(catalog, self.root, self.record, args)
        self.assertFalse(list(self.root.glob('pick-*.png')))
        catalog.detail.return_value = detail
        with self.assertRaises(ValueError):
            pick_source(catalog, self.root, dict(self.record, dynamic=True), args)
        result = pick_source(catalog, self.root, self.record, args)
        self.assertEqual(Path(result['path']).read_bytes(), b'original')
        with self.assertRaises(FileExistsError):
            pick_source(catalog, self.root, self.record, args)
