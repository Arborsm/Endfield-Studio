"""Regression tests for PyInstaller environment scrubbing on spawned subprocesses."""
from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from studio.core.procstream import child_env, clean_subprocess_env


class TestProcstreamEnvScrubbing(unittest.TestCase):
    def test_clean_subprocess_env_strips_pyinstaller_vars(self) -> None:
        polluted = {
            'PATH': '/usr/bin',
            '_PYI_PARENT_PROCESS_LEVEL': '1',
            '_PYI_ARCHIVE_FILE': r'C:\Endfield-Studio\studio_backend.exe',
            '_PYI_APPLICATION_HOME_DIR': r'C:\Users\u\AppData\Local\Temp\_MEI12345',
            '_PYI_SPLASH_IPC': '1234',
            '_pyi_custom_flag': 'x',
            '_MEIPASS2': r'C:\old',
            'PYINSTALLER_RESET_ENVIRONMENT': '1',
            'STUDIO_KEEP': 'yes',
        }

        cleaned = clean_subprocess_env(polluted)

        self.assertEqual(cleaned['PATH'], '/usr/bin')
        self.assertEqual(cleaned['STUDIO_KEEP'], 'yes')
        for key in (
            '_PYI_PARENT_PROCESS_LEVEL',
            '_PYI_ARCHIVE_FILE',
            '_PYI_APPLICATION_HOME_DIR',
            '_PYI_SPLASH_IPC',
            '_pyi_custom_flag',
            '_MEIPASS2',
            'PYINSTALLER_RESET_ENVIRONMENT',
        ):
            self.assertNotIn(key, cleaned)

    def test_clean_subprocess_env_restores_posix_library_paths(self) -> None:
        polluted = {
            'LD_LIBRARY_PATH': '/tmp/_MEI123:/usr/lib',
            'LD_LIBRARY_PATH_ORIG': '/usr/lib',
            'DYLD_LIBRARY_PATH': '/tmp/_MEI123',
            'DYLD_LIBRARY_PATH_ORIG': '',
        }

        cleaned = clean_subprocess_env(polluted)

        self.assertEqual(cleaned['LD_LIBRARY_PATH'], '/usr/lib')
        self.assertNotIn('LD_LIBRARY_PATH_ORIG', cleaned)
        self.assertNotIn('DYLD_LIBRARY_PATH', cleaned)
        self.assertNotIn('DYLD_LIBRARY_PATH_ORIG', cleaned)

    def test_child_env_scrubs_pyi_and_sets_utf8(self) -> None:
        with mock.patch.dict(
            os.environ,
            {
                '_PYI_PARENT_PROCESS_LEVEL': '1',
                '_PYI_APPLICATION_HOME_DIR': '/tmp/_MEI_OLD',
            },
            clear=False,
        ):
            env = child_env({'CUSTOM_FLAG': '1'})

        self.assertNotIn('_PYI_PARENT_PROCESS_LEVEL', env)
        self.assertNotIn('_PYI_APPLICATION_HOME_DIR', env)
        self.assertEqual(env['PYTHONUTF8'], '1')
        self.assertEqual(env['PYTHONIOENCODING'], 'utf-8')
        self.assertEqual(env['CUSTOM_FLAG'], '1')

    def test_efmi_launcher_spawn_passes_clean_env(self) -> None:
        from studio.ecosystems.efmi import launcher

        captured: dict[str, object] = {}

        class _FakeProc:
            pid = 4242

        def _fake_popen(cmd, **kwargs):
            captured['cmd'] = cmd
            captured['kwargs'] = kwargs
            return _FakeProc()

        with mock.patch.dict(
            os.environ,
            {'_PYI_PARENT_PROCESS_LEVEL': '1', '_PYI_APPLICATION_HOME_DIR': '/tmp/_MEI_OLD'},
            clear=False,
        ), mock.patch.object(launcher.subprocess, 'Popen', side_effect=_fake_popen):
            pid = launcher._spawn_detached(['xxmi.exe'], Path('/tmp'))

        self.assertEqual(pid, 4242)
        env = captured['kwargs']['env']  # type: ignore[index]
        self.assertNotIn('_PYI_PARENT_PROCESS_LEVEL', env)
        self.assertNotIn('_PYI_APPLICATION_HOME_DIR', env)

    def test_self_update_installer_launch_scrubs_pyi_env(self) -> None:
        import io
        import hashlib
        from studio.server.methods.app import register

        payload = b'MZ' + b'\x00' * 64
        sha = hashlib.sha256(payload).hexdigest()
        captured: dict[str, object] = {}

        class _FakeJob:
            id = 'job-1'
            cancel_requested = False

        class _FakeJobs:
            def start_callable(self, _kind, _label, fn):
                job = _FakeJob()
                fn(job, lambda _line: None, lambda _prog: None)
                return job

        class _FakeCtx:
            def __init__(self, root: Path) -> None:
                self.data_root = root
                self.jobs = _FakeJobs()

        class _FakeResp(io.BytesIO):
            headers = {'Content-Length': str(len(payload))}

            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                self.close()

        def _fake_popen(cmd, **kwargs):
            captured['cmd'] = cmd
            captured['kwargs'] = kwargs
            return mock.MagicMock()

        registry: dict[str, object] = {}
        register(registry)
        app_self_update = registry['app.downloadSelfUpdate']

        with tempfile.TemporaryDirectory() as tmp:
            ctx = _FakeCtx(Path(tmp))
            with mock.patch.dict(
                os.environ,
                {
                    '_PYI_PARENT_PROCESS_LEVEL': '1',
                    '_PYI_ARCHIVE_FILE': r'C:\Endfield-Studio\studio_backend.exe',
                    '_PYI_APPLICATION_HOME_DIR': r'C:\Temp\_MEI_OLD',
                },
                clear=False,
            ), mock.patch('sys.platform', 'win32'), mock.patch(
                'urllib.request.urlopen', return_value=_FakeResp(payload)
            ), mock.patch('subprocess.Popen', side_effect=_fake_popen):
                app_self_update(  # type: ignore[operator]
                    ctx,
                    {
                        'url': 'https://github.com/Arborsm/Endfield-Studio/releases/download/v1.6.2/Endfield-Studio-Setup.exe',
                        'name': 'Endfield-Studio-Setup.exe',
                        'sha256': sha,
                        'launch': True,
                    },
                )

        self.assertIn('kwargs', captured)
        env = captured['kwargs']['env']  # type: ignore[index]
        self.assertNotIn('_PYI_PARENT_PROCESS_LEVEL', env)
        self.assertNotIn('_PYI_ARCHIVE_FILE', env)
        self.assertNotIn('_PYI_APPLICATION_HOME_DIR', env)


if __name__ == '__main__':
    unittest.main()
