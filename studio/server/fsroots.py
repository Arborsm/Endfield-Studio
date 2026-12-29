"""Backend filesystem root registry for the ``studiofs`` protocol.

The backend is the only authority over which directories may be exposed to
the webview. Roots are reported to the Rust proxy (and through it the
frontend) via ``fs.roots``; the proxy re-validates and enforces them.
External directories are never statically whitelisted: they are registered
here with deterministic ids when backend methods need to expose them.
"""
from __future__ import annotations

import hashlib
import threading
from pathlib import Path


def valid_root_id(root_id: str) -> bool:
    if not root_id or len(root_id) > 64:
        return False
    return all(c.isascii() and (c.islower() or c.isdigit() or c == '-') for c in root_id)


class FsRootRegistry:
    def __init__(self) -> None:
        self._roots: dict[str, Path] = {}
        self._lock = threading.Lock()

    def register(self, root_id: str, path: str | Path) -> bool:
        if not valid_root_id(root_id):
            return False
        try:
            resolved = Path(path).resolve()
        except OSError:
            return False
        if not resolved.is_dir():
            return False
        with self._lock:
            self._roots[root_id] = resolved
        return True

    def register_dynamic_ex(self, prefix: str, path: str | Path) -> tuple[str | None, bool]:
        """Register a caller-supplied directory under a deterministic id.

        Returns ``(root_id, changed)`` without calling ``is_dir()`` on every
        other registered root.
        """
        try:
            resolved = Path(path).resolve()
        except OSError:
            return None, False
        if not resolved.is_dir():
            return None, False
        digest = hashlib.sha256(str(resolved).lower().encode('utf-8')).hexdigest()[:10]
        root_id = f'{prefix}-{digest}'
        if not valid_root_id(root_id):
            return None, False
        with self._lock:
            prev = self._roots.get(root_id)
            self._roots[root_id] = resolved
            changed = prev != resolved
        return root_id, changed

    def register_dynamic(self, prefix: str, path: str | Path) -> str | None:
        """Register a caller-supplied directory under a deterministic id.

        The id is ``<prefix>-<hash>`` where the hash derives from the
        canonical path, so repeated registrations are idempotent and two
        different directories never collide.
        """
        return self.register_dynamic_ex(prefix, path)[0]

    def unregister(self, root_id: str) -> None:
        with self._lock:
            self._roots.pop(root_id, None)

    def path_for(self, root_id: str) -> Path | None:
        with self._lock:
            return self._roots.get(root_id)

    def snapshot(self) -> list[dict[str, str]]:
        with self._lock:
            items = sorted(self._roots.items())
        # Drop roots that vanished from disk; the proxy performs the same
        # hygiene but a stale entry here would confuse frontend logic.
        result = []
        for root_id, path in items:
            if path.is_dir():
                result.append({'id': root_id, 'path': str(path)})
        return result

    def ref(self, root_id: str, *parts: str) -> dict[str, str] | None:
        """Build a ``{rootId, relativePath}`` reference if inside the root."""
        base = self.path_for(root_id)
        if base is None:
            return None
        candidate = base.joinpath(*parts)
        try:
            candidate.resolve().relative_to(base)
        except (OSError, ValueError):
            return None
        rel = Path(*parts).as_posix() if parts else ''
        return {'rootId': root_id, 'relativePath': rel}

    def ref_for_path(self, path: str | Path) -> dict[str, str] | None:
        """Reference an existing file under any registered root."""
        try:
            resolved = Path(path).resolve()
        except OSError:
            return None
        with self._lock:
            items = sorted(self._roots.items())
        for root_id, base in items:
            try:
                rel = resolved.relative_to(base)
            except ValueError:
                continue
            return {'rootId': root_id, 'relativePath': rel.as_posix()}
        return None
