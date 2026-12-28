"""Shared native tools: reuse, download progress and job cancellation.

The release build and migrated Windows installs each keep their own data root;
without the legacy-toolchain scan every new root downloaded the same ~93 MB
EFF_Shared_Native_Tools archive. These tests cover the reuse path, the staging
watcher that turns that download into a visible percentage, and the
process-group cancellation that stops a Wine/Blender child.
"""
from __future__ import annotations

import io
import json
import os
import subprocess
import struct
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock
from urllib.error import HTTPError

from tests import _bootstrap  # noqa: F401

from studio.core.procstream import kill_process_tree
from studio.deps import native_tools
from studio.deps.resolver import DependencyResolver
from studio.server.context import ServerContext
from studio.server.methods import build_registry


def _make_nativepack(root: Path) -> Path:
    (root / 'nativepack').mkdir(parents=True, exist_ok=True)
    for name in native_tools.NATIVE_TOOL_FILES:
        (root / 'nativepack' / name).write_bytes(b'MZ')
    return root


def _make_eff_resources(base: Path, digest: str = 'a' * 64, *, receipt: bool = True) -> Path:
    """Create ``<base>/eff-resources/tools/<digest>/nativepack`` layout."""
    resources = base / 'eff-resources'
    tools = resources / 'tools'
    tools.mkdir(parents=True, exist_ok=True)
    if receipt:
        (tools / 'current.json').write_text(json.dumps({'sha256': digest}), encoding='utf-8')
    _make_nativepack(tools / digest)
    return resources


class FakeResponse:
    def __init__(self, payload: dict):
        self._body = json.dumps(payload).encode('utf-8')

    def read(self, _limit: int = -1) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


class NativePackTests(unittest.TestCase):
    def test_detects_complete_nativepack(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self.assertFalse(native_tools.is_nativepack_dir(root))
            _make_nativepack(root)
            self.assertTrue(native_tools.is_nativepack_dir(root))
            (root / 'nativepack' / 'texconv.exe').unlink()
            self.assertFalse(native_tools.is_nativepack_dir(root))

    def test_installed_tools_prefers_receipt(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            resources = _make_eff_resources(Path(td), digest='b' * 64)
            installed = native_tools.installed_tools(resources)
            self.assertIsNotNone(installed)
            self.assertEqual(installed.name, 'b' * 64)

    def test_installed_tools_falls_back_to_scan(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            resources = _make_eff_resources(Path(td), digest='c' * 64, receipt=False)
            installed = native_tools.installed_tools(resources)
            self.assertIsNotNone(installed)
            self.assertEqual(installed.name, 'c' * 64)
            self.assertIsNone(native_tools.installed_tools(Path(td) / 'missing'))

    def test_legacy_toolchains_finds_other_data_roots(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            old = base / 'OldStudio'
            new = base / 'NewStudio'
            empty = base / 'Empty'
            for root in (old, new, empty):
                root.mkdir()
            _make_eff_resources(old / 'dependencies', digest='d' * 64)
            os.utime(old / 'dependencies' / 'eff-resources' / 'tools' / ('d' * 64), (1_600_000_000, 1_600_000_000))
            _make_eff_resources(new / 'dependencies', digest='e' * 64)
            os.utime(new / 'dependencies' / 'eff-resources' / 'tools' / ('e' * 64), (1_700_000_000, 1_700_000_000))
            (empty / 'dependencies').mkdir()
            found = native_tools.legacy_toolchains([old, new, empty])
            self.assertEqual([label for label, _ in found], [str(new), str(old)])
            self.assertEqual(found[0][1].name, 'e' * 64)
            single = native_tools.legacy_toolchains(old)
            self.assertEqual([label for label, _ in single], [str(old)])
            self.assertEqual(native_tools.legacy_toolchains(str(old)), single)

    def test_data_roots_include_nested_appdata_studio_data(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            appdata = base / 'appdata'
            local = base / 'localappdata'
            root = appdata / 'Endfield-Studio' / 'data'
            _make_eff_resources(root / 'dependencies', digest='f' * 64)
            env = mock.patch.dict(os.environ, {'APPDATA': str(appdata), 'LOCALAPPDATA': str(local)}, clear=False)
            with env, mock.patch.object(Path, 'home', return_value=base / 'home'):
                roots = native_tools._data_roots()
            self.assertIn(root, roots)
            found = native_tools.legacy_toolchains(roots)
            self.assertIn((str(root), (root / 'dependencies' / 'eff-resources' / 'tools' / ('f' * 64)).resolve()), found)


class ManifestTests(unittest.TestCase):
    RELEASE = {
        'tag_name': 'v2.0.22',
        'assets': [{'name': native_tools.TOOLS_ASSET, 'browser_download_url': 'https://github.com/x/eff-native-tools.json'}],
    }
    MANIFEST = {
        'format': native_tools.TOOLS_FORMAT,
        'url': 'https://github.com/ssice-a/EFF/releases/download/v2.0.22/EFF_Shared_Native_Tools_v2.0.22.zip',
        'bytes': 96_952_659,
        'sha256': 'f' * 64,
    }

    def test_reads_release_manifest(self) -> None:
        responses = [FakeResponse(self.RELEASE), FakeResponse(self.MANIFEST)]
        with mock.patch.object(native_tools, 'urlopen', side_effect=responses):
            manifest = native_tools.latest_manifest()
        self.assertEqual(manifest['bytes'], 96_952_659)
        self.assertEqual(manifest['framework'], 'v2.0.22')
        self.assertEqual(len(manifest['sha256']), 64)

    def test_rejects_unknown_format_or_bad_size(self) -> None:
        for manifest in (
            {**self.MANIFEST, 'format': 'OTHER/1'},
            {**self.MANIFEST, 'bytes': 0},
            {**self.MANIFEST, 'bytes': native_tools.MAX_TOOLS_BYTES + 1},
            {**self.MANIFEST, 'sha256': 'nope'},
        ):
            with mock.patch.object(
                native_tools, 'urlopen',
                side_effect=[FakeResponse(self.RELEASE), FakeResponse(manifest)],
            ):
                self.assertIsNone(native_tools.latest_manifest())

    def test_rate_limit_uses_official_download_without_api(self) -> None:
        limited = HTTPError(native_tools.TOOLS_API, 403, 'rate limit exceeded', {}, None)
        response = FakeResponse({**self.MANIFEST, 'framework': 'v2.0.22'})
        with mock.patch.object(native_tools, 'urlopen', side_effect=[limited, response]) as opened:
            result = native_tools.latest_manifest()
        self.assertEqual(opened.call_args.args[0].full_url,
                         'https://github.com/ssice-a/EFF/releases/latest/download/eff-native-tools.json')
        self.assertEqual(result['framework'], 'v2.0.22')
        self.assertEqual(result['sha256'], self.MANIFEST['sha256'])
        self.assertNotIn('api_url', result)

    def test_unavailable_override_does_not_contact_github(self) -> None:
        with mock.patch.dict(os.environ, {native_tools.MANIFEST_ENV: 'https://mirror.invalid/tools'}), \
                mock.patch.object(native_tools, 'urlopen', side_effect=OSError('offline')) as opened:
            self.assertIsNone(native_tools.latest_manifest())
        opened.assert_called_once()

    def test_network_failure_is_not_fatal(self) -> None:
        with mock.patch.object(native_tools, 'urlopen', side_effect=OSError('offline')):
            self.assertIsNone(native_tools.latest_manifest())

    def test_prefers_api_asset_endpoint_and_records_archive_api_url(self) -> None:
        release = {
            'tag_name': 'v2.0.41',
            'assets': [
                {
                    'name': native_tools.TOOLS_ASSET,
                    'url': 'https://api.github.com/repos/ssice-a/EFF/releases/assets/1',
                    'browser_download_url': 'https://github.com/ssice-a/EFF/releases/download/v2.0.41/eff-native-tools.json',
                },
                {
                    'name': 'EFF_Shared_Native_Tools_v2.0.41.zip',
                    'url': 'https://api.github.com/repos/ssice-a/EFF/releases/assets/2',
                    'browser_download_url': 'https://github.com/ssice-a/EFF/releases/download/v2.0.41/EFF_Shared_Native_Tools_v2.0.41.zip',
                },
            ],
        }
        manifest = {
            **self.MANIFEST,
            'url': 'https://github.com/ssice-a/EFF/releases/download/v2.0.41/EFF_Shared_Native_Tools_v2.0.41.zip',
        }
        seen: list[tuple[str, str | None]] = []
        responses = [FakeResponse(release), FakeResponse(manifest)]

        def _open(request, timeout=0):
            seen.append((request.full_url, request.get_header('Accept')))
            return responses.pop(0)

        with mock.patch.object(native_tools, 'urlopen', side_effect=_open):
            result = native_tools.latest_manifest()
        self.assertEqual(seen[0][0], native_tools.TOOLS_API)
        self.assertEqual(seen[1][0], 'https://api.github.com/repos/ssice-a/EFF/releases/assets/1')
        self.assertEqual(seen[1][1], 'application/octet-stream')
        self.assertEqual(result['framework'], 'v2.0.41')
        self.assertEqual(result['api_url'], 'https://api.github.com/repos/ssice-a/EFF/releases/assets/2')


class SharedToolsCliTests(unittest.TestCase):
    def test_blender_zero_exit_without_tools_does_not_report_ready(self) -> None:
        from studio.deps import cli

        with tempfile.TemporaryDirectory() as td, mock.patch.dict(os.environ), \
                mock.patch.object(cli, 'DependencyResolver') as resolver, \
                mock.patch.object(native_tools, 'install_native_tools', side_effect=native_tools.NativeToolsError('offline')), \
                mock.patch.object(cli.pc, 'BlenderBridge') as bridge, \
                mock.patch.object(cli.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0)), \
                mock.patch.object(cli, 'ensure_utf8_stdio'), mock.patch('sys.stdout', new_callable=io.StringIO) as output:
            resolver.return_value.resolve_eff_addon.return_value = Path(td) / 'addons'
            resolver.return_value.eff_resource_root.return_value = Path(td)
            resolver.return_value.find_eff_native_tools.return_value = None
            bridge.return_value.command.return_value = (['blender'], {})
            with self.assertRaisesRegex(SystemExit, 'no nativepack'):
                cli.cli_main(['--action', 'install-shared-tools', '--yes', '--data-root', td])
            self.assertNotIn('READY shared_tools', output.getvalue())


class StagingTests(unittest.TestCase):
    def test_staging_bytes_sum_archives(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tools = Path(td)
            staging = tools / f'{native_tools.STAGING_PREFIX}abc123'
            staging.mkdir()
            (staging / native_tools.ARCHIVE_NAME).write_bytes(b'x' * 10)
            self.assertEqual(native_tools.staging_archive_bytes(tools), 10)
            self.assertEqual(native_tools.staging_archive_bytes(tools / 'missing'), 0)

    def test_cleanup_removes_only_stale_staging(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tools = Path(td)
            old = tools / f'{native_tools.STAGING_PREFIX}old'
            fresh = tools / f'{native_tools.STAGING_PREFIX}new'
            keep = tools / 'payload'
            for path in (old, fresh, keep):
                path.mkdir()
            past = time.time() - 7200
            os.utime(old, (past, past))
            removed = native_tools.cleanup_staging(tools, max_age=3600)
            self.assertEqual(removed, 1)
            self.assertFalse(old.exists())
            self.assertTrue(fresh.is_dir())
            self.assertTrue(keep.is_dir())


class DownloadProgressTests(unittest.TestCase):
    def test_emits_percentage_while_archive_grows(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tools = Path(td)
            events: list[dict] = []
            manifest = {'bytes': 1000, 'url': 'https://example.invalid/x.zip', 'sha256': 'a' * 64, 'framework': 'v2'}
            with mock.patch.object(native_tools, 'latest_manifest', return_value=manifest):
                progress = native_tools.DownloadProgress(
                    tools, lambda **payload: events.append(payload),
                    interval=0.02, min_interval=0.0,
                )
                progress.start()
                try:
                    staging = tools / f'{native_tools.STAGING_PREFIX}w'
                    staging.mkdir()
                    archive = staging / native_tools.ARCHIVE_NAME
                    for size in (100, 400, 800):
                        archive.write_bytes(b'x' * size)
                        time.sleep(0.08)
                finally:
                    progress.stop()
            self.assertGreaterEqual(len(events), 2)
            percents = [int(event['percent']) for event in events]
            self.assertEqual(percents, sorted(percents))
            self.assertGreater(max(percents), 0)
            self.assertLessEqual(max(percents), 99)
            self.assertEqual(events[0]['total'], 1000)
            self.assertEqual(events[0]['stage'], 'shared_tools')
            self.assertIn('MB', events[0]['name'])
            self.assertIsNone(progress._thread)

    def test_silent_when_nothing_is_downloading(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            events: list[dict] = []
            progress = native_tools.DownloadProgress(
                Path(td), lambda **payload: events.append(payload),
                interval=0.02, min_interval=0.0,
            )
            progress.start()
            time.sleep(0.25)
            progress.stop()
            self.assertEqual(events, [])

    def test_stall_callback_fires(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tools = Path(td)
            events: list[dict] = []
            stalls: list[float] = []
            manifest = {'bytes': 10_000, 'url': '', 'sha256': 'a' * 64, 'framework': 'v2'}
            with mock.patch.object(native_tools, 'latest_manifest', return_value=manifest):
                progress = native_tools.DownloadProgress(
                    tools,
                    lambda **payload: events.append(payload),
                    interval=0.02,
                    min_interval=0.0,
                    stall_after=0.05,
                    on_stall=lambda: stalls.append(time.time()),  # noqa: E731
                )
                staging = tools / f'{native_tools.STAGING_PREFIX}s'
                staging.mkdir()
                (staging / native_tools.ARCHIVE_NAME).write_bytes(b'x' * 100)
                progress.start()
                try:
                    time.sleep(0.45)
                finally:
                    progress.stop()
            self.assertEqual(len(stalls), 1)
            self.assertTrue(events)


class ResolverReuseTests(unittest.TestCase):
    def _resolver(self, base: Path) -> DependencyResolver:
        deps = base / 'deps'
        deps.mkdir(exist_ok=True)
        return DependencyResolver(base, interactive=False, allow_download=False)

    def test_find_native_tools_uses_legacy_data_root(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            legacy = base / 'LegacyStudio'
            _make_eff_resources(legacy / 'dependencies', digest='9' * 64)
            current = base / 'current'
            current.mkdir()
            # EFF_RESOURCE_ROOT must point at the fixture: without it the
            # resolver reads the real host settings (`%LOCALAPPDATA%/EFF` on
            # Windows) and the test result depends on the machine it runs on.
            empty_root = str(current / 'dependencies' / 'eff-resources')
            with mock.patch.dict(os.environ, {
                'EFMI2EFF_DEPS_DIR': str(current / 'dependencies'),
                'EFF_NATIVE_TOOLS_DIR': '',
                'EFF_RESOURCE_ROOT': empty_root,
            }):
                resolver = self._resolver(base)
                with mock.patch.object(native_tools, 'legacy_toolchains',
                                       return_value=[(str(legacy), legacy / 'dependencies' / 'eff-resources' / 'tools' / ('9' * 64))]):
                    found = resolver.find_eff_native_tools()
            self.assertIsNotNone(found)
            self.assertEqual(found.name, '9' * 64)
            with mock.patch.dict(os.environ, {
                'EFMI2EFF_DEPS_DIR': str(current / 'dependencies'),
                'EFF_NATIVE_TOOLS_DIR': '',
                'EFF_RESOURCE_ROOT': empty_root,
            }):
                self.assertTrue(resolver.native_tools_are_reused(found))

    def test_local_toolchain_is_not_treated_as_reused(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            deps = base / 'dependencies'
            resources = _make_eff_resources(deps, digest='8' * 64)
            with mock.patch.dict(os.environ, {
                'EFMI2EFF_DEPS_DIR': str(deps),
                'EFF_NATIVE_TOOLS_DIR': '',
                'EFF_RESOURCE_ROOT': str(resources),
            }):
                resolver = self._resolver(base)
                with mock.patch.object(native_tools, 'legacy_toolchains', return_value=[]):
                    found = resolver.find_eff_native_tools()
                self.assertIsNotNone(found)
                self.assertFalse(resolver.native_tools_are_reused(found))
                self.assertEqual(found, (resources / 'tools' / ('8' * 64)).resolve())


@unittest.skipIf(os.name == 'nt', 'POSIX process-group cancellation')
class CancelTests(unittest.TestCase):
    def test_kill_process_tree_stops_children(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pid_file = Path(td) / 'child.pid'
            script = (
                f'import os, subprocess, sys, time\n'
                f'child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])\n'
                f'open({str(pid_file)!r}, "w").write(str(child.pid))\n'
                f'print("ready", flush=True)\n'
                f'time.sleep(30)\n'
            )
            proc = subprocess.Popen(
                [sys.executable, '-c', script],
                stdout=subprocess.PIPE, text=True, start_new_session=True,
            )
            self.addCleanup(lambda: proc.poll() is None and proc.kill())
            line = proc.stdout.readline()
            self.assertIn('ready', line)
            deadline = time.time() + 5
            while not pid_file.is_file() and time.time() < deadline:
                time.sleep(0.02)
            child_pid = int(pid_file.read_text(encoding='utf-8'))
            kill_process_tree(proc)
            proc.wait(timeout=10)
            self.assertIsNotNone(proc.poll())
            child_deadline = time.time() + 5
            while time.time() < child_deadline:
                try:
                    os.kill(child_pid, 0)
                except ProcessLookupError:
                    break
                # In PID-namespace containers/sandboxes init may not reap
                # orphaned children immediately; a zombie ('Z') is dead.
                stat_path = Path(f'/proc/{child_pid}/stat')
                try:
                    stat = stat_path.read_text(encoding='utf-8')
                    rparen = stat.rfind(')')
                    if rparen != -1 and stat[rparen + 2 : rparen + 3] == 'Z':
                        break
                except OSError:
                    break
                time.sleep(0.05)
            else:
                self.fail('grandchild survived the process-group kill')

    def test_cancel_deps_job_reports_cancelled(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(__file__).resolve().parents[2]
            data = Path(td)
            ctx = ServerContext(root, data, io.BytesIO())
            job = ctx.jobs.start(
                'deps',
                [sys.executable, '-c', 'import time; time.sleep(30)'],
                label='install-shared-tools',
            )
            registry = build_registry()
            self.assertEqual(registry['deps.cancel'](ctx, {'jobId': job.id}), {'cancelled': True})
            deadline = time.time() + 10
            while job.status == 'running' and time.time() < deadline:
                time.sleep(0.05)
            self.assertEqual(job.status, 'cancelled')
            self.assertEqual(job.exit_code, -1)

    def test_install_deduplicates_the_running_job(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(__file__).resolve().parents[2]
            ctx = ServerContext(root, Path(td), io.BytesIO())
            registry = build_registry()
            first = registry['deps.install'](ctx, {'component': 'shared-tools'})
            self.addCleanup(ctx.jobs.cancel, first['jobId'])
            second = registry['deps.install'](ctx, {'component': 'shared-tools'})
            self.assertEqual(second, {'jobId': first['jobId'], 'deduplicated': True})
            self.assertEqual(len(ctx.jobs.list_jobs()), 1)


if __name__ == '__main__':
    unittest.main()
