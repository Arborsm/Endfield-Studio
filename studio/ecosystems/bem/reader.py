"""Pure-Python BEM 1.0–1.6 binary and ZIP container reader.

Spec reference: ``work/research/better-endfield/docs/custom_model/BEM_FORMAT_SPEC.md`` §2 & §14.
- Binary container: 40-byte little-endian header (magic ``BEM\\0PKG\\0``), UTF-8 JSON
  manifest, 32-byte/entry payload table, contiguous raw or Zstd payloads.
- ZIP container variant: root ``manifest.json`` + ``payloads/NNNN.bin``.
- Bundle ZIP: archive containing one or more ``.bem`` files.
"""
from __future__ import annotations

import json
import struct
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

BEM_MAGIC = b'BEM\x00PKG\x00'
HEADER_STRUCT = struct.Struct('<8sHHIQQII')  # 40 bytes
PAYLOAD_ENTRY_STRUCT = struct.Struct('<IIQQQ')  # 32 bytes
FORMAT_VERSIONS = {0: '1.0', 1: '1.1', 2: '1.2', 3: '1.3', 4: '1.4', 5: '1.5', 6: '1.6'}


class BemFormatError(ValueError):
    """Raised when a file is not a valid BEM package or container."""


@dataclass(frozen=True)
class PayloadEntry:
    codec: int
    offset: int
    stored_size: int
    decoded_size: int


@dataclass(frozen=True)
class BemHeader:
    major: int
    minor: int
    file_size: int
    manifest_size: int
    payload_count: int
    flags: int

    @property
    def version(self) -> str:
        return FORMAT_VERSIONS.get(self.minor, f'{self.major}.{self.minor}')


def _decompress_zstd(raw: bytes, expected_size: int, dctx: Any = None) -> bytes:
    if dctx is None:
        try:
            import zstandard
        except ImportError as exc:
            raise BemFormatError('zstandard package is required to decode compressed BEM payloads') from exc
        dctx = zstandard.ZstdDecompressor()
    data = dctx.decompress(raw, max_output_size=max(expected_size, 1))
    if expected_size and len(data) != expected_size:
        raise BemFormatError(f'Zstd payload size mismatch: got {len(data)}, expected {expected_size}')
    return data


def is_bem_binary(path: Path) -> bool:
    try:
        with Path(path).open('rb') as fh:
            return fh.read(8) == BEM_MAGIC
    except OSError:
        return False


def _zip_package_prefix(zf: zipfile.ZipFile) -> str | None:
    """Return wrapper prefix if ``zf`` is a BEM-ZIP package (``manifest.json`` + ``payloads/``)."""
    names = [PurePosixPath(n.replace('\\', '/')) for n in zf.namelist() if not n.endswith('/')]
    manifests = [p for p in names if p.name == 'manifest.json' and len(p.parts) <= 2]
    if len(manifests) != 1:
        return None
    prefix = '' if len(manifests[0].parts) == 1 else manifests[0].parts[0] + '/'
    has_payloads = any(str(p).startswith(prefix + 'payloads/') for p in names)
    return prefix if has_payloads else None


def classify_bem_file(path: Path) -> str | None:
    """Return ``'bem'``, ``'bem_zip'``, ``'bem_bundle'``, or ``None``."""
    p = Path(path)
    if not p.is_file():
        return None
    if is_bem_binary(p):
        return 'bem'
    if p.suffix.lower() == '.zip':
        try:
            with zipfile.ZipFile(p, 'r') as zf:
                if _zip_package_prefix(zf) is not None:
                    return 'bem_zip'
                bem_members = [n for n in zf.namelist() if n.lower().endswith('.bem') and not n.endswith('/')]
                if bem_members:
                    return 'bem_bundle'
        except (zipfile.BadZipFile, OSError):
            return None
    return None


def _parse_binary_header_and_table(fh) -> tuple[BemHeader, dict[str, Any], list[PayloadEntry]]:
    raw_hdr = fh.read(HEADER_STRUCT.size)
    if len(raw_hdr) != HEADER_STRUCT.size:
        raise BemFormatError('truncated BEM header')
    magic, major, minor, hdr_size, file_size, manifest_size, payload_count, flags = HEADER_STRUCT.unpack(raw_hdr)
    if magic != BEM_MAGIC:
        raise BemFormatError('invalid BEM magic')
    if major != 1 or hdr_size != HEADER_STRUCT.size:
        raise BemFormatError(f'unsupported BEM header major={major} size={hdr_size}')
    if manifest_size < 2 or manifest_size > 8 * 1024 * 1024:
        raise BemFormatError(f'invalid BEM manifest size: {manifest_size}')
    manifest_raw = fh.read(manifest_size)
    if len(manifest_raw) != manifest_size:
        raise BemFormatError('truncated BEM manifest')
    try:
        manifest = json.loads(manifest_raw.decode('utf-8'))
    except (UnicodeDecodeError, ValueError) as exc:
        raise BemFormatError(f'invalid BEM manifest JSON: {exc}') from exc
    if not isinstance(manifest, dict):
        raise BemFormatError('BEM manifest must be a JSON object')

    table_bytes = fh.read(payload_count * PAYLOAD_ENTRY_STRUCT.size)
    if len(table_bytes) != payload_count * PAYLOAD_ENTRY_STRUCT.size:
        raise BemFormatError('truncated BEM payload table')
    entries: list[PayloadEntry] = []
    for i in range(payload_count):
        codec, _res, offset, stored_size, decoded_size = PAYLOAD_ENTRY_STRUCT.unpack_from(
            table_bytes, i * PAYLOAD_ENTRY_STRUCT.size,
        )
        entries.append(PayloadEntry(codec=codec, offset=offset, stored_size=stored_size, decoded_size=decoded_size))
    header = BemHeader(
        major=major,
        minor=minor,
        file_size=file_size,
        manifest_size=manifest_size,
        payload_count=payload_count,
        flags=flags,
    )
    return header, manifest, entries


def read_bem_manifest(path: Path) -> tuple[str, dict[str, Any], list[PayloadEntry]]:
    """Read version string, manifest dict, and payload table (empty for BEM-ZIP)."""
    p = Path(path)
    with p.open('rb') as fh:
        magic = fh.read(8)
        if magic == BEM_MAGIC:
            fh.seek(0)
            hdr, manifest, entries = _parse_binary_header_and_table(fh)
            return hdr.version, manifest, entries
    if p.suffix.lower() == '.zip':
        with zipfile.ZipFile(p, 'r') as zf:
            prefix = _zip_package_prefix(zf)
            if prefix is None:
                raise BemFormatError(f'ZIP is not a BEM-ZIP package: {p.name}')
            manifest = json.loads(zf.read(prefix + 'manifest.json').decode('utf-8'))
            ver = str(manifest.get('format_version') or ('1.1' if 'option_groups' in manifest else '1.0'))
            return ver, manifest, []
    raise BemFormatError(f'not a BEM package: {p}')


def read_bem_payload(path: Path, payload_id: int) -> bytes:
    """Decode and return a single payload by ID from a ``.bem`` or BEM-ZIP file."""
    p = Path(path)
    with p.open('rb') as fh:
        magic = fh.read(8)
        if magic == BEM_MAGIC:
            fh.seek(0)
            _hdr, _manifest, entries = _parse_binary_header_and_table(fh)
            if payload_id < 0 or payload_id >= len(entries):
                raise BemFormatError(f'payload_id out of range: {payload_id}')
            ent = entries[payload_id]
            fh.seek(ent.offset)
            raw = fh.read(ent.stored_size)
            if len(raw) != ent.stored_size:
                raise BemFormatError(f'truncated payload {payload_id}')
            if ent.codec == 0:
                return raw
            if ent.codec == 1:
                return _decompress_zstd(raw, ent.decoded_size)
            raise BemFormatError(f'unsupported BEM payload codec: {ent.codec}')
    if p.suffix.lower() == '.zip':
        with zipfile.ZipFile(p, 'r') as zf:
            prefix = _zip_package_prefix(zf)
            if prefix is None:
                raise BemFormatError(f'not a BEM-ZIP package: {p.name}')
            member = f'{prefix}payloads/{payload_id:04d}.bin'
            return zf.read(member)
    raise BemFormatError(f'not a BEM package: {p}')


def read_bem_payloads(path: Path, payload_ids: set[int] | list[int] | None = None) -> dict[int, bytes]:
    """Read multiple payloads in one file open for viewer/audit efficiency."""
    p = Path(path)
    out: dict[int, bytes] = {}
    with p.open('rb') as fh:
        magic = fh.read(8)
        if magic == BEM_MAGIC:
            fh.seek(0)
            _hdr, _manifest, entries = _parse_binary_header_and_table(fh)
            want = sorted(payload_ids) if payload_ids is not None else list(range(len(entries)))
            dctx: Any = None
            for pid in want:
                if pid < 0 or pid >= len(entries):
                    raise BemFormatError(f'payload_id out of range: {pid}')
                ent = entries[pid]
                fh.seek(ent.offset)
                raw = fh.read(ent.stored_size)
                if len(raw) != ent.stored_size:
                    raise BemFormatError(f'truncated payload {pid}')
                if ent.codec == 0:
                    out[pid] = raw
                elif ent.codec == 1:
                    if dctx is None:
                        try:
                            import zstandard
                        except ImportError as exc:
                            raise BemFormatError('zstandard package is required to decode compressed BEM payloads') from exc
                        dctx = zstandard.ZstdDecompressor()
                    out[pid] = _decompress_zstd(raw, ent.decoded_size, dctx=dctx)
                else:
                    raise BemFormatError(f'unsupported BEM payload codec: {ent.codec}')
            return out
    if p.suffix.lower() == '.zip':
        with zipfile.ZipFile(p, 'r') as zf:
            prefix = _zip_package_prefix(zf)
            if prefix is None:
                raise BemFormatError(f'not a BEM-ZIP package: {p.name}')
            if payload_ids is None:
                for name in zf.namelist():
                    if name.startswith(prefix + 'payloads/') and name.endswith('.bin'):
                        stem = PurePosixPath(name).stem
                        if stem.isdigit():
                            out[int(stem)] = zf.read(name)
            else:
                for pid in payload_ids:
                    out[pid] = zf.read(f'{prefix}payloads/{pid:04d}.bin')
        return out
    raise BemFormatError(f'not a BEM package: {p}')


def extract_target_character_id(manifest: dict[str, Any]) -> str:
    """Extract canonical ``character_id`` across BEM 1.0–1.3 and 1.4+ multi-resource targets."""
    target = manifest.get('target') or {}
    if target.get('character_id'):
        return str(target['character_id'])
    if target.get('kind', 'character') == 'character' and target.get('id'):
        return str(target['id'])
    return str(target.get('id') or '')


def _read_zip_root_preview_and_ui(path: Path) -> tuple[bytes | None, bool]:
    """Read BEM-ZIP root ``preview.png`` (<= 8 MiB) and detect ``ui/index.html``."""
    preview_bytes: bytes | None = None
    has_web_ui = False
    try:
        with zipfile.ZipFile(path, 'r') as zf:
            prefix = _zip_package_prefix(zf)
            if prefix is None:
                return None, False
            want_preview = (prefix + 'preview.png').lower()
            want_ui = (prefix + 'ui/index.html').lower()
            for info in zf.infolist():
                if info.is_dir():
                    continue
                norm = info.filename.replace('\\', '/').lower()
                if norm == want_preview and preview_bytes is None:
                    if 0 < info.file_size <= 8 * 1024 * 1024:
                        raw = zf.read(info)
                        if raw.startswith(b'\x89PNG\r\n\x1a\n'):
                            preview_bytes = raw
                elif norm == want_ui and info.file_size > 0:
                    has_web_ui = True
    except (OSError, zipfile.BadZipFile, KeyError):
        return None, False
    return preview_bytes, has_web_ui


def read_bem_summary(path: Path, *, include_preview_bytes: bool = False) -> dict[str, Any]:
    """Fast metadata summary of a ``.bem`` or BEM-ZIP package."""
    p = Path(path).resolve()
    version, manifest, entries = read_bem_manifest(p)
    char_id = extract_target_character_id(manifest)
    appearances = manifest.get('appearances') or []
    option_groups = manifest.get('option_groups') or []
    parameters = manifest.get('parameters') or []
    drivers = manifest.get('drivers') or []

    is_bin = is_bem_binary(p)
    top_preview_pid = manifest.get('preview')
    has_top_preview = isinstance(top_preview_pid, int) and not isinstance(top_preview_pid, bool) and top_preview_pid >= 0
    has_web_ui = (
        isinstance(manifest.get('ui'), int)
        and not isinstance(manifest.get('ui'), bool)
        and int(manifest['ui']) >= 0
    )

    preview_bytes: bytes | None = None
    has_zip_preview = False
    if not is_bin and p.suffix.lower() == '.zip':
        zip_prev, zip_ui = _read_zip_root_preview_and_ui(p)
        has_web_ui = has_web_ui or zip_ui
        has_zip_preview = zip_prev is not None
        if include_preview_bytes and zip_prev is not None:
            preview_bytes = zip_prev

    if include_preview_bytes and preview_bytes is None:
        preview_pid: int | None = int(top_preview_pid) if has_top_preview else None
        if preview_pid is None:
            # Backward-compatible fallback for historical pre-v4.4 packages.
            for app in appearances:
                if isinstance(app, dict):
                    raw_pid = app.get('preview')
                    if isinstance(raw_pid, int) and not isinstance(raw_pid, bool) and raw_pid >= 0:
                        preview_pid = int(raw_pid)
                        break
        if preview_pid is not None:
            try:
                raw = read_bem_payload(p, preview_pid)
                if len(raw) <= 8 * 1024 * 1024 and raw.startswith(b'\x89PNG\r\n\x1a\n'):
                    preview_bytes = raw
            except (BemFormatError, OSError, KeyError, zipfile.BadZipFile):
                preview_bytes = None

    try:
        size_bytes = p.stat().st_size
    except OSError:
        size_bytes = 0

    return {
        'path': str(p),
        'package_id': str(manifest.get('package_id') or p.stem),
        'name': str(manifest.get('name') or p.stem),
        'author': str(manifest.get('author') or ''),
        'version': str(manifest.get('version') or ''),
        'format_version': version,
        'character_id': char_id,
        'capabilities': list(manifest.get('required_capabilities') or []),
        'mesh_count': len(manifest.get('meshes') or []),
        'texture_count': len(manifest.get('textures') or []),
        'payload_count': len(entries),
        'has_preview': has_top_preview or has_zip_preview or (preview_bytes is not None),
        'has_web_ui': has_web_ui,
        'default_appearance_id': str(manifest.get('default_appearance_id') or ''),
        'appearances': [
            {'id': str(a.get('id') or ''), 'name': str(a.get('name') or a.get('id') or '')}
            for a in appearances
            if isinstance(a, dict)
        ],
        'option_groups': [
            {
                'id': str(g.get('id') or ''),
                'name': str(g.get('name') or g.get('id') or ''),
                'default': str(g.get('default') or ''),
                'choices': [
                    {'id': str(c.get('id') or ''), 'name': str(c.get('name') or c.get('id') or '')}
                    for c in (g.get('choices') or [])
                    if isinstance(c, dict)
                ],
            }
            for g in option_groups
            if isinstance(g, dict)
        ],
        'parameter_count': len(parameters),
        'driver_count': len(drivers),
        'drivers': [
            {
                'id': str(d.get('id') or ''),
                'name': str(d.get('name') or d.get('id') or ''),
                'default_hotkey': str(d.get('hotkey') or d.get('default_hotkey') or ''),
            }
            for d in drivers
            if isinstance(d, dict) and d.get('id')
        ],
        'size_mb': round(size_bytes / (1024 * 1024), 2),
        'preview_bytes': preview_bytes,
    }
