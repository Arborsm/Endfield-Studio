"""End-to-end JSON-RPC smoke test for studio_backend (frozen exe or Python module).

Spawns the backend sidecar over stdio, exercises core RPC methods (``app.info``,
``app.cacheSummary``, ``viewer.listPackages``, optional ``viewer.clips``), and
exits non-zero if any handshake or critical module import fails.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path


def _send_rpc(proc: subprocess.Popen, req_id: int, method: str, params: dict | None = None, timeout: float = 30.0) -> dict:
    payload = json.dumps({'jsonrpc': '2.0', 'id': req_id, 'method': method, 'params': params or {}}) + '\n'
    assert proc.stdin is not None and proc.stdout is not None
    proc.stdin.write(payload.encode('utf-8'))
    proc.stdin.flush()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        line = proc.stdout.readline()
        if not line:
            stderr = (proc.stderr.read().decode('utf-8', 'replace') if proc.stderr else '')[-1000:]
            raise RuntimeError(f'backend exited early while waiting for {method}: {stderr}')
        try:
            msg = json.loads(line.decode('utf-8', 'replace'))
        except json.JSONDecodeError:
            continue
        if msg.get('id') == req_id:
            if 'error' in msg:
                raise RuntimeError(f'{method} RPC error: {msg["error"]}')
            return msg.get('result') or {}
    raise TimeoutError(f'{method} timed out after {timeout}s')


def run_smoke(cmd: list[str], require_offline_clips: bool = False) -> None:
    t0 = time.perf_counter()
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        info = _send_rpc(proc, 1, 'app.info')
        print(f'[smoke] app.info OK ({time.perf_counter() - t0:.2f}s): version={info.get("version")} frozen={info.get("frozen")}')

        cache = _send_rpc(proc, 2, 'app.cacheSummary')
        print(f'[smoke] app.cacheSummary OK: buckets={len(cache.get("buckets") or [])}')

        pkgs = _send_rpc(proc, 3, 'viewer.listPackages', {'language': 'zh'})
        print(f'[smoke] viewer.listPackages OK: packages={len(pkgs.get("packages") or [])}')

        if require_offline_clips:
            clips = _send_rpc(proc, 4, 'viewer.clips', {'character': 'ardelia'}, timeout=60.0)
            if not clips.get('offline'):
                raise RuntimeError(f'viewer.clips did not run offline: keys={list(clips.keys())}')
            print(f'[smoke] viewer.clips offline OK: clips={len(clips.get("clips") or [])}')
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


def main() -> int:
    parser = argparse.ArgumentParser(description='Smoke-test Endfield Studio JSON-RPC backend')
    parser.add_argument('--exe', type=Path, help='Path to frozen studio_backend.exe (default: run python -m studio.server)')
    root = Path(__file__).resolve().parents[2]
    parser.add_argument('--resource-root', type=Path, default=root)
    parser.add_argument('--data-root', type=Path, default=root / 'data')
    parser.add_argument('--require-offline-clips', action='store_true', help='Assert viewer.clips succeeds offline')
    args = parser.parse_args()

    base = [str(args.exe)] if args.exe else [sys.executable, '-m', 'studio.server']
    cmd = base + ['--resource-root', str(args.resource_root.resolve()), '--data-root', str(args.data_root.resolve())]
    run_smoke(cmd, require_offline_clips=args.require_offline_clips)
    print('[smoke] ALL CHECKS PASSED')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
