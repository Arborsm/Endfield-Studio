"""Pure-Python EFFMESH binary reader (metadata/bone_paths/bindposes) and full writer.

Matches ``apps/studio-desktop/src/viewer/effmesh.ts:decodeEffMesh`` byte-for-byte,
including optional skinning (``skinWeights`` + ``skinBones``), ``bindposes``,
``bonePaths``, and sparse morph targets (``blendVertices`` + ``blendFrames``).
"""
from __future__ import annotations

import struct
import zlib
from pathlib import Path
from typing import Any, Sequence

import numpy as np

MAGIC_EFFMESH = b'EFFMESH\x00'
EFFMESH_MAX_UNCOMPRESSED = 512 * 1024 * 1024


def is_effmesh_v7(data: bytes | bytearray | memoryview) -> bool:
    """Return True if ``data`` starts with an EFFMESH v7 compressed header."""
    if len(data) < 12:
        return False
    view = memoryview(data)
    return bytes(view[:8]) == MAGIC_EFFMESH and struct.unpack_from('<i', view, 8)[0] == 7


def unwrap_effmesh_bytes(data: bytes) -> bytes:
    """Transparently decompress EFFMESH v7 (zlib-wrapped v6) snapshots.

    Wire format: ``b'EFFMESH\\x00'`` (8B) + ``version=7`` (``<i``) +
    ``raw_len`` (``<I``, ``12 <= raw_len <= EFFMESH_MAX_UNCOMPRESSED``) +
    RFC 1950 zlib stream (no unused trailing bytes) decompressing to exact
    ``raw_len`` bytes starting with ``b'EFFMESH\\x00'`` + ``version=6`` (``<i``).
    Non-v7 EFFMESH buffers (e.g. v1/v6) pass through unchanged.
    """
    raw_in = bytes(data) if not isinstance(data, bytes) else data
    if len(raw_in) < 12 or raw_in[:8] != MAGIC_EFFMESH:
        raise ValueError('not an EFF mesh')
    version, = struct.unpack_from('<i', raw_in, 8)
    if version != 7:
        return raw_in
    if len(raw_in) < 16:
        raise ValueError('truncated EFF mesh')
    raw_len, = struct.unpack_from('<I', raw_in, 12)
    if raw_len < 12 or raw_len > EFFMESH_MAX_UNCOMPRESSED:
        raise ValueError('invalid compressed EFF mesh extent')
    decomp = zlib.decompressobj()
    try:
        raw = decomp.decompress(raw_in[16:], raw_len + 1)
        if len(raw) <= raw_len:
            raw += decomp.flush()
    except zlib.error as exc:
        raise ValueError(f'corrupted compressed EFF mesh: {exc}') from exc
    if decomp.unused_data:
        raise ValueError('unexpected trailing EFF mesh data')
    if not decomp.eof:
        raise ValueError('truncated compressed EFF mesh')
    if (
        len(raw) != raw_len
        or raw[:8] != MAGIC_EFFMESH
        or struct.unpack_from('<i', raw, 8)[0] != 6
    ):
        raise ValueError('compressed EFF mesh payload mismatch')
    return raw


def wrap_effmesh_v7(v6_data: bytes, level: int = 6) -> bytes:
    """Wrap an uncompressed EFFMESH v6 snapshot into EFFMESH v7 (zlib) format."""
    raw = bytes(v6_data) if not isinstance(v6_data, bytes) else v6_data
    if (
        len(raw) < 12
        or raw[:8] != MAGIC_EFFMESH
        or struct.unpack_from('<i', raw, 8)[0] != 6
    ):
        raise ValueError('EFFMESH v7 wrapper requires an EFFMESH v6 payload')
    if len(raw) > EFFMESH_MAX_UNCOMPRESSED:
        raise ValueError('EFFMESH payload exceeds maximum uncompressed extent')
    compressed = zlib.compress(raw, level)
    return MAGIC_EFFMESH + struct.pack('<iI', 7, len(raw)) + compressed


def _encode_varint(n: int) -> bytes:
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


def _encode_str(s: str) -> bytes:
    raw = str(s or '').encode('utf-8')
    return _encode_varint(len(raw)) + raw


def _read_varint(buf: bytes, pos: int) -> tuple[int, int]:
    val = 0
    shift = 0
    while True:
        b = buf[pos]
        pos += 1
        val |= (b & 0x7F) << shift
        if not (b & 0x80):
            return val, pos
        shift += 7


def _read_str(buf: bytes, pos: int) -> tuple[str, int]:
    ln, pos = _read_varint(buf, pos)
    return buf[pos:pos + ln].decode('utf-8', errors='replace'), pos + ln


def read_effmesh_skin_metadata(path: Path) -> dict[str, Any]:
    """Read ``name``, ``vertex_count``, ``index_count``, ``bindposes`` (N,16) and ``bone_paths`` from a raw ``EFFMESH\\0``."""
    data = Path(path).read_bytes()
    if not data.startswith(MAGIC_EFFMESH):
        raise ValueError(f'not a raw EFFMESH file: {path}')
    data = unwrap_effmesh_bytes(data)
    pos = 8
    _ver = struct.unpack_from('<i', data, pos)[0]
    pos += 4
    _coord, pos = _read_str(data, pos)
    _source, pos = _read_str(data, pos)
    name, pos = _read_str(data, pos)
    vcount = struct.unpack_from('<i', data, pos)[0]
    pos += 4

    # Skip vertices, normals, tangents, colors, 8 uv arrays
    for _ in range(12):
        cnt = struct.unpack_from('<i', data, pos)[0]
        pos += 4 + max(0, cnt) * 4

    # Indices
    icnt = struct.unpack_from('<i', data, pos)[0]
    pos += 4 + max(0, icnt) * 4

    # Submeshes (6 * 4 bytes each)
    scnt = struct.unpack_from('<i', data, pos)[0]
    pos += 4 + max(0, scnt) * 24

    # Skin (8 * 4 bytes each)
    skcnt = struct.unpack_from('<i', data, pos)[0]
    pos += 4 + max(0, skcnt) * 32

    # Bindposes (16 float32 = 64 bytes each)
    bpcnt = struct.unpack_from('<i', data, pos)[0]
    pos += 4
    bp_bytes = max(0, bpcnt) * 64
    bindposes = (
        np.frombuffer(data[pos:pos + bp_bytes], dtype='<f4').reshape((bpcnt, 16)).copy()
        if bpcnt > 0
        else np.zeros((0, 16), dtype='<f4')
    )
    pos += bp_bytes

    # Bone hashes
    bhcnt = struct.unpack_from('<i', data, pos)[0]
    pos += 4 + max(0, bhcnt) * 4

    # Bone paths
    bp_paths_cnt = struct.unpack_from('<i', data, pos)[0]
    pos += 4
    bone_paths: list[str] = []
    for _ in range(max(0, bp_paths_cnt)):
        s, pos = _read_str(data, pos)
        bone_paths.append(s)
    if not bone_paths:
        bi_cnt = struct.unpack_from('<i', data, pos)[0]
        pos += 4
        for _ in range(max(0, bi_cnt)):
            s, pos = _read_str(data, pos)
            bone_paths.append(s)

    return {
        'name': name,
        'vertex_count': int(vcount),
        'index_count': int(icnt),
        'bindposes': bindposes,
        'bone_paths': bone_paths,
    }


def read_effmesh_bone_paths(path: Path) -> tuple[str, list[str]]:
    """Read ``(mesh_name, bone_paths)`` from a raw ``EFFMESH\\0`` file."""
    meta = read_effmesh_skin_metadata(path)
    return str(meta['name']), list(meta['bone_paths'])


def write_effmesh(
    path: Path,
    *,
    name: str,
    vertices: np.ndarray,
    normals: np.ndarray | None = None,
    tangents: np.ndarray | None = None,
    colors: np.ndarray | None = None,
    uvs: Sequence[np.ndarray | None] = (),
    indices: np.ndarray,
    submeshes: Sequence[tuple[int, int, int, int, int, int]] | None = None,
    skin_weights: np.ndarray | None = None,
    skin_bones: np.ndarray | None = None,
    bindposes: np.ndarray | Sequence[np.ndarray] | None = None,
    bone_paths: Sequence[str] | None = None,
    blend_frames: Sequence[tuple[str, Sequence[tuple[int, float, float, float]]]] | None = None,
    coordinate: str = 'unity',
    source: str = 'studio-viewer',
) -> Path:
    """Write a raw ``EFFMESH\\0`` binary file directly readable by ``effmesh.ts:decodeEffMesh``."""
    v = np.ascontiguousarray(vertices, dtype='<f4').reshape((-1, 3))
    vcount = int(v.shape[0])
    idx = np.ascontiguousarray(indices, dtype='<u4').ravel()
    icount = int(idx.shape[0])

    out = bytearray()
    out.extend(MAGIC_EFFMESH)
    out.extend(struct.pack('<i', 1))
    out.extend(_encode_str(coordinate))
    out.extend(_encode_str(source))
    out.extend(_encode_str(name))
    out.extend(struct.pack('<i', vcount))

    def _write_f32_arr(arr: np.ndarray | None) -> None:
        if arr is None or arr.size == 0:
            out.extend(struct.pack('<i', 0))
            return
        flat = np.ascontiguousarray(arr, dtype='<f4').ravel()
        out.extend(struct.pack('<i', int(flat.size)))
        out.extend(flat.tobytes())

    _write_f32_arr(v)
    _write_f32_arr(normals)
    _write_f32_arr(tangents)
    _write_f32_arr(colors)

    uv_slots = list(uvs)[:8]
    while len(uv_slots) < 8:
        uv_slots.append(None)
    for slot in uv_slots:
        _write_f32_arr(slot)

    out.extend(struct.pack('<i', icount))
    out.extend(idx.tobytes())

    if submeshes is None:
        sm_list = [(0, 0, icount, 0, 0, vcount)]
    else:
        sm_list = list(submeshes)
    out.extend(struct.pack('<i', len(sm_list)))
    for topo, start, count, base, firstv, vc in sm_list:
        out.extend(struct.pack('<i5I', int(topo), int(start), int(count), int(base), int(firstv), int(vc)))

    # Skinning: interleaved <4f4I records matching reader.records(count, 4, 4)
    has_skin = (
        skin_weights is not None
        and skin_bones is not None
        and bindposes is not None
        and bone_paths is not None
        and len(bone_paths) > 0
        and len(skin_weights) == vcount
    )
    if has_skin:
        sw = np.ascontiguousarray(skin_weights, dtype='<f4').reshape((vcount, 4))
        sb = np.ascontiguousarray(skin_bones, dtype='<u4').reshape((vcount, 4))
        skin_buf = np.empty((vcount, 8), dtype='<u4')
        skin_buf[:, :4] = sw.view('<u4')
        skin_buf[:, 4:8] = sb
        out.extend(struct.pack('<i', vcount))
        out.extend(skin_buf.tobytes())

        bp_arr = np.ascontiguousarray(bindposes, dtype='<f4').reshape((-1, 16))
        bp_count = int(bp_arr.shape[0])
        out.extend(struct.pack('<i', bp_count))
        out.extend(bp_arr.tobytes())

        out.extend(struct.pack('<i', 0))  # boneHashesCount
        out.extend(struct.pack('<i', len(bone_paths)))
        for p in bone_paths:
            out.extend(_encode_str(p))
        out.extend(struct.pack('<i', len(bone_paths)))
        for p in bone_paths:
            out.extend(_encode_str(p))
        out.extend(struct.pack('<i', 0))  # boneSourcesCount
        # candidateSlots MUST equal bindCount (effmesh.ts:223)
        out.extend(struct.pack('<i', bp_count))
        out.extend(b'\x00\x00\x00\x00' * bp_count)
    else:
        out.extend(struct.pack('<i', 0))  # skinCount
        out.extend(struct.pack('<i', 0))  # bindCount
        out.extend(struct.pack('<i', 0))  # boneHashesCount
        out.extend(struct.pack('<i', 0))  # bonePathsCount
        out.extend(struct.pack('<i', 0))  # boneIndexPathsCount
        out.extend(struct.pack('<i', 0))  # boneSourcesCount
        out.extend(struct.pack('<i', 0))  # candidateSlots

    # Blend shapes: reader.records(blendVertexCount, 9, 1) -> <9fI per delta record
    if blend_frames:
        bv_bytes = bytearray()
        frame_entries: list[tuple[str, int, int]] = []
        cursor = 0
        for fname, deltas in blend_frames:
            cnt = 0
            for vidx, dx, dy, dz in deltas:
                if 0 <= int(vidx) < vcount:
                    bv_bytes.extend(struct.pack('<9fI', float(dx), float(dy), float(dz), 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, int(vidx)))
                    cnt += 1
            frame_entries.append((fname, cursor, cnt))
            cursor += cnt
        out.extend(struct.pack('<i', cursor))
        out.extend(bv_bytes)
        out.extend(struct.pack('<i', len(frame_entries)))
        for fname, first_v, cnt_v in frame_entries:
            out.extend(_encode_str(fname))
            out.extend(struct.pack('<IIBBB', first_v, cnt_v, 1, 0, 0))
        out.extend(struct.pack('<i', 0))  # blendChannelCount
        out.extend(struct.pack('<i', len(frame_entries)))
        for _ in frame_entries:
            out.extend(struct.pack('<f', 100.0))
    else:
        out.extend(struct.pack('<i', 0))  # blendVertexCount
        out.extend(struct.pack('<i', 0))  # blendFrameCount
        out.extend(struct.pack('<i', 0))  # blendChannelCount
        out.extend(struct.pack('<i', 0))  # blendWeights floatArray count

    out.extend(struct.pack('<i', 0))  # additionalCount

    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + '.tmp')
    tmp.write_bytes(bytes(out))
    tmp.replace(target)
    return target


def load_official_skin_index(official_dir: Path) -> dict[str, Any]:
    """Index official ``*_postmodel.eff/meshes/*.mesh`` bindposes & full bone paths.

    Shared by the BEM and EFMI 3D viewer bridges so mod meshes inherit exact
    official inverse-bind matrices and skeleton paths for Three.js animation
    and facial expression playback.
    """
    meshes_dir = Path(official_dir) / 'meshes'
    by_mesh_slot: dict[tuple[str, int], tuple[np.ndarray, str]] = {}
    by_full_path: dict[str, tuple[np.ndarray, str]] = {}
    by_leaf: dict[str, tuple[np.ndarray, str]] = {}
    by_index_count: dict[int, dict[str, Any]] = {}
    if not meshes_dir.is_dir():
        return {
            'by_mesh_slot': by_mesh_slot,
            'by_full_path': by_full_path,
            'by_leaf': by_leaf,
            'by_index_count': by_index_count,
        }

    # Prefer LOD0 meshes first so their full bone palettes take precedence.
    mesh_files = sorted(
        meshes_dir.glob('*.mesh'),
        key=lambda p: (0 if '_lod0' in p.stem.lower() else 1, p.name.lower()),
    )
    for mf in mesh_files:
        try:
            meta = read_effmesh_skin_metadata(mf)
        except (OSError, ValueError, struct.error):
            continue
        mname = str(meta['name'] or mf.stem)
        bps: np.ndarray = meta['bindposes']
        bpaths: list[str] = meta['bone_paths']
        if len(bpaths) == 0 or bps.shape[0] != len(bpaths):
            continue
        icnt = int(meta['index_count'])
        if icnt > 0 and icnt not in by_index_count:
            by_index_count[icnt] = meta
        mkey = mname.casefold()
        for slot_i, full_path in enumerate(bpaths):
            mat = bps[slot_i]
            by_mesh_slot.setdefault((mkey, slot_i), (mat, full_path))
            # Also index without trailing _lod0 in case a catalog strips/keeps it
            if mkey.endswith('_lod0'):
                by_mesh_slot.setdefault((mkey[:-5], slot_i), (mat, full_path))
            else:
                by_mesh_slot.setdefault((mkey + '_lod0', slot_i), (mat, full_path))
            by_full_path.setdefault(full_path.casefold(), (mat, full_path))
            leaf = full_path.rsplit('/', 1)[-1].casefold()
            if leaf:
                by_leaf.setdefault(leaf, (mat, full_path))

    return {
        'by_mesh_slot': by_mesh_slot,
        'by_full_path': by_full_path,
        'by_leaf': by_leaf,
        'by_index_count': by_index_count,
    }


def mirror_official_skeletons(
    official_dir: Path,
    official_model: dict[str, Any] | None,
    cache_dir: Path,
) -> dict[str, dict[str, str]]:
    """Hardlink/copy official ``.skel`` files into ``cache_dir/skeletons/`` for viewer playback."""
    import os
    import shutil

    out: dict[str, dict[str, str]] = {}
    if not official_model:
        return out
    src_skeletons = official_model.get('skeletons') or {}
    if not src_skeletons:
        return out
    (Path(cache_dir) / 'skeletons').mkdir(parents=True, exist_ok=True)
    for sk_key, sk_val in src_skeletons.items():
        rel = str((sk_val or {}).get('path') or '').strip()
        if not rel:
            continue
        src_file = (Path(official_dir) / rel).resolve()
        if not src_file.is_file():
            continue
        dst_rel = f'skeletons/{src_file.name}'
        dst_file = Path(cache_dir) / dst_rel
        if not dst_file.is_file():
            try:
                os.link(src_file, dst_file)
            except OSError:
                shutil.copy2(src_file, dst_file)
        out[sk_key] = {'path': dst_rel}
    return out


def compact_indexed_mesh(
    indices: np.ndarray,
    *,
    vertices: np.ndarray,
    normals: np.ndarray | None = None,
    tangents: np.ndarray | None = None,
    colors: np.ndarray | None = None,
    uvs: Sequence[np.ndarray | None] = (),
    skin_weights: np.ndarray | None = None,
    skin_bones: np.ndarray | None = None,
    blend_frames: Sequence[tuple[str, Sequence[tuple[int, float, float, float]]]] | None = None,
) -> dict[str, Any]:
    """Slice vertex attributes down to ONLY the vertices referenced by ``indices``.

    Prevents multi-draw EFMI/BEM mods that share a large component vertex buffer
    from duplicating the entire uncompacted vertex buffer once per draw call.
    """
    idx = np.ascontiguousarray(indices, dtype='<u4').ravel()
    vcount = int(vertices.shape[0])
    if idx.size == 0 or vcount == 0:
        return {
            'indices': idx,
            'vertices': vertices[:0],
            'normals': None,
            'tangents': None,
            'colors': None,
            'uvs': [],
            'skin_weights': None,
            'skin_bones': None,
            'blend_frames': None,
            'vertex_count': 0,
        }
    valid_mask = idx < vcount
    if not np.all(valid_mask):
        idx = np.where(valid_mask, idx, 0).astype('<u4', copy=False)

    src_ids, compact_idx = np.unique(idx, return_inverse=True)
    compact_idx = compact_idx.astype('<u4', copy=False)

    def _slice(arr: np.ndarray | None) -> np.ndarray | None:
        if arr is None or arr.size == 0 or len(arr) != vcount:
            return None
        return np.ascontiguousarray(arr[src_ids])

    compact_frames: list[tuple[str, list[tuple[int, float, float, float]]]] | None = None
    if blend_frames:
        old_to_new = np.full(vcount, -1, dtype=np.int32)
        old_to_new[src_ids] = np.arange(len(src_ids), dtype=np.int32)
        compact_frames = []
        for fname, deltas in blend_frames:
            mapped: list[tuple[int, float, float, float]] = []
            for vidx, dx, dy, dz in deltas:
                vi = int(vidx)
                if 0 <= vi < vcount:
                    ni = int(old_to_new[vi])
                    if ni >= 0:
                        mapped.append((ni, dx, dy, dz))
            if mapped:
                compact_frames.append((fname, mapped))

    return {
        'indices': compact_idx,
        'vertices': np.ascontiguousarray(vertices[src_ids]),
        'normals': _slice(normals),
        'tangents': _slice(tangents),
        'colors': _slice(colors),
        'uvs': [_slice(u) for u in uvs],
        'skin_weights': _slice(skin_weights),
        'skin_bones': _slice(skin_bones),
        'blend_frames': compact_frames,
        'vertex_count': int(len(src_ids)),
    }


def prune_viewer_cache(cache_root: Path, keep_dir: Path, *, max_bytes: int = 512 * 1024 * 1024) -> None:
    """Keep total viewer mesh/texture cache under ``max_bytes`` via LRU eviction."""
    import shutil

    root = Path(cache_root)
    if not root.is_dir():
        return
    keep_resolved = Path(keep_dir).resolve()
    entries: list[tuple[float, int, Path]] = []
    total = 0
    for child in root.iterdir():
        if not child.is_dir():
            continue
        try:
            mtime = child.stat().st_mtime
            size = sum(f.stat().st_size for f in child.rglob('*') if f.is_file())
        except OSError:
            continue
        total += size
        if child.resolve() != keep_resolved:
            entries.append((mtime, size, child))
    if total <= max_bytes:
        return
    entries.sort(key=lambda item: item[0])  # oldest first
    for _mtime, size, folder in entries:
        if total <= max_bytes:
            break
        shutil.rmtree(folder, ignore_errors=True)
        total -= size
