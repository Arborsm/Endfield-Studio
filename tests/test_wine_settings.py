"""Wine prefix setting: persistence, environment propagation and status.

The conversion tools run through Wine, and some of them (.NET-based helpers,
AnimeStudio's installer path) only work in a prefix that has .NET installed.
The GUI therefore exposes ``wine_prefix``; these tests cover the setting being
persisted, applied to the backend environment (so jobs inherit it) and reported
back with .NET detection.
"""
from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import _bootstrap  # noqa: F401  (repo root on sys.path)

from studio.core import settings as core_settings
from studio.deps import wine as wine_module
from studio.server.context import ServerContext
from studio.server.methods import build_registry


class ApplyWineEnvironmentTests(unittest.TestCase):
    def setUp(self) -> None:
        core_settings._APPLIED_ENV.clear()
        self.addCleanup(core_settings._APPLIED_ENV.clear)

    def test_settings_set_and_clear_the_environment(self) -> None:
        # Path values are exported in host form (`Path` normalization), so the
        # POSIX-shaped inputs below compare against their host-normalized form.
        prefix_value = str(Path('/tmp/prefix a'))
        binary_value = str(Path('/usr/bin/wine-stable'))
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop('EFMI_WINE_PREFIX', None)
            os.environ.pop('EFMI_WINE', None)
            core_settings.apply_wine_environment({'wine_prefix': '/tmp/prefix a'})
            self.assertEqual(os.environ['EFMI_WINE_PREFIX'], prefix_value)
            core_settings.apply_wine_environment({'wine_prefix': '/tmp/prefix a',
                                                 'wine_binary': '/usr/bin/wine-stable'})
            self.assertEqual(os.environ['EFMI_WINE'], binary_value)
            self.assertEqual(os.environ['EFMI_WINE_PREFIX'], prefix_value)
            core_settings.apply_wine_environment({})
            self.assertNotIn('EFMI_WINE_PREFIX', os.environ)
            self.assertNotIn('EFMI_WINE', os.environ)

    def test_explicit_launcher_environment_is_preserved(self) -> None:
        with mock.patch.dict(os.environ, {'EFMI_WINE_PREFIX': '/launcher/prefix'}, clear=False):
            core_settings.apply_wine_environment({})
            self.assertEqual(os.environ['EFMI_WINE_PREFIX'], '/launcher/prefix')

    def test_expands_home(self) -> None:
        # `~` expands through HOME on POSIX and USERPROFILE on Windows.
        if os.name == 'nt':
            home_env = {'USERPROFILE': r'C:\Users\tester'}
            expected = r'C:\Users\tester\Games\endfield'
        else:
            home_env = {'HOME': '/home/tester'}
            expected = '/home/tester/Games/endfield'
        with mock.patch.dict(os.environ, home_env, clear=False):
            core_settings._APPLIED_ENV.clear()
            core_settings.apply_wine_environment({'wine_prefix': '~/Games/endfield'})
            self.assertEqual(os.environ['EFMI_WINE_PREFIX'], expected)


class WineStatusTests(unittest.TestCase):
    def _prefix(self, base: Path, *, dotnet: bool = False, mono: bool = False,
                dotnet10: bool = False, dotnet8: bool = False) -> Path:
        prefix = base / 'prefix'
        (prefix / 'drive_c').mkdir(parents=True)
        if dotnet:
            framework = prefix / 'drive_c' / 'windows' / 'Microsoft.NET' / 'Framework64' / 'v4.0.30319'
            framework.mkdir(parents=True)
            (framework / 'mscorlib.dll').write_bytes(b'MZ')
        if mono:
            (prefix / 'drive_c' / 'windows' / 'mono' / 'mono-2.0').mkdir(parents=True)
        host = prefix / 'drive_c' / 'Program Files' / 'dotnet' / 'shared'

        def runtime(family: str, version: str) -> None:
            target = host / family / version
            target.mkdir(parents=True, exist_ok=True)
            (target / f'{family}.deps.json').write_text('{}', encoding='utf-8')

        if dotnet10:
            runtime('Microsoft.NETCore.App', '10.0.15')
            runtime('Microsoft.WindowsDesktop.App', '10.0.15')
        if dotnet8:
            runtime('Microsoft.NETCore.App', '8.0.11')
        return prefix

    def test_framework_alone_is_not_enough(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            prefix = self._prefix(Path(td), dotnet=True)
            with mock.patch.object(wine_module.pc, 'find_wine', return_value=Path('/usr/bin/wine-stable')):
                status = wine_module.wine_status(prefix)
        self.assertTrue(status['valid'])
        self.assertEqual(status['dotnetFramework'], 'v4.0.30319')
        self.assertTrue(status['hasDotnet'])
        self.assertFalse(status['dotnet10'])
        self.assertFalse(status['dotnetRecommended'])
        self.assertIn('no .NET 10', wine_module.describe(status))
        self.assertEqual(Path(status['wine']), Path('/usr/bin/wine-stable'))

    def test_reports_dotnet10_desktop_runtime(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            prefix = self._prefix(Path(td), dotnet10=True)
            status = wine_module.wine_status(prefix)
        self.assertTrue(status['dotnet10'])
        self.assertEqual(status['dotnet10Version'], '10.0.15')
        self.assertEqual(status['dotnet10DesktopVersion'], '10.0.15')
        self.assertEqual(status['requiredDotnetMajor'], 10)
        self.assertTrue(status['dotnetRecommended'])
        self.assertIn('.NET 10.0.15', wine_module.describe(status))
        self.assertTrue(status['dotnetExe'] == '' or status['dotnetExe'].endswith('dotnet.exe'))

    def test_reports_missing_dotnet(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            prefix = self._prefix(Path(td))
            with mock.patch.object(wine_module.pc, 'find_wine', return_value=None):
                status = wine_module.wine_status(prefix)
        self.assertTrue(status['valid'])
        self.assertFalse(status['hasDotnet'])
        self.assertIn('no .NET 10', wine_module.describe(status))

    def test_reports_mono_and_older_core(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            prefix = self._prefix(Path(td), mono=True, dotnet8=True)
            status = wine_module.wine_status(prefix)
        self.assertTrue(status['dotnetMono'])
        self.assertTrue(status['dotnetCore'])
        self.assertEqual(status['dotnetVersions'], ['8.0.11'])
        self.assertFalse(status['dotnet10'])
        self.assertFalse(status['dotnetRecommended'])
        self.assertIn('found .NET 8.0.11', wine_module.describe(status))

    def test_invalid_prefix(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            status = wine_module.wine_status(Path(td) / 'missing')
        self.assertFalse(status['valid'])
        self.assertIn('invalid', wine_module.describe(status))


class SettingsRpcTests(unittest.TestCase):
    def setUp(self) -> None:
        core_settings._APPLIED_ENV.clear()
        self.addCleanup(core_settings._APPLIED_ENV.clear)
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.data = Path(self._td.name)
        os.environ.pop('EFMI_WINE_PREFIX', None)
        os.environ.pop('EFMI_WINE', None)
        self.env = mock.patch.dict(os.environ, {
            'EFMI2EFF_DATA_ROOT': str(self.data),
        }, clear=False)
        self.env.start()
        self.addCleanup(self.env.stop)
        self.ctx = ServerContext(Path(__file__).resolve().parents[1], self.data, io.BytesIO())
        self.registry = build_registry()

    def test_set_persists_and_exports(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            prefix = Path(td) / 'prefix'
            (prefix / 'drive_c').mkdir(parents=True)
            result = self.registry['settings.set'](self.ctx, {'patch': {'wine_prefix': str(prefix)}})
            self.assertNotIn('unknownKeys', result)
            self.assertEqual(self.registry['settings.get'](self.ctx, {})['settings']['wine_prefix'], str(prefix))
            self.assertEqual(os.environ.get('EFMI_WINE_PREFIX'), str(prefix))
            self.registry['settings.set'](self.ctx, {'patch': {'wine_prefix': None}})
            self.assertNotIn('wine_prefix', self.registry['settings.get'](self.ctx, {})['settings'])
            self.assertNotIn('EFMI_WINE_PREFIX', os.environ)

    def test_status_uses_configured_prefix(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            prefix = Path(td) / 'prefix'
            framework = prefix / 'drive_c' / 'windows' / 'Microsoft.NET' / 'Framework64' / 'v4.0.30319'
            framework.mkdir(parents=True)
            (framework / 'mscorlib.dll').write_bytes(b'MZ')
            self.registry['settings.set'](self.ctx, {'patch': {'wine_prefix': str(prefix)}})
            with mock.patch.object(wine_module.pc, 'find_wine', return_value=None):
                result = self.registry['deps.wineStatus'](self.ctx, {})
        status = result['wine']
        self.assertTrue(status['valid'])
        self.assertEqual(status['configured'], str(prefix))
        self.assertEqual(status['dotnetFramework'], 'v4.0.30319')
        self.assertFalse(status['dotnet10'])
        self.assertEqual(status['source'], 'EFMI_WINE_PREFIX')
        self.assertTrue(status['summary'])

    def test_status_reports_net10(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            prefix = Path(td) / 'prefix'
            shared = prefix / 'drive_c' / 'Program Files' / 'dotnet' / 'shared'
            for family in ('Microsoft.NETCore.App', 'Microsoft.WindowsDesktop.App'):
                target = shared / family / '10.0.15'
                target.mkdir(parents=True)
                (target / f'{family}.deps.json').write_text('{}', encoding='utf-8')
            self.registry['settings.set'](self.ctx, {'patch': {'wine_prefix': str(prefix)}})
            result = self.registry['deps.wineStatus'](self.ctx, {})
        status = result['wine']
        self.assertTrue(status['dotnet10'])
        self.assertEqual(status['dotnet10Version'], '10.0.15')
        self.assertEqual(status['dotnet10DesktopVersion'], '10.0.15')
        self.assertTrue(status['dotnetRecommended'])
        self.assertIn('.NET 10.0.15', status['summary'])

    def test_status_can_preview_a_prefix_without_saving(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            prefix = Path(td) / 'prefix'
            (prefix / 'drive_c').mkdir(parents=True)
            result = self.registry['deps.wineStatus'](self.ctx, {'prefix': str(prefix)})
        self.assertEqual(result['wine']['prefix'], str(prefix.resolve()))
        self.assertEqual(result['wine']['configured'], '')


class DotnetInstallerTests(unittest.TestCase):
    def test_resolve_dotnet10_asset_picks_latest_matching_rid(self) -> None:
        from studio.deps.dotnet import resolve_dotnet10_asset

        meta = {
            'latest-release': '10.0.9',
            'releases': [
                {
                    'release-version': '10.0.8',
                    'runtime': {
                        'version': '10.0.8',
                        'files': [{'name': 'dotnet-runtime-10.0.8-linux-x64.tar.gz', 'rid': 'linux-x64', 'url': 'https://example/old.tar.gz', 'hash': 'aa'}],
                    },
                },
                {
                    'release-version': '10.0.9',
                    'runtime': {
                        'version': '10.0.9',
                        'files': [
                            {'name': 'dotnet-runtime-10.0.9-linux-x64.tar.gz', 'rid': 'linux-x64', 'url': 'https://example/linux.tar.gz', 'hash': 'bb'},
                            {'name': 'dotnet-runtime-10.0.9-win-x64.zip', 'rid': 'win-x64', 'url': 'https://example/win.zip', 'hash': 'cc'},
                        ],
                    },
                    'windowsdesktop': {
                        'version': '10.0.9',
                        'files': [
                            {'name': 'windowsdesktop-runtime-10.0.9-win-x64.exe', 'rid': 'win-x64', 'url': 'https://example/desk.exe', 'hash': 'dd'},
                            {'name': 'windowsdesktop-runtime-10.0.9-win-x64.zip', 'rid': 'win-x64', 'url': 'https://example/desk.zip', 'hash': 'ee'},
                        ],
                    },
                },
            ],
        }
        self.assertEqual(
            resolve_dotnet10_asset(meta, component='runtime', rid='linux-x64', ext='.tar.gz'),
            ('10.0.9', 'dotnet-runtime-10.0.9-linux-x64.tar.gz', 'https://example/linux.tar.gz', 'bb'),
        )
        self.assertEqual(
            resolve_dotnet10_asset(meta, component='windowsdesktop', rid='win-x64', ext='.zip'),
            ('10.0.9', 'windowsdesktop-runtime-10.0.9-win-x64.zip', 'https://example/desk.zip', 'ee'),
        )

    def test_install_wine_dotnet10_merges_core_and_desktop_zips(self) -> None:
        import hashlib
        import zipfile
        from studio.deps.resolver import DependencyResolver

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            prefix = root / 'wineprefix'
            (prefix / 'drive_c').mkdir(parents=True)

            core_zip = root / 'core.zip'
            with zipfile.ZipFile(core_zip, 'w') as zf:
                zf.writestr('dotnet.exe', b'MZ')
                zf.writestr('shared/Microsoft.NETCore.App/10.0.9/Microsoft.NETCore.App.deps.json', '{}')
            desk_zip = root / 'desk.zip'
            with zipfile.ZipFile(desk_zip, 'w') as zf:
                zf.writestr('shared/Microsoft.WindowsDesktop.App/10.0.9/Microsoft.WindowsDesktop.App.deps.json', '{}')

            core_sha = hashlib.sha512(core_zip.read_bytes()).hexdigest()
            desk_sha = hashlib.sha512(desk_zip.read_bytes()).hexdigest()
            fake_meta = {
                'latest-release': '10.0.9',
                'releases': [{
                    'release-version': '10.0.9',
                    'runtime': {'version': '10.0.9', 'files': [{'name': 'core.zip', 'rid': 'win-x64', 'url': 'https://example/core.zip', 'hash': core_sha}]},
                    'windowsdesktop': {'version': '10.0.9', 'files': [{'name': 'desk.zip', 'rid': 'win-x64', 'url': 'https://example/desk.zip', 'hash': desk_sha}]},
                }],
            }

            resolver = DependencyResolver(root, interactive=False, assume_yes=True, allow_download=True)
            with (
                mock.patch.object(resolver, 'fetch_dotnet10_metadata', return_value=fake_meta),
                mock.patch.object(resolver, 'download', side_effect=[core_zip, desk_zip]),
            ):
                target, ver = resolver.install_wine_dotnet10(prefix)

            self.assertEqual(ver, '10.0.9')
            self.assertEqual(target, (prefix / 'drive_c' / 'Program Files' / 'dotnet').resolve())
            st = wine_module.wine_status(prefix, deps_dir=resolver.deps_dir)
            self.assertTrue(st['dotnet10'])
            self.assertEqual(st['dotnet10DesktopVersion'], '10.0.9')
            self.assertTrue(st['dotnetExe'].endswith('dotnet.exe'))

    def test_install_host_dotnet10_extracts_tar_gz_into_deps(self) -> None:
        import hashlib
        import tarfile
        from studio.core import animestudio_runtime as rt_mod
        from studio.deps.resolver import DependencyResolver

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            tar_path = root / 'dotnet-linux.tar.gz'
            fxr_name = rt_mod._hostfxr_name()
            with tarfile.open(tar_path, 'w:gz') as tf:
                for rel, payload in (
                    ('dotnet', b'#!/bin/sh\n'),
                    (f'host/fxr/10.0.9/{fxr_name}', b'\x7fELF'),
                    ('shared/Microsoft.NETCore.App/10.0.9/Microsoft.NETCore.App.deps.json', b'{}'),
                ):
                    info = tarfile.TarInfo(rel)
                    info.size = len(payload)
                    tf.addfile(info, io.BytesIO(payload))

            tar_sha = hashlib.sha512(tar_path.read_bytes()).hexdigest()
            fake_meta = {
                'latest-release': '10.0.9',
                'releases': [{
                    'release-version': '10.0.9',
                    'runtime': {'version': '10.0.9', 'files': [{'name': 'dotnet-runtime-10.0.9-linux-x64.tar.gz', 'rid': 'linux-x64', 'url': 'https://example/dotnet-linux.tar.gz', 'hash': tar_sha}]},
                }],
            }

            resolver = DependencyResolver(root, interactive=False, assume_yes=True, allow_download=True)
            with (
                mock.patch('studio.deps.dotnet._host_dotnet_rid_and_ext', return_value=('linux-x64', '.tar.gz')),
                mock.patch.object(resolver, 'fetch_dotnet10_metadata', return_value=fake_meta),
                mock.patch.object(resolver, 'download', return_value=tar_path),
            ):
                target, ver = resolver.install_host_dotnet10()

            self.assertEqual(ver, '10.0.9')
            self.assertEqual(target, (resolver.deps_dir / 'dotnet').resolve())
            self.assertIsNotNone(rt_mod.find_host_dotnet_root(deps_dir=resolver.deps_dir))


if __name__ == '__main__':
    unittest.main()
