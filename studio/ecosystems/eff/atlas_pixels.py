"""Block-exact native atlas relocation and decoded-image quality gates.

This module is the raw-DDS half of the VRAM work.  ``move_blocks`` copies
already-compressed texel blocks from a source atlas into a newly packed target
atlas **without decoding, resampling or rotating**.  It intentionally refuses
anything that cannot be proved block-exact at every stored mip level:

* every placement must be native resolution (``scale == 1``); scaled packs use
  the decoded-image fallback instead;
* source and destination block phases must agree at every copied level
  (``(dstX0 - srcX0) % (blockWidth << level) == 0`` and the same for Y);
* at a level the target mip must have the same native texel density as the
  source mip, which for differing canvas sizes means both dimensions are
  divisible by ``2 ** level``;
* placement core blocks and a one-block gutter ring must stay inside the
  source/target mip, and no two written block rectangles may overlap;
* every supplied mesh UV sample must live inside its placement on the source
  and inside the mapped destination rectangle, and its bilinear value must be
  identical in the decoded source and target mip.

Any failed proof raises :class:`ValueError` (``exc.reason`` carries a stable
reason code) so the caller can fall back to the decoded-image path.  A partial
or silently mip-less texture is never written.

The second half implements the fallback gates:

``verify_pixels``
    Compare decoded RGBA PIL images in the *original* layout and/or the
    *target* layout.  ``encoded=False`` is the pre-encode gate.  At scale 1 it
    compares per-channel bilinear samples (including alpha); with an arbitrary
    scale or clipping it only checks the placement mapping (round-trip within
    ``1e-4``) because resampling is expected there.  ``encoded=True`` is the
    post-encode gate: compare the pre-encode target RGBA with the decoded
    encoded target, using codec-aware tolerances and (for ``bc5``)
    tangent-space normal-angle limits.

``overlay_raw``
    Decode downsampled before/after panels of a source/target DDS pair and
    write a PNG with sample markers, for inspecting ``move_blocks`` output.

``validate_block_layout``
    Run the same per-mip phase/bounds/gutter/destination-ownership checks as
    ``move_blocks`` without decoding or writing anything, so a strict VRAM
    estimate can use the exact acceptance test.

Sample contract (both functions): ``samples`` is ``N x 3`` float, columns
``(u, v, placementIndex)``; ``placementIndex`` is the 0-based index into
``placements`` (``pl['cluster']['id']`` is used only for labels).  UVs are
normalized coordinates in the source texture, before any repack.  Placements
and sizes are per texture (the same dicts that drive the decoded fallback).
"""
from __future__ import annotations

import math
import os
import shutil
import struct
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

import numpy as np
from PIL import Image, ImageDraw

from studio.ecosystems.eff.texture_symmetry import (
    _InvalidDDS,
    _decode,
    _new_header,
    _parse,
)

__all__ = ['AtlasSampleError', 'copy_mip_tail', 'move_blocks', 'overlay_raw', 'validate_block_layout', 'verify_pixels']

_CODEC_NAMES = {
    0: 'rgba8', 1: 'bc1', 2: 'bc2', 3: 'bc3', 4: 'bc4', 5: 'bc5', 7: 'bc7',
    -4: 'bc4s', -5: 'bc5s',
}
_FORMAT_ALIASES = {
    'rgba8': 'rgba8', 'r8g8b8a8': 'rgba8', 'r8g8b8a8unorm': 'rgba8',
    'r8g8b8a8unormsrgb': 'rgba8', 'dxgi28': 'rgba8', 'dxgi29': 'rgba8',
    'bc1': 'bc1', 'dxt1': 'bc1', 'dxgi71': 'bc1', 'dxgi72': 'bc1',
    'bc2': 'bc2', 'dxt3': 'bc2', 'dxgi74': 'bc2', 'dxgi75': 'bc2',
    'bc3': 'bc3', 'dxt5': 'bc3', 'dxgi77': 'bc3', 'dxgi78': 'bc3',
    'bc4': 'bc4', 'ati1': 'bc4', 'dxgi80': 'bc4', 'dxgi81': 'bc4',
    'bc5': 'bc5', 'ati2': 'bc5', 'dxgi83': 'bc5', 'dxgi84': 'bc5',
    'bc7': 'bc7', 'dxgi98': 'bc7', 'dxgi99': 'bc7',
}

class AtlasSampleError(ValueError):
    """A candidate did not preserve sampling. Not a file, format or authoring error."""

    def __init__(self, message: str, reason: str = 'sample-mismatch') -> None:
        self.reason = reason
        super().__init__(message)


class _Unsafe(ValueError):
    def __init__(self, reason: str, detail: str = '') -> None:
        self.reason = reason
        super().__init__(f'atlas_pixels: {reason}' + (f' ({detail})' if detail else ''))


def _unsafe(reason: str, detail: str = '') -> _Unsafe:
    return _Unsafe(reason, detail)


def _codec_name(codec: int) -> str:
    return _CODEC_NAMES.get(codec, f'codec{codec}')


class _ParsedDDS:
    """texture_symmetry's parsed DDS plus the path its mips came from."""

    def __init__(self, path: Path, dds: Any) -> None:
        self.path = path
        self._dds = dds

    def __getattr__(self, name: str) -> Any:
        return getattr(self._dds, name)


def _parse_dds(path: Path):
    try:
        with path.open('rb') as stream:
            return _ParsedDDS(path, _parse(stream, os.fstat(stream.fileno()).st_size))
    except _InvalidDDS as exc:
        raise _unsafe(str(exc) or 'invalid-dds') from exc
    except OSError as exc:
        raise _unsafe('unreadable-dds', str(exc)) from exc


def _mip_dim(value: int, level: int) -> int:
    return max(1, int(value) >> level)


def _target_header(dds, width: int, height: int, mips: int) -> bytes:
    header = bytearray(_new_header(dds, width, height))
    if mips > 1:
        flags = struct.unpack_from('<I', header, 8)[0] | 0x20000
        caps = struct.unpack_from('<I', header, 108)[0] | 0x400008
        struct.pack_into('<I', header, 8, flags)
        struct.pack_into('<I', header, 108, caps)
    struct.pack_into('<I', header, 28, int(mips))
    return bytes(header)


def copy_mip_tail(src: Path, dst: Path, level: int) -> None:
    """Promote a stored mip without decoding, changing color space or regenerating lower levels."""
    with src.open('rb') as stream:
        dds = _parse(stream, os.fstat(stream.fileno()).st_size)
        if not dds.eff_supported or not 0 < level < len(dds.mips):
            raise ValueError(f'Invalid DDS mip selection: {src.name}, level {level}')
        top = dds.mips[level]
        stream.seek(top.offset)
        with dst.open('xb') as out:
            out.write(_target_header(dds, top.width, top.height, len(dds.mips) - level))
            shutil.copyfileobj(stream, out)


def _parse_samples(samples: np.ndarray | Iterable[Iterable[float]], placements: int) -> np.ndarray:
    arr = np.asarray(samples, dtype=np.float64)
    if arr.ndim != 2 or arr.shape[1] != 3:
        raise ValueError('samples must be an Nx3 array of (u, v, placementIndex)')
    if not np.isfinite(arr).all():
        raise ValueError('samples must be finite')
    idx = arr[:, 2]
    if np.any(idx != np.floor(idx)):
        raise ValueError('sample placementIndex values must be integers')
    idx = idx.astype(np.int64)
    if placements == 0:
        if len(arr):
            raise ValueError('samples require at least one placement')
        return arr
    if np.any(idx < 0) or np.any(idx >= placements):
        raise ValueError('sample placementIndex is out of range')
    return arr


# ---------------------------------------------------------------------------
# Native block copy
# ---------------------------------------------------------------------------


def _placement_pixels(pl: dict[str, Any], scale: float | None = None
                      ) -> tuple[int, int, int, int, int, int, int, int]:
    sx0 = int(round(float(pl['srcX0'])))
    sy0 = int(round(float(pl['srcY0'])))
    sx1 = int(round(float(pl['srcX1'])))
    sy1 = int(round(float(pl['srcY1'])))
    dx0 = int(round(float(pl['dstX0'])))
    dy0 = int(round(float(pl['dstY0'])))
    if scale is None:
        scale = float(pl.get('scale', 1.0))
    sw, sh = sx1 - sx0, sy1 - sy0
    return sx0, sy0, sx1, sy1, dx0, dy0, max(1, int(round(sw * scale))), max(1, int(round(sh * scale)))


def _rect_blocks(sx0: int, sy0: int, sx1: int, sy1: int, bw: int, bh: int) -> tuple[int, int, int, int]:
    return sx0 // bw, sy0 // bh, (sx1 + bw - 1) // bw, (sy1 + bh - 1) // bh


def _expand(rect: tuple[int, int, int, int], ring: int) -> tuple[int, int, int, int]:
    return rect[0] - ring, rect[1] - ring, rect[2] + ring, rect[3] + ring


def _clamp(rect: tuple[int, int, int, int], x1: int, y1: int) -> tuple[int, int, int, int]:
    return max(0, rect[0]), max(0, rect[1]), min(x1, rect[2]), min(y1, rect[3])


def _area(rect: tuple[int, int, int, int]) -> int:
    return max(0, rect[2] - rect[0]) * max(0, rect[3] - rect[1])


@dataclass(frozen=True)
class _LevelPlacement:
    index: int
    src_core: tuple[int, int, int, int]
    dst_core: tuple[int, int, int, int]
    src_write: tuple[int, int, int, int]
    dst_write: tuple[int, int, int, int]


def _level_placements(dds, placements: list[dict[str, Any]], target_size: tuple[int, int],
                      level: int) -> list[_LevelPlacement]:
    """Return per-placement core and clamped gutter rectangles at one mip."""
    src_w, src_h = dds.mips[0].width, dds.mips[0].height
    tgt_w, tgt_h = target_size
    unit = dds.unit
    bw_l = unit << level
    src_mip = dds.mips[level]
    src_bx = (src_mip.width + unit - 1) // unit
    src_by = (src_mip.height + unit - 1) // unit
    tgt_mip_w, tgt_mip_h = _mip_dim(tgt_w, level), _mip_dim(tgt_h, level)
    tgt_bx = (tgt_mip_w + unit - 1) // unit
    tgt_by = (tgt_mip_h + unit - 1) // unit
    if level:
        if src_w != tgt_w and (src_w % (1 << level) or tgt_w % (1 << level)):
            raise _unsafe('mip-dimension-phase', f'level {level}: width {src_w} -> {tgt_w}')
        if src_h != tgt_h and (src_h % (1 << level) or tgt_h % (1 << level)):
            raise _unsafe('mip-dimension-phase', f'level {level}: height {src_h} -> {tgt_h}')

    records = []
    for i, pl in enumerate(placements):
        scale = float(pl.get('scale', 1.0))
        if abs(scale - 1.0) > 1e-9:
            raise _unsafe('placement-scale', f'placement {i} scale={scale:g} needs decoded resampling')
        sx0, sy0, sx1, sy1, dx0, dy0, dw, dh = _placement_pixels(pl, 1.0)
        if sx1 <= sx0 or sy1 <= sy0:
            raise _unsafe('placement-empty', f'placement {i}')
        if sx0 < 0 or sy0 < 0 or sx1 > src_w or sy1 > src_h:
            raise _unsafe('source-bounds', f'placement {i}')
        if dx0 < 0 or dy0 < 0 or dx0 + dw > tgt_w or dy0 + dh > tgt_h:
            raise _unsafe('target-bounds', f'placement {i}')
        if (dx0 - sx0) % bw_l or (dy0 - sy0) % bw_l:
            raise _unsafe('mip-block-phase',
                          f'level {level}: placement {i} offset ({dx0 - sx0},{dy0 - sy0}) '
                          f'must be divisible by {bw_l}')
        src_core = _rect_blocks(sx0, sy0, sx1, sy1, bw_l, bw_l)
        dst_core = _rect_blocks(dx0, dy0, dx0 + dw, dy0 + dh, bw_l, bw_l)
        if src_core[0] < 0 or src_core[1] < 0 or src_core[2] > src_bx or src_core[3] > src_by:
            raise _unsafe('mip-source-bounds', f'level {level}: placement {i}')
        if dst_core[0] < 0 or dst_core[1] < 0 or dst_core[2] > tgt_bx or dst_core[3] > tgt_by:
            raise _unsafe('mip-target-bounds', f'level {level}: placement {i}')
        if (src_core[2] - src_core[0], src_core[3] - src_core[1]) != (
                dst_core[2] - dst_core[0], dst_core[3] - dst_core[1]):
            raise _unsafe('mip-block-count', f'level {level}: placement {i}')
        # Clamp the one-block gutter ring at the mip edge.  Both sides must
        # lose exactly the same ring amounts, otherwise a target gutter would
        # need synthesised clamp content the source does not have.
        src_write = _clamp(_expand(src_core, 1), src_bx, src_by)
        dst_write = _clamp(_expand(dst_core, 1), tgt_bx, tgt_by)
        src_ring = (src_core[0] - src_write[0], src_core[1] - src_write[1],
                    src_write[2] - src_core[2], src_write[3] - src_core[3])
        dst_ring = (dst_core[0] - dst_write[0], dst_core[1] - dst_write[1],
                    dst_write[2] - dst_core[2], dst_write[3] - dst_core[3])
        if src_ring != dst_ring:
            raise _unsafe('gutter-clip', f'level {level}: placement {i}')
        records.append(_LevelPlacement(i, src_core, dst_core, src_write, dst_write))
    return records


def _check_ownership(records: list[_LevelPlacement], blocks_x: int, blocks_y: int,
                     level: int) -> tuple[int, int, int]:
    """Reject destination core/gutter collisions; return block counts."""
    owner = np.full((blocks_y, blocks_x), -1, dtype=np.int32)
    core_blocks = 0
    for rec in records:
        core_blocks += _area(rec.dst_core)
        x0, y0, x1, y1 = rec.dst_core
        sub = owner[y0:y1, x0:x1]
        if np.any(sub >= 0):
            raise _unsafe('destination-overlap', f'level {level}: placement {rec.index}')
        sub[...] = rec.index
    ring_blocks = 0
    for rec in records:
        x0, y0, x1, y1 = rec.dst_write
        sub = owner[y0:y1, x0:x1]
        if np.any((sub >= 0) & (sub != rec.index)):
            raise _unsafe('gutter-overlap', f'level {level}: placement {rec.index}')
        ring_blocks += _area(rec.dst_write) - _area(rec.dst_core)
        sub[...] = rec.index
    return core_blocks, ring_blocks, int((owner >= 0).sum())


def _layout_audit(dds, placements: list[dict[str, Any]], target_size: tuple[int, int]
                  ) -> tuple[int, list[list[_LevelPlacement]], list[dict[str, Any]], list[tuple[int, int, int, int, int, int]]]:
    """Prove the per-mip block layout without writing or decoding pixels."""
    tgt_w, tgt_h = target_size
    target_mips = len(dds.mips)
    if target_mips > max(tgt_w, tgt_h).bit_length():
        raise _unsafe('mip-dimension-phase', 'target would discard source mip levels')
    if target_mips < 1:
        raise _unsafe('target-mips')
    level_records: list[list[_LevelPlacement]] = []
    level_audit: list[dict[str, Any]] = []
    level_geom: list[tuple[int, int, int, int, int, int]] = []
    for level in range(target_mips):
        records = _level_placements(dds, placements, target_size, level)
        level_records.append(records)
        tgt_w_l, tgt_h_l = _mip_dim(tgt_w, level), _mip_dim(tgt_h, level)
        blocks_x = (tgt_w_l + dds.unit - 1) // dds.unit
        blocks_y = (tgt_h_l + dds.unit - 1) // dds.unit
        total_blocks = blocks_x * blocks_y
        level_geom.append((tgt_w_l, tgt_h_l, dds.row_bytes(tgt_w_l),
                           total_blocks * dds.unit_bytes, blocks_x, blocks_y))
        core_blocks, ring_blocks, written = _check_ownership(records, blocks_x, blocks_y, level)

        src_mip = dds.mips[level]
        src_bx = (src_mip.width + dds.unit - 1) // dds.unit
        src_by = (src_mip.height + dds.unit - 1) // dds.unit
        src_owner = np.zeros((src_by, src_bx), dtype=np.int16)
        for rec in records:
            x0, y0, x1, y1 = rec.src_core
            src_owner[y0:y1, x0:x1] += 1
        shared = int((src_owner > 1).sum())
        level_audit.append({
            'level': level, 'width': tgt_w_l, 'height': tgt_h_l,
            'blocks': int(total_blocks), 'coreBlocks': int(core_blocks),
            'gutterBlocks': int(written - core_blocks), 'writtenBlocks': written,
            'survivingBlocks': int(total_blocks - written), 'ringBlocks': int(ring_blocks),
            'sourceSharedBlocks': shared,
            'minCoreGapBlocks': _min_core_gap([rec.dst_core for rec in records]),
        })
    return target_mips, level_records, level_audit, level_geom


def validate_block_layout(
    src: Path,
    placements: list[dict[str, Any]],
    source_size: tuple[int, int],
    target_size: tuple[int, int],
) -> bool:
    """Return True iff ``move_blocks`` would accept this layout.

    Checks the DDS format/header, native scale, per-mip block phase, mip
    density, bounds, gutter clipping and destination ownership; decodes and
    writes nothing.  Strict VRAM estimates can therefore use the exact same
    acceptance test as the raw copy path.
    """
    try:
        src_path = Path(src)
        source_size = (int(source_size[0]), int(source_size[1]))
        target_size = (int(target_size[0]), int(target_size[1]))
        tgt_w, tgt_h = target_size
        if tgt_w <= 0 or tgt_h <= 0 or tgt_w > 16384 or tgt_h > 16384 or not placements:
            return False
        dds = _parse_dds(src_path)
        if (dds.mips[0].width, dds.mips[0].height) != source_size:
            return False
        target_mips = min(len(dds.mips), max(tgt_w, tgt_h).bit_length())
        if target_mips < 1:
            return False
        for level in range(target_mips):
            records = _level_placements(dds, placements, target_size, level)
            width, height = _mip_dim(tgt_w, level), _mip_dim(tgt_h, level)
            _check_ownership(records, (width + dds.unit - 1) // dds.unit,
                             (height + dds.unit - 1) // dds.unit, level)
        return True
    except (ValueError, OSError):
        return False


def _copy_rect(stream, dds, mip, unit_bytes: int, src: tuple[int, int, int, int],
               dst_buffer: bytearray, dst_row_bytes: int, dst: tuple[int, int, int, int]) -> None:
    nbx = src[2] - src[0]
    nby = src[3] - src[1]
    if nbx <= 0 or nby <= 0:
        return
    if (dst[2] - dst[0], dst[3] - dst[1]) != (nbx, nby):
        raise _unsafe('block-count', 'internal copy rectangle mismatch')
    span = nbx * unit_bytes
    for by in range(nby):
        row = dds.read_row(stream, mip, src[1] + by)
        start = src[0] * unit_bytes
        pos = (dst[1] + by) * dst_row_bytes + dst[0] * unit_bytes
        dst_buffer[pos:pos + span] = row[start:start + span]


# ---------------------------------------------------------------------------
# Row readers: decode only the block rows a bilinear sample touches.
# ---------------------------------------------------------------------------


def _native_rows(decoded: np.ndarray, codec: int) -> np.ndarray:
    """Decode module output -> float32 rows with four channels.

    BC1-5 stay in texture_symmetry's exact 210-scaled integer domain; RGBA8
    and BC7 unpack their RGBA8 words.  Same-domain comparisons can therefore be
    exact without converting a whole 8K mip to float arrays.
    """
    rows, width = decoded.shape[:2]
    if codec in (0, 7):
        words = np.asarray(decoded, dtype=np.uint32)
        out = np.empty((rows, width, 4), dtype=np.float32)
        out[..., 0] = words & 0xFF
        out[..., 1] = (words >> 8) & 0xFF
        out[..., 2] = (words >> 16) & 0xFF
        out[..., 3] = words >> 24
        return out
    vals = np.asarray(decoded, dtype=np.float32)
    if abs(codec) == 4:
        v = vals[..., 0]
        out = np.empty((rows, width, 4), dtype=np.float32)
        out[..., 0] = out[..., 1] = out[..., 2] = v
        out[..., 3] = 255.0
        return out
    if abs(codec) == 5:
        out = np.empty((rows, width, 4), dtype=np.float32)
        out[..., 0] = vals[..., 0]
        out[..., 1] = vals[..., 1]
        out[..., 2] = 0.0
        out[..., 3] = 255.0
        return out
    return vals


def _native_rgba8(rows: np.ndarray, codec: int) -> np.ndarray:
    if codec in (0, 7):
        return np.clip(rows, 0, 255).astype(np.uint8)
    out = np.empty(rows.shape, dtype=np.uint8)
    scale = 1.0 / 210.0
    if abs(codec) == 4:
        value = np.clip(np.rint(rows[..., 0] * scale), 0, 255)
        out[..., 0] = out[..., 1] = out[..., 2] = value.astype(np.uint8)
        out[..., 3] = 255
        return out
    if abs(codec) == 5:
        out[..., 0] = np.clip(np.rint(rows[..., 0] * scale), 0, 255).astype(np.uint8)
        out[..., 1] = np.clip(np.rint(rows[..., 1] * scale), 0, 255).astype(np.uint8)
        out[..., 2] = 0
        out[..., 3] = 255
        return out
    return np.clip(np.rint(rows * scale), 0, 255).astype(np.uint8)


class _RowReader:
    """Bounded cache of decoded block rows for one DDS mip."""

    def __init__(self, dds, width: int, height: int, *, mip=None, stream=None, data: bytes | None = None) -> None:
        self.dds = dds
        self.width = width
        self.height = height
        self.mip = mip
        self.stream = stream
        self.data = data
        self.unit = dds.unit
        self.row_bytes = dds.row_bytes(width)
        self._cache: dict[int, np.ndarray] = {}

    def _native(self, block_row: int) -> np.ndarray:
        cached = self._cache.get(block_row)
        if cached is not None:
            return cached
        if self.stream is not None:
            raw = self.dds.read_row(self.stream, self.mip, block_row)
        else:
            start = block_row * self.row_bytes
            raw = bytes(self.data[start:start + self.row_bytes])
        rows = _native_rows(_decode(raw, self.dds, self.width), self.dds.codec)
        if len(self._cache) >= 6:
            self._cache.pop(next(iter(self._cache)))
        self._cache[block_row] = rows
        return rows

    def rgba8(self, block_row: int) -> np.ndarray:
        return _native_rgba8(self._native(block_row), self.dds.codec)

    def bilinear_batch(self, u: np.ndarray, v: np.ndarray) -> np.ndarray:
        """Gather both taps by block row, then interpolate in original sample order."""
        x = np.asarray(u, dtype=np.float64) * self.width - 0.5
        y = np.asarray(v, dtype=np.float64) * self.height - 0.5
        ix, iy = np.floor(x), np.floor(y)
        left = ix.clip(0, self.width - 1).astype(np.intp)
        right = (ix + 1).clip(0, self.width - 1).astype(np.intp)
        yy = np.concatenate((iy, iy + 1)).clip(0, self.height - 1).astype(np.intp)
        blocks, offsets = np.divmod(yy, self.unit)
        order = blocks.argsort()
        splits = np.flatnonzero(np.diff(blocks[order])) + 1
        taps = np.empty((len(order), 2, 4), dtype=np.float32)
        for group in np.split(order, splits):
            if not len(group):
                continue
            row = self._native(int(blocks[group[0]]))
            sample = group % len(u)
            taps[group, 0] = row[offsets[group], left[sample]]
            taps[group, 1] = row[offsets[group], right[sample]]

        # Round each weight separately, as in the scalar float32 calculation.
        fx, fy = (x - ix)[:, None], (y - iy)[:, None]
        wx, wy = (1 - fx).astype(np.float32), (1 - fy).astype(np.float32)
        fx, fy = fx.astype(np.float32), fy.astype(np.float32)
        top, bottom = taps.reshape(2, len(u), 2, 4)
        return ((top[:, 0] * wx + top[:, 1] * fx) * wy
                + (bottom[:, 0] * wx + bottom[:, 1] * fx) * fy)


def _raw_sample_errors(source: _RowReader, target: _RowReader, arrays: dict) -> np.ndarray:
    before = source.bilinear_batch(arrays['u'], arrays['v'])
    after = target.bilinear_batch(arrays['tu'], arrays['tv'])
    return np.abs(before - after).max(axis=1)


def _verify_raw_samples(dds, target_size: tuple[int, int],
                        levels: list[tuple[int, int, bytearray]],
                        placements: list[dict[str, Any]], samples: np.ndarray) -> dict[str, Any]:
    if len(samples) == 0:
        return {'samplesChecked': 0, 'maxSampleError': 0.0, 'perMip': []}
    arrs = _sample_mapping_arrays(placements, samples, dds.mips[0].width, dds.mips[0].height,
                                  target_size[0], target_size[1], scale=1.0)
    per_mip = []
    max_error = 0.0
    with dds.path.open('rb') as stream:
        for level, (tgt_w, tgt_h, buf) in enumerate(levels):
            src_reader = _RowReader(dds, dds.mips[level].width, dds.mips[level].height,
                                    mip=dds.mips[level], stream=stream)
            tgt_reader = _RowReader(dds, tgt_w, tgt_h, data=buf)
            errors = _raw_sample_errors(src_reader, tgt_reader, arrs)
            level_max = float(errors.max())
            bad = int(np.count_nonzero(errors > 1e-4))
            max_error = max(max_error, level_max)
            if bad:
                raise AtlasSampleError(f'level {level}: {bad} bilinear samples differ by up to {level_max:.6g}')
            per_mip.append({'level': level, 'samples': int(len(samples)),
                            'maxError': round(level_max, 10)})
    return {'samplesChecked': int(len(samples)), 'maxSampleError': round(max_error, 10),
            'perMip': per_mip}


def _min_core_gap(rects: list[tuple[int, int, int, int]]) -> int | None:
    if len(rects) < 2 or len(rects) > 512:
        return None
    x0 = np.array([r[0] for r in rects], dtype=np.int64)
    y0 = np.array([r[1] for r in rects], dtype=np.int64)
    x1 = np.array([r[2] for r in rects], dtype=np.int64)
    y1 = np.array([r[3] for r in rects], dtype=np.int64)
    gap_x = np.maximum(0, np.maximum(x0[:, None] - x1[None, :], x0[None, :] - x1[:, None]))
    gap_y = np.maximum(0, np.maximum(y0[:, None] - y1[None, :], y0[None, :] - y1[:, None]))
    gaps = np.maximum(gap_x, gap_y)
    return int(gaps[np.triu_indices(len(rects), 1)].min())


def move_blocks(
    src: Path,
    dst: Path,
    placements: list[dict[str, Any]],
    source_size: tuple[int, int],
    target_size: tuple[int, int],
    *,
    samples: np.ndarray | Iterable[Iterable[float]],
) -> dict[str, Any]:
    """Relocate native DDS blocks into a newly packed atlas.

    ``source_size``/``target_size`` are the DDS canvas sizes for this texture.
    ``samples`` is ``N x 3`` ``(u, v, placementIndex)``.  Returns an audit dict;
    raises ``ValueError`` (reason code on ``exc.reason``) if any block-exact or
    mip-chain condition cannot be proven.
    """
    src_path, dst_path = Path(src), Path(dst)
    source_size = (int(source_size[0]), int(source_size[1]))
    target_size = (int(target_size[0]), int(target_size[1]))
    tgt_w, tgt_h = target_size
    if tgt_w <= 0 or tgt_h <= 0 or tgt_w > 16384 or tgt_h > 16384:
        raise _unsafe('target-size', f'{tgt_w}x{tgt_h}')
    if not placements:
        raise _unsafe('no-placements')

    dds = _parse_dds(src_path)
    src_w, src_h = dds.mips[0].width, dds.mips[0].height
    if (src_w, src_h) != source_size:
        raise _unsafe('source-size', f'header {src_w}x{src_h} != {source_size[0]}x{source_size[1]}')
    arr_samples = _parse_samples(samples, len(placements))
    if len(arr_samples):
        audit = _audit_mapping(placements, arr_samples, source_size, target_size, scale=1.0)
        if audit['mappingFailures']:
            raise AtlasSampleError(f"{audit['mappingFailures']} samples outside their placement", 'sample-mapping')

    target_mips, level_records, level_audit, level_geom = _layout_audit(dds, placements, target_size)
    source_shared = sum(item['sourceSharedBlocks'] for item in level_audit)

    levels: list[tuple[int, int, bytearray]] = []
    with dds.path.open('rb') as stream:
        for level in range(target_mips):
            tgt_w_l, tgt_h_l, row_bytes, size, _bx, _by = level_geom[level]
            buf = bytearray(size)
            for rec in level_records[level]:
                _copy_rect(stream, dds, dds.mips[level], dds.unit_bytes, rec.src_write, buf,
                           row_bytes, rec.dst_write)
            levels.append((tgt_w_l, tgt_h_l, buf))

    sample_report = _verify_raw_samples(dds, target_size, levels, placements, arr_samples)

    header = _target_header(dds, tgt_w, tgt_h, target_mips)
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    temp_path: Path | None = None
    try:
        fd, temp_name = tempfile.mkstemp(prefix='.atlas_pixels_', suffix='.dds', dir=dst_path.parent)
        temp_path = Path(temp_name)
        with os.fdopen(fd, 'wb') as out:
            out.write(header)
            for _w, _h, buf in levels:
                out.write(buf)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temp_path, dst_path)
        temp_path = None
    finally:
        if temp_path is not None:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                pass

    return {
        'ok': True,
        'format': _codec_name(dds.codec),
        'blockWidth': dds.unit,
        'blockBytes': dds.unit_bytes,
        'sourceSize': [src_w, src_h],
        'targetSize': [tgt_w, tgt_h],
        'sourceMips': len(dds.mips),
        'targetMips': target_mips,
        'copiedMips': target_mips,
        'placements': len(placements),
        'gutterBlocks': 1,
        'samples': sample_report,
        'sourceSharedBlocks': int(source_shared),
        'perMip': level_audit,
        'writtenBytes': int(dst_path.stat().st_size),
    }


# ---------------------------------------------------------------------------
# Decoded-image gates and overlays
# ---------------------------------------------------------------------------


def _fmt_name(fmt: Any) -> str | None:
    if fmt is None:
        return None
    if isinstance(fmt, str):
        key = fmt.strip().lower().replace('-', '').replace('_', '')
        if key in _FORMAT_ALIASES:
            return _FORMAT_ALIASES[key]
        if key.startswith('dxgi') and key[4:].isdigit():
            code = _CODEC_NAMES.get(int(key[4:]))
            return code
        for prefix, canonical in (('dxt1', 'bc1'), ('dxt3', 'bc2'), ('dxt5', 'bc3'),
                                  ('ati1', 'bc4'), ('ati2', 'bc5'),
                                  ('rgba8', 'rgba8'), ('bc1', 'bc1'), ('bc2', 'bc2'),
                                  ('bc3', 'bc3'), ('bc4', 'bc4'), ('bc5', 'bc5'),
                                  ('bc7', 'bc7')):
            if key.startswith(prefix):
                return canonical
        return None
    if isinstance(fmt, int):
        return _CODEC_NAMES.get(fmt)
    return None


def _mapping_arrays(pls: list[dict[str, Any]], samples: np.ndarray, source_size: tuple[int, int],
                    target_size: tuple[int, int], scale: float | None = None) -> dict[str, np.ndarray]:
    src_w, src_h = source_size
    tgt_w, tgt_h = target_size
    count = len(samples)
    u, v = samples[:, 0], samples[:, 1]
    idx = samples[:, 2].astype(np.int64)
    sx0 = np.empty(count, dtype=np.float64)
    sy0 = np.empty(count, dtype=np.float64)
    sx1 = np.empty(count, dtype=np.float64)
    sy1 = np.empty(count, dtype=np.float64)
    dx0 = np.empty(count, dtype=np.float64)
    dy0 = np.empty(count, dtype=np.float64)
    dw = np.empty(count, dtype=np.float64)
    dh = np.empty(count, dtype=np.float64)
    scales = np.empty(count, dtype=np.float64)
    for i, pl in enumerate(pls):
        sel = idx == i
        if not sel.any():
            continue
        s = float(pl.get('scale', 1.0)) if scale is None else float(scale)
        x0, y0, x1, y1, ox, oy, w, h = _placement_pixels(pl, s)
        sx0[sel], sy0[sel], sx1[sel], sy1[sel] = x0, y0, x1, y1
        dx0[sel], dy0[sel], dw[sel], dh[sel] = ox, oy, w, h
        scales[sel] = s
    px, py = u * src_w, v * src_h
    tu = (dx0 + (px - sx0) * scales) / float(tgt_w)
    tv = (dy0 + (py - sy0) * scales) / float(tgt_h)
    return {'index': idx, 'u': u, 'v': v, 'px': px, 'py': py,
            'sx0': sx0, 'sy0': sy0, 'sx1': sx1, 'sy1': sy1,
            'dx0': dx0, 'dy0': dy0, 'dw': dw, 'dh': dh, 'scale': scales,
            'tu': tu, 'tv': tv, 'tx': tu * tgt_w, 'ty': tv * tgt_h}


def _sample_mapping_arrays(pls: list[dict[str, Any]], samples: np.ndarray, src_w: int, src_h: int,
                           tgt_w: int, tgt_h: int, scale: float | None = None) -> dict[str, np.ndarray]:
    return _mapping_arrays(pls, samples, (src_w, src_h), (tgt_w, tgt_h), scale)


def _audit_mapping(pls: list[dict[str, Any]], samples: np.ndarray, source_size: tuple[int, int],
                   target_size: tuple[int, int], scale: float | None = None) -> dict[str, Any]:
    src_w, src_h = source_size
    tgt_w, tgt_h = target_size
    arrs = _mapping_arrays(pls, samples, source_size, target_size, scale)
    eps = 0.5
    inside_src = ((arrs['px'] >= arrs['sx0'] - eps) & (arrs['px'] <= arrs['sx1'] + eps)
                  & (arrs['py'] >= arrs['sy0'] - eps) & (arrs['py'] <= arrs['sy1'] + eps))
    inside_dst = ((arrs['tx'] >= arrs['dx0'] - eps) & (arrs['tx'] <= arrs['dx0'] + arrs['dw'] + eps)
                  & (arrs['ty'] >= arrs['dy0'] - eps) & (arrs['ty'] <= arrs['dy0'] + arrs['dh'] + eps))
    clipped = np.zeros(len(samples), dtype=bool)
    for i, pl in enumerate(pls):
        sel = arrs['index'] == i
        if not sel.any():
            continue
        effective = float(scale) if scale is not None else float(pl.get('scale', 1.0))
        sx0, sy0, sx1, sy1, dx0, dy0, dw, dh = _placement_pixels(pl, effective)
        if sx0 < 0 or sy0 < 0 or sx1 > src_w or sy1 > src_h or dx0 < 0 or dy0 < 0 \
                or dx0 + dw > tgt_w or dy0 + dh > tgt_h:
            clipped[sel] = True
    scale_arr = np.where(arrs['scale'] > 0, arrs['scale'], 1.0)
    back_u = (arrs['sx0'] + (arrs['tx'] - arrs['dx0']) / scale_arr) / float(src_w)
    back_v = (arrs['sy0'] + (arrs['ty'] - arrs['dy0']) / scale_arr) / float(src_h)
    mapping_error = np.maximum(np.abs(back_u - arrs['u']), np.abs(back_v - arrs['v']))
    out_of_target = (arrs['tx'] < 0) | (arrs['tx'] > tgt_w) | (arrs['ty'] < 0) | (arrs['ty'] > tgt_h)
    fail = (~inside_src) | ((~inside_dst) & ~(clipped & out_of_target)) | (mapping_error > 1e-4)
    arrs['failureMask'] = fail
    arrs['clippedMask'] = clipped
    return {'arrays': arrs, 'mappingFailures': int(fail.sum()),
            'clippedSamples': int(clipped.sum()),
            'maxMappingError': float(mapping_error.max()) if len(mapping_error) else 0.0,
            'failureMask': fail}


def _bilinear_image(image: np.ndarray, u: np.ndarray, v: np.ndarray) -> np.ndarray:
    if len(u) == 0:
        return np.zeros((0, image.shape[2]), dtype=np.float64)
    h, w = image.shape[:2]
    x = u * w - 0.5
    y = v * h - 0.5
    x0 = np.floor(x).astype(np.int64)
    y0 = np.floor(y).astype(np.int64)
    fx = (x - x0)[:, None]
    fy = (y - y0)[:, None]
    x0c = np.clip(x0, 0, w - 1)
    x1c = np.clip(x0 + 1, 0, w - 1)
    y0c = np.clip(y0, 0, h - 1)
    y1c = np.clip(y0 + 1, 0, h - 1)
    a = image[y0c, x0c].astype(np.float64)
    b = image[y0c, x1c].astype(np.float64)
    c = image[y1c, x0c].astype(np.float64)
    d = image[y1c, x1c].astype(np.float64)
    return (a * (1 - fx) + b * fx) * (1 - fy) + (c * (1 - fx) + d * fx) * fy


_DEFAULT_LIMITS = {
    'rgba8': {'rgb': {'max': 0.0, 'mean': 0.0, 'p99': 0.0},
              'alpha': {'max': 0.0, 'mean': 0.0, 'p99': 0.0}},
    'bc1': {'rgb': {'max': 40.0, 'mean': 5.0, 'p99': 22.0},
            'alpha': {'max': 8.0, 'mean': 1.0, 'p99': 8.0}},
    'bc2': {'rgb': {'max': 40.0, 'mean': 5.0, 'p99': 22.0},
            'alpha': {'max': 32.0, 'mean': 4.0, 'p99': 20.0}},
    'bc3': {'rgb': {'max': 24.0, 'mean': 3.0, 'p99': 14.0},
            'alpha': {'max': 32.0, 'mean': 4.0, 'p99': 20.0}},
    'bc4': {'rgb': {'max': 20.0, 'mean': 2.5, 'p99': 12.0},
            'alpha': {'max': 0.0, 'mean': 0.0, 'p99': 0.0}},
    'bc5': {'rgb': {'max': 20.0, 'mean': 2.5, 'p99': 12.0},
            'alpha': {'max': 0.0, 'mean': 0.0, 'p99': 0.0}},
    'bc7': {'rgb': {'max': 16.0, 'mean': 2.0, 'p99': 10.0},
            'alpha': {'max': 24.0, 'mean': 3.0, 'p99': 16.0}},
    'unknown': {'rgb': {'max': 32.0, 'mean': 4.0, 'p99': 18.0},
                'alpha': {'max': 40.0, 'mean': 5.0, 'p99': 24.0}},
}
_EXACT_LIMITS = {'rgb': {'max': 1.0, 'mean': 0.25, 'p99': 1.0},
                 'alpha': {'max': 1.0, 'mean': 0.25, 'p99': 1.0}}


def _limits_for(fmt: str | None, encoded: bool, bc5: bool, override: dict[str, Any] | None) -> dict[str, Any]:
    if bc5:
        fmt = 'bc5'
    base = _DEFAULT_LIMITS.get(fmt or 'unknown', _DEFAULT_LIMITS['unknown']) if encoded else _EXACT_LIMITS
    limits = {key: dict(value) for key, value in base.items()}
    limits['normal'] = {'maxDeg': 6.0, 'meanDeg': 1.5} if encoded else {'maxDeg': 0.05, 'meanDeg': 0.01}
    if bc5:
        limits['alpha'] = {'max': 0.0, 'mean': 0.0, 'p99': 0.0}
    if override:
        for key, value in override.items():
            if key in ('rgb', 'alpha', 'normal') and isinstance(value, dict):
                limits[key].update({k: float(v) for k, v in value.items()})
            else:
                limits[key] = value
    return limits


def _stats(error: np.ndarray) -> dict[str, float]:
    if error.size == 0:
        return {'max': 0.0, 'mean': 0.0, 'p99': 0.0}
    return {'max': float(error.max()), 'mean': float(error.mean()),
            'p99': float(np.percentile(error, 99.0))}


def _normal_angles(before: np.ndarray, after: np.ndarray) -> np.ndarray:
    def decode(vals: np.ndarray) -> np.ndarray:
        nx = vals[:, 0] / 127.5 - 1.0
        ny = vals[:, 1] / 127.5 - 1.0
        nz = np.sqrt(np.maximum(0.0, 1.0 - nx * nx - ny * ny))
        vec = np.stack((nx, ny, nz), axis=1)
        norm = np.linalg.norm(vec, axis=1, keepdims=True)
        return vec / np.where(norm > 1e-9, norm, 1.0)
    dot = np.sum(decode(before) * decode(after), axis=1)
    return np.degrees(np.arccos(np.clip(dot, -1.0, 1.0)))


def _fit_panel(image: Image.Image, max_dim: int = 2048) -> Image.Image:
    longest = max(image.size)
    if longest <= max_dim:
        return image
    scale = max_dim / float(longest)
    return image.resize((max(1, round(image.width * scale)), max(1, round(image.height * scale))),
                        Image.Resampling.BILINEAR)


def _marker_pixels(points: np.ndarray, width: int, height: int) -> list[tuple[int, int]]:
    if len(points) == 0:
        return []
    x = np.clip(np.round(points[:, 0] * width - 0.5).astype(np.int64), 0, width - 1)
    y = np.clip(np.round(points[:, 1] * height - 0.5).astype(np.int64), 0, height - 1)
    return list(zip(x.tolist(), y.tolist()))


def _write_overlay(before: Image.Image, after: Image.Image, path: Path, *,
                   points_before: np.ndarray | None = None,
                   points_after: np.ndarray | None = None,
                   bad: np.ndarray | None = None,
                   add_diff: bool = False) -> dict[str, Any]:
    before = _fit_panel(before.convert('RGBA'))
    after = _fit_panel(after.convert('RGBA'))
    panels = [before, after]
    labels = ['before', 'after']
    if add_diff and before.size == after.size:
        b = np.asarray(before, dtype=np.int16)
        a = np.asarray(after, dtype=np.int16)
        vis = np.clip(np.abs(a - b).max(axis=2) * 4, 0, 255).astype(np.uint8)
        diff_im = np.stack((vis, np.zeros_like(vis), np.zeros_like(vis),
                            np.full_like(vis, 255)), axis=2)
        panels.append(Image.fromarray(diff_im, 'RGBA'))
        labels.append('diff-x4')
    gap = 4
    width = sum(p.width for p in panels) + gap * (len(panels) - 1)
    height = max(p.height for p in panels)
    canvas = Image.new('RGBA', (width, height), (18, 18, 20, 255))
    offsets, x = [], 0
    for panel in panels:
        canvas.paste(panel, (x, 0))
        offsets.append(x)
        x += panel.width + gap
    draw = ImageDraw.Draw(canvas)
    markers = 0
    colors = None if bad is None else [
        (220, 48, 48, 255) if flag else (40, 190, 90, 255) for flag in bad.tolist()
    ]
    for points, offset, panel in ((points_before, offsets[0], panels[0]),
                                  (points_after, offsets[1], panels[1])):
        if points is None:
            continue
        for n, (px, py) in enumerate(_marker_pixels(points, panel.width, panel.height)):
            color = colors[n] if colors is not None and n < len(colors) else (255, 210, 40, 255)
            draw.rectangle((offset + px - 1, py - 1, offset + px + 1, py + 1), fill=color)
            markers += 1
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(path, format='PNG', compress_level=1)
    return {'overlay': str(path), 'width': width, 'height': height,
            'panels': labels, 'markers': markers}


def _as_rgba(image: Image.Image) -> np.ndarray:
    return np.asarray(image if image.mode == 'RGBA' else image.convert('RGBA'), dtype=np.uint8)


def _sample_images(before: Image.Image, after: Image.Image, placements: list[dict[str, Any]],
                   source_size: tuple[int, int], target_size: tuple[int, int], scale: float,
                   samples: np.ndarray, *, before_source: bool) -> tuple[np.ndarray, np.ndarray]:
    arrs = _mapping_arrays(placements, samples, source_size, target_size, scale)
    after_vals = _bilinear_image(_as_rgba(after), arrs['tu'], arrs['tv'])
    before_arr = _as_rgba(before)
    before_vals = (_bilinear_image(before_arr, arrs['u'], arrs['v']) if before_source
                   else _bilinear_image(before_arr, arrs['tu'], arrs['tv']))
    return before_vals, after_vals


def verify_pixels(
    before: Image.Image,
    after: Image.Image,
    placements: list[dict[str, Any]],
    source_size: tuple[int, int],
    target_size: tuple[int, int],
    scale: float,
    samples: np.ndarray | Iterable[Iterable[float]],
    *,
    encoded: bool,
    overlay: Path | None = None,
    overlay_on_failure: bool = True,
    bc5: bool = False,
    fmt: Any = None,
    limits: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Gate decoded before/after RGBA images against the repack mapping.

    ``samples`` is ``N x 3`` ``(u, v, placementIndex)``.  Pre-encode
    (``encoded=False``) with ``before`` in original layout and ``after`` in
    target layout compares bilinear samples when scale is 1 and nothing is
    clipped; with an arbitrary scale/clipping it verifies only the mapping
    (round-trip <= 1e-4, source/destination containment) and returns
    ``mappingOnly=True``.  Post-encode (``encoded=True``) expects ``before`` to
    be the pre-encode target RGBA and ``after`` its decoded encoding, and
    applies codec-aware channel/alpha/normal limits.
    """
    source_size = (int(source_size[0]), int(source_size[1]))
    target_size = (int(target_size[0]), int(target_size[1]))
    src_w, src_h = source_size
    tgt_w, tgt_h = target_size
    scale = float(scale)
    if not math.isfinite(scale) or scale <= 0:
        raise ValueError('scale must be positive and finite')
    arr_samples = _parse_samples(samples, len(placements))
    before_rgba = before if before.mode == 'RGBA' else before.convert('RGBA')
    after_rgba = after if after.mode == 'RGBA' else after.convert('RGBA')
    before_source = before_rgba.size == source_size
    before_target = before_rgba.size == target_size
    if after_rgba.size != target_size:
        raise ValueError(f'after must be target {target_size}, got {after_rgba.size}')
    if encoded:
        # The post gate compares the pre-encode target RGBA with its decode;
        # the source-layout image is not accepted here.
        if not before_target:
            raise ValueError(f'post gate before must be target {target_size}, got {before_rgba.size}')
        before_is_source = False
    else:
        if not (before_source or before_target):
            raise ValueError(f'pre gate before must be source {source_size} or target {target_size}, got {before_rgba.size}')
        before_is_source = bool(before_source)

    audit = _audit_mapping(placements, arr_samples, source_size, target_size, scale=scale)
    arrays = audit['arrays']
    src_clipped = dst_clipped = False
    for pl in placements:
        sx0, sy0, sx1, sy1, dx0, dy0, dw, dh = _placement_pixels(pl, scale)
        src_clipped = src_clipped or sx0 < 0 or sy0 < 0 or sx1 > src_w or sy1 > src_h
        dst_clipped = dst_clipped or dx0 < 0 or dy0 < 0 or dx0 + dw > tgt_w or dy0 + dh > tgt_h

    fmt_name = 'bc5' if bc5 else (_fmt_name(fmt) or 'unknown')
    limits = _limits_for(fmt_name, encoded, bc5, limits)
    mapping_only = bool((not encoded) and (abs(scale - 1.0) > 1e-9 or src_clipped or dst_clipped))
    result: dict[str, Any] = {
        'ok': audit['mappingFailures'] == 0,
        'mode': 'post' if encoded else 'pre',
        'encoded': bool(encoded),
        'mappingOnly': mapping_only,
        'samples': int(len(arr_samples)),
        'mappingFailures': audit['mappingFailures'],
        'clippedSamples': audit['clippedSamples'],
        'maxMappingError': round(audit['maxMappingError'], 10),
        'sourceClipped': bool(src_clipped),
        'targetClipped': bool(dst_clipped),
        'format': fmt_name,
        'limits': limits,
        'channelErrors': {},
        'mismatches': 0,
        'notes': [],
        'overlay': None,
    }

    # Edge samples are excluded whenever the decoded fallback reconstructed the
    # gutter by dilation (all pre checks and source-layout post checks), so a
    # tap touching synthesised padding is not mistaken for a resampling error.
    interior = bool(mapping_only or not encoded or before_is_source)
    check = ~arrays['failureMask']
    if interior:
        check &= ((arrays['px'] >= arrays['sx0'] + 1.0) & (arrays['px'] <= arrays['sx1'] - 1.0)
                  & (arrays['py'] >= arrays['sy0'] + 1.0) & (arrays['py'] <= arrays['sy1'] - 1.0))
    if mapping_only:
        check = np.zeros(len(arr_samples), dtype=bool)
        result['notes'].append('pixel comparison skipped: scaled/clipped pre gate is mapping-only')
    result['checked'] = int(check.sum())
    result['edgeSamples'] = int(len(arr_samples) - check.sum())
    result['pixelChecked'] = bool(not mapping_only and check.sum() > 0)
    if not mapping_only and not check.any():
        result['notes'].append('no interior samples: mapping checked only')

    before_vals, after_vals = _sample_images(before_rgba, after_rgba, placements, source_size,
                                             target_size, scale, arr_samples,
                                             before_source=before_is_source)
    if check.any():
        b, a = before_vals[check], after_vals[check]
        diff = np.abs(a - b)
        is_bc5 = bc5 or fmt_name == 'bc5'
        channels = {'r': 0, 'g': 1} if is_bc5 else {'r': 0, 'g': 1, 'b': 2, 'a': 3}
        alpha_binary = bool(np.all((b[:, 3] <= 1.0) | (b[:, 3] >= 254.0)))
        rgb_limits, alpha_limits = limits['rgb'], limits['alpha']
        failures = 0
        for name, ch in channels.items():
            stats = _stats(diff[:, ch])
            result['channelErrors'][name] = {k: round(v, 6) for k, v in stats.items()}
            allowed = alpha_limits if name == 'a' else rgb_limits
            if encoded and name == 'a' and fmt_name == 'bc1' and not alpha_binary:
                result['notes'].append('bc1 alpha is not binary; alpha comparison skipped')
                continue
            if (stats['max'] > allowed['max'] or stats['mean'] > allowed['mean']
                    or stats['p99'] > allowed['p99']):
                failures += 1
        if is_bc5:
            angles = _normal_angles(b, a)
            normal = {'maxDeg': float(angles.max()) if angles.size else 0.0,
                      'meanDeg': float(angles.mean()) if angles.size else 0.0}
            result['normalAngle'] = {k: round(v, 6) for k, v in normal.items()}
            if (normal['maxDeg'] > limits['normal']['maxDeg']
                    or normal['meanDeg'] > limits['normal']['meanDeg']):
                failures += 1
        bad = (diff.max(axis=1) > max(rgb_limits['max'], alpha_limits['max']))
        if failures:
            result['ok'] = False
            result['mismatches'] = int(failures)
        result['maxError'] = round(float(diff.max()) if diff.size else 0.0, 6)
        result['meanError'] = round(float(diff.mean()) if diff.size else 0.0, 6)
    else:
        # No pixel check ran (mapping-only or no interior samples): leave the
        # overlay markers neutral rather than claiming a pass.
        bad = None
        result['maxError'] = 0.0
        result['meanError'] = 0.0

    if overlay is not None and (result['ok'] or overlay_on_failure):
        points_before = (np.stack((arrays['u'], arrays['v']), axis=1) if before_is_source
                        else np.stack((arrays['tu'], arrays['tv']), axis=1))
        points_after = np.stack((arrays['tu'], arrays['tv']), axis=1)
        result['overlay'] = _write_overlay(
            before_rgba, after_rgba, Path(overlay), points_before=points_before,
            points_after=points_after, bad=bad,
            add_diff=bool(before_target and not mapping_only),
        )['overlay']
    return result


def _thumbnail(path: Path, level: int = 0, max_dim: int = 2048) -> Image.Image:
    dds = _parse_dds(Path(path))
    if level < 0 or level >= len(dds.mips):
        raise ValueError(f'level {level} out of range (0..{len(dds.mips) - 1})')
    mip = dds.mips[level]
    width, height = mip.width, mip.height
    step = max(1, math.ceil(max(width, height) / max_dim))
    out_w = max(1, math.ceil(width / step))
    out_h = max(1, math.ceil(height / step))
    xs = np.minimum(width - 1, np.arange(out_w, dtype=np.int64) * step)
    out = np.empty((out_h, out_w, 4), dtype=np.uint8)
    with dds.path.open('rb') as stream:
        reader = _RowReader(dds, width, height, mip=mip, stream=stream)
        for oy in range(out_h):
            sy = min(height - 1, oy * step)
            br, off = divmod(sy, dds.unit)
            out[oy] = reader.rgba8(br)[off, xs]
    return Image.fromarray(out, 'RGBA')


def overlay_raw(
    src: Path,
    dst: Path,
    placements: list[dict[str, Any]],
    source_size: tuple[int, int],
    target_size: tuple[int, int],
    samples: np.ndarray | Iterable[Iterable[float]],
    overlay: Path,
    *,
    level: int = 0,
    bc5: bool = False,
) -> dict[str, Any]:
    """Write a downsampled before/after PNG for a native ``move_blocks`` result.

    Panels are the decoded source and target mips at ``level``; markers are the
    source UV and its mapped target UV, coloured red when the bilinear sample
    differs.  Only the sampled block rows are decoded, so an 8K BC7 pair does
    not allocate a full-size float frame.
    """
    src_path, dst_path = Path(src), Path(dst)
    source_size = (int(source_size[0]), int(source_size[1]))
    target_size = (int(target_size[0]), int(target_size[1]))
    arr_samples = _parse_samples(samples, len(placements))
    src_dds = _parse_dds(src_path)
    dst_dds = _parse_dds(dst_path)
    if level < 0 or level >= len(src_dds.mips) or level >= len(dst_dds.mips):
        raise ValueError(f'level {level} out of range')
    before = _thumbnail(src_path, level, max_dim=2048)
    after = _thumbnail(dst_path, level, max_dim=2048)
    arrs = _mapping_arrays(placements, arr_samples, source_size, target_size, scale=1.0)
    mapping = _audit_mapping(placements, arr_samples, source_size, target_size, scale=1.0)
    info = {'ok': mapping['mappingFailures'] == 0, 'level': level, 'bc5': bool(bc5),
            'sourceLevelSize': [src_dds.mips[level].width, src_dds.mips[level].height],
            'targetLevelSize': [dst_dds.mips[level].width, dst_dds.mips[level].height],
            'samples': int(len(arr_samples)),
            'mappingFailures': mapping['mappingFailures']}
    if len(arr_samples):
        with src_dds.path.open('rb') as src_stream, dst_dds.path.open('rb') as dst_stream:
            src_reader = _RowReader(src_dds, src_dds.mips[level].width, src_dds.mips[level].height,
                                    mip=src_dds.mips[level], stream=src_stream)
            dst_reader = _RowReader(dst_dds, dst_dds.mips[level].width, dst_dds.mips[level].height,
                                    mip=dst_dds.mips[level], stream=dst_stream)
            sample_bad = _raw_sample_errors(src_reader, dst_reader, arrs) > 1e-4
        info['sampleMismatches'] = int(sample_bad.sum())
        bad = sample_bad | mapping['failureMask']
    else:
        bad = None
        info['sampleMismatches'] = 0
    points_before = np.stack((arrs['u'], arrs['v']), axis=1)
    points_after = np.stack((arrs['tu'], arrs['tv']), axis=1)
    written = _write_overlay(before, after, Path(overlay), points_before=points_before,
                             points_after=points_after, bad=bad, add_diff=False)
    info['overlay'] = written['overlay']
    return info
