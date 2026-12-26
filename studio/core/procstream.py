"""Qt-free subprocess streaming/progress utilities.

Sunk down from ``studio/gui/progress.py`` so the headless JSON-RPC backend
shares exactly the same semantics as the legacy GUI: ``[PROGRESS]`` line
parsing, output artifact prefixes and process-tree cancellation.
"""
from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Mapping
from typing import Any

PROGRESS_PREFIX = '[PROGRESS] '

ARTIFACT_PREFIXES = (
    ('INSTALLED ', 'installed'),
    ('HEALTH ', 'health'),
    ('DONE ', 'out'),
    ('WORK ', 'work'),
    ('LOGS ', 'logs'),
    ('REPORTS ', 'reports'),
)


def parse_progress_line(line: str) -> dict[str, Any] | None:
    stripped = line.strip()
    if not stripped.startswith(PROGRESS_PREFIX):
        return None
    try:
        payload = json.loads(stripped[len(PROGRESS_PREFIX):])
    except (ValueError, TypeError):
        return None
    return payload if isinstance(payload, dict) else None


def parse_artifact_line(line: str) -> tuple[str, str] | None:
    """Return ``(key, path)`` for DONE/WORK/LOGS/REPORTS/INSTALLED lines."""
    stripped = line.strip()
    for prefix, key in ARTIFACT_PREFIXES:
        if stripped.startswith(prefix):
            return key, stripped[len(prefix):].strip()
    return None


def kill_process_tree(proc: subprocess.Popen | None) -> None:
    """Terminate *proc* together with its descendants.

    Jobs are started in their own process group on POSIX, so signalling the
    group also stops the Wine/Blender children a deps install spawned; killing
    only the CLI would leave the download running.
    """
    if proc is None or proc.poll() is not None:
        return
    if os.name == 'nt':
        try:
            subprocess.run(
                ['taskkill', '/F', '/T', '/PID', str(proc.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
        except (OSError, subprocess.SubprocessError):
            try:
                proc.kill()
            except OSError:
                pass
        return
    import signal
    try:
        pgid = os.getpgid(proc.pid)
    except OSError:
        pgid = None
    if pgid is not None:
        try:
            os.killpg(pgid, signal.SIGTERM)
        except OSError:
            pass
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(pgid, signal.SIGKILL)
            except OSError:
                pass
        else:
            return
        try:
            proc.wait(timeout=2)
            return
        except subprocess.TimeoutExpired:
            pass
    try:
        proc.terminate()
    except OSError:
        pass
    try:
        proc.kill()
    except OSError:
        pass


_PYI_LIBPATH_VARS = ('LD_LIBRARY_PATH', 'DYLD_LIBRARY_PATH', 'LIBPATH')


def _is_pyinstaller_env_key(key: str) -> bool:
    upper = key.upper()
    return (
        upper.startswith('_PYI_')
        or upper == '_MEIPASS2'
        or upper == 'PYINSTALLER_RESET_ENVIRONMENT'
    )


def clean_subprocess_env(
    base_env: Mapping[str, str] | None = None,
    extra: Mapping[str, str | None] | None = None,
) -> dict[str, str]:
    """Return a subprocess environment scrubbed of PyInstaller bootloader state.

    When ``studio_backend`` runs as a frozen PyInstaller onefile executable,
    its environment contains internal variables (``_PYI_PARENT_PROCESS_LEVEL``,
    ``_PYI_ARCHIVE_FILE``, ``_PYI_APPLICATION_HOME_DIR``, etc.) and POSIX
    library path overrides (``LD_LIBRARY_PATH`` / ``*_ORIG``). Inheriting
    those into independent child processes (such as the self-update installer,
    game launchers, or another frozen executable) causes PyInstaller
    bootloaders to reuse a stale or deleted temporary extraction directory.
    """
    source = os.environ if base_env is None else base_env
    env = {k: v for k, v in source.items() if not _is_pyinstaller_env_key(k)}
    for var in _PYI_LIBPATH_VARS:
        orig_key = f'{var}_ORIG'
        if orig_key in env:
            orig_val = env.pop(orig_key)
            if orig_val:
                env[var] = orig_val
            else:
                env.pop(var, None)
    if extra:
        env.update({k: v for k, v in extra.items() if v is not None})
    return env


def child_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """Environment for pipeline child processes: scrubbed + forced UTF-8 stdio."""
    merged: dict[str, str | None] = {
        'PYTHONUTF8': '1',
        'PYTHONIOENCODING': 'utf-8',
    }
    if extra:
        merged.update(extra)
    return clean_subprocess_env(extra=merged)
