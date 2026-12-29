"""Pure-Python EFFMESH binary reader (metadata/bone_paths/bindposes) and full writer.

Matches ``apps/studio-desktop/src/viewer/effmesh.ts:decodeEffMesh`` byte-for-byte,
including optional skinning (``skinWeights`` + ``skinBones``), ``bindposes``,
``bonePaths``, and sparse morph targets (``blendVertices`` + ``blendFrames``).
"""
from __future__ import annotations

import struct
import zlib
from pathlib import Path
from typing import Any, Callable, Sequence

import numpy as np

MAGIC_EFFMESH = b'EFFMESH\x00'
EFFMESH_MAX_UNCOMPRESSED = 512 * 1024 * 1024

EFFMESH_SKIN_DTYPE = np.dtype([('w', '<4f4'), ('b', '<4u4')])
EFFMESH_BLEND_VERTEX_DTYPE = np.dtype(
    [('i', '<u4'), ('v', '<3f4'), ('n', '<3f4'), ('t', '<3f4')]
)
_I32_STRUCT = struct.Struct('<i')
_U32_STRUCT = struct.Struct('<I')
_SUBMESH_STRUCT = struct.Struct('<i5I')
_FRAME_TAIL_STRUCT = struct.Struct('<IIBBB')
_CHANNEL_TAIL_STRUCT = struct.Struct('<III')
_BV_PACK_STRUCT = struct.Struct('<I9f')
_F32_STRUCT = struct.Struct('<f')
_F32_16_STRUCT = struct.Struct('<16f')
_F32_3_STRUCT = struct.Struct('<3f')
_SKIN_PAIR_STRUCT = struct.Struct('<4f4I')
_V7_HDR_STRUCT = struct.Struct('<II')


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


def _encode_varint_fast(n: int) -> bytes:
    if 0 <= n < 0x80:
        return bytes((n,))
    out = bytearray()
    v = int(n)
    while v >= 0x80:
        out.append((v & 0x7F) | 0x80)
        v >>= 7
    out.append(v)
    return bytes(out)


def _encode_str_fast(s: str) -> bytes:
    encoded = str(s or '').encode('utf-8')
    ln = len(encoded)
    if ln < 0x80:
        return bytes((ln,)) + encoded
    return _encode_varint_fast(ln) + encoded


def _has_seq_data(val: Any) -> bool:
    if val is None:
        return False
    if isinstance(val, np.ndarray):
        return bool(val.size)
    return bool(len(val))


def decode_effmesh_fast(
    data: bytes | bytearray | memoryview,
    *,
    fallback: Callable[[bytes], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Fast vectorized EFFMESH v6/v7 decoder returning NumPy arrays directly.

    Matches ``EFF_Blender/eiem_format.decode_mesh`` validation and schema
    semantics while eliminating Python list unpacking for vertices, normals,
    tangents, colors, UVs, indices, skin, bindposes, bone_hashes,
    blend_vertices, blend_weights, and additional normals.
    """
    raw = data if isinstance(data, bytes) else bytes(data)
    raw = unwrap_effmesh_bytes(raw)
    data_len = len(raw)
    if data_len < 12 or raw[:8] != MAGIC_EFFMESH:
        raise ValueError('not an EFF mesh')
    version = _I32_STRUCT.unpack_from(raw, 8)[0]
    if version != 6:
        if fallback is not None:
            return fallback(raw)
        raise ValueError(f'unsupported EFFMESH version for fast decoder: {version}')

    pos = 12
    unpack_i32 = _I32_STRUCT.unpack_from
    unpack_u32 = _U32_STRUCT.unpack_from

    def _r_str() -> str:
        nonlocal pos
        if pos >= data_len:
            raise ValueError('truncated EFF file')
        b = raw[pos]
        pos += 1
        if b < 0x80:
            ln = b
        else:
            ln = b & 0x7F
            shift = 7
            while True:
                if pos >= data_len:
                    raise ValueError('truncated EFF file')
                b = raw[pos]
                pos += 1
                ln |= (b & 0x7F) << shift
                if b < 0x80:
                    break
                shift += 7
                if shift > 28:
                    raise ValueError('invalid EFF string length')
        end = pos + ln
        if end > data_len:
            raise ValueError('truncated EFF file')
        s = raw[pos:end].decode('utf-8', 'replace')
        pos = end
        return s

    def _r_i32() -> int:
        nonlocal pos
        end = pos + 4
        if end > data_len:
            raise ValueError('truncated EFF file')
        v = unpack_i32(raw, pos)[0]
        pos = end
        return v

    def _r_u32() -> int:
        nonlocal pos
        end = pos + 4
        if end > data_len:
            raise ValueError('truncated EFF file')
        v = unpack_u32(raw, pos)[0]
        pos = end
        return v

    def _r_f32_arr() -> np.ndarray:
        nonlocal pos
        cnt = _r_i32()
        if cnt < 0:
            raise ValueError('invalid EFF array length')
        if cnt == 0:
            return np.empty(0, dtype='<f4')
        nbytes = cnt * 4
        end = pos + nbytes
        if end > data_len:
            raise ValueError('truncated EFF file')
        arr = np.frombuffer(raw, dtype='<f4', count=cnt, offset=pos)
        pos = end
        return arr

    def _r_u32_arr(cnt: int) -> np.ndarray:
        nonlocal pos
        if cnt <= 0:
            return np.empty(0, dtype='<u4')
        nbytes = cnt * 4
        end = pos + nbytes
        if end > data_len:
            raise ValueError('truncated EFF file')
        arr = np.frombuffer(raw, dtype='<u4', count=cnt, offset=pos)
        pos = end
        return arr

    coordinate = _r_str()
    source = _r_str()
    name = _r_str()
    vertex_count = _r_i32()
    if vertex_count < 0:
        raise ValueError('invalid vertex count')

    vertices = _r_f32_arr()
    normals = _r_f32_arr()
    tangents = _r_f32_arr()
    colors = _r_f32_arr()
    uvs = [_r_f32_arr() for _ in range(8)]

    index_count = _r_i32()
    indices = _r_u32_arr(index_count)

    submesh_count = _r_i32()
    if submesh_count > 0:
        sm_bytes = submesh_count * _SUBMESH_STRUCT.size
        sm_end = pos + sm_bytes
        if sm_end > data_len:
            raise ValueError('truncated EFF file')
        submeshes = list(_SUBMESH_STRUCT.iter_unpack(memoryview(raw)[pos:sm_end]))
        pos = sm_end
    else:
        submeshes = []

    skin_count = _r_i32()
    if skin_count > 0:
        sk_bytes = skin_count * EFFMESH_SKIN_DTYPE.itemsize
        sk_end = pos + sk_bytes
        if sk_end > data_len:
            raise ValueError('truncated EFF file')
        skin = np.frombuffer(raw, dtype=EFFMESH_SKIN_DTYPE, count=skin_count, offset=pos)
        pos = sk_end
    else:
        skin = np.empty(0, dtype=EFFMESH_SKIN_DTYPE)

    bind_count = _r_i32()
    if bind_count > 0:
        bp_bytes = bind_count * 64
        bp_end = pos + bp_bytes
        if bp_end > data_len:
            raise ValueError('truncated EFF file')
        bindposes = np.frombuffer(raw, dtype='<f4', count=bind_count * 16, offset=pos).reshape(bind_count, 16)
        pos = bp_end
    else:
        bindposes = np.empty((0, 16), dtype='<f4')

    bone_hashes = _r_u32_arr(_r_i32())

    bp_paths_cnt = _r_i32()
    bone_paths = [_r_str() for _ in range(max(0, bp_paths_cnt))]
    bi_paths_cnt = _r_i32()
    bone_index_paths = [_r_str() for _ in range(max(0, bi_paths_cnt))]

    bs_cnt = _r_i32()
    bone_sources = [(_r_str(), _r_str(), _r_u32()) for _ in range(max(0, bs_cnt))]

    candidate_slots = _r_i32()
    if candidate_slots < 0 or candidate_slots != bindposes.shape[0]:
        raise ValueError('invalid mesh bone source candidate count')
    bone_source_candidates: list[list[tuple[str, str, int]]] = []
    for _ in range(candidate_slots):
        cc = _r_i32()
        if cc < 0 or cc > (data_len - pos) // 6:
            raise ValueError('invalid mesh bone source candidate count')
        bone_source_candidates.append([(_r_str(), _r_str(), _r_u32()) for _ in range(cc)])

    bv_count = _r_i32()
    if bv_count > 0:
        bv_bytes = bv_count * EFFMESH_BLEND_VERTEX_DTYPE.itemsize
        bv_end = pos + bv_bytes
        if bv_end > data_len:
            raise ValueError('truncated EFF file')
        blend_vertices = np.frombuffer(
            raw, dtype=EFFMESH_BLEND_VERTEX_DTYPE, count=bv_count, offset=pos
        )
        pos = bv_end
    else:
        blend_vertices = np.empty(0, dtype=EFFMESH_BLEND_VERTEX_DTYPE)

    bf_count = _r_i32()
    blend_frames: list[tuple[str, int, int, bool, bool, bool]] = []
    for _ in range(max(0, bf_count)):
        fn = _r_str()
        end = pos + _FRAME_TAIL_STRUCT.size
        if end > data_len:
            raise ValueError('truncated EFF file')
        first, cnt, hn, ht, ha = _FRAME_TAIL_STRUCT.unpack_from(raw, pos)
        pos = end
        blend_frames.append((fn, first, cnt, bool(hn), bool(ht), bool(ha)))

    bc_count = _r_i32()
    blend_channels: list[tuple[str, int, int, int]] = []
    for _ in range(max(0, bc_count)):
        cn = _r_str()
        end = pos + _CHANNEL_TAIL_STRUCT.size
        if end > data_len:
            raise ValueError('truncated EFF file')
        hval, first, cnt = _CHANNEL_TAIL_STRUCT.unpack_from(raw, pos)
        pos = end
        blend_channels.append((cn, hval, first, cnt))

    blend_weights = _r_f32_arr()

    add_count = _r_i32()
    if add_count > 0:
        add_bytes = add_count * 12
        add_end = pos + add_bytes
        if add_end > data_len:
            raise ValueError('truncated EFF file')
        additional = np.frombuffer(raw, dtype='<f4', count=add_count * 3, offset=pos).reshape(add_count, 3)
        pos = add_end
    else:
        additional = np.empty((0, 3), dtype='<f4')

    n_bind = int(bindposes.shape[0])
    if vertex_count and vertices.size < vertex_count * 3:
        raise ValueError('mesh vertex data is incomplete')
    if bone_paths and len(bone_paths) != n_bind:
        raise ValueError('mesh bone path palette does not match its bind poses')
    if bone_index_paths and len(bone_index_paths) != n_bind:
        raise ValueError('mesh bone hierarchy-index palette does not match its bind poses')
    if bone_sources and len(bone_sources) != n_bind:
        raise ValueError('mesh bone source palette does not match its bind poses')
    if skin.size and len(bone_source_candidates) != n_bind:
        raise ValueError('mesh bone source candidates do not match its bind poses')
    if any(
        len(cand) != 3 or not cand[0] or not cand[1]
        for slot in bone_source_candidates
        for cand in slot
    ):
        raise ValueError('mesh bone source candidate has an invalid identity')
    if blend_weights.size != len(blend_frames):
        raise ValueError('mesh BlendShape weights do not match its frames')
    if pos != data_len:
        raise ValueError('unexpected trailing EFF mesh data')

    return {
        'version': version,
        'coordinate': coordinate,
        'source': source,
        'name': name,
        'vertex_count': vertex_count,
        'vertices': vertices,
        'normals': normals,
        'tangents': tangents,
        'colors': colors,
        'uvs': uvs,
        'indices': indices,
        'submeshes': submeshes,
        'skin': skin,
        'bindposes': bindposes,
        'bone_hashes': bone_hashes,
        'bone_paths': bone_paths,
        'bone_index_paths': bone_index_paths,
        'bone_sources': bone_sources,
        'bone_source_candidates': bone_source_candidates,
        'blend_vertices': blend_vertices,
        'blend_frames': blend_frames,
        'blend_channels': blend_channels,
        'blend_weights': blend_weights,
        'additional': additional,
        '_effmesh_arrays': True,
    }


def encode_effmesh_fast(
    payload: dict[str, Any],
    *,
    compress: bool = True,
    fallback: Callable[[dict[str, Any]], bytes] | None = None,
) -> bytes:
    """Fast vectorized EFFMESH v6/v7 encoder byte-for-byte identical to ``eiem_format.encode_mesh``.

    Accepts both NumPy-array payloads (from ``decode_effmesh_fast`` /
    ``simplify_effmesh_dict(..., return_arrays=True)``) and stock Python list
    payloads (from ``eiem_format.decode_mesh``).
    """
    version = int(payload.get('version', 6))
    if version != 6 and fallback is not None:
        return fallback(payload)

    vertex_count = int(payload['vertex_count'])
    if vertex_count < 0:
        raise ValueError('invalid vertex count')
    vertices = payload.get('vertices', ())
    if vertex_count and len(vertices) < vertex_count * 3:
        raise ValueError('mesh vertex data is incomplete')

    bindposes = payload['bindposes']
    n_bind = len(bindposes)
    bone_paths = payload.get('bone_paths', ())
    bone_index_paths = payload.get('bone_index_paths', ())
    bone_sources = payload.get('bone_sources', ())
    skin = payload['skin']
    candidates = payload.get('bone_source_candidates', ())
    if bone_paths and len(bone_paths) != n_bind:
        raise ValueError('mesh bone path palette does not match its bind poses')
    if bone_index_paths and len(bone_index_paths) != n_bind:
        raise ValueError('mesh bone hierarchy-index palette does not match its bind poses')
    if bone_sources and len(bone_sources) != n_bind:
        raise ValueError('mesh bone source palette does not match its bind poses')
    if _has_seq_data(skin) and len(candidates) != n_bind:
        raise ValueError('mesh bone source candidates do not match its bind poses')
    frames = payload.get('blend_frames', ())
    blend_weights = payload.get('blend_weights', ())
    if len(blend_weights) != len(frames):
        raise ValueError('mesh BlendShape weights do not match its frames')

    pack_i32 = _I32_STRUCT.pack
    chunks: list[bytes] = [
        MAGIC_EFFMESH,
        pack_i32(version),
        _encode_str_fast(payload['coordinate']),
        _encode_str_fast(payload.get('source', '')),
        _encode_str_fast(payload.get('name', '')),
        pack_i32(vertex_count),
    ]
    append = chunks.append

    def _w_f32_arr(values: Any) -> None:
        if values is None:
            append(b'\x00\x00\x00\x00')
            return
        if isinstance(values, np.ndarray):
            if values.size == 0:
                append(b'\x00\x00\x00\x00')
                return
            arr = np.ascontiguousarray(values, dtype='<f4').ravel()
            append(pack_i32(int(arr.size)))
            append(arr.tobytes())
            return
        if len(values) == 0:
            append(b'\x00\x00\x00\x00')
            return
        arr = np.asarray(values, dtype='<f4').ravel()
        append(pack_i32(int(arr.size)))
        append(arr.tobytes())

    def _w_u32_arr(values: Any) -> None:
        if values is None:
            append(b'\x00\x00\x00\x00')
            return
        if isinstance(values, np.ndarray):
            n = int(values.size)
            append(pack_i32(n))
            if n:
                append(np.ascontiguousarray(values, dtype='<u4').ravel().tobytes())
            return
        n = len(values)
        append(pack_i32(n))
        if n:
            append(np.asarray(values, dtype='<u4').ravel().tobytes())

    _w_f32_arr(vertices)
    _w_f32_arr(payload.get('normals', ()))
    _w_f32_arr(payload.get('tangents', ()))
    _w_f32_arr(payload.get('colors', ()))
    for uv in payload['uvs']:
        _w_f32_arr(uv)

    _w_u32_arr(payload['indices'])

    submeshes = payload['submeshes']
    append(pack_i32(len(submeshes)))
    if submeshes:
        pack_sm = _SUBMESH_STRUCT.pack
        append(b''.join(pack_sm(int(t), int(s), int(c), int(b), int(f), int(vc))
                        for t, s, c, b, f, vc in submeshes))

    # Skin: structured ndarray fast path or list of (weights, bones)
    if isinstance(skin, np.ndarray) and skin.dtype == EFFMESH_SKIN_DTYPE:
        n_skin = int(skin.shape[0])
        append(pack_i32(n_skin))
        if n_skin:
            append(np.ascontiguousarray(skin).tobytes())
    elif _has_seq_data(skin):
        n_skin = len(skin)
        append(pack_i32(n_skin))
        arr = np.empty(n_skin, dtype=EFFMESH_SKIN_DTYPE)
        arr['w'] = [w for w, _ in skin]
        arr['b'] = [b for _, b in skin]
        append(arr.tobytes())
    else:
        append(b'\x00\x00\x00\x00')

    # Bindposes: contiguous (N, 16) float32 fast path eliminates 16*N extend calls!
    append(pack_i32(n_bind))
    if n_bind:
        if isinstance(bindposes, np.ndarray) and bindposes.ndim == 2 and bindposes.shape[1] == 16:
            append(np.ascontiguousarray(bindposes, dtype='<f4').tobytes())
        else:
            pack_bp = _F32_16_STRUCT.pack
            bp_chunks: list[bytes] = []
            for matrix in bindposes:
                vals = list(matrix)[:16]
                if len(vals) < 16:
                    vals += [0.0] * (16 - len(vals))
                bp_chunks.append(pack_bp(*vals))
            append(b''.join(bp_chunks))

    _w_u32_arr(payload['bone_hashes'])

    append(pack_i32(len(bone_paths)))
    if bone_paths:
        append(b''.join(_encode_str_fast(v) for v in bone_paths))
    append(pack_i32(len(bone_index_paths)))
    if bone_index_paths:
        append(b''.join(_encode_str_fast(v) for v in bone_index_paths))

    pack_u32 = _U32_STRUCT.pack
    append(pack_i32(len(bone_sources)))
    if bone_sources:
        append(b''.join(
            _encode_str_fast(s[0]) + _encode_str_fast(s[1]) + pack_u32(int(s[2]))
            for s in bone_sources
        ))

    append(pack_i32(len(candidates)))
    if candidates:
        cand_parts: list[bytes] = []
        for slot in candidates:
            cand_parts.append(pack_i32(len(slot)))
            for s in slot:
                cand_parts.append(_encode_str_fast(s[0]))
                cand_parts.append(_encode_str_fast(s[1]))
                cand_parts.append(pack_u32(int(s[2])))
        append(b''.join(cand_parts))

    blend_vertices = payload.get('blend_vertices', ())
    if isinstance(blend_vertices, np.ndarray) and blend_vertices.dtype == EFFMESH_BLEND_VERTEX_DTYPE:
        n_bv = int(blend_vertices.shape[0])
        append(pack_i32(n_bv))
        if n_bv:
            append(np.ascontiguousarray(blend_vertices).tobytes())
    elif _has_seq_data(blend_vertices):
        n_bv = len(blend_vertices)
        append(pack_i32(n_bv))
        pack_bv = _BV_PACK_STRUCT.pack
        append(b''.join(pack_bv(idx, *p, *n, *t) for idx, p, n, t in blend_vertices))
    else:
        append(b'\x00\x00\x00\x00')

    append(pack_i32(len(frames)))
    if frames:
        pack_ft = _FRAME_TAIL_STRUCT.pack
        append(b''.join(
            _encode_str_fast(fn) + pack_ft(int(first), int(cnt), int(hn), int(ht), int(ha))
            for fn, first, cnt, hn, ht, ha in frames
        ))

    channels = payload.get('blend_channels', ())
    append(pack_i32(len(channels)))
    if channels:
        pack_ct = _CHANNEL_TAIL_STRUCT.pack
        append(b''.join(
            _encode_str_fast(cn) + pack_ct(int(hval), int(first), int(cnt))
            for cn, hval, first, cnt in channels
        ))

    _w_f32_arr(blend_weights)

    additional = payload.get('additional', ())
    if isinstance(additional, np.ndarray):
        n_add = int(additional.shape[0]) if additional.ndim == 2 else int(additional.size // 3)
        append(pack_i32(n_add))
        if n_add:
            append(np.ascontiguousarray(additional, dtype='<f4').tobytes())
    elif _has_seq_data(additional):
        n_add = len(additional)
        append(pack_i32(n_add))
        pack_f3 = _F32_3_STRUCT.pack
        append(b''.join(pack_f3(*v) for v in additional))
    else:
        append(b'\x00\x00\x00\x00')

    raw = b''.join(chunks)
    if compress and version == 6 and len(raw) >= 512:
        compressed = zlib.compress(raw, 6)
        if len(compressed) + 16 < len(raw):
            return MAGIC_EFFMESH + _V7_HDR_STRUCT.pack(7, len(raw)) + compressed
    return raw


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

    # Unlike skin weights, EFF blend vertices store the index first (<I9f).
    if blend_frames:
        bv_bytes = bytearray()
        frame_entries: list[tuple[str, int, int]] = []
        cursor = 0
        for fname, deltas in blend_frames:
            cnt = 0
            for vidx, dx, dy, dz in deltas:
                if 0 <= int(vidx) < vcount:
                    bv_bytes.extend(struct.pack('<I9f', int(vidx), float(dx), float(dy), float(dz), 0.0, 0.0, 0.0, 0.0, 0.0, 0.0))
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
