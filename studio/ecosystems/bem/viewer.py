"""BEM (.bem / BEM-ZIP) 3D Viewer backend bridge.

Decodes BEM 1.0–1.6 geometry streams (including stream-2 skinning), BEM 1.1
``option_groups`` / ``component_rules`` / per-draw ``when`` predicates, BEM 1.3
``parameters`` / ``mesh_deformations`` (``sparse-position-f32``), BEM 1.6
``target.skeletons`` / ``bone_paths`` / ``bind_space`` retargeting, and DDS
textures into cached standard ``EFFMESH\\0`` + DDS files under
``work/cache/viewer/meshes/bem/<digest>/``.

When the matching official character source
(``inputs/eff-character-sources/<chr>_postmodel.eff``) is present, inherits its
``.skel`` skeleton, exact ``bindposes``/``bone_paths``, toon materials, and
unreplaced ``baseParts`` so full Warfarin animations and facial expressions
play directly on BEM mods. When official sources are absent, falls back to
BEM 1.6 package skeletons or BEM-Tools ``catalog/skeletons/<cid>.json`` sidecars.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import struct
from pathlib import Path
from typing import Any

import numpy as np

from studio.core.characters import list_characters
from studio.core.effmesh_io import (
    compact_indexed_mesh,
    load_official_skin_index,
    mirror_official_skeletons,
    prune_viewer_cache,
    write_effmesh,
)
from studio.core.warfarin_clips import resolve_character_key
from studio.ecosystems.bem.catalog import load_skeleton_catalog
from studio.ecosystems.bem.reader import (
    extract_target_character_id,
    read_bem_manifest,
    read_bem_payloads,
)
from studio.paths import Work
from studio.pipeline.efmi.buffers import decode_normals_10_10_10_2, decode_packed_tangents

# Unity TextureFormat -> (DXGI_FORMAT, is_dx10, fourcc_or_none)
_UNITY_TO_DDS: dict[int, tuple[int, bool, bytes]] = {
    4: (28, True, b'DX10'),   # RGBA32 -> R8G8B8A8_UNORM
    10: (71, False, b'DXT1'), # DXT1 / BC1
    12: (77, False, b'DXT5'), # DXT5 / BC3
    25: (98, True, b'DX10'),  # BC7
    26: (80, True, b'DX10'),  # BC4
    27: (83, True, b'DX10'),  # BC5
    63: (61, True, b'DX10'),  # R8
}

_IDENTITY_4X4 = np.eye(4, dtype='<f4').ravel()


def _wrap_raw_dds(width: int, height: int, mips: int, unity_fmt: int, srgb: bool, payload: bytes) -> bytes | None:
    """Wrap raw BEM texture mip payload in a standard DDS header for viewer decoding."""
    info = _UNITY_TO_DDS.get(int(unity_fmt))
    if info is None:
        return None
    dxgi_fmt, use_dx10, fourcc = info
    if srgb:
        dxgi_fmt = {28: 29, 71: 72, 77: 78, 98: 99}.get(dxgi_fmt, dxgi_fmt)
        if dxgi_fmt in (72, 78):
            use_dx10 = True
            fourcc = b'DX10'

    flags = 0x1 | 0x2 | 0x4 | 0x1000  # CAPS | HEIGHT | WIDTH | PIXELFORMAT
    if mips > 1:
        flags |= 0x20000  # MIPMAPCOUNT
    caps = 0x1000  # TEXTURE
    if mips > 1:
        caps |= 0x400008  # COMPLEX | MIPMAP

    hdr = bytearray(128)
    hdr[0:4] = b'DDS '
    struct.pack_into('<7I', hdr, 4, 124, flags, height, width, 0, 0, max(1, mips))
    struct.pack_into('<2I4s5I', hdr, 76, 32, 0x4, b'DX10' if use_dx10 else fourcc, 0, 0, 0, 0, 0)
    struct.pack_into('<I', hdr, 108, caps)

    if use_dx10:
        dx10 = struct.pack('<5I', dxgi_fmt, 3, 0, 1, 0)
        return bytes(hdr) + dx10 + payload
    return bytes(hdr) + payload


def _decode_bem_skin_stream(mesh: dict[str, Any], payloads: dict[int, bytes]) -> tuple[np.ndarray, np.ndarray] | None:
    """Decode BEM stream 2 into ``(skin_weights float32[V,4], skin_bones uint32[V,4])``."""
    streams = mesh.get('streams') or []
    if len(streams) < 3:
        return None
    vcount = int(mesh.get('vertex_count') or 0)
    if vcount <= 0:
        return None
    s2 = streams[2]
    pid = s2.get('payload')
    if pid is None or int(pid) not in payloads:
        return None
    s2_raw = payloads[int(pid)]
    s2_stride = int(s2.get('stride') or 0)
    if s2_stride <= 0 or len(s2_raw) < vcount * s2_stride:
        return None
    rows = np.frombuffer(s2_raw[:vcount * s2_stride], dtype=np.uint8).reshape((vcount, s2_stride))

    if s2_stride == 12:
        # UNorm16x4 weights (bytes 0..8) + UInt8x4 bone indices (bytes 8..12)
        w = rows[:, :8].copy().view('<u2').reshape((vcount, 4)).astype(np.float32) / 65535.0
        b = rows[:, 8:12].astype(np.uint32)
    elif s2_stride == 32:
        # Float32x4 weights (bytes 0..16) + UInt32x4 bone indices (bytes 16..32)
        w = rows[:, :16].copy().view('<f4').reshape((vcount, 4)).astype(np.float32)
        b = rows[:, 16:32].copy().view('<u4').reshape((vcount, 4)).astype(np.uint32)
    elif s2_stride == 4:
        # Rigid skinning: UInt8x4 indices, full weight on bone 0
        w = np.zeros((vcount, 4), dtype=np.float32)
        w[:, 0] = 1.0
        b = rows[:, :4].astype(np.uint32)
    elif s2_stride == 8:
        # UNorm8x4 weights + UInt8x4 indices
        w = rows[:, :4].astype(np.float32) / 255.0
        b = rows[:, 4:8].astype(np.uint32)
    else:
        return None

    row_sum = w.sum(axis=1, keepdims=True)
    zero_mask = row_sum[:, 0] <= 1e-6
    if np.any(zero_mask):
        w[zero_mask, 0] = 1.0
        row_sum[zero_mask, 0] = 1.0
    w = w / row_sum
    return w.astype('<f4', copy=False), b.astype('<u4', copy=False)


def _encode_varint_bytes(n: int) -> bytes:
    out = bytearray()
    v = int(n)
    while True:
        b = v & 0x7F
        v >>= 7
        if v:
            out.append(b | 0x80)
        else:
            out.append(b)
            break
    return bytes(out)


def _encode_effskel_v2(nodes: list[tuple[str, int, bytes]]) -> bytes:
    """Serialize ``[(path, parent_index, trs_40_bytes), ...]`` to viewer ``EFFSKEL\\0`` v2."""
    out = bytearray(b'EFFSKEL\x00')
    out.extend(struct.pack('<i', 2))
    coord = b'unity-y-up-left-handed'
    out.extend(_encode_varint_bytes(len(coord)))
    out.extend(coord)
    out.extend(struct.pack('<i', len(nodes)))
    for path, parent_idx, trs_raw in nodes:
        raw_path = str(path).encode('utf-8')
        out.extend(_encode_varint_bytes(len(raw_path)))
        out.extend(raw_path)
        out.extend(struct.pack('<i', int(parent_idx)))
        out.extend(trs_raw[:40].ljust(40, b'\x00'))
    return bytes(out)


def _reconstruct_skeleton_catalog_paths(skel_entry: dict[str, Any]) -> list[str]:
    names = list(skel_entry.get('names') or [])
    parents = list(skel_entry.get('parents') or [])
    paths: list[str] = []
    for idx, seg in enumerate(names):
        pidx = parents[idx] if idx < len(parents) else -1
        if isinstance(pidx, int) and 0 <= pidx < idx:
            paths.append(f'{paths[pidx]}/{seg}')
        else:
            paths.append(str(seg))
    return paths


def _build_skin_index_from_skeleton_catalog(skel_doc: dict[str, Any] | None) -> dict[str, Any] | None:
    """Build a viewer skin index (``by_mesh_slot`` / ``by_full_path`` / ``by_leaf``) from a BEM 1.6 skeleton catalog."""
    if not isinstance(skel_doc, dict):
        return None
    skels = skel_doc.get('skeletons')
    if not isinstance(skels, dict) or not skels:
        return None
    preferred_res = str(skel_doc.get('world_resource') or '')
    if preferred_res not in skels:
        preferred_res = str(skel_doc.get('ui_resource') or '')
    if preferred_res not in skels:
        preferred_res = next(iter(skels))

    skel_entry = skels[preferred_res]
    full_paths = _reconstruct_skeleton_catalog_paths(skel_entry)
    if not full_paths:
        return None

    by_mesh_slot: dict[tuple[str, int], tuple[np.ndarray, str]] = {}
    by_full_path: dict[str, tuple[np.ndarray, str]] = {}
    by_leaf: dict[str, tuple[np.ndarray, str]] = {}

    for comp in (skel_doc.get('components') or {}).values():
        if not isinstance(comp, dict):
            continue
        mname = str(comp.get('mesh_name') or '').casefold()
        bspace = (comp.get('bind_space') or {}).get(preferred_res)
        if not isinstance(bspace, dict):
            continue
        bone_nodes = bspace.get('bone_nodes') or []
        bp_meta = bspace.get('bindposes') or {}
        if bp_meta.get('encoding') != 'matrix4x4-f32-colmajor' or not isinstance(bp_meta.get('data'), str):
            continue
        try:
            raw_bp = base64.b64decode(bp_meta['data'])
        except (ValueError, TypeError):
            continue
        count = len(bone_nodes)
        if count <= 0 or len(raw_bp) < count * 64:
            continue
        mats = np.frombuffer(raw_bp[:count * 64], dtype='<f4').reshape((count, 16)).copy()
        for slot_i, node_idx in enumerate(bone_nodes):
            if not isinstance(node_idx, int) or not (0 <= node_idx < len(full_paths)):
                continue
            fpath = full_paths[node_idx]
            mat = mats[slot_i]
            if mname:
                by_mesh_slot.setdefault((mname, slot_i), (mat, fpath))
                if mname.endswith('_lod0'):
                    by_mesh_slot.setdefault((mname[:-5], slot_i), (mat, fpath))
                else:
                    by_mesh_slot.setdefault((mname + '_lod0', slot_i), (mat, fpath))
            by_full_path.setdefault(fpath.casefold(), (mat, fpath))
            leaf = fpath.rsplit('/', 1)[-1].casefold()
            if leaf:
                by_leaf.setdefault(leaf, (mat, fpath))

    # Build EFFSKEL v2 node list from rest_poses
    effskel_nodes: list[tuple[str, int, bytes]] = []
    rest_meta = skel_entry.get('rest_poses') or {}
    if rest_meta.get('encoding') == 'trs-f32-le-v1' and isinstance(rest_meta.get('data'), str):
        try:
            raw_trs = base64.b64decode(rest_meta['data'])
        except (ValueError, TypeError):
            raw_trs = b''
        parents = list(skel_entry.get('parents') or [])
        if len(raw_trs) >= len(full_paths) * 40:
            for idx, fpath in enumerate(full_paths):
                pidx = parents[idx] if idx < len(parents) and isinstance(parents[idx], int) else -1
                effskel_nodes.append((fpath, pidx, raw_trs[idx * 40:(idx + 1) * 40]))

    return {
        'by_mesh_slot': by_mesh_slot,
        'by_full_path': by_full_path,
        'by_leaf': by_leaf,
        'effskel_nodes': effskel_nodes,
        'resource': preferred_res,
    }


def _extract_bem16_skeleton_context(
    manifest: dict[str, Any],
    payloads: dict[int, bytes],
) -> dict[str, Any] | None:
    """Extract BEM 1.6 package skeleton retargeting map, bind_space matrices, and rest nodes."""
    target = manifest.get('target') or {}
    skeletons = target.get('skeletons')
    if not isinstance(skeletons, dict) or not skeletons:
        return None
    preferred_res = str(target.get('world_resource') or '')
    if preferred_res not in skeletons:
        preferred_res = str(target.get('ui_resource') or '')
    if preferred_res not in skeletons:
        preferred_res = next(iter(skeletons))

    node_to_source: dict[str, str] = {}
    effskel_nodes: list[tuple[str, int, bytes]] = []
    skel = skeletons.get(preferred_res)
    if isinstance(skel, dict):
        nodes = skel.get('nodes') or []
        path_to_idx: dict[str, int] = {}
        poses = skel.get('rest_poses') or {}
        t_pid = poses.get('target_payload')
        raw_trs = payloads.get(int(t_pid), b'') if isinstance(t_pid, int) else b''
        for idx, node in enumerate(nodes):
            if not isinstance(node, dict):
                continue
            npath = str(node.get('path') or '')
            if not npath:
                continue
            path_to_idx[npath] = idx
            src_path = node.get('source_path')
            if isinstance(src_path, str) and src_path:
                node_to_source[npath] = src_path
            else:
                drv = node.get('driver') or {}
                if isinstance(drv, dict) and isinstance(drv.get('source_path'), str) and drv['source_path']:
                    node_to_source[npath] = drv['source_path']
            parent = node.get('parent')
            pidx = path_to_idx.get(str(parent), -1) if isinstance(parent, str) else -1
            if len(raw_trs) >= (idx + 1) * 40:
                effskel_nodes.append((npath, pidx, raw_trs[idx * 40:(idx + 1) * 40]))

    comp_palettes: dict[int, tuple[list[str], np.ndarray | None]] = {}
    for comp in target.get('components') or []:
        if not isinstance(comp, dict) or 'id' not in comp:
            continue
        cid = int(comp['id'])
        bpaths_map = comp.get('bone_paths')
        bspace_map = comp.get('bind_space')
        if not isinstance(bpaths_map, dict) or not bpaths_map:
            continue
        res_key = preferred_res if preferred_res in bpaths_map else next(iter(bpaths_map))
        palette = [str(p) for p in (bpaths_map.get(res_key) or [])]
        mats: np.ndarray | None = None
        if isinstance(bspace_map, dict) and isinstance(bspace_map.get(res_key), dict):
            binfo = bspace_map[res_key]
            pid = binfo.get('poses')
            if isinstance(pid, int) and pid in payloads and len(payloads[pid]) >= len(palette) * 64:
                mats = np.frombuffer(payloads[pid][:len(palette) * 64], dtype='<f4').reshape((len(palette), 16)).copy()
        if palette:
            comp_palettes[cid] = (palette, mats)

    return {
        'resource': preferred_res,
        'node_to_source': node_to_source,
        'comp_palettes': comp_palettes,
        'effskel_nodes': effskel_nodes,
    }


def _resolve_bem_mesh_skin(
    mesh: dict[str, Any],
    target_comps: dict[int, dict[str, Any]],
    skin_index: dict[str, Any] | None,
    *,
    fallback_skin_index: dict[str, Any] | None = None,
    bem16_ctx: dict[str, Any] | None = None,
    prefer_bem16_space: bool = False,
) -> tuple[np.ndarray | None, list[str] | None]:
    """Map BEM ``mesh.bones[]`` entries to ``(bindposes[B,16], bone_paths[B])``.

    Supports official ``_postmodel.eff`` skin indexes, BEM 1.6 ``target.skeletons`` /
    ``bone_paths`` / ``bind_space`` retargeting, and BEM-Tools ``catalog/skeletons``
    sidecars as a non-breaking fallback.
    """
    bones = mesh.get('bones') or []
    if not bones:
        return None, None
    indices_to_try = [idx for idx in (skin_index, fallback_skin_index) if idx]
    if not indices_to_try and not bem16_ctx:
        return None, None

    node_to_source = (bem16_ctx or {}).get('node_to_source') or {}
    comp_palettes = (bem16_ctx or {}).get('comp_palettes') or {}

    def _lookup_in_indices(mname: str, slot_idx: int | None, candidate_paths: list[str]) -> tuple[np.ndarray, str] | None:
        for idx in indices_to_try:
            by_mesh_slot = idx['by_mesh_slot']
            by_full = idx['by_full_path']
            by_leaf = idx['by_leaf']
            if mname and slot_idx is not None:
                hit = by_mesh_slot.get((mname, slot_idx))
                if hit is not None:
                    return hit
            for cand in candidate_paths:
                if not cand:
                    continue
                hit = by_full.get(cand.casefold()) or by_leaf.get(cand.rsplit('/', 1)[-1].casefold())
                if hit is not None:
                    return hit
        return None

    bindposes: list[np.ndarray] = []
    bone_paths: list[str] = []
    matched = 0
    for entry in bones:
        comp_id: int | None = None
        slot_idx: int | None = None
        mname = ''
        if isinstance(entry, dict):
            if entry.get('component') is not None:
                comp_id = int(entry['component'])
            if entry.get('index') is not None:
                slot_idx = int(entry['index'])
            name = str(entry.get('name') or '')
            if comp_id is not None:
                comp = target_comps.get(comp_id) or {}
                mname = str(comp.get('mesh_name') or '').casefold()
            fallback_name = name or f'bone_{len(bone_paths)}'
        else:
            name = str(entry)
            fallback_name = name

        pkg_path = ''
        pkg_mat: np.ndarray | None = None
        if comp_id is not None and slot_idx is not None and comp_id in comp_palettes:
            pal_paths, pal_mats = comp_palettes[comp_id]
            if 0 <= slot_idx < len(pal_paths):
                pkg_path = pal_paths[slot_idx]
                if pal_mats is not None and slot_idx < pal_mats.shape[0]:
                    pkg_mat = pal_mats[slot_idx]

        if prefer_bem16_space and pkg_path and pkg_mat is not None:
            bindposes.append(pkg_mat)
            bone_paths.append(pkg_path)
            matched += 1
            continue

        retarget_src = node_to_source.get(pkg_path, '') if pkg_path else ''
        candidates = [p for p in (retarget_src, pkg_path, name) if p]
        hit = _lookup_in_indices(mname, slot_idx, candidates)
        if hit is not None:
            bindposes.append(hit[0])
            bone_paths.append(hit[1])
            matched += 1
        elif pkg_path and pkg_mat is not None:
            bindposes.append(pkg_mat)
            bone_paths.append(retarget_src or pkg_path)
            matched += 1
        else:
            bindposes.append(_IDENTITY_4X4)
            bone_paths.append(retarget_src or pkg_path or fallback_name)

    if matched == 0:
        return None, None
    return np.asarray(bindposes, dtype='<f4').reshape((-1, 16)), bone_paths


def _decode_sparse_position_deltas(raw: bytes, vertex_count: int) -> list[tuple[int, float, float, float]]:
    """Decode a BEM 1.3 ``sparse-position-f32`` payload into ``[(vidx, dx, dy, dz), ...]``."""
    if len(raw) < 4:
        return []
    header_len = struct.unpack_from('<I', raw, 0)[0]
    if 4 + header_len > len(raw):
        return []
    try:
        hdr = json.loads(raw[4:4 + header_len].decode('utf-8'))
    except (UnicodeDecodeError, ValueError):
        return []
    count = int(hdr.get('count') or 0)
    offset = 4 + header_len
    rec_size = 16  # <I3f
    if count <= 0 or offset + count * rec_size > len(raw):
        return []
    out: list[tuple[int, float, float, float]] = []
    for i in range(count):
        vidx, dx, dy, dz = struct.unpack_from('<I3f', raw, offset + i * rec_size)
        if vidx < vertex_count:
            out.append((int(vidx), float(dx), float(dy), float(dz)))
    return out


def _decode_bem_mesh_streams(mesh: dict[str, Any], payloads: dict[int, bytes]) -> dict[str, Any]:
    """Decode BEM stream 0 (pos + packed TBN), stream 1 (UV0 + UV1), stream 2 (skin), and indices."""
    vcount = int(mesh['vertex_count'])
    streams = mesh['streams']
    s0_raw = payloads[int(streams[0]['payload'])]
    s0_stride = int(streams[0]['stride'])
    rows0 = np.frombuffer(s0_raw, dtype=np.uint8).reshape((vcount, s0_stride))

    pos = rows0[:, :12].copy().view('<f4').reshape((vcount, 3)).astype(np.float32)
    normals: np.ndarray | None = None
    tangents: np.ndarray | None = None
    if s0_stride >= 16:
        encoded = rows0[:, 12:16].copy().view('<u4').ravel()
        normals = decode_normals_10_10_10_2(encoded)
        tangents = decode_packed_tangents(encoded, normals)

    if len(streams) >= 2:
        s1_raw = payloads[int(streams[1]['payload'])]
        s1_stride = int(streams[1]['stride'])
        rows1 = np.frombuffer(s1_raw, dtype=np.uint8).reshape((vcount, s1_stride))
        uv0 = rows1[:, :8].copy().view('<f4').reshape((vcount, 2)).astype(np.float32)
        uv0[:, 1] = 1.0 - uv0[:, 1]
        uv1: np.ndarray | None = None
        if s1_stride >= 12:
            uv1 = rows1[:, 8:12].astype(np.int8).astype(np.float32) / 127.0
    else:
        uv0 = np.zeros((vcount, 2), dtype=np.float32)
        uv1 = None

    skin = _decode_bem_skin_stream(mesh, payloads)

    isize = int(mesh.get('index_size', 4))
    idx_dtype = '<u2' if isize == 2 else '<u4'
    mesh_indices: np.ndarray | None = None
    if 'indices' in mesh:
        mesh_indices = np.frombuffer(payloads[int(mesh['indices'])], dtype=idx_dtype).astype(np.uint32)

    draw_indices: list[np.ndarray] = []
    cursor = 0
    for d in mesh.get('draws') or []:
        if 'indices' in d:
            arr = np.frombuffer(payloads[int(d['indices'])], dtype=idx_dtype).astype(np.uint32)
            draw_indices.append(arr)
        elif mesh_indices is not None:
            cnt = int(d.get('count', 0))
            start = int(d.get('start', cursor))
            draw_indices.append(mesh_indices[start:start + cnt])
            cursor = start + cnt
        else:
            draw_indices.append(np.zeros((0,), dtype=np.uint32))

    return {
        'vertices': pos,
        'normals': normals if normals is not None else np.zeros((0,), dtype=np.float32),
        'tangents': tangents if tangents is not None else np.zeros((0,), dtype=np.float32),
        'uv0': uv0,
        'uv1': uv1 if uv1 is not None else np.zeros((0,), dtype=np.float32),
        'skin_weights': skin[0] if skin else None,
        'skin_bones': skin[1] if skin else None,
        'mesh_indices': mesh_indices,
        'draw_indices': draw_indices,
    }


def _safe_ident(raw: str, prefix: str) -> str:
    cleaned = re.sub(r'[^A-Za-z0-9_]+', '_', str(raw or '')).strip('_')
    if not cleaned:
        cleaned = '0'
    return f'${prefix}_{cleaned}'


def _eval_bem_pred(pred: Any, choices: dict[str, str]) -> bool:
    if pred is None or pred is True:
        return True
    if pred is False:
        return False
    if not isinstance(pred, dict):
        return bool(pred)
    if 'eq' in pred:
        pair = pred['eq']
        return len(pair) == 2 and choices.get(str(pair[0])) == str(pair[1])
    if 'all' in pred:
        return all(_eval_bem_pred(p, choices) for p in (pred['all'] or []))
    if 'any' in pred:
        return any(_eval_bem_pred(p, choices) for p in (pred['any'] or []))
    if 'not' in pred:
        return not _eval_bem_pred(pred['not'], choices)
    return True


def _bem_pred_to_expr(pred: Any, group_vars: dict[str, tuple[str, dict[str, int]]]) -> str:
    """Translate a BEM 1.1 predicate dict into an EFF viewer expression string."""
    if pred is None or pred is True:
        return ''
    if pred is False:
        return 'false'
    if not isinstance(pred, dict):
        return '' if pred else 'false'
    if 'eq' in pred:
        pair = pred['eq']
        if len(pair) != 2:
            return 'false'
        gid, cid = str(pair[0]), str(pair[1])
        info = group_vars.get(gid)
        if not info:
            return 'false'
        var, cmap = info
        if cid not in cmap:
            return 'false'
        return f'{var} == {cmap[cid]}'
    if 'all' in pred:
        parts = [_bem_pred_to_expr(p, group_vars) for p in (pred['all'] or [])]
        if any(p == 'false' for p in parts):
            return 'false'
        parts = [p for p in parts if p]
        if not parts:
            return ''
        if len(parts) == 1:
            return parts[0]
        return '(' + ' && '.join(parts) + ')'
    if 'any' in pred:
        parts = [_bem_pred_to_expr(p, group_vars) for p in (pred['any'] or [])]
        if any(p == '' for p in parts):
            return ''
        parts = [p for p in parts if p != 'false']
        if not parts:
            return 'false'
        if len(parts) == 1:
            return parts[0]
        return '(' + ' || '.join(parts) + ')'
    if 'not' in pred:
        inner = _bem_pred_to_expr(pred['not'], group_vars)
        if inner == '':
            return 'false'
        if inner == 'false':
            return ''
        return f'!({inner})'
    return ''


def _and_expr(a: str, b: str) -> str:
    if a == 'false' or b == 'false':
        return 'false'
    if not a:
        return b
    if not b:
        return a
    if a == b:
        return a
    return f'({a}) && ({b})'


def _or_expr(exprs: list[str]) -> str:
    if any(e == '' for e in exprs):
        return ''
    uniq = list(dict.fromkeys(e for e in exprs if e and e != 'false'))
    if not uniq:
        return 'false'
    if len(uniq) == 1:
        return uniq[0]
    return '(' + ' || '.join(uniq) + ')'


def _find_official_source_dir(ctx: Any, actor: str, char_id: str) -> Path | None:
    from studio.core.official_sources import find_official_character_source
    return find_official_character_source(
        ctx.data_root,
        internal=char_id,
        actor=actor,
        resource_root=getattr(ctx, 'resource_root', None),
    )


def describe_bem_for_viewer(ctx: Any, bem_path: Path) -> dict[str, Any]:
    """Build a viewer ``PackageModel`` from a ``.bem`` or BEM-ZIP package."""
    from studio.viewer.package_descriptor import describe_package, extract_material_props, resolve_toon_textures

    src = Path(bem_path).resolve()
    version, manifest, _entries = read_bem_manifest(src)
    char_id = extract_target_character_id(manifest)
    actor = ''
    m_actor = re.match(r'^chr_\d+_([a-z0-9]+)', char_id, re.I)
    if m_actor:
        actor = m_actor.group(1).lower()

    official_dir = _find_official_source_dir(ctx, actor, char_id)
    skel_catalog = (
        load_skeleton_catalog(char_id, ctx.data_root, getattr(ctx, 'resource_root', None))
        if char_id
        else None
    )
    skel_catalog_src = str((skel_catalog or {}).get('_source_path') or '')
    stat = src.stat()
    digest = hashlib.md5(
        f'bem-v5|{src}|{stat.st_size}|{int(stat.st_mtime)}|{official_dir or ""}|{skel_catalog_src}'.encode('utf-8'),
        usedforsecurity=False,
    ).hexdigest()[:16]
    cache_root = (ctx.data_root / Work.VIEWER_MESHES / 'bem').resolve()
    cache_dir = (cache_root / digest).resolve()
    (cache_dir / 'meshes').mkdir(parents=True, exist_ok=True)
    (cache_dir / 'textures').mkdir(parents=True, exist_ok=True)
    prune_viewer_cache(cache_root, cache_dir)

    payloads = read_bem_payloads(src)

    # Write cached DDS files for all BEM textures
    textures_meta: dict[str, dict[str, Any]] = {}
    for tidx, tex in enumerate(manifest.get('textures') or []):
        orig_name = str(tex.get('original_name') or f'tex_{tidx}')
        tkey = f'TextureBem_{tidx}'
        rel_dds = f'textures/tex_{tidx}.dds'
        dds_file = cache_dir / rel_dds
        if not dds_file.is_file():
            raw_mip = payloads.get(int(tex['payload']), b'')
            wrapped = _wrap_raw_dds(
                int(tex['width']),
                int(tex['height']),
                int(tex.get('mips', 1)),
                int(tex['format']),
                bool(tex.get('srgb', False)),
                raw_mip,
            )
            if wrapped:
                dds_file.write_bytes(wrapped)
        if dds_file.is_file():
            textures_meta[tkey] = {
                'dds': rel_dds,
                'path': '',
                'linear': not bool(tex.get('srgb', False)),
                'sourceAsset': orig_name,
            }

    # Optional official character source for skeleton, bindposes, baseParts & native toon materials
    official_model = describe_package(official_dir) if official_dir else None
    skin_index = load_official_skin_index(official_dir) if official_dir else None
    skeletons = mirror_official_skeletons(official_dir, official_model, cache_dir) if official_dir else {}
    catalog_skin_index = _build_skin_index_from_skeleton_catalog(skel_catalog) if skel_catalog else None
    bem16_ctx = _extract_bem16_skeleton_context(manifest, payloads)
    prefer_bem16_space = not bool(skeletons) and bool(bem16_ctx and bem16_ctx.get('effskel_nodes'))
    if not skeletons:
        synth_nodes = (
            bem16_ctx['effskel_nodes']
            if (bem16_ctx and bem16_ctx.get('effskel_nodes'))
            else (catalog_skin_index['effskel_nodes'] if (catalog_skin_index and catalog_skin_index.get('effskel_nodes')) else [])
        )
        if synth_nodes:
            (cache_dir / 'skeletons').mkdir(parents=True, exist_ok=True)
            skel_stem = re.sub(r'[^A-Za-z0-9_.-]+', '_', char_id or src.stem) or 'bem'
            dst_rel = f'skeletons/{skel_stem}.skeleton'
            dst_file = cache_dir / dst_rel
            if not dst_file.is_file():
                dst_file.write_bytes(_encode_effskel_v2(synth_nodes))
            skeletons['Skeleton0'] = {'path': dst_rel}
    official_mats_by_name: dict[str, tuple[str, dict[str, Any], str]] = {}
    if official_model:
        for mk, mv in (official_model.get('materials') or {}).items():
            payload = (official_model.get('materialPayloads') or {}).get(mk, '')
            m_name = ''
            for line in payload.splitlines():
                if line.startswith('name='):
                    m_name = line.split('=', 1)[1].strip()
                    break
            for alias in (mk.removeprefix('Material'), m_name):
                if alias:
                    official_mats_by_name[alias.casefold()] = (mk, mv, payload)

    target = manifest.get('target') or {}
    target_comps = {int(c['id']): c for c in (target.get('components') or [])}

    # Switch controls: BEM 1.1+ option_groups OR BEM 1.0 appearances
    switch_groups: list[dict[str, Any]] = []
    constants: dict[str, dict[str, Any]] = {}
    option_groups = manifest.get('option_groups') or []
    appearances = manifest.get('appearances') or []

    group_vars: dict[str, tuple[str, dict[str, int]]] = {}
    default_choices: dict[str, str] = {}
    if option_groups:
        used_vars: set[str] = set()
        for gidx, grp in enumerate(option_groups):
            gid = str(grp.get('id') or f'g{gidx}')
            gname = str(grp.get('name') or gid)
            choices = grp.get('choices') or []
            if not choices:
                continue
            var = _safe_ident(gid, 'opt')
            if var in used_vars:
                var = f'{var}_{gidx}'
            used_vars.add(var)
            cmap = {str(c.get('id') or idx): idx for idx, c in enumerate(choices)}
            def_cid = str(grp.get('default') or str(choices[0].get('id') or '0'))
            def_idx = cmap.get(def_cid, 0)
            default_choices[gid] = def_cid
            group_vars[gid] = (var, cmap)
            constants[var] = {'value': def_idx, 'persist': False}
            if len(choices) > 1:
                switch_groups.append({
                    'variable': var,
                    'name': gid,
                    'label': gname,
                    'key': '',
                    'type': 'cycle',
                    'defaultValue': def_idx,
                    'currentValue': def_idx,
                    'values': list(range(len(choices))),
                    'valuePartCounts': {},
                })
    elif len(appearances) > 1:
        constants['$appearance'] = {'value': 0, 'persist': False}
        switch_groups.append({
            'variable': '$appearance',
            'name': 'appearance',
            'label': 'Appearance',
            'key': '',
            'type': 'cycle',
            'defaultValue': 0,
            'currentValue': 0,
            'values': list(range(len(appearances))),
            'valuePartCounts': {},
        })

    # BEM 1.3 parameters & mesh_deformations
    shape_controls: list[dict[str, Any]] = []
    param_vars: dict[str, tuple[str, float, float, float]] = {}  # param_id -> (var, min, max, neutral)
    for pidx, param in enumerate(manifest.get('parameters') or []):
        pid = str(param.get('id') or f'p{pidx}')
        pname = str(param.get('name') or pid)
        pmin = float(param.get('min', 0.0))
        pmax = float(param.get('max', 1.0))
        pdef = float(param.get('default', 0.0))
        pvar = _safe_ident(pid, 'param')
        param_vars[pid] = (pvar, pmin, pmax, pdef)
        constants[pvar] = {'value': pdef, 'persist': False}
        shape_controls.append({
            'section': f'BemParam_{pid}',
            'variable': pvar,
            'label': pname,
            'min': str(pmin),
            'max': str(pmax),
        })

    deforms_by_mesh: dict[int, list[dict[str, Any]]] = {}
    for deform in manifest.get('mesh_deformations') or []:
        if isinstance(deform, dict) and 'mesh' in deform:
            deforms_by_mesh.setdefault(int(deform['mesh']), []).append(deform)

    # Compute mesh-level visibility expressions & default-replaced official assets
    mesh_vis_exprs: dict[int, str] = {}
    mesh_default_vis: dict[int, bool] = {}
    hidden_or_replaced_assets: set[str] = set()

    if appearances:
        mesh_apps: dict[int, list[int]] = {}
        for app_idx, app in enumerate(appearances):
            for op in app.get('components') or []:
                tid = int(op['target'])
                comp = target_comps.get(tid) or {}
                mname = str(comp.get('mesh_name') or f'comp_{tid}')
                if op.get('operation') == 'replace' and 'mesh' in op:
                    mesh_apps.setdefault(int(op['mesh']), []).append(app_idx)
                    if app_idx == 0:
                        hidden_or_replaced_assets.add(mname.casefold())
                elif op.get('operation') == 'hide' and app_idx == 0:
                    hidden_or_replaced_assets.add(mname.casefold())
        for midx, apps in mesh_apps.items():
            mesh_vis_exprs[midx] = ' || '.join(f'$appearance == {i}' for i in apps) if len(appearances) > 1 else ''
            mesh_default_vis[midx] = 0 in apps
    else:
        mesh_pred_exprs: dict[int, list[str]] = {}
        mesh_pred_default: dict[int, bool] = {}
        for rule in manifest.get('component_rules') or []:
            tid = int(rule['target'])
            comp = target_comps.get(tid) or {}
            mname = str(comp.get('mesh_name') or f'comp_{tid}')
            for cand in rule.get('candidates') or []:
                op = cand.get('operation')
                when = cand.get('when', True)
                is_def = _eval_bem_pred(when, default_choices)
                if is_def and op in ('replace', 'hide'):
                    hidden_or_replaced_assets.add(mname.casefold())
                if op == 'replace' and 'mesh' in cand:
                    midx = int(cand['mesh'])
                    mesh_pred_exprs.setdefault(midx, []).append(_bem_pred_to_expr(when, group_vars))
                    if is_def:
                        mesh_pred_default[midx] = True
        for midx in range(len(manifest.get('meshes') or [])):
            if midx in mesh_pred_exprs:
                mesh_vis_exprs[midx] = _or_expr(mesh_pred_exprs[midx])
                mesh_default_vis[midx] = bool(mesh_pred_default.get(midx, False))
            else:
                mesh_vis_exprs[midx] = ''
                mesh_default_vis[midx] = True

    meshes_meta: dict[str, dict[str, Any]] = {}
    mesh_meta: dict[str, dict[str, Any]] = {}
    materials: dict[str, dict[str, Any]] = {}
    material_payloads: dict[str, str] = {}
    parts: dict[str, dict[str, Any]] = {}
    replaces: dict[str, dict[str, Any]] = {}
    part_groups_list: list[dict[str, Any]] = []
    any_skinned = False

    def _build_material_for_draw(midx: int, didx: int, draw: dict[str, Any]) -> str:
        mat_name = str(draw.get('material_name') or f'BemMat_{midx}_{didx}')
        mat_key = f'MaterialBem_{midx}_{didx}'
        if mat_key in materials:
            return mat_key
        tex_bindings: dict[str, str] = {}
        base_payload = ''
        off_hit = official_mats_by_name.get(mat_name.casefold())
        if off_hit:
            base_payload = off_hit[2]
        draw_tex_ids = [t for t in (draw.get('textures') or []) if isinstance(t, int)]
        override_by_orig: dict[str, str] = {}
        for tid in draw_tex_ids:
            tkey = f'TextureBem_{tid}'
            if tkey in textures_meta:
                orig = str(textures_meta[tkey].get('sourceAsset') or '').casefold()
                if orig:
                    override_by_orig[orig] = tkey
        if base_payload and override_by_orig:
            for line in base_payload.splitlines():
                s = line.strip()
                if s.startswith('texture.') and '=' in s:
                    k, v = s.split('=', 1)
                    slot_name = k[8:].strip()
                    asset = re.sub(r'_\d+$', '', re.sub(r'^Texture', '', v.strip())).casefold()
                    if asset in override_by_orig:
                        tex_bindings[slot_name] = override_by_orig[asset]
        if not tex_bindings and override_by_orig:
            for orig, tkey in override_by_orig.items():
                if orig.endswith('_d') or 'diffuse' in orig or 'base' in orig:
                    tex_bindings.setdefault('_BaseMap', tkey)
                elif orig.endswith('_n') or 'normal' in orig:
                    tex_bindings.setdefault('_BumpMap', tkey)
                elif orig.endswith('_m') or 'mask' in orig:
                    tex_bindings.setdefault('_MetallicGlossMap', tkey)
            if '_BaseMap' not in tex_bindings:
                tex_bindings['_BaseMap'] = next(iter(override_by_orig.values()))

        materials[mat_key] = {'path': '', 'sourcePath': '', 'textureBindings': tex_bindings}
        if base_payload:
            material_payloads[mat_key] = base_payload
        return mat_key

    for midx, mesh in enumerate(manifest.get('meshes') or []):
        draws = mesh.get('draws') or []
        if not draws:
            continue
        vcount = int(mesh['vertex_count'])
        first_draw = draws[0]
        mat_comp_id = int(first_draw.get('material_component', 0))
        comp = target_comps.get(mat_comp_id) or {}
        target_asset = str(comp.get('mesh_name') or f'bem_mesh_{midx}')

        # Group draws by canonical per-draw `when` predicate so BEM 1.1 conditional draws toggle independently
        draw_groups: list[tuple[Any, list[tuple[int, dict[str, Any]]]]] = []
        by_when_key: dict[str, int] = {}
        for didx, d in enumerate(draws):
            w = d.get('when', True)
            wkey = json.dumps(w, sort_keys=True)
            if wkey not in by_when_key:
                by_when_key[wkey] = len(draw_groups)
                draw_groups.append((w, []))
            draw_groups[by_when_key[wkey]][1].append((didx, d))

        # Decode vertex streams + skin + morphs once for this BEM mesh
        decoded: dict[str, Any] | None = None
        bindposes, bone_paths = _resolve_bem_mesh_skin(
            mesh,
            target_comps,
            skin_index,
            fallback_skin_index=catalog_skin_index,
            bem16_ctx=bem16_ctx,
            prefer_bem16_space=prefer_bem16_space,
        )
        has_skin_palette = bindposes is not None and bone_paths is not None and len(bone_paths) > 0
        if has_skin_palette:
            any_skinned = True

        # Decode BEM 1.3 morph blend frames for this mesh
        blend_frames: list[tuple[str, list[tuple[int, float, float, float]]]] = []
        shape_bindings: dict[str, str] = {}
        for deform in deforms_by_mesh.get(midx) or []:
            channels = deform.get('channels') or ([deform] if 'parameter' in deform and 'frames' in deform else [])
            for ch_idx, ch in enumerate(channels):
                pid = str(ch.get('parameter') or '')
                pinfo = param_vars.get(pid)
                if not pinfo:
                    continue
                pvar, pmin, pmax, pdef = pinfo
                frames = ch.get('frames') or []
                # Choose highest-magnitude non-neutral frame for viewer slider preview
                best_frame = None
                best_dist = 0.0
                for fr in frames:
                    if fr.get('neutral') or 'payload' not in fr:
                        continue
                    dist = abs(float(fr.get('value', 0.0)) - pdef)
                    if dist >= best_dist:
                        best_dist = dist
                        best_frame = fr
                if best_frame is None:
                    continue
                raw_delta = payloads.get(int(best_frame['payload']), b'')
                deltas = _decode_sparse_position_deltas(raw_delta, vcount)
                if not deltas:
                    continue
                span = float(best_frame.get('value', 1.0)) - pdef
                if abs(span) > 1e-6 and abs(span - 1.0) > 1e-4:
                    inv_span = 1.0 / span
                    deltas = [(vi, dx * inv_span, dy * inv_span, dz * inv_span) for vi, dx, dy, dz in deltas]
                fname = f'{pid}_{ch_idx}' if pid in shape_bindings else pid
                blend_frames.append((fname, deltas))
                shape_bindings[fname] = pvar

        base_pname = re.sub(r'^S_actor_[a-z0-9]+_', '', target_asset, flags=re.I)
        base_pname = re.sub(r'_lod\d+$', '', base_pname, flags=re.I) or f'mesh_{midx}'
        grp_part_entries: list[dict[str, Any]] = []
        rep_part_names: list[str] = []

        for g_i, (draw_when, group_draws) in enumerate(draw_groups):
            suffix = '' if len(draw_groups) == 1 else f'_g{g_i}'
            mkey = f'MeshBem_{midx}{suffix}'
            rel_mesh = f'meshes/mesh_{midx}{suffix}.mesh'
            mesh_file = cache_dir / rel_mesh

            if not mesh_file.is_file():
                if decoded is None:
                    decoded = _decode_bem_mesh_streams(mesh, payloads)
                chunks: list[np.ndarray] = []
                submeshes: list[tuple[int, int, int, int, int, int]] = []
                cursor = 0
                for didx, _d in group_draws:
                    arr = decoded['draw_indices'][didx]
                    cnt = int(arr.size)
                    if cnt > 0:
                        chunks.append(arr)
                        submeshes.append((0, cursor, cnt, 0, 0, vcount))
                        cursor += cnt
                if not chunks:
                    continue
                all_idx = np.concatenate(chunks)
                skin_w = decoded['skin_weights'] if has_skin_palette else None
                skin_b = decoded['skin_bones'] if has_skin_palette else None
                if skin_b is not None and bone_paths:
                    skin_b = np.minimum(skin_b, len(bone_paths) - 1)
                if len(draw_groups) > 1:
                    compacted = compact_indexed_mesh(
                        all_idx,
                        vertices=decoded['vertices'],
                        normals=decoded['normals'] if decoded['normals'].size else None,
                        tangents=decoded['tangents'] if decoded['tangents'].size else None,
                        uvs=[decoded['uv0'], decoded['uv1'] if decoded['uv1'].size else None],
                        skin_weights=skin_w,
                        skin_bones=skin_b,
                        blend_frames=blend_frames or None,
                    )
                    submeshes = [(t, s, c, b, fv, compacted['vertex_count']) for (t, s, c, b, fv, _vc) in submeshes]
                    write_effmesh(
                        mesh_file,
                        name=target_asset,
                        vertices=compacted['vertices'],
                        normals=compacted['normals'],
                        tangents=compacted['tangents'],
                        uvs=compacted['uvs'],
                        indices=compacted['indices'],
                        submeshes=submeshes,
                        skin_weights=compacted['skin_weights'],
                        skin_bones=compacted['skin_bones'],
                        bindposes=bindposes if has_skin_palette else None,
                        bone_paths=bone_paths if has_skin_palette else None,
                        blend_frames=compacted['blend_frames'] or None,
                        source='bem-viewer',
                    )
                else:
                    write_effmesh(
                        mesh_file,
                        name=target_asset,
                        vertices=decoded['vertices'],
                        normals=decoded['normals'] if decoded['normals'].size else None,
                        tangents=decoded['tangents'] if decoded['tangents'].size else None,
                        uvs=[decoded['uv0'], decoded['uv1'] if decoded['uv1'].size else None],
                        indices=all_idx,
                        submeshes=submeshes,
                        skin_weights=skin_w,
                        skin_bones=skin_b,
                        bindposes=bindposes if has_skin_palette else None,
                        bone_paths=bone_paths if has_skin_palette else None,
                        blend_frames=blend_frames or None,
                        source='bem-viewer',
                    )
            if not mesh_file.is_file():
                continue

            mat_slots = [_build_material_for_draw(midx, didx, d) for didx, d in group_draws]
            icnt = sum(int(d.get('count', 0)) for _didx, d in group_draws)
            meshes_meta[mkey] = {'path': rel_mesh}
            mesh_meta[mkey] = {
                'path': rel_mesh,
                'part': target_asset,
                'vertexCount': vcount,
                'indexCount': icnt,
                'shapeNames': [fn for fn, _ in blend_frames],
                'boneCount': len(bone_paths) if has_skin_palette and bone_paths else 0,
                'authorOffset': 0,
                'authorLength': mesh_file.stat().st_size,
                'authorHash': '',
                'material': str(group_draws[0][1].get('material_name') or ''),
            }

            pname = f'{base_pname}{suffix}'
            if pname in parts:
                pname = f'{pname}_{midx}'

            m_expr = mesh_vis_exprs.get(midx, '')
            d_expr = _bem_pred_to_expr(draw_when, group_vars) if option_groups else ''
            visible_expr = _and_expr(m_expr, d_expr)
            def_vis = bool(mesh_default_vis.get(midx, True)) and (
                _eval_bem_pred(draw_when, default_choices) if option_groups else True
            )

            part_entry: dict[str, Any] = {
                'mesh': mkey,
                'visible': visible_expr,
                'materialSlot': '0',
                'material': mat_slots[0] if mat_slots else '',
                'materials': mat_slots,
                'defaultVisible': True if visible_expr else def_vis,
            }
            if shape_bindings:
                part_entry['shapeBindings'] = dict(shape_bindings)
            parts[pname] = part_entry
            rep_part_names.append(f'Part{pname}')
            grp_part_entries.append({
                'name': pname,
                'displayName': pname.replace('_', ' ').title(),
                'defaultVisible': def_vis,
            })

        if rep_part_names:
            replaces[f'Bem_{midx}'] = {
                'targetAsset': target_asset,
                'targetPath': '',
                'parts': rep_part_names,
                'handling': 'skip',
            }
            part_groups_list.append({
                'key': f'bem_{midx}',
                'label': base_pname.replace('_', ' ').title(),
                'parts': grp_part_entries,
            })

    material_props = extract_material_props(
        material_payloads,
        {key: info.get('textureBindings') or {} for key, info in materials.items()},
    )
    has_animation = bool(skeletons) and any_skinned

    tex_cache_dir = (ctx.data_root / Work.TEXTURES).resolve()
    tex_cache_dir.mkdir(parents=True, exist_ok=True)
    root_id = ctx.register_dynamic_root('viewer-bem', cache_dir)
    tex_cache_root_id = ctx.register_dynamic_root('viewer-texcache-v2', tex_cache_dir)

    model: dict[str, Any] = {
        'id': str(manifest.get('package_id') or src.stem),
        'format': f'BEM v{version}',
        'ecosystem': 'bem',
        'capabilities': {
            'animation': has_animation,
            'expressions': has_animation,
            'saveState': False,
        },
        'actor': actor,
        'keySwitchEnabled': False,
        'constants': constants,
        'textures': textures_meta,
        'materials': materials,
        'materialPayloads': material_payloads,
        'materialProps': material_props,
        'meshes': meshes_meta,
        'skeletons': skeletons,
        'meshMeta': mesh_meta,
        'parts': parts,
        'partGroups': part_groups_list,
        'replaces': replaces,
        'keySwitches': [],
        'switchGroups': switch_groups,
        'shapeControls': shape_controls,
        'stateIni': None,
        'rootId': root_id,
        'packageDir': str(cache_dir),
        'sourceFile': str(src),
        'texCacheDir': str(tex_cache_dir),
        'texCacheRootId': tex_cache_root_id,
    }
    model['toonTextures'] = resolve_toon_textures(ctx, model)

    if actor:
        wf_key = resolve_character_key(actor)
        if wf_key:
            roster = {entry['internal'].casefold(): entry for entry in list_characters()}
            char_entry = roster.get(wf_key.casefold())
            if char_entry:
                model['charId'] = char_entry['id']
                model['charDisplay'] = char_entry['display_name']

    # Inherit unreplaced official base parts so head/face/body fill in around replaced outfit pieces
    if official_model and official_dir:
        base = dict(official_model)
        base['parts'] = {
            name: part
            for name, part in (official_model.get('parts') or {}).items()
            if part.get('sourceAsset')
            and part['sourceAsset'].casefold() not in hidden_or_replaced_assets
            and part.get('defaultVisible')
        }
        if base['parts']:
            base.update(
                rootId=ctx.register_dynamic_root('viewer-base', official_dir),
                packageDir=str(official_dir),
                texCacheDir=str(tex_cache_dir),
                texCacheRootId=tex_cache_root_id,
            )
            base['toonTextures'] = resolve_toon_textures(ctx, base)
            model['baseParts'] = base

    if has_animation and actor:
        from studio.viewer.local_companions import attach_actor_companions

        attach_actor_companions(ctx, model, actor, tex_cache_dir, tex_cache_root_id)

    return model
