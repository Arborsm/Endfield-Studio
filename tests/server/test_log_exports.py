"""Tauri log export and diagnostic-package backend tests."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from tests import _bootstrap  # noqa: F401
from studio.deps.resolver import DependencyResolver
from studio.paths import DATA_ROOT_ENV
from studio.server.context import ServerContext
from studio.server.methods.logs import write_console_log, write_diagnostic_zip
from studio.version import APP_NAME, APP_VERSION


class LogExportTests(unittest.TestCase):
    def _ctx(self, root: Path) -> ServerContext:
        sink = open(os.devnull, 'wb')
        self.addCleanup(sink.close)
        return ServerContext(root, root, sink)

    def test_write_console_log_preserves_unfiltered_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dest = root / 'console.log'
            ctx = self._ctx(root)
            result = write_console_log(ctx, dest, '[job-1] first\n[job-2] WARNING second')
            data = dest.read_text(encoding='utf-8')
            self.assertTrue(data.startswith(f'{APP_NAME} session log\nversion: {APP_VERSION}\n'))
            self.assertIn('\nexported: ', data)
            self.assertTrue(data.endswith('[job-1] first\n[job-2] WARNING second\n'))
            self.assertEqual(result['lines'], len(data.splitlines()))

    def test_diagnostic_zip_contains_console_env_logs_reports_and_game_logs(self):
        with tempfile.TemporaryDirectory() as tmp_raw:
            root = Path(tmp_raw)
            conv = root / 'work' / 'jobs' / 'convert' / 'SampleMod' / 'logs'
            conv.mkdir(parents=True)
            (conv / '00_slotmap.log').write_text('slotmap log\n', encoding='utf-8')
            (conv / '01_fast_pipeline.log').write_text('pipeline log\n', encoding='utf-8')
            reports = root / 'outputs' / 'reports'
            reports.mkdir(parents=True)
            (reports / 'sample-conversion-report.json').write_text('{"ok": true}\n', encoding='utf-8')
            game = root / 'fake-game'
            plugin = game / 'plugin'
            plugin.mkdir(parents=True)
            (plugin / 'eff_log.txt').write_text('eff runtime log\n', encoding='utf-8')
            (plugin / 'eff_mod_switcher_log.txt').write_text('switcher log\n', encoding='utf-8')
            (root / 'work' / 'config').mkdir(parents=True, exist_ok=True)
            (root / 'work' / 'config' / 'gui-settings.json').write_text(json.dumps({'game_dir': str(game)}), encoding='utf-8')

            with (
                mock.patch.dict(os.environ, {DATA_ROOT_ENV: str(root)}),
                mock.patch.object(
                    DependencyResolver,
                    'probe_all',
                    return_value={'blender': {'ok': True, 'path': 'x'}},
                ),
            ):
                ctx = self._ctx(root)
                dest = root / 'diag.zip'
                result = write_diagnostic_zip(ctx, dest, '[job-1] export me\n')

            self.assertGreaterEqual(result['fileCount'], 7)
            with zipfile.ZipFile(dest) as zf:
                names = set(zf.namelist())
                self.assertIn('studio_console.log', names)
                self.assertIn('env_summary.json', names)
                self.assertIn('diagnostic_manifest.json', names)
                self.assertIn('convert_logs/01-SampleMod/00_slotmap.log', names)
                self.assertIn('convert_logs/01-SampleMod/01_fast_pipeline.log', names)
                self.assertIn('reports/sample-conversion-report.json', names)
                self.assertIn('game_logs/plugin_eff_log.txt', names)
                self.assertIn('game_logs/plugin_eff_mod_switcher_log.txt', names)
                self.assertEqual(zf.read('studio_console.log').decode('utf-8'), '[job-1] export me\n')
                env = json.loads(zf.read('env_summary.json').decode('utf-8'))
                self.assertEqual(env['env_info']['blender']['ok'], True)
                self.assertEqual(env['settings']['game_dir'], str(game))
                manifest = json.loads(zf.read('diagnostic_manifest.json').decode('utf-8'))
                self.assertIn('studio_console.log', manifest['files'])

    def test_diagnostic_zip_records_missing_sources_explicitly(self):
        with tempfile.TemporaryDirectory() as tmp_raw:
            root = Path(tmp_raw)
            with (
                mock.patch.dict(os.environ, {DATA_ROOT_ENV: str(root)}),
                mock.patch.object(DependencyResolver, 'probe_all', return_value={}),
            ):
                ctx = self._ctx(root)
                dest = root / 'diag.zip'
                write_diagnostic_zip(ctx, dest, '')
            with zipfile.ZipFile(dest) as zf:
                names = set(zf.namelist())
                self.assertIn('convert_logs/README.txt', names)
                self.assertIn('reports/README.txt', names)
                self.assertIn('game_logs/README.txt', names)
                self.assertEqual(zf.read('studio_console.log').decode('utf-8'), '(empty)\n')


if __name__ == '__main__':
    unittest.main()
