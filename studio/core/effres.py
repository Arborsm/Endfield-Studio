"""Format-3 ``.effres`` envelope/metadata reading for the viewer backend.

This is an independent implementation of the documented envelope layout:
72-byte header, SHA256 raw-digest of the metadata, u64-le/string metadata
encoding. It never imports the upstream Blender addon — the backend must stay
lightweight and the full EFFMESH decode is the frontend's job (it Range-reads
the author snapshot through studiofs).
"""
from __future__ import annotations

import hashlib
import os
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO

HEADER_STRUCT = struct.Struct('<16sIIQQ32s')
HEADER_SIZE = HEADER_STRUCT.size  # 72

MAGIC_ENVELOPE = b'EFF_AUTHOR_FILE3'
KIND_MESH = 1
KIND_MATERIAL = 2

KIND_NAMES = {1: 'mesh', 2: 'material', 4: 'physics', 7: 'effect'}


@dataclass
class MeshResourceMeta:
    part: str
    vertex_count: int
    index_count: int
    bone_paths: list[str]
    shape_names: list[str]
    native_bytes: int
    author_bytes: int
    author_hash: str
    author_offset: int  # absolute file offset of the EFFMESH snapshot
    material: str


@dataclass
class MaterialResourceMeta:
    payload_offset: int
    payload_bytes: int
    effmat_text: str = ''


@dataclass
class Envelope:
    kind: int
    metadata_bytes: int
    payload_bytes: int
    mesh: MeshResourceMeta | None = None
    material: MaterialResourceMeta | None = None
    extra: dict = field(default_factory=dict)


class EffresError(ValueError):
    pass


class _MetadataReader:
    """u64-le integers and u64-length-prefixed UTF-8 strings."""

    def __init__(self, data: bytes):
        self.data = data
        self.pos = 0

    def integer(self) -> int:
        if self.pos + 8 > len(self.data):
            raise EffresError('truncated author metadata')
        value, = struct.unpack_from('<Q', self.data, self.pos)
        self.pos += 8
        return value

    def string(self) -> str:
        size = self.integer()
        if size > len(self.data) - self.pos:
            raise EffresError('metadata string extent differs')
        value = self.data[self.pos:self.pos + size].decode('utf-8', 'strict')
        self.pos += size
        return value

    def strings(self) -> list[str]:
        count = self.integer()
        if count > (len(self.data) - self.pos) // 8:
            raise EffresError('metadata string count differs')
        return [self.string() for _ in range(count)]

    def skip(self, size: int) -> None:
        if size < 0 or size > len(self.data) - self.pos:
            raise EffresError('metadata extent differs')
        self.pos += size

    def end(self) -> None:
        if self.pos != len(self.data):
            raise EffresError('metadata has trailing bytes')


def _read_envelope_from_stream(
    stream: BinaryIO,
    header: bytes,
    file_size: int,
) -> tuple[int, int, int, bytes]:
    if len(header) != HEADER_SIZE:
        raise EffresError('resource header is truncated')
    magic, version, kind, metadata_bytes, payload_bytes, digest = HEADER_STRUCT.unpack(header)
    if magic != MAGIC_ENVELOPE or version != 3:
        raise EffresError('resource envelope differs')
    if HEADER_SIZE + metadata_bytes + payload_bytes != file_size:
        raise EffresError('resource extent differs')
    stream.seek(HEADER_SIZE)
    metadata = stream.read(metadata_bytes)
    if len(metadata) != metadata_bytes or hashlib.sha256(metadata).digest() != digest:
        raise EffresError('resource metadata checksum differs')
    return kind, metadata_bytes, payload_bytes, metadata


def _read_envelope(path: Path) -> tuple[int, int, int, bytes]:
    with path.open('rb') as stream:
        file_size = os.fstat(stream.fileno()).st_size
        header = stream.read(HEADER_SIZE)
        return _read_envelope_from_stream(stream, header, file_size)


def read_mesh_resource_meta(path: Path) -> MeshResourceMeta:
    """Parse envelope+metadata of a kind=1 mesh resource (or raw EFFMESH) without touching payload."""
    path = Path(path)
    with path.open('rb') as stream:
        file_size = os.fstat(stream.fileno()).st_size
        head = stream.read(HEADER_SIZE)
        if head.startswith(b'EFFMESH\x00'):
            return MeshResourceMeta(
                part=path.stem,
                vertex_count=0,
                index_count=0,
                bone_paths=[],
                shape_names=[],
                native_bytes=0,
                author_bytes=file_size,
                author_hash='',
                author_offset=0,
                material='',
            )
        kind, metadata_bytes, payload_bytes, metadata = _read_envelope_from_stream(
            stream, head, file_size
        )
    if kind != KIND_MESH:
        raise EffresError(f'not a mesh resource (kind={kind})')
    reader = _MetadataReader(metadata)
    if (reader.string(), reader.integer()) != ('EFF_AUTHOR_RESOURCE_METADATA/3', 1):
        raise EffresError('mesh metadata structure differs')
    part, _file, _logical_path, _marker, _native_hash, material = (reader.string() for _ in range(6))
    vertex_count, index_count = reader.integer(), reader.integer()
    bone_paths = reader.strings()
    shape_names = reader.strings()
    count = reader.integer()
    if count > (len(metadata) - reader.pos) // 8:
        raise EffresError('mesh binding hash count differs')
    reader.skip(count * 8)
    count = reader.integer()
    if count > (len(metadata) - reader.pos) // 48:
        raise EffresError('mesh bone bounds count differs')
    reader.skip(count * 48)
    reader.strings()  # selected native fields
    native_bytes, author_bytes, author_hash = reader.integer(), reader.integer(), reader.string()
    reader.end()
    if (not part or native_bytes <= 0 or author_bytes <= 0
            or native_bytes + author_bytes != payload_bytes or len(author_hash) != 64):
        raise EffresError('mesh native/editable payload ranges differ')
    return MeshResourceMeta(
        part=part,
        vertex_count=vertex_count,
        index_count=index_count,
        bone_paths=bone_paths,
        shape_names=shape_names,
        native_bytes=native_bytes,
        author_bytes=author_bytes,
        author_hash=author_hash.upper(),
        author_offset=HEADER_SIZE + metadata_bytes + native_bytes,
        material=material,
    )


def read_material_resource(path: Path, *, include_payload: bool = True) -> MaterialResourceMeta:
    """Parse a kind=2 material resource (or plain-text EFFMAT); optionally inline the payload."""
    path = Path(path)
    with path.open('rb') as stream:
        file_size = os.fstat(stream.fileno()).st_size
        head = stream.read(HEADER_SIZE)
        if head.startswith(b'format=EFFMAT'):
            meta = MaterialResourceMeta(payload_offset=0, payload_bytes=file_size)
            if include_payload:
                rest = stream.read()
                raw = head + rest
                meta.effmat_text = raw.decode('utf-8-sig', 'replace')
            return meta
        kind, metadata_bytes, payload_bytes, _metadata = _read_envelope_from_stream(
            stream, head, file_size
        )
        if kind != KIND_MATERIAL:
            raise EffresError(f'not a material resource (kind={kind})')
        payload_offset = HEADER_SIZE + metadata_bytes
        meta = MaterialResourceMeta(payload_offset=payload_offset, payload_bytes=payload_bytes)
        if include_payload:
            stream.seek(payload_offset)
            raw = stream.read(payload_bytes)
            try:
                meta.effmat_text = raw.decode('utf-8-sig', 'strict')
            except UnicodeDecodeError as exc:
                raise EffresError('EFFMAT payload is not UTF-8') from exc
        return meta
