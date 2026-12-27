"""Host-side EFF shared-tools installer tests.

A local HTTP server stands in for the GitHub release asset: it supports Range
requests, can drop the first response mid-transfer, and counts requests. That
covers the release-critical behaviours the addon's own downloader lacks:
progress, resume after a stall, retry, SHA256 verification and the receipt the
EFF_Blender addon reads.
"""
from __future__ import annotations

import hashlib
import http.server
import io
import json
import os
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import _bootstrap  # noqa: F401  (repo root on sys.path)

from studio.deps import native_tools
from studio.deps.native_tools import NativeToolsError


def _make_tools_zip(path: Path, *, members: dict[str, bytes] | None = None) -> bytes:
    payload_members = {
        'nativepack/eff_author_assets.dll': b'MZ assets',
        'nativepack/eff_author_core.dll': b'MZ core',
        'nativepack/texconv.exe': b'MZ texconv',
        'nativepack/THIRD_PARTY_NOTICES': b'notices',
        'vendor/PIL/__init__.py': b'# pillow',
        'vendor/PIL/_imaging.cp311-win_amd64.pyd': b'MZ pyd311',
        'vendor/PIL/_imaging.cp313-win_amd64.pyd': b'MZ pyd313',
        'vendor/PIL/_version.py': b'__version__ = "1"',
        'vendor/PIL/Image.py': b'# image',
        'vendor/PIL/ImageOps.py': b'# extra pillow module',
        'nativepack/ignored.txt': b'not part of the install',
    }
    if members is not None:
        payload_members = members
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name, data in payload_members.items():
            archive.writestr(f'EFF_Native_Tools/{name}', data)
    data = buffer.getvalue()
    path.write_bytes(data)
    return data


class _RangeServer(http.server.ThreadingHTTPServer):
    daemon_threads = True
    payload = b''
    drop_after: int | None = None
    drop_forever = False
    requests: list[dict] = []


class _RangeHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *_args):  # keep the test output clean
        return

    def do_GET(self) -> None:
        server = self.server
        assert isinstance(server, _RangeServer)
        range_header = self.headers.get('Range')
        server.requests.append({'range': range_header})
        data: bytes = server.payload
        start = 0
        if range_header and range_header.startswith('bytes='):
            start = int(range_header[len('bytes='):].split('-')[0] or 0)
        body = data[start:]
        if range_header:
            self.send_response(206)
            self.send_header('Content-Range', f'bytes {start}-{len(data) - 1}/{len(data)}')
        else:
            self.send_response(200)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Accept-Ranges', 'bytes')
        self.end_headers()
        drop = server.drop_after
        if drop is not None and not server.drop_forever:
            server.drop_after = None
        if drop is not None and server.drop_forever:
            self.wfile.write(body[:drop])
            self.wfile.flush()
            self.close_connection = True
            return
        if drop is not None:
            self.wfile.write(body[:drop])
            self.wfile.flush()
            self.close_connection = True
            return
        self.wfile.write(body)


def _start_server(payload: bytes) -> tuple[_RangeServer, threading.Thread]:
    server = _RangeServer(('127.0.0.1', 0), _RangeHandler)
    server.payload = payload
    server.requests = []
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


class InstallerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.base = Path(self._td.name)
        self.tools = self.base / 'eff-resources' / 'tools'
        self.tools.mkdir(parents=True)
        self.archive = self.base / 'native-tools.zip'
        self.payload = _make_tools_zip(self.archive)
        self.digest = hashlib.sha256(self.payload).hexdigest()
        self.server, self.thread = _start_server(self.payload)
        self.addCleanup(self.thread.join, 2)
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.server.server_close)
        self.manifest = {
            'url': f'http://127.0.0.1:{self.server.server_address[1]}/EFF_Shared_Native_Tools.zip',
            'bytes': len(self.payload),
            'sha256': self.digest,
            'framework': 'v2.0.22',
        }

    def _events(self) -> list[dict]:
        events: list[dict] = []
        return events

    def test_install_downloads_verifies_and_writes_receipt(self) -> None:
        events: list[dict] = []
        self.server.drop_after = len(self.payload) // 3
        installed = native_tools.install_native_tools(
            self.tools, manifest=self.manifest, emit=lambda **event: events.append(event),
            timeout=5, max_retries=3,
        )
        self.assertEqual(installed, (self.tools / self.digest).resolve())
        self.assertTrue((installed / 'nativepack' / 'eff_author_assets.dll').is_file())
        self.assertTrue((installed / 'vendor' / 'PIL' / 'Image.py').is_file())
        self.assertTrue((installed / 'vendor' / 'PIL' / 'ImageOps.py').is_file())
        self.assertFalse((installed / 'nativepack' / 'ignored.txt').exists())
        receipt = json.loads((self.tools / 'current.json').read_text(encoding='utf-8'))
        self.assertEqual(receipt['format'], native_tools.TOOLS_INSTALL_FORMAT)
        self.assertEqual(receipt['sha256'], self.digest)
        self.assertEqual(receipt['release'], 'v2.0.22')
        self.assertGreaterEqual(len(self.server.requests), 2)
        self.assertIsNone(self.server.requests[0]['range'])
        self.assertEqual(self.server.requests[1]['range'], f'bytes={len(self.payload) // 3}-')
        percents = [event['percent'] for event in events if 'percent' in event]
        self.assertIn(100, percents)
        self.assertGreater(len([p for p in percents if 0 < p < 100]), 0)
        self.assertEqual(percents, sorted(percents))
        self.assertEqual([p for p in self.tools.iterdir() if p.name.startswith(native_tools.STAGING_PREFIX)], [])

    def test_second_install_is_a_no_op(self) -> None:
        first = native_tools.install_native_tools(self.tools, manifest=self.manifest, timeout=5)
        count = len(self.server.requests)
        events: list[dict] = []
        second = native_tools.install_native_tools(
            self.tools, manifest=self.manifest, emit=lambda **event: events.append(event), timeout=5,
        )
        self.assertEqual(first, second)
        self.assertEqual(len(self.server.requests), count)
        self.assertEqual(events[-1]['percent'], 100)

    def test_sha_mismatch_fails_cleanly(self) -> None:
        bad = dict(self.manifest, sha256='0' * 64)
        with self.assertRaises(NativeToolsError):
            native_tools.install_native_tools(self.tools, manifest=bad, timeout=5, max_retries=1)
        self.assertFalse((self.tools / 'current.json').exists())
        self.assertEqual([p for p in self.tools.iterdir() if p.name.startswith(native_tools.STAGING_PREFIX)], [])

    def test_retries_are_bounded(self) -> None:
        self.server.drop_after = 10
        self.server.drop_forever = True
        with self.assertRaises(NativeToolsError):
            native_tools.install_native_tools(self.tools, manifest=self.manifest, timeout=5, max_retries=2)
        self.assertFalse((self.tools / 'current.json').exists())

    def test_offline_archive_install(self) -> None:
        events: list[dict] = []
        with mock.patch.dict(os.environ, {
            native_tools.ARCHIVE_ENV: str(self.archive),
            native_tools.SHA_ENV: self.digest,
        }), mock.patch.object(native_tools, 'latest_manifest', return_value=None):
            installed = native_tools.install_native_tools(
                self.tools, emit=lambda **event: events.append(event),
            )
        self.assertIsNotNone(installed)
        self.assertEqual(events[-1]['percent'], 100)
        self.assertEqual(self.server.requests, [])

    def test_offline_install_without_sha_is_rejected(self) -> None:
        with mock.patch.dict(os.environ, {native_tools.ARCHIVE_ENV: str(self.archive)}, clear=False):
            os.environ.pop(native_tools.SHA_ENV, None)
            with mock.patch.object(native_tools, 'latest_manifest', return_value=None):
                with self.assertRaises(NativeToolsError):
                    native_tools.install_native_tools(self.tools)

    def test_offline_with_valid_install_is_a_no_op(self) -> None:
        native_tools.install_native_tools(self.tools, manifest=self.manifest, timeout=5)
        with (
            mock.patch.object(native_tools, 'latest_manifest', return_value=None),
            mock.patch.dict(os.environ, {}, clear=False),
        ):
            os.environ.pop(native_tools.ARCHIVE_ENV, None)
            installed = native_tools.install_native_tools(self.tools)
        self.assertEqual(installed.name, self.digest)

    def test_manifest_override_file(self) -> None:
        manifest_file = self.base / 'manifest.json'
        manifest_file.write_text(json.dumps({
            'format': native_tools.TOOLS_FORMAT,
            'url': 'https://github.com/ssice-a/EFF/releases/download/v2.0.22/x.zip',
            'bytes': 1234,
            'sha256': 'a' * 64,
        }), encoding='utf-8')
        with mock.patch.dict(os.environ, {native_tools.MANIFEST_ENV: str(manifest_file)}):
            manifest = native_tools.latest_manifest()
        self.assertEqual(manifest['bytes'], 1234)
        self.assertEqual(manifest['sha256'], 'a' * 64)

    def test_prefers_api_asset_endpoint_when_manifest_provides_it(self) -> None:
        api_server, api_thread = _start_server(self.payload)
        self.addCleanup(api_thread.join, 2)
        self.addCleanup(api_server.shutdown)
        self.addCleanup(api_server.server_close)
        manifest = dict(
            self.manifest,
            api_url=f'http://127.0.0.1:{api_server.server_address[1]}/asset',
        )
        installed = native_tools.install_native_tools(self.tools, manifest=manifest, timeout=5)
        self.assertEqual(installed, (self.tools / self.digest).resolve())
        self.assertEqual(self.server.requests, [])
        self.assertGreaterEqual(len(api_server.requests), 1)


class ExtractTests(unittest.TestCase):
    def test_rejects_path_traversal_and_wrong_root(self) -> None:
        for members in (
            {'../evil.txt': b'x'},
            {'nativepack/eff_author_assets.dll': b'x'},
        ):
            with tempfile.TemporaryDirectory() as td:
                archive = Path(td) / 'bad.zip'
                with zipfile.ZipFile(archive, 'w') as package:
                    for name, data in members.items():
                        package.writestr(f'EFF_Native_Tools/{name}', data)
                with self.assertRaises(NativeToolsError):
                    native_tools.extract_archive(archive, Path(td) / 'out')
                self.assertFalse((Path(td) / 'out' / 'evil.txt').exists())

    def test_missing_required_member_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            archive = Path(td) / 'partial.zip'
            members = {name: b'x' for name in native_tools.REQUIRED_MEMBERS}
            members.pop('vendor/PIL/Image.py')
            with zipfile.ZipFile(archive, 'w') as package:
                for name, data in members.items():
                    package.writestr(f'EFF_Native_Tools/{name}', data)
            with self.assertRaises(NativeToolsError) as ctx:
                native_tools.extract_archive(archive, Path(td) / 'out')
            self.assertIn('Image.py', str(ctx.exception))


if __name__ == '__main__':
    unittest.main()
