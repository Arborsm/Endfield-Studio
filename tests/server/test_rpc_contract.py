"""Contract tests for the studio JSON-RPC backend.

These tests pin the wire contract the Tauri/React frontend depends on:
method surface, notification ordering, error codes, job lifecycle and the
conversion-command builder. They run fully headless (no PySide6, no Tauri).
"""
from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

EXPECTED_METHODS = {
    'app.info', 'app.changelog', 'app.shutdown', 'app.setLanguage', 'app.checkUpdates', 'app.downloadSelfUpdate',
    'app.launcherState', 'app.pickDirectory', 'app.pickFile', 'app.pickSaveFile', 'app.openPath',
    'app.cacheSummary', 'app.clearCache', 'fs.roots',
    'settings.get', 'settings.set', 'settings.setWallpaper', 'settings.getDataRoot', 'settings.setDataRoot',
    'env.probe',
    'deps.list', 'deps.install', 'deps.cancel', 'deps.wineStatus',
    'deps.aiRigging.status', 'deps.aiRigging.installRuntime',
    'deps.aiRigging.downloadModel', 'deps.aiRigging.importModel', 'deps.aiRigging.remove',
    'chars.list', 'chars.detect',
    'efmi.detectDirs', 'efmi.scan', 'efmi.inspect', 'efmi.convert', 'efmi.preparePaths',
    'eff.lod.inspect', 'eff.lod.generate', 'eff.lod.revert', 'eff.source.generate',
    'eff.optimize.inspect', 'eff.optimize.textures', 'eff.optimize.revertTextures', 'eff.optimize.clearBackup',
    'profile.get', 'profile.save', 'profile.validate',
    'ai.providers', 'ai.catalog', 'ai.saveProvider', 'ai.deleteProvider',
    'ai.saveRoles', 'ai.syncModelsDev', 'ai.fetchModels', 'ai.importOmp',
    'ai.testConnection', 'ai.collectContext', 'ai.externalClis', 'ai.diagnose',
    'ai.usage', 'ai.resetUsage', 'ai.deepseekBalance',
    'ai.deepseekAccountStatus', 'ai.deepseekAccountSignIn',
    'ai.deepseekAccountCancelSignIn', 'ai.deepseekAccountSignOut',
    'queue.list', 'queue.add', 'queue.ingest', 'queue.update', 'queue.clear', 'queue.retryFailed', 'queue.remove', 'queue.reorder', 'queue.start', 'queue.cancel',
    'logs.list', 'logs.read', 'logs.export', 'logs.exportDiagnostic',
    'job.status', 'job.cancel', 'job.clearFinished',
    'library.scan', 'library.activate', 'library.deactivate', 'library.archive',
    'library.delete', 'library.import', 'library.getSwitches', 'library.saveSwitches',
    'library.textureDiagnostics', 'library.optimizeTextures', 'library.drop', 'library.efmiBatch',
    'textures.list', 'textures.pick', 'textures.versions', 'textures.search', 'textures.thumbnail', 'textures.detail', 'textures.material', 'textures.batch', 'textures.sources', 'textures.preview',
    'textures.variant', 'textures.release', 'textures.load', 'textures.save', 'textures.check', 'textures.export', 'textures.publish',
    'textures.package', 'textures.status', 'textures.plugin', 'textures.refresh',
    'texturePerf.import', 'texturePerf.compare',
    'library.profiles.list', 'library.profiles.save', 'library.profiles.apply', 'library.profiles.delete',
    'library.rename', 'library.trash.list', 'library.restore', 'library.purge',
    'library.ignore', 'library.unignore', 'library.groups.list', 'library.groups.save',
    'library.modDetails', 'library.updateModMeta', 'library.batchAction', 'library.reconvert',
    'library.sourceArchive.summary', 'library.sourceArchive.clear', 'library.sourceArchive.remove',
    'viewer.describe', 'viewer.texture', 'viewer.clips', 'viewer.fetchClip', 'viewer.potential', 'viewer.motionAsset', 'viewer.stage', 'viewer.decoClip', 'viewer.saveState', 'viewer.listPackages', 'viewer.faceRig', 'viewer.savePreview',
    'gb.categories', 'gb.feed', 'gb.detail', 'gb.posts', 'gb.postReplies', 'gb.updates',
    'gb.download.start', 'gb.download.redeploy', 'gb.download.list', 'gb.download.cancel', 'gb.download.remove', 'gb.download.clear',
    'ecosystem.list', 'ecosystem.status', 'ecosystem.toggleRuntime', 'ecosystem.launchGame',
    'ecosystem.mods.scan', 'ecosystem.mods.toggle', 'ecosystem.mods.delete', 'ecosystem.mods.import',
    'ecosystem.bem.saveSelection', 'ecosystem.convert', 'ecosystem.drop',
    'workshop.inspect', 'workshop.listPresets', 'workshop.estimateGlow', 'workshop.extractMask',
    'workshop.previewDiff', 'workshop.apply', 'workshop.listBackups', 'workshop.restoreBackup',
    'workshop.autorig.detect', 'workshop.autorig.solve', 'workshop.autorig.apply', 'workshop.ai.run',
}


class MethodSurfaceTest(unittest.TestCase):
    def test_registry_matches_contract(self):
        import studio.server.methods as methods
        registry = methods.build_registry()
        missing = EXPECTED_METHODS - set(registry)
        extra = set(registry) - EXPECTED_METHODS
        self.assertFalse(missing, f'missing methods: {sorted(missing)}')
        self.assertFalse(extra, f'unexpected methods: {sorted(extra)}')

    def test_no_qt_imports_in_backend(self):
        # Run in a clean subprocess: other tests in this suite legitimately
        # pull PySide6 into the shared interpreter, so in-process checks
        # cannot tell who imported it.
        helper = Path(__file__).resolve().parents[1] / 'headless_qt_check.py'
        proc = subprocess.run([sys.executable, str(helper)], capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr[-500:])
        self.assertIn('clean', proc.stdout)


class ViewerMaterialPropsTest(unittest.TestCase):
    def test_stocking_material_uses_authored_silk_switch_and_dye(self):
        from studio.server.methods.viewer import _extract_material_props

        material = '\n'.join([
            'float._SilkStockings=1', 'float._Pantyhose=0',
            'float._SilkStockingsMinAffect=0', 'float._SilkStockingsMaxAffect=0.9',
            'value4._SilkStockingsColor=0.22352937,0.19424832,0.19215682,1',
            'value4._SilkStockingsDryColor=1,1,1,1',
        ])
        props = _extract_material_props({'cloth': material})['cloth']
        self.assertTrue(props['silkStockings'])
        self.assertEqual((props['stockingMin'], props['stockingMax']), (0, 0.9))
        self.assertEqual(props['stockingColor'], [0.22352937, 0.19424832, 0.19215682, 1])
        self.assertEqual(props['stockingDryColor'], [1, 1, 1, 1])

    def test_alpha_test_flags_on_cloth_decals_and_opaque_skin(self):
        from studio.server.methods.viewer import _extract_material_props

        props = _extract_material_props({
            'decal': 'float._AlphaClip=0\nfloat._EnableAlphaTest=1\nfloat._AlphaClipThreshold=0.5',
            'skin': 'float._AlphaClip=0\nfloat._EnableAlphaTest=0',
        })
        self.assertTrue(props['decal']['alphaClip'])
        self.assertEqual(props['decal']['cutoff'], 0.5)
        self.assertFalse(props['skin']['alphaClip'])

    def test_effmat_explicit_edits_override_embedded_unity_json_dump(self):
        from studio.server.methods.viewer import _extract_material_props

        vanilla_on = json.dumps({
            'value': {
                'm_ValidKeywords': ['_EMISSION', '_NORMALMAP'],
                'm_SavedProperties': {
                    'm_Floats': [{'first': '_UseEmission', 'second': 1.0}],
                    'm_Colors': [{'first': '_EmissionColor', 'second': {'r': 1, 'g': 1, 'b': 1, 'a': 1}}],
                },
            }
        })
        vanilla_off = json.dumps({
            'value': {
                'm_ValidKeywords': ['_NORMALMAP'],
                'm_SavedProperties': {
                    'm_Floats': [{'first': '_UseEmission', 'second': 0.0}],
                    'm_Colors': [{'first': '_EmissionColor', 'second': {'r': 0, 'g': 0, 'b': 0, 'a': 1}}],
                },
            }
        })
        props = _extract_material_props({
            'glow_on': (
                f'format=EFFMAT\nfloat._UseEmission=1\nvalue4._EmissionColor=1,1,1,1\n'
                f'keyword._EMISSION=1\n;EFF_MATERIAL_IMPORT={vanilla_off}\n'
            ),
            'glow_off': (
                f'format=EFFMAT\nfloat._UseEmission=0\nkeyword._EMISSION=0\n'
                f';EFF_MATERIAL_IMPORT={vanilla_on}\n'
            ),
        })
        self.assertTrue(props['glow_on']['useEmission'])
        self.assertEqual(props['glow_on']['emissionColor'], [1.0, 1.0, 1.0, 1.0])
        self.assertIn('_EMISSION', props['glow_on']['keywords'])
        self.assertFalse(props['glow_off']['useEmission'])
        self.assertNotIn('_EMISSION', props['glow_off']['keywords'])


class ConvertCommandTest(unittest.TestCase):
    """The command builder must mirror the legacy GUI flag mapping."""

    def _ctx(self):
        from studio.server.context import ServerContext
        sink = open(os.devnull, 'wb')
        self.addCleanup(sink.close)
        return ServerContext(REPO, REPO, sink)

    def test_minimal_command(self):
        from studio.server.methods.efmi import build_convert_command
        cmd = build_convert_command(self._ctx(), {'modDir': 'D:/mods/foo'})
        joined = ' '.join(cmd)
        self.assertIn('--mod D:/mods/foo', joined)
        self.assertIn('--lods 0,1,2,3', joined)
        self.assertIn('--yes', joined)
        self.assertIn('--non-interactive', joined)
        self.assertNotIn('--install', joined)

    def test_full_option_mapping(self):
        from studio.server.methods.efmi import build_convert_command
        cmd = build_convert_command(self._ctx(), {
            'modDir': 'D:/mods/foo', 'character': 'lino', 'eff': 'm.eff', 'out': 'D:/out',
            'installDir': 'D:/game/plugin/mods', 'blender': 'C:/blender/blender.exe', 'game': 'D:/game',
            'switches': False, 'colors': False, 'ttl': False, 'physics': 'inherit', 'audit': True,
            'bakeShapes': True, 'bodyBase': False,
            'maxTextureSize': 1024, 'allowDownload': False, 'lods': '0,1',
        })
        joined = ' '.join(cmd)
        for fragment in (
            '--character lino', '--eff m.eff', '--out D:/out',
            '--install D:/game/plugin/mods', '--blender C:/blender/blender.exe', '--game D:/game',
            '--no-switches', '--no-colors', '--no-ttl', '--physics inherit', '--audit',
            '--bake-shapes', '--no-body-base',
            '--max-texture-size 1024', '--no-download', '--lods 0,1',
        ):
            self.assertIn(fragment, joined, fragment)

    def test_default_texture_size_zero_omits_flag(self):
        from studio.server.methods.efmi import build_convert_command
        cmd = build_convert_command(self._ctx(), {'modDir': 'x', 'maxTextureSize': 0})
        self.assertNotIn('--max-texture-size', ' '.join(cmd))

    def test_studio_panel_opt_out_leaves_native_controls_enabled(self):
        from studio.cli.convert import build_arg_parser
        from studio.ecosystems.bem.adapter import build_bem_convert_command
        from studio.server.methods.efmi import build_convert_command

        ctx = self._ctx()
        base = {'modDir': 'x'}
        off = {**base, 'generateStudioPanel': False}
        parser = build_arg_parser()
        defaults = vars(parser.parse_args(build_convert_command(ctx, base)[2:]))
        disabled = vars(parser.parse_args(build_convert_command(ctx, off)[2:]))
        self.assertFalse(defaults['no_studio_panel'])
        self.assertEqual(disabled, {**defaults, 'no_studio_panel': True})
        self.assertEqual(build_bem_convert_command(ctx, off), build_bem_convert_command(ctx, base))

    def test_force_out_is_opt_in(self):
        from studio.server.methods.efmi import build_convert_command
        on = build_convert_command(self._ctx(), {'modDir': 'x', 'forceOut': True})
        self.assertIn('--force-out', on)
        base = build_convert_command(self._ctx(), {'modDir': 'x'})
        self.assertNotIn('--force-out', base)
        self.assertEqual(
            build_convert_command(self._ctx(), {'modDir': 'x', 'forceOut': False}), base
        )

    def test_force_out_survives_the_queue_patch_allowlist(self):
        # A key missing from ``_EDITABLE_KEYS`` is dropped by queue.update, so
        # the desktop switch would look saved but never reach the CLI.
        from studio.server.methods.queue import _EDITABLE_KEYS
        self.assertIn('forceOut', _EDITABLE_KEYS)

    def test_material_highlight_policy_is_silent_at_default_and_forwards_overrides(self):
        from studio.cli.convert import build_arg_parser
        from studio.server.methods.efmi import build_convert_command
        from studio.server.methods.queue import _EDITABLE_KEYS

        base = build_convert_command(self._ctx(), {'modDir': 'x'})
        self.assertNotIn('--material-highlight-policy', base)
        self.assertEqual(
            build_convert_command(
                self._ctx(), {'modDir': 'x', 'materialHighlightPolicy': 'auto'}
            ),
            base,
        )
        for policy in ('original', 'neutral', 'fabric'):
            cmd = build_convert_command(
                self._ctx(), {'modDir': 'x', 'materialHighlightPolicy': policy}
            )
            self.assertEqual(
                cmd[cmd.index('--material-highlight-policy') + 1], policy
            )
        self.assertIn('materialHighlightPolicy', _EDITABLE_KEYS)

        parser = build_arg_parser()
        defaults = parser.parse_args(['--mod', 'x'])
        self.assertEqual(defaults.material_highlight_policy, 'auto')
        for policy in ('original', 'neutral', 'fabric'):
            parsed = parser.parse_args(
                ['--mod', 'x', '--material-highlight-policy', policy]
            )
            self.assertEqual(parsed.material_highlight_policy, policy)
        action = next(
            item for item in parser._actions if item.dest == 'material_highlight_policy'
        )
        self.assertEqual(action.choices, ('auto', 'original', 'neutral', 'fabric'))

    def test_adapters_map_to_sorted_adapter_flags(self):
        from studio.server.methods.efmi import build_convert_command
        cmd = build_convert_command(self._ctx(), {
            'modDir': 'x', 'adapters': {'zz_last': True, 'body_base': False},
        })
        self.assertEqual(
            cmd[cmd.index('--adapter'):],
            ['--adapter', 'body_base=off', '--adapter', 'zz_last=on'],
        )

    def test_absent_or_empty_adapters_leave_the_command_unchanged(self):
        from studio.server.methods.efmi import build_convert_command
        base = build_convert_command(self._ctx(), {'modDir': 'x', 'bodyBase': False})
        empty = build_convert_command(
            self._ctx(), {'modDir': 'x', 'bodyBase': False, 'adapters': {}}
        )
        self.assertEqual(empty, base)
        self.assertNotIn('--adapter', base)
        self.assertIn('--no-body-base', base)

    def test_non_boolean_adapter_value_is_rejected(self):
        from studio.server.methods.efmi import build_convert_command
        from studio.server.rpc import JsonRpcError

        # The server surface reports a bad parameter as an RPC error, as it
        # does for every other invalid option.
        with self.assertRaises(JsonRpcError) as raised:
            build_convert_command(self._ctx(), {'modDir': 'x', 'adapters': {'body_base': 'off'}})
        self.assertIn("'body_base'", str(raised.exception))
        with self.assertRaises(JsonRpcError):
            build_convert_command(self._ctx(), {'modDir': 'x', 'adapters': ['body_base']})


class SidecarSession:
    """Drive a real backend subprocess for lifecycle/contract tests."""

    def __init__(self, data_root: Path):
        self.proc = subprocess.Popen(
            [sys.executable, '-m', 'studio.server',
             '--resource-root', str(REPO), '--data-root', str(data_root)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            cwd=str(REPO),
        )
        self.lines: queue.Queue = queue.Queue()
        threading.Thread(target=self._reader, daemon=True).start()
        self.frames: list[dict] = []

    def _reader(self):
        for line in self.proc.stdout:
            self.lines.put(line)

    def send(self, msg: dict) -> None:
        self.proc.stdin.write((json.dumps(msg) + '\n').encode())
        self.proc.stdin.flush()

    def next_frame(self, timeout=15) -> dict:
        line = self.lines.get(timeout=timeout)
        frame = json.loads(line)
        self.frames.append(frame)
        return frame

    def wait_response(self, msg_id, timeout=15) -> dict:
        deadline = time.time() + timeout
        while time.time() < deadline:
            frame = self.next_frame(timeout=max(1, deadline - time.time()))
            if frame.get('id') == msg_id:
                return frame
        raise TimeoutError(f'no response for id {msg_id}')

    def close(self):
        try:
            if self.proc.poll() is None:
                self.send({'jsonrpc': '2.0', 'id': 'bye', 'method': 'app.shutdown'})
                self.proc.wait(timeout=10)
        except Exception:
            self.proc.kill()


class WireContractTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.session = SidecarSession(Path(self.tmp.name))

    def tearDown(self):
        self.session.close()
        self.tmp.cleanup()

    def test_first_frame_is_fs_roots(self):
        frame = self.session.next_frame()
        self.assertEqual(frame.get('method'), 'fs.roots')
        ids = {r['id'] for r in frame['params']['roots']}
        self.assertIn('resource', ids)
        self.assertIn('data', ids)

    def test_error_codes(self):
        s = self.session
        s.next_frame()  # fs.roots
        s.send({'jsonrpc': '2.0', 'id': 1, 'method': 'no.such.method'})
        resp = s.wait_response(1)
        self.assertEqual(resp['error']['code'], -32601)
        s.send({'jsonrpc': '2.0', 'id': 2, 'method': 'efmi.inspect', 'params': {}})
        resp = s.wait_response(2)
        self.assertEqual(resp['error']['code'], -32602)
        self.assertIn('data', resp['error'])

    def test_settings_roundtrip(self):
        s = self.session
        s.next_frame()
        s.send({'jsonrpc': '2.0', 'id': 1, 'method': 'settings.set',
                'params': {'patch': {'theme': 'dark', 'lods': '0,1'}}})
        resp = s.wait_response(1)
        self.assertEqual(resp['result']['settings']['theme'], 'dark')
        s.send({'jsonrpc': '2.0', 'id': 2, 'method': 'settings.get'})
        resp = s.wait_response(2)
        self.assertEqual(resp['result']['settings']['lods'], '0,1')

    def test_shutdown_exit_zero(self):
        s = self.session
        s.next_frame()
        s.send({'jsonrpc': '2.0', 'id': 'sd', 'method': 'app.shutdown'})
        resp = s.wait_response('sd')
        self.assertTrue(resp['result']['ok'])
        rc = s.proc.wait(timeout=10)
        self.assertEqual(rc, 0)


class JobLifecycleTest(unittest.TestCase):
    """Job manager contract over the wire: cancellation and validation."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        # Isolate machine-dependent game auto-detection: viewer/library scans
        # must use an empty fixture plugin tree, never the developer's real game.
        (root / 'fake-game' / 'plugin' / 'mods').mkdir(parents=True)
        (root / 'fake-game' / 'plugin' / 'mod_library').mkdir(parents=True)
        (root / 'work').mkdir(parents=True)
        (root / 'work' / 'gui-settings.json').write_text(
            json.dumps({'game_dir': str(root / 'fake-game')}), encoding='utf-8',
        )
        self.session = SidecarSession(root)
        self.session.next_frame()  # fs.roots

    def tearDown(self):
        self.session.close()
        self.tmp.cleanup()

    def test_job_cancel_unknown_is_false(self):
        s = self.session
        s.send({'jsonrpc': '2.0', 'id': 1, 'method': 'job.cancel', 'params': {'jobId': 'job-999'}})
        resp = s.wait_response(1)
        self.assertFalse(resp['result']['cancelled'])

    def test_simulated_update_and_self_update_dry_run(self):
        s = self.session
        s.send({'jsonrpc': '2.0', 'id': 31, 'method': 'app.checkUpdates',
                'params': {'simulateUpdate': True}})
        sim_resp = s.wait_response(31)['result']
        self.assertTrue(sim_resp['simulated'])
        self.assertGreaterEqual(sim_resp['update_count'], 1)
        studio_mod = next(m for m in sim_resp['modules'] if m['key'] == 'studio')
        self.assertTrue(studio_mod['has_update'])
        self.assertTrue(studio_mod['can_in_app_update'])
        self.assertTrue(studio_mod['simulated'])

        # Reject non-GitHub URLs when dryRun is false.
        s.send({'jsonrpc': '2.0', 'id': 32, 'method': 'app.downloadSelfUpdate',
                'params': {'url': 'https://evil.example.com/setup.exe', 'dryRun': False}})
        bad_resp = s.wait_response(32)
        self.assertEqual(bad_resp['error']['code'], -32602)

        # Dry-run streams job.progress and completes with verified SHA256.
        s.send({'jsonrpc': '2.0', 'id': 33, 'method': 'app.downloadSelfUpdate',
                'params': {'dryRun': True, 'name': studio_mod['installer_name']}})
        start_resp = s.wait_response(33)['result']
        self.assertTrue(start_resp['dryRun'])
        job_id = start_resp['jobId']

        seen_progress = False
        done_params = None
        deadline = time.time() + 15
        while time.time() < deadline:
            frame = s.next_frame(timeout=max(1, deadline - time.time()))
            method = frame.get('method')
            params = frame.get('params') or {}
            if method == 'job.progress' and params.get('jobId') == job_id:
                seen_progress = True
            elif method == 'job.done' and params.get('jobId') == job_id:
                done_params = params
                break
        self.assertTrue(seen_progress)
        self.assertIsNotNone(done_params)
        self.assertEqual(done_params['status'], 'done')
        self.assertEqual(done_params['artifacts']['dryRun'], '1')
        self.assertEqual(done_params['artifacts']['launched'], '0')
        self.assertEqual(len(done_params['artifacts']['sha256']), 64)

    def test_efmi_convert_missing_mod_is_invalid_params(self):
        s = self.session
        s.send({'jsonrpc': '2.0', 'id': 1, 'method': 'efmi.convert', 'params': {}})
        resp = s.wait_response(1)
        self.assertEqual(resp['error']['code'], -32602)

    def test_queue_add_and_list(self):
        s = self.session
        s.send({'jsonrpc': '2.0', 'id': 1, 'method': 'queue.add',
                'params': {'items': [{'modDir': 'D:/mods/a', 'character': 'lino'},
                                     {'modDir': 'D:/mods/b', 'generateStudioPanel': False}]}})
        resp = s.wait_response(1)
        added = resp['result']['added']
        self.assertEqual(len(added), 2)
        self.assertEqual(added[0]['status'], 'pending')
        self.assertTrue(added[0]['queueId'])
        self.assertIs(added[0]['generateStudioPanel'], True)
        self.assertIs(added[1]['generateStudioPanel'], False)
        # The mutation must also surface as a notification eventually; the
        # list method reflects it immediately.
        s.send({'jsonrpc': '2.0', 'id': 2, 'method': 'queue.list'})
        resp = s.wait_response(2)
        self.assertEqual(len(resp['result']['items']), 2)
        qid_a = added[0]['queueId']
        qid_b = added[1]['queueId']
        # Duplicate active add is skipped.
        s.send({'jsonrpc': '2.0', 'id': 3, 'method': 'queue.add',
                'params': {'items': [{'modDir': 'D:/mods/a', 'character': 'ardelia'}]}})
        resp = s.wait_response(3)
        self.assertEqual(resp['result']['added'], [])
        # queue.update toggles enabled & overrides character.
        s.send({'jsonrpc': '2.0', 'id': 4, 'method': 'queue.update',
                'params': {'queueId': qid_b, 'patch': {
                    'enabled': False, 'character': 'ardelia', 'generateStudioPanel': True,
                }}})
        resp = s.wait_response(4)
        self.assertTrue(resp['result']['updated'])
        s.send({'jsonrpc': '2.0', 'id': 5, 'method': 'queue.list'})
        items = s.wait_response(5)['result']['items']
        self.assertFalse(items[1]['enabled'])
        self.assertEqual(items[1]['character'], 'ardelia')
        self.assertIs(items[1]['generateStudioPanel'], True)
        # queue.clear clears non-running items.
        s.send({'jsonrpc': '2.0', 'id': 6, 'method': 'queue.clear', 'params': {'onlyFinished': False}})
        resp = s.wait_response(6)
        self.assertEqual(resp['result']['cleared'], 2)
        self.assertEqual(qid_a[:1], 'q')

    def test_efmi_prepare_paths_and_queue_retry_failed(self):
        from studio.server.context import ServerContext
        from studio.server.methods.queue import queue_for
        tmp_dir = Path(self.tmp.name) / 'unknown-dir'
        tmp_dir.mkdir(parents=True)
        s = self.session
        s.send({'jsonrpc': '2.0', 'id': 20, 'method': 'efmi.preparePaths',
                'params': {'paths': [str(tmp_dir), str(tmp_dir / 'missing.zip')]}})
        resp = s.wait_response(20)['result']
        self.assertEqual(resp['items'], [])
        self.assertEqual(len(resp['unknown']), 2)
        sink = open(os.devnull, 'wb')
        self.addCleanup(sink.close)
        ctx = ServerContext(REPO, Path(self.tmp.name), sink)
        q = queue_for(ctx)
        added = q.add([{'modDir': str(tmp_dir)}])
        q._set_item(added[0]['queueId'], status='error', error='boom')
        self.assertEqual(q.retry_failed(), 1)
        self.assertEqual(q.snapshot()[0]['status'], 'pending')

    def test_viewer_list_packages_finds_exports(self):
        pkg_dir = Path(self.tmp.name) / 'outputs' / 'exports' / 'demo-eff-pkg'
        pkg_dir.mkdir(parents=True)
        (pkg_dir / 'mod.ini').write_text('[Mod]\nformat=3\nid=demo\n', encoding='utf-8')
        s = self.session
        s.send({'jsonrpc': '2.0', 'id': 10, 'method': 'viewer.listPackages'})
        resp = s.wait_response(10)
        pkgs = resp['result']['packages']
        self.assertTrue(any(p['name'] == 'demo-eff-pkg' and p['source'] == 'exports' for p in pkgs), pkgs)

    def test_viewer_describe_and_save_state(self):
        from studio.server.methods.viewer import describe_package
        pkg_dir = Path(self.tmp.name) / 'outputs' / 'exports' / 'switch-pkg'
        pkg_dir.mkdir(parents=True)
        (pkg_dir / 'mod.ini').write_text(
            '[Mod]\nformat=3\nid=switch-pkg\n'
            '[Constants]\npersist $a=0\npersist $b=1\n'
            '[KeySwitch1]\nlabel=EFMI_swapkey10\n$a=0,1\n'
            '[KeySwitch2]\nlabel=EFMI_swapkey2\n$b=0,1,2\n'
            '[ReplaceBody]\ntarget.asset=S_actor_ardelia_body_01_lod0\ntarget.path=assets/beyond/arts/entity/actor/girl/ardelia/models/b.asset\nparts=PartA\n'
            '[PartA]\nvisible=($b == 2)\n',
            encoding='utf-8',
        )
        m = describe_package(pkg_dir)
        self.assertEqual(m['actor'], 'ardelia')
        self.assertEqual([ks['label'] for ks in m['keySwitches']], ['EFMI_swapkey2', 'EFMI_swapkey10'])
        self.assertEqual(m['partGroups'][0]['label'], 'Body 01')

        s = self.session
        s.send({'jsonrpc': '2.0', 'id': 11, 'method': 'viewer.saveState',
                'params': {'packageDir': str(pkg_dir), 'variables': {'a': 1, 'b': 2}}})
        resp = s.wait_response(11)
        self.assertTrue(resp['result']['ok'])
        self.assertIn('$b=2', (pkg_dir / 'state.ini').read_text(encoding='utf-8'))
        self.assertIn('; EFF Mod ID: switch-pkg', (pkg_dir / 'state.ini').read_text(encoding='utf-8'))

    def test_viewer_save_state_uses_declared_mod_id(self):
        """state.ini is keyed by [Mod] id, not by the (possibly renamed) folder."""
        pkg_dir = Path(self.tmp.name) / 'mods' / 'Renamed_Folder'
        pkg_dir.mkdir(parents=True)
        (pkg_dir / 'mod.ini').write_text(
            '[Mod]\nformat=3\nid=JK-eff\n[Constants]\npersist $a=0\n', encoding='utf-8')
        s = self.session
        s.send({'jsonrpc': '2.0', 'id': 12, 'method': 'viewer.saveState',
                'params': {'packageDir': str(pkg_dir), 'variables': {'a': 1}}})
        resp = s.wait_response(12)
        self.assertTrue(resp['result']['ok'])
        text = (pkg_dir / 'state.ini').read_text(encoding='utf-8')
        self.assertIn('; EFF Mod ID: JK-eff', text)
        self.assertIn('$a=1', text)

    def test_deps_actions_and_gb_summary(self):
        from studio.server.methods.deps import INSTALL_ACTIONS
        from studio.server.methods.gamebanana import _record_summary
        for action in ('update-addon', 'update-animestudio', 'download-index', 'update-index',
                       'import-index', 'install-eff-runtime', 'uninstall-eff-runtime',
                       'install-switcher', 'uninstall-switcher'):
            self.assertIn(action, INSTALL_ACTIONS)
        summary = _record_summary({
            '_idRow': 123, '_sName': 'Test Mod', '_bHasContentRatings': True,
            '_aPreviewContent': {'screenshot': {'_sBaseUrl': 'https://img', '_sFile530': 'a.webp', '_sFile220Sfw': 'a_sfw.webp'}},
            '_aSubCategory': {'_sName': 'Ardelia', '_sIconUrl': 'https://ico'},
        })
        self.assertTrue(summary['nsfw'])
        self.assertEqual(summary['thumbnailSfw'], 'https://img/a_sfw.webp')
        self.assertEqual(summary['subCategory'], 'Ardelia')

    def test_official_eff_describe_and_face_rig(self):
        from studio.core.warfarin_clips import get_character_face_rig
        from studio.server.methods.viewer import describe_package

        pkg = Path(self.tmp.name) / 'chr_0025_ardelia_postmodel.eff'
        (pkg / 'textures').mkdir(parents=True)
        (pkg / 'materials').mkdir(parents=True)
        (pkg / 'meshes').mkdir(parents=True)
        (pkg / 'textures' / 't_face.png').write_bytes(b'\x89PNG\r\n\x1a\n')
        (pkg / 'materials' / 'M_face.mat').write_text(
            'format=EFFMAT\nversion=1\nsource=assets/beyond/arts/entity/actor/girl/ardelia/materials/m_face.mat\n'
            'name=M_actor_ardelia_face_01\nfloat._UseEmission=0\nfloat._Cull=2\n'
            'value4._BaseColor=1,1,1,1\n',
            encoding='utf-8',
        )
        (pkg / 'materials' / 'M_vfx.mat').write_text(
            'format=EFFMAT\nname=M_fx_ardelia_toppotential_01\nfloat._UseEmission=1\nfloat._BlendMode=4\n',
            encoding='utf-8',
        )
        (pkg / 'meshes' / 'body_lod0.mesh').write_bytes(b'EFFMESH\x00' + b'\x00' * 16)
        (pkg / 'meshes' / 'body_lod1.mesh').write_bytes(b'EFFMESH\x00' + b'\x00' * 16)
        (pkg / 'mod.ini').write_text(
            '[TextureT_face]\npath=textures/t_face.png\nlinear=false\n'
            '[MaterialM_face]\npath=materials/M_face.mat\n'
            '[MaterialM_vfx]\npath=materials/M_vfx.mat\n'
            '[MeshS_face_lod0]\npath=meshes/body_lod0.mesh\n'
            '[MeshS_face_lod1]\npath=meshes/body_lod1.mesh\n'
            '[RenderS_actor_ardelia_face_01_lod0_0]\nasset=S_actor_ardelia_face_01_lod0\nmesh=MeshS_face_lod0\nmaterial.0=MaterialM_face\n'
            '[RenderS_actor_ardelia_face_01_lod1_1]\nasset=S_actor_ardelia_face_01_lod1\nmesh=MeshS_face_lod1\nmaterial.0=MaterialM_face\n'
            '[RenderS_actor_ardelia_vfxpart_01_lod0_2]\nasset=S_actor_ardelia_vfxpart_01_lod0\nmesh=MeshS_face_lod0\nmaterial.0=MaterialM_vfx\n'
            '[RenderFur0]\nasset=S_actor_ardelia_fur_01_lod0_20\nmesh=MeshS_face_lod0\nmaterial.0=MaterialM_face\n'
            '[RenderFur1]\nasset=S_actor_ardelia_fur_01_lod1_8\nmesh=MeshS_face_lod1\nmaterial.0=MaterialM_face\n'
            '[RenderSkill]\nasset=S_actor_ardelia_skill_01_lod0\nmesh=MeshS_face_lod0\nmaterial.0=MaterialM_vfx\n'
            '[RenderWeapon]\nasset=S_wpn_sword_0003_01_lod0\nmesh=MeshS_face_lod0\nmaterial.0=MaterialM_face\n',
            encoding='utf-8',
        )

        m = describe_package(pkg)
        self.assertEqual(m['actor'], 'ardelia')
        self.assertEqual(m['textures']['TextureT_face']['path'], 'textures/t_face.png')
        self.assertIn('MeshS_face_lod0', m['meshMeta'])
        self.assertEqual(m['meshMeta']['MeshS_face_lod0']['authorOffset'], 0)
        self.assertIn('face_01', m['parts'])
        self.assertNotIn('face_01_lod1', m['parts'])
        self.assertFalse(m['parts']['vfxpart_01']['defaultVisible'])
        self.assertTrue(m['parts']['fur_01_lod0_20']['defaultVisible'])
        self.assertNotIn('fur_01_lod1_8', m['parts'])
        self.assertFalse(m['parts']['skill_01']['defaultVisible'])
        self.assertFalse(m['parts']['S_wpn_sword_0003_01']['defaultVisible'])
        self.assertFalse(m['materialProps']['MaterialM_face']['useEmission'])
        self.assertTrue(m['materialProps']['MaterialM_vfx']['useEmission'])
        self.assertEqual(m['materialProps']['MaterialM_face']['cull'], 2)

        if (REPO / 'inputs' / 'warfarin' / 'chr_0035_liino' / 'metadata.json').is_file():
            rig = get_character_face_rig(REPO, REPO, 'liino')
            self.assertEqual(rig['matched'], 'chr_0035_liino')
            self.assertIsNotNone(rig['face'])
            self.assertIn('emotions', rig['face'])


class JobManagerCancelTest(unittest.TestCase):
    """Direct JobManager cancellation semantics: a long-running child must
    end up cancelled (not done/error) after cancel(), with exit code -1."""

    def test_cancel_long_running_job(self):
        import time
        from studio.server.jobs import JobManager
        events = []
        mgr = JobManager(lambda method, params: events.append(method))
        job = mgr.start('test', [sys.executable, '-c', 'import time; time.sleep(60)'], cwd=str(REPO))
        time.sleep(1.0)
        self.assertEqual(job.status, 'running')
        self.assertTrue(mgr.cancel(job.id))
        self.assertTrue(job.completed.wait(15))
        self.assertEqual(job.status, 'cancelled')
        self.assertEqual(job.exit_code, -1)
        self.assertIn('job.done', events)
        # Cancelling a finished job is a no-op.
        self.assertFalse(mgr.cancel(job.id))

    def test_cancel_unknown_job(self):
        from studio.server.jobs import JobManager
        mgr = JobManager(lambda m, p: None)
        self.assertFalse(mgr.cancel('job-404'))

    def test_clear_finished_removes_terminal_jobs_only(self):
        from studio.server.jobs import JobManager
        mgr = JobManager(lambda m, p: None)
        done_job = mgr.start_callable('test', 'finished', lambda _job, _progress, _log: {})
        running_job = mgr.start('test', [sys.executable, '-c', 'import time; time.sleep(60)'], cwd=str(REPO))
        self.assertTrue(done_job.completed.wait(5))
        self.assertEqual(done_job.status, 'done')
        self.assertEqual(mgr.clear_finished(), 1)
        self.assertIsNone(mgr.get(done_job.id))
        self.assertIsNotNone(mgr.get(running_job.id))
        mgr.cancel(running_job.id)

    def test_progress_lines_are_mirrored_into_job_log(self):
        import time
        from studio.server.jobs import JobManager
        events = []
        mgr = JobManager(lambda method, params: events.append((method, params)))
        script = (
            "import json; "
            "print('[PROGRESS] '+json.dumps({'stage':'parse','name':'Parsing mod','percent':10}), flush=True); "
            "print('ordinary output', flush=True)"
        )
        job = mgr.start('test', [sys.executable, '-c', script], cwd=str(REPO))
        deadline = time.time() + 10
        while time.time() < deadline and job.status == 'running':
            time.sleep(0.05)
        self.assertEqual(job.status, 'done')
        log_lines = [
            line
            for method, params in events
            if method == 'job.log'
            for line in params.get('lines', [])
        ]
        self.assertIn('[progress] 10% Parsing mod', log_lines)
        self.assertIn('ordinary output', log_lines)
        self.assertFalse(any(line.startswith('[PROGRESS]') for line in log_lines))

    def test_failed_job_error_skips_progress_and_result_lines(self):
        import threading
        from studio.server.jobs import JobManager

        events: list[tuple[str, dict]] = []
        done = threading.Event()

        def notify(method: str, params: dict) -> None:
            events.append((method, params))
            if method == 'job.done':
                done.set()

        jm = JobManager(notify)
        script = (
            'import sys;'
            'print("[texopt] mod_a: Official source missing", file=sys.stderr, flush=True);'
            'print("RESULT mods=0 failed=1", flush=True);'
            'print(\'[PROGRESS] {"stage":"texopt","percent":100,"name":"done"}\', flush=True);'
            'sys.exit(1)'
        )
        job = jm.start('texopt', [sys.executable, '-c', script], label='texopt')
        self.assertTrue(done.wait(timeout=5.0), 'job did not finish')
        self.assertEqual(job.status, 'error')
        self.assertIn('Official source missing', job.error)
        self.assertNotIn('[progress]', job.error)


if __name__ == '__main__':
    unittest.main()
