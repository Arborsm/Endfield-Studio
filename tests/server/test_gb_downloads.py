"""Download manager tests: lifecycle, progress notifications, cancellation,
md5 verification, journal persistence — all against a loopback HTTP server."""
from __future__ import annotations

import hashlib
import io
import json
import os
import sys
import threading
import time
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

PAYLOAD = os.urandom(256 * 1024)
PAYLOAD_MD5 = hashlib.md5(PAYLOAD).hexdigest()


class _Handler(BaseHTTPRequestHandler):
    slow = False

    def do_GET(self):  # noqa: N802 - stdlib hook
        if self.path.startswith('/slow'):
            self.send_response(200)
            self.send_header('Content-Type', 'application/octet-stream')
            self.send_header('Content-Length', str(4 * 1024 * 1024))
            self.end_headers()
            for _ in range(256):
                self.wfile.write(os.urandom(16 * 1024))
                time.sleep(0.01)
            return
        if self.path.startswith('/badzip'):
            body = b'this is not a zip at all'
            self.send_response(200)
            self.send_header('Content-Type', 'application/octet-stream')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path.startswith('/mod.zip'):
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, 'w') as zf:
                zf.writestr('readme.txt', 'hello')
            body = buf.getvalue()
            self.send_response(200)
            self.send_header('Content-Type', 'application/octet-stream')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path.startswith('/file'):
            self.send_response(200)
            self.send_header('Content-Type', 'application/octet-stream')
            self.send_header('Content-Length', str(len(PAYLOAD)))
            self.end_headers()
            self.wfile.write(PAYLOAD)
            return
        self.send_response(404)
        self.end_headers()

    def log_message(self, *args):  # silence
        pass


def _make_ctx(tmp: Path):
    from studio.server.context import ServerContext

    class _Sink(io.RawIOBase):
        def writable(self):
            return True

        def write(self, b):
            return len(b)

    ctx = ServerContext(REPO, tmp, _Sink())
    # capture notifications
    ctx.notifications = []
    original_notify = ctx.notify

    def spy(method, params=None):
        ctx.notifications.append((method, params))
        # do not write binary garbage through the real writer; swallow
        return None

    ctx.notify = spy  # type: ignore[assignment]
    ctx._original_notify = original_notify  # keep reference for completeness
    return ctx


def _wait_for(cond, timeout=15.0, what='condition'):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if cond():
            return True
        time.sleep(0.05)
    raise AssertionError(f'timed out waiting for {what}')


class ServerFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), _Handler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        import tempfile

        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.ctx = _make_ctx(Path(self._tmp.name))
        from studio.server import downloads

        downloads.reset_manager_for_tests()
        self.addCleanup(downloads.reset_manager_for_tests)
        self.mgr = downloads.get_manager(self.ctx)

    def url(self, path):
        return f'http://127.0.0.1:{self.port}{path}'

    def find(self, dl_id):
        return next((r for r in self.mgr.list() if r['id'] == dl_id), None)


class DownloadLifecycleTest(ServerFixture):
    def test_successful_download_emits_progress_and_completes(self):
        rec = self.mgr.start(url=self.url('/file'), file='payload.bin', md5=PAYLOAD_MD5, mod_name='TestMod')
        dl_id = rec['id']
        _wait_for(lambda: (self.find(dl_id) or {}).get('status') == 'done', what='done status')

        final = self.find(dl_id)
        self.assertEqual(final['bytes'], len(PAYLOAD))
        self.assertEqual(final['total'], len(PAYLOAD))
        self.assertTrue(Path(final['path']).exists())
        self.assertEqual(Path(final['path']).read_bytes(), PAYLOAD)
        # unknown binary payload classifies as unknown but still completes
        self.assertEqual(final['kind'], 'unknown')

        methods = [m for m, _ in self.ctx.notifications]
        self.assertIn('gb.download.progress', methods)
        snaps = [p for m, p in self.ctx.notifications if m == 'gb.download.progress' and p.get('id') == dl_id]
        statuses = [s['status'] for s in snaps]
        self.assertIn('downloading', statuses)
        self.assertEqual(statuses[-1], 'done')

    def test_md5_mismatch_fails_and_removes_file(self):
        rec = self.mgr.start(url=self.url('/file'), file='payload.bin', md5='0' * 32)
        dl_id = rec['id']
        _wait_for(lambda: (self.find(dl_id) or {}).get('status') == 'error', what='error status')
        final = self.find(dl_id)
        self.assertIn('md5 mismatch', final['error'])
        self.assertFalse(Path(final['path']).exists())
        self.assertFalse((Path(final['path']).parent / (Path(final['path']).name + '.part')).exists())

    def test_cancel_mid_download(self):
        rec = self.mgr.start(url=self.url('/slow'), file='slow.bin')
        dl_id = rec['id']
        _wait_for(lambda: (self.find(dl_id) or {}).get('status') == 'downloading', what='downloading status')
        self.assertTrue(self.mgr.cancel(dl_id))
        _wait_for(lambda: (self.find(dl_id) or {}).get('status') == 'cancelled', what='cancelled status')
        final = self.find(dl_id)
        self.assertFalse(Path(final['path']).exists())
        part = Path(final['path']).parent / (Path(final['path']).name + '.part')
        self.assertFalse(part.exists())

    def test_cancel_queued_download(self):
        # saturate both slots with slow downloads, queue a third, cancel it
        first = self.mgr.start(url=self.url('/slow'), file='s1.bin')
        second = self.mgr.start(url=self.url('/slow'), file='s2.bin')
        third = self.mgr.start(url=self.url('/slow'), file='s3.bin')
        _wait_for(lambda: (self.find(first['id']) or {}).get('status') == 'downloading', what='slot1 downloading')
        _wait_for(lambda: (self.find(second['id']) or {}).get('status') == 'downloading', what='slot2 downloading')
        self.assertEqual((self.find(third['id']) or {}).get('status'), 'queued')
        self.assertTrue(self.mgr.cancel(third['id']))
        self.assertEqual((self.find(third['id']) or {}).get('status'), 'cancelled')
        self.mgr.cancel(first['id'])
        self.mgr.cancel(second['id'])
        _wait_for(lambda: (self.find(first['id']) or {}).get('status') == 'cancelled', what='first cancelled')
        _wait_for(lambda: (self.find(second['id']) or {}).get('status') == 'cancelled', what='second cancelled')
        # queued item must never resurrect into downloading afterwards
        time.sleep(0.4)
        self.assertEqual((self.find(third['id']) or {}).get('status'), 'cancelled')

    def test_rejects_non_https_remote_urls(self):
        with self.assertRaises(ValueError):
            self.mgr.start(url='http://example.com/evil.bin', file='x.bin')

    def test_zip_download_finishes_done(self):
        rec = self.mgr.start(url=self.url('/mod.zip'), file='mod.zip')
        dl_id = rec['id']
        _wait_for(lambda: (self.find(dl_id) or {}).get('status') == 'done', what='done status')
        final = self.find(dl_id)
        # a plain zip with no eff/efmi markers classifies as unknown — the
        # manager still reports done and keeps the file for the user
        self.assertEqual(final['kind'], 'unknown')
        self.assertTrue(Path(final['path']).exists())


class JournalTest(ServerFixture):
    def test_journal_persists_finished_records(self):
        rec = self.mgr.start(url=self.url('/file'), file='payload.bin', md5=PAYLOAD_MD5)
        dl_id = rec['id']
        _wait_for(lambda: (self.find(dl_id) or {}).get('status') == 'done', what='done status')
        journal = self.mgr.journal_path
        self.assertTrue(journal.exists())
        raw = json.loads(journal.read_text(encoding='utf-8'))
        self.assertTrue(any(r.get('id') == dl_id for r in raw))

    def test_inflight_records_become_interrupted_on_reload(self):
        rec = self.mgr.start(url=self.url('/slow'), file='slow.bin')
        dl_id = rec['id']
        _wait_for(lambda: (self.find(dl_id) or {}).get('status') == 'downloading', what='downloading')
        self.mgr._save_journal()

        from studio.server.downloads import DownloadManager

        reloaded = DownloadManager(self.ctx)
        entry = next((r for r in reloaded.list() if r['id'] == dl_id), None)
        self.assertIsNotNone(entry)
        self.assertEqual(entry['status'], 'interrupted')
        # stop the slow worker and wait for teardown, else the temp dir is busy
        self.mgr.cancel(dl_id)
        _wait_for(lambda: (self.find(dl_id) or {}).get('status') == 'cancelled', what='cancelled')

    def test_remove_and_clear_finished(self):
        rec = self.mgr.start(url=self.url('/file'), file='payload.bin', md5=PAYLOAD_MD5)
        dl_id = rec['id']
        _wait_for(lambda: (self.find(dl_id) or {}).get('status') == 'done', what='done')
        self.assertFalse(self.mgr.remove('nonexistent'))
        self.assertTrue(self.mgr.remove(dl_id))
        self.assertIsNone(self.find(dl_id))

        rec2 = self.mgr.start(url=self.url('/file'), file='payload2.bin', md5=PAYLOAD_MD5)
        _wait_for(lambda: (self.find(rec2['id']) or {}).get('status') == 'done', what='done 2')
        cleared = self.mgr.clear_finished()
        self.assertGreaterEqual(cleared, 1)
        self.assertEqual(self.mgr.list(), [])


if __name__ == '__main__':
    unittest.main()
