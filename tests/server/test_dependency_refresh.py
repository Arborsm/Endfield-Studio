"""Dependency jobs must publish a verified state, not just a CLI exit code."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import io
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest import mock

from studio.deps import native_tools
from studio.deps.resolver import DependencyResolver
from studio.server.context import ServerContext
from studio.server.methods import deps, env


class DependencyRefreshTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ctx = ServerContext(self.root, self.root, io.BytesIO())
        self.rpc = {}
        deps.register(self.rpc)
        env.register(self.rpc)
        self.done = threading.Event()
        self.messages = []

        def capture(message):
            self.messages.append(message)
            if message['method'] == 'job.done':
                self.done.set()

        self.ctx.write = capture
        self.enterContext(mock.patch.dict(os.environ, {
            'EFF_NATIVE_TOOLS_DIR': '', 'EFF_RESOURCE_ROOT': str(self.root / 'resources'),
            native_tools.LOCAL_TOOLS_ONLY_ENV: '0',
        }))
        self.enterContext(mock.patch.object(native_tools, '_data_roots', return_value=[self.root / 'other']))
        self.enterContext(mock.patch.object(native_tools, '_SCAN_CACHE', None))
        self.enterContext(mock.patch.object(env, '_PROBE_CACHE', {}))
        self.enterContext(mock.patch.object(env, '_PROBE_TTL_SECONDS', 3600))

    def run_job(self, script, component='install-shared-tools', **params):
        self.done.clear()
        with mock.patch.object(deps, '_deps_cli_command', return_value=[sys.executable, '-c', script]):
            result = self.rpc['deps.install'](self.ctx, {'component': component, **params})
        self.assertTrue(self.done.wait(10))
        message = self.messages[-1]['params']
        self.assertEqual(message['jobId'], result['jobId'])
        return message

    def test_manual_probe_bypasses_negative_and_positive_legacy_cache(self):
        probe = self.rpc['deps.list']
        self.assertIn('shared_tools', probe(self.ctx, {})['missing'])
        pack = self.root / 'other/dependencies/eff-resources/tools/manual/nativepack'
        pack.mkdir(parents=True)
        for name in native_tools.NATIVE_TOOL_FILES:
            (pack / name).write_bytes(b'EFF_ControlProgram_ScriptVersion')
        entry = probe(self.ctx, {'force': True})['deps']['shared_tools']
        self.assertTrue(entry['ok'])
        self.assertTrue(entry['reused'])
        self.assertEqual(Path(entry['path']), pack.parent.resolve())
        (pack / 'texconv.exe').unlink()
        self.assertFalse(probe(self.ctx, {'force': True})['deps']['shared_tools']['ok'])

    def test_success_publishes_fresh_snapshot_and_missing_files_reject_success(self):
        self.assertIn('shared_tools', self.rpc['deps.list'](self.ctx, {})['missing'])
        script = (
            "from pathlib import Path; p=Path('resources/tools/new/nativepack'); "
            "p.mkdir(parents=True); "
            f"[(p/name).write_bytes(b'EFF_ControlProgram_ScriptVersion') for name in {native_tools.NATIVE_TOOL_FILES!r}]"
        )
        job = self.run_job(script)
        self.assertEqual(job['status'], 'done', job['error'])
        snapshot = self.rpc['env.probe'](self.ctx, {})['env']
        self.assertTrue(snapshot['shared_tools']['ok'])
        self.assertEqual(Path(snapshot['shared_tools']['path']), (self.root / 'resources/tools/new').resolve())
        job = self.run_job("from pathlib import Path; Path('resources/tools/new/nativepack/texconv.exe').unlink()")
        self.assertEqual(job['status'], 'error')
        self.assertNotEqual(job['exitCode'], 0)
        self.assertIn('EFF Shared Native Tools', job['error'])
        self.assertIn('shared_tools', self.rpc['deps.list'](self.ctx, {})['missing'])

    def test_batch_checks_only_requested_components_and_uses_explicit_paths(self):
        def probe(**kwargs):
            return {
                'blender': {'ok': kwargs['explicit_blender'] == 'chosen'},
                'eff_addon': {'ok': False, 'name': 'EFF_Blender', 'hint': 'invalid addon'},
                'shared_tools': {'ok': True},
            }

        with mock.patch.object(DependencyResolver, 'probe_all', side_effect=probe):
            job = self.run_job('pass', 'all', components=['blender', 'shared-tools'], blender='chosen')
            self.assertEqual(job['status'], 'done', job['error'])
            job = self.run_job('pass', 'all', components=['addon', 'shared-tools'])
            self.assertEqual(job['status'], 'error')
            self.assertIn('invalid addon', job['error'])
            self.assertNotIn('blender:', job['error'])
            job = self.run_job('pass', 'uninstall-switcher')
            self.assertEqual(job['status'], 'done')

    def test_dotnet_verifies_the_requested_runtime_and_wine_prefix(self):
        prefix = self.root / 'wine'
        status = {'dotnet10DesktopVersion': '', 'hostDotnet10': True, 'prefix': str(prefix)}
        with mock.patch.object(deps.wine_status_module, 'wine_status', return_value=status) as check:
            job = self.run_job('pass', 'wine-dotnet', winePrefix=str(prefix))
            self.assertEqual(job['status'], 'error')
            self.assertIn(str(prefix), job['error'])
            self.assertEqual(check.call_args.args[0], str(prefix))
            self.assertEqual(self.run_job('pass', 'host-dotnet')['status'], 'done')

    def test_cancel_and_nonzero_exit_drop_cached_failures_without_masking_exit_status(self):
        with mock.patch.object(DependencyResolver, 'probe_all') as probe:
            for cancel in (False, True):
                probe.return_value = {'blender': {'ok': False}}
                self.rpc['deps.list'](self.ctx, {'force': True})
                probe.return_value = {'blender': {'ok': True}}
                if cancel:
                    self.done.clear()
                    command = [sys.executable, '-c', 'import time; time.sleep(30)']
                    with mock.patch.object(deps, '_deps_cli_command', return_value=command):
                        job = self.rpc['deps.install'](self.ctx, {'component': 'blender'})
                    self.assertTrue(self.rpc['deps.cancel'](self.ctx, job)['cancelled'])
                    self.assertTrue(self.done.wait(5))
                    self.assertEqual(self.messages[-1]['params']['status'], 'cancelled')
                else:
                    job = self.run_job('raise SystemExit(7)', 'blender')
                    self.assertEqual(job['exitCode'], 7)
                    self.assertEqual(job['status'], 'error')
                self.assertTrue(self.rpc['deps.list'](self.ctx, {})['deps']['blender']['ok'])

    def test_probe_started_before_failed_install_cannot_resurrect_old_cache(self):
        entered, release = threading.Event(), threading.Event()

        def probe(**kwargs):
            if not entered.is_set():
                entered.set()
                self.assertTrue(release.wait(10))
                return {'shared_tools': {'ok': False}}
            return {'shared_tools': {'ok': True}}

        with mock.patch.object(DependencyResolver, 'probe_all', side_effect=probe), ThreadPoolExecutor(1) as pool:
            old = pool.submit(self.rpc['deps.list'], self.ctx, {})
            try:
                self.assertTrue(entered.wait(5))
                self.assertEqual(self.run_job('raise SystemExit(2)')['status'], 'error')
            finally:
                release.set()
            self.assertIn('shared_tools', old.result()['missing'])
            self.assertNotIn('shared_tools', self.rpc['deps.list'](self.ctx, {})['missing'])
