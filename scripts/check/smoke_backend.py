"""Smoke test for the frozen studio_backend sidecar.

Spawns the executable, performs an app.info round-trip plus an unknown-method
error check, and verifies nothing but protocol frames reaches stdout. Used by
CI after the PyInstaller build; also handy locally:

    python scripts/check/smoke_backend.py [path-to-studio_backend.exe]
"""
from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from pathlib import Path


def main() -> int:
    root = Path(__file__).resolve().parents[2]
    exe = Path(sys.argv[1]) if len(sys.argv) > 1 else root / 'artifacts/dist/studio_backend.exe'
    if not exe.is_file():
        print(f'FAIL backend exe missing: {exe}')
        return 1

    proc = subprocess.Popen(
        [str(exe), '--resource-root', str(root), '--data-root', str(root / 'data')],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    responses: dict[int, dict] = {}
    non_protocol: list[str] = []

    def reader() -> None:
        for raw in proc.stdout:
            line = raw.decode('utf-8', 'replace').strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except Exception:
                non_protocol.append(line[:120])
                continue
            if 'id' in msg:
                responses[msg['id']] = msg

    threading.Thread(target=reader, daemon=True).start()

    def send(idx: int, method: str, params: dict | None = None) -> None:
        proc.stdin.write((json.dumps({'jsonrpc': '2.0', 'id': idx, 'method': method, 'params': params or {}}) + '\n').encode())
        proc.stdin.flush()

    try:
        send(1, 'app.info')
        send(2, 'no.such.method')
        deadline = time.time() + 30
        while time.time() < deadline and len(responses) < 2:
            time.sleep(0.2)
    finally:
        proc.kill()

    failures = []
    info = responses.get(1, {}).get('result') or {}
    if not info.get('frozen'):
        failures.append('app.info did not report frozen:true')
    err = responses.get(2, {}).get('error') or {}
    if err.get('code') != -32601:
        failures.append(f'unknown method returned unexpected error: {err}')
    if non_protocol:
        failures.append(f'non-protocol output on stdout: {non_protocol[:2]}')

    if failures:
        for failure in failures:
            print('FAIL', failure)
        return 1
    print('SMOKE_OK frozen backend round-trip clean')
    return 0


if __name__ == '__main__':
    sys.exit(main())
