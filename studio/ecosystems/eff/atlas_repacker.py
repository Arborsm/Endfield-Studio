"""EFF Format 3 Mod Health Inspector & UV Atlas Repacker.

Provides:
1. ``inspect_package_optimization`` — unified VRAM/renderer/mesh health metrics,
   shared-UV texture group discovery, exact triangle-raster occupancy, and
   lossless / tight-4K packing estimates.
2. ``optimize_package_textures`` — three optimization modes:
   - ``lossless``: 1:1 pixel-exact UV island repacking (no scaling) via
     topological UV-chart extraction + overlap-only clustering + bitmap contour
     packing, with edge dilation and optional mipmap chain generation.
   - ``tight4k``: bitmap contour packing + maximum uniform scale factor to fit
     within ``max_dim x max_dim`` (default 4096x4096) with Lanczos resampling +
     edge dilation.
   - ``downscale``: direct hardware resize/compression via ``texture_optimizer``.
3. ``revert_package_textures`` / ``clear_texture_backup`` — optional backup
   management in ``.studio-tex-backup/`` + ``.studio-tex-opt.json``.

CRITICAL INVARIANTS (verified against EFF Format 3 & texconv):
- texconv PNG y=0 maps directly to EFFMESH uv0.y=0.0 (NO 1-v flip!).
- EFFMESH uvs[0] is a flat float list of length 2*vertex_count.
- Never rotate UV islands (preserves tangent-space normal maps & hair anisotropy).
- Always remap all textures & all meshes (including LOD0..3) sharing a UV group
  atomically using the exact same island displacement mapping.
- Skip groups with out-of-range repeating UVs (< -0.01 or > 1.01) or materials
  using ``texture_scale.*`` / ``texture_offset.*`` (``wrapUnsafe: true``).
"""
from __future__ import annotations

import concurrent.futures
import ctypes
import hashlib
import json
import os
import re
import shutil
import struct
import tempfile
import time
from collections import defaultdict
from pathlib import Path
from typing import Any, Callable

import numpy as np
from PIL import Image, ImageDraw

from studio import platform_compat as pc
from studio.core.effmesh_io import unwrap_effmesh_bytes
from studio.core.effres import EffresError, read_mesh_resource_meta
from studio.core.texture_optimizer import (
    DXGI_BC5_SNORM,
    DXGI_BC5_UNORM,
    DXGI_BC7_UNORM,
    DXGI_BC7_UNORM_SRGB,
    find_texconv,
    optimize_eff_packages,
    parse_ini_texture_linear_map,
    read_dds_info,
    texconv_png_decode_format,
)
from studio.ecosystems.eff.exact_texture_opt import package_exact_textures
from studio.ecosystems.eff.package_budget import package_budget
from studio.ecosystems.eff.lod_generator import (
    _encode_effmesh_v7,
    _export_typed_meshes_chunked,
    _kv,
    _load_assets_dll,
    _load_eff_authoring_runtime,
    _package_ini_path,
    _read_format3_mesh_snapshot,
    resolve_official_source_for_package,
    validate_package_manifest,
)
from studio.paths import data_root as default_data_root
from studio.paths import Work
from studio.paths import resource_root as default_resource_root
from studio.pipeline.efmi.vanilla_base import _Section, _read_ini

TEX_BACKUP_DIR = '.studio-tex-backup'
TEX_OPT_META_FILE = '.studio-tex-opt.json'

_RASTER_GRID = 512
_UV_ANALYSIS_CACHE_VERSION = 1
_SAFE_UV_MIN = -0.01
_SAFE_UV_MAX = 1.01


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


def _backup_source_path(root: Path, rel: str) -> Path:
    bpath = root / TEX_BACKUP_DIR / rel
    if bpath.is_file():
        return bpath
    return root / rel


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


def _save_backup_file(root: Path, rel: str) -> bool:
    src = root / rel
    if not src.is_file():
        return False
    dst = root / TEX_BACKUP_DIR / rel
    if dst.is_file():
        return False
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    return True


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


def _texconv_format_for_dds(
    dds_path: Path,
    rel_posix: str,
    info: dict[str, Any],
    linear_map: dict[str, bool],
) -> str:
    low = rel_posix.lower()
    if info['is_bc5'] or info['dxgi'] in (DXGI_BC5_UNORM, DXGI_BC5_SNORM):
        return 'BC5_UNORM'
    if low in linear_map:
        return 'BC7_UNORM' if linear_map[low] else 'BC7_UNORM_SRGB'
    if info['is_srgb'] or info['dxgi'] == DXGI_BC7_UNORM_SRGB:
        return 'BC7_UNORM_SRGB'
    if info['dxgi'] == DXGI_BC7_UNORM:
        return 'BC7_UNORM'
    if re.search(
        r'(?:normal|_n\.|_hn\.|lightmap|_p\.|_m\.|emissive|emission)',
        dds_path.name,
        re.IGNORECASE,
    ):
        return 'BC7_UNORM'
    return 'BC7_UNORM_SRGB' if info['is_srgb'] else 'BC7_UNORM'


def _discover_texture_groups(
    root: Path,
    sections: list[_Section],
    *,
    use_backup: bool = False,
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]], dict[str, Any]]:
    """Build texture inventory, Replace/Part/Mesh graph, and shared-UV groups."""
    sec_by_name = {s.name: s for s in sections}

    tex_by_id: dict[str, dict[str, Any]] = {}
    for sec in sections:
        if not sec.name.startswith('Texture'):
            continue
        dds_rel = _kv(sec, 'dds').replace('\\', '/')
        if not dds_rel:
            continue
        dds_path = _backup_source_path(root, dds_rel) if use_backup else (root / dds_rel)
        info = read_dds_info(dds_path) if dds_path.is_file() else None
        if not info:
            continue
        tex_by_id[sec.name] = {
            'id': sec.name,
            'rel': dds_rel,
            'path': dds_path,
            'info': info,
            'linear': _kv(sec, 'linear').lower() == 'true',
            'wrap': _kv(sec, 'wrap'),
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
        if not mesh_rel or not (root / mesh_rel).is_file():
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

    for rec in mesh_records.values():
        tids = sorted(rec['textureIds'])
        if len(tids) <= 1:
            continue
        max_dim = max(max(tex_by_id[t]['info']['width'], tex_by_id[t]['info']['height']) for t in tids)
        eligible = [
            t
            for t in tids
            if not (max_dim >= 512 and max(tex_by_id[t]['info']['width'], tex_by_id[t]['info']['height']) <= 128)
        ]
        for t in eligible[1:]:
            _union(eligible[0], t)

    raw_groups: dict[str, dict[str, Any]] = {}
    for tid in tex_by_id:
        r = _find(tid)
        grp = raw_groups.setdefault(
            r,
            {
                'rootId': r,
                'textureIds': [],
                'meshRels': set(),
                'wrapUnsafe': False,
            },
        )
        grp['textureIds'].append(tid)

    for mesh_rel, rec in mesh_records.items():
        tids = sorted(rec['textureIds'])
        if not tids:
            continue
        max_dim = max(max(tex_by_id[t]['info']['width'], tex_by_id[t]['info']['height']) for t in tids)
        eligible = [
            t
            for t in tids
            if not (max_dim >= 512 and max(tex_by_id[t]['info']['width'], tex_by_id[t]['info']['height']) <= 128)
        ]
        target_list = eligible or tids
        r = _find(target_list[0])
        grp = raw_groups[r]
        grp['meshRels'].add(mesh_rel)
        if rec['wrapUnsafe']:
            grp['wrapUnsafe'] = True

    groups: list[dict[str, Any]] = []
    for idx, (_r, grp) in enumerate(
        sorted(
            raw_groups.items(),
            key=lambda kv: -sum(tex_by_id[t]['info']['size'] for t in kv[1]['textureIds']),
        )
    ):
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

        first_name = Path(tex_items[0]['rel']).stem
        label_m = re.match(r'^(.+?)_t_[0-9a-fA-F]+', first_name)
        label = label_m.group(1) if label_m else first_name
        safe_lbl = re.sub(r"[^A-Za-z0-9_-]+", "_", label)[:48]
        group_id = f'uvg_{idx}_{safe_lbl}'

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
                'wrapUnsafe': grp['wrapUnsafe'] or has_shared_dds or not uniform_dims or not grp['meshRels'],
            }
        )

    summary = {
        'lod0Parts': lod0_parts,
        'estimatedRenderers': estimated_renderers,
        'hasRealLods': len(lod_levels) > 1,
        'lodLevels': sorted(lod_levels),
        'texById': tex_by_id,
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
    use_backup: bool = True,
    read_fallback: Callable[[Path], dict] | None = None,
) -> dict[str, Any]:
    """Extract topological UV charts across meshes and merge only genuinely overlapping charts."""
    chart_masks: list[tuple[int, int, int, int, np.ndarray]] = []
    uv_quant = 100000.0
    total_mesh_tris = 0
    seen_uv_topologies: set[tuple[Any, ...]] = set()

    for rel in mesh_rels:
        mpath = _backup_source_path(root, rel) if use_backup else (root / rel)
        try:
            uv0, idx_raw = _read_mesh_uv0_indices(mpath)
        except (EffresError, OSError, ValueError, struct.error):
            m = read_fallback(mpath) if read_fallback else _read_format3_mesh_snapshot(eiem_format, mpath)
            uv0 = np.asarray(m['uvs'][0], dtype=np.float32).reshape(-1, 2)
            idx_raw = np.asarray(m['indices'], dtype=np.int64)
        if len(uv0) == 0:
            continue
        umin_all = uv0.min(axis=0)
        umax_all = uv0.max(axis=0)
        if (
            float(umin_all[0]) < _SAFE_UV_MIN
            or float(umin_all[1]) < _SAFE_UV_MIN
            or float(umax_all[0]) > _SAFE_UV_MAX
            or float(umax_all[1]) > _SAFE_UV_MAX
        ):
            return {
                'wrapUnsafe': True,
                'uvOccupancyPct': 100.0,
                'clusters': [],
                'meshTris': total_mesh_tris,
            }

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
            continue
        seen_uv_topologies.add(topo_key)

        uv_q = np.round(uv0 * uv_quant).astype(np.int64)
        _, inv = np.unique(uv_q, axis=0, return_inverse=True)
        n_u = int(inv.max()) + 1
        parent = list(range(n_u))

        def _find(x: int) -> int:
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        tri_u = inv[idx]
        for a, b, c in tri_u:
            ra, rb, rc = _find(int(a)), _find(int(b)), _find(int(c))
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
            t_pts = pts * grid_size
            for tri in t_pts:
                dr.polygon(
                    [
                        (float(tri[0, 0] - x0), float(tri[0, 1] - y0)),
                        (float(tri[1, 0] - x0), float(tri[1, 1] - y0)),
                        (float(tri[2, 0] - x0), float(tri[2, 1] - y0)),
                    ],
                    fill=255,
                )
            arr = np.asarray(im) > 0
            if arr.any():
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

    clusters: list[dict[str, Any]] = []
    for cid, (cx0, cy0, cx1, cy1, parts) in enumerate(clusters_map.values()):
        mask = np.zeros((cy1 - cy0, cx1 - cx0), dtype=bool)
        for x0, y0, x1, y1, arr in parts:
            mask[y0 - cy0 : y1 - cy0, x0 - cx0 : x1 - cx0] |= arr
        clusters.append(
            {
                'id': cid,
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
        'clusters': clusters,
        'meshTris': total_mesh_tris,
    }


def _mask_rows_to_bitboards(mask: np.ndarray) -> list[tuple[int, list[int]]]:
    """Encode boolean mask rows as bitsets plus their occupied column lists."""
    rows: list[tuple[int, list[int]]] = []
    for row in mask:
        columns = [int(x) for x in np.flatnonzero(row)]
        value = 0
        for x in columns:
            value |= 1 << x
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
) -> list[dict[str, Any]] | None:
    """Pack UV clusters onto a ``dst_w x dst_h`` canvas using boolean contour bitmaps.

    Never rotates islands (preserving tangent-space normal maps & hair anisotropy).
    Each cluster is padded by ``margin_px`` on the destination canvas so edge
    dilation never bleeds across neighboring islands.
    """
    if not clusters:
        return []
    cw = max(1, dst_w // cell_px)
    ch = max(1, dst_h // cell_px)
    canvas_bits = [0] * ch

    items: list[tuple[int, int, int, int, int, np.ndarray, dict[str, Any]]] = []
    for cl in clusters:
        src_x0 = int(round(cl['u0'] * src_w))
        src_y0 = int(round(cl['v0'] * src_h))
        src_x1 = int(round(cl['u1'] * src_w))
        src_y1 = int(round(cl['v1'] * src_h))
        bw_px = max(1, int(np.ceil((src_x1 - src_x0) * scale)) + margin_px * 2)
        bh_px = max(1, int(np.ceil((src_y1 - src_y0) * scale)) + margin_px * 2)
        pw = max(1, int(np.ceil(bw_px / float(cell_px))))
        ph = max(1, int(np.ceil(bh_px / float(cell_px))))
        if pw > cw or ph > ch:
            return None
        sub = cl['mask']
        im = Image.fromarray((sub * 255).astype(np.uint8)).resize(
            (pw, ph), Image.Resampling.BILINEAR
        )
        mask = np.asarray(im) > 0
        if pw >= 2 and ph >= 2:
            dil = mask.copy()
            dil[1:, :] |= mask[:-1, :]
            dil[:-1, :] |= mask[1:, :]
            dil[:, 1:] |= mask[:, :-1]
            dil[:, :-1] |= mask[:, 1:]
            mask = dil
        items.append((int(mask.sum()), pw, ph, bw_px, bh_px, mask, cl))

    items.sort(key=lambda x: -x[0])
    placements: list[dict[str, Any]] = []

    for _cnt, pw, ph, bw_px, bh_px, mask, cl in items:
        shape_rows = _mask_rows_to_bitboards(mask)
        placed = False
        x_positions_mask = (1 << (cw - pw + 1)) - 1
        for ty in range(0, ch - ph + 1):
            valid_x = x_positions_mask
            for yy, (bits, columns) in enumerate(shape_rows):
                if not bits:
                    continue
                canvas_row = canvas_bits[ty + yy]
                blocked = 0
                for x in columns:
                    blocked |= canvas_row >> x
                valid_x &= ~blocked & x_positions_mask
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
) -> tuple[float, list[dict[str, Any]] | None]:
    content_area_px = _clusters_content_area_px(clusters, src_w, src_h)
    canvas_area_px = float(dst_w) * float(dst_h)

    exact = None
    if content_area_px <= canvas_area_px:
        exact = pack_clusters_bitmap(
            clusters, src_w, src_h, dst_w, dst_h, 1.0, cell_px=cell_px, margin_px=margin_px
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
                clusters, src_w, src_h, dst_w, dst_h, mid, cell_px=cell_px, margin_px=margin_px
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


def _plan_group_targets(
    grp: dict[str, Any],
    clusters_info: dict[str, Any],
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Compute ``losslessTarget`` and ``tight4kTarget`` for one UV group."""
    if clusters_info.get('wrapUnsafe') or grp.get('wrapUnsafe') or not clusters_info.get('clusters'):
        return None, None

    w, h = grp['width'], grp['height']
    clusters = clusters_info['clusters']
    cur_mb = grp['totalMb']
    cur_pixels = max(1, w * h)

    lossless_candidates = [
        (4096, 4096),
        (4096, 2048),
        (2048, 4096),
        (2048, 2048),
        (2048, 1024),
        (1024, 2048),
        (1024, 1024),
        (8192, 4096),
        (4096, 8192),
    ]
    lossless_target: dict[str, Any] | None = None
    valid_cands = [
        (tw * th, tw, th, _cell_px_for_dim(tw, th))
        for tw, th in lossless_candidates
        if tw * th < cur_pixels and tw <= w and th <= h
    ]
    valid_cands.sort(key=lambda x: x[0])
    content_area_px = _clusters_content_area_px(clusters, w, h)
    for _area, tw, th, cell in valid_cands:
        if content_area_px > float(tw * th):
            continue
        placed = pack_clusters_bitmap(clusters, w, h, tw, th, 1.0, cell_px=cell, margin_px=8)
        if placed is not None:
            est_mb = round(cur_mb * (tw * th) / float(cur_pixels), 1)
            lossless_target = {
                'width': tw,
                'height': th,
                'scale': 1.0,
                'estMb': est_mb,
                'savedMb': round(max(0.0, cur_mb - est_mb), 1),
            }
            break

    tight4k_target: dict[str, Any] | None = None
    if max(w, h) > 4096:
        if lossless_target and max(lossless_target['width'], lossless_target['height']) <= 4096:
            tight4k_target = {
                'width': lossless_target['width'],
                'height': lossless_target['height'],
                'scale': 1.0,
                'retainedDensityPct': 100.0,
                'estMb': lossless_target['estMb'],
                'savedMb': lossless_target['savedMb'],
            }
        else:
            scale, placed = _find_max_pack_scale(clusters, w, h, 4096, 4096, cell_px=32, margin_px=8)
            if placed is not None and scale > 0:
                est_mb = round(cur_mb * (4096 * 4096) / float(cur_pixels), 1)
                retained_pct = round(min(100.0, (scale ** 2) * 100.0), 1)
                tight4k_target = {
                    'width': 4096,
                    'height': 4096,
                    'scale': round(scale, 4),
                    'retainedDensityPct': retained_pct,
                    'estMb': est_mb,
                    'savedMb': round(max(0.0, cur_mb - est_mb), 1),
                }

    return lossless_target, tight4k_target


def _dilate_rgba(canvas: np.ndarray, alpha_mask: np.ndarray, iterations: int = 8) -> np.ndarray:
    """Outward edge dilation on RGB+A canvas so mipmaps/bilinear filtering have no dark seams."""
    out = canvas.copy()
    filled = alpha_mask.copy()
    h, w = filled.shape
    for _ in range(iterations):
        if filled.all():
            break
        frontier = ~filled
        accum = np.zeros((h, w, 4), dtype=np.int32)
        counts = np.zeros((h, w), dtype=np.int32)
        for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            sy0, sy1 = max(0, -dy), h - max(0, dy)
            sx0, sx1 = max(0, -dx), w - max(0, dx)
            ty0, ty1 = max(0, dy), h - max(0, -dy)
            tx0, tx1 = max(0, dx), w - max(0, -dx)
            nbr_f = filled[sy0:sy1, sx0:sx1] & frontier[ty0:ty1, tx0:tx1]
            if nbr_f.any():
                accum[ty0:ty1, tx0:tx1][nbr_f] += out[sy0:sy1, sx0:sx1][nbr_f]
                counts[ty0:ty1, tx0:tx1][nbr_f] += 1
        upd = counts > 0
        if not upd.any():
            break
        out[upd] = (accum[upd] // counts[upd, None]).astype(np.uint8)
        filled |= upd
    return out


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
    rgba = src_img.convert('RGBA')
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
        dst_arr[dy0:dy1, dx0:dx1][sel] = scaled_crop[:ch_c, :cw_c][sel]
        dst_mask[dy0:dy1, dx0:dx1] |= sel

    if dilation_px > 0 and dst_mask.any():
        dst_arr = _dilate_rgba(dst_arr, dst_mask, iterations=dilation_px)

    return Image.fromarray(dst_arr, mode='RGBA')


def _remap_uv0_array(
    uv0: np.ndarray,
    indices: np.ndarray,
    placements: list[dict[str, Any]],
    src_w: int,
    src_h: int,
    dst_w: int,
    dst_h: int,
    scale: float,
) -> np.ndarray:
    """Remap ``uv0`` (Nx2 float32) according to cluster placements."""
    out = uv0.copy()
    if len(uv0) == 0 or not placements:
        return out

    grid = _RASTER_GRID
    cluster_owner = np.full((grid, grid), -1, dtype=np.int32)
    for pidx, pl in enumerate(placements):
        cl = pl['cluster']
        gx0, gy0, gx1, gy1 = cl['gx0'], cl['gy0'], cl['gx1'], cl['gy1']
        sub = cluster_owner[gy0:gy1, gx0:gx1]
        sub[cl['mask']] = pidx

    uv_c = np.clip(uv0, 0.0, 0.999999)
    gx = np.clip((uv_c[:, 0] * grid).astype(np.int32), 0, grid - 1)
    gy = np.clip((uv_c[:, 1] * grid).astype(np.int32), 0, grid - 1)
    v_owner = cluster_owner[gy, gx]

    miss = v_owner < 0
    if miss.any():
        miss_idx = np.nonzero(miss)[0]
        for vi in miss_idx:
            cx, cy = int(gx[vi]), int(gy[vi])
            found = -1
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    ny = min(grid - 1, max(0, cy + dy))
                    nx = min(grid - 1, max(0, cx + dx))
                    cand = int(cluster_owner[ny, nx])
                    if cand >= 0:
                        found = cand
                        break
                if found >= 0:
                    break
            if found < 0:
                u_val, v_val = float(uv_c[vi, 0]), float(uv_c[vi, 1])
                best_d = 1e9
                for pidx, pl in enumerate(placements):
                    cl = pl['cluster']
                    cu = 0.5 * (cl['u0'] + cl['u1'])
                    cv = 0.5 * (cl['v0'] + cl['v1'])
                    d = (u_val - cu) ** 2 + (v_val - cv) ** 2
                    if d < best_d:
                        best_d = d
                        found = pidx
            v_owner[vi] = found

    if len(indices) > 0:
        tri = indices.reshape(-1, 3)
        o0 = v_owner[tri[:, 0]]
        o1 = v_owner[tri[:, 1]]
        o2 = v_owner[tri[:, 2]]
        mismatch = (o0 != o1) | (o1 != o2)
        if mismatch.any():
            for ti in np.nonzero(mismatch)[0]:
                a, b, c = int(o0[ti]), int(o1[ti]), int(o2[ti])
                maj = b if b == c else a
                v_owner[tri[ti, 0]] = maj
                v_owner[tri[ti, 1]] = maj
                v_owner[tri[ti, 2]] = maj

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
) -> None:
    """Re-encode modified ``.effres`` meshes in-place using ``EFF_AuthorAssets_ExportTypedW``."""
    if runtime.get('uses_wine'):
        raise RuntimeError(
            'UV atlas repacking is not available on this host: it needs the Windows-only '
            'eff_author_assets.dll / eff_author_core.dll in-process. Run it on Windows.'
        )
    eiem_format = runtime['eiem_format']
    np_mods = runtime['nativepack']
    author_core = np_mods['author_source'].AuthorCore(runtime['core_dll'])
    author_source = np_mods['author_source'].AuthorSource(official_source, author_core)
    encode_value = np_mods['type_tree'].encode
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
        native_tree, _precision = np_mods['mesh'].native_mesh(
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


def inspect_package_optimization(
    package_dir: Path | str,
    *,
    explicit_source: Path | str | None = None,
    data_root: Path | None = None,
    resource_root: Path | None = None,
    include_uv_analysis: bool = True,
    refresh_uv_analysis: bool = False,
) -> dict[str, Any]:
    """Inspect a Format 3 EFF mod directory for VRAM/renderer health and UV atlas packing potential.

    ``include_uv_analysis=False`` is the fast control-plane path: it reads only
    INI metadata, DDS headers, and .effres envelope headers.  The expensive UV
    raster/packing pass is opt-in and cached per UV group using INI, texture,
    and mesh mtime/size signatures.
    """
    root = Path(package_dir).resolve()
    ini_path = _package_ini_path(root)
    _, sections, _ = _read_ini(ini_path)
    sec_by_name = {s.name: s for s in sections}
    mod_sec = sec_by_name.get('Mod')
    mod_id = _kv(mod_sec, 'id') if mod_sec else root.name

    groups, mesh_records, summary = _discover_texture_groups(root, sections)
    tex_by_id = summary['texById']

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

    public_groups: list[dict[str, Any]] = []
    for grp in groups:
        max_dim = max(grp['width'], grp['height'])
        eligible = not grp['wrapUnsafe'] and max_dim >= 2048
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
                lossless_target, tight4k_target = _plan_group_targets(grp, cinfo)
                wrap_unsafe = bool(cinfo['wrapUnsafe'])
                analysis = {
                    'uvOccupancyPct': None if wrap_unsafe else cinfo['uvOccupancyPct'],
                    'wrapUnsafe': wrap_unsafe,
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
    if count_8k >= 4 or total_tex_mb >= 400:
        risk_level = 'high'
        risks.append({'code': 'high_vram', 'level': 'high'})
    elif count_8k >= 1 or total_tex_mb >= 180:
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
        'packageBudget': package_budget(root, detailed=include_uv_analysis),
        **({'exactTextures': package_exact_textures(root, ini_path)['textures']} if include_uv_analysis else {}),
        'health': {
            'totalTextureMb': total_tex_mb,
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
            'totalMeshMb': round(total_mesh_bytes / 1048576, 1),
            'totalMeshGpuMb': round(total_mesh_gpu_bytes / 1048576, 1),
            'lod0Triangles': lod0_tris,
            'riskLevel': risk_level,
            'risks': risks,
        },
        'textureGroups': public_groups,
        'uvAnalysisMode': 'detailed' if include_uv_analysis else 'quick',
        'uvAnalysisElapsedMs': uv_analysis_elapsed if include_uv_analysis else 0.0,
        'uvAnalysisCacheHits': cache_hits,
        'uvAnalysisCacheMisses': cache_misses,
        'hasTextureBackup': has_backup,
        'textureBackupMb': round(backup_bytes / 1048576, 1),
        'hasAtlasRepackMeta': meta is not None,
        'atlasRepackMeta': meta,
    }


def optimize_package_textures(
    package_dir: Path | str,
    *,
    mode: str = 'lossless',
    max_dim: int = 4096,
    generate_mips: bool = True,
    compress_rgba: bool = True,
    backup: bool = True,
    group_ids: list[str] | None = None,
    explicit_source: Path | str | None = None,
    data_root: Path | None = None,
    resource_root: Path | None = None,
    progress_cb: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Optimize Format 3 textures by exact compaction, UV repacking or downscale."""
    t0 = time.perf_counter()
    root = Path(package_dir).resolve()
    res_root = resource_root or default_resource_root()
    ini_path = _package_ini_path(root)
    _, sections, _ = _read_ini(ini_path)
    sec_by_name = {s.name: s for s in sections}
    mod_sec = sec_by_name.get('Mod')
    if mod_sec is None or _kv(mod_sec, 'format') != '3':
        raise ValueError(f'Package {root.name} is not an EFF Format 3 mod')
    mod_id = _kv(mod_sec, 'id') or root.name

    def _emit(stage: str, message: str, percent: int) -> None:
        if progress_cb is not None:
            try:
                progress_cb({'stage': stage, 'message': message, 'percent': percent})
            except Exception:
                pass

    if mode == 'exact':
        _emit('textures', 'Checking exact DDS compaction…', 10)
        selected_paths = None
        if group_ids is not None:
            groups, _, _ = _discover_texture_groups(root, sections)
            selected = set(group_ids)
            selected_paths = {rel.casefold() for group in groups if group['groupId'] in selected
                              for rel in group['texturePaths']}
        res = package_exact_textures(root, ini_path, apply=True,
                                     backup_root=root / TEX_BACKUP_DIR if backup else None,
                                     allowed_paths=selected_paths)
        _emit('done', 'Exact DDS compaction completed', 100)
        return {'packageDir': str(root), 'mode': mode, **res,
                'savedMb': round(res['savedBytes'] / 1048576, 2),
                'elapsedMs': round((time.perf_counter() - t0) * 1000, 1)}

    if mode == 'downscale':
        _emit('init', 'Running direct texture optimization...', 10)
        if backup:
            tex_dir = root / 'textures'
            if tex_dir.is_dir():
                for dds in tex_dir.rglob('*.dds'):
                    if dds.is_file():
                        _save_backup_file(root, dds.relative_to(root).as_posix())
        # Restore both backed-up textures and meshes when switching from a prior
        # UV-repack run to direct downscale so mesh UVs never drift out of sync
        # with the original un-repacked texture layout.
        backup_root = root / TEX_BACKUP_DIR
        if backup_root.is_dir():
            for sub_name in ('textures', 'meshes'):
                sub_dir = backup_root / sub_name
                if not sub_dir.is_dir():
                    continue
                for src in sub_dir.rglob('*'):
                    if src.is_file():
                        rel = src.relative_to(backup_root)
                        dst = root / rel
                        dst.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(src, dst)

        def _ds_prog(done: int, total: int, msg: str) -> None:
            pct = 15 + int(80 * done / max(1, total))
            _emit('optimize', msg, pct)

        res = optimize_eff_packages(
            res_root,
            [root],
            max_dim=int(max_dim),
            compress_rgba=compress_rgba,
            half_step=False,
            backup=False,
            generate_mips=generate_mips,
            progress_cb=_ds_prog,
        )
        meta = {
            'version': 1,
            'mode': 'downscale',
            'maxDim': int(max_dim),
            'generateMips': bool(generate_mips),
            'optimizedAt': time.strftime('%Y-%m-%d %H:%M:%S'),
            **res,
        }
        (root / TEX_OPT_META_FILE).write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding='utf-8')
        _emit('done', 'Texture downscale completed', 100)
        return {
            'packageDir': str(root),
            'mode': 'downscale',
            'elapsedMs': round((time.perf_counter() - t0) * 1000, 1),
            **res,
        }

    if mode not in ('lossless', 'tight4k'):
        raise ValueError(f'Unsupported mode: {mode}')

    texconv = find_texconv(data_root or default_data_root())
    if texconv is None:
        raise RuntimeError('texconv.exe not found in EFF native tools')

    official_source, actor = resolve_official_source_for_package(
        root,
        sections,
        explicit_source=explicit_source,
        data_root=data_root,
        resource_root=res_root,
    )
    if official_source is None:
        raise FileNotFoundError(
            f'Official unpacked .eff source not found for actor "{actor or root.name}"'
        )

    runtime = _load_eff_authoring_runtime(data_root=data_root)
    eiem_format = runtime['eiem_format']
    has_existing_backup = (root / TEX_BACKUP_DIR).is_dir()
    groups, mesh_records, _ = _discover_texture_groups(root, sections, use_backup=has_existing_backup)
    linear_map = parse_ini_texture_linear_map(root)
    selected_ids = set(group_ids) if group_ids else None
    candidates = [
        g
        for g in groups
        if not g['wrapUnsafe']
        and max(g['width'], g['height']) >= 2048
        and (selected_ids is None or g['groupId'] in selected_ids)
    ]

    _emit('analyze', f'Analyzing {len(candidates)} UV texture groups...', 10)

    original_live_bytes: dict[str, bytes] = {}
    newly_created_backups: list[Path] = []
    before_bytes = 0
    after_bytes = 0
    repacked_groups = 0
    repacked_textures = 0
    repacked_meshes = 0

    try:
        mesh_updates: list[dict[str, Any]] = []
        dds_jobs: list[tuple[str, Path, int, int, str, list[dict[str, Any]], int, int, float]] = []

        for grp in candidates:
            cinfo = _extract_uv_clusters_from_meshes(
                root, grp['meshRels'], eiem_format, use_backup=has_existing_backup
            )
            if cinfo['wrapUnsafe'] or not cinfo['clusters']:
                continue

            lossless_target, _tight4k_target = _plan_group_targets(grp, cinfo)
            w, h = grp['width'], grp['height']
            clusters = cinfo['clusters']

            if mode == 'lossless':
                if not lossless_target:
                    continue
                tw, th = lossless_target['width'], lossless_target['height']
                scale = 1.0
                cell = _cell_px_for_dim(tw, th)
                placements = pack_clusters_bitmap(
                    clusters, w, h, tw, th, scale, cell_px=cell, margin_px=8
                )
            else:
                cap = int(max_dim) if max_dim > 0 else 4096
                if max(w, h) <= cap and not (lossless_target and max(lossless_target['width'], lossless_target['height']) <= cap):
                    continue
                if lossless_target and max(lossless_target['width'], lossless_target['height']) <= cap:
                    tw, th = lossless_target['width'], lossless_target['height']
                    scale = 1.0
                    cell = _cell_px_for_dim(tw, th)
                    placements = pack_clusters_bitmap(
                        clusters, w, h, tw, th, scale, cell_px=cell, margin_px=8
                    )
                else:
                    tw, th = cap, cap
                    cell = _cell_px_for_dim(tw, th)
                    scale, placements = _find_max_pack_scale(
                        clusters, w, h, tw, th, cell_px=cell, margin_px=8
                    )

            if not placements:
                continue

            repacked_groups += 1

            for tinfo in grp['textures']:
                rel = tinfo['rel']
                live_p = root / rel
                if rel not in original_live_bytes and live_p.is_file():
                    original_live_bytes[rel] = live_p.read_bytes()
                if backup:
                    if _save_backup_file(root, rel):
                        newly_created_backups.append(root / TEX_BACKUP_DIR / rel)
                src_p = _backup_source_path(root, rel)
                fmt = _texconv_format_for_dds(live_p, rel, tinfo['info'], linear_map)
                before_bytes += live_p.stat().st_size if live_p.is_file() else 0
                dds_jobs.append((rel, src_p, tw, th, fmt, placements, w, h, scale))

            for mrel in grp['meshRels']:
                live_mp = root / mrel
                if mrel not in original_live_bytes and live_mp.is_file():
                    original_live_bytes[mrel] = live_mp.read_bytes()
                if backup:
                    if _save_backup_file(root, mrel):
                        newly_created_backups.append(root / TEX_BACKUP_DIR / mrel)
                src_mp = _backup_source_path(root, mrel)
                author = _read_format3_mesh_snapshot(eiem_format, src_mp)
                uv0 = np.asarray(author['uvs'][0], dtype=np.float32).reshape(-1, 2)
                idx_arr = np.asarray(author['indices'], dtype=np.int64)
                new_uv0 = _remap_uv0_array(uv0, idx_arr, placements, w, h, tw, th, scale)
                author['uvs'][0] = new_uv0.reshape(-1).tolist()

                rec = mesh_records[mrel]
                first_part = rec['partIds'][0]
                first_mat = next(iter(rec['materials']), '')
                mesh_updates.append(
                    {
                        'rel': mrel,
                        'partId': first_part,
                        'meshId': rec['meshId'],
                        'material': first_mat,
                        'targetPath': rec['targetPath'],
                        'targetAsset': rec['targetAsset'],
                        'author': author,
                    }
                )
                repacked_meshes += 1

        if not dds_jobs:
            elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
            return {
                'packageDir': str(root),
                'mode': mode,
                'repackedGroups': 0,
                'repackedTextures': 0,
                'repackedMeshes': 0,
                'repackedTexturePaths': [],
                'beforeMb': 0.0,
                'afterMb': 0.0,
                'savedMb': 0.0,
                'validation': 'NO_CHANGES_NEEDED',
                'elapsedMs': elapsed_ms,
            }

        _emit('textures', f'Repacking & encoding {len(dds_jobs)} DDS textures...', 35)

        def _process_one_dds(
            job: tuple[str, Path, int, int, str, list[dict[str, Any]], int, int, float],
        ) -> tuple[str, int]:
            rel, src_p, tw, th, fmt, placements, sw, sh, scale = job
            with tempfile.TemporaryDirectory(prefix='eff_atlas_', ignore_cleanup_errors=True) as td:
                td_p = Path(td)
                dec_dir = td_p / 'dec'
                enc_dir = td_p / 'enc'
                dec_dir.mkdir()
                enc_dir.mkdir()
                dec_fmt = texconv_png_decode_format(src_p)
                cp1 = pc.run_tool(
                    texconv,
                    ['-ft', 'png', '-f', dec_fmt, '-y', '-nologo', '-o', str(dec_dir), str(src_p)],
                    capture=True,
                )
                png_in = dec_dir / (src_p.stem + '.png')
                if cp1.returncode != 0 or not png_in.is_file():
                    raise RuntimeError(f"texconv decode failed for {rel}: {(cp1.stdout or '')[-200:]}")

                with Image.open(png_in) as im:
                    out_im = _remap_image_by_placements(
                        im, placements, sw, sh, tw, th, scale, dilation_px=8
                    )
                repacked_png = td_p / (src_p.stem + '_repacked.png')
                out_im.save(repacked_png, format='PNG')

                mips_arg = '0' if generate_mips else '1'
                enc_args = ['-f', fmt]
                if fmt == 'BC7_UNORM_SRGB':
                    enc_args.append('-srgbi')
                enc_args.extend(['-dx10', '-m', mips_arg, '-y', '-nologo', '-o', str(enc_dir), str(repacked_png)])
                cp2 = pc.run_tool(texconv, enc_args, capture=True)
                out_dds = enc_dir / (repacked_png.stem + '.dds')
                if cp2.returncode != 0 or not out_dds.is_file():
                    raise RuntimeError(f"texconv encode failed for {rel}: {(cp2.stdout or '')[-200:]}")

                dst_p = root / rel
                dst_p.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(out_dds, dst_p)
                return rel, dst_p.stat().st_size

        workers = max(1, min(4, os.cpu_count() or 4, len(dds_jobs)))
        done_cnt = 0
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
            futs = [ex.submit(_process_one_dds, j) for j in dds_jobs]
            for fut in concurrent.futures.as_completed(futs):
                _rel, new_sz = fut.result()
                after_bytes += new_sz
                repacked_textures += 1
                done_cnt += 1
                _emit('textures', f'Encoded {done_cnt}/{len(dds_jobs)} DDS...', 35 + int(45 * done_cnt / len(dds_jobs)))

        _emit('meshes', f'Updating UVs in {len(mesh_updates)} .effres meshes...', 82)
        _rewrite_meshes_format3(root, mod_id, mesh_updates, official_source, runtime)

        _emit('validate', 'Validating Format 3 manifest...', 94)
        valid, val_msg = validate_package_manifest(root, data_root=data_root)
        if not valid:
            raise RuntimeError(f'Manifest validation failed: {val_msg}')

    except Exception:
        for rel, data in original_live_bytes.items():
            try:
                p = root / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(data)
            except OSError:
                pass
        for bp in newly_created_backups:
            try:
                bp.unlink(missing_ok=True)
            except OSError:
                pass
        broot = root / TEX_BACKUP_DIR
        if broot.is_dir() and not any(broot.rglob('*')):
            shutil.rmtree(broot, ignore_errors=True)
        raise

    before_mb = round(before_bytes / 1048576, 1)
    after_mb = round(after_bytes / 1048576, 1)
    saved_mb = round(max(0.0, before_bytes - after_bytes) / 1048576, 1)
    elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)

    meta = {
        'version': 1,
        'mode': mode,
        'maxDim': int(max_dim),
        'generateMips': bool(generate_mips),
        'optimizedAt': time.strftime('%Y-%m-%d %H:%M:%S'),
        'repackedGroups': repacked_groups,
        'repackedTextures': repacked_textures,
        'repackedMeshes': repacked_meshes,
        'beforeMb': before_mb,
        'afterMb': after_mb,
        'savedMb': saved_mb,
        'validation': val_msg,
    }
    (root / TEX_OPT_META_FILE).write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding='utf-8')
    _emit('done', f'Repacked {repacked_textures} textures, saved {saved_mb} MB', 100)

    return {
        'packageDir': str(root),
        'mode': mode,
        'repackedGroups': repacked_groups,
        'repackedTextures': repacked_textures,
        'repackedMeshes': repacked_meshes,
        'repackedTexturePaths': sorted({rel for rel, *_ in dds_jobs}),
        'beforeMb': before_mb,
        'afterMb': after_mb,
        'savedMb': saved_mb,
        'validation': val_msg,
        'elapsedMs': elapsed_ms,
    }


def revert_package_textures(package_dir: Path | str) -> dict[str, Any]:
    """Restore original DDS textures and ``.effres`` meshes from ``.studio-tex-backup/``."""
    root = Path(package_dir).resolve()
    bdir = root / TEX_BACKUP_DIR
    legacy_bdir = root / '.orig_textures_backup'
    if not bdir.is_dir():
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
    restored = 0
    for src in bdir.rglob('*'):
        if not src.is_file():
            continue
        rel = src.relative_to(bdir)
        dst = root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        restored += 1
    shutil.rmtree(bdir, ignore_errors=True)
    (root / TEX_OPT_META_FILE).unlink(missing_ok=True)
    if legacy_bdir.is_dir():
        from studio.core.texture_optimizer import restore_texture_backups

        legacy = restore_texture_backups([root])
        restored += int(legacy.get('restored_files') or 0)
    valid, val_msg = True, 'skipped'
    try:
        valid, val_msg = validate_package_manifest(root)
    except Exception:
        pass
    return {
        'packageDir': str(root),
        'reverted': True,
        'restoredFiles': restored,
        'valid': valid,
        'validation': val_msg,
    }


def clear_texture_backup(package_dir: Path | str) -> dict[str, Any]:
    """Delete ``.studio-tex-backup/`` to reclaim disk space while keeping optimized files."""
    root = Path(package_dir).resolve()
    bdir = root / TEX_BACKUP_DIR
    legacy_bdir = root / '.orig_textures_backup'
    freed_bytes = _dir_size_bytes(bdir) + _dir_size_bytes(legacy_bdir)
    if bdir.is_dir():
        shutil.rmtree(bdir, ignore_errors=True)
    if legacy_bdir.is_dir():
        shutil.rmtree(legacy_bdir, ignore_errors=True)
    return {
        'packageDir': str(root),
        'cleared': True,
        'freedMb': round(freed_bytes / 1048576, 1),
    }
