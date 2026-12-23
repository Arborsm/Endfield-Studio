"""Pure-Python EFF ``EFF_ANIMATION_SAMPLES/1`` (.effanim) binary codec and curve builders.

Byte-for-byte compatible with upstream EFF C++ ``EncodeAnimationSamplesV1``
(u64-length-prefixed UTF-8 header ``"EFF_ANIMATION_SAMPLES/1"``, u64 scalar
channel count, each channel u64 sample count + float64 samples, u64 bone
channel count, each channel u64 sample count + 10x float64 transforms).
"""
from __future__ import annotations

import math
import struct
from typing import Sequence

MAGIC = 'EFF_ANIMATION_SAMPLES/1'


def _pack_u64(val: int) -> bytes:
    return struct.pack('<Q', val)


def _pack_str(text: str) -> bytes:
    raw = text.encode('utf-8')
    return _pack_u64(len(raw)) + raw


def encode_animation_samples_v1(
    scalars: Sequence[Sequence[float]],
    bones: Sequence[Sequence[Sequence[float]]] | None = None,
) -> bytes:
    """Encode scalar and optional 10-float bone tracks to ``.effanim`` bytes."""
    chunks: list[bytes] = [_pack_str(MAGIC), _pack_u64(len(scalars))]
    for ch in scalars:
        chunks.append(_pack_u64(len(ch)))
        if ch:
            chunks.append(struct.pack(f'<{len(ch)}d', *(float(v) for v in ch)))
    bone_list = list(bones or [])
    chunks.append(_pack_u64(len(bone_list)))
    for ch in bone_list:
        chunks.append(_pack_u64(len(ch)))
        for frame in ch:
            if len(frame) != 10:
                raise ValueError(f'bone frame must have 10 floats, got {len(frame)}')
            chunks.append(struct.pack('<10d', *(float(v) for v in frame)))
    return b''.join(chunks)


def decode_animation_samples_v1(data: bytes) -> dict:
    """Decode ``.effanim`` bytes back into ``{'scalars': [...], 'bones': [...]}``."""
    pos = 0
    total = len(data)

    def read_u64() -> int:
        nonlocal pos
        if pos + 8 > total:
            raise ValueError('truncated effanim u64')
        val, = struct.unpack_from('<Q', data, pos)
        pos += 8
        return val

    magic_len = read_u64()
    if pos + magic_len > total:
        raise ValueError('truncated effanim header')
    magic = data[pos:pos + magic_len].decode('utf-8', 'strict')
    pos += magic_len
    if magic != MAGIC:
        raise ValueError(f'unexpected effanim magic: {magic!r}')

    scalar_count = read_u64()
    scalars: list[list[float]] = []
    for _ in range(scalar_count):
        n = read_u64()
        byte_len = n * 8
        if pos + byte_len > total:
            raise ValueError('truncated effanim scalar channel')
        scalars.append(list(struct.unpack_from(f'<{n}d', data, pos)))
        pos += byte_len

    bone_count = read_u64()
    bones: list[list[tuple[float, ...]]] = []
    for _ in range(bone_count):
        n = read_u64()
        frames: list[tuple[float, ...]] = []
        for _ in range(n):
            if pos + 80 > total:
                raise ValueError('truncated effanim bone frame')
            frames.append(struct.unpack_from('<10d', data, pos))
            pos += 80
        bones.append(frames)

    return {'magic': magic, 'scalars': scalars, 'bones': bones}


def build_ramp_curve(sample_count: int, *, loop_end: float = 1.0) -> list[float]:
    """Build a linear 0 -> ``loop_end`` ramp for flipbook / phase-driven animations."""
    n = max(2, int(sample_count))
    return [round((i / n) * loop_end, 6) for i in range(n)]


def build_pulse_curve(
    sample_count: int,
    *,
    min_val: float = 0.2,
    max_val: float = 2.0,
) -> list[float]:
    """Build a smooth cyclic cosine breathing curve."""
    n = max(4, int(sample_count))
    out: list[float] = []
    for i in range(n):
        phase = (i / n) * 2.0 * math.pi
        w = 0.5 - 0.5 * math.cos(phase)
        out.append(round(min_val + (max_val - min_val) * w, 6))
    return out


def sample_gradient_stops(
    stops: Sequence[dict],
    t: float,
) -> tuple[float, float, float]:
    """Sample cyclic RGB (0..1) from ``[{'pos': 0..1, 'color': '#rrggbb' | [r,g,b]}]``."""
    parsed: list[tuple[float, tuple[float, float, float]]] = []
    for stop in stops:
        if not isinstance(stop, dict):
            continue
        pos = max(0.0, min(1.0, float(stop.get('pos', 0.0))))
        raw_c = stop.get('color')
        rgb = _parse_rgb(raw_c)
        parsed.append((pos, rgb))
    if not parsed:
        return (1.0, 1.0, 1.0)
    parsed.sort(key=lambda item: item[0])
    if len(parsed) == 1:
        return parsed[0][1]
    u = t % 1.0
    # Wrap-around cyclic interpolation so loop seam is seamless.
    if u <= parsed[0][0]:
        p0, c0 = parsed[-1]
        p1, c1 = parsed[0]
        span = (1.0 - p0) + p1
        f = ((u + 1.0 - p0) / span) if span > 1e-6 else 0.0
    elif u >= parsed[-1][0]:
        p0, c0 = parsed[-1]
        p1, c1 = parsed[0]
        span = (1.0 - p0) + p1
        f = ((u - p0) / span) if span > 1e-6 else 0.0
    else:
        p0, c0 = parsed[0]
        p1, c1 = parsed[-1]
        for idx in range(len(parsed) - 1):
            if parsed[idx][0] <= u <= parsed[idx + 1][0]:
                p0, c0 = parsed[idx]
                p1, c1 = parsed[idx + 1]
                break
        span = p1 - p0
        f = ((u - p0) / span) if span > 1e-6 else 0.0
    return (
        c0[0] + (c1[0] - c0[0]) * f,
        c0[1] + (c1[1] - c0[1]) * f,
        c0[2] + (c1[2] - c0[2]) * f,
    )


def build_gradient_rgb_curves(
    stops: Sequence[dict],
    sample_count: int,
    *,
    brightness_min: float = 1.0,
    brightness_max: float = 1.0,
) -> tuple[list[float], list[float], list[float], list[float]]:
    """Build smooth cyclic ``(r, g, b, brightness)`` scalar tracks."""
    n = max(4, int(sample_count))
    rs: list[float] = []
    gs: list[float] = []
    bs: list[float] = []
    brs: list[float] = []
    for i in range(n):
        t = i / n
        r, g, b = sample_gradient_stops(stops, t)
        w = 0.5 - 0.5 * math.cos(t * 2.0 * math.pi)
        br = brightness_min + (brightness_max - brightness_min) * w
        rs.append(round(r, 6))
        gs.append(round(g, 6))
        bs.append(round(b, 6))
        brs.append(round(br, 6))
    return rs, gs, bs, brs


def _parse_rgb(raw) -> tuple[float, float, float]:
    if isinstance(raw, (list, tuple)) and len(raw) >= 3:
        vals = [float(raw[i]) for i in range(3)]
        if max(vals) > 1.0:
            vals = [v / 255.0 for v in vals]
        return (
            max(0.0, min(1.0, vals[0])),
            max(0.0, min(1.0, vals[1])),
            max(0.0, min(1.0, vals[2])),
        )
    if isinstance(raw, str):
        s = raw.strip().lstrip('#')
        if len(s) == 6:
            try:
                return (
                    int(s[0:2], 16) / 255.0,
                    int(s[2:4], 16) / 255.0,
                    int(s[4:6], 16) / 255.0,
                )
            except ValueError:
                pass
    return (1.0, 1.0, 1.0)
