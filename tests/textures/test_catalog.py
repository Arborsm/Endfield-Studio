from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import json
import unittest
from unittest.mock import patch

from studio.server.methods.textures import dispatch
from studio.textures.catalog import Catalog
from studio.textures.packages import write_json


class CatalogJobs(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.index = self.root/'test.eidx'
        self.index.write_bytes(b'index')
        self.game = self.root/'game'
        self.game.mkdir()
        (self.game/'Endfield.exe').touch()
        self.enterContext(patch('studio.textures.catalog.default_eidx_path', return_value=self.index))
        self.enterContext(patch('studio.textures.catalog.records', return_value=[
            ('menu', 'assets/ui/menu', 'Sprite', '8153664483517163388', 'bundle', 'ui'),
            ('menu', 'assets/ui/menu', 'Texture2D', '19', 'bundle', 'ui'),
        ]))
        self.catalog = Catalog(self.root)

    def test_dimension_filter_and_version_isolation(self):
        c = self.catalog
        c.remember_size(1, 90, 90)
        c.remember_size(2, 92, 92)
        self.assertEqual(c.search(width=90, height=90)[0]['pathId'], '8153664483517163388')
        self.assertEqual(c.search(width=92)[0]['kind'], 'Texture2D')
        self.assertFalse(c.search(width=92, height=90))
        self.index.write_bytes(b'updated')
        current = Catalog(self.root)
        self.assertFalse(current.search(width=90))
        self.assertEqual([v['version'] for v in current.versions()], [current.version, c.version])
        history = Catalog(self.root, c.version)
        self.assertEqual(history.search(width=90)[0]['assetId'], 1)
        with self.assertRaises(ValueError):
            history.measure(self.game, c.search()[0])
        with self.assertRaises(ValueError):
            Catalog(self.root, '../old')
        write_json(self.index.with_name('.last-verified.json'), dict(game=str(self.game), exe_size=10))
        with self.assertRaises(ValueError):
            current.check_game(self.game)

    def test_cancel_retry_skips_success_and_preserves_output(self):
        job = SimpleNamespace(cancel_requested=False, id='1')
        reports = []

        def run(kind, label, worker):
            def progress(payload):
                if not reports and payload['percent'] >= 66:
                    job.cancel_requested = True
            reports.append(worker(job, progress, lambda _: None))
            return job

        ctx = SimpleNamespace(settings=lambda: dict(game_dir=str(self.game)), data_root=self.root,
                              jobs=SimpleNamespace(start_callable=run))
        output = self.root/'output'
        output.mkdir()
        (output/'2.png').write_bytes(b'user')
        source = self.root/'image.png'
        source.write_bytes(b'export')
        assets = [dict(assetId=n, version=self.catalog.version) for n in [1, 2, 3]]
        with patch.object(Catalog, 'detail', return_value=dict(original=str(source))) as read:
            dispatch(ctx, 'batch', dict(assets=assets, output=str(output)))
            self.assertEqual((output/'2.png').read_bytes(), b'user')
            self.assertEqual(reports[0]['pending'], 2)
            self.assertEqual(reports[0]['failed'], 1)
            self.assertTrue(json.loads(reports[0]['report'].read_text('utf-8'))['cancelled'])
            job.cancel_requested = False
            dispatch(ctx, 'batch', dict(retry=reports[0]['retry'], output=str(self.root)))
            self.assertEqual([c.args[-1] for c in read.call_args_list], [1, 2, 2, 3])
            self.assertEqual(reports[1]['pending'], 0)
            self.assertNotEqual(reports[0]['report'], reports[1]['report'])
            self.assertEqual((self.root/'3.png').read_bytes(), b'export')
