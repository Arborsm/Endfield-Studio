"""Host desktop-shell helpers and ``app.*`` RPC methods on Linux.

The GUI's native dialogs/reveal are the last Windows-only piece of the desktop
shell; these tests drive the Linux branches with fake process runners so they
run on both Windows (skipped) and Linux CI without zenity or a file manager.
"""
from __future__ import annotations

import io
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import _bootstrap  # noqa: F401  (repo root on sys.path)

from studio.server import native_shell
from studio.server.context import ServerContext
from studio.server.methods import build_registry

LINUX_ONLY = unittest.skipIf(sys.platform.startswith('win'), 'Linux dialog helpers')


class _Runner:
    """Fake ``subprocess.run`` that records calls and returns a canned result."""

    def __init__(self, stdout: bytes = b'', returncode: int = 0):
        self.stdout = stdout
        self.returncode = returncode
        self.calls: list[tuple[list[str], dict]] = []

    def __call__(self, argv, **kwargs):
        self.calls.append((list(argv), kwargs))
        return SimpleNamespace(returncode=self.returncode, stdout=self.stdout, stderr=b'')


class FilterSpecTests(unittest.TestCase):
    def test_parses_windows_filter_spec(self) -> None:
        spec = 'Image files (*.png;*.jpg)|*.png;*.jpg|All files (*.*)|*.*'
        self.assertEqual(
            native_shell.parse_filter_spec(spec),
            [('Image files (*.png;*.jpg)', ['*.png', '*.jpg']), ('All files (*.*)', ['*.*'])],
        )

    def test_ignores_incomplete_pairs(self) -> None:
        self.assertEqual(native_shell.parse_filter_spec(''), [])
        self.assertEqual(native_shell.parse_filter_spec('Lonely'), [])

    def test_zenity_filters(self) -> None:
        args = native_shell.zenity_filter_args('Text (*.txt)|*.txt')
        self.assertEqual(args, ['--file-filter=Text (*.txt) | *.txt'])

    def test_kdialog_filters(self) -> None:
        args = native_shell.kdialog_filter_args('Text (*.txt)|*.txt')
        self.assertEqual(args, ['--filter', '*.txt|Text (*.txt)'])


@LINUX_ONLY
class PickerTests(unittest.TestCase):
    def test_directory_picker_returns_choice(self) -> None:
        runner = _Runner(stdout=b'/games/mods/out\n')
        with mock.patch.object(native_shell, '_which', return_value='/usr/bin/zenity'):
            picked = native_shell.pick_directory_linux('Pick output', Path('/games/mods'), runner)
        self.assertEqual(picked, '/games/mods/out')
        argv = runner.calls[0][0]
        self.assertEqual(argv[0], 'zenity')
        self.assertIn('--directory', argv)
        self.assertIn('--title=Pick output', argv)
        self.assertTrue(any(arg.startswith('--filename=/games/mods') for arg in argv))

    def test_directory_picker_cancel_returns_empty(self) -> None:
        runner = _Runner(stdout=b'', returncode=1)
        with mock.patch.object(native_shell, '_which', return_value='/usr/bin/zenity'):
            self.assertEqual(native_shell.pick_directory_linux('t', Path('/tmp'), runner), '')

    def test_file_picker_multiple(self) -> None:
        runner = _Runner(stdout=b'/a/one.zip\n/a/two.7z\n')
        with mock.patch.object(native_shell, '_which', return_value='/usr/bin/zenity'):
            paths = native_shell.pick_file_linux('Pick mods', Path('/a'), 'ZIP (*.zip)|*.zip', True, runner)
        self.assertEqual(paths, ['/a/one.zip', '/a/two.7z'])
        argv = runner.calls[0][0]
        self.assertIn('--multiple', argv)
        self.assertIn('--separator=\n', argv)
        self.assertIn('--file-filter=ZIP (*.zip) | *.zip', argv)

    def test_save_picker_joins_default_name(self) -> None:
        runner = _Runner(stdout=b'/out/report.json\n')
        with mock.patch.object(native_shell, '_which', return_value='/usr/bin/zenity'):
            picked = native_shell.pick_save_file_linux('Save', Path('/out'), 'JSON (*.json)|*.json', 'report.json', runner)
        self.assertEqual(picked, '/out/report.json')
        argv = runner.calls[0][0]
        self.assertIn('--save', argv)
        self.assertIn('--filename=/out/report.json', argv)

    def test_kdialog_fallback(self) -> None:
        runner = _Runner(stdout=b'/tmp/x\n')

        def which(name):
            return '/usr/bin/kdialog' if name == 'kdialog' else None

        with mock.patch.object(native_shell, '_which', side_effect=which):
            picked = native_shell.pick_directory_linux('t', Path('/tmp'), runner)
        self.assertEqual(picked, '/tmp/x')
        self.assertEqual(runner.calls[0][0][0], 'kdialog')
        self.assertIn('--getexistingdirectory', runner.calls[0][0])

    def test_missing_dialog_helper_is_explicit(self) -> None:
        with mock.patch.object(native_shell, '_which', return_value=None):
            with self.assertRaises(native_shell.DialogUnavailableError):
                native_shell.pick_directory_linux('t', Path('/tmp'), _Runner())
            with self.assertRaises(native_shell.DialogUnavailableError):
                native_shell.pick_file_linux('t', Path('/tmp'), None, False, _Runner())


@LINUX_ONLY
class RevealTests(unittest.TestCase):
    def test_directory_opens_with_xdg_open(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            spawned: list[list[str]] = []
            with mock.patch.object(native_shell, '_spawn_detached', side_effect=lambda argv: spawned.append(list(argv))):
                native_shell.reveal_linux(Path(tmp), _Runner())
        self.assertEqual(spawned[0][0], 'xdg-open')
        self.assertEqual(spawned[0][1], str(Path(tmp).resolve()))

    def test_file_reveal_uses_filemanager1(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / 'preview image.png'
            target.write_text('x', encoding='utf-8')
            runner = _Runner(returncode=0)
            with mock.patch.object(native_shell, '_spawn_detached') as spawn:
                native_shell.reveal_linux(target, runner)
        spawn.assert_not_called()
        argv = runner.calls[0][0]
        self.assertEqual(argv[0], 'dbus-send')
        self.assertIn('org.freedesktop.FileManager1.ShowItems', argv)
        uri_arg = next(arg for arg in argv if arg.startswith('array:string:file://'))
        self.assertEqual(uri_arg, f'array:string:file://{str(target.resolve()).replace(" ", "%20")}')

    def test_file_reveal_falls_back_to_parent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / 'x.dds'
            target.write_text('x', encoding='utf-8')
            spawned: list[list[str]] = []
            with mock.patch.object(native_shell, '_spawn_detached', side_effect=lambda argv: spawned.append(list(argv))):
                native_shell.reveal_linux(target, _Runner(returncode=1))
        self.assertEqual(spawned[0][0], 'xdg-open')
        self.assertEqual(spawned[0][1], str(Path(tmp).resolve()))


@LINUX_ONLY
class AppRpcTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.registry = build_registry()

    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.root = Path(__file__).resolve().parents[1]
        self.data = Path(self._td.name)
        self.ctx = ServerContext(self.root, self.data, io.BytesIO())

    def test_pick_directory_reports_dialog_choice(self) -> None:
        with mock.patch('studio.server.native_shell.pick_directory_linux', return_value='/games/mods/out') as pick:
            result = self.registry['app.pickDirectory'](self.ctx, {'title': '选择导出目录', 'initialDir': str(self.data)})
        self.assertEqual(result, {'path': '/games/mods/out'})
        self.assertEqual(pick.call_args.args[0], '选择导出目录')
        self.assertEqual(pick.call_args.args[1], self.data)

    def test_pick_file_returns_first_and_all_paths(self) -> None:
        with mock.patch('studio.server.native_shell.pick_file_linux', return_value=['/a/b.zip', '/a/c.zip']) as pick:
            result = self.registry['app.pickFile'](
                self.ctx, {'title': '选择模组', 'filter': 'ZIP (*.zip)|*.zip', 'multiple': True}
            )
        self.assertEqual(result['path'], '/a/b.zip')
        self.assertEqual(result['paths'], ['/a/b.zip', '/a/c.zip'])
        self.assertTrue(pick.call_args.args[3])

    def test_pick_save_file(self) -> None:
        with mock.patch('studio.server.native_shell.pick_save_file_linux', return_value='/out/report.json'):
            result = self.registry['app.pickSaveFile'](
                self.ctx, {'title': '保存', 'defaultFileName': 'report.json'}
            )
        self.assertEqual(result, {'path': '/out/report.json'})

    def test_pick_directory_dialog_missing_is_invalid_params(self) -> None:
        from studio.server.rpc import JsonRpcError

        with mock.patch(
            'studio.server.native_shell.pick_directory_linux',
            side_effect=native_shell.DialogUnavailableError('install zenity'),
        ):
            with self.assertRaises(JsonRpcError):
                self.registry['app.pickDirectory'](self.ctx, {})

    def test_open_path_directory_uses_native_shell(self) -> None:
        with mock.patch('studio.server.native_shell.open_target') as opener:
            result = self.registry['app.openPath'](self.ctx, {'path': str(self.data)})
        self.assertTrue(result['ok'])
        self.assertEqual(opener.call_args.args[0], self.data.resolve())

    def test_open_path_missing_is_invalid_params(self) -> None:
        from studio.server.rpc import JsonRpcError

        with self.assertRaises(JsonRpcError):
            self.registry['app.openPath'](self.ctx, {'path': str(self.data / 'does-not-exist' / 'nested')})


class WindowsRevealCommandTests(unittest.TestCase):
    """Windows reveal must keep the path quoted *inside* explorer's /select token."""

    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        root = Path(__file__).resolve().parents[1]
        self.ctx = ServerContext(root, Path(self._td.name), io.BytesIO())
        self.registry = build_registry()

    def test_reveal_file_with_spaces_quotes_only_the_path(self) -> None:
        target = Path(self._td.name) / 'Arknights Endfield' / 'plugin' / 'eff.dll'
        target.parent.mkdir(parents=True)
        target.write_bytes(b'MZ')
        with (
            mock.patch.object(sys, 'platform', 'win32'),
            mock.patch('subprocess.Popen') as popen,
            mock.patch('studio.core.procstream.clean_subprocess_env', return_value={}),
        ):
            result = self.registry['app.openPath'](self.ctx, {'path': str(target)})
        self.assertTrue(result['ok'])
        popen.assert_called_once_with(
            f'explorer.exe /select,"{target.resolve()}"',
            env={},
        )


if __name__ == '__main__':
    unittest.main()
