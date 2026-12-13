"""Export manifest for converted mod packages.

Every conversion output gets a ``.eff-studio-export.json`` marker in the
package root recording which toolchain versions produced it. When a key
upstream component changes in a way that invalidates older exports (EFF
exporter format, source data model, ...), the library scan can flag those
packages and tell the user to rebuild instead of silently running outdated
mods.

Bump ``EXPORT_FORMAT_VERSION`` when the exporter output changes in a way that
older packages cannot benefit from or are incompatible with (bone_sources
layout, mesh encoding, texture pipeline, ...).
"""
from __future__ import annotations

import json
from pathlib import Path
import time

from studio.core.source_versions import MIN_SOURCE_VERSION, read_source_info, version_tuple
from studio.deps.constants import (
    ANIMESTUDIO_VERSION,
    BLENDER_VERSION,
    EFF_ADDON_REVISION,
    EFF_ADDON_VERSION,
)
from studio.version import APP_VERSION

EXPORT_MANIFEST_NAME = '.eff-studio-export.json'
EXPORT_FORMAT_VERSION = 1
#: Written as soon as the exporter has emptied the output directory and
#: removed once the export manifest below is in place.  A directory that holds
#: it is an export that stopped part-way, so the next run may replace it.
EXPORT_PARTIAL_NAME = '.eff-studio-export.partial'


def write_export_manifest(out_dir: Path, *, character: str = '', source_eff: Path | None = None,
                          pipeline: str = 'fast', extra: dict | None = None) -> Path:
    out_dir = Path(out_dir)
    source_version = ''
    source_name = ''
    if source_eff:
        source_eff = Path(source_eff)
        source_name = source_eff.name
        info = read_source_info(source_eff) or {}
        source_version = str(info.get('animestudio_version') or '')
    payload = {
        'format': 'EFF_STUDIO_EXPORT/1',
        'export_format_version': EXPORT_FORMAT_VERSION,
        'studio_version': APP_VERSION,
        'exported_at': time.strftime('%Y-%m-%d %H:%M:%S'),
        'character': character,
        'pipeline': pipeline,
        'source_package': source_name,
        'source_animestudio_version': source_version,
        'toolchain': {
            'animestudio': ANIMESTUDIO_VERSION,
            'eff_blender': EFF_ADDON_VERSION,
            'eff_blender_revision': EFF_ADDON_REVISION[:12],
            'blender': BLENDER_VERSION,
        },
    }
    if extra:
        payload.update(extra)
    marker = out_dir / EXPORT_MANIFEST_NAME
    marker.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
    clear_export_partial(out_dir)
    return marker


def write_export_partial(out_dir: Path) -> Path:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    marker = out_dir / EXPORT_PARTIAL_NAME
    payload = {
        'format': 'EFF_STUDIO_EXPORT_PARTIAL/1',
        'started_at': time.strftime('%Y-%m-%d %H:%M:%S'),
    }
    marker.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
    return marker


def clear_export_partial(out_dir: Path) -> None:
    """Drop the partial marker; it may already be gone or be undeletable."""
    try:
        (Path(out_dir) / EXPORT_PARTIAL_NAME).unlink(missing_ok=True)
    except OSError as exc:
        print('[export] WARNING failed to remove the partial export marker:', exc, flush=True)


def read_export_manifest(mod_dir: Path) -> dict | None:
    marker = Path(mod_dir) / EXPORT_MANIFEST_NAME
    if not marker.is_file():
        return None
    try:
        data = json.loads(marker.read_text(encoding='utf-8-sig'))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError, TypeError):
        return None


def mod_export_status(mod_dir: Path) -> dict:
    """Assess one exported/installed mod package.

    Returns ``{'state': ..., 'reason': ..., 'severity': ...}`` where state is
    one of ``current`` / ``outdated`` / ``legacy`` / ``unknown`` (unknown =
    not one of our exports, e.g. a hand-made or third-party mod).
    severity: '' (fine), 'info' (rebuild recommended), 'critical' (rebuild needed).
    """
    mod_dir = Path(mod_dir)
    manifest = read_export_manifest(mod_dir)
    if manifest is None:
        return {'state': 'unknown', 'reason': '', 'severity': '', 'manifest': None}
    fmt = int(manifest.get('export_format_version') or 0)
    if fmt < EXPORT_FORMAT_VERSION:
        return {
            'state': 'outdated',
            'reason': f'export-format v{fmt} < v{EXPORT_FORMAT_VERSION}',
            'severity': 'critical',
            'manifest': manifest,
        }
    src_ver = str(manifest.get('source_animestudio_version') or '')
    if src_ver:
        have, want = version_tuple(src_ver), version_tuple(MIN_SOURCE_VERSION)
        n = max(len(have), len(want))
        if have + (0,) * (n - len(have)) < want + (0,) * (n - len(want)):
            return {
                'state': 'outdated',
                'reason': f'source exported by AnimeStudio v{src_ver} (minimum v{MIN_SOURCE_VERSION}); rebuild recommended to stay in sync with the current toolchain',
                'severity': 'info',
                'manifest': manifest,
            }
    return {'state': 'current', 'reason': '', 'severity': '', 'manifest': manifest}
