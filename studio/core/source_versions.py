"""Version tracking for AnimeStudio-generated official .eff source packages.

Each package under ``inputs/eff-character-sources/<stem>.eff`` carries a
``.eff-source-info.json`` marker written right after export. The marker records
which AnimeStudio version produced the package, so the converter can detect
stale sources when the toolchain moves forward, and prompt for or perform
regeneration instead of silently consuming outdated data. (v1.9.9 facial
morphMapping data is exported separately via --export-eff-animations as
.eanim and is NOT part of these prefab source packages.)
"""
from __future__ import annotations

import json
from pathlib import Path
import time

from studio.deps.constants import (
    ANIMESTUDIO_VERSION,
    MIN_CHARACTER_SOURCE_ANIMESTUDIO_VERSION,
)

# Minimum AnimeStudio version whose prefab source output the pipeline accepts.
# Bump ONLY when a release actually changes .eff source content/structure in a
# way the pipeline depends on -- not on every upstream release. The recording
# of the exact exporting version still happens per package for diagnostics.
MIN_SOURCE_VERSION = MIN_CHARACTER_SOURCE_ANIMESTUDIO_VERSION

SOURCE_INFO_NAME = '.eff-source-info.json'
SOURCE_INFO_FORMAT = 'EFF_CHARACTER_SOURCE/1'


def version_tuple(raw: str) -> tuple[int, ...]:
    parts = []
    for piece in str(raw or '').lstrip('v').split('.'):
        digits = ''.join(c for c in piece if c.isdigit())
        if digits == '':
            break
        parts.append(int(digits))
    return tuple(parts)


def write_source_info(eff_dir: Path, prefab: str, animestudio_version: str | None = None, extra: dict | None = None) -> Path:
    """Write the per-package version marker after a successful export."""
    eff_dir = Path(eff_dir)
    payload = {
        'format': SOURCE_INFO_FORMAT,
        'animestudio_version': animestudio_version or ANIMESTUDIO_VERSION,
        'prefab': str(prefab),
        'generated_at': time.strftime('%Y-%m-%d %H:%M:%S'),
    }
    if extra:
        payload.update(extra)
    marker = eff_dir / SOURCE_INFO_NAME
    marker.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
    return marker


def read_source_info(eff_dir: Path) -> dict | None:
    marker = Path(eff_dir) / SOURCE_INFO_NAME
    if not marker.is_file():
        return None
    try:
        data = json.loads(marker.read_text(encoding='utf-8-sig'))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError, TypeError):
        return None


def source_stale_reason(eff_dir: Path, expected_version: str | None = None) -> str:
    """Return '' when the package is current, otherwise a short machine-ish reason.

    Stale means: no usable marker (pre-versioning export) or the exporting
    AnimeStudio is older than ``MIN_SOURCE_VERSION``
    (``MIN_CHARACTER_SOURCE_ANIMESTUDIO_VERSION``). Newer versions are
    accepted as-is (never downgrade).
    """
    eff_dir = Path(eff_dir)
    if not (eff_dir / 'mod.ini').is_file():
        return 'missing'
    info = read_source_info(eff_dir)
    if not info:
        return 'no-version-marker'
    have = version_tuple(str(info.get('animestudio_version') or ''))
    want = version_tuple(expected_version or MIN_SOURCE_VERSION)
    if not have:
        return 'unparseable-version'
    n = max(len(have), len(want))
    if have + (0,) * (n - len(have)) < want + (0,) * (n - len(want)):
        return f'outdated-v{info.get("animestudio_version")}'
    return ''


def scan_source_tree(src_root: Path, expected_version: str | None = None) -> dict:
    """Scan ``inputs/eff-character-sources`` and summarize version freshness."""
    src_root = Path(src_root)
    packages = []
    stale = 0
    current = 0
    if src_root.is_dir():
        for eff_dir in sorted(src_root.glob('*.eff')):
            if not eff_dir.is_dir():
                continue
            reason = source_stale_reason(eff_dir, expected_version)
            info = read_source_info(eff_dir) or {}
            packages.append({
                'name': eff_dir.name,
                'path': str(eff_dir),
                'version': str(info.get('animestudio_version') or ''),
                'generated_at': str(info.get('generated_at') or ''),
                'stale': bool(reason),
                'reason': reason,
            })
            if reason:
                stale += 1
            else:
                current += 1
    return {
        'root': str(src_root),
        'expected_version': expected_version or MIN_SOURCE_VERSION,
        'total': len(packages),
        'current': current,
        'stale': stale,
        'packages': packages,
    }

_version_tuple = version_tuple
