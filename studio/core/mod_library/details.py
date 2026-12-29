"""On-demand detailed inspection for EFF, EFMI, and BEM library mods.

Powers the Mod Detail Dialog without adding I/O overhead to bulk library scans.
Uses lightweight stdlib + header-only readers (no numpy/PIL/atlas_repacker
imports) and an mtime-keyed cache so opening the detail modal is near-instant.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import struct
import threading
from typing import Any

from studio.core.effres import EffresError, read_mesh_resource_meta
from studio.core.export_manifest import (
    CURRENT_CONVERTER_REV,
    compute_efmi_fingerprint,
    export_status_from_manifest,
    read_export_manifest,
)
from studio.core.mod_library.efmi_scan import clean_efmi_folder_name
from studio.core.mod_library.junctions import is_mod_junction, resolve_mod_junction_target
from studio.core.mod_library.meta_store import (
    fallback_fs_timestamp,
    format_timestamp,
    get_mod_meta,
    parse_timestamp,
    resolve_efmi_source,
)
from studio.core.mod_library.switches import load_eff_mod_switches
from studio.i18n import current_language
from studio.version import APP_VERSION

_TEX_BACKUP_DIRS = frozenset({'.studio-tex-backup', '.orig_textures_backup'})
_TEX_OPT_META_FILE = '.studio-tex-opt.json'
_AUTO_LOD_META_FILE = '.auto-lod.json'
_AUTO_LOD_BACKUP_INI = '.auto-lod-backup.ini'
_LOD_TOKEN_RE = re.compile(r'(?<![a-z0-9])lod([0-9]+)(?![a-z0-9])', re.IGNORECASE)
_UNCOMPRESSED_DXGI = frozenset({28, 29, 87, 88, 91, 93})

_EFF_SCAN_CACHE_LOCK = threading.Lock()
_EFF_SCAN_CACHE: dict[tuple[str, int, int, int], tuple[int, int, dict[str, Any]]] = {}
_EFF_SCAN_CACHE_MAX = 512


def _stat_mtime_ns(path: Path) -> int:
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return 0


def _read_dds_header_fast(path: str, file_size: int) -> tuple[int, int, int, bool] | None:
    """Read (width, height, mips, is_uncompressed) from the 148-byte DDS header."""
    try:
        with open(path, 'rb') as fp:
            hdr = fp.read(148)
    except OSError:
        return None
    if len(hdr) < 128 or hdr[:4] != b'DDS ':
        return None
    h, w, _pitch, _depth, mips = struct.unpack_from('<IIIII', hdr, 12)
    if not w or not h or w > 16384 or h > 16384:
        return None
    pf_flags, fourcc, rgb_bits = struct.unpack_from('<I4sI', hdr, 80)
    is_dx10 = fourcc == b'DX10' and len(hdr) >= 148
    if is_dx10:
        dxgi = struct.unpack_from('<I', hdr, 128)[0]
        is_uncompressed = dxgi in _UNCOMPRESSED_DXGI
    elif fourcc == b'\x00\x00\x00\x00' and (pf_flags & 0x40) and rgb_bits in (24, 32):
        is_uncompressed = True
    else:
        is_uncompressed = False
    return int(w), int(h), max(1, int(mips)), is_uncompressed


def _count_files_and_bytes(target: Path) -> tuple[int, int]:
    if target.is_file():
        try:
            return 1, target.stat().st_size
        except OSError:
            return 1, 0
    if not target.is_dir():
        return 0, 0
    files = 0
    total = 0
    stack = [str(target)]
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for ent in it:
                    try:
                        if ent.is_dir(follow_symlinks=False):
                            stack.append(ent.path)
                        elif ent.is_file(follow_symlinks=False):
                            files += 1
                            total += ent.stat(follow_symlinks=False).st_size
                    except OSError:
                        pass
        except OSError:
            pass
    return files, total


def _scan_eff_package_fast(pkg_dir: Path) -> tuple[int, int, dict[str, Any]]:
    """Single-pass file, DDS header, and EFFRES mesh header scan with mtime cache."""
    dir_mtime = _stat_mtime_ns(pkg_dir)
    ini_mtime = max(
        _stat_mtime_ns(pkg_dir / 'mod.ini'),
        _stat_mtime_ns(pkg_dir / 'mod.ini.off'),
    )
    opt_mtime = max(
        _stat_mtime_ns(pkg_dir / _TEX_OPT_META_FILE),
        _stat_mtime_ns(pkg_dir / _AUTO_LOD_META_FILE),
    )
    cache_key = (str(pkg_dir), dir_mtime, ini_mtime, opt_mtime)
    with _EFF_SCAN_CACHE_LOCK:
        cached = _EFF_SCAN_CACHE.get(cache_key)
        if cached is not None:
            return cached[0], cached[1], dict(cached[2])

    file_count = 0
    total_bytes = 0
    tex_count = 0
    tex_bytes = 0
    count_8k = 0
    count_4k = 0
    mip1_count = 0
    uncompressed_count = 0
    mesh_bytes = 0
    mesh_gpu_bytes = 0
    lod0_tris = 0
    lod_levels: set[int] = {0}
    has_tex_backup = False
    tex_backup_bytes = 0
    has_lod_backup = (pkg_dir / _AUTO_LOD_BACKUP_INI).is_file()
    has_auto_lod = (pkg_dir / _AUTO_LOD_META_FILE).is_file()

    # Stack items: (directory_path, inside_tex_backup)
    stack: list[tuple[str, bool]] = [(str(pkg_dir), False)]
    while stack:
        cur, in_backup = stack.pop()
        try:
            with os.scandir(cur) as it:
                for ent in it:
                    try:
                        if ent.is_dir(follow_symlinks=False):
                            name_lo = ent.name.lower()
                            child_backup = in_backup or (name_lo in _TEX_BACKUP_DIRS)
                            if name_lo in _TEX_BACKUP_DIRS:
                                has_tex_backup = True
                            stack.append((ent.path, child_backup))
                        elif ent.is_file(follow_symlinks=False):
                            sz = ent.stat(follow_symlinks=False).st_size
                            file_count += 1
                            total_bytes += sz
                            if in_backup:
                                tex_backup_bytes += sz
                                continue
                            name_lo = ent.name.lower()
                            if name_lo.endswith('.dds'):
                                info = _read_dds_header_fast(ent.path, sz)
                                if info is not None:
                                    w, h, mips, is_unc = info
                                    tex_count += 1
                                    tex_bytes += sz
                                    longest = max(w, h)
                                    if longest >= 8192:
                                        count_8k += 1
                                    elif longest >= 4096:
                                        count_4k += 1
                                    if mips <= 1 and longest >= 32:
                                        mip1_count += 1
                                    if is_unc:
                                        uncompressed_count += 1
                            elif name_lo.endswith('.effres') or name_lo.endswith('.effmesh'):
                                mesh_bytes += sz
                                m_lod = _LOD_TOKEN_RE.search(name_lo)
                                lod_idx = int(m_lod.group(1)) if m_lod else 0
                                if 0 <= lod_idx <= 4:
                                    lod_levels.add(lod_idx)
                                try:
                                    meta = read_mesh_resource_meta(Path(ent.path))
                                    if lod_idx == 0:
                                        lod0_tris += int(meta.index_count or 0) // 3
                                    mesh_gpu_bytes += (
                                        int(meta.vertex_count or 0) * 64
                                        + int(meta.index_count or 0) * 4
                                    )
                                except (EffresError, OSError):
                                    pass
                    except OSError:
                        pass
        except OSError:
            pass

    optimized_mode: str | None = None
    opt_meta_path = pkg_dir / _TEX_OPT_META_FILE
    if opt_meta_path.is_file():
        try:
            opt_doc = json.loads(opt_meta_path.read_text(encoding='utf-8'))
            if isinstance(opt_doc, dict) and opt_doc.get('mode'):
                optimized_mode = str(opt_doc['mode'])
        except (OSError, ValueError, TypeError):
            pass

    tex_mb = round(tex_bytes / 1048576, 1)
    mesh_mb = round(mesh_bytes / 1048576, 1)
    mesh_gpu_mb = round(mesh_gpu_bytes / 1048576, 1)
    sorted_lods = sorted(lod_levels)
    resources: dict[str, Any] = {
        'textureCount': tex_count,
        'textureMb': tex_mb,
        'meshMb': mesh_mb,
        'meshGpuMb': mesh_gpu_mb,
        'vramMb': round(tex_mb + mesh_gpu_mb, 1),
        'lod0Triangles': lod0_tris,
        'lodLevels': sorted_lods,
        'hasRealLods': any(lvl > 0 for lvl in sorted_lods),
        'hasAutoLod': has_auto_lod,
        'hasLodBackup': has_lod_backup,
        'estimatedRenderers': 0,
        'count8k': count_8k,
        'count4k': count_4k,
        'mip1Count': mip1_count,
        'uncompressedCount': uncompressed_count,
        'optimizedMode': optimized_mode,
        'hasTextureBackup': has_tex_backup,
        'textureBackupMb': round(tex_backup_bytes / 1048576, 1),
    }

    with _EFF_SCAN_CACHE_LOCK:
        if len(_EFF_SCAN_CACHE) >= _EFF_SCAN_CACHE_MAX:
            _EFF_SCAN_CACHE.clear()
        _EFF_SCAN_CACHE[cache_key] = (file_count, total_bytes, resources)

    return file_count, total_bytes, dict(resources)


def _find_converted_eff_for_efmi(
    ctx: Any,
    efmi_path: Path,
    fingerprint: str,
) -> list[dict[str, Any]]:
    """Reverse-lookup EFF packages converted from ``efmi_path``."""
    try:
        from studio.core.mod_library.service import resolve_plugin_dir
        plugin = resolve_plugin_dir(ctx, None)
    except Exception:
        return []
    efmi_norm = str(efmi_path.resolve()).casefold()
    clean_name = clean_efmi_folder_name(efmi_path.name).casefold()
    matches: list[dict[str, Any]] = []
    for sub, in_mods in ((plugin / 'mods', True), (plugin / 'mod_library', False), (plugin / 'disabled_mods', False)):
        if not sub.is_dir():
            continue
        try:
            with os.scandir(sub) as it:
                children = [Path(e.path) for e in it if e.is_dir(follow_symlinks=True) and not e.name.startswith('.')]
        except OSError:
            continue
        for child in children:
            mf = read_export_manifest(child)
            if not isinstance(mf, dict):
                continue
            src = mf.get('source') if isinstance(mf.get('source'), dict) else {}
            src_path = str(src.get('efmi_path') or '').strip()
            src_fp = str(src.get('efmi_fingerprint') or '').strip()
            src_name = clean_efmi_folder_name(str(src.get('efmi_name') or '')).casefold()
            matched = False
            if src_path and src_path.casefold() == efmi_norm:
                matched = True
            elif fingerprint and src_fp and src_fp == fingerprint:
                matched = True
            elif clean_name and src_name and src_name == clean_name:
                matched = True
            if matched:
                active = in_mods and (child / 'mod.ini').is_file()
                matches.append({
                    'folder': child.name,
                    'path': str(child.resolve()),
                    'inMods': in_mods,
                    'active': active,
                    'studioVersion': str(mf.get('studio_version') or ''),
                    'exportedAt': str(mf.get('exported_at') or ''),
                })
    return matches


def inspect_mod_details(
    ctx: Any,
    *,
    ecosystem: str,
    mod_path: Path,
    mod_id: str = '',
    in_mods: bool = True,
    plugin_dir: Path | None = None,
) -> dict[str, Any]:
    """Build the complete detail payload for the Mod Detail Dialog."""
    eco = str(ecosystem or 'eff').strip().lower()
    raw_path = Path(mod_path)
    is_junc = eco == 'eff' and is_mod_junction(raw_path)
    junc_target = resolve_mod_junction_target(raw_path) if is_junc else None
    resolved = (junc_target or raw_path).resolve()
    exists = resolved.exists()
    lang = current_language()

    meta = get_mod_meta(ctx.data_root, eco, str(resolved), mod_id=mod_id)
    eff_resources: dict[str, Any] | None = None
    if eco == 'eff' and exists and resolved.is_dir():
        file_count, total_bytes, eff_resources = _scan_eff_package_fast(resolved)
    elif exists:
        file_count, total_bytes = _count_files_and_bytes(resolved)
    else:
        file_count, total_bytes = (0, 0)

    try:
        mtime = float(resolved.stat().st_mtime) if exists else 0.0
    except OSError:
        mtime = 0.0

    manifest = read_export_manifest(resolved) if (eco == 'eff' and resolved.is_dir()) else None
    imp_ts = (
        float(meta.get('imported_at') or 0.0)
        or parse_timestamp((manifest or {}).get('imported_at'))
        or parse_timestamp((manifest or {}).get('exported_at'))
        or (fallback_fs_timestamp(resolved) if exists else 0.0)
    )

    gb_url = str(meta.get('gb_url') or '').strip()
    gb_mod_id = int(meta.get('gb_mod_id') or 0)
    gb_file_id = int(meta.get('gb_file_id') or 0)
    if isinstance(manifest, dict) and isinstance(manifest.get('source'), dict):
        src_blk = manifest['source']
        if not gb_mod_id:
            gb_mod_id = int(src_blk.get('gb_mod_id') or 0)
        if not gb_file_id:
            gb_file_id = int(src_blk.get('gb_file_id') or 0)
        if not gb_url and src_blk.get('gb_url'):
            gb_url = str(src_blk['gb_url']).strip()
    if gb_mod_id and not gb_url:
        gb_url = f'https://gamebanana.com/mods/{gb_mod_id}'

    origin = str(
        meta.get('origin')
        or ('converted' if manifest is not None else 'local')
    )

    result: dict[str, Any] = {
        'ecosystem': eco,
        'id': mod_id or resolved.name,
        'path': str(resolved),
        'exists': exists,
        'fileCount': file_count,
        'diskMb': round(total_bytes / (1024 * 1024), 2),
        'importedAt': imp_ts,
        'importedAtIso': format_timestamp(imp_ts),
        'modifiedAt': mtime,
        'modifiedAtIso': format_timestamp(mtime),
        'origin': origin,
        'note': str(meta.get('note') or ''),
        'tags': list(meta.get('tags') or []),
        'gbUrl': gb_url,
        'gbModId': gb_mod_id,
        'gbFileId': gb_file_id,
        'currentStudioVersion': APP_VERSION,
        'currentConverterRev': CURRENT_CONVERTER_REV,
    }

    if eco == 'eff':
        parent_name = raw_path.parent.name.lower()
        location = 'mods' if in_mods else ('disabled_mods' if parent_name == 'disabled_mods' else 'mod_library')
        dismissed_rev = int(meta.get('dismissed_converter_rev') or 0)
        xp = export_status_from_manifest(manifest, dismissed_rev=dismissed_rev, lang=lang)
        efmi_mods_dir = None
        try:
            from studio.ecosystems.efmi.runtime import resolve_efmi_mods_dir
            efmi_mods_dir = resolve_efmi_mods_dir(ctx)
        except Exception:
            efmi_mods_dir = None

        source_info = (
            resolve_efmi_source(
                ctx.data_root,
                manifest=manifest,
                meta=meta,
                efmi_mods_dir=efmi_mods_dir,
                scan_efmi_library_fallback=True,
            )
            if manifest is not None
            else None
        )

        switches_rows: list[dict[str, Any]] = []
        if resolved.is_dir():
            try:
                sw_data = load_eff_mod_switches(resolved)
                switches_rows = list(sw_data.get('switches') or [])
            except Exception:
                switches_rows = []

        linked_tex = None
        if plugin_dir is not None:
            try:
                from studio.textures.packages import model_links
                link = model_links(plugin_dir).get((mod_id or resolved.name).casefold())
                if link:
                    linked_tex = {
                        'id': link.get('textureId') or '',
                        'enabled': bool(link.get('textureEnabled')),
                    }
            except Exception:
                linked_tex = None

        result.update({
            'location': location,
            'isJunction': is_junc,
            'junctionTarget': str(junc_target) if junc_target else '',
            'isStudioExport': manifest is not None,
            'manifest': manifest,
            'exportStatus': {
                'state': xp.get('state') or 'unknown',
                'severity': xp.get('severity') or '',
                'reason': xp.get('reason') or '',
                'converterRev': int(xp.get('converter_rev') or 0),
                'dismissedRev': dismissed_rev,
                'missedMilestones': xp.get('missed_milestones') or [],
            },
            'source': source_info,
            'resources': eff_resources,
            'switches': switches_rows,
            'linkedTexture': linked_tex,
        })

    elif eco == 'efmi':
        fp = compute_efmi_fingerprint(resolved) if resolved.is_dir() else ''
        has_supp = (resolved / 'efmi2eff.json').is_file() if resolved.is_dir() else False
        ini_files: list[str] = []
        if resolved.is_dir():
            try:
                ini_files = sorted(
                    p.relative_to(resolved).as_posix()
                    for p in resolved.rglob('*.ini')
                    if not p.name.lower().startswith('disabled')
                )[:12]
            except OSError:
                ini_files = []
        result.update({
            'fingerprint': fp,
            'hasProfileSupplement': has_supp,
            'iniFiles': ini_files,
            'convertedPackages': _find_converted_eff_for_efmi(ctx, resolved, fp) if resolved.is_dir() else [],
        })

    elif eco == 'bem':
        bem_info: dict[str, Any] = {}
        if resolved.is_file():
            try:
                from studio.ecosystems.bem.reader import read_bem_summary
                summary = read_bem_summary(resolved, include_preview_bytes=False)
                bem_info = {
                    'packageId': summary.get('package_id') or '',
                    'formatVersion': summary.get('format_version') or '',
                    'author': summary.get('author') or '',
                    'version': summary.get('version') or '',
                    'characterId': summary.get('character_id') or '',
                    'capabilities': list(summary.get('capabilities') or []),
                    'appearances': list(summary.get('appearances') or []),
                    'optionGroups': list(summary.get('option_groups') or []),
                    'parameterCount': int(summary.get('parameter_count') or 0),
                    'driverCount': int(summary.get('driver_count') or 0),
                    'drivers': list(summary.get('drivers') or []),
                }
            except Exception as exc:  # noqa: BLE001
                bem_info = {'error': str(exc)[:200]}
        result['bem'] = bem_info

    return result
