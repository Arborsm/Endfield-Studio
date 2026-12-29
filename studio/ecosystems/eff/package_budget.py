"""Offline byte budgets for on-disk EFF packages, not runtime VRAM estimates."""
from __future__ import annotations

import hashlib
import os
import re
import stat
import struct
from collections import OrderedDict, defaultdict
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

import numpy as np

from studio.core.effmesh_io import unwrap_effmesh_bytes
from studio.core.effres import read_mesh_resource_meta
from studio.pipeline.efmi.vanilla_base import _read_ini

_LOD_TOKEN = re.compile(r'(?<![a-z0-9])lod([0-9]+)(?![a-z0-9])', re.I)
_LOD_ASSET = re.compile(r'lod\.([1-9][0-9]*)\.asset')
_MESH_EXTS = {'.effres', '.effmesh', '.mesh'}
_TEXTURE_EXTS = {'.effres', '.dds', '.png', '.jpg', '.jpeg', '.tga'}
_TEXTURE_PREFIXES = {'cutout': 'cutout', 'ttl': 'ttl', 'glowmask': 'glow', 'layermix': 'layerMix'}
_SKIP_DIRS = {
    '.orig_textures_backup', '.studio-tex-backup', '.studio-workshop-backup',
    '.eff_cutout_cache', '.eff_glow_cache', '.studio-tex-audit',
}
_SKIP_FILES = {'.auto-lod-backup.ini', '.auto-lod.json', '.studio-tex-opt.json'}
_SPARSE_RECORD_BYTES = 40  # <I9f: vertex index and position/normal/tangent deltas
_SUBMESH = struct.Struct('<i5I')


class _SnapshotReader:
    """Read or skip ranges in the official add-on's EFFMESH snapshot schema."""

    def __init__(self, raw: bytes):
        self.data = memoryview(unwrap_effmesh_bytes(raw))
        self.pos = 12  # magic and version verified by unwrap_effmesh_bytes

    def take(self, size: int) -> memoryview:
        start = self.pos
        self.pos += size
        if self.pos > len(self.data):
            raise ValueError('truncated EFFMESH snapshot')
        return self.data[start:self.pos]

    def count(self) -> int:
        value, = struct.unpack('<i', self.take(4))
        if value < 0:
            raise ValueError('negative EFFMESH count')
        return value

    def records(self, stride: int) -> memoryview:
        return self.take(self.count() * stride)

    def skip_string(self) -> None:
        size = 0
        for shift in range(0, 35, 7):
            byte = self.take(1)[0]
            size |= (byte & 0x7f) << shift
            if not byte & 0x80:
                self.take(size)
                return
        raise ValueError('invalid EFFMESH string length')

    def skip_sources(self) -> None:
        for _ in range(self.count()):
            self.skip_string()  # source path
            self.skip_string()  # asset
            self.take(4)  # bone slot


@dataclass
class _SnapshotStats:
    vertices: int
    indices: int
    sparse_records: int
    shape_frames: int
    duplicate_vertices: int = 0
    duplicate_bytes: int = 0
    orphan_vertices: int = 0


_SNAPSHOT_CACHE_LIMIT = 512
_SNAPSHOT_CACHE: OrderedDict[tuple[bytes, int, bool], _SnapshotStats] = OrderedDict()


def _duplicate_base_vertices(vertices: int, streams: list[memoryview]) -> tuple[int, int]:
    """Count byte-exact same-mesh rows across every base stream, including skin."""
    streams = [stream for stream in streams if stream]
    if not vertices:
        if streams:
            raise ValueError('EFFMESH attributes have no vertices')
        return 0, 0
    if any(len(stream) % (4 * vertices) for stream in streams):
        raise ValueError('EFFMESH attribute length does not match vertex count')
    if vertices == 1:
        return 0, 0
    # Pack one byte-exact key per vertex; no floats are rounded or normalized.
    stride = sum(len(stream) // vertices for stream in streams)
    keys = np.empty((vertices, stride), dtype=np.uint8)
    offset = 0
    for stream in streams:
        rows = np.frombuffer(stream, dtype=np.uint8).reshape(vertices, -1)
        width = rows.shape[1]
        keys[:, offset:offset + width] = rows
        offset += width
    # Pre-bucket with a fast vectorized 64-bit hash so the exact byte-for-byte
    # V{stride} sort only runs on rows that share a hash. Collisions fall
    # through to the exact comparison, keeping counts 100% identical.
    if vertices >= 64 and stride >= 16:
        if stride % 8 == 0:
            words = keys.view(np.uint64)
            n_words = words.shape[1]
            c1 = np.uint64(0x9E3779B185EBCA87)
            c2 = np.uint64(0x9E3779B97F4A7C15)
            c3 = np.uint64(0xBF58476D1CE4E5B9)
            h = np.multiply(words[:, 0], c1)
            tmp = np.empty(vertices, dtype=np.uint64)
            for col in range(1, n_words):
                np.add(words[:, col], c2, out=tmp)
                np.bitwise_xor(h, tmp, out=h)
                np.multiply(h, c3, out=h)
                np.right_shift(h, 31, out=tmp)
                np.bitwise_xor(h, tmp, out=h)
        else:
            words = keys.view(np.uint32)
            n_words = words.shape[1]
            c1 = np.uint64(0x9E3779B185EBCA87)
            c2 = np.uint64(0x9E3779B97F4A7C15)
            c3 = np.uint64(0xBF58476D1CE4E5B9)
            h = words[:, 0].astype(np.uint64)
            np.multiply(h, c1, out=h)
            tmp = np.empty(vertices, dtype=np.uint64)
            for col in range(1, n_words):
                np.add(words[:, col], c2, out=tmp, casting='unsafe')
                np.bitwise_xor(h, tmp, out=h)
                np.multiply(h, c3, out=h)
                np.right_shift(h, 31, out=tmp)
                np.bitwise_xor(h, tmp, out=h)
        order = np.argsort(h, kind='quicksort')
        hs = h[order]
        eq = hs[1:] == hs[:-1]
        if not np.any(eq):
            return 0, 0
        cand_mask = np.zeros(vertices, dtype=bool)
        cand_mask[1:] |= eq
        cand_mask[:-1] |= eq
        cand_rows = np.ascontiguousarray(keys[order[cand_mask]]).view(f'V{stride}').ravel()
        cand_rows.sort()
        duplicates = int(np.count_nonzero(cand_rows[1:] == cand_rows[:-1]))
        return duplicates, duplicates * stride
    rows = keys.view(f'V{stride}').ravel()
    rows.sort()
    duplicates = int(np.count_nonzero(rows[1:] == rows[:-1]))
    return duplicates, duplicates * stride


def _orphan_vertices(vertices: int, indices: memoryview, submeshes: memoryview) -> int:
    ib = np.frombuffer(indices, dtype='<u4')
    used = np.zeros(vertices, dtype=np.bool_)
    if submeshes:
        ranges = ((start, count, base) for _, start, count, base, _, _
                  in _SUBMESH.iter_unpack(submeshes))
    else:
        ranges = iter(((0, ib.size, 0),))
    for start, count, base in ranges:
        stop = start + count
        if stop > ib.size:
            raise ValueError('EFFMESH submesh index range exceeds buffer')
        view = ib[start:stop]
        if count:
            if int(view.max()) + base >= vertices:
                raise ValueError('EFFMESH index exceeds vertex count')
            used[view + base if base else view] = True
    return vertices - int(np.count_nonzero(used))


def _snapshot_stats(raw: bytes, *, detailed: bool) -> _SnapshotStats:
    rd = _SnapshotReader(raw)
    for _ in range(3):  # coordinate, source, name
        rd.skip_string()
    vertices = rd.count()
    # Positions, normals, tangents, colors, and all eight UV channels.
    streams = [rd.records(4) for _ in range(12)]
    if len(streams[0]) != vertices * 12:
        raise ValueError('EFFMESH position length does not match vertex count')
    indices = rd.records(4)
    submeshes = rd.records(_SUBMESH.size)
    skin = rd.records(32)  # <4f4I: weights then bone indices
    if skin and len(skin) != vertices * 32:
        raise ValueError('EFFMESH skin length does not match vertex count')
    streams.append(skin)
    bindposes = rd.records(64)
    rd.records(4)  # bone hashes
    for _ in range(2):  # bone path and hierarchy-index palettes
        for _ in range(rd.count()):
            rd.skip_string()
    rd.skip_sources()
    slots = rd.count()
    if slots != len(bindposes) // 64:
        raise ValueError('EFFMESH candidate slots do not match bindposes')
    for _ in range(slots):
        rd.skip_sources()
    sparse_records = len(rd.records(_SPARSE_RECORD_BYTES)) // _SPARSE_RECORD_BYTES
    frames = rd.count()
    for _ in range(frames):
        rd.skip_string()
        first, count = struct.unpack('<II', rd.take(8))
        if first + count > sparse_records:
            raise ValueError('EFFMESH blend frame exceeds sparse records')
        rd.take(3)  # normal, tangent, additional-normal flags
    for _ in range(rd.count()):  # channels
        rd.skip_string()
        _, first, count = struct.unpack('<III', rd.take(12))
        if first + count > frames:
            raise ValueError('EFFMESH blend channel exceeds frames')
    if len(rd.records(4)) != frames * 4:  # weights
        raise ValueError('EFFMESH blend weights do not match frames')
    rd.records(12)  # additional normals, not part of the <I9f> records
    if rd.pos != len(rd.data):
        raise ValueError('unexpected EFFMESH trailing payload')
    stats = _SnapshotStats(vertices, len(indices) // 4, sparse_records, frames)
    if detailed:
        stats.orphan_vertices = _orphan_vertices(vertices, indices, submeshes)
        stats.duplicate_vertices, stats.duplicate_bytes = _duplicate_base_vertices(vertices, streams)
    return stats


def _inventory(root: Path, warnings: list[str]) -> dict[PurePosixPath, int]:
    files: dict[PurePosixPath, int] = {}

    def visit(folder: Path, parent: PurePosixPath) -> None:
        try:
            with os.scandir(folder) as scan:
                for entry in sorted(scan, key=lambda e: (e.name.casefold(), e.name)):
                    rel = parent / entry.name
                    try:
                        mode = entry.stat(follow_symlinks=False)
                        if getattr(mode, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                            continue
                        if stat.S_ISDIR(mode.st_mode) and entry.name not in _SKIP_DIRS:
                            visit(Path(entry.path), rel)
                        elif stat.S_ISREG(mode.st_mode) and entry.name not in _SKIP_FILES:
                            files[rel] = mode.st_size
                    except OSError as exc:
                        warnings.append(f'{rel}: {exc.strerror or exc}')
        except OSError as exc:
            warnings.append(f'{parent}: {exc.strerror or exc}')

    try:
        mode = root.lstat()
    except OSError as exc:
        warnings.append(f'package: {exc.strerror or exc}')
        return files
    if not stat.S_ISDIR(mode.st_mode) or (
        getattr(mode, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        warnings.append('package: not a regular directory')
    else:
        visit(root, PurePosixPath())
    return files


def _relative(value: str) -> PurePosixPath | None:
    path = PurePosixPath(value.replace('\\', '/'))
    if not path.parts or path.is_absolute() or '..' in path.parts or ':' in path.parts[0]:
        return None
    return path


def _declared_path(value: str, files: dict[PurePosixPath, int]) -> PurePosixPath | None:
    path = _relative(value)
    # Resolve entirely against the inventory, not against the filesystem.
    return path if path in files else None


def _tier(value: str) -> int | None:
    matches = {int(match[1]) for match in _LOD_TOKEN.finditer(value)}
    return next(iter(matches)) if len(matches) == 1 else None


def _lod_usage(
    sections: dict[str, dict[str, str]], meshes_by_id: dict[str, PurePosixPath],
) -> dict[PurePosixPath, set[int]]:
    usage: dict[PurePosixPath, set[int]] = defaultdict(set)
    if sections.get('Mod', {}).get('format') == '3' or any(
        name.startswith('Replace') for name in sections
    ):
        for name, fields in sections.items():
            if not name.startswith('Replace') or fields.get('handling') == 'skip':
                continue
            tier = _tier(fields.get('target.asset', ''))
            levels = {tier if tier is not None else 0}
            levels.update(
                int(match[1]) for key in fields if (match := _LOD_ASSET.fullmatch(key))
            )
            for part in fields.get('parts', '').split(','):
                path = meshes_by_id.get(sections.get(part.strip(), {}).get('mesh', ''))
                if path is not None:
                    usage[path].update(levels)
    else:
        # Unpacked official sources describe their draws in [Render*].
        for name, fields in sections.items():
            if name.startswith('Render') and (path := meshes_by_id.get(fields.get('mesh', ''))):
                tier = _tier(fields.get('asset', ''))
                if tier is None:
                    tier = _tier(path.stem)
                usage[path].add(tier if tier is not None else 0)
    return usage


def _texture_kind(stem: str) -> str | None:
    return _TEXTURE_PREFIXES.get(stem.casefold().partition('_')[0])


def package_budget(
    root: Path,
    *,
    detailed: bool = False,
    sections: list | dict[str, dict[str, str]] | None = None,
    graph: dict | None = None,
) -> dict:
    """Report current package bytes, excluding Studio optimization backups.

    Each regular file contributes once, even if referred to by multiple
    sections. LOD and morph-bearing bytes are subsets of mesh bytes. Detailed
    diagnostics describe editable snapshots; byte-exact base duplicates are an
    upper bound on removable vertices, not a weld plan or on-disk savings.
    Orphans are unreferenced by the draw indices, regardless of shape records.
    Optional pre-parsed ``sections`` (and reserved ``graph``) avoid re-reading
    ``mod.ini`` when a caller already parsed it.
    """
    del graph
    root = Path(root)
    warnings: list[str] = []
    files = _inventory(root, warnings)
    sections_map: dict[str, dict[str, str]] = {}
    if isinstance(sections, dict):
        sections_map = sections
    elif sections is not None:
        for section in sections:
            if section.name != 'Mod' and not section.name.startswith(
                ('Mesh', 'Part', 'Replace', 'Render', 'Texture')
            ):
                continue
            fields = sections_map.setdefault(section.name, {})
            for line in section.lines:
                if line.lstrip().startswith((';', '#')):
                    continue
                key, sep, value = line.partition('=')
                if sep:
                    fields[key.strip()] = value.strip()
    else:
        for name in ('mod.ini', 'mod.ini.off'):
            if PurePosixPath(name) in files:
                try:
                    _, ini_sections, _ = _read_ini(root / name)
                    for section in ini_sections:
                        if section.name != 'Mod' and not section.name.startswith(
                            ('Mesh', 'Part', 'Replace', 'Render', 'Texture')
                        ):
                            continue
                        fields = sections_map.setdefault(section.name, {})
                        for line in section.lines:
                            if line.lstrip().startswith((';', '#')):
                                continue
                            key, sep, value = line.partition('=')
                            if sep:
                                fields[key.strip()] = value.strip()
                except OSError as exc:
                    warnings.append(f'{name}: {exc.strerror or exc}')
                break

    meshes_by_id: dict[str, PurePosixPath] = {}
    declared_textures: dict[PurePosixPath, set[str]] = defaultdict(set)
    for name, fields in sections_map.items():
        if name.startswith('Mesh'):
            if (path := _declared_path(fields.get('path', ''), files)) is not None:
                meshes_by_id[name] = path
        elif name.startswith('Texture'):
            for key in ('dds', 'path'):
                if (path := _declared_path(fields.get(key, ''), files)) is not None:
                    kinds = declared_textures[path]
                    if kind := _texture_kind(name[len('Texture'):]):
                        kinds.add(kind)
    mesh_paths = set(meshes_by_id.values())
    lod_usage = _lod_usage(sections_map, meshes_by_id)
    lod_bytes = dict.fromkeys(('lod0', 'lod1', 'lod2', 'lod3', 'shared', 'unassigned'), 0)
    texture_kinds = dict.fromkeys(('all', 'cutout', 'ttl', 'glow', 'layerMix', 'other'), 0)
    totals = dict.fromkeys((
        'textureBytes', 'textureCount', 'meshBytes', 'meshCount', 'nativeBytes',
        'authorBytes', 'vertexCount', 'indexCount', 'morphMeshBytes', 'morphMeshCount',
    ), 0)
    detail = dict.fromkeys((
        'analyzedMeshes', 'analyzedVertices', 'duplicateBaseVerticesUpperBound',
        'duplicateBaseVertexBytesUpperBound', 'orphanVertices', 'sparseShapeRecords',
        'sparseShapeBytes', 'shapeFrames',
    ), 0)

    for rel, size in files.items():
        folder = rel.parts[0].casefold() if len(rel.parts) > 1 else ''
        suffix = rel.suffix.casefold()
        if rel not in mesh_paths and not (folder == 'meshes' and suffix in _MESH_EXTS):
            if rel in declared_textures or (folder == 'textures' and suffix in _TEXTURE_EXTS):
                totals['textureBytes'] += size
                totals['textureCount'] += 1
                kind = _texture_kind(rel.stem)
                declared_kinds = declared_textures.get(rel)
                if kind is None and declared_kinds and len(declared_kinds) == 1:
                    kind = next(iter(declared_kinds))
                texture_kinds[kind or 'other'] += size
            continue

        totals['meshBytes'] += size
        totals['meshCount'] += 1
        levels = lod_usage.get(rel)
        if not levels:
            bucket = 'unassigned'
        elif len(levels) == 1:
            bucket = f'lod{next(iter(levels))}'
        else:
            bucket = 'shared'
        lod_bytes[bucket] = lod_bytes.get(bucket, 0) + size

        path = root.joinpath(*rel.parts)
        try:
            meta = read_mesh_resource_meta(path)
        except (ValueError, OSError) as exc:
            warnings.append(f'{rel}: {exc}')
            continue
        totals['nativeBytes'] += meta.native_bytes
        totals['authorBytes'] += meta.author_bytes
        vertices, indices = meta.vertex_count, meta.index_count
        has_shapes = bool(meta.shape_names)
        if detailed or meta.author_offset == 0:
            try:
                with path.open('rb') as stream:
                    stream.seek(meta.author_offset)
                    raw = stream.read(meta.author_bytes)
                if len(raw) != meta.author_bytes:
                    raise ValueError('truncated editable snapshot range')
                digest = hashlib.sha256(raw).digest()
                if meta.author_hash and digest.hex().upper() != meta.author_hash:
                    raise ValueError('editable snapshot checksum differs')
                cache_key = (digest, len(raw), detailed)
                cached_stats = _SNAPSHOT_CACHE.get(cache_key)
                if cached_stats is not None:
                    _SNAPSHOT_CACHE.move_to_end(cache_key)
                    stats = cached_stats
                else:
                    stats = _snapshot_stats(raw, detailed=detailed)
                    _SNAPSHOT_CACHE[cache_key] = stats
                    if len(_SNAPSHOT_CACHE) > _SNAPSHOT_CACHE_LIMIT:
                        _SNAPSHOT_CACHE.popitem(last=False)
                if meta.author_offset and (stats.vertices, stats.indices) != (vertices, indices):
                    raise ValueError('editable snapshot geometry counts differ from native metadata')
            except (ValueError, OSError) as exc:
                warnings.append(f'{rel}: {exc}')
            else:
                vertices, indices = stats.vertices, stats.indices
                if not meta.author_offset:
                    has_shapes = bool(stats.shape_frames or stats.sparse_records)
                if detailed:
                    detail['analyzedMeshes'] += 1
                    detail['analyzedVertices'] += stats.vertices
                    detail['duplicateBaseVerticesUpperBound'] += stats.duplicate_vertices
                    detail['duplicateBaseVertexBytesUpperBound'] += stats.duplicate_bytes
                    detail['orphanVertices'] += stats.orphan_vertices
                    detail['sparseShapeRecords'] += stats.sparse_records
                    detail['shapeFrames'] += stats.shape_frames
        totals['vertexCount'] += vertices
        totals['indexCount'] += indices
        if has_shapes:
            totals['morphMeshBytes'] += size
            totals['morphMeshCount'] += 1

    total_bytes = sum(files.values())
    texture_kinds['all'] = totals['textureBytes']
    report = {
        'totalBytes': total_bytes,
        'fileCount': len(files),
        **totals,
        'meshOverheadBytes': totals['meshBytes'] - totals['nativeBytes'] - totals['authorBytes'],
        'otherBytes': total_bytes - totals['textureBytes'] - totals['meshBytes'],
        'textureBytesByKind': texture_kinds,
        'lodBytes': lod_bytes,
        'warnings': warnings,
    }
    if detailed:
        detail['sparseShapeBytes'] = detail['sparseShapeRecords'] * _SPARSE_RECORD_BYTES
        report['detail'] = detail
    return report
