"""Shared server context: roots, jobs, settings access, stdout writer."""
from __future__ import annotations

import copy
import threading
from pathlib import Path
from typing import Any, BinaryIO, Callable

from studio.core import settings as core_settings
from studio.paths import Work, migrate_work_layout
from studio.server.fsroots import FsRootRegistry
from studio.server.jobs import JobManager
from studio.server import rpc


class ServerContext:
    def __init__(self, resource_root: Path, data_root: Path, stdout: BinaryIO,
                 data_root_explicit: bool = False) -> None:
        self.resource_root = Path(resource_root)
        self.data_root = Path(data_root)
        migrate_work_layout(self.data_root)
        self.data_root_explicit = data_root_explicit
        self._stdout = stdout
        self._write_lock = threading.Lock()
        self.roots = FsRootRegistry()
        self.jobs = JobManager(self.notify)
        self._key_locks: dict[str, threading.Lock] = {}
        self._key_locks_guard = threading.Lock()
        self._settings_lock = threading.Lock()
        self._settings_cache_sig: tuple[int, int] | None = None
        self._settings_cache: dict[str, Any] | None = None
        self.shutdown_event = threading.Event()

    # ---- protocol output -------------------------------------------------

    def write(self, message: dict) -> None:
        with self._write_lock:
            rpc.write_message(self._stdout, message)

    def notify(self, method: str, params: Any = None) -> None:
        message: dict[str, Any] = {'jsonrpc': '2.0', 'method': method}
        if params is not None:
            message['params'] = params
        self.write(message)

    def log_warning(self, tag: str, message: str) -> None:
        import sys
        try:
            sys.stderr.write(f'[WARN][{tag}] {message}\n')
            sys.stderr.flush()
        except OSError:
            pass

    def emit_roots(self) -> None:
        self.notify('fs.roots', {'roots': self.roots.snapshot()})

    def register_root(self, root_id: str, path: str | Path) -> bool:
        changed = self.roots.register(root_id, path)
        if changed:
            self.emit_roots()
        return changed

    def register_dynamic_root(self, prefix: str, path: str | Path) -> str | None:
        root_id, changed = self.roots.register_dynamic_ex(prefix, path)
        if root_id and changed:
            self.emit_roots()
        return root_id

    # ---- settings --------------------------------------------------------

    def _settings_sig(self, path: Path) -> tuple[int, int]:
        try:
            st = path.stat()
            return (st.st_mtime_ns, st.st_size)
        except OSError:
            return (-1, -1)

    def settings(self) -> dict[str, Any]:
        settings_path = self.data_root / Work.SETTINGS
        sig = self._settings_sig(settings_path)
        with self._settings_lock:
            if self._settings_cache is not None and self._settings_cache_sig == sig:
                return copy.deepcopy(self._settings_cache)
        loaded = core_settings.load_settings(settings_path)
        with self._settings_lock:
            self._settings_cache_sig = sig
            self._settings_cache = copy.deepcopy(loaded)
        return loaded

    def merge_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        settings_path = self.data_root / Work.SETTINGS
        merged = core_settings.merge_settings(patch, settings_path)
        sig = self._settings_sig(settings_path)
        with self._settings_lock:
            self._settings_cache_sig = sig
            self._settings_cache = copy.deepcopy(merged)
        self.notify('settings.changed', {'settings': merged})
        return merged

    # ---- serialization ---------------------------------------------------

    def lock_for(self, key: str) -> threading.Lock:
        """Per-key mutex: operations on the same mod folder, plugin dir or
        settings file serialize, everything else runs concurrently."""
        with self._key_locks_guard:
            return self._key_locks.setdefault(key, threading.Lock())


MethodHandler = Callable[[ServerContext, Any], Any]
