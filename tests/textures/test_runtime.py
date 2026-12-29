from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import shutil
import os
from types import SimpleNamespace

from studio.textures.runtime import change, digest, write_json, DLL, HOST, runtime, read


class OptionalPlugin(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.plugin = Path(temp.name)/'plugin'
        self.ctx = SimpleNamespace(resource_root=Path(temp.name))
        self.bundle = self.ctx.resource_root/'plugins/eff-ui-textures/bin'
        self.state = self.plugin/'ui_texture_state'
        write_json(self.plugin/'.eff-runtime-version.json', {'tag':'v2.0.43'})

        self.bundle.mkdir(parents=True)
        (self.plugin/HOST).write_bytes(b'original')
        (self.bundle/HOST).write_bytes(b'bridge')
        (self.bundle/DLL).write_bytes(b'plugin')
        write_json(self.bundle/'version.json', {'version': '1', 'host':'2.0.43', HOST: digest(self.bundle/HOST), DLL: digest(self.bundle/DLL)})

    def test_install_uninstall_preserves_packages_and_new_host(self):
        user = self.plugin/'mods/.textures/example/texture.ini'
        user.parent.mkdir(parents=True)
        user.write_text('user')
        with self.assertRaises(ValueError):
            change(self.plugin, self.bundle, False, False)
        change(self.plugin, self.bundle, False, True)
        change(self.plugin, self.bundle, True, False)
        self.assertEqual((self.plugin/HOST).read_bytes(), b'original')
        change(self.plugin, self.bundle, False, True)
        (self.plugin/HOST).write_bytes(b'updated EFF')
        change(self.plugin, self.bundle, True, False)
        self.assertEqual((self.plugin/HOST).read_bytes(), b'updated EFF')
        self.assertFalse((self.plugin/DLL).exists())
        self.assertEqual(user.read_text(), 'user')

    def fail_dll_write(self):
        copy = shutil.copy2

        def fail(src, dst):
            if src == self.bundle/DLL:
                raise PermissionError(dst)
            return copy(src, dst)

        with patch.object(shutil, 'copy2', fail), self.assertRaises(PermissionError):
            change(self.plugin, self.bundle, False, True)

    def test_failed_dll_write_restores_host(self):
        self.fail_dll_write()
        self.assertEqual((self.plugin/HOST).read_bytes(), b'original')
        self.assertFalse((self.plugin/DLL).exists())

    @patch('studio.textures.runtime.running', return_value=False)
    def test_preview_binds_directory_host_and_bundle(self, _):
        other = self.plugin.with_name('other')
        shutil.copytree(self.plugin, other)
        preview = runtime(self.ctx, self.plugin, 'status', {})['preview']
        request = dict(preview=preview, confirmHost=True)
        with self.assertRaisesRegex(ValueError, '重新检测'):
            runtime(self.ctx, other, 'plugin', request)
        (self.plugin/HOST).write_bytes(b'another host')
        with self.assertRaisesRegex(ValueError, '重新检测'):
            runtime(self.ctx, self.plugin, 'plugin', request)
        self.assertFalse(self.state.exists())
        change(self.plugin, self.bundle, False, True)
        old = runtime(self.ctx, self.plugin, 'status', {})
        (self.bundle/HOST).write_bytes(b'updated bridge')
        manifest = read(self.bundle/'version.json')
        manifest[HOST] = digest(self.bundle/HOST)
        write_json(self.bundle/'version.json', manifest)
        new = runtime(self.ctx, self.plugin, 'status', {})
        self.assertEqual(new['state'], 'update')
        self.assertTrue(new['replaceHost'])
        with self.assertRaisesRegex(ValueError, '重新检测'):
            runtime(self.ctx, self.plugin, 'plugin', dict(preview=old['preview'], confirmHost=True))
        with self.assertRaisesRegex(ValueError, 'Confirm'):
            runtime(self.ctx, self.plugin, 'plugin', dict(preview=new['preview']))
        change(self.plugin, self.bundle, False, True)
        change(self.plugin, self.bundle, True, False)
        self.assertEqual((self.plugin/HOST).read_bytes(), b'another host')

    @patch('studio.textures.runtime.running', return_value=False)
    def test_recover_interrupted_install_and_preserve_external_change(self, _):
        with patch('studio.textures.runtime.recover', side_effect=PermissionError):
            self.fail_dll_write()
        status = runtime(self.ctx, self.plugin, 'status', {})
        self.assertEqual(status['state'], 'interrupted')
        self.assertEqual((self.plugin/HOST).read_bytes(), b'bridge')
        (self.plugin/HOST).write_bytes(b'new user host')
        current = runtime(self.ctx, self.plugin, 'status', {})
        with self.assertRaisesRegex(ValueError, '其他程序'):
            runtime(self.ctx, self.plugin, 'plugin', dict(preview=current['preview'], recover=True))
        self.assertEqual((self.plugin/HOST).read_bytes(), b'new user host')
        (self.plugin/HOST).write_bytes(b'bridge')
        result = runtime(self.ctx, self.plugin, 'plugin', dict(preview=status['preview'], recover=True))
        self.assertEqual(result['state'], 'missing')
        self.assertEqual((self.plugin/HOST).read_bytes(), b'original')
        self.assertFalse(list(self.state.iterdir()))

    def test_uninstall_preserves_bridge_for_external_plugin(self):
        change(self.plugin, self.bundle, False, True)
        (self.plugin/DLL).write_bytes(b'other version')
        change(self.plugin, self.bundle, True, False)
        self.assertEqual((self.plugin/DLL).read_bytes(), b'other version')
        self.assertEqual((self.plugin/HOST).read_bytes(), b'bridge')

    def test_bad_backup_blocks_uninstall(self):
        change(self.plugin, self.bundle, False, True)
        next(self.state.glob('*.bak')).write_bytes(b'corrupt')
        with self.assertRaisesRegex(ValueError, 'Invalid backup'):
            change(self.plugin, self.bundle, True, False)
        self.assertEqual((self.plugin/DLL).read_bytes(), b'plugin')

    @unittest.skipUnless(os.name == 'nt', 'Windows sharing rules')
    def test_locked_host_rolls_back_uninstall(self):
        change(self.plugin, self.bundle, False, True)
        with (self.plugin/HOST).open('rb'), self.assertRaises(PermissionError):
            change(self.plugin, self.bundle, True, False)
        self.assertEqual((self.plugin/DLL).read_bytes(), b'plugin')
        self.assertFalse((self.state/'pending.json').exists())
        change(self.plugin, self.bundle, True, False)
        self.assertEqual((self.plugin/HOST).read_bytes(), b'original')

    def test_live_ack_requires_request_revision_and_instance(self):
        from types import SimpleNamespace
        from studio.textures.runtime import runtime, read
        ctx = SimpleNamespace(resource_root=self.bundle)
        state = self.plugin/'ui_texture_state'
        write_json(state/'heartbeat.json', {'instance':'game1'})
        count = 0

        def receive(_):
            nonlocal count
            count += 1
            request = read(state/'request.json')
            if count == 1:
                request['revision'] = 'older'
            elif count == 2:
                request['instance'] = 'game2'
            elif count == 3:
                request['requestId'] = 'another'
            write_json(state/'reply.json', dict(request, result='waiting'))

        with patch('studio.textures.runtime.time.sleep', receive):
            result = runtime(ctx, self.plugin, 'refresh', dict(id='pack', revision='new'))
        self.assertEqual(count, 4)
        self.assertEqual(result['result'], 'waiting')
        with patch('studio.textures.runtime.time.sleep'):
            late = runtime(ctx, self.plugin, 'refresh', dict(id='pack', revision='new'))
        self.assertEqual(late['result'], 'unconfirmed')

    @patch('studio.textures.runtime.running', return_value=False)
    def test_refresh_waits_for_commit_and_rejects_superseded_result(self, _):
        heartbeat = self.state/'heartbeat.json'
        request_path = self.state/'request.json'
        params = dict(id='daily', revision='one')
        for scenario in ('commit', 'timeout', 'restart', 'superseded'):
            write_json(heartbeat, {'instance': 'game1'})
            replies = []

            def receive(_):
                request = read(request_path)
                reply = dict(request, result='loading')
                if len(replies) == 1:
                    reply.update(operation='disable', result='disabled')
                elif len(replies) >= 2 and scenario != 'timeout':
                    reply.update(result='partial', hits=2, waiting=1, skipped=0, conflicts=0, failures=0)
                    if scenario == 'restart':
                        write_json(heartbeat, {'instance': 'game2'})
                    if scenario == 'superseded':
                        write_json(request_path, dict(request, revision='two'))
                replies.append(reply)
                write_json(self.state/'reply.json', reply)

            with self.subTest(scenario=scenario), patch('studio.textures.runtime.time.sleep', receive):
                result = runtime(self.ctx, self.plugin, 'refresh', params)
                if scenario == 'commit':
                    self.assertEqual(result, replies[2])
                else:
                    self.assertEqual(result, dict(result='unconfirmed'))

    def test_disable_requires_explicit_ack(self):
        from types import SimpleNamespace
        from studio.textures.runtime import runtime, read
        state = self.plugin/'ui_texture_state'
        write_json(state/'heartbeat.json', {'instance': 'game1'})
        replies = []

        def receive(_):
            request = read(state/'request.json')
            self.assertEqual(request['operation'], 'disable')
            reply = dict(request, result='disabled')
            if not replies:
                reply.pop('operation')
                reply['result'] = 'applied'
            replies.append(reply)
            write_json(state/'reply.json', reply)

        with patch('studio.textures.runtime.time.sleep', receive):
            result = runtime(SimpleNamespace(resource_root=self.bundle), self.plugin, 'refresh',
                             dict(id='pack', revision='new', disabled=True))
        self.assertEqual(len(replies), 2)
        self.assertEqual(result['result'], 'disabled')
