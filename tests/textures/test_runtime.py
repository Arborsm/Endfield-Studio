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
        write_json(self.plugin/'.eff-runtime-version.json', {'tag': 'v2.0.49'})

        self.bundle.mkdir(parents=True)
        (self.plugin/HOST).write_bytes(b'official-eff')
        (self.bundle/DLL).write_bytes(b'standalone-plugin')
        write_json(
            self.bundle/'version.json',
            {'version': '1.1.0', 'mode': 'standalone', DLL: digest(self.bundle/DLL)},
        )

    @patch('studio.textures.runtime.running', return_value=False)
    def test_standalone_install_never_replaces_host_and_works_on_any_eff_version(self, _):
        user = self.plugin/'mods/.textures/example/texture.ini'
        user.parent.mkdir(parents=True)
        user.write_text('user')
        for tag in ('v2.0.47', 'v2.0.49', 'v2.1.0'):
            write_json(self.plugin/'.eff-runtime-version.json', {'tag': tag})
            st = runtime(self.ctx, self.plugin, 'status', {})
            self.assertEqual(st['state'], 'missing')
            self.assertFalse(st['replaceHost'])

        st = runtime(self.ctx, self.plugin, 'status', {})
        installed = runtime(self.ctx, self.plugin, 'plugin', dict(preview=st['preview'], remove=False))
        self.assertEqual(installed['state'], 'offline')
        self.assertEqual(installed['installed'], '1.1.0')
        self.assertFalse(installed['replaceHost'])
        self.assertEqual((self.plugin/HOST).read_bytes(), b'official-eff')
        self.assertEqual((self.plugin/DLL).read_bytes(), b'standalone-plugin')

        removed = runtime(self.ctx, self.plugin, 'plugin', dict(preview=installed['preview'], remove=True))
        self.assertEqual(removed['state'], 'missing')
        self.assertEqual((self.plugin/HOST).read_bytes(), b'official-eff')
        self.assertFalse((self.plugin/DLL).exists())
        self.assertEqual(user.read_text(), 'user')

    @patch('studio.textures.runtime.running', return_value=False)
    def test_upgrade_from_legacy_bridge_restores_original_host_backup(self, _):
        # Simulate an existing v1.0.0 host-bridge installation.
        self.state.mkdir(parents=True, exist_ok=True)
        backup_name = '0123456789abcdef0123456789abcdef.bak'
        (self.state/backup_name).write_bytes(b'original-eff-v2047')
        (self.plugin/HOST).write_bytes(b'legacy-bridged-eff')
        (self.plugin/DLL).write_bytes(b'old-plugin-v100')
        write_json(self.state/'installation.json', {
            'version': '1.0.0',
            HOST: digest(self.plugin/HOST),
            HOST + 'Backup': backup_name,
            HOST + 'Original': digest(self.state/backup_name),
            DLL: digest(self.plugin/DLL),
        })

        st = runtime(self.ctx, self.plugin, 'status', {})
        self.assertEqual(st['state'], 'update')
        self.assertFalse(st['replaceHost'])

        upgraded = runtime(self.ctx, self.plugin, 'plugin', dict(preview=st['preview'], remove=False))
        self.assertEqual(upgraded['state'], 'offline')
        self.assertEqual(upgraded['installed'], '1.1.0')
        self.assertEqual((self.plugin/HOST).read_bytes(), b'original-eff-v2047')
        self.assertEqual((self.plugin/DLL).read_bytes(), b'standalone-plugin')
        record = read(self.state/'installation.json')
        self.assertNotIn(HOST, record)
        self.assertFalse((self.state/backup_name).exists())

    @patch('studio.textures.runtime.running', return_value=False)
    def test_upgrade_from_legacy_bridge_keeps_newer_official_host_untouched(self, _):
        # User already updated eff.dll to v2.0.49 while old v1.0.0 plugin remained.
        self.state.mkdir(parents=True, exist_ok=True)
        backup_name = 'fedcba9876543210fedcba9876543210.bak'
        (self.state/backup_name).write_bytes(b'original-eff-v2047')
        (self.plugin/HOST).write_bytes(b'newer-official-eff-v2049')
        (self.plugin/DLL).write_bytes(b'old-plugin-v100')
        write_json(self.state/'installation.json', {
            'version': '1.0.0',
            HOST: 'deadbeef' * 8,
            HOST + 'Backup': backup_name,
            HOST + 'Original': digest(self.state/backup_name),
            DLL: digest(self.plugin/DLL),
        })

        st = runtime(self.ctx, self.plugin, 'status', {})
        self.assertEqual(st['state'], 'update')
        upgraded = runtime(self.ctx, self.plugin, 'plugin', dict(preview=st['preview'], remove=False))
        self.assertEqual(upgraded['state'], 'offline')
        self.assertEqual((self.plugin/HOST).read_bytes(), b'newer-official-eff-v2049')
        self.assertEqual((self.plugin/DLL).read_bytes(), b'standalone-plugin')

    def fail_dll_write(self):
        copy = shutil.copy2

        def fail(src, dst):
            if src == self.bundle/DLL:
                raise PermissionError(dst)
            return copy(src, dst)

        with patch.object(shutil, 'copy2', fail), self.assertRaises(PermissionError):
            change(self.plugin, self.bundle, False, False)

    def test_failed_dll_write_leaves_host_and_plugin_clean(self):
        self.fail_dll_write()
        self.assertEqual((self.plugin/HOST).read_bytes(), b'official-eff')
        self.assertFalse((self.plugin/DLL).exists())

    @patch('studio.textures.runtime.running', return_value=False)
    def test_preview_binds_directory_and_bundle(self, _):
        other = self.plugin.with_name('other')
        shutil.copytree(self.plugin, other)
        preview = runtime(self.ctx, self.plugin, 'status', {})['preview']
        request = dict(preview=preview)
        with self.assertRaisesRegex(ValueError, '重新检测'):
            runtime(self.ctx, other, 'plugin', request)
        change(self.plugin, self.bundle, False, False)
        old = runtime(self.ctx, self.plugin, 'status', {})
        (self.bundle/DLL).write_bytes(b'standalone-plugin-v2')
        manifest = read(self.bundle/'version.json')
        manifest[DLL] = digest(self.bundle/DLL)
        manifest['version'] = '1.2.0'
        write_json(self.bundle/'version.json', manifest)
        new = runtime(self.ctx, self.plugin, 'status', {})
        self.assertEqual(new['state'], 'update')
        self.assertFalse(new['replaceHost'])
        with self.assertRaisesRegex(ValueError, '重新检测'):
            runtime(self.ctx, self.plugin, 'plugin', dict(preview=old['preview']))
        runtime(self.ctx, self.plugin, 'plugin', dict(preview=new['preview']))
        self.assertEqual((self.plugin/DLL).read_bytes(), b'standalone-plugin-v2')

    @patch('studio.textures.runtime.running', return_value=False)
    def test_recover_interrupted_install_and_preserve_external_change(self, _):
        change(self.plugin, self.bundle, False, False)
        (self.bundle/DLL).write_bytes(b'standalone-plugin-v2')
        manifest = read(self.bundle/'version.json')
        manifest[DLL] = digest(self.bundle/DLL)
        write_json(self.bundle/'version.json', manifest)

        orig_rename = Path.rename
        replaced = {'done': False}

        def fail_after_stage(path_self, target):
            res = orig_rename(path_self, target)
            if target == self.plugin/DLL and not replaced['done']:
                replaced['done'] = True
                raise PermissionError('interrupted right after rename')
            return res

        with patch('studio.textures.runtime.recover', side_effect=PermissionError), \
             patch.object(Path, 'rename', fail_after_stage), \
             self.assertRaises(PermissionError):
            change(self.plugin, self.bundle, False, False)

        status = runtime(self.ctx, self.plugin, 'status', {})
        self.assertEqual(status['state'], 'interrupted')
        self.assertEqual((self.plugin/DLL).read_bytes(), b'standalone-plugin-v2')
        (self.plugin/DLL).write_bytes(b'external-dll')
        current = runtime(self.ctx, self.plugin, 'status', {})
        with self.assertRaisesRegex(ValueError, '其他程序'):
            runtime(self.ctx, self.plugin, 'plugin', dict(preview=current['preview'], recover=True))
        (self.plugin/DLL).write_bytes(b'standalone-plugin-v2')
        result = runtime(self.ctx, self.plugin, 'plugin', dict(preview=status['preview'], recover=True))
        self.assertEqual(result['state'], 'update')
        self.assertEqual((self.plugin/DLL).read_bytes(), b'standalone-plugin')

    def test_uninstall_preserves_unmanaged_external_plugin(self):
        change(self.plugin, self.bundle, False, False)
        (self.plugin/DLL).write_bytes(b'other version')
        change(self.plugin, self.bundle, True, False)
        self.assertEqual((self.plugin/DLL).read_bytes(), b'other version')

    @unittest.skipUnless(os.name == 'nt', 'Windows sharing rules')
    def test_locked_dll_rolls_back_uninstall(self):
        change(self.plugin, self.bundle, False, False)
        with (self.plugin/DLL).open('rb'), self.assertRaises(PermissionError):
            change(self.plugin, self.bundle, True, False)
        self.assertEqual((self.plugin/DLL).read_bytes(), b'standalone-plugin')
        self.assertFalse((self.state/'pending.json').exists())
        change(self.plugin, self.bundle, True, False)
        self.assertFalse((self.plugin/DLL).exists())

    def test_live_ack_requires_request_revision_and_instance(self):
        ctx = SimpleNamespace(resource_root=self.bundle)
        state = self.plugin/'ui_texture_state'
        write_json(state/'heartbeat.json', {'instance': 'game1'})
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
