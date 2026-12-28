"""Inspect DDS symmetry and compact invariant axes without changing UVs.

For one mip, an invariant axis contributes the same texel to every tap along
that axis. Collapsing it preserves normalized point/bilinear samples (clamp,
repeat, mirror, mirror-once); the other axis keeps its original size and texels.
This does not hold for anisotropic footprints or dimension-dependent shader
access. With multiple mips even isotropic LOD may change, so we only compact if
all samples in all mips have the same value. The caller must rule out border
color, dimension-dependent access, runtime size-cap fallback and (for
nonconstant images) anisotropic filtering for every consumer. No mirror folds.
"""
from __future__ import annotations

import os
import stat
import struct
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

import numpy as np
from PIL import Image

_RGBA = 0
_BC1, _BC2, _BC3, _BC4, _BC5, _BC7 = 1, 2, 3, 4, 5, 7
_BC4S, _BC5S = -4, -5
_DXGI = {
    28: _RGBA, 29: _RGBA, 71: _BC1, 72: _BC1, 74: _BC2, 75: _BC2,
    77: _BC3, 78: _BC3, 80: _BC4, 81: _BC4S, 83: _BC5, 84: _BC5S,
    98: _BC7, 99: _BC7,
}
_FOURCC = {
    b'DXT1': _BC1, b'DXT2': _BC2, b'DXT3': _BC2, b'DXT4': _BC3, b'DXT5': _BC3,
    b'ATI1': _BC4, b'BC4U': _BC4, b'BC4S': _BC4S,
    b'ATI2': _BC5, b'BC5U': _BC5, b'BC5S': _BC5S,
}
# D3D11 allows higher precision than 8-bit decode for the older BC formats.
# D3D11.3 functional spec §19.5: palette interpolation denominators for BC1–5
# divide 210. Compare exact integer numerators, not rounded RGBA8 approximations.
_SCALE = 210
_SHIFT2 = 2 * np.arange(16, dtype=np.uint32)
_SHIFT3 = 3 * np.arange(16, dtype=np.uint64)
_SHIFT4 = 4 * np.arange(16, dtype=np.uint64)


class _InvalidDDS(ValueError):
    pass


@dataclass(frozen=True)
class _Mip:
    width: int
    height: int
    offset: int


@dataclass(frozen=True)
class _DDS:
    header: bytes
    codec: int
    eff_supported: bool
    mips: tuple[_Mip, ...]

    @property
    def unit(self) -> int:
        return 1 if self.codec == _RGBA else 4

    @property
    def unit_bytes(self) -> int:
        return 4 if self.codec == _RGBA else 8 if abs(self.codec) in (_BC1, _BC4) else 16

    def row_bytes(self, width: int) -> int:
        return (width + self.unit - 1) // self.unit * self.unit_bytes

    def read_row(self, stream: BinaryIO, mip: _Mip, y: int) -> bytes:
        size = self.row_bytes(mip.width)
        stream.seek(mip.offset + y * size)
        data = stream.read(size)
        if len(data) != size:
            raise _InvalidDDS('invalid-dds')
        return data


def _parse(stream: BinaryIO, size: int) -> _DDS:
    hdr = stream.read(128)
    if (len(hdr) != 128 or hdr[:4] != b'DDS ' or struct.unpack_from('<I', hdr, 4)[0] != 124
            or struct.unpack_from('<I', hdr, 76)[0] != 32):
        raise _InvalidDDS('invalid-dds')
    flags, h, w, pitch, depth, count = struct.unpack_from('<6I', hdr, 8)
    caps2 = struct.unpack_from('<I', hdr, 112)[0]
    if flags & 0x1007 != 0x1007:
        raise _InvalidDDS('invalid-dds')
    if flags & 0x800000 or caps2 or depth > 1:
        raise _InvalidDDS('unsupported-dds')
    count = max(1, count)
    if not (0 < w <= 16384 and 0 < h <= 16384 and count <= max(w, h).bit_length()):
        raise _InvalidDDS('invalid-dds')
    pf, fourcc, bits, r, g, b, a = struct.unpack_from('<I4s5I', hdr, 80)
    eff_supported = True
    if pf & 4:
        if fourcc == b'DX10':
            dx10 = stream.read(20)
            if len(dx10) != 20:
                raise _InvalidDDS('invalid-dds')
            dxgi, dim, misc, array, alpha_mode = struct.unpack('<5I', dx10)
            if dim != 3 or misc or array != 1 or alpha_mode > 4:
                raise _InvalidDDS('unsupported-dds')
            hdr += dx10
            codec = _DXGI.get(dxgi)
        else:
            codec = _FOURCC.get(fourcc)
            eff_supported = fourcc in (b'DXT1', b'DXT5', b'ATI1', b'BC4U', b'ATI2', b'BC5U')
    elif pf & 0x41 == 0x41 and bits == 32 and (r, g, b, a) in (
        (0xff, 0xff00, 0xff0000, 0xff000000), (0xff0000, 0xff00, 0xff, 0xff000000),
    ):
        codec = _RGBA
        eff_supported = r == 0xff
    else:
        codec = None
    if codec is None:
        raise _InvalidDDS('unsupported-dds')
    if codec == _RGBA and flags & 8 and pitch != w * 4:
        raise _InvalidDDS('unsupported-dds')
    eff_supported &= codec not in (_BC2, _BC4S, _BC5S)
    dds = _DDS(hdr, codec, eff_supported, ())
    at = len(hdr)
    mips = []
    for level in range(count):
        lw, lh = max(1, w >> level), max(1, h >> level)
        mips.append(_Mip(lw, lh, at))
        at += dds.row_bytes(lw) * ((lh + dds.unit - 1) // dds.unit)
    if at != size:
        raise _InvalidDDS('invalid-dds')
    return _DDS(hdr, codec, eff_supported, tuple(mips))


def _indices(data: bytes, stride: int, offset: int, dtype: str, shifts: np.ndarray, mask: int) -> np.ndarray:
    packed = np.ndarray((len(data) // stride,), dtype=dtype, buffer=data, offset=offset, strides=(stride,))
    return ((packed[:, None] >> shifts) & mask).astype(np.intp)


def _scalar_bc(data: bytes, stride: int, off: int, signed: bool = False) -> np.ndarray:
    endpoints = np.ndarray((len(data) // stride, 2), dtype=np.int8 if signed else np.uint8,
                           buffer=data, offset=off, strides=(stride, 1)).astype(np.int32)
    long = endpoints[:, 0] > endpoints[:, 1]
    if signed:
        np.maximum(endpoints, -127, out=endpoints)
    a, b = endpoints.T
    palette = np.empty((len(a), 8), dtype=np.int32)
    palette[:, 0], palette[:, 1] = a * _SCALE, b * _SCALE
    for i in range(1, 7):
        if i <= 4:
            short = ((5 - i) * a + i * b) * (_SCALE // 5)
        else:
            short = ((-127 if signed else 0) if i == 5 else (127 if signed else 255)) * _SCALE
        palette[:, i + 1] = np.where(long, ((7 - i) * a + i * b) * (_SCALE // 7), short)
    return np.take_along_axis(palette, _indices(data, stride, off, '<u8', _SHIFT3 + 16, 7), axis=1)


def _color_bc(data: bytes, stride: int, *, bc1: bool) -> np.ndarray:
    off = 0 if bc1 else 8
    n = len(data) // stride
    words = np.ndarray((n, 2), '<u2', buffer=data, offset=off, strides=(stride, 2))
    c = (words[..., None] >> np.array([11, 5, 0], dtype=np.uint16)) & np.array([31, 63, 31], dtype=np.uint16)
    c = ((c << np.array([3, 2, 3], dtype=np.uint16)) | (c >> np.array([2, 4, 2], dtype=np.uint16))).astype(np.int32)
    a, b = c[:, 0], c[:, 1]
    palette = np.full((n, 4, 4), 255 * _SCALE, dtype=np.int32)
    palette[:, 0, :3], palette[:, 1, :3] = a * _SCALE, b * _SCALE
    palette[:, 2, :3], palette[:, 3, :3] = (2 * a + b) * (_SCALE // 3), (a + 2 * b) * (_SCALE // 3)
    if bc1:
        short = words[:, 0] <= words[:, 1]
        palette[short, 2, :3] = (a[short] + b[short]) * (_SCALE // 2)
        palette[short, 3] = 0
    return palette[np.arange(n)[:, None], _indices(data, stride, off + 4, '<u4', _SHIFT2, 3)]


def _block_rows(pixels: np.ndarray, width: int) -> np.ndarray:
    channels = pixels.shape[-1]
    return pixels.reshape(-1, 4, 4, channels).transpose(1, 0, 2, 3).reshape(4, -1, channels)[:, :width]


def _decode(data: bytes, dds: _DDS, width: int) -> np.ndarray:
    """Decode one scanline (RGBA8) or up to four (one BC block row)."""
    codec = dds.codec
    if codec == _RGBA:
        return np.frombuffer(data, dtype='<u4').reshape(1, width)
    if codec == _BC7:
        with Image.frombytes('RGBA', (width, 4), data, 'bcn', (7, 'BC7')) as im:
            decoded = np.frombuffer(im.tobytes(), dtype='<u4').reshape(4, width)
        # D3D11 specifies transparent black for reserved mode 8; Pillow
        # returns opaque black. Correct it before comparing alpha channels.
        modes = np.frombuffer(data, dtype=np.uint8)[::16]
        if np.any(modes == 0):
            decoded = decoded.copy()
            last = width // 4
            decoded[:, :last * 4].reshape(4, last, 4)[:, modes[:last] == 0, :] = 0
            if width % 4 and not modes[last]:
                decoded[:, last * 4:] = 0
        return decoded
    stride = dds.unit_bytes
    if abs(codec) == _BC5:
        pixels = np.stack((_scalar_bc(data, stride, 0, codec < 0), _scalar_bc(data, stride, 8, codec < 0)), axis=-1)
    elif abs(codec) == _BC4:
        pixels = _scalar_bc(data, stride, 0, codec < 0)[..., None]
    else:
        pixels = _color_bc(data, stride, bc1=codec == _BC1)
        if codec == _BC2:
            pixels[:, :, 3] = _indices(data, stride, 0, '<u8', _SHIFT4, 15) * (17 * _SCALE)
        elif codec == _BC3:
            pixels[:, :, 3] = _scalar_bc(data, stride, 0)
    return _block_rows(pixels, width)


def _rows(stream: BinaryIO, dds: _DDS, mip: _Mip, y: int, count: int,
          first_raw: bytes, first: np.ndarray) -> np.ndarray:
    block_y, row = divmod(y, dds.unit)
    raw = dds.read_row(stream, mip, block_y)
    head = first if raw == first_raw else _decode(raw, dds, mip.width)
    if row + count <= dds.unit:
        return head[row:row + count]
    raw_tail = dds.read_row(stream, mip, block_y + 1)
    if raw_tail == raw:
        tail = head
    else:
        tail = first if raw_tail == first_raw else _decode(raw_tail, dds, mip.width)
    return np.concatenate((head[row:], tail[:row + count - dds.unit]))


@dataclass
class _Symmetry:
    mirror_x: bool
    mirror_y: bool
    rows: bool = True
    columns: bool = True
    constant: bool = True


def _symmetry(stream: BinaryIO, dds: _DDS, mirror: bool) -> _Symmetry:
    flags = _Symmetry(mirror, mirror)
    base_color = None
    for mip in dds.mips:
        w, h = mip.width, mip.height
        if not (flags.mirror_x or flags.mirror_y or flags.rows or flags.columns):
            break
        first_raw = dds.read_row(stream, mip, 0)
        first = _decode(first_raw, dds, w)
        if base_color is None:
            base_color = first[0, 0]
        elif flags.constant:
            flags.constant = np.array_equal(base_color, first[0, 0])
        first_uniform = flags.rows and bool(np.all(first[:h] == first[0]))
        for y in range(0, h, dds.unit):
            if not (flags.mirror_x or flags.mirror_y or flags.rows or flags.columns):
                break
            if y >= h // 2 and not (flags.mirror_x or flags.rows or flags.columns):
                break
            raw = dds.read_row(stream, mip, y // dds.unit) if y else first_raw
            rows = (first if raw == first_raw else _decode(raw, dds, w))[:h - y]
            if flags.rows:
                flags.rows = first_uniform if raw == first_raw else bool(np.all(rows == first[0]))
            if flags.columns:
                flags.columns = bool(np.all(rows == rows[:, :1]))
            if flags.mirror_x and not flags.columns:
                flags.mirror_x = np.array_equal(rows, rows[:, ::-1])
            count = min(len(rows), h // 2 - y)
            if flags.mirror_y and count > 0:
                opposite = _rows(stream, dds, mip, h - y - count, count, first_raw, first)
                flags.mirror_y = np.array_equal(rows[:count], opposite[::-1])
        flags.constant &= flags.rows and flags.columns
    return flags


def _bc_operations(data: bytes, dds: _DDS, width: int) -> np.ndarray:
    """Represent decoder operations, not colors, for non-bit-exact GPU codecs.

    Same endpoint bits and indices imply the same palette lookup even with GPU
    interpolation tolerances. Check both components of BC5 and BC3's alpha too.
    """
    codec, stride = dds.codec, dds.unit_bytes
    operations = []
    for offset in ((0, 8) if codec in (_BC3, _BC5) else (0,)):
        scalar = codec in (_BC4, _BC5) or (codec == _BC3 and offset == 0)
        n = len(data) // stride
        if scalar:
            endpoints = np.ndarray((n,), '<u2', buffer=data, offset=offset, strides=(stride,))
            indices = _indices(data, stride, offset, '<u8', _SHIFT3 + 16, 7)
        else:
            endpoints = np.ndarray((n,), '<u4', buffer=data, offset=offset, strides=(stride,))
            indices = _indices(data, stride, offset + 4, '<u4', _SHIFT2, 3)
        operations.append((endpoints.astype(np.uint64)[:, None] << 3) | indices.astype(np.uint64))
    return _block_rows(np.stack(operations, axis=-1), width)


def _bc_can_compact(stream: BinaryIO, dds: _DDS, reduce_width: bool, reduce_height: bool) -> bool:
    # BC7 is bit-exact (D3D11.3 §19.5.14) and decoded equality suffices. For
    # the older BC formats, require equivalent encoded palette operations.
    if dds.codec in (_RGBA, _BC7):
        return True
    first = dds.mips[0]
    first_data = dds.read_row(stream, first, 0)
    first_rows = _bc_operations(first_data, dds, first.width)
    reference = first_rows[0, 0] if reduce_width else first_rows[0]
    for mip in dds.mips:
        for y in range(0, mip.height, 4):
            data = dds.read_row(stream, mip, y // 4)
            rows = (first_rows if data == first_data else _bc_operations(data, dds, mip.width))[:mip.height - y, :mip.width]
            if reduce_height and not np.all(rows == reference):
                return False
            if reduce_width and not reduce_height and not np.all(rows == rows[:, :1]):
                return False
    return True


def _result(width: int, height: int, reason: str, flags: _Symmetry | None = None,
            target: tuple[int, int] | None = None, saved: int = 0) -> dict:
    return {
        'mirrorX': flags.mirror_x if flags else False,
        'mirrorY': flags.mirror_y if flags else False,
        'constant': flags.constant if flags else False,
        'repeatedRows': flags.rows if flags else False,
        'repeatedColumns': flags.columns if flags else False,
        'width': width,
        'height': height,
        'targetWidth': target[0] if target else width,
        'targetHeight': target[1] if target else height,
        'savedBytes': saved,
        'reason': reason,
    }


def _inspect(stream: BinaryIO, dds: _DDS, size: int, mirror: bool, preserve_longest: bool) -> dict:
    first = dds.mips[0]
    w, h = first.width, first.height
    flags = _symmetry(stream, dds, mirror)
    if not (flags.rows or flags.columns):
        reason = 'mirror-only-no-fold' if flags.mirror_x or flags.mirror_y else 'not-reducible'
        return _result(w, h, reason, flags)
    out_w, out_h = dds.unit if flags.columns else w, dds.unit if flags.rows else h
    if not dds.eff_supported or min(w, h) < dds.unit:
        return _result(w, h, 'unsupported-runtime-format', flags)
    multi_mip = len(dds.mips) > 1
    if multi_mip and not flags.constant:
        return _result(w, h, 'mip-sampling', flags)
    if preserve_longest:
        # EiemDdsTexture::LimitSize walks down to the last native-compatible
        # mip before falling back to the game source. For an all-constant
        # chain the pixels are invariant; preserve that *fallback threshold*,
        # not necessarily the original resolution. A single mip stays as long.
        last = next(mip for mip in reversed(dds.mips) if min(mip.width, mip.height) >= dds.unit)
        if max(out_w, out_h) < max(last.width, last.height):
            if w >= h:
                out_w = last.width
            else:
                out_h = last.height
        if not multi_mip and (out_w, out_h) == (w, h):
            return _result(w, h, 'size-cap', flags)
    payload_size = dds.row_bytes(out_w) * ((out_h + dds.unit - 1) // dds.unit)
    saved = size - len(dds.header) - payload_size
    if saved <= 0:
        return _result(w, h, 'already-minimal', flags)
    if not _bc_can_compact(stream, dds, multi_mip or out_w < w, multi_mip or out_h < h):
        return _result(w, h, 'bc-sampling', flags)
    reason = 'constant' if flags.constant else 'repeated-rows' if flags.rows else 'repeated-columns'
    return _result(w, h, reason, flags, (out_w, out_h), saved)


def inspect_dds(path: Path, *, mirror: bool = True, preserve_longest: bool = False) -> dict:
    """Return JSON-compatible decoded flags and a conservative compaction plan.

    Reflections use discrete texel centers, with X comparing left/right and Y
    top/bottom. Fields apply to every stored mip; constant also requires the
    same color across mip levels. With ``mirror=False`` only the two reflection
    checks are skipped (both mirror fields report False). ``preserve_longest``
    preserves the longest side of the last native-compatible mip so EFF's
    size-cap fallback to the original source is unchanged.
    """
    try:
        with path.open('rb') as stream:
            size = os.fstat(stream.fileno()).st_size
            result = _inspect(stream, _parse(stream, size), size, mirror, preserve_longest)
            if preserve_longest:
                result['preserveLongest'] = True
            return result
    except _InvalidDDS as exc:
        return _result(0, 0, str(exc))
    except OSError:
        return _result(0, 0, 'unreadable')


def _new_header(dds: _DDS, w: int, h: int) -> bytearray:
    hdr = bytearray(dds.header)
    flags, = struct.unpack_from('<I', hdr, 8)
    caps, = struct.unpack_from('<I', hdr, 108)
    # Retain format, color space and alpha mode. Output always has one mip.
    row_bytes = dds.row_bytes(w)
    flags &= ~(0x20000 | 0x80000 | 8)  # mip count, linear size, pitch
    flags |= 8 if dds.codec == _RGBA else 0x80000
    pitch_or_size = row_bytes if dds.codec == _RGBA else row_bytes * ((h + 3) // 4)
    struct.pack_into('<6I', hdr, 8, flags, h, w, pitch_or_size, 0, 1)
    struct.pack_into('<I', hdr, 108, caps & ~0x400008)  # mipmap and complex
    return hdr


def compact_dds(path: Path, info: dict) -> int:
    """Recheck and atomically apply an inspected plan to a staged regular DDS.

    Only the file at *path* is replaced; no UVs, material settings or other
    assets are touched. The caller owns exclusive use of the staged path and
    must satisfy the module's sampling contract. Unsafe, stale or failed plans
    return zero and leave the original unmodified.
    """
    if not info.get('savedBytes'):
        return 0
    temp = None
    try:
        initial_stat = path.lstat()
        if not stat.S_ISREG(initial_stat.st_mode):
            return 0
        with path.open('rb') as stream:
            src_stat = os.fstat(stream.fileno())
            if not os.path.samestat(initial_stat, src_stat):
                return 0
            dds = _parse(stream, src_stat.st_size)
            first = dds.mips[0]
            if (info.get('width'), info.get('height')) != (first.width, first.height):
                return 0
            preserve_longest = info.get('preserveLongest', False)
            fresh = _inspect(stream, dds, src_stat.st_size, False, preserve_longest)
            keys = ('targetWidth', 'targetHeight', 'savedBytes')
            if not fresh['savedBytes'] or any(fresh[key] != info.get(key) for key in keys):
                return 0
            w, h = fresh['targetWidth'], fresh['targetHeight']
            with tempfile.NamedTemporaryFile(mode='wb', dir=path.parent, delete=False) as out:
                temp = Path(out.name)
                out.write(_new_header(dds, w, h))
                # Copy only the required texels/blocks from the top-left of mip 0.
                for y in range((h + dds.unit - 1) // dds.unit):
                    row = dds.read_row(stream, dds.mips[0], y)
                    out.write(memoryview(row)[:dds.row_bytes(w)])
                out.flush()
                os.fsync(out.fileno())
            temp.chmod(stat.S_IMODE(src_stat.st_mode))
        live_stat = path.lstat()
        # Windows fstat and lstat can report different meanings for ctime.
        if (not os.path.samestat(src_stat, live_stat)
                or src_stat.st_mtime_ns != live_stat.st_mtime_ns
                or initial_stat.st_ctime_ns != live_stat.st_ctime_ns
                or src_stat.st_size != live_stat.st_size):
            return 0
        os.replace(temp, path)
        temp = None
        return fresh['savedBytes']
    except (OSError, _InvalidDDS):
        return 0
    finally:
        if temp is not None:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                # A cleanup error must not mask failure of the atomic write.
                pass
