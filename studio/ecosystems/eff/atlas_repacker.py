"""EFF Format 3 Mod Health Inspector & UV Atlas Repacker.

Planning and writing share layout, graph and byte-cost decisions. Only immutable
source textures are sampled; the live package changes after all staged checks.

CRITICAL INVARIANTS (verified against EFF Format 3 & texconv):
- texconv PNG y=0 maps directly to EFFMESH uv0.y=0.0 (NO 1-v flip!).
- EFFMESH uvs[0] is a flat float list of length 2*vertex_count.
- Never rotate UV islands (preserves tangent-space normal maps & hair anisotropy).
- Always remap all textures & all meshes (including LOD0..3) sharing a UV group
  atomically using the exact same island displacement mapping.
- Never reinterpret a wrap, an unknown sampler or a second use as empty space.
"""
from __future__ import annotations

import base64
import concurrent.futures
import hashlib
import json
import os
import re
import shutil
import stat
import struct
import tempfile
import time
from collections import defaultdict
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

import numpy as np
from PIL import Image, ImageDraw

from studio import platform_compat as pc
from studio.core.effmesh_io import unwrap_effmesh_bytes
from studio.core.effres import EffresError, read_mesh_resource_meta
from studio.core.texture_optimizer import (
    _encoded_srgb,
    _mip_bytes,
    _resize_target,
    _target_codec,
    _texconv_format,
    normalize_mip_policy,
    normalize_tier,
    TIER_MAX_DIM,
    plan_direct_textures,
    find_texconv,
    resolve_mip_plan,
    source_template_streaming,
    apply_direct_textures,
    parse_ini_texture_linear_map,
    read_dds_info,
    texconv_png_decode_format,
)
from studio.ecosystems.eff.exact_texture_opt import package_exact_textures
from studio.ecosystems.eff.texture_symmetry import _InvalidDDS, _parse as _parse_dds_layout
from studio.ecosystems.eff.texture_graph import analyze_graph
from studio.ecosystems.eff.texture_transaction import (
    TextureTransaction, clear_transaction_backup, revert_transaction, TEX_BACKUP_DIR, TEX_OPT_META_FILE,
)
from studio.ecosystems.eff.atlas_bindings import bind_bins, build_split_check_index, can_split_materials
from studio.ecosystems.eff.atlas_pixels import (
    AtlasSampleError, move_blocks, overlay_raw, verify_pixels, validate_block_layout,
)
from studio.ecosystems.eff.package_budget import package_budget
from studio.ecosystems.eff.lod_generator import (
    _encode_effmesh_v7,
    _export_typed_meshes_chunked,
    _kv,
    _load_assets_dll,
    _load_eff_authoring_runtime,
    _package_ini_path,
    _read_format3_mesh_snapshot,
    _run_native_pack_job,
    resolve_official_source_for_package,
    validate_package_manifest,
)
from studio.paths import data_root as default_data_root
from studio.paths import Work
from studio.paths import resource_root as default_resource_root
from studio.pipeline.blender.export.writer_fastpaths import native_mesh_builder
from studio.pipeline.efmi.vanilla_base import _Section, _read_ini, _write_ini

_RASTER_GRID = 512
_UV_ANALYSIS_CACHE_VERSION = 4
_CAPS = {tier: limit for tier, limit in TIER_MAX_DIM.items() if limit}


def _read_tex_opt_meta(root: Path) -> dict[str, Any] | None:
    p = root / TEX_OPT_META_FILE
    if not p.is_file():
        return None
    try:
        data = json.loads(p.read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def _dir_size_bytes(path: Path) -> int:
    if not path.is_dir():
        return 0
    total = 0
    for item in path.rglob('*'):
        if item.is_file():
            try:
                total += item.stat().st_size
            except OSError:
                pass
    return total


def _stat_token(path: Path) -> dict[str, int]:
    try:
        st = path.stat()
        return {'mtimeNs': int(st.st_mtime_ns), 'size': int(st.st_size)}
    except OSError:
        return {'mtimeNs': 0, 'size': 0}


def _uv_analysis_cache_path(root: Path, data_root: Path | None) -> Path:
    base = Path(data_root).resolve() if data_root else default_data_root()
    key = hashlib.sha256(str(root).encode('utf-8', 'replace')).hexdigest()[:24]
    return base / Work.UV_ANALYSIS / f'{key}.json'


def _uv_group_cache_key(grp: dict[str, Any]) -> str:
    payload = {
        'texturePaths': sorted(str(p).replace('\\', '/').lower() for p in grp.get('texturePaths') or []),
        'meshRels': sorted(str(p).replace('\\', '/').lower() for p in grp.get('meshRels') or []),
        'width': int(grp.get('width') or 0),
        'height': int(grp.get('height') or 0),
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()


def _uv_group_signature(root: Path, ini_path: Path, grp: dict[str, Any]) -> dict[str, Any]:
    textures: dict[str, dict[str, int]] = {}
    for rel in sorted(str(p).replace('\\', '/') for p in grp.get('texturePaths') or []):
        textures[rel.lower()] = _stat_token(root / rel)

    meshes: dict[str, dict[str, int]] = {}
    for rel in sorted(str(p).replace('\\', '/') for p in grp.get('meshRels') or []):
        meshes[rel.lower()] = _stat_token(root / rel)

    return {
        'ini': _stat_token(ini_path),
        'state': _stat_token(root / 'state.ini'),
        'textures': textures,
        'meshes': meshes,
    }


def _read_uv_analysis_cache(path: Path) -> dict[str, Any]:
    try:
        doc = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError):
        return {'version': _UV_ANALYSIS_CACHE_VERSION, 'groups': {}}
    if not isinstance(doc, dict) or doc.get('version') != _UV_ANALYSIS_CACHE_VERSION:
        return {'version': _UV_ANALYSIS_CACHE_VERSION, 'groups': {}}
    if not isinstance(doc.get('groups'), dict):
        doc['groups'] = {}
    return doc


def _write_uv_analysis_cache(path: Path, doc: dict[str, Any]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f'.{path.name}.{os.getpid()}.tmp')
        tmp.write_text(json.dumps(doc, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
        os.replace(tmp, path)
    except OSError:
        try:
            tmp.unlink(missing_ok=True)
        except (OSError, UnboundLocalError):
            pass


def _parse_replace_lod_count(rsec: _Section) -> int:
    levels = {0}
    for line in rsec.lines:
        if '=' not in line:
            continue
        k = line.split('=', 1)[0].strip()
        if k.startswith('lod.') and k.endswith('.asset'):
            parts = k.split('.')
            if len(parts) == 3 and parts[1].isdigit():
                levels.add(int(parts[1]))
    return len(levels)


def _inside(
    root: Path,
    rel: str,
    *,
    _root_resolved_ok: bool | None = None,
    _cache: dict[str, bool] | None = None,
) -> bool:
    if not rel or ':' in rel or any(p in ('', '.', '..') for p in rel.split('/')):
        return False
    if _cache is not None and rel in _cache:
        return _cache[rel]
    if _root_resolved_ok is None:
        _root_resolved_ok = root.resolve() == root
    if not _root_resolved_ok:
        target = root / rel
        ok = target.resolve() == target
        if _cache is not None:
            _cache[rel] = ok
        return ok
    cur = root
    has_link = False
    reparse_flag = getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0)
    for part in rel.split('/'):
        cur = cur / part
        try:
            st = cur.lstat()
        except OSError:
            break
        if stat.S_ISLNK(st.st_mode) or (
            reparse_flag and (getattr(st, 'st_file_attributes', 0) & reparse_flag)
        ):
            has_link = True
            break
    if not has_link:
        ok = True
    else:
        target = root / rel
        ok = target.resolve() == target
    if _cache is not None:
        _cache[rel] = ok
    return ok


def _discover_texture_groups(
    root: Path,
    sections: list[_Section],
    *,
    detailed: bool = False,
    exact_rows: list[dict] | None = None,
    allow_split: bool = True,
    graph: dict[str, Any] | None = None,
    dds_inventory: dict[str, dict[str, Any] | None] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]], dict[str, Any]]:
    """Build texture inventory, Replace/Part/Mesh graph, and shared-UV groups."""
    sec_by_name = {s.name: s for s in sections}

    if graph is None:
        graph = analyze_graph(root, sections, detailed=detailed, exact_rows=exact_rows)
    root_resolved_ok = root.resolve() == root
    inside_cache: dict[str, bool] = {}
    tex_by_id: dict[str, dict[str, Any]] = {}
    for sec in sections:
        if not sec.name.startswith('Texture'):
            continue
        dds_rel = _kv(sec, 'dds').replace('\\', '/')
        if not dds_rel:
            continue
        dds_path = root / dds_rel
        if not _inside(root, dds_rel, _root_resolved_ok=root_resolved_ok, _cache=inside_cache):
            continue
        if dds_inventory is not None:
            if dds_rel in dds_inventory:
                info = dds_inventory[dds_rel]
            elif dds_rel.casefold() in dds_inventory:
                info = dds_inventory[dds_rel.casefold()]
            else:
                info = read_dds_info(dds_path) if dds_path.is_file() else None
        else:
            info = read_dds_info(dds_path) if dds_path.is_file() else None
        if not info:
            continue
        tex_by_id[sec.name] = {
            'id': sec.name,
            'rel': dds_rel,
            'path': dds_path,
            'info': info,
            'linear': _kv(sec, 'linear').lower() == 'true',
            'wrap': _kv(sec, 'wrap') or '0',
            'section': sec,
        }

    part_target: dict[str, tuple[str, str]] = {}
    lod0_parts = 0
    estimated_renderers = 0
    lod_levels: set[int] = {0}
    for sec in sections:
        if not sec.name.startswith('Replace') or _kv(sec, 'handling') == 'skip':
            continue
        parts_csv = _kv(sec, 'parts')
        part_ids = [p.strip() for p in parts_csv.split(',') if p.strip()]
        if not part_ids:
            continue
        tp = _kv(sec, 'target.path')
        ta = _kv(sec, 'target.asset')
        lod_cnt = _parse_replace_lod_count(sec)
        estimated_renderers += len(part_ids) * lod_cnt
        lod_m = re.search(r'(?<![a-z0-9])lod([1-9]\d*)(?![a-z0-9])', ta, re.I)
        if lod_m:
            lod_levels.add(int(lod_m.group(1)))
        else:
            lod0_parts += len(part_ids)
        for pid in part_ids:
            part_target.setdefault(pid, (tp, ta))

    mat_textures: dict[str, list[str]] = {}
    mat_wrap_unsafe: dict[str, bool] = {}
    for sec in sections:
        if not sec.name.startswith('Material'):
            continue
        tids: list[str] = []
        unsafe = False
        for line in sec.lines:
            if '=' not in line:
                continue
            k, v = line.split('=', 1)
            ks = k.strip()
            if ks.startswith(('texture_scale.', 'texture_offset.')):
                unsafe = True
            elif ks.startswith('texture.'):
                tid = v.strip()
                if tid in tex_by_id and tid not in tids:
                    tids.append(tid)
        mat_textures[sec.name] = tids
        mat_wrap_unsafe[sec.name] = unsafe

    mesh_records: dict[str, dict[str, Any]] = {}
    for sec in sections:
        if not sec.name.startswith('Part'):
            continue
        mid = _kv(sec, 'mesh')
        mat_id = _kv(sec, 'material')
        if not mid or mid not in sec_by_name:
            continue
        mesh_rel = _kv(sec_by_name[mid], 'path').replace('\\', '/')
        if not _inside(root, mesh_rel, _root_resolved_ok=root_resolved_ok, _cache=inside_cache) or not (root / mesh_rel).is_file():
            continue
        rec = mesh_records.setdefault(
            mesh_rel,
            {
                'rel': mesh_rel,
                'meshId': mid,
                'partIds': [],
                'materials': set(),
                'textureIds': set(),
                'wrapUnsafe': False,
                'targetPath': '',
                'targetAsset': '',
            },
        )
        rec['partIds'].append(sec.name)
        if sec.name in part_target and not rec['targetAsset']:
            rec['targetPath'], rec['targetAsset'] = part_target[sec.name]
        if mat_id and mat_id in mat_textures:
            rec['materials'].add(mat_id)
            rec['textureIds'].update(mat_textures[mat_id])
            if mat_wrap_unsafe.get(mat_id):
                rec['wrapUnsafe'] = True

    parent: dict[str, str] = {tid: tid for tid in tex_by_id}

    def _find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def _union(a: str, b: str) -> None:
        ra, rb = _find(a), _find(b)
        if ra != rb:
            parent[rb] = ra

    # Shared DDS storage can bind different samplers or UV groups. Do not
    # rewrite that file to a different atlas layout for each logical ID.
    shared_dds = defaultdict(list)
    for tid, info in tex_by_id.items():
        shared_dds[info['rel'].casefold()].append(tid)
    for aliases in shared_dds.values():
        for tid in aliases[1:]:
            _union(aliases[0], tid)

    # Exclude a small map only with content proof. It remains referenced in all bins.
    for rec in mesh_records.values():
        tids = sorted(t for t in rec['textureIds'] if tex_by_id[t]['rel'].casefold() not in graph['constant'])
        rec['layoutIds'] = tids
        for tid in tids[1:]:
            _union(tids[0], tid)

    raw_groups = {}
    for tid in tex_by_id:
        grp = raw_groups.setdefault(_find(tid), {'textureIds': [], 'meshRels': set(), 'reasons': set()})
        grp['textureIds'].append(tid)
        rel = tex_by_id[tid]['rel'].casefold()
        for kind in ('blocked', 'atlasBlocked'):
            if rel in graph[kind]:
                grp['reasons'].add(graph[kind][rel])
    for mesh_rel, rec in mesh_records.items():
        if not rec['layoutIds']:
            continue
        grp = raw_groups[_find(rec['layoutIds'][0])]
        grp['meshRels'].add(mesh_rel)
        if rec['wrapUnsafe']:
            grp['reasons'].add('uv-transform')
        if not rec['targetAsset'] or not rec['targetPath']:
            grp['reasons'].add('missing-mesh')
        if any(not _kv(sec_by_name[p], 'material') for p in rec['partIds']):
            grp['reasons'].add('unresolved-slot')

    split_index = build_split_check_index(root, sections) if allow_split else None
    groups: list[dict[str, Any]] = []
    for grp in sorted(raw_groups.values(), key=lambda g: -sum(tex_by_id[t]['info']['size'] for t in g['textureIds'])):
        tids = sorted(grp['textureIds'])
        seen_rels: set[str] = set()
        tex_items: list[dict[str, Any]] = []
        for tid in tids:
            tinfo = tex_by_id[tid]
            rel_low = tinfo['rel'].lower()
            if rel_low not in seen_rels:
                seen_rels.add(rel_low)
                tex_items.append(tinfo)
        widths = {t['info']['width'] for t in tex_items}
        heights = {t['info']['height'] for t in tex_items}
        uniform_dims = len(widths) == 1 and len(heights) == 1
        has_shared_dds = any(len(shared_dds[tex_by_id[t]['rel'].casefold()]) > 1 for t in tids)
        w = max(widths)
        h = max(heights)
        total_bytes = sum(t['info']['size'] for t in tex_items)
        reasons = grp['reasons']
        if any(not t['info']['eff_supported'] for t in tex_items):
            reasons.add('unsupported-format')
        ratios = set()
        for tex in tex_items:
            sw, sh = tex['info']['width'], tex['info']['height']
            if min(sw, sh) <= 0 or w % sw or h % sh or w // sw != h // sh or (w // sw) & (w // sw - 1):
                reasons.add('mixed-ratio')
            else:
                ratios.add(w // sw)
        if has_shared_dds:
            reasons.add('shared-dds')
        if not grp['meshRels']:
            reasons.add('missing-mesh')

        first_name = Path(tex_items[0]['rel']).stem
        label_m = re.match(r'^(.+?)_t_[0-9a-fA-F]+', first_name)
        label = label_m.group(1) if label_m else first_name
        group_id = 'uvg_' + hashlib.sha256('\0'.join(tids).encode()).hexdigest()[:16]

        groups.append(
            {
                'groupId': group_id,
                'label': label,
                'textureIds': tids,
                'textures': tex_items,
                'texturePaths': [t['rel'] for t in tex_items],
                'textureCount': len(tex_items),
                'width': w,
                'height': h,
                'uniformDims': uniform_dims,
                'totalBytes': total_bytes,
                'totalMb': round(total_bytes / 1048576, 1),
                'meshRels': sorted(grp['meshRels']),
                'meshCount': len(grp['meshRels']),
                'wrapUnsafe': bool(reasons),
                'skipReasons': sorted(reasons),
                'alignment': 4 * max(ratios, default=1),
                'protected': any(rel in graph['protected'] for rel in seen_rels),
                'splittable': allow_split and can_split_materials(root, sections, [mesh_records[rel] for rel in grp['meshRels']], index=split_index),
                'repeat': any(t['wrap'] == '0' for t in tex_items),
            }
        )

    summary = {
        'lod0Parts': lod0_parts,
        'estimatedRenderers': estimated_renderers,
        'hasRealLods': len(lod_levels) > 1,
        'lodLevels': sorted(lod_levels),
        'texById': tex_by_id,
        'graph': graph,
    }
    return groups, mesh_records, summary


def _parse_effmesh_uv0_indices(data: bytes) -> tuple[np.ndarray, np.ndarray, int, int]:
    data = unwrap_effmesh_bytes(data)
    pos = 8

    def require(size: int) -> None:
        if size < 0 or pos + size > len(data):
            raise ValueError('truncated EFF mesh')

    def i32() -> int:
        nonlocal pos
        require(4)
        value, = struct.unpack_from('<i', data, pos)
        pos += 4
        return value

    def skip_string() -> None:
        nonlocal pos
        size = 0
        shift = 0
        while True:
            require(1)
            byte = data[pos]
            pos += 1
            size |= (byte & 0x7F) << shift
            if not byte & 0x80:
                break
            shift += 7
            if shift > 28:
                raise ValueError('invalid EFF string length')
        require(size)
        pos += size

    def float_array_span() -> tuple[int, int]:
        nonlocal pos
        count = i32()
        if count < 0:
            raise ValueError('invalid EFF array length')
        start = pos
        require(count * 4)
        pos += count * 4
        return start, count

    i32()
    skip_string()
    skip_string()
    skip_string()
    vertex_count = i32()
    if vertex_count < 0:
        raise ValueError('invalid vertex count')

    for _ in range(4):
        float_array_span()

    uv0: np.ndarray | None = None
    for uv_index in range(8):
        start, count = float_array_span()
        if uv_index == 0:
            if count % 2:
                raise ValueError('invalid EFF uv0 length')
            uv0 = np.frombuffer(data, dtype='<f4', count=count, offset=start).reshape(-1, 2)
    if uv0 is None:
        raise ValueError('missing EFF uv0')

    index_count = i32()
    if index_count < 0:
        raise ValueError('invalid index count')
    require(index_count * 4)
    indices = np.frombuffer(data, dtype='<u4', count=index_count, offset=pos).reshape(-1, 3)
    return uv0, indices, vertex_count, index_count


def _read_mesh_uv0_indices(path: Path) -> tuple[np.ndarray, np.ndarray]:
    meta = read_mesh_resource_meta(path)
    with path.open('rb') as stream:
        stream.seek(meta.author_offset)
        author_data = stream.read(meta.author_bytes)
    if len(author_data) != meta.author_bytes:
        raise ValueError('truncated EFF mesh author snapshot')
    if meta.author_hash and hashlib.sha256(author_data).hexdigest().upper() != meta.author_hash:
        raise ValueError('format-3 editable Mesh snapshot checksum differs')
    uv0, indices, vertex_count, index_count = _parse_effmesh_uv0_indices(author_data)
    if meta.vertex_count and vertex_count != meta.vertex_count:
        raise ValueError('format-3 editable Mesh vertex count differs from metadata')
    if meta.index_count and index_count != meta.index_count:
        raise ValueError('format-3 editable Mesh index count differs from metadata')
    return uv0, indices


def _extract_uv_clusters_from_meshes(
    root: Path,
    mesh_rels: list[str],
    eiem_format: Any,
    *,
    grid_size: int = _RASTER_GRID,
    use_backup: bool = False,
    read_fallback: Callable[[Path], dict] | None = None,
) -> dict[str, Any]:
    """Extract topological UV charts across meshes and merge only genuinely overlapping charts."""
    chart_masks: list[tuple[int, int, int, int, np.ndarray]] = []
    uv_quant = 100000.0
    total_mesh_tris = 0
    seen_uv_topologies: dict[tuple[Any, ...], str] = {}
    chart_vertices: dict[str, np.ndarray] = {}
    chart_aliases: dict[str, str] = {}
    border = False

    for rel in mesh_rels:
        backup = root / TEX_BACKUP_DIR / rel
        mpath = backup if use_backup and backup.is_file() else (root / rel)
        try:
            uv0, idx_raw = _read_mesh_uv0_indices(mpath)
        except (EffresError, OSError, ValueError, struct.error):
            m = read_fallback(mpath) if read_fallback else _read_format3_mesh_snapshot(eiem_format, mpath)
            uv0 = np.asarray(m['uvs'][0], dtype=np.float32).reshape(-1, 2)
            idx_raw = np.asarray(m['indices'], dtype=np.int64)
        if not len(uv0) or not idx_raw.size or not np.isfinite(uv0).all() or idx_raw.max() >= len(uv0):
            return {'wrapUnsafe': True, 'uvOccupancyPct': None, 'clusters': [], 'meshTris': total_mesh_tris}
        if uv0.min() < 0 or uv0.max() > 1:
            return {'wrapUnsafe': True, 'uvOccupancyPct': None, 'clusters': [], 'meshTris': total_mesh_tris}
        border |= bool(uv0.min() == 0 or uv0.max() == 1)

        idx = np.ascontiguousarray(idx_raw).reshape(-1, 3)
        total_mesh_tris += len(idx)
        if len(idx) == 0:
            continue

        uv_arr = np.ascontiguousarray(uv0)
        idx_arr = np.ascontiguousarray(idx)
        topo_key = (
            uv0.shape,
            idx.shape,
            hashlib.blake2b(memoryview(uv_arr), digest_size=16).digest(),
            hashlib.blake2b(memoryview(idx_arr), digest_size=16).digest(),
        )
        if topo_key in seen_uv_topologies:
            chart_aliases[rel] = seen_uv_topologies[topo_key]
            continue
        seen_uv_topologies[topo_key] = rel
        chart_vertices[rel] = np.full(len(uv0), -1, dtype=np.int32)

        uv_q = np.round(uv0 * uv_quant).astype(np.uint64)
        uv_key = (uv_q[:, 0] << np.uint64(32)) | uv_q[:, 1]
        _, inv = np.unique(uv_key, return_inverse=True)
        inv = inv.reshape(-1)
        n_u = int(inv.max()) + 1
        parent = list(range(n_u))

        def _find(x: int) -> int:
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        tri_u = inv[idx]
        # Bound temporary Python objects even for meshes with millions of faces.
        for start in range(0, len(tri_u), 8192):
            for a, b, c in tri_u[start:start + 8192].tolist():
                ra, rb, rc = _find(a), _find(b), _find(c)
                if rb != ra:
                    parent[rb] = ra
                if rc != ra:
                    parent[rc] = ra

        roots = np.array([_find(i) for i in range(n_u)], dtype=np.int64)
        tri_roots = roots[tri_u[:, 0]]
        uniq_r, tri_cid = np.unique(tri_roots, return_inverse=True)

        uv_clamped = np.clip(uv0, 0.0, 1.0)
        for cid in range(len(uniq_r)):
            t_sel = idx[tri_cid == cid]
            pts = uv_clamped[t_sel]
            c_min = pts.min(axis=(0, 1))
            c_max = pts.max(axis=(0, 1))
            x0 = min(grid_size - 1, max(0, int(np.floor(float(c_min[0]) * grid_size))))
            y0 = min(grid_size - 1, max(0, int(np.floor(float(c_min[1]) * grid_size))))
            x1 = min(grid_size, max(x0 + 1, int(np.ceil(float(c_max[0]) * grid_size)) + 1))
            y1 = min(grid_size, max(y0 + 1, int(np.ceil(float(c_max[1]) * grid_size)) + 1))
            bw = max(1, x1 - x0)
            bh = max(1, y1 - y0)
            im = Image.new('L', (bw, bh), 0)
            dr = ImageDraw.Draw(im)
            t_pts = (pts * grid_size).reshape(-1, 6)
            t_pts[:, 0::2] -= x0
            t_pts[:, 1::2] -= y0
            for start in range(0, len(t_pts), 8192):
                for triangle in t_pts[start:start + 8192].tolist():
                    dr.polygon(triangle, fill=255)
            arr = np.asarray(im) > 0
            if arr.any():
                chart_vertices[rel][t_sel] = len(chart_masks)
                chart_masks.append((x0, y0, x1, y1, arr))

    if not chart_masks:
        return {
            'wrapUnsafe': False,
            'uvOccupancyPct': 0.0,
            'clusters': [],
            'meshTris': total_mesh_tris,
        }

    owner = np.full((grid_size, grid_size), -1, dtype=np.int32)
    parent_c = list(range(len(chart_masks)))

    def _find_c(x: int) -> int:
        while parent_c[x] != x:
            parent_c[x] = parent_c[parent_c[x]]
            x = parent_c[x]
        return x

    for i, (x0, y0, x1, y1, arr) in enumerate(chart_masks):
        sub = owner[y0:y1, x0:x1]
        hit = sub[arr]
        existing = np.unique(hit[hit >= 0])
        ri = _find_c(i)
        for e in existing:
            re_id = _find_c(int(e))
            if re_id != ri:
                parent_c[re_id] = ri
        sub[arr] = ri

    occupancy_pct = round(float((owner >= 0).mean()) * 100.0, 2)

    clusters_map: dict[int, list[Any]] = {}
    for i, (x0, y0, x1, y1, arr) in enumerate(chart_masks):
        r = _find_c(i)
        if r not in clusters_map:
            clusters_map[r] = [x0, y0, x1, y1, [(x0, y0, x1, y1, arr)]]
        else:
            entry = clusters_map[r]
            entry[0] = min(entry[0], x0)
            entry[1] = min(entry[1], y0)
            entry[2] = max(entry[2], x1)
            entry[3] = max(entry[3], y1)
            entry[4].append((x0, y0, x1, y1, arr))

    # Preserve exact ownership rather than assigning missing vertices to a nearby island.
    ids = {r: i for i, r in enumerate(clusters_map)}
    chart_to_group = np.array([ids[_find_c(i)] for i in range(len(chart_masks))], dtype=np.int32)
    owners = {rel: np.where(verts < 0, -1, chart_to_group[verts]) for rel, verts in chart_vertices.items()}
    for alias, source in chart_aliases.items():
        owners[alias] = owners[source]
    mesh_sets = [set() for _ in ids]
    for rel, verts in owners.items():
        for cid in np.unique(verts):
            if cid >= 0:
                mesh_sets[cid].add(rel)
    clusters: list[dict[str, Any]] = []
    for cid, (cx0, cy0, cx1, cy1, parts) in enumerate(clusters_map.values()):
        mask = np.zeros((cy1 - cy0, cx1 - cx0), dtype=bool)
        for x0, y0, x1, y1, arr in parts:
            mask[y0 - cy0 : y1 - cy0, x0 - cx0 : x1 - cx0] |= arr
        clusters.append(
            {
                'id': cid,
                'meshes': mesh_sets[cid],
                'gx0': cx0,
                'gy0': cy0,
                'gx1': cx1,
                'gy1': cy1,
                'u0': cx0 / float(grid_size),
                'v0': cy0 / float(grid_size),
                'u1': cx1 / float(grid_size),
                'v1': cy1 / float(grid_size),
                'mask': mask,
            }
        )

    return {
        'wrapUnsafe': False,
        'uvOccupancyPct': occupancy_pct,
        'border': border,
        'owners': owners,
        'clusters': clusters,
        'meshTris': total_mesh_tris,
    }


@lru_cache(maxsize=2048)
def _axis_weights_f32(in_sz: int, out_sz: int) -> np.ndarray:
    scale = in_sz / float(out_sz)
    support = scale if scale > 1.0 else 1.0
    fscale = 1.0 / support
    centers = (np.arange(out_sz, dtype=np.float64) + 0.5) * scale
    coords = np.arange(in_sz, dtype=np.float64)[None, :] + 0.5
    w = np.maximum(0.0, 1.0 - np.abs(coords - centers[:, None]) * fscale)
    w /= np.maximum(1e-12, w.sum(axis=1, keepdims=True))
    return w.astype(np.float32)


def _resize_mask_bilinear_nonzero(mask: np.ndarray, pw: int, ph: int) -> np.ndarray:
    """Fast pure-NumPy mask resampling matching ``PIL(BILINEAR) > 0`` for boolean masks.

    Uses PIL only if a dimension is upsampled past 512; for typical atlas grid
    dimensions computes exact 2D separable bilinear nonzero coverage with cached
    1D weight matrices and zero PIL round-trips.
    """
    sh, sw = mask.shape
    if sh == ph and sw == pw:
        return mask
    if sh == 0 or sw == 0:
        return np.zeros((ph, pw), dtype=bool)
    if pw <= 512 and ph <= 512:
        wy = _axis_weights_f32(sh, ph)
        wx = _axis_weights_f32(sw, pw)
        out = (wy @ mask.astype(np.float32)) @ wx.T
        return out * 255.0 >= 0.5
    im = Image.fromarray((mask * 255).astype(np.uint8)).resize(
        (pw, ph), Image.Resampling.BILINEAR
    )
    return np.asarray(im) > 0


def _mask_rows_to_bitboards(mask: np.ndarray) -> list[tuple[int, list[int]]]:
    """Encode boolean mask rows as bitsets plus their occupied column lists."""
    rows: list[tuple[int, list[int]]] = []
    packed = np.packbits(mask, axis=1, bitorder='little')
    row_bytes = packed.shape[1]
    buf = packed.tobytes()
    for i in range(packed.shape[0]):
        value = int.from_bytes(buf[i * row_bytes : (i + 1) * row_bytes], 'little')
        if not value:
            rows.append((0, []))
            continue
        columns: list[int] = []
        rem = value
        while rem:
            lsb = rem & -rem
            columns.append(lsb.bit_length() - 1)
            rem ^= lsb
        rows.append((value, columns))
    return rows


def pack_clusters_bitmap(
    clusters: list[dict[str, Any]],
    src_w: int,
    src_h: int,
    dst_w: int,
    dst_h: int,
    scale: float,
    *,
    cell_px: int = 32,
    margin_px: int = 8,
    alignment: int = 1,
    _bitboard_cache: dict[tuple[int, int, int], tuple[int, list[tuple[int, list[int]]], list[tuple[int, list[int]]]]] | None = None,
) -> list[dict[str, Any]] | None:
    """Pack UV clusters onto a ``dst_w x dst_h`` canvas using boolean contour bitmaps.

    Never rotates islands (preserving tangent-space normal maps & hair anisotropy).
    Each cluster is padded by ``margin_px`` on the destination canvas so edge
    dilation never bleeds across neighboring islands.
    """
    if not clusters:
        return []
    cell_px = max(cell_px, alignment)
    margin_px = ((margin_px + alignment - 1) // alignment) * alignment
    cw = max(1, dst_w // cell_px)
    ch = max(1, dst_h // cell_px)
    canvas_bits = [0] * ch

    items: list[tuple[int, int, int, int, int, list[tuple[int, list[int]]], list[tuple[int, list[int]]], dict[str, Any]]] = []
    for cl in clusters:
        src_x0 = int(round(cl['u0'] * src_w))
        src_y0 = int(round(cl['v0'] * src_h))
        src_x1 = int(round(cl['u1'] * src_w))
        src_y1 = int(round(cl['v1'] * src_h))
        # Translation, not just destination origin, must preserve block phase.
        if alignment > 1 and (src_x0 % alignment or src_y0 % alignment or src_x1 % alignment or src_y1 % alignment):
            return None
        bw_px = max(1, int(np.ceil((src_x1 - src_x0) * scale)) + margin_px * 2)
        bh_px = max(1, int(np.ceil((src_y1 - src_y0) * scale)) + margin_px * 2)
        pw = max(1, int(np.ceil(bw_px / float(cell_px))))
        ph = max(1, int(np.ceil(bh_px / float(cell_px))))
        if pw > cw or ph > ch:
            return None
        sub = cl['mask']
        bkey = (id(sub), pw, ph)
        cached = _bitboard_cache.get(bkey) if _bitboard_cache is not None else None
        if cached is not None:
            area_sum, shape_rows, check_rows = cached
        else:
            mask = _resize_mask_bilinear_nonzero(sub, pw, ph)
            if pw >= 2 and ph >= 2:
                dil = mask.copy()
                dil[1:, :] |= mask[:-1, :]
                dil[:-1, :] |= mask[1:, :]
                dil[:, 1:] |= mask[:, :-1]
                dil[:, :-1] |= mask[:, 1:]
                mask = dil
            area_sum = int(mask.sum())
            shape_rows = _mask_rows_to_bitboards(mask)
            check_rows = sorted(
                ((yy, cols) for yy, (bits, cols) in enumerate(shape_rows) if bits),
                key=lambda item: -len(item[1]),
            )
            if _bitboard_cache is not None:
                _bitboard_cache[bkey] = (area_sum, shape_rows, check_rows)
        items.append((area_sum, pw, ph, bw_px, bh_px, shape_rows, check_rows, cl))

    items.sort(key=lambda x: -x[0])
    placements: list[dict[str, Any]] = []

    for _cnt, pw, ph, bw_px, bh_px, shape_rows, check_rows, cl in items:
        placed = False
        x_positions_mask = (1 << (cw - pw + 1)) - 1
        for ty in range(0, ch - ph + 1):
            valid_x = x_positions_mask
            for yy, columns in check_rows:
                canvas_row = canvas_bits[ty + yy]
                if not canvas_row:
                    continue
                blocked = 0
                for x in columns:
                    blocked |= canvas_row >> x
                valid_x &= ~blocked
                if not valid_x:
                    break
            if not valid_x:
                continue
            tx = (valid_x & -valid_x).bit_length() - 1
            dst_x0 = tx * cell_px + margin_px
            dst_y0 = ty * cell_px + margin_px
            if dst_x0 + bw_px - margin_px > dst_w or dst_y0 + bh_px - margin_px > dst_h:
                continue
            for yy, (bits, _columns) in enumerate(shape_rows):
                if bits:
                    canvas_bits[ty + yy] |= bits << tx
            placements.append(
                {
                    'cluster': cl,
                    'srcX0': int(round(cl['u0'] * src_w)),
                    'srcY0': int(round(cl['v0'] * src_h)),
                    'srcX1': int(round(cl['u1'] * src_w)),
                    'srcY1': int(round(cl['v1'] * src_h)),
                    'dstX0': dst_x0,
                    'dstY0': dst_y0,
                    'scale': scale,
                }
            )
            placed = True
            break
        if not placed:
            return None

    return placements


def _clusters_content_area_px(
    clusters: list[dict[str, Any]],
    src_w: int,
    src_h: int,
) -> float:
    """Approximate source texel area covered by extracted UV masks."""
    area = 0.0
    for cl in clusters:
        mask = np.asarray(cl.get('mask'))
        if mask.size == 0:
            continue
        bbox_area = (
            (float(cl['u1']) - float(cl['u0']))
            * float(src_w)
            * (float(cl['v1']) - float(cl['v0']))
            * float(src_h)
        )
        area += bbox_area * (float(mask.sum()) / float(mask.size))
    return area


def _find_max_pack_scale(
    clusters: list[dict[str, Any]],
    src_w: int,
    src_h: int,
    dst_w: int,
    dst_h: int,
    *,
    cell_px: int = 32,
    margin_px: int = 8,
    _bitboard_cache: dict[tuple[int, int, int], tuple[int, list[tuple[int, list[int]]], list[tuple[int, list[int]]]]] | None = None,
) -> tuple[float, list[dict[str, Any]] | None]:
    content_area_px = _clusters_content_area_px(clusters, src_w, src_h)
    canvas_area_px = float(dst_w) * float(dst_h)
    bb_cache = _bitboard_cache if _bitboard_cache is not None else {}

    exact = None
    if content_area_px <= canvas_area_px:
        exact = pack_clusters_bitmap(
            clusters, src_w, src_h, dst_w, dst_h, 1.0,
            cell_px=cell_px, margin_px=margin_px, _bitboard_cache=bb_cache,
        )
    if exact is not None:
        return 1.0, exact

    area_scale_cap = 0.999
    if content_area_px > 0.0:
        area_scale_cap = min(0.999, (canvas_area_px / content_area_px) ** 0.5)
    lo, hi = 0.15, area_scale_cap
    best_scale = 0.0
    best_placements: list[dict[str, Any]] | None = None
    for _ in range(11):
        mid = (lo + hi) * 0.5
        res = None
        if content_area_px * mid * mid <= canvas_area_px:
            res = pack_clusters_bitmap(
                clusters, src_w, src_h, dst_w, dst_h, mid,
                cell_px=cell_px, margin_px=margin_px, _bitboard_cache=bb_cache,
            )
        if res is not None:
            best_scale = mid
            best_placements = res
            lo = mid
        else:
            hi = mid
    return best_scale, best_placements


def _cell_px_for_dim(tw: int, th: int) -> int:
    """Choose contour bitboard cell size appropriate for target atlas resolution."""
    longest = max(tw, th)
    if longest >= 8192:
        return 64
    if longest >= 4096:
        return 32
    if longest >= 2048:
        return 16
    return 8


def _raster_step(w, h, align):
    # Smallest integral grid step preserving block phase across all resolutions.
    return next((n for n in (1, 2, 4, 8, 16, 32, 64, 128, 256, 512)
                 if w * n % (_RASTER_GRID * align) == h * n % (_RASTER_GRID * align) == 0), None)


def _prefer_direct_resize(grp, cap):
    """Do not bake a scaled atlas across shared meshes when a native tail fits."""
    if grp['meshCount'] < 2:
        return False
    for texture in grp['textures']:
        info = texture['info']
        w, h = info['width'], info['height']
        if max(w, h) > cap and info['mips'] == info['full_mips']:
            target = _resize_target(w, h, cap=cap, half_step=False)
            level = info['mips'] - max(target).bit_length()
            if level > 0 and (w >> level, h >> level) == target:
                return True
    return False


def _layout_options(grp, cinfo, records, graph, *, max_side=4096):
    """Enumerate layouts without changing a Mesh's material boundary or draw count."""
    if cinfo['wrapUnsafe'] or not cinfo['clusters']:
        return []
    w, h = grp['width'], grp['height']
    align = grp['alignment']
    textures = {t['id']: t for t in grp['textures']}
    clusters = cinfo['clusters']
    step = _raster_step(w, h, align)
    if step is None:
        return []
    if step > 1:
        clusters = [_pad_cluster(c, step) for c in clusters]
    mesh_ids = {m: set(records[m]['layoutIds']) for m in grp['meshRels']}
    if not all(mesh_ids.values()) or set().union(*mesh_ids.values()) != set(textures):
        return []
    by_mesh = defaultdict(set)
    for c in clusters:
        for m in c['meshes']:
            by_mesh[m].add(c['id'])
    if any(not by_mesh[m] for m in mesh_ids):
        return []
    candidates = []
    dimensions = [(n, n) for n in (512, 1024, 2048, 4096) if n <= max_side]
    rectangles = [(x, y) for x in (512, 1024, 2048, 4096, 8192) for y in (x // 2, x * 2)
                  if 512 <= y <= 8192 and max(x, y) <= max(4096, max_side)]
    sizes = sorted([d for d in dimensions + rectangles if d[0] <= w and d[1] <= h and d[0] * d[1] < w * h],
                   key=lambda d: (d[0] * d[1], d[0] != d[1], d))
    cache = {}
    bb_cache: dict[tuple[int, int, int], tuple[int, list[tuple[int, list[int]]], list[tuple[int, list[int]]]]] = {}

    def fit(meshes, targets):
        selected = tuple(sorted(set().union(*(by_mesh[m] for m in meshes))))
        shapes = [clusters[i] for i in selected]
        area = _clusters_content_area_px(shapes, w, h)
        for tw, th in targets:
            if area > tw * th or tw % align or th % align:
                continue
            key = selected, tw, th
            if key not in cache:
                cache[key] = pack_clusters_bitmap(shapes, w, h, tw, th, 1.0,
                    cell_px=_cell_px_for_dim(tw, th), margin_px=max(8, align),
                    alignment=align, _bitboard_cache=bb_cache)
            if cache[key]:
                return _bin(tw, th, meshes, cache[key], mesh_ids, graph)
        return None

    all_meshes = tuple(sorted(mesh_ids))
    single = fit(all_meshes, sizes)
    if single:
        candidates.append([single])
    if not grp['splittable'] or not dimensions:
        return candidates

    # Try cohesive bins first. If a family is too large, first-fit decreasing
    # over connected Mesh units keeps shared LOD charts in the same layout.
    families = defaultdict(list)
    for m in all_meshes:
        families[graph['visibility'].get(m), graph['family'].get(m)].append(m)
    partitions = [list(families.values())]
    if len(families) > 1:
        partitions.append([all_meshes])
    for partition in partitions:
        result = []
        for members in partition:
            whole = fit(members, dimensions)
            if whole:
                result.append(whole)
                continue
            unique = defaultdict(list)
            for m in members:
                unique[tuple(sorted(by_mesh[m]))].append(m)
            units = sorted(unique.values(), key=lambda u: -sum(clusters[i]['mask'].sum() for i in by_mesh[u[0]]))
            packs = []
            for unit in units:
                for i, bucket in enumerate(packs):
                    merged = fit(bucket['meshes'] + unit, dimensions[-1:])
                    if merged:
                        packs[i] = merged
                        break
                else:
                    bucket = fit(unit, dimensions[-1:])
                    if not bucket:
                        break
                    packs.append(bucket)
            else:
                result.extend(fit(b['meshes'], dimensions) or b for b in packs)
                continue
            break
        else:
            if len(result) > 1:
                candidates.append(result)
    return candidates


def _pad_cluster(cl, step):
    x, y = cl['gx0'], cl['gy0']
    x0, y0 = x - x % step, y - y % step
    x1 = (cl['gx1'] + step - 1) // step * step
    y1 = (cl['gy1'] + step - 1) // step * step
    mask = np.zeros((y1 - y0, x1 - x0), dtype=bool)
    mask[y-y0:cl['gy1']-y0, x-x0:cl['gx1']-x0] = cl['mask']
    return dict(cl, gx0=x0, gy0=y0, gx1=x1, gy1=y1, mask=mask,
                u0=x0 / _RASTER_GRID, v0=y0 / _RASTER_GRID, u1=x1 / _RASTER_GRID, v1=y1 / _RASTER_GRID)


def _bin(tw, th, meshes, placements, mesh_ids, graph, scale=1.0):
    active = set(meshes).intersection(graph['activeMeshes'])
    return {'width': tw, 'height': th, 'meshes': list(meshes), 'placements': placements,
            'ids': set().union(*(mesh_ids[m] for m in meshes)), 'scale': scale,
            'active': set().union(*(mesh_ids[m] for m in active))}


def _choose_layout(grp, options, *, cap=0):
    # Minimize the expected default-state working set without increasing worst-case
    # texture bytes. Charge a per-binding cost so ties favor fewer clones.
    tex = {t['id']: t for t in grp['textures']}
    area = grp['width'] * grp['height']
    best, score = None, float('inf')
    for bins in options:
        if cap and any(max(b['width'], b['height']) > cap for b in bins):
            continue
        total = active = count = pixels = 0
        for b in bins:
            pixels += b['width'] * b['height'] * len(b['ids'])
            for tid in b['ids']:
                size = tex[tid]['info']['size'] * b['width'] * b['height'] / area
                count += 1
                total += size
                if tid in b['active']:
                    active += size
        overhead = max(0, count - len(tex)) * 4096
        if total + overhead >= grp['totalBytes'] or pixels > area * len(tex):
            continue
        cost = (total + active) / 2 + overhead
        if cost < score:
            score = cost
            best = bins
    return best


def _public_layout(grp, bins):
    if not bins:
        return None
    area = grp['width'] * grp['height']
    sizes = {t['id']: t['info']['size'] for t in grp['textures']}
    refs = {t['id']: t for t in grp['textures']}
    estimated = sum(sum(sizes[tid] for tid in b['ids']) * b['width'] * b['height'] / area for b in bins)
    public = []
    for b in bins:
        names = sorted(b['ids'])
        ratios = [grp['width'] // refs[tid]['info']['width'] for tid in names]
        public.append({'width': b['width'], 'height': b['height'], 'textureCount': len(names),
                       'paths': [refs[tid]['rel'] for tid in names],
                       'sizes': [f"{b['width'] // k}×{b['height'] // k}" for k in ratios]})
    return {'bins': public,
            'savedMb': round((grp['totalBytes'] - estimated) / 1048576, 2),
            'estMb': round(estimated / 1048576, 2), 'scale': bins[0]['scale'],
            'rawBlocks': all(b.get('raw', False) for b in bins)}


def _plans(grp, cinfo, records, graph, *, tiers):
    if cinfo['wrapUnsafe'] or not cinfo['clusters']:
        return {}
    if cinfo.get('border') and grp['repeat']:
        # Moving a repeat seam into the interior changes its filter neighborhood.
        return {}
    options = _layout_options(grp, cinfo, records, graph, max_side=8192)
    raw = [bins for bins in options if _block_safe(grp, bins)]
    # Separate islands of one mesh can have nested AABBs. If a masked layout
    # would overlap native compression blocks, try moving its entire bounds
    # as one rigid piece. Keep the same bin and material memberships.
    for bins in options:
        if any(bins is r for r in raw):
            continue
        alternative = []
        for bucket in bins:
            shapes = [p['cluster'] for p in bucket['placements']]
            x0 = min(c['gx0'] for c in shapes)
            x1 = max(c['gx1'] for c in shapes)
            y0 = min(c['gy0'] for c in shapes)
            y1 = max(c['gy1'] for c in shapes)
            rect = dict(id=shapes[0]['id'], members=[c['id'] for c in shapes],
                        u0=x0/_RASTER_GRID, u1=x1/_RASTER_GRID, v0=y0/_RASTER_GRID, v1=y1/_RASTER_GRID,
                        gx0=x0, gx1=x1, gy0=y0, gy1=y1, mask=np.ones((y1-y0, x1-x0), dtype=bool))
            placed = pack_clusters_bitmap([rect], grp['width'], grp['height'], bucket['width'], bucket['height'],
                                           1.0, cell_px=max(16, grp['alignment']), alignment=grp['alignment'])
            if not placed:
                break
            alternative.append(dict(bucket, placements=placed))
        else:
            if _block_safe(grp, alternative):
                raw.append(alternative)
    for bins in raw:
        for bucket in bins:
            bucket['raw'] = True
    # A less expensive decoded layout must not displace a proven block copy.
    strict = _choose_layout(grp, raw)
    choice = strict or _choose_layout(grp, options)
    plans = {'smart': choice, 'strict': strict}
    w, h = grp['width'], grp['height']
    mesh_ids = {m: set(records[m]['layoutIds']) for m in grp['meshRels']}
    for key in tiers:
        if key not in _CAPS:
            continue
        cap = _CAPS[key]
        if key == '4k' and grp['protected']:
            plans[key] = choice
            continue
        candidate = _choose_layout(grp, raw, cap=cap) or _choose_layout(grp, options, cap=cap)
        if (not candidate and w * h > cap * cap and not _prefer_direct_resize(grp, cap)
                and (step := _raster_step(w, h, grp['alignment']))):
            shapes = cinfo['clusters']
            if step > 1:
                shapes = [_pad_cluster(cl, step) for cl in shapes]
            scale, placed = _find_max_pack_scale(shapes, w, h, cap, cap,
                                                 cell_px=max(grp['alignment'], _cell_px_for_dim(cap, cap)),
                                                 margin_px=max(8, grp['alignment']))
            if placed and scale > cap / max(w, h):
                candidate = [_bin(cap, cap, grp['meshRels'], placed, mesh_ids, graph, scale)]
        plans[key] = candidate
    return plans


def _dilate_rgba(canvas: np.ndarray, alpha_mask: np.ndarray, iterations: int = 8) -> np.ndarray:
    """Frontier-based BFS dilation preserving exact (up, left, down, right) priority."""
    if iterations <= 0 or alpha_mask.all() or not alpha_mask.any():
        return canvas.copy()
    h, w = alpha_mask.shape
    # state: 0 = empty, 1 = filled, 2 = permanently blocked 1-pixel outer border.
    state = np.full((h + 2, w + 2), 2, dtype=np.uint8)
    inner = state[1:-1, 1:-1]
    inner[:] = alpha_mask
    stride = w + 2
    rgba = np.ascontiguousarray(canvas).view(np.uint32).reshape(h, w)
    pixels = np.pad(rgba, 1).ravel()
    sflat = state.ravel()

    # Initial frontier: filled pixels that border at least one empty interior pixel.
    has_empty = (
        (state[:-2, 1:-1] == 0)
        | (state[1:-1, :-2] == 0)
        | (state[2:, 1:-1] == 0)
        | (state[1:-1, 2:] == 0)
    )
    fr, fc = np.nonzero(has_empty & (inner == 1))
    frontier = (fr + 1) * stride + (fc + 1)
    if frontier.size == 0:
        return canvas.copy()

    # Push from previous-pass frontier in order that matches destination lookup
    # priority (up=dst-stride, left=dst-1, down=dst+stride, right=dst+1):
    # src=dst-stride => dn=+stride; src=dst-1 => dn=+1; src=dst+stride => dn=-stride; src=dst+1 => dn=-1.
    offsets = (stride, 1, -stride, -1)
    for _ in range(iterations):
        if frontier.size == 0:
            break
        chunks: list[np.ndarray] = []
        for dn in offsets:
            cand = frontier + dn
            hit = sflat[cand] == 0
            if np.any(hit):
                src = frontier[hit]
                dst = cand[hit]
                pixels[dst] = pixels[src]
                sflat[dst] = 1
                chunks.append(dst)
        if not chunks:
            break
        frontier = chunks[0] if len(chunks) == 1 else np.concatenate(chunks)

    out = pixels.reshape((h + 2, w + 2))[1:-1, 1:-1]
    return np.ascontiguousarray(out.view(np.uint8).reshape(canvas.shape))


def _remap_image_by_placements(
    src_img: Image.Image,
    placements: list[dict[str, Any]],
    src_w: int,
    src_h: int,
    dst_w: int,
    dst_h: int,
    scale: float,
    *,
    dilation_px: int = 8,
) -> Image.Image:
    """Copy exact masked UV clusters from ``src_img`` into a new ``dst_w x dst_h`` RGBA image."""
    rgba = src_img if src_img.mode == 'RGBA' else src_img.convert('RGBA')
    src_arr = np.asarray(rgba, dtype=np.uint8)
    dst_arr = np.zeros((dst_h, dst_w, 4), dtype=np.uint8)
    dst_mask = np.zeros((dst_h, dst_w), dtype=bool)

    for pl in placements:
        cl = pl['cluster']
        sx0, sy0, sx1, sy1 = pl['srcX0'], pl['srcY0'], pl['srcX1'], pl['srcY1']
        sw = max(1, sx1 - sx0)
        sh = max(1, sy1 - sy0)
        crop = src_arr[sy0:sy1, sx0:sx1]
        sub_mask = cl['mask']

        dw = max(1, int(round(sw * scale)))
        dh = max(1, int(round(sh * scale)))
        if abs(scale - 1.0) < 1e-6 and dw == sw and dh == sh:
            scaled_crop = crop
        else:
            scaled_crop = np.asarray(
                Image.fromarray(crop).resize((dw, dh), Image.Resampling.LANCZOS),
                dtype=np.uint8,
            )

        mask_img = Image.fromarray((sub_mask * 255).astype(np.uint8)).resize(
            (dw, dh), Image.Resampling.NEAREST
        )
        m_arr = np.asarray(mask_img) > 0
        m_dil = m_arr.copy()
        for _ in range(2):
            cur = m_dil.copy()
            if dh > 1:
                m_dil[1:, :] |= cur[:-1, :]
                m_dil[:-1, :] |= cur[1:, :]
            if dw > 1:
                m_dil[:, 1:] |= cur[:, :-1]
                m_dil[:, :-1] |= cur[:, 1:]

        dx0, dy0 = pl['dstX0'], pl['dstY0']
        dx1 = min(dst_w, dx0 + dw)
        dy1 = min(dst_h, dy0 + dh)
        cw_c = dx1 - dx0
        ch_c = dy1 - dy0
        if cw_c <= 0 or ch_c <= 0:
            continue
        sel = m_dil[:ch_c, :cw_c]
        if (dst_mask[dy0:dy1, dx0:dx1] & sel).any():
            raise AtlasSampleError('Overlapping atlas masks')
        dst_arr[dy0:dy1, dx0:dx1][sel] = scaled_crop[:ch_c, :cw_c][sel]
        dst_mask[dy0:dy1, dx0:dx1] |= sel

    if dilation_px > 0 and dst_mask.any():
        dst_arr = _dilate_rgba(dst_arr, dst_mask, iterations=dilation_px)

    return Image.fromarray(dst_arr)


def _placement_indices(uv0, indices, placements, owners):
    if owners is not None:
        lookup = np.full(max(1, int(owners.max()) + 1), -1, dtype=np.int32)
        for i, pl in enumerate(placements):
            cluster = pl['cluster']
            for cid in cluster.get('members', (cluster['id'],)):
                if cid < len(lookup):
                    lookup[cid] = i
        assigned = np.where(owners < 0, -1, lookup[owners])
    else:
        grid = np.full((_RASTER_GRID, _RASTER_GRID), -1, dtype=np.int32)
        for i, pl in enumerate(placements):
            cl = pl['cluster']
            grid[cl['gy0']:cl['gy1'], cl['gx0']:cl['gx1']][cl['mask']] = i
        gx, gy = np.clip((uv0 * _RASTER_GRID).astype(np.int32), 0, _RASTER_GRID - 1).T
        assigned = grid[gy, gx]
    triangles = assigned[indices.reshape(-1, 3)]
    if (triangles < 0).any() or (triangles != triangles[:, :1]).any():
        raise AtlasSampleError('Unmapped or split UV triangle')
    return assigned


def _remap_uv0_array(
    uv0: np.ndarray,
    indices: np.ndarray,
    placements: list[dict[str, Any]],
    src_w: int,
    src_h: int,
    dst_w: int,
    dst_h: int,
    scale: float,
    *, owners: np.ndarray | None = None,
) -> np.ndarray:
    """Remap ``uv0`` (Nx2 float32) according to cluster placements."""
    out = uv0.copy()
    if len(uv0) == 0 or not placements:
        return out

    v_owner = _placement_indices(uv0, indices, placements, owners)

    for pidx, pl in enumerate(placements):
        sel = v_owner == pidx
        if not sel.any():
            continue
        sx0, sy0 = float(pl['srcX0']), float(pl['srcY0'])
        dx0, dy0 = float(pl['dstX0']), float(pl['dstY0'])
        out[sel, 0] = (dx0 + (uv0[sel, 0] * float(src_w) - sx0) * scale) / float(dst_w)
        out[sel, 1] = (dy0 + (uv0[sel, 1] * float(src_h) - sy0) * scale) / float(dst_h)

    return out.astype(np.float32)


def _rewrite_meshes_format3(
    root: Path,
    mod_id: str,
    mesh_updates: list[dict[str, Any]],
    official_source: Path,
    runtime: dict[str, Any],
    data_root: Path | None = None,
) -> str:
    """Re-encode modified ``.effres`` meshes in-place using ``EFF_AuthorAssets_ExportTypedW``."""
    ini_path = _package_ini_path(root)
    if runtime.get('uses_wine'):
        meshes = []
        for item in mesh_updates:
            author = item.pop('author')
            raw = _encode_effmesh_v7(runtime['eiem_format'], author)
            meshes.append({
                **item, 'path': item['rel'], 'vertices': int(author['vertex_count']),
                'indices': len(author['indices']), 'bonePaths': list(author.get('bone_paths') or []),
                'shapeNames': [ch[0] for ch in author.get('blend_channels') or []],
                'authorData': base64.b64encode(raw).decode('ascii'),
            })
        alias = root / 'mod.ini'
        if alias != ini_path:
            alias.write_bytes(ini_path.read_bytes())
        try:
            with tempfile.TemporaryDirectory(prefix='eff_atlas_native_') as td:
                result = _run_native_pack_job({
                    'addonDir': str(runtime['addon_dir']), 'toolsDir': str(runtime['tools_dir']),
                    'sourcePackage': str(official_source), 'modRoot': str(root), 'modId': mod_id,
                    'meshes': meshes,
                }, Path(td), data_root=data_root)
            if result['validationStatus'] != 0:
                raise ValueError(result['validation'])
            return result['validation'] or 'OK'
        finally:
            if alias != ini_path:
                alias.unlink(missing_ok=True)
    eiem_format = runtime['eiem_format']
    np_mods = runtime['nativepack']
    author_core = np_mods['author_source'].AuthorCore(runtime['core_dll'])
    author_source = np_mods['author_source'].AuthorSource(official_source, author_core)
    encode_value = np_mods['type_tree'].encode
    build_mesh = native_mesh_builder(np_mods['mesh'].native_mesh)
    geometry_fields = np_mods['delta_apply'].GEOMETRY_FIELDS

    templates_map: dict[tuple[str, str, str], dict[str, Any]] = {}
    template_trees: dict[tuple[str, str, str], Any] = {}

    # Resolve source templates serially once.  The per-mesh conversion below is
    # CPU-heavy but read-only with respect to these template trees.
    for item in mesh_updates:
        tpath = item['targetPath']
        tasset = item['targetAsset']
        res = author_source.resolve('Mesh', tpath, tasset)
        key = ('Mesh', tpath, tasset)
        if key not in templates_map:
            cab = res['native']['cab']
            cab_row = author_source.rows[cab]
            snap_file = (official_source / cab_row['snapshot']['file']).resolve()
            templates_map[key] = {
                'kind': 'Mesh',
                'path': tpath,
                'asset': tasset,
                'cab': cab,
                'pathId': int(res['native']['pathId']),
                'file': str(snap_file),
                'sha256': str(cab_row['snapshot']['sha256']),
            }
        if key not in template_trees:
            template_trees[key] = author_source.tree(res)

    def _prepare_typed_mesh(item: dict[str, Any]) -> dict[str, Any]:
        key = ('Mesh', item['targetPath'], item['targetAsset'])
        template_tree = template_trees[key]
        author_dict = item['author']
        author_bytes = _encode_effmesh_v7(eiem_format, author_dict)
        native_tree, _precision = build_mesh(
            template_tree, author_dict, item['targetAsset']
        )
        field_data = {field: encode_value(native_tree[field]) for field in geometry_fields}
        return {
            'partId': item['partId'],
            'meshId': item['meshId'],
            'path': item['rel'],
            'material': item['material'],
            'targetPath': item['targetPath'],
            'targetAsset': item['targetAsset'],
            'vertices': int(author_dict['vertex_count']),
            'indices': len(author_dict['indices']),
            'bonePaths': list(author_dict.get('bone_paths') or []),
            'shapeNames': [ch[0] for ch in (author_dict.get('blend_channels') or [])],
            'fieldData': field_data,
            'authorData': author_bytes,
        }

    workers = max(1, min(4, os.cpu_count() or 4, len(mesh_updates)))
    if workers == 1:
        typed_meshes = [_prepare_typed_mesh(item) for item in mesh_updates]
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
            typed_meshes = list(ex.map(_prepare_typed_mesh, mesh_updates))

    ini_path = _package_ini_path(root)
    temp_ini_alias: Path | None = None
    if ini_path.name != 'mod.ini':
        temp_ini_alias = root / 'mod.ini'
        temp_ini_alias.write_bytes(ini_path.read_bytes())
    try:
        assets_dll = _load_assets_dll(runtime['assets_dll'])
        _export_typed_meshes_chunked(
            assets_dll,
            mod_id,
            list(templates_map.values()),
            typed_meshes,
            root,
        )
    finally:
        if temp_ini_alias is not None and temp_ini_alias.exists():
            temp_ini_alias.unlink(missing_ok=True)
    valid, msg = validate_package_manifest(root, data_root=data_root)
    if not valid or msg == 'validator unavailable in DLL':
        raise RuntimeError(f'Manifest validation failed: {msg}')
    return msg or 'OK'


def _single_target(plan):
    if not plan or len(plan['bins']) != 1:
        return None
    return {**plan['bins'][0], 'scale': plan['scale'], 'estMb': plan['estMb'], 'savedMb': plan['savedMb'],
            'retainedDensityPct': round(100 * plan['scale'] ** 2, 1)}


def inspect_package_optimization(
    package_dir: Path | str,
    *,
    explicit_source: Path | str | None = None,
    data_root: Path | None = None,
    resource_root: Path | None = None,
    include_uv_analysis: bool = True,
    refresh_uv_analysis: bool = False,
    mip_policy: str = 'auto',
    compress_rgba: bool = True,
    sections: list[_Section] | None = None,
    dds_inventory: dict[str, dict[str, Any] | None] | None = None,
    graph: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Inspect a Format 3 EFF mod directory for VRAM/renderer health and UV atlas packing potential.

    ``include_uv_analysis=False`` is the fast control-plane path: it reads only
    INI metadata, DDS headers, and .effres envelope headers.  The expensive UV
    raster/packing pass is opt-in and cached per UV group using INI, texture,
    and mesh mtime/size signatures.
    """
    root = Path(package_dir).resolve()
    ini_path = _package_ini_path(root)
    if sections is None:
        _, sections, _ = _read_ini(ini_path)
    sec_by_name = {s.name: s for s in sections}
    mod_sec = sec_by_name.get('Mod')
    mod_id = _kv(mod_sec, 'id') if mod_sec else root.name

    exact_rows = package_exact_textures(root, ini_path)['textures'] if include_uv_analysis else None
    groups, mesh_records, summary = _discover_texture_groups(
        root,
        sections,
        detailed=include_uv_analysis,
        exact_rows=exact_rows,
        graph=graph if not include_uv_analysis else None,
        dds_inventory=dds_inventory,
    )
    tex_by_id = summary['texById']
    graph = summary['graph']

    unique_tex_by_rel: dict[str, dict[str, Any]] = {}
    for tinfo in tex_by_id.values():
        unique_tex_by_rel.setdefault(tinfo['rel'].lower(), tinfo)

    total_tex_bytes = 0
    count_8k = 0
    count_4k = 0
    mip1_count = 0
    uncompressed_count = 0
    for tinfo in unique_tex_by_rel.values():
        di = tinfo['info']
        total_tex_bytes += di['size']
        longest = max(di['width'], di['height'])
        if longest >= 8192:
            count_8k += 1
        elif longest >= 4096:
            count_4k += 1
        if di['mips'] <= 1 and longest >= 32:
            mip1_count += 1
        if di['is_uncompressed']:
            uncompressed_count += 1

    total_mesh_bytes = 0
    total_mesh_gpu_bytes = 0
    lod0_tris = 0
    for rel in mesh_records:
        mp = root / rel
        if mp.is_file():
            try:
                total_mesh_bytes += mp.stat().st_size
                meta = read_mesh_resource_meta(mp)
                lod0_tris += meta.index_count // 3
                # GPU vertex+index buffers (pos/norm/tan/uv/skin ~64 B/vert + 4 B/idx),
                # excluding the uncompressed Format-3 EFFMESH author snapshot on disk.
                total_mesh_gpu_bytes += int(meta.vertex_count or 0) * 64 + int(meta.index_count or 0) * 4
            except (EffresError, OSError):
                pass

    has_backup = (root / TEX_BACKUP_DIR).is_dir()
    analysis_started = time.perf_counter()
    cache_hits = 0
    cache_misses = 0
    cache_doc: dict[str, Any] | None = None
    cache_groups: dict[str, Any] = {}
    cache_dirty = False
    eiem_format = None
    cache_path = _uv_analysis_cache_path(root, data_root)

    if include_uv_analysis:
        # Normal UV reads and DDS inspection do not need Blender's authoring
        # runtime. Resolve it lazily for snapshots the fast reader can't parse.
        def read_fallback(path):
            runtime = _load_eff_authoring_runtime(data_root=data_root)
            return _read_format3_mesh_snapshot(runtime['eiem_format'], path)

        cache_doc = _read_uv_analysis_cache(cache_path)
        cache_groups = cache_doc.setdefault('groups', {})
    elif cache_path.is_file():
        cache_doc = _read_uv_analysis_cache(cache_path)
        cache_groups = cache_doc.get('groups') if isinstance(cache_doc.get('groups'), dict) else {}

    flags = {}
    mip_policy = normalize_mip_policy(mip_policy)
    if cache_doc and cache_doc.get('templates') and not refresh_uv_analysis:
        record = cache_doc['templates']
        if record['ini'] == _stat_token(ini_path) and record['manifest'] == _stat_token(Path(record['path'])):
            flags = record['flags']
    if include_uv_analysis and mip_policy == 'auto' and not flags and any(
        t['info']['mips'] < t['info']['full_mips'] and _kv(t['section'], 'source.path') for t in unique_tex_by_rel.values()
    ):
        source, _ = resolve_official_source_for_package(root, sections, explicit_source=explicit_source,
                                                        data_root=data_root, resource_root=resource_root)
        if source:
            try:
                flags = _native_flags(_load_eff_authoring_runtime(data_root), source, sections, data_root)
            except (FileNotFoundError, ImportError, RuntimeError, OSError):
                # Read-only analysis is also available without the native authoring tools.
                flags = {}
            if flags:
                manifest = source / 'source' / 'manifest.json'
                cache_doc['templates'] = {'ini': _stat_token(ini_path), 'path': str(manifest),
                                          'manifest': _stat_token(manifest), 'flags': flags}
    streams = source_template_streaming(root, sections, template_flags=flags)
    inventory = {t['rel']: t['info'] for t in unique_tex_by_rel.values()}
    # Reuse exact reduction proofs on a quick scan only against the exact same
    # INI and DDS signatures. Never cache or replay pixel outputs for writes.
    proof_key = [_stat_token(ini_path), {p: _stat_token(t['path']) for p, t in unique_tex_by_rel.items()}]
    if include_uv_analysis:
        cache_doc['exact'] = {'key': proof_key, 'rows': exact_rows}
        cache_dirty = True
    elif cache_doc and (cache_doc.get('exact') or {}).get('key') == proof_key:
        exact_rows = cache_doc['exact']['rows']
        if any(row['constant'] for row in exact_rows):
            groups, mesh_records, summary = _discover_texture_groups(
                root, sections, detailed=True, exact_rows=exact_rows, dds_inventory=dds_inventory
            )
            graph = summary['graph']
    public_groups: list[dict[str, Any]] = []
    for grp in groups:
        max_dim = max(grp['width'], grp['height'])
        eligible = not grp['wrapUnsafe'] and max_dim >= 1024
        if include_uv_analysis and eligible:
            cache_key = _uv_group_cache_key(grp)
            signature = _uv_group_signature(root, ini_path, grp)
            cached = cache_groups.get(cache_key)
            cached_result = cached.get('result') if isinstance(cached, dict) else None
            if (
                not refresh_uv_analysis
                and isinstance(cached, dict)
                and cached.get('signature') == signature
                and isinstance(cached_result, dict)
            ):
                analysis = dict(cached_result)
                cache_hits += 1
            else:
                cinfo = _extract_uv_clusters_from_meshes(
                    root, grp['meshRels'], eiem_format, use_backup=False, read_fallback=read_fallback
                )
                plans = _plans(grp, cinfo, mesh_records, graph, tiers=_CAPS)
                public = {key: _public_layout(grp, bins) for key, bins in plans.items()}
                lossless_target = _single_target(public.get('smart'))
                tight4k_target = _single_target(public.get('4k'))
                wrap_unsafe = bool(cinfo['wrapUnsafe'] or (cinfo.get('border') and grp['repeat']))
                analysis = {
                    'uvOccupancyPct': None if wrap_unsafe else cinfo['uvOccupancyPct'],
                    'wrapUnsafe': wrap_unsafe,
                    'smartTarget': public.get('smart'),
                    'targets': public,
                    'losslessTarget': lossless_target,
                    'tight4kTarget': tight4k_target,
                    'analysisState': 'skipped' if wrap_unsafe else 'ready',
                }
                cache_groups[cache_key] = {'signature': signature, 'result': dict(analysis)}
                cache_dirty = True
                cache_misses += 1
        elif eligible and cache_groups:
            cache_key = _uv_group_cache_key(grp)
            signature = _uv_group_signature(root, ini_path, grp)
            cached = cache_groups.get(cache_key)
            cached_result = cached.get('result') if isinstance(cached, dict) else None
            if (
                isinstance(cached, dict)
                and cached.get('signature') == signature
                and isinstance(cached_result, dict)
            ):
                analysis = dict(cached_result)
                cache_hits += 1
            else:
                analysis = {
                    'uvOccupancyPct': None,
                    'wrapUnsafe': bool(grp['wrapUnsafe']),
                    'losslessTarget': None,
                    'tight4kTarget': None,
                    'analysisState': 'pending',
                }
        else:
            analysis = {
                'uvOccupancyPct': None,
                'wrapUnsafe': bool(grp['wrapUnsafe']),
                'losslessTarget': None,
                'tight4kTarget': None,
                'analysisState': 'pending' if eligible else 'skipped',
            }

        if analysis.get('targets'):
            targets = {}
            for tier, layout in analysis['targets'].items():
                cost = _project_atlas(grp, layout, inventory, streams, tier, mip_policy, compress_rgba)
                if cost:
                    old, new, raw = cost
                    targets[tier] = {**layout, 'estMb': round(new / 1048576, 2),
                                     'rawBlocks': raw, 'savedMb': round((old - new) / 1048576, 2)}
            analysis.update(targets=targets, smartTarget=targets.get('smart'),
                            losslessTarget=_single_target(targets.get('smart')),
                            tight4kTarget=_single_target(targets.get('4k')))
        public_groups.append(
            {
                'groupId': grp['groupId'],
                'label': grp['label'],
                'texturePaths': grp['texturePaths'],
                'textureCount': grp['textureCount'],
                'width': grp['width'],
                'height': grp['height'],
                'totalMb': grp['totalMb'],
                'meshCount': grp['meshCount'],
                'skipReasons': grp['skipReasons'] or (['uv-wrap'] if analysis.get('wrapUnsafe') else
                               ['no-fit'] if analysis['analysisState'] == 'ready' and not analysis.get('smartTarget') else []),
                'alignment': grp['alignment'],
                **analysis,
            }
        )

    if include_uv_analysis and cache_dirty and cache_doc is not None:
        cache_doc['packageDir'] = str(root)
        _write_uv_analysis_cache(cache_path, cache_doc)

    uv_analysis_elapsed = round((time.perf_counter() - analysis_started) * 1000, 1)

    total_tex_mb = round(total_tex_bytes / 1048576, 1)
    lod0_parts = summary['lod0Parts']
    est_renderers = summary['estimatedRenderers']

    risks: list[dict[str, str]] = []
    risk_level = 'ok'
    working_mb = graph['budget']['currentBytes'] / 1048576
    if working_mb >= 400:
        risk_level = 'high'
        risks.append({'code': 'high_vram', 'level': 'high'})
    elif working_mb >= 180:
        risk_level = 'warn'
        risks.append({'code': 'warn_vram', 'level': 'warn'})

    if lod0_parts >= 150 or est_renderers >= 1000:
        risk_level = 'high'
        risks.append({'code': 'high_renderers', 'level': 'high'})
    elif lod0_parts >= 80 or est_renderers >= 500:
        if risk_level == 'ok':
            risk_level = 'warn'
        risks.append({'code': 'warn_renderers', 'level': 'warn'})

    if mip1_count > 0:
        if risk_level == 'ok':
            risk_level = 'warn'
        risks.append({'code': 'missing_mipmaps', 'level': 'warn'})

    backup_bytes = _dir_size_bytes(root / TEX_BACKUP_DIR) if has_backup else 0
    meta = _read_tex_opt_meta(root)

    return {
        'packageDir': str(root),
        'modId': mod_id,
        'packageBudget': package_budget(
            root, detailed=include_uv_analysis, sections=sections, graph=graph
        ),
        **({'exactTextures': exact_rows} if exact_rows is not None else {}),
        'health': {
            'totalTextureMb': total_tex_mb,
            'textureBudget': graph['budget'],
            'textureCount': len(unique_tex_by_rel),
            'count8k': count_8k,
            'count4k': count_4k,
            'mip1Count': mip1_count,
            'uncompressedCount': uncompressed_count,
            'lod0Parts': lod0_parts,
            'estimatedRenderers': est_renderers,
            'hasRealLods': bool(summary.get('hasRealLods')),
            'lodLevels': list(summary.get('lodLevels') or [0]),
            'hasAutoLod': (root / '.auto-lod.json').is_file(),
            'hasLodBackup': (root / '.auto-lod-backup.ini').is_file(),
            'restoreLodFirst': _newer_lod(root, meta),
            'totalMeshMb': round(total_mesh_bytes / 1048576, 1),
            'totalMeshGpuMb': round(total_mesh_gpu_bytes / 1048576, 1),
            'lod0Triangles': lod0_tris,
            'riskLevel': risk_level,
            'risks': risks,
        },
        'textureGroups': public_groups,
        'templateFlags': flags,
        'uvAnalysisMode': 'detailed' if include_uv_analysis else 'quick',
        'uvAnalysisElapsedMs': uv_analysis_elapsed if include_uv_analysis else 0.0,
        'uvAnalysisCacheHits': cache_hits,
        'uvAnalysisCacheMisses': cache_misses,
        'hasTextureBackup': has_backup,
        'textureBackupMb': round(backup_bytes / 1048576, 1),
        'hasAtlasRepackMeta': meta is not None,
        'atlasRepackMeta': meta,
    }


def _texture_layout(grp, bucket, tex):
    info = tex['info']
    ratio = grp['width'] // info['width']
    coords = ('srcX0', 'srcY0', 'srcX1', 'srcY1', 'dstX0', 'dstY0')
    placements = bucket['placements']
    if ratio != 1:
        if any(p[key] % ratio for p in placements for key in coords):
            raise ValueError('mixed-ratio')
        placements = [dict(p, **{key: p[key] // ratio for key in coords}) for p in placements]
    return placements, (info['width'], info['height']), (bucket['width'] // ratio, bucket['height'] // ratio)


def _block_safe(grp, bins):
    textures = {t['id']: t for t in grp['textures']}
    try:
        for bucket in bins:
            for tid in bucket['ids']:
                tex = textures[tid]
                layout = _texture_layout(grp, bucket, tex)
                if tex['info']['mips'] > max(layout[2]).bit_length() or not validate_block_layout(tex['path'], *layout):
                    return False
    except ValueError:
        return False
    return True


def _try_direct_bc7_decode(path: Path) -> Image.Image | None:
    """Decode BC7 DDS mip 0 directly via Pillow (bit-exact with texconv on real BC7).

    Returns ``None`` for non-BC7 codecs, D3D11 reserved mode-8 blocks, or any
    parse/decode error so the caller falls back to ``texconv``.
    """
    try:
        size = path.stat().st_size
        with path.open('rb') as stream:
            dds = _parse_dds_layout(stream, size)
            if dds.codec != 7 or not dds.mips:
                return None
            mip = dds.mips[0]
            w, h = mip.width, mip.height
            expected = dds.row_bytes(w) * ((h + 3) // 4)
            stream.seek(mip.offset)
            raw = stream.read(expected)
            if len(raw) != expected:
                return None
            # Fall back to texconv on D3D11 reserved mode-8 blocks (byte 0 == 0).
            if np.any(np.frombuffer(raw, dtype=np.uint8)[::16] == 0):
                return None
        im = Image.frombytes('RGBA', (w, h), raw, 'bcn', (7, 'BC7'))
        im.load()
        return im
    except (OSError, ValueError, _InvalidDDS):
        return None


def _encode_atlas(src, dst, layout, scale, samples, info, fmt, mips, texconv, overlay):
    placements, source_size, target_size = layout
    bc5 = info['is_bc5']
    with tempfile.TemporaryDirectory(prefix='eff_atlas_') as td:
        tmp = Path(td)
        # ASCII basenames on both sides of texconv, including for non-ASCII package names.
        def decode(path, stem):
            direct = _try_direct_bc7_decode(path)
            if direct is not None:
                return direct
            local = tmp / (stem + '.dds')
            shutil.copyfile(path, local)
            args = ['-ft', 'dds', '-dx10', '-m', '1', '-sx', '_unpacked',
                    '-f', texconv_png_decode_format(local), '-y', '-nologo', '-o', td, str(local)]
            cp = pc.run_tool(texconv, args, capture=True)
            if cp.returncode:
                raise RuntimeError(f'texconv decode failed: {src.name}: {cp.stdout[-300:]}')
            with Image.open(tmp / (stem + '_unpacked.dds')) as image:
                return image.convert('RGBA')

        with decode(src, 'input') as before:
            image = _remap_image_by_placements(before, placements, *source_size, *target_size, scale)
            pre = verify_pixels(before, image, placements, source_size, target_size, scale, samples,
                                encoded=False, overlay=overlay, overlay_on_failure=False, bc5=bc5)
            if not pre['ok']:
                raise AtlasSampleError(f'UV sampling error before encoding: {src.name}: {pre}')
        # Avoid PNG compression for the transient RGBA image. Keep the same
        # texconv colour handling and post-encode sample verification.
        image.save(tmp / 'target.tga')
        args = ['-f', fmt, '-dx10', '-m', str(mips), '-y', '-nologo', '-o', td]
        if fmt.endswith('_SRGB'):
            args.append('-srgbi')
        cp = pc.run_tool(texconv, [*args, str(tmp / 'target.tga')], capture=True)
        output = tmp / 'target.dds'
        if cp.returncode or not output.is_file():
            raise RuntimeError(f'texconv encode failed: {src.name}: {cp.stdout[-300:]}')
        with image, decode(output, 'check') as actual:
            post = verify_pixels(image, actual, placements, source_size, target_size, scale, samples,
                                 encoded=True, bc5=bc5, fmt=fmt)
            if not post['ok']:
                raise AtlasSampleError(f'UV sampling error after encoding: {src.name}: {post}')
        shutil.copyfile(output, dst)
        return post['maxError']


def _mesh_samples(uv, idx, assigned):
    # One centroid per chart plus deterministic vertex/edge samples.
    _, first = np.unique(assigned[idx[:, 0]], return_index=True)
    tri = idx[np.union1d(first, np.arange(0, len(idx), max(1, len(idx) // 512)))]
    points = uv[tri].astype(np.float64)
    ids = assigned[tri[:, 0]]
    return (np.column_stack((points.mean(axis=1), ids)), np.column_stack((points[:, 0], ids)),
            np.column_stack(((points[:, 0] + points[:, 1]) / 2, ids)))


def _direct_samples(root, group, owners):
    points = []
    for rel in group['meshRels']:
        uv, idx = _read_mesh_uv0_indices(root / rel)
        points.extend(_mesh_samples(uv, idx, owners[rel]))
    samples = np.vstack(points)
    samples[:, 2] = 0  # one whole canvas; normalized coordinates never move
    return samples


def _validate_shared_resize(item, local_source, encoded, texconv, samples, *, tail_savings):
    """Compare the encoded whole-image resize against the same filter before BC compression."""
    target = (item['targetWidth'], item['targetHeight'])
    fmt = item['format']
    with tempfile.TemporaryDirectory(prefix='eff_ref_') as td:
        ref = Path(td) / 'image.dds'
        pixel_format = 'R8G8B8A8_UNORM_SRGB' if fmt.endswith('_SRGB') else 'R8G8B8A8_UNORM'
        args = ['-f', pixel_format, '-dx10', '-w', str(target[0]), '-h', str(target[1]),
                '-m', '1', '-y', '-nologo', '-o', td, str(local_source)]
        cp = pc.run_tool(texconv, args, capture=True)
        if cp.returncode or not ref.is_file():
            raise RuntimeError(f"Reference resize failed: {item['relPath']}: {cp.stdout[-300:]}")
        placement = dict(srcX0=0, srcY0=0, srcX1=target[0], srcY1=target[1], dstX0=0, dstY0=0)
        with Image.open(ref) as before, Image.open(encoded) as after:
            check = verify_pixels(before, after, [placement], target, target, 1.0, samples,
                                  encoded=True, bc5=item['targetCodec'] == 'bc5', fmt=fmt)
        if check['ok'] or not tail_savings or item['codec'] != 'bc7' or item['mips'] != 1:
            return check
        # In a capped group already saving bytes via a native mip, a 2:1 resize
        # from BC7 to RGBA8 costs exactly the original top level. Keep the actual
        # pre-compression reference instead of accepting a bad BC7 approximation.
        # Never discard stored levels, defeat explicit full or grow a single map.
        if item['mipPolicy'] == 'full' or ref.stat().st_size > item['beforeBytes']:
            return check
        info = read_dds_info(ref)
        expected = 29 if fmt.endswith('_SRGB') else 28
        if (not info or not info['eff_supported'] or info['dxgi'] != expected or info['mips'] != 1
                or (info['width'], info['height']) != target):
            raise ValueError(f"Invalid uncompressed resize reference: {item['relPath']}")
        ref.replace(encoded)
        return {'ok': True, 'format': 'rgba8', 'maxError': 0.0, 'samples': check['samples'],
                'rejectedEncoding': check, 'mipCount': 1}


def _remap_meshes(root, grp, bucket, owners, records, sections, runtime):
    samples = []
    updates = []
    placements = bucket['placements']
    for rel in bucket['meshes']:
        author = _read_format3_mesh_snapshot(runtime['eiem_format'], root / rel)
        if author['coordinate'] != 'unity-y-up-left-handed':
            raise ValueError('Unsupported mesh coordinate system')
        uv = np.asarray(author['uvs'][0], dtype=np.float32).reshape(-1, 2)
        idx = np.asarray(author['indices'], dtype=np.int64).reshape(-1, 3)
        own = owners[rel]
        mapped = _remap_uv0_array(uv, idx, placements, grp['width'], grp['height'],
                                  bucket['width'], bucket['height'], bucket['scale'], owners=own)
        if not np.isfinite(mapped).all() or mapped.min() < 0 or mapped.max() > 1:
            raise AtlasSampleError('UV mapping out of bounds')
        author['uvs'][0] = mapped.reshape(-1).tolist()
        rec = records[rel]
        part = author.get('part')
        if part not in rec['partIds']:
            part = rec['partIds'][0]
        updates.append({'rel': rel, 'partId': part, 'meshId': rec['meshId'],
                        'material': _kv(sections[part], 'material'), 'targetPath': rec['targetPath'],
                        'targetAsset': rec['targetAsset'], 'author': author})
        samples.extend(_mesh_samples(uv, idx, _placement_indices(uv, idx, placements, own)))
    return updates, np.vstack(samples)


def _write_layout(root, grp, bins, cinfo, records, sections, runtime, streams, mip_policy, tier, compress, data_root):
    tex = {t['id']: t for t in grp['textures']}
    updated = []
    errors = []
    created = []
    raw_count = 0
    texconv = None
    with tempfile.TemporaryDirectory(prefix='eff_bin_', dir=root.parent) as td:
        tmp = Path(td)
        by_name = {s.name: s for s in sections}
        linear = parse_ini_texture_linear_map(root)
        for i, bucket in enumerate(bins):
            meshes, samples = _remap_meshes(root, grp, bucket, cinfo['owners'], records, by_name, runtime)
            updated.extend(meshes)
            # A sample failure rejects the whole group. Try linear maps before
            # encoding sRGB variants, but keep published paths in original order.
            bucket_jobs = []
            for tid in sorted(bucket['ids'], key=lambda k: (tex[k]['info']['is_srgb'], k)):
                item = tex[tid]
                info, src = item['info'], item['path']
                layout = _texture_layout(grp, bucket, item)
                tw, th = layout[2]
                idx = len(created) + len(bucket_jobs)
                dest = tmp / f'{idx}.dds'
                overlay = tmp / f'{idx}.png'
                mips, raw = _atlas_mips(info, tw, th, bucket.get('raw', False), mip_policy,
                                        streams.get(item['rel'].casefold()))
                if not raw:
                    if tier == 'strict':
                        raise ValueError('mip-alignment')
                    if texconv is None:
                        texconv = find_texconv(data_root or default_data_root())
                    if not texconv:
                        raise FileNotFoundError('texconv.exe not found')
                bucket_jobs.append((tid, item, info, src, layout, tw, th, dest, overlay, mips, raw))

            def _run_bucket_job(job):
                tid, item, info, src, layout, tw, th, dest, overlay, mips, raw = job
                if raw:
                    move_blocks(src, dest, *layout, samples=samples)
                    check = overlay_raw(src, dest, *layout, samples, overlay, bc5=info['is_bc5'])
                    if not check['ok'] or check.get('sampleMismatches'):
                        raise AtlasSampleError(f'Raw atlas sample mismatch: {src.name}')
                    err = None
                    is_raw = True
                else:
                    codec = _target_codec(info, compress)
                    fmt, _ = _texconv_format(codec, _encoded_srgb(item['rel'].casefold(), info, linear, codec))
                    err = _encode_atlas(src, dest, layout, bucket['scale'], samples, info, fmt,
                                        mips, texconv, overlay)
                    is_raw = False
                result = read_dds_info(dest)
                if not result or not result['eff_supported'] or (result['width'], result['height'], result['mips']) != (tw, th, mips):
                    raise ValueError(f"Incorrect atlas size, format or mip count: {item['rel']}")
                return dest, i, tid, overlay, err, is_raw

            if len(bucket_jobs) > 1:
                workers = max(1, min(4, os.cpu_count() or 1, len(bucket_jobs)))
                with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
                    job_results = list(ex.map(_run_bucket_job, bucket_jobs))
            else:
                job_results = [_run_bucket_job(j) for j in bucket_jobs]
            for dest, bi, tid, overlay, err, is_raw in job_results:
                if is_raw:
                    raw_count += 1
                else:
                    errors.append(err)
                created.append((dest, bi, tid, overlay))
        # bind_bins writes material envelopes. Do not create even a single clone
        # until *all* maps in all bins have passed. Subsequent errors are fatal.
        paths = bind_bins(root, sections, bins, records, tex)
        for mesh in updated:
            mesh['material'] = _kv(by_name[mesh['partId']], 'material')
        audit = root / '.studio-tex-audit'
        audit.mkdir(exist_ok=True)
        overlays = []
        created.sort(key=lambda entry: (entry[1], entry[2]))
        for i, (dest, bucket_index, tid, overlay) in enumerate(created):
            target = root / paths[bucket_index][tid]
            target.parent.mkdir(parents=True, exist_ok=True)
            dest.replace(target)
            out = audit / f"{grp['groupId']}-{i}.png"
            overlay.replace(out)
            overlays.append(out.relative_to(root).as_posix())
    return updated, [rel for bucket in paths for rel in bucket.values()], overlays, max(errors, default=0), raw_count


def _native_flags(runtime, source, sections, data_root):
    targets = sorted({(_kv(sec, 'source.path'), _kv(sec, 'source.asset')) for sec in sections
                      if sec.name.startswith('Texture') and _kv(sec, 'dds') and _kv(sec, 'source.path')})
    if not targets or not source or not runtime:
        return {}
    if runtime['uses_wine']:
        with tempfile.TemporaryDirectory(prefix='eff_templates_') as td:
            return _run_native_pack_job({
                'toolsDir': str(runtime['tools_dir']), 'addonDir': str(runtime['addon_dir']),
                'sourcePackage': str(source), 'textureTargets': targets,
            }, Path(td), data_root=data_root)['flags']
    from studio.pipeline.blender.lod_native_pack import texture_template_flags
    module = runtime['nativepack']['author_source']
    return texture_template_flags(module.AuthorSource(source, module.AuthorCore(runtime['core_dll'])), targets)


def _atlas_mips(info, width, height, raw, policy, streams):
    # Auto may fill a chain during a necessary encode, never initiate a lossy
    # encode just to add levels. An explicit full request still takes precedence.
    existing = info['mips']
    if raw and policy != 'full':
        return existing, True
    count = resolve_mip_plan(width=width, height=height, existing_mips=existing,
                             mip_policy=policy, source_streams=streams)['mipCount']
    return count, raw and count == existing


def _project_atlas(group, target, inventory, streams, tier, mip_policy, compress_rgba):
    if not target:
        return None
    after = 0
    raw = target['rawBlocks']
    all_raw = raw
    for b in target['bins']:
        for path in b['paths']:
            info = inventory.get(path)
            if not info:
                return None
            ratio = group['width'] // info['width']
            w, h = b['width'] // ratio, b['height'] // ratio
            mips, original_blocks = _atlas_mips(info, w, h, raw, 'keep' if tier == 'strict' else mip_policy,
                                                streams.get(path.casefold()))
            all_raw &= original_blocks
            codec = info['codec'] if original_blocks else _target_codec(info, compress_rgba)
            after += (128 if original_blocks and not info['dxgi'] else 148) + _mip_bytes(w, h, mips, codec)
    before = sum(inventory[p]['size'] for p in group['texturePaths'])
    if after >= before:
        return None
    return before, after, all_raw


def estimate_package_plan(
    root,
    inspection,
    *,
    mip_policy='auto',
    compress_rgba=True,
    data_root=None,
    sections=None,
    linear_map=None,
    dds_inventory=None,
    graph=None,
):
    """Combine disjoint DDS targets once. Unanalyzed UV groups get no speculative atlas credit."""
    root = Path(root).resolve()
    if sections is None:
        _, sections, _ = _read_ini(_package_ini_path(root))
    if graph is None:
        graph = analyze_graph(root, sections)
    flags = inspection.get('templateFlags', {})
    streams = source_template_streaming(root, sections, template_flags=flags)
    groups = inspection['textureGroups']
    inventory = {}
    for g in groups:
        for path in g['texturePaths']:
            if not _inside(root, path):
                continue
            if dds_inventory is not None and path in dds_inventory:
                inventory[path] = dds_inventory[path]
            elif dds_inventory is not None and path.casefold() in dds_inventory:
                inventory[path] = dds_inventory[path.casefold()]
            else:
                inventory[path] = read_dds_info(root / path)
    exact = {r['path'].casefold(): int(r['eligibleBytes']) for r in inspection.get('exactTextures', [])
             if r.get('eligibleBytes')}
    estimates = {}
    declared = {p.casefold() for p in inventory}
    ignored = {p.relative_to(root).as_posix().casefold() for p in (root / 'textures').rglob('*.dds')
               if p.relative_to(root).as_posix().casefold() not in declared}
    for tier in TIER_MAX_DIM:
        used = set(ignored)
        before = after = candidates = 0
        for group in groups:
            target = (group.get('targets') or {}).get(tier)
            projected = _project_atlas(group, target, inventory, streams, tier, mip_policy, compress_rgba)
            if projected:
                before += projected[0]
                after += projected[1]
                used.update(p.casefold() for p in group['texturePaths'])
                candidates += len(group['texturePaths'])
        if tier != 'original':
            for path, info in inventory.items():
                key = path.casefold()
                if info and key not in used and key in exact:
                    before += info['size']
                    after += info['size'] - exact[key]
                    used.add(key)
                    candidates += 1
        direct = plan_direct_textures(root, tier=tier, mip_policy=mip_policy, compress_rgba=compress_rgba,
                                      skip_rel_paths=used, data_root=data_root, graph=graph, template_flags=flags,
                                      sections=sections, linear_map=linear_map, dds_inventory=dds_inventory)
        for row in direct['textures']:
            before += row['beforeBytes']
            after += row['estAfterBytes']
            candidates += 1
        estimates[tier] = {'beforeMb': round(before / 1048576, 2), 'afterMb': round(after / 1048576, 2),
                           'savedMb': round((before - after) / 1048576, 2), 'candidates': candidates}
    return estimates


def _newer_lod(root: Path, meta: dict | None) -> bool:
    return bool(meta and meta.get('repackedMeshes') and (root / '.auto-lod-backup.ini').exists()
                and meta.get('lodRevision') != _stat_token(root / '.auto-lod.json'))


def _check_lod_order(root: Path) -> None:
    # LOD generation following a UV rewrite uses the new layout as its source.
    # Restoring the old DDS alone would silently invalidate those later meshes.
    if _newer_lod(root, _read_tex_opt_meta(root)):
        raise ValueError('Restore the newer Auto-LOD generation before changing or reverting this atlas')


def optimize_package_textures(
    package_dir: Path | str,
    *,
    mode: str = 'smart',
    max_dim: int = 4096,
    mip_policy: str | None = None,
    generate_mips: bool | None = None,
    compress_rgba: bool = True,
    backup: bool = True,
    group_ids: list[str] | None = None,
    explicit_source: Path | str | None = None,
    data_root: Path | None = None,
    resource_root: Path | None = None,
    progress_cb: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Optimize one package. No live files are written until every gate passes."""
    t0 = time.perf_counter()
    root = Path(package_dir).absolute()
    tier = mode if mode in ('exact', 'downscale') else normalize_tier(mode)
    policy = normalize_mip_policy(mip_policy or ('auto' if generate_mips is None else 'full' if generate_mips else 'keep'))
    if tier in ('strict', 'exact', 'original'):
        policy = 'keep'
    data_root = data_root or default_data_root()
    resource_root = resource_root or default_resource_root()
    reasons = set()
    audit = {'verifiedGroups': 0, 'overlays': [], 'maxError': 0.0, 'blockCopies': 0}
    result = {'packageDir': str(root), 'mode': tier, 'mipPolicy': policy, 'optimized': 0,
              'repackedGroups': 0, 'repackedTextures': 0, 'repackedMeshes': 0,
              'repackedTexturePaths': [], 'changedPaths': [], 'savedBytes': 0,
              'beforeMb': 0.0, 'afterMb': 0.0, 'savedMb': 0.0, 'skipReasons': [],
              'validation': 'NO_CHANGES_NEEDED', 'audit': audit}

    def emit(stage, message, percent):
        if progress_cb:
            progress_cb({'stage': stage, 'message': message, 'percent': percent})

    if tier == 'original' or group_ids == []:
        return result
    _check_lod_order(root)
    # Read-only pre-check when there is no backup to restore: avoids copying an
    # entire package into a staging directory just to return NO_CHANGES_NEEDED.
    pre_restore = group_ids is None and tier != 'exact'
    if not (pre_restore and (root / TEX_BACKUP_DIR).is_dir()):
        ro_ini = _package_ini_path(root)
        _, ro_sections, _ = _read_ini(ro_ini)
        ro_index = {s.name: s for s in ro_sections}
        if 'Mod' not in ro_index or _kv(ro_index['Mod'], 'format') != '3':
            raise ValueError(f'Package {root.name} is not an EFF Format 3 mod')
        if len(ro_index) != len(ro_sections):
            raise ValueError('Duplicate INI section in package')
        ro_exact = package_exact_textures(root, ro_ini)['textures'] if tier != 'downscale' else None
        ro_groups, _ro_records, ro_summary = _discover_texture_groups(
            root, ro_sections, detailed=ro_exact is not None, exact_rows=ro_exact,
            allow_split=not (root / '.auto-lod-backup.ini').exists(),
        )
        ro_selected = set(group_ids) if group_ids is not None else None
        if ro_selected is not None and not ro_selected.issubset(g['groupId'] for g in ro_groups):
            raise ValueError('Unknown or outdated UV group; refresh the texture analysis')
        ro_allowed = {p.casefold() for g in ro_groups if ro_selected is None or g['groupId'] in ro_selected for p in g['texturePaths']}
        ro_has_exact = bool(ro_exact and any(r['eligibleBytes'] and r['path'].casefold() in ro_allowed for r in ro_exact))
        ro_has_atlas = tier not in ('downscale', 'exact') and any(
            (ro_selected is None or g['groupId'] in ro_selected) and not g['wrapUnsafe'] and max(g['width'], g['height']) >= 1024
            for g in ro_groups
        )
        ro_has_direct = False
        if tier not in ('strict', 'exact') and not ro_has_exact and not ro_has_atlas:
            ro_tex_paths = {item['rel']: item['info'] for item in ro_summary['texById'].values()}
            ro_excl = {p.casefold() for p in ro_tex_paths} - ro_allowed
            ro_excl.update(
                p.relative_to(root).as_posix().casefold() for p in (root / 'textures').rglob('*.dds')
                if p.relative_to(root).as_posix().casefold() not in ro_allowed
            )
            ro_plan = plan_direct_textures(
                root, tier=None if tier == 'downscale' else tier,
                max_dim=max_dim if tier == 'downscale' else None, mip_policy=policy, compress_rgba=compress_rgba,
                skip_rel_paths=ro_excl, tool_root=data_root, graph=ro_summary['graph'],
                explicit_source=explicit_source, data_root=data_root, resource_root=resource_root,
                sections=ro_sections,
            )
            ro_has_direct = bool(ro_plan.get('textures'))
            if not ro_has_direct:
                ro_reasons = set()
                for g in ro_groups:
                    if ro_selected is None or g['groupId'] in ro_selected:
                        ro_reasons.update(g['skipReasons'])
                ro_reasons.update(
                    reason.removeprefix('blocked:') for reason in (ro_plan.get('skippedReasons') or {}).values()
                    if reason not in ('no-change', 'skipped-by-caller')
                )
                result['skipReasons'] = sorted(ro_reasons)
                result['maxDim'] = max_dim if tier == 'downscale' else TIER_MAX_DIM.get(tier, 0)
                emit('done', 'No safe texture changes', 100)
                return result
        if not ro_has_exact and not ro_has_atlas and not ro_has_direct:
            result['maxDim'] = max_dim if tier == 'downscale' else TIER_MAX_DIM.get(tier, 0)
            emit('done', 'No safe texture changes', 100)
            return result
    emit('init', 'Staging texture resources', 1)
    # Partial selections must not roll back unrelated groups to an old generation.
    keep_backup = backup or (root / TEX_BACKUP_DIR).is_dir()
    with TextureTransaction(root, backup=keep_backup, restore_original=pre_restore) as tx:
        stage = tx.stage
        ini = _package_ini_path(stage)
        header, sections, crlf = _read_ini(ini)
        index = {s.name: s for s in sections}
        if 'Mod' not in index or _kv(index['Mod'], 'format') != '3':
            raise ValueError(f'Package {root.name} is not an EFF Format 3 mod')
        if len(index) != len(sections):
            raise ValueError('Duplicate INI section in package')
        mod_id = _kv(index['Mod'], 'id') or root.name
        exact_rows = package_exact_textures(stage, ini)['textures'] if tier != 'downscale' else None
        groups, records, summary = _discover_texture_groups(stage, sections, detailed=exact_rows is not None,
                                                            exact_rows=exact_rows,
                                                            allow_split=not (root / '.auto-lod-backup.ini').exists())
        graph = summary['graph']
        selected = set(group_ids) if group_ids is not None else None
        if selected is not None and not selected.issubset(g['groupId'] for g in groups):
            raise ValueError('Unknown or outdated UV group; refresh the texture analysis')
        allowed = {p.casefold() for g in groups if selected is None or g['groupId'] in selected for p in g['texturePaths']}
        tex_paths = {item['rel']: item['info'] for item in summary['texById'].values()}
        excluded = {p.casefold() for p in tex_paths} - allowed
        baseline = sum(t['size'] for t in tex_paths.values())
        updates = []
        repacked = set()
        runtime = source = None
        flags = {}
        streams = {}
        eligible = []
        shared_resizes = {}
        if tier not in ('downscale', 'exact'):
            for g in groups:
                if selected is not None and g['groupId'] not in selected:
                    continue
                reasons.update(g['skipReasons'])
                if not g['wrapUnsafe'] and max(g['width'], g['height']) >= 1024:
                    eligible.append(g)
        needs_flags = policy == 'auto' and any(t['mips'] < t['full_mips'] for t in tex_paths.values())
        if eligible or needs_flags:
            source, _actor = resolve_official_source_for_package(
                root, sections, explicit_source=explicit_source, data_root=data_root, resource_root=resource_root)
            if source is not None:
                try:
                    runtime = _load_eff_authoring_runtime(data_root)
                except (FileNotFoundError, ImportError):
                    reasons.add('author-unavailable')
            if runtime is None and eligible:
                reasons.add('author-unavailable')
            if needs_flags and runtime:
                try:
                    flags = _native_flags(runtime, source, sections, data_root)
                except (OSError, RuntimeError):
                    reasons.add('author-unavailable')
                streams = source_template_streaming(stage, sections, template_flags=flags)
        if runtime:
            for n, group in enumerate(eligible):
                emit('analyze', group['label'], 5 + 65 * n // len(eligible))
                cinfo = _extract_uv_clusters_from_meshes(stage, group['meshRels'], runtime['eiem_format'], use_backup=False)
                if cinfo['wrapUnsafe'] or (cinfo.get('border') and group['repeat']):
                    reasons.add('uv-wrap')
                    continue
                plans = _plans(group, cinfo, records, graph, tiers=[tier])
                bins = plans.get(tier)
                if not bins:
                    if (tier in _CAPS and not (tier == '4k' and group['protected'])
                            and _prefer_direct_resize(group, _CAPS[tier])):
                        samples = _direct_samples(stage, group, cinfo['owners'])
                        for path in group['texturePaths']:
                            shared_resizes[path.casefold()] = (group, samples)
                        continue
                    if not group['splittable'] and group['meshCount'] > 1:
                        reasons.add('shared-material')
                    reasons.add('mip-alignment' if tier == 'strict' and plans.get('smart') else 'no-fit')
                    continue
                target = _public_layout(group, bins)
                if not _project_atlas(group, target, tex_paths, streams, tier, policy, compress_rgba):
                    reasons.add('no-savings')
                    continue
                try:
                    new_meshes, paths, overlays, error, raw_count = _write_layout(
                        stage, group, bins, cinfo, records, sections, runtime, streams, policy, tier, compress_rgba, data_root)
                except AtlasSampleError as exc:
                    # The rejected group still refers to its original DDS files.
                    # Neither the exact nor the direct pass may rewrite them.
                    excluded.update(p.casefold() for p in group['texturePaths'])
                    reasons.add('unsafe-sampling')
                    audit.setdefault('rejectedGroups', []).append({
                        'groupId': group['groupId'], 'label': group['label'], 'reason': str(exc),
                    })
                    continue
                updates.extend(new_meshes)
                repacked.update(paths)
                audit['overlays'].extend(overlays)
                audit['maxError'] = max(audit['maxError'], error)
                audit['blockCopies'] += raw_count
                audit['verifiedGroups'] += 1
        if repacked and any(s.name not in index for s in sections):
            _write_ini(ini, header, sections, crlf)
        result.update(repackedGroups=audit['verifiedGroups'], repackedTextures=len(repacked),
                      repackedMeshes=len(updates), repackedTexturePaths=sorted(repacked))
        excluded.update(p.casefold() for p in repacked)
        if tier != 'downscale':
            candidates = {row['path'].casefold() for row in exact_rows if row['eligibleBytes']}
            candidates = (candidates & allowed) - excluded
            if candidates:
                emit('textures', 'Compacting identical DDS blocks', 73)
                exact = package_exact_textures(
                    stage, ini, apply=True, allowed_paths=candidates, precomputed_rows=exact_rows,
                )
                result['optimized'] = exact['optimized']
                result['textures'] = exact['textures']
                result['changedPaths'].extend(r['path'] for r in exact['textures'])
                excluded.update(candidates)
        if tier not in ('strict', 'exact'):
            emit('textures', 'Applying texture and mip policy', 79)
            # Only declared DDS inputs can have a proven sampling contract.
            excluded.update(p.relative_to(stage).as_posix().casefold() for p in (stage / 'textures').rglob('*.dds')
                            if p.relative_to(stage).as_posix().casefold() not in allowed)
            plan = plan_direct_textures(stage, tier=None if tier == 'downscale' else tier,
                max_dim=max_dim if tier == 'downscale' else None, mip_policy=policy, compress_rgba=compress_rgba,
                skip_rel_paths=excluded, tool_root=data_root, template_flags=flags, graph=graph,
                explicit_source=source, data_root=data_root, resource_root=resource_root)
            tail_groups = set()
            for item in plan['textures']:
                path = item['relPath']
                if item['sourceMip']:
                    audit.setdefault('reusedMips', {})[path] = item['sourceMip']
                    if shared := shared_resizes.get(path.casefold()):
                        tail_groups.add(shared[0]['groupId'])

            def validate_resize(item, src, dst, tool):
                shared = shared_resizes.get(item['relPath'].casefold())
                if shared:
                    return _validate_shared_resize(item, src, dst, tool, shared[1],
                                                   tail_savings=shared[0]['groupId'] in tail_groups)
                return None

            direct = apply_direct_textures(plan, validate_resize=validate_resize if shared_resizes else None)
            for path, check in direct.get('resizeChecks', {}).items():
                group, _ = shared_resizes[path.casefold()]
                audit.setdefault('resizeChecks', {})[path] = check
                if check['ok']:
                    audit['maxError'] = max(audit['maxError'], check['maxError'])
                else:
                    reasons.add('unsafe-sampling')
                    audit.setdefault('rejectedGroups', []).append({
                        'groupId': group['groupId'], 'label': path,
                        'reason': f"Resize encoding exceeded sampling limits: {check}",
                    })
            if direct.get('failed'):
                raise RuntimeError('; '.join(direct['errors']))
            result['optimized'] += direct['optimized']
            result['changedPaths'].extend(direct.get('changedPaths', []))
            reasons.update(reason.removeprefix('blocked:') for reason in direct.get('skippedReasons', {}).values()
                           if reason not in ('no-change', 'skipped-by-caller'))
        result['skipReasons'] = sorted(reasons)
        result['changedPaths'].extend(sorted(repacked))
        result['maxDim'] = max_dim if tier == 'downscale' else TIER_MAX_DIM.get(tier, 0)
        if updates:
            emit('meshes', 'Writing and validating Format 3 atlas meshes', 91)
            expected = {item['rel']: (np.asarray(item['author']['uvs'][0], dtype=np.float32).reshape(-1, 2),
                                      np.asarray(item['author']['indices'], dtype=np.uint32).reshape(-1, 3))
                        for item in updates}
            result['validation'] = _rewrite_meshes_format3(stage, mod_id, updates, source, runtime, data_root)
            for rel, (uv, indices) in expected.items():
                written, tri = _read_mesh_uv0_indices(stage / rel)
                if not np.array_equal(tri, indices) or not np.array_equal(uv, written):
                    raise ValueError(f'Authored UV or topology mismatch: {rel}')
        elif result['optimized']:
            # No resource identities change on the exact or direct path.
            result['validation'] = 'DDS_ONLY'
        else:
            emit('done', 'No safe texture changes', 100)
            if audit.get('rejectedGroups'):
                result['validation'] = 'NOT_APPLIED'
            return result
        after = sum((stage / p).stat().st_size for p in set(tex_paths) | repacked)
        result.update(beforeMb=round(baseline / 1048576, 2), afterMb=round(after / 1048576, 2),
                      savedBytes=baseline - after, savedMb=round((baseline - after) / 1048576, 2),
                      elapsedMs=round((time.perf_counter() - t0) * 1000, 1))
        meta = {k: v for k, v in result.items() if k not in ('textures', 'packageDir')}
        if tier == 'exact' or selected is not None:
            previous = _read_tex_opt_meta(root) or {}
            meta['repackedMeshes'] = max(len(updates), int(previous.get('repackedMeshes', 0)))
        meta.update(version=2, lodRevision=_stat_token(root / '.auto-lod.json'), maxDim=max_dim if tier == 'downscale' else TIER_MAX_DIM.get(tier, 0),
                    optimizedAt=time.strftime('%Y-%m-%d %H:%M:%S'))
        (stage / TEX_OPT_META_FILE).write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding='utf-8')
        emit('validate', 'Installing verified texture resources', 98)
        committed = tx.commit()
        if committed.get('cleanupWarning'):
            result['cleanupWarning'] = committed['cleanupWarning']
    emit('done', 'Texture optimization completed', 100)
    return result


def revert_package_textures(package_dir: Path | str) -> dict[str, Any]:
    """Restore original DDS textures and ``.effres`` meshes from ``.studio-tex-backup/``."""
    root = Path(package_dir).resolve()
    bdir = root / TEX_BACKUP_DIR
    legacy_bdir = root / '.orig_textures_backup'
    if not bdir.is_dir() and not (root / '.studio-tex-journal').is_dir():
        if legacy_bdir.is_dir():
            from studio.core.texture_optimizer import restore_texture_backups

            legacy = restore_texture_backups([root])
            return {
                'packageDir': str(root),
                'reverted': bool(legacy.get('restored_files')),
                'restoredFiles': int(legacy.get('restored_files') or 0),
                'valid': True,
                'validation': 'legacy backup restored',
            }
        raise FileNotFoundError(f'No texture backup found in {root}')
    _check_lod_order(root)
    restored = revert_transaction(root)
    if legacy_bdir.is_dir():
        from studio.core.texture_optimizer import restore_texture_backups

        legacy = restore_texture_backups([root])
        restored += int(legacy.get('restored_files') or 0)
    return {
        'packageDir': str(root),
        'reverted': True,
        'restoredFiles': restored,
        'valid': True,
        'validation': 'Original files restored',
    }

def clear_texture_backup(package_dir: Path | str) -> dict[str, Any]:
    """Delete ``.studio-tex-backup/`` to reclaim disk space while keeping optimized files."""
    root = Path(package_dir).resolve()
    freed_bytes = clear_transaction_backup(root)
    return {'packageDir': str(root), 'cleared': True, 'freedMb': round(freed_bytes / 1048576, 1)}
