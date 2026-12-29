"""Export manifest and converter milestone registry for converted mod packages.

Every conversion output gets a ``.eff-studio-export.json`` marker in the
package root recording which toolchain versions, converter revision, source
provenance, and options produced it.

Two independent upgrade signals exist:

1. ``EXPORT_FORMAT_VERSION``: breaking format incompatibility (critical rebuild).
2. ``CONVERTER_MILESTONES``: curated major converter quality/fix milestones
   (recommended upgrade). Only versions with meaningful conversion improvements
   add a milestone so patch releases unrelated to conversion never spam users.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import time
from typing import Any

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


@dataclass(frozen=True)
class ConverterMilestone:
    """One notable converter improvement worth recommending a reconversion for."""

    rev: int
    min_version: str
    title_key: str
    summary_zh: str
    summary_en: str
    tags: tuple[str, ...] = ()
    # When non-empty and the manifest recorded explicit ``features``, this
    # milestone only applies if at least one feature overlaps.
    feature_filter: tuple[str, ...] = ()


CONVERTER_MILESTONES: tuple[ConverterMilestone, ...] = (
    ConverterMilestone(
        rev=1,
        min_version='1.8.0',
        title_key='library.converterMilestone.v1_8_0',
        summary_zh='新增服装高光策略（减轻异常虹彩反光）与跨 INI 换装按键修复',
        summary_en='Clothing highlight policy (reduces abnormal iridescence) & cross-INI switch keybind fixes',
        tags=('materials', 'switches'),
    ),
    ConverterMilestone(
        rev=2,
        min_version='1.8.1',
        title_key='library.converterMilestone.v1_8_1',
        summary_zh='修复跨 IB 材质错配导致的局部透明裁剪，优化多 LOD 匹配与贴图校对',
        summary_en='Cross-IB material assignment fixes (prevents alpha cutouts), improved LOD matching & texture parity',
        tags=('cross_ib', 'lod', 'textures'),
    ),
    ConverterMilestone(
        rev=3,
        min_version='1.8.2',
        title_key='library.converterMilestone.v1_8_2',
        summary_zh='物理继承动骨自动去重、分包无条件虚拟漫反射修复与损坏绘制保护',
        summary_en='Physics-inherit moving bone deduplication, modular virtual diffuse fixes & broken-draw protection',
        tags=('physics', 'modular'),
    ),
)

CURRENT_CONVERTER_REV = CONVERTER_MILESTONES[-1].rev if CONVERTER_MILESTONES else 0


def _compare_versions(a: str, b: str) -> int:
    va, vb = version_tuple(a), version_tuple(b)
    n = max(len(va), len(vb))
    pa = va + (0,) * (n - len(va))
    pb = vb + (0,) * (n - len(vb))
    if pa < pb:
        return -1
    if pa > pb:
        return 1
    return 0


def effective_converter_rev(manifest: dict[str, Any] | None) -> int:
    """Infer the converter milestone revision of an export manifest.

    Uses the explicit ``converter_rev`` field when present, otherwise derives
    it from ``studio_version`` so legacy exports created before ``converter_rev``
    existed are still evaluated accurately.
    """
    if not isinstance(manifest, dict):
        return 0
    raw_rev = manifest.get('converter_rev')
    if isinstance(raw_rev, int) and not isinstance(raw_rev, bool) and raw_rev > 0:
        return raw_rev
    studio_ver = str(manifest.get('studio_version') or '').strip()
    if not studio_ver:
        return 0
    inferred = 0
    for milestone in CONVERTER_MILESTONES:
        if _compare_versions(studio_ver, milestone.min_version) >= 0:
            inferred = milestone.rev
    return inferred


def missed_converter_milestones(
    manifest: dict[str, Any] | None,
    *,
    dismissed_rev: int = 0,
    lang: str = 'zh-CN',
) -> list[dict[str, Any]]:
    """Return converter milestones newer than ``manifest`` (respecting dismissals)."""
    if not isinstance(manifest, dict):
        return []
    cur_rev = effective_converter_rev(manifest)
    floor_rev = max(cur_rev, int(dismissed_rev or 0))
    if floor_rev >= CURRENT_CONVERTER_REV:
        return []

    raw_features = manifest.get('features')
    feature_set: set[str] | None = None
    if isinstance(raw_features, list) and raw_features:
        feature_set = {str(f).strip().lower() for f in raw_features if str(f).strip()}

    is_en = str(lang or '').lower().startswith('en')
    out: list[dict[str, Any]] = []
    for milestone in CONVERTER_MILESTONES:
        if milestone.rev <= floor_rev:
            continue
        if milestone.feature_filter and feature_set is not None:
            if not any(f.lower() in feature_set for f in milestone.feature_filter):
                continue
        out.append({
            'rev': milestone.rev,
            'minVersion': milestone.min_version,
            'titleKey': milestone.title_key,
            'summary': milestone.summary_en if is_en else milestone.summary_zh,
            'tags': list(milestone.tags),
        })
    return out


def compute_efmi_fingerprint(mod_dir: Path) -> str:
    """Compute a fast, stable structural fingerprint for an EFMI mod folder.

    Hashes sorted relative paths and file sizes of ``.ini``, ``.buf``, ``.ib``,
    and ``.vb`` files so moved or renamed EFMI directories can still be matched
    without reading large texture payloads.
    """
    root = Path(mod_dir)
    if not root.is_dir():
        return ''
    items: list[tuple[str, int]] = []
    exts = {'.ini', '.buf', '.ib', '.vb'}
    try:
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted(
                d for d in dirnames
                if not d.startswith('.') and d.lower() not in ('__pycache__', 'backup', 'backups')
            )
            for fname in sorted(filenames):
                ext = os.path.splitext(fname)[1].lower()
                if ext not in exts:
                    continue
                low_name = fname.lower()
                if low_name.startswith('disabled'):
                    continue
                full = Path(dirpath) / fname
                try:
                    rel = full.relative_to(root).as_posix().lower()
                    size = full.stat().st_size
                except OSError:
                    continue
                items.append((rel, size))
                if len(items) >= 256:
                    break
            if len(items) >= 256:
                break
    except OSError:
        return ''
    if not items:
        return ''
    items.sort()
    h = hashlib.sha256()
    for rel, size in items:
        h.update(f'{rel}:{size}\n'.encode('utf-8'))
    return h.hexdigest()[:16]


def write_export_manifest(
    out_dir: Path,
    *,
    character: str = '',
    source_eff: Path | None = None,
    pipeline: str = 'fast',
    imported_at: str = '',
    source_info: dict[str, Any] | None = None,
    convert_options: dict[str, Any] | None = None,
    features: list[str] | None = None,
    health: dict[str, Any] | None = None,
    converter_rev: int = CURRENT_CONVERTER_REV,
    extra: dict[str, Any] | None = None,
) -> Path:
    out_dir = Path(out_dir)
    source_version = ''
    source_name = ''
    if source_eff:
        source_eff = Path(source_eff)
        source_name = source_eff.name
        info = read_source_info(source_eff) or {}
        source_version = str(info.get('animestudio_version') or '')
    now_str = time.strftime('%Y-%m-%d %H:%M:%S')
    payload: dict[str, Any] = {
        'format': 'EFF_STUDIO_EXPORT/1',
        'export_format_version': EXPORT_FORMAT_VERSION,
        'converter_rev': int(converter_rev),
        'studio_version': APP_VERSION,
        'exported_at': now_str,
        'imported_at': str(imported_at or '').strip() or now_str,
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
    if source_info:
        payload['source'] = dict(source_info)
    if convert_options:
        payload['convert_options'] = dict(convert_options)
    if features:
        payload['features'] = sorted({str(f).strip() for f in features if str(f).strip()})
    if health:
        payload['health'] = dict(health)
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


def mod_export_status(
    mod_dir: Path,
    *,
    dismissed_rev: int = 0,
    lang: str = 'zh-CN',
) -> dict[str, Any]:
    """Assess one exported/installed mod package.

    Returns ``{'state': ..., 'reason': ..., 'severity': ..., 'manifest': ...,
    'converter_rev': ..., 'missed_milestones': ...}``.
    """
    mod_dir = Path(mod_dir)
    return export_status_from_manifest(
        read_export_manifest(mod_dir),
        dismissed_rev=dismissed_rev,
        lang=lang,
    )


def export_status_from_manifest(
    manifest: dict[str, Any] | None,
    *,
    dismissed_rev: int = 0,
    lang: str = 'zh-CN',
) -> dict[str, Any]:
    """Compute export status from an already-parsed manifest without disk I/O."""
    if manifest is None:
        return {
            'state': 'unknown',
            'reason': '',
            'severity': '',
            'manifest': None,
            'converter_rev': 0,
            'missed_milestones': [],
        }
    conv_rev = effective_converter_rev(manifest)
    missed = missed_converter_milestones(manifest, dismissed_rev=dismissed_rev, lang=lang)
    fmt = int(manifest.get('export_format_version') or 0)
    if fmt < EXPORT_FORMAT_VERSION:
        return {
            'state': 'outdated',
            'reason': f'export-format v{fmt} < v{EXPORT_FORMAT_VERSION}',
            'severity': 'critical',
            'manifest': manifest,
            'converter_rev': conv_rev,
            'missed_milestones': missed,
        }
    src_ver = str(manifest.get('source_animestudio_version') or '')
    if src_ver:
        if _compare_versions(src_ver, MIN_SOURCE_VERSION) < 0:
            return {
                'state': 'outdated',
                'reason': (
                    f'source exported by AnimeStudio v{src_ver} '
                    f'(minimum v{MIN_SOURCE_VERSION}); rebuild recommended '
                    'to stay in sync with the current toolchain'
                ),
                'severity': 'info',
                'manifest': manifest,
                'converter_rev': conv_rev,
                'missed_milestones': missed,
            }
    if missed:
        latest = missed[-1]
        return {
            'state': 'upgrade_available',
            'reason': latest['summary'],
            'severity': 'upgrade',
            'manifest': manifest,
            'converter_rev': conv_rev,
            'missed_milestones': missed,
        }
    return {
        'state': 'current',
        'reason': '',
        'severity': '',
        'manifest': manifest,
        'converter_rev': conv_rev,
        'missed_milestones': [],
    }
