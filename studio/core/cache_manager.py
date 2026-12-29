"""Unified cache inspection, safe cleanup, and LRU trimming for Studio data roots."""
from __future__ import annotations

import os
import shutil
import threading
import time
from pathlib import Path
from typing import Any

from studio.core.fs_utils import safe_rmtree
from studio.core.official_sources import (
    canonical_package_path,
    is_character_source_prefab,
    is_valid_official_package,
)
from studio.paths import resolve_deps_dir, Work

_TEX_CACHE_MAX_BYTES = 512 * 1024 * 1024  # 512 MiB cap for decoded viewer PNGs
_TEX_TRIM_INTERVAL = 60.0
_TEX_TRIM_LOCK = threading.Lock()
_LAST_TEX_TRIM = 0.0


def _dir_stats(path: Path) -> tuple[int, int]:
    """Return ``(total_bytes, file_count)`` for *path* without following symlinks."""
    if not path.exists():
        return 0, 0
    if path.is_file():
        try:
            return path.stat().st_size, 1
        except OSError:
            return 0, 0
    total_bytes = 0
    file_count = 0
    for root, _dirs, files in os.walk(path, followlinks=False):
        for fname in files:
            try:
                total_bytes += os.path.getsize(os.path.join(root, fname))
                file_count += 1
            except OSError:
                pass
    return total_bytes, file_count


def _clear_dir_contents(path: Path) -> tuple[int, int]:
    """Remove all files and subdirectories inside *path*, returning ``(freed_bytes, removed_files)``."""
    if not path.is_dir():
        return 0, 0
    freed, files = _dir_stats(path)
    for child in list(path.iterdir()):
        try:
            if child.is_dir() and not child.is_symlink():
                safe_rmtree(child, ignore_errors=True)
            else:
                child.unlink(missing_ok=True)
        except OSError:
            pass
    after_bytes, after_files = _dir_stats(path)
    return max(0, freed - after_bytes), max(0, files - after_files)


def _bucket_paths(data_root: Path) -> dict[str, list[Path]]:
    root = Path(data_root).resolve()
    deps = resolve_deps_dir(root)
    return {
        'dropped_efmi': [root / Work.DROPPED],
        'exports': [root / 'outputs' / 'exports'],
        'convert_work': [root / Work.CONVERT],
        'official_blend': [root / Work.BLENDS],
        'viewer_tex': [root / Work.OLD_TEXTURES, root / Work.TEXTURES],
        'viewer_cache': [root / Work.VIEWER_MESHES, root / Work.CLIPS, root / Work.WARFARIN, root / Work.THUMBNAILS],
        'viewer_official': [root / Work.VIEWER_OFFICIAL],
        'animestudio_bundles': [deps / 'animestudio-workspace' / 'cache' / 'bundles'],
        'downloads': [deps / '_downloads', root / Work.GAMEBANANA],
        'official_sources': [root / 'inputs' / 'eff-character-sources'],
        'efmi_source_archive': [root / Work.EFMI_SOURCE_ARCHIVE],
    }


# Safe buckets included in "one-click clean safe caches" (never deletes user's
# installed mods, official character sources, or the 911 MB eidx asset index).
SAFE_CLEAN_BUCKETS = (
    'dropped_efmi',
    'convert_work',
    'viewer_tex',
    'viewer_cache',
    'animestudio_bundles',
    'downloads',
)


def cache_summary(data_root: Path) -> dict[str, Any]:
    """Inspect every Studio cache directory and return byte/file counts."""
    buckets_map = _bucket_paths(data_root)
    items: list[dict[str, Any]] = []
    total_bytes = 0
    reclaimable_bytes = 0
    for key, paths in buckets_map.items():
        b_bytes = 0
        b_files = 0
        existing_paths: list[str] = []
        for p in paths:
            if p.exists():
                existing_paths.append(str(p))
                sz, cnt = _dir_stats(p)
                b_bytes += sz
                b_files += cnt
        safe = key in SAFE_CLEAN_BUCKETS
        total_bytes += b_bytes
        if safe:
            reclaimable_bytes += b_bytes
        items.append({
            'id': key,
            'bytes': b_bytes,
            'sizeMb': round(b_bytes / (1024 * 1024), 1),
            'files': b_files,
            'safeDefault': safe,
            'paths': existing_paths,
        })
    return {
        'buckets': items,
        'totalBytes': total_bytes,
        'totalMb': round(total_bytes / (1024 * 1024), 1),
        'reclaimableBytes': reclaimable_bytes,
        'reclaimableMb': round(reclaimable_bytes / (1024 * 1024), 1),
    }


def migrate_legacy_official_characters(data_root: Path) -> int:
    """Move any character ``.eff`` previously unpacked into ``work/cache/viewer/official/<hash>``
    into the canonical ``inputs/eff-character-sources/`` directory."""
    root = Path(data_root).resolve()
    legacy_root = root / Work.VIEWER_OFFICIAL
    if not legacy_root.is_dir():
        return 0
    moved = 0
    for bucket in list(legacy_root.iterdir()):
        if not bucket.is_dir():
            continue
        for child in list(bucket.iterdir()):
            if not is_valid_official_package(child):
                continue
            if not is_character_source_prefab(child.stem):
                continue
            target = canonical_package_path(root, child.stem + '.prefab')
            if target == child:
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            if is_valid_official_package(target):
                # Canonical copy already exists; drop the duplicate.
                safe_rmtree(child, ignore_errors=True)
                moved += 1
            else:
                try:
                    shutil.move(str(child), str(target))
                    moved += 1
                except OSError:
                    pass
        try:
            if bucket.is_dir() and not any(bucket.iterdir()):
                bucket.rmdir()
        except OSError:
            pass
    return moved


def clear_cache_buckets(data_root: Path, bucket_ids: list[str] | None = None) -> dict[str, Any]:
    """Clear selected cache buckets (defaults to ``SAFE_CLEAN_BUCKETS``)."""
    buckets_map = _bucket_paths(data_root)
    targets = list(bucket_ids) if bucket_ids else list(SAFE_CLEAN_BUCKETS)
    freed_total = 0
    files_total = 0
    cleared: list[str] = []
    # Before clearing viewer_official, rescue any legacy character unpacks into canonical storage.
    if 'viewer_official' in targets:
        migrate_legacy_official_characters(data_root)
    for key in targets:
        if key == 'efmi_source_archive':
            from studio.core.mod_library.source_archive import clear_source_archive
            res = clear_source_archive(data_root)
            freed_total += int(res.get('freedBytes') or 0)
            files_total += int(res.get('cleared') or 0)
            cleared.append(key)
            continue
        paths = buckets_map.get(key)
        if not paths:
            continue
        for p in paths:
            freed, files = _clear_dir_contents(p)
            freed_total += freed
            files_total += files
        cleared.append(key)
    return {
        'cleared': cleared,
        'freedBytes': freed_total,
        'freedMb': round(freed_total / (1024 * 1024), 1),
        'removedFiles': files_total,
        'summary': cache_summary(data_root),
    }


def trim_viewer_tex_cache(cache_dir: Path, max_bytes: int = _TEX_CACHE_MAX_BYTES) -> int:
    """Enforce an LRU size cap on ``work/cache/textures/viewer-tex-v2`` and remove dead v1 ``work/cache/textures/viewer-tex``."""
    global _LAST_TEX_TRIM
    now = time.monotonic()
    with _TEX_TRIM_LOCK:
        if now - _LAST_TEX_TRIM < _TEX_TRIM_INTERVAL:
            return 0
        _LAST_TEX_TRIM = now

    removed = 0
    # Clean retired v1 texture cache directory if present
    legacy_v1 = cache_dir.with_name(Work.OLD_TEXTURES.name)
    if legacy_v1.is_dir():
        safe_rmtree(legacy_v1, ignore_errors=True)

    if not cache_dir.is_dir():
        return 0
    entries: list[tuple[float, int, Path]] = []
    total = 0
    try:
        for child in cache_dir.iterdir():
            if not child.is_file() or child.suffix.lower() != '.png':
                continue
            try:
                st = child.stat()
            except OSError:
                continue
            total += st.st_size
            entries.append((st.st_mtime, st.st_size, child))
    except OSError:
        return 0
    if total <= max_bytes:
        return 0
    # Delete oldest files first until below 80% of cap
    target_bytes = int(max_bytes * 0.8)
    entries.sort(key=lambda item: item[0])
    for _mtime, size, path in entries:
        if total <= target_bytes:
            break
        try:
            path.unlink(missing_ok=True)
            total -= size
            removed += 1
        except OSError:
            pass
    return removed
