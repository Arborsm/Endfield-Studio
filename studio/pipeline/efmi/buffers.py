"""EFMI binary vertex/index buffer decoders."""
from __future__ import annotations

from pathlib import Path
import re
from typing import Any

import numpy as np

from studio.pipeline.efmi.model import BufferLayout, ParsedMod
from studio.pipeline.efmi.model import ResourceDef
from studio.pipeline.efmi.resources import buffer_payload, read_structured
from studio.pipeline.efmi.resources import resource_path


def _float_rows_look_like_normals(
    path: Path, stride: int, floats_per_row: int, normal_offset: int, layout: BufferLayout | None = None
) -> bool:
    """Heuristic check that rows decode as float3 position + float3 normal.

    Some EFMI authors omit the ``format`` key on position resources, so the
    stride alone cannot prove the layout. Real world normals are unit vectors,
    which random or packed bytes almost never produce consistently.
    """
    try:
        rows = (
            read_structured(path, stride, layout)
            .copy()
            .view('<f4')
            .reshape(-1, floats_per_row)
        )
    except (OSError, ValueError):
        return False
    if not len(rows):
        return False
    normals = rows[:, normal_offset:normal_offset + 3]
    if not np.isfinite(normals).all():
        return False
    magnitudes = np.sqrt((normals ** 2).sum(axis=1))
    sample = magnitudes[: min(len(magnitudes), 256)]
    return bool(np.abs(sample - 1.0).max() < 0.05)


def decode_positions(path: Path, stride: int, layout: BufferLayout | None = None) -> tuple[np.ndarray, np.ndarray]:
    """Decode a stride-16 EFMI position + packed-normal/tangent vertex buffer."""
    rows = read_structured(path, stride, layout)
    if stride != 16:
        raise ValueError(f'{path}: expected Position stride 16, got {stride}')
    pos = rows[:, :12].copy().view('<f4').reshape((-1, 3))
    encoded = rows[:, 12:16].copy().view('<u4').ravel()
    return pos.astype(np.float32), encoded


def decode_texcoords(
    path: Path, stride: int, layout: BufferLayout | None = None
) -> tuple[np.ndarray, dict[int, np.ndarray]]:
    """Decode an EFMI texcoord buffer in native Unity/D3D11 UV space (plus optional UV1/UV2).

    Endfield EFMI ``VB1`` streams store native Unity/D3D11 ``TEXCOORD0`` directly
    (``v = 0`` samples DDS row ``0``, ``v = 1`` samples DDS row ``H - 1``), matching
    official ``EFFMESH`` (``coordinate='unity-y-up-left-handed'``) and
    ``EFF_Blender`` ``UV0`` without any V-flip.
    """
    rows = read_structured(path, stride, layout)
    uv = rows[:, :8].copy().view('<f4').reshape((-1, 2)).astype(np.float32)
    extra: dict[int, np.ndarray] = {}
    if stride == 12:
        # Verified against official Endfield hair meshes: the four trailing
        # bytes are signed normalized UV2 XYZW. Most character shaders only
        # use XY; ZW are still preserved for the upstream 4-component writer.
        extra[2] = _snorm8x4(rows[:, 8:12])
    elif stride == 16:
        # A second float2 (EFMI ``TEXCOORD1 R32G32_FLOAT``).  It is the game
        # mesh's next UV channel: UV1 on effect meshes (Liino skill_01,
        # jsspsi vfxpart_07, sweetpie vfxpart_05) and UV2 on meshes that have
        # a 2D UV2 and no UV1 (typhoea cloth_01, chen cloth_03); verified
        # vertex for vertex against the official EFFMESH.  Decoded as UV1;
        # ``texcoord_channel_moves`` moves it once the official layout is known.
        extra[1] = _float2(rows[:, 8:16])
    elif stride == 20:
        # float2 UV1 + snorm8x4 UV2 (EFMI ``TEXCOORD1`` + ``COLOR``), verified
        # against the official lizhiyan, jsspsi and sweetpie cloth meshes,
        # whose layout is UV0 2D, UV1 2D, UV2 4D.
        extra[1] = _float2(rows[:, 8:16])
        extra[2] = _snorm8x4(rows[:, 16:20])
    return uv, extra


def _float2(raw: np.ndarray) -> np.ndarray:
    return raw.copy().view('<f4').reshape((-1, 2)).astype(np.float32)


def _snorm8x4(raw: np.ndarray) -> np.ndarray:
    return raw.astype(np.int8).astype(np.float32) / 127.0


def texcoord_channel_moves(
    dimensions: dict[int, int], official: dict[int, int]
) -> dict[int, int]:
    """Return ``{decoded channel: channel to export it as}``.

    ``dimensions`` and ``official`` map UV channel -> component count for the
    reconstructed mesh and the official mesh it replaces.  A stride-16 VB1's
    second float2 is decoded as UV1, but on a mesh whose layout has a 2D UV2
    and no UV1 the game reads it as UV2, so it moves there.  Nothing moves when
    the target channel is already taken or the official layout says UV1.
    """
    if (
        dimensions.get(1) == 2
        and 2 not in dimensions
        and 1 not in official
        and official.get(2) == 2
    ):
        return {1: 2}
    return {}


def decode_indices(
    path: Path, resource: ResourceDef | None = None
) -> np.ndarray:
    """Decode an EFMI index buffer (R16_UINT or R32_UINT)."""
    data = buffer_payload(path, resource.layout if resource else None)
    fmt = ((resource.format if resource else '') or '').upper().removeprefix('DXGI_FORMAT_')
    stride = resource.stride if resource else None
    if fmt == 'R16_UINT' or stride in (2, 6):
        dtype = '<u2'
    elif fmt == 'R32_UINT' or stride in (4, 12):
        dtype = '<u4'
    else:
        dtype = '<u2' if len(data) % 6 == 0 else '<u4'
    return data.view(dtype)


def decode_normals_10_10_10_2(encoded: np.ndarray) -> np.ndarray:
    """Decode octahedral 10_10_10_2 packed vertex normals."""
    encoded = encoded.astype(np.uint32, copy=False)
    x = encoded & 0x3FF
    y = (encoded >> 10) & 0x3FF

    def sign_extend(v: np.ndarray) -> np.ndarray:
        v = v.astype(np.int32)
        return np.where(v >= 512, v - 1024, v).astype(np.float32) / 511.0

    xx = sign_extend(x)
    yy = sign_extend(y)
    z = 1.0 - np.abs(xx) - np.abs(yy)
    mask = z < 0.0
    old_x = xx.copy()
    xx[mask] = (1.0 - np.abs(yy[mask])) * np.sign(old_x[mask])
    yy[mask] = (1.0 - np.abs(old_x[mask])) * np.sign(yy[mask])
    normals = np.stack([xx, yy, z], axis=1).astype(np.float32)
    normals /= np.linalg.norm(normals, axis=1, keepdims=True).clip(1e-8)
    return normals


def frames_missing(words: np.ndarray | None) -> bool:
    """Return whether a draw's packed frame words carry no normals at all.

    ``words`` are the draw's own vertices' 10_10_10_2 words.  A zero word
    decodes to ``(0, 0, 1)``; a draw whose every word is zero was written
    without frames (the official hairshadow/eyeshadow overlays in 10 of the
    19 corpus packages), and ``(0, 0, 1)`` is ~100 degrees off their real
    normals.  Zero words occur only as whole draws in the corpus, so a single
    zero word inside a draw with frames is still read as ``+Z``.
    """
    return words is not None and len(words) > 0 and not np.any(words)


def decode_packed_tangents(
    encoded: np.ndarray, normals: np.ndarray
) -> np.ndarray:
    """Decode the diamond tangent and source sign for marked packed frames."""
    words = encoded.astype(np.uint32, copy=False)
    n = normals.astype(np.float64)
    seed = np.column_stack(
        (n[:, 1] - n[:, 2], n[:, 2] - n[:, 0], n[:, 0] - n[:, 1])
    )
    basis = seed - np.sum(seed * n, axis=1)[:, None] * n
    length = np.linalg.norm(basis, axis=1)
    valid = ((words & (1 << 30)) != 0) & np.isfinite(length) & (length > 1e-10)
    result = np.zeros((len(words), 4), dtype=np.float32)
    basis = basis[valid] / length[valid, None]
    bits = ((words[valid] >> 20) & 1023).astype(np.int32)
    angle = np.where(bits >= 512, bits - 1024, bits) / 511.0
    dx = 1 - 2 * np.abs(angle)
    dy = (1 - np.abs(dx)) * np.where(angle < 0, -1, 1)
    tangent = dx[:, None] * basis + dy[:, None] * np.cross(n[valid], basis)
    result[valid, :3] = tangent / np.linalg.norm(tangent, axis=1)[:, None]
    result[valid, 3] = np.where(words[valid] >> 31, 1, -1)
    return result


def sanitize_authored_tangents(
    normals: np.ndarray, frames: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """Orthonormalize authored tangent frames against normals for packed-frame encoding."""
    n = np.asarray(normals, dtype=np.float64)
    n_len = np.linalg.norm(n, axis=1)
    good_n = np.isfinite(n_len) & (n_len > 1e-6)
    n_unit = np.zeros_like(n)
    n_unit[good_n] = n[good_n] / n_len[good_n, None]
    n_unit[~good_n] = (0.0, 0.0, 1.0)

    f = np.asarray(frames, dtype=np.float64)
    t = f[:, :3]
    sign = f[:, 3]
    t_ortho = t - np.sum(t * n_unit, axis=1, keepdims=True) * n_unit
    t_len = np.linalg.norm(t_ortho, axis=1)
    good_t = (
        np.isfinite(t_len)
        & (t_len > 1e-5)
        & np.isfinite(sign)
        & (np.abs(sign) > 1e-6)
    )
    out_frames = np.zeros((len(f), 4), dtype=np.float32)
    out_frames[good_t, :3] = (t_ortho[good_t] / t_len[good_t, None]).astype(
        np.float32
    )
    out_frames[good_t, 3] = np.where(sign[good_t] > 0.0, 1.0, -1.0).astype(
        np.float32
    )
    return n_unit.astype(np.float32), out_frames


def decode_blend(path: Path, stride: int, layout: BufferLayout | None = None) -> tuple[np.ndarray, np.ndarray, str]:
    """Decode an EFMI skinning blend buffer (weights + bone indices)."""
    rows = read_structured(path, stride, layout)
    if stride == 32:
        # Native ``BLENDWEIGHTS`` float32x4 + ``BLENDINDICES`` uint32x4 layout
        # used by component LOD0 streams that keep full-width bone indices
        # (verified against Chen Qianyu merged-skeleton Component6_VB2.buf:
        # weights sum to 1, indices are merged-skeleton global slots < 2^16).
        weights = rows[:, :16].copy().view('<f4').reshape(-1, 4)
        indices = rows[:, 16:32].copy().view('<u4').reshape(-1, 4)
        if not np.isfinite(weights).all() or np.any(weights < 0):
            raise ValueError(f'{path}: invalid float32 skin weights')
        if indices.size and int(indices.max()) > 0xFFFF:
            raise ValueError(f'{path}: bone index outside uint16 range')
        return weights, indices.astype(np.uint16), 'float32x4+u32index4'
    if stride == 24:
        weights = rows[:, :16].copy().view('<f4').reshape(-1, 4)
        indices = rows[:, 16:24].copy().view('<u2').reshape(-1, 4)
        if not np.isfinite(weights).all() or np.any(weights < 0):
            raise ValueError(f'{path}: invalid float32 skin weights')
        return weights, indices, 'float32x4+u16index4'
    if stride == 32:
        # Newer EFMI exports use four float32 weights followed by four u32
        # local bone-palette indices (ChenQianyu/NeonQos skirt and similar).
        weights = rows[:, :16].copy().view('<f4').reshape(-1, 4)
        raw_indices = rows[:, 16:32].copy().view('<u4').reshape(-1, 4)
        if not np.isfinite(weights).all() or np.any(weights < 0):
            raise ValueError(f'{path}: invalid float32 skin weights')
        if raw_indices.size and int(raw_indices.max()) > 0xFFFF:
            raise ValueError(f'{path}: bone palette index exceeds u16 range')
        return weights.astype(np.float32), raw_indices.astype(np.uint16), 'float32x4+u32index4'
    if stride == 16:
        weights = (
            rows[:, :8].copy().view('<u2').reshape((-1, 4)).astype(np.float32)
            / 65535.0
        )
        indices = (
            rows[:, 8:].copy().view('<u2').reshape((-1, 4)).astype(np.uint16)
        )
        return weights, indices, 'u16norm4+u16index4'
    if stride == 12:
        weights = (
            rows[:, :8].copy().view('<u2').reshape((-1, 4)).astype(np.float32)
            / 65535.0
        )
        indices = rows[:, 8:12].astype(np.uint16)
        return weights, indices, 'u16norm4+u8index4'
    if stride == 8:
        indices = np.zeros((len(rows), 4), dtype=np.uint16)
        indices[:, 0] = rows[:, :2].copy().view('<u2').ravel()
        weights = np.zeros((len(rows), 4), dtype=np.float32)
        weights[:, 0] = 1.0
        return weights, indices, 'inferred-rigid-u16index'
    if stride == 4:
        indices = np.zeros((len(rows), 4), dtype=np.uint16)
        indices[:, 0] = rows.copy().view('<u4').ravel().astype(np.uint16)
        weights = np.zeros((len(rows), 4), dtype=np.float32)
        weights[:, 0] = 1.0
        return weights, indices, 'u32index-rigid'
    raise ValueError(f'{path}: unsupported Blend stride {stride}')


def _fit_config_vertex_count(path: Path) -> int:
    try:
        header = np.fromfile(path, dtype='<f4', count=1)
    except OSError:
        return 0
    if not len(header) or not np.isfinite(header[0]):
        return 0
    count = int(header[0])
    return count if 0 < count <= 4_000_000 else 0


def _decode_fit_positions(path: Path) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Decode rest positions/frames embedded in a BodyFit config buffer.

    The compute shader treats each vertex record as eight float4 slots starting
    at float4 index 11.  Slot zero is exactly the source VB0 frame: XYZ rest
    position plus the packed normal/tangent frame word in W.
    """
    rows = np.fromfile(path, dtype='<f4').reshape((-1, 4))
    count = _fit_config_vertex_count(path)
    end = 11 + count * 8
    if not count or len(rows) < end:
        raise ValueError(f'{path}: truncated BodyFit config buffer')
    records = rows[11:end].reshape((count, 8, 4))
    frame = records[:, 0, :]
    pos = frame[:, :3].copy()
    encoded = frame[:, 3].copy().view('<u4')
    normals = decode_normals_10_10_10_2(encoded)
    tangents = decode_packed_tangents(encoded, normals)
    return pos, normals, tangents


def _find_fit_position_config(
    root: Path,
    parsed: ParsedMod,
    resource_names: dict[str, str],
    lookup: Any,
    ib: np.ndarray,
) -> Path | None:
    vb0_name = str(resource_names.get('vb0', '') or '')
    tail = vb0_name.rsplit('\\', 1)[-1].casefold()
    if tail not in {'resourcefitcurrent', 'resourcefitprevious'}:
        return None

    expected_rows: set[int] = set()
    for key in ('vb1', 'vb2'):
        name = str(resource_names.get(key, '') or '')
        rd = lookup(name) if name else None
        if rd is None or not rd.filename or not rd.stride:
            continue
        try:
            expected_rows.add(resource_path(root, rd).stat().st_size // rd.stride)
        except OSError:
            pass

    candidates: list[tuple[int, Path]] = []
    seen: set[str] = set()
    for rd in parsed.resources.values():
        filename = rd.normalized_filename or rd.filename
        if not filename:
            continue
        basename = Path(filename).name.casefold()
        resource_name = str(rd.name or '').casefold()
        if not (
            re.fullmatch(r'resourcefitconfigc\d+', resource_name)
            or re.fullmatch(r'bodyfit.*\.buf', basename)
        ):
            continue
        path = resource_path(root, rd)
        key = str(path.resolve()).casefold()
        if key in seen:
            continue
        seen.add(key)
        count = _fit_config_vertex_count(path)
        if count:
            candidates.append((count, path))

    exact = [path for count, path in candidates if count in expected_rows]
    if exact:
        return exact[0]
    if len(candidates) == 1:
        return candidates[0][1]
    if len(ib):
        maximum = int(ib.max())
        large_enough = sorted(
            (count, path) for count, path in candidates if count > maximum
        )
        if large_enough:
            return large_enough[0][1]
    return None


def draw_resource_names(comp: Any, draw: Any) -> dict[str, str]:
    """Return the resource binding in force for one draw.

    A command list may rebind ``ib``/``vb*`` between draws (including a buffer
    of another component).  The component binding is only the default; the
    draw's own entries override it.
    """
    names = dict(getattr(comp, 'resources', None) or {})
    names.update(getattr(draw, 'resources', None) or {})
    return {str(key): str(value) for key, value in names.items()}


def draw_buffer_cache_key(resource_names: dict[str, str]) -> tuple[tuple[str, str], ...]:
    """Return the cache key of the mesh streams a draw binding uses."""
    return tuple(
        (key, str(resource_names.get(key, '') or ''))
        for key in ('ib', 'vb0', 'vb1', 'vb2', 'vb3')
    )


def load_draw_mesh_buffers(
    root: Path, parsed: ParsedMod, comp: Any, draw: Any, cache: dict | None = None,
) -> dict[str, np.ndarray | str]:
    """Load the mesh streams bound for ``draw``, optionally through ``cache``.

    ``load_mesh_buffers`` alone cannot know which binding was active when the
    draw was issued; passing the component default is wrong for cross-buffer
    draws.  The cache key includes every mesh stream slot, not only ``ib`` and
    ``vb0``, so UV/skinning streams cannot leak across bindings either.
    """
    names = draw_resource_names(comp, draw)
    if cache is None:
        return load_mesh_buffers(root, parsed, names)
    key = draw_buffer_cache_key(names)
    if key not in cache:
        cache[key] = load_mesh_buffers(root, parsed, names)
    return cache[key]


def endpoint_mesh_matches(
    rest: dict, full: dict, first: int, count: int, *,
    final_positions: np.ndarray | None = None, final_words: np.ndarray | None = None,
) -> bool:
    """Compare the draw, not total vertex counts or whole backing files.

    Require equivalent vertex sharing as well as identical per-vertex data;
    equal corners alone can hide different normals on shared/cut seams.
    """
    a, b = (buffers['ib'][first:first + count] for buffers in (rest, full))
    if len(a) != count or len(b) != count:
        raise ValueError(f'endpoint draw range {first}+{count} exceeds its index buffer')
    if rest['blend_mode'] != full['blend_mode']:
        return False
    if np.array_equal(a, b):
        ia = ib = np.unique(a)
    else:
        ia, inv_a = np.unique(a, return_inverse=True)
        # Match corresponding vertices rather than their global IDs.
        ib = np.empty_like(ia, dtype=b.dtype)
        ib[inv_a] = b
        if len(np.unique(ib)) != len(ia) or not np.array_equal(ib[inv_a], b):
            return False

    def equals(left, right):
        if left is right and ia is ib:
            return True
        return (left is not None and right is not None
                and int(ia.max()) < len(left) and int(ib.max()) < len(right)
                and np.array_equal(left[ia], right[ib]))

    if not equals(final_positions if final_positions is not None else rest['positions'], full['positions']):
        return False
    if final_words is not None or ('frame_words' in rest and 'frame_words' in full):
        if not equals(final_words if final_words is not None else rest['frame_words'], full.get('frame_words')):
            return False
    elif any(not equals(rest.get(key), full.get(key)) for key in ('normals', 'tangents')):
        return False
    if any(not equals(rest[key], full[key]) for key in ('uv', 'weights', 'blend_indices')):
        return False
    left_uv, right_uv = rest.get('extra_uvs', {}), full.get('extra_uvs', {})
    return left_uv.keys() == right_uv.keys() and all(equals(left_uv[k], right_uv[k]) for k in left_uv)


def load_mesh_buffers(
    root: Path, parsed: ParsedMod, resource_names: dict[str, str]
) -> dict[str, np.ndarray | str]:
    """Load and decode ``ib``, ``vb0``, ``vb1``, and optional ``vb2`` mesh streams."""
    cid_hint = None
    for name in resource_names.values():
        m = re.match(r'Resource_Component(\d+)_', str(name or ''))
        if m:
            cid_hint = m.group(1)
            break

    def lookup(name: str) -> ResourceDef | None:
        rd = parsed.resources.get(name)
        if rd is not None:
            return rd
        if '\\' in name:
            tail = name.rsplit('\\', 1)[-1]
            for candidate in (f'Resource{tail}', tail):
                rd = parsed.resources.get(candidate)
                if rd is not None:
                    return rd
            matches = [
                r
                for rn, r in parsed.resources.items()
                if rn.lower().endswith(tail.lower())
            ]
            if len(matches) == 1:
                return matches[0]
        return None

    def res(key: str) -> ResourceDef:
        name = str(resource_names.get(key, '') or '')
        rd = lookup(name) if name else None
        rw_buffer = rd is not None and ('Pool_' in name or not rd.filename)
        if rd is not None and not rw_buffer:
            return rd
        if cid_hint is not None and key in ('vb0', 'vb3'):
            fallback = parsed.resources.get(
                f'Resource_Component{cid_hint}_{key.upper()}'
            )
            if fallback is not None:
                return fallback
        if rd is not None:
            return rd
        raise KeyError(name or key)

    ib_res = res('ib')
    ib = decode_indices(resource_path(root, ib_res), ib_res)
    vb0 = res('vb0')
    frame_words = None
    fit_config = None
    if not vb0.normalized_filename:
        fit_config = _find_fit_position_config(
            root, parsed, resource_names, lookup, ib
        )
    if fit_config is not None:
        position_path = fit_config
        pos, normals, tangents = _decode_fit_positions(fit_config)
    else:
        position_path = resource_path(root, vb0)
    if fit_config is not None:
        pass
    elif vb0.stride == 40:
        rows = (
            read_structured(position_path, 40, vb0.layout).copy().view('<f4').reshape(-1, 10)
        )
        pos = rows[:, :3].copy()
        normals = rows[:, 3:6].copy()
        tangents = rows[:, 6:].copy()
    elif vb0.stride == 44 and _float_rows_look_like_normals(
        position_path, 44, 11, 3, vb0.layout
    ):
        # Verified against `chengqianyu` CorpusMods sample: stride-44 position
        # streams are the stride-40 float3 position + float3 normal + float4
        # tangent layout with four trailing per-vertex bytes (an auxiliary
        # scalar the conversion pipeline does not consume).
        rows = (
            read_structured(position_path, 44, vb0.layout).copy().view('<f4').reshape(-1, 11)
        )
        pos = rows[:, :3].copy()
        normals = rows[:, 3:6].copy()
        tangents = rows[:, 6:10].copy()
    elif vb0.stride == 24 and (
        (vb0.format or '').upper().removeprefix('DXGI_FORMAT_')
        == 'R32G32B32_FLOAT'
        or _float_rows_look_like_normals(position_path, 24, 6, 3, vb0.layout)
    ):
        # Chen Qianyu Salt Line authors stride-24 VB0 without a `format` key;
        # the bytes are still float3 position + float3 normal (verified unit
        # normals and positions identical to the packed stride-16 LOD1 stream).
        rows = (
            read_structured(position_path, 24, vb0.layout).copy().view('<f4').reshape(-1, 6)
        )
        pos = rows[:, :3].copy()
        normals = rows[:, 3:].copy()
        tangents = None
    else:
        pos, encoded = decode_positions(position_path, vb0.stride or 16, vb0.layout)
        normals = decode_normals_10_10_10_2(encoded)
        tangents = decode_packed_tangents(encoded, normals)
        frame_words = encoded
    vb1 = res('vb1')
    uv, extra_uvs = decode_texcoords(resource_path(root, vb1), vb1.stride or 8, vb1.layout)

    vb2_name = str(resource_names.get('vb2', '') or '').strip()
    vb2_res = lookup(vb2_name) if vb2_name else None
    bones_count = (getattr(parsed, 'defaults', None) or {}).get('$bones_count')
    is_static_mesh = (
        not vb2_name
        or vb2_res is None
        or not vb2_res.normalized_filename
        or vb2_res.normalized_filename == vb0.normalized_filename
        or (
            bones_count == 0
            and (vb2_res.stride or 0) not in (4, 8, 12, 16, 24, 32)
        )
    )
    if is_static_mesh:
        weights = np.zeros((len(pos), 0), dtype=np.float32)
        blend_indices = np.zeros((len(pos), 0), dtype=np.uint16)
        blend_mode = 'static'
    else:
        vb2 = res('vb2')
        weights, blend_indices, blend_mode = decode_blend(
            resource_path(root, vb2), vb2.stride or 16, vb2.layout
        )

    return {
        'ib': ib,
        'positions': pos,
        'position_path': str(position_path.resolve()),
        'normals': normals,
        **({'tangents': tangents} if tangents is not None else {}),
        **({'frame_words': frame_words} if frame_words is not None else {}),
        'uv': uv,
        'extra_uvs': extra_uvs,
        'weights': weights,
        'blend_indices': blend_indices,
        'blend_mode': blend_mode,
    }


def compact_range(
    positions: np.ndarray,
    uv: np.ndarray,
    normals: np.ndarray,
    weights: np.ndarray,
    blend_indices: np.ndarray,
    ib: np.ndarray,
    first: int,
    count: int,
    extra_uvs: dict[int, np.ndarray] | None = None,
) -> dict[str, np.ndarray | dict[int, np.ndarray]]:
    """Extract and reindex the vertex/triangle subset referenced by ``ib[first:first+count]``."""
    if first < 0 or count < 0 or first >= len(ib):
        raise ValueError(f'draw range {first}+{count} outside IB length {len(ib)}')
    if first + count > len(ib):
        clamped = ((len(ib) - first) // 3) * 3
        if clamped < 3:
            raise ValueError(
                f'draw range {first}+{count} outside IB length {len(ib)}'
            )
        count = clamped
    range_indices = ib[first:first + count]
    if count % 3:
        raise ValueError(f'draw range {first}+{count} is not divisible by 3')
    if len(range_indices) == 0:
        raise ValueError('empty draw range')
    src_ids, inverse = np.unique(range_indices, return_inverse=True)
    stream_lengths = [len(positions), len(uv), len(normals), len(weights), len(blend_indices)]
    if extra_uvs:
        stream_lengths.extend(len(values) for values in extra_uvs.values())
    if src_ids.size and int(src_ids[-1]) >= min(stream_lengths):
        raise ValueError(
            f'draw range uses vertex {int(src_ids[-1])} outside shortest vertex stream {min(stream_lengths)}'
        )
    faces = inverse.reshape((-1, 3)).astype(np.uint32)
    result: dict[str, np.ndarray | dict[int, np.ndarray]] = {
        'src_ids': src_ids.astype(np.uint32),
        'faces': faces,
        'positions': positions[src_ids],
        'uv': uv[src_ids],
        'normals': normals[src_ids],
        'weights': weights[src_ids],
        'blend_indices': blend_indices[src_ids],
    }
    if extra_uvs:
        result['extra_uvs'] = {
            channel: values[src_ids] for channel, values in extra_uvs.items()
        }
    return result
