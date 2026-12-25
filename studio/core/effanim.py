"""Pure-Python EFF ``EFF_ANIMATION_SAMPLES/1`` (.effanim) binary codec.

Byte-for-byte compatible with upstream EFF C++ ``EncodeAnimationSamplesV1``
(u64-length-prefixed UTF-8 header ``"EFF_ANIMATION_SAMPLES/1"``, u64 scalar
channel count, each channel u64 sample count + float64 samples, u64 bone
channel count, each channel u64 sample count + 10x float64 transforms).
"""
from __future__ import annotations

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
