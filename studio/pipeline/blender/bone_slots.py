"""Build an EFF package bone-slot map JSON for Blender EFMI -> EFF conversion.

Inspects an unpacked official ``*.eff`` package's ``meshes/*.mesh`` (or
``*.effres``) assets, matches each EFMI component's ``match_index_count``
against official mesh/submesh index counts (including 0-bone static weapons and
props), resolves hash-matched static and switch-conditioned texture sections,
and writes the slot-map JSON consumed by Blender reconstruction, attachment,
export, and audit stages.
"""
from __future__ import annotations

import array
import hashlib
import io
import json
import os
from pathlib import Path
import re
import struct
import sys
from typing import Any
from typing import BinaryIO

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from studio.core.characters import official_ib_aliases  # noqa: E402
from studio.core.effmesh_io import MAGIC_EFFMESH, unwrap_effmesh_bytes  # noqa: E402
from studio.core.effres import EffresError, read_mesh_resource_meta  # noqa: E402
from studio.paths import Work, data_root as _data_root  # noqa: E402
from studio.pipeline.efmi.boss_palettes import boss_palette_plan  # noqa: E402
from studio.pipeline.efmi.boss_palettes import index_hash  # noqa: E402
from studio.pipeline.efmi.dds_files import resolve_case_folded  # noqa: E402
import studio.pipeline.efmi.parser as emr  # noqa: E402
from studio.pipeline.efmi.switch_states import condition_variables  # noqa: E402
from studio.pipeline.efmi.switch_states import pass_through_visible  # noqa: E402
from studio.pipeline.efmi.texture_hash import (  # noqa: E402
    _load_or_compute_official_texture_hashes,
)
from studio.pipeline.efmi.texture_hash import report_global_texture  # noqa: E402
from studio.pipeline.efmi.texture_hash import resolve_texture_sections  # noqa: E402
from studio.pipeline.efmi.texture_hash import resolve_texture_variants  # noqa: E402
from studio.pipeline.shared.bone_slots import parse_merged_skeleton_ranges  # noqa: E402

_LOD_TOKEN_RE = re.compile(r'_lod(\d+)', re.IGNORECASE)
_FAMILY_RE = re.compile(r'_lod\d+(?:_\d+)?$', re.IGNORECASE)


def _deps_dir(fallback: Path) -> Path:
    try:
        from studio.paths import resolve_deps_dir

        return resolve_deps_dir(fallback)
    except (ImportError, OSError):
        return Path(fallback) / 'dependencies'


def _load_eiem_format() -> Any:
    """Locate and import ``eiem_format`` from the EFF_Blender add-on."""
    from studio import platform_compat as pc

    candidates = pc.eff_addon_dir_candidates(_deps_dir(_data_root()), ROOT)
    # The upstream git checkout is a source-tree-only fallback.
    candidates.append(ROOT / 'upstream' / 'EFF-blender')
    for cand in candidates:
        if (cand / 'eiem_format.py').is_file():
            resolved = str(cand.resolve())
            if resolved not in sys.path:
                sys.path.insert(0, resolved)
            break
    import eiem_format

    return eiem_format


def _read_varint_str(stream: BinaryIO) -> str:
    value = 0
    shift = 0
    while True:
        chunk = stream.read(1)
        if not chunk:
            raise ValueError('EOF while reading EFFMESH varint string')
        byte = chunk[0]
        value |= (byte & 0x7F) << shift
        if not (byte & 0x80):
            break
        shift += 7
    return stream.read(value).decode('utf-8', 'replace')


def read_effmesh_slot_metadata(
    path: Path,
    *,
    need_indices: bool = False,
) -> dict[str, Any]:
    """Read slot metadata from a raw ``EFFMESH`` (v1/v6/v7) or Format-3 ``.effres``."""
    path = Path(path)
    meta = read_mesh_resource_meta(path)
    with path.open('rb') as raw_stream:
        raw_stream.seek(meta.author_offset)
        author_data = raw_stream.read(meta.author_bytes)
    if len(author_data) != meta.author_bytes:
        raise ValueError('truncated EFF mesh author snapshot')
    if meta.author_hash and hashlib.sha256(author_data).hexdigest().upper() != meta.author_hash:
        raise ValueError('format-3 editable Mesh snapshot checksum differs')
    raw = unwrap_effmesh_bytes(author_data)
    stream = io.BytesIO(raw)
    if stream.read(8) != MAGIC_EFFMESH:
        raise ValueError('not an EFF mesh')
    stream.seek(4, 1)  # version
    _read_varint_str(stream)  # coordinate
    _read_varint_str(stream)  # source
    name = _read_varint_str(stream)
    vertex_count = struct.unpack('<i', stream.read(4))[0]
    # Skip 12 float arrays: vertices, normals, tangents, colors, uv0..uv7.
    for _ in range(12):
        count = struct.unpack('<i', stream.read(4))[0]
        if count > 0:
            stream.seek(count * 4, 1)
    index_count = struct.unpack('<i', stream.read(4))[0]
    indices: list[int] = []
    if index_count > 0:
        if need_indices:
            idx_raw = stream.read(index_count * 4)
            if len(idx_raw) != index_count * 4:
                raise ValueError('truncated EFFMESH index buffer')
            indices = list(struct.unpack(f'<{index_count}I', idx_raw))
        else:
            stream.seek(index_count * 4, 1)
    submesh_count = struct.unpack('<i', stream.read(4))[0]
    submeshes = [
        struct.unpack('<i5I', stream.read(24))
        for _ in range(max(0, submesh_count))
    ]
    skin_count = struct.unpack('<i', stream.read(4))[0]
    if skin_count > 0:
        stream.seek(skin_count * 32, 1)
    bind_count = struct.unpack('<i', stream.read(4))[0]
    if bind_count > 0:
        stream.seek(bind_count * 64, 1)
    bone_hash_count = struct.unpack('<i', stream.read(4))[0]
    if bone_hash_count > 0:
        stream.seek(bone_hash_count * 4, 1)
    bone_path_count = struct.unpack('<i', stream.read(4))[0]
    bone_paths = [
        _read_varint_str(stream) for _ in range(max(0, bone_path_count))
    ]
    bone_index_path_count = struct.unpack('<i', stream.read(4))[0]
    bone_index_paths = [
        _read_varint_str(stream)
        for _ in range(max(0, bone_index_path_count))
    ]
    return {
        'name': name or path.stem,
        'vertex_count': vertex_count,
        'index_count': index_count,
        'indices': indices,
        'submeshes': submeshes,
        'bone_paths': bone_paths,
        'bone_index_paths': bone_index_paths,
    }


def _read_mesh_slot_meta(
    path: Path,
    eiem_format: Any = None,
    *,
    need_indices: bool = False,
) -> dict[str, Any]:
    """Read EFFMESH or Format-3 ``.effres`` slot metadata."""
    try:
        return read_effmesh_slot_metadata(path, need_indices=need_indices)
    except (EffresError, OSError, ValueError, struct.error):
        if eiem_format is None:
            raise
    if path.suffix.lower() == '.effres':
        meta = eiem_format.read_format3_mesh_resource(path)
        indices = meta.get('indices') or []
        submeshes = meta.get('submeshes') or []
        return {
            'name': str(meta.get('name') or path.stem),
            'vertex_count': int(meta.get('vertex_count', 0)),
            'index_count': int(meta.get('index_count', len(indices))),
            'indices': indices,
            'submeshes': submeshes,
            'bone_paths': list(meta.get('bone_paths') or []),
            'bone_index_paths': list(meta.get('bone_index_paths') or []),
        }
    return eiem_format.read_mesh(path)


def _discover_package_meshes(pkg_dir: Path) -> list[Path]:
    """Return sorted official ``.mesh`` or ``.effres`` files under ``pkg_dir/meshes``."""
    meshes_dir = pkg_dir / 'meshes'
    if not meshes_dir.is_dir():
        return []
    lod_meshes = sorted(meshes_dir.glob('*_lod*.mesh'))
    other_meshes = sorted(
        p for p in meshes_dir.glob('*.mesh') if p not in set(lod_meshes)
    )
    if lod_meshes or other_meshes:
        return lod_meshes + other_meshes
    return sorted(meshes_dir.glob('*.effres'))


def mesh_family(mesh: dict[str, Any]) -> str:
    """Return the LOD-independent family name of an official mesh record."""
    return _FAMILY_RE.sub('', str(mesh['name']))


def _exact_candidates(
    want: int,
    meshes: list[dict[str, Any]],
) -> list[tuple[dict[str, Any], tuple[int, ...] | None, int | None]]:
    """Return the exact index-count matches of the lowest LOD tier that has any.

    Whole meshes are tried before submeshes, as ``_match_mesh`` does.
    """
    for lod in range(5):
        exact = [
            m for m in meshes if m['lod'] == lod and m['index_count'] == want
        ]
        if exact:
            return [
                (m, None, 0 if len(m['submeshes']) == 1 else None) for m in exact
            ]
    for lod in range(5):
        subs: list[tuple[dict[str, Any], tuple[int, ...], int]] = []
        for mesh in meshes:
            if mesh['lod'] != lod:
                continue
            for index, sub in enumerate(mesh['submeshes']):
                _topo, _start, count, _base, _firstv, _vcount = sub
                if count == want:
                    subs.append((mesh, sub, index))
        if subs:
            return subs
    return []


def _match_mesh(
    comp: Any,
    meshes: list[dict[str, Any]],
    settled_families: frozenset[str] | set[str] = frozenset(),
    *,
    aliases: dict[str, str] | None = None,
) -> tuple[dict[str, Any] | None, tuple[int, ...] | None, int | None]:
    """Match by index count, or by the native IB hash when count is absent.

    Different mesh families can share an index count at a reduced LOD
    (Typhoeus: ``cloth_04_lod1`` and ``vfxpart_01_lod1`` both 8961).  On such
    a tie the candidate whose family another component already matched
    unambiguously wins (``settled_families``, see ``match_components``): a mod
    that hooks a reduced LOD hooks a family it replaces.  Otherwise the first
    candidate in package order is kept.
    """
    want = comp.match_index_count
    if want is None:
        digest = str(getattr(comp, 'hash', '') or '').strip().lower()
        if not digest:
            return None, None, None
        # A native IB can be shared across LODs. Never guess between
        # renderers, or let a historical alias override a live match.
        hits = [m for m in meshes if m.get('index_hash') == digest]
        if not hits and aliases and digest in aliases:
            hits = [m for m in meshes if m.get('index_hash') == aliases[digest]]
        if len({mesh_family(m) for m in hits}) != 1:
            return None, None, None
        lod = min(m['lod'] for m in hits)
        best = [m for m in hits if m['lod'] == lod]
        if len(best) != 1:
            return None, None, None
        mesh = best[0]
        return mesh, None, 0 if len(mesh['submeshes']) == 1 else None
    # An exact native IB distinguishes a reduced tier from an unrelated
    # LOD0 of the same size. Never let a stale hash override a different count.
    digest = str(getattr(comp, 'hash', '') or '').lower()
    if digest:
        hits = [m for m in meshes if m['index_count'] == want and m.get('index_hash') == digest]
        if len(hits) == 1:
            mesh = hits[0]
            return mesh, None, 0 if len(mesh['submeshes']) == 1 else None
    candidates = _exact_candidates(want, meshes)
    if candidates:
        settled = [c for c in candidates if mesh_family(c[0]) in settled_families]
        if len({mesh_family(c[0]) for c in candidates}) > 1 and len(settled) == 1:
            return settled[0]
        return candidates[0]
    # EFMI index buffers may carry a few extra/degenerate indices (for example
    # Laevatain maid: 102927 vs cloth_01 102882, 17337 vs body_01 17037).
    # Exact count matching then drops otherwise valid components entirely.
    # Accept a unique nearest LOD0 mesh when the count is within 3%.
    tolerances = [max(64, int(want * 0.03))]
    for lod in range(5):
        scored = [
            (abs(mesh['index_count'] - want), mesh)
            for mesh in meshes
            if mesh['lod'] == lod
        ]
        # Sort only by delta.  Dicts are not orderable, and different official
        # mesh families can share the same index count at higher LODs.
        scored.sort(key=lambda item: item[0])
        if not scored:
            continue
        delta, mesh = scored[0]
        if delta <= tolerances[0]:
            if len(scored) > 1 and scored[1][0] == delta:
                continue
            slot = 0 if len(mesh['submeshes']) == 1 else None
            return mesh, None, slot
    return None, None, None


def _family_tie(comp: Any, meshes: list[dict[str, Any]]) -> bool:
    """Return whether ``comp``'s exact index count matches several mesh families."""
    want = comp.match_index_count
    if want is None:
        return False
    return len({mesh_family(c[0]) for c in _exact_candidates(want, meshes)}) > 1


def _needs_ib_hashes(components: dict[int, Any]) -> bool:
    return any(
        comp.match_index_count is None and getattr(comp, 'hash', None)
        for comp in components.values()
    )


def collision_counts(components, meshes):
    """Only read extra index buffers for counts that could change a match."""
    from collections import Counter
    counts = Counter(m['index_count'] for m in meshes)
    return {c.match_index_count for c in components.values()
            if getattr(c, 'hash', None) and counts[c.match_index_count] > 1}


def match_components(
    components: dict[int, Any],
    meshes: list[dict[str, Any]],
    *,
    pkg_dir: Path | None = None,
) -> dict[int, tuple[dict[str, Any] | None, tuple[int, ...] | None, int | None]]:
    """Return ``{component id: _match_mesh result}`` for every component.

    Components whose index count names one family are matched first; their
    families then settle the components whose count ties several families.
    """
    aliases = None
    hash_only = _needs_ib_hashes(components)
    if hash_only and pkg_dir is not None:
        aliases = official_ib_aliases(pkg_dir)
    collisions = collision_counts(components, meshes)
    for mesh in meshes:
        if not hash_only and mesh['index_count'] not in collisions:
            continue
        if not mesh.get('index_hash') and len(mesh.get('indices', ())):
            mesh['index_hash'] = index_hash(mesh['indices'])
    matches = {
        cid: _match_mesh(comp, meshes, aliases=aliases) for cid, comp in components.items()
    }
    tied = {cid for cid, comp in components.items() if _family_tie(comp, meshes)}
    settled = {
        mesh_family(match[0])
        for cid, match in matches.items()
        if match[0] is not None and cid not in tied
    }
    for cid in tied:
        matches[cid] = _match_mesh(components[cid], meshes, settled)
    return matches


def lod_tier_duplicates(tiers: dict[int, tuple[str, int]]) -> dict[int, int]:
    """Return ``{component id: kept LOD}`` for the reduced-LOD duplicates in ``tiers``.

    ``tiers`` maps a component to ``(mesh family, matched LOD)``.  A component
    whose family another component matches at a lower LOD is that family's
    reduced-LOD tier: the export expands the lowest tier over every LOD, so
    the duplicate is dropped.
    """
    lowest: dict[str, int] = {}
    for family, lod in tiers.values():
        lowest[family] = min(lod, lowest.get(family, lod))
    return {
        cid: lowest[family]
        for cid, (family, lod) in tiers.items()
        if lod > lowest[family]
    }


def _resolve_conditional_texture_sections(
    parsed: Any,
    pkg_dir: Path,
    warnings: list[str],
    skipped_globals: list[dict[str, str]],
) -> list[dict[str, Any]]:
    """Map ``parsed.conditional_texture_overrides`` hashes onto ``Texture*`` sections."""
    raw_items = list(getattr(parsed, 'conditional_texture_overrides', ()) or ())
    if not raw_items:
        return []
    official_hashes = _load_or_compute_official_texture_hashes(pkg_dir)
    resolved: list[dict[str, Any]] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        digest = str(item.get('hash', '')).strip().lower()
        section = official_hashes.get(digest)
        rel = str(item.get('path') or '').replace('\\', '/').strip()
        res_name = str(item.get('resource') or '').strip()
        if not rel and res_name:
            res_def = (getattr(parsed, 'resources', {}) or {}).get(res_name)
            if res_def and res_def.normalized_filename:
                rel = res_def.normalized_filename
        if not section:
            if not report_global_texture(
                digest, rel, getattr(parsed, 'root', None), warnings, skipped_globals,
            ) and official_hashes:
                warnings.append(
                    f'Conditional TextureOverride {digest}: no verified official texture'
                )
            continue
        if not rel:
            warnings.append(
                f'Conditional TextureOverride {digest}: resource {res_name} has no file'
            )
            continue
        conds = [str(c) for c in (item.get('conditions') or ()) if str(c).strip()]
        resolved.append({
            'hash': digest,
            'section': section,
            'conditions': conds,
            'resource': res_name,
            'path': rel,
        })
    return resolved


def _check_missing_texture_refs(
    cid: int,
    comp: Any,
    parsed: Any,
    mod_root: Path,
    warnings: list[str],
) -> None:
    """Warn when component or draw texture bindings point to missing resources."""
    seen: set[tuple[str, str]] = set()
    sources: list[tuple[str, dict[str, str]]] = [
        (f'component {cid}', dict(getattr(comp, 'texture_refs', {}) or {}))
    ]
    for idx, draw in enumerate(getattr(comp, 'draws', ()) or ()):
        sources.append((
            f'component {cid} draw {idx}',
            dict(getattr(draw, 'texture_refs', {}) or {}),
        ))
    for scope, refs in sources:
        for kind, res_name in refs.items():
            if not res_name or (kind, res_name) in seen:
                continue
            seen.add((kind, res_name))
            resource = parsed.resources.get(res_name)
            if resource is None or not resource.normalized_filename:
                warnings.append(
                    f'{scope}: {kind} references missing resource {res_name}'
                )
                continue
            full_path = (mod_root / resource.normalized_filename).resolve()
            if not full_path.is_file():
                folded = resolve_case_folded(full_path)
                if folded is None:
                    warnings.append(
                        f'{scope}: {kind} resource {res_name} missing file '
                        f'{resource.normalized_filename}'
                    )
                else:
                    warnings.append(
                        f'{scope}: {kind} resource {res_name} file '
                        f'{resource.normalized_filename} differs only in letter case '
                        f'from {folded.name}'
                    )




_LOCAL_BONE_MAP_KEY_RE = re.compile(r'([0-9a-f]{8})[-_](\d+)', re.IGNORECASE)


def _read_u32_file(path: Path) -> array.array:
    values = array.array('I')
    values.frombytes(path.read_bytes())
    if sys.byteorder != 'little':
        values.byteswap()
    return values


def _index_local_bone_maps(mod_root: Path) -> tuple[
    dict[tuple[str, int], list[Path]],
    dict[tuple[str, int], list[Path]],
]:
    """Index BMC ``CaptureBoneMap`` / ``PartLocalToGlobalBoneMap`` buffers.

    BMC exports replace the game component palette with a two-stage remap:
    ``CaptureBoneMap`` maps native component-local bones to a shared global
    slot, while each part's ``PartLocalToGlobalBoneMap`` maps its blend-buffer
    indices to those slots.  The raw blend indices therefore do not index the
    official component palette prefix.
    """
    captures: dict[tuple[str, int], list[Path]] = {}
    parts: dict[tuple[str, int], list[Path]] = {}
    for path in Path(mod_root).rglob('*.buf'):
        name = path.name
        if 'CaptureBoneMap' in name:
            target = captures
        elif 'PartLocalToGlobalBoneMap' in name:
            target = parts
        else:
            continue
        match = _LOCAL_BONE_MAP_KEY_RE.match(name)
        if not match:
            continue
        key = (match.group(1).lower(), int(match.group(2)))
        target.setdefault(key, []).append(path)
    return captures, parts


def _pick_map_file(candidates: list[Path] | None, preferred: str) -> Path | None:
    if not candidates:
        return None
    for path in candidates:
        if preferred in path.name:
            return path
    return sorted(candidates)[0]


def _capture_pairs(values: array.array) -> list[tuple[int, int]]:
    if len(values) < 5:
        return []
    count = int(values[0])
    if count <= 0 or 4 + count * 2 > len(values):
        return []
    return [
        (int(values[4 + index * 2]), int(values[5 + index * 2]))
        for index in range(count)
    ]


def _part_local_entries(values: array.array) -> list[int]:
    if len(values) < 2:
        return []
    count = int(values[0])
    if count <= 0 or 1 + count > len(values):
        return []
    return [int(value) for value in values[1:1 + count]]


def _entry_palette(entry: dict[str, Any]) -> list[str]:
    palette = [''] * int(entry.get('count', 0) or 0)
    for info in (entry.get('slots') or {}).values():
        local = int(info.get('local_index', -1))
        if 0 <= local < len(palette):
            palette[local] = str(info.get('path') or '')
    return palette


def _apply_part_local_bone_palettes(
    result: dict[str, Any],
    mod_root: Path,
    parsed: Any,
) -> list[dict[str, Any]]:
    """Replace official-palette prefixes with resolved BMC part-local palettes."""
    captures, parts = _index_local_bone_maps(Path(mod_root))
    entries: list[tuple[int, dict[str, Any]]] = [
        (int(cid), entry)
        for cid, entry in (result.get('components') or {}).items()
        if entry.get('source_hash')
    ]
    if not entries:
        return []
    global_paths: dict[int, str] = {}
    conflicts = 0
    for _cid, entry in entries:
        key = (
            str(entry.get('source_hash') or '').lower(),
            int(entry.get('source_match_index_count') or 0),
        )
        capture = _pick_map_file(captures.get(key), 'MAIN')
        if capture is None:
            capture = _pick_map_file(captures.get(key), '')
        if capture is None:
            continue
        palette = _entry_palette(entry)
        try:
            pairs = _capture_pairs(_read_u32_file(capture))
        except (OSError, ValueError):
            continue
        for native, global_slot in pairs:
            if not 0 <= native < len(palette) or not palette[native]:
                continue
            previous = global_paths.get(global_slot)
            if previous is not None and previous != palette[native]:
                conflicts += 1
                continue
            global_paths[global_slot] = palette[native]
    if conflicts:
        result['warnings'].append(
            f'local bone maps: {conflicts} global-slot conflicts; first mapping kept'
        )
    occupied: set[str] = set()
    for other_cid, other in entries:
        occupied.update(str(slot) for slot in (other.get('slots') or {}))
    for other in (result.get('donor_only_components') or {}).values():
        occupied.update(str(slot) for slot in (other.get('slots') or {}))
    reports: list[dict[str, Any]] = []
    for cid, entry in entries:
        key = (
            str(entry.get('source_hash') or '').lower(),
            int(entry.get('source_match_index_count') or 0),
        )
        part_map = _pick_map_file(parts.get(key), 'part00')
        if part_map is None:
            part_map = _pick_map_file(parts.get(key), '')
        if part_map is None:
            continue
        try:
            local_entries = _part_local_entries(_read_u32_file(part_map))
        except (OSError, ValueError):
            continue
        if not local_entries:
            continue
        resolved = [global_paths.get(global_slot) for global_slot in local_entries]
        missing = [global_slot for global_slot, path in zip(local_entries, resolved) if not path]
        if missing:
            if not entry.get('ib_skip_only') and int(entry.get('source_draw_count', 0) or 0):
                result['warnings'].append(
                    f'component {cid}: part-local bone map {part_map.name} has '
                    f'{len(missing)} unresolved global slots {missing[:8]}'
                )
            continue
        offset = int(entry.get('offset', 0) or 0)
        new_slots = {
            str(offset + local): {
                'local_index': local,
                'path': path,
                'leaf': path.rsplit('/', 1)[-1] or 'root',
            }
            for local, path in enumerate(resolved)
        }
        old_slots = set(str(slot) for slot in (entry.get('slots') or {}))
        collisions = (set(new_slots) & occupied) - old_slots
        if collisions:
            result['warnings'].append(
                f'component {cid}: part-local palette collides at '
                f'{sorted(collisions)[:8]}; official palette kept'
            )
            continue
        occupied.difference_update(old_slots)
        occupied.update(new_slots)
        old_count = int(entry.get('count', 0) or 0)
        entry['official_palette_count'] = old_count
        entry['count'] = len(resolved)
        entry['palette_count'] = len(resolved)
        entry['palette_matches_count'] = True
        entry['slots'] = new_slots
        entry['local_bone_map'] = part_map.name
        reports.append({
            'component': cid,
            'map': part_map.name,
            'bones': len(resolved),
            'official_palette_count': old_count,
        })
    result['local_bone_palettes'] = reports
    return reports


_SLOT_META_CACHE_VERSION = 1


def _slot_meta_cache_path(pkg_dir: Path, data_root: Path | None = None) -> Path:
    base = Path(data_root) if data_root is not None else _data_root()
    key = hashlib.sha256(str(pkg_dir.resolve()).encode('utf-8')).hexdigest()[:16]
    return base / Work.CACHE / 'blender' / 'official-mesh-slots-v1' / f'{key}.json'


def _load_slot_meta_cache(cache_file: Path) -> dict[str, dict[str, Any]]:
    if not cache_file.is_file():
        return {}
    try:
        doc = json.loads(cache_file.read_text(encoding='utf-8'))
    except (OSError, UnicodeError, ValueError):
        return {}
    if not isinstance(doc, dict) or doc.get('version') != _SLOT_META_CACHE_VERSION:
        return {}
    entries = doc.get('entries')
    return entries if isinstance(entries, dict) else {}


def _save_slot_meta_cache(cache_file: Path, entries: dict[str, dict[str, Any]]) -> None:
    try:
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache_file.with_suffix(f'.{os.getpid()}.tmp')
        tmp.write_text(
            json.dumps({'version': _SLOT_META_CACHE_VERSION, 'entries': entries}, separators=(',', ':')),
            encoding='utf-8',
        )
        tmp.replace(cache_file)
    except OSError:
        pass


def _read_mesh_slot_meta_cached(
    path: Path,
    eiem_format: Any,
    cache_entries: dict[str, dict[str, Any]],
    *,
    need_indices: bool = False,
) -> tuple[dict[str, Any], bool]:
    """Return ``(meta, cache_mutated)``, reusing header metadata when ``not need_indices``."""
    if need_indices:
        return _read_mesh_slot_meta(path, eiem_format, need_indices=True), False
    try:
        st = path.stat()
    except OSError:
        return _read_mesh_slot_meta(path, eiem_format, need_indices=False), False
    fname = path.name
    cached = cache_entries.get(fname)
    if (
        isinstance(cached, dict)
        and cached.get('size') == st.st_size
        and cached.get('mtime_ns') == st.st_mtime_ns
        and isinstance(cached.get('meta'), dict)
    ):
        raw_meta = cached['meta']
        return {
            'name': str(raw_meta.get('name') or path.stem),
            'vertex_count': int(raw_meta.get('vertex_count', 0)),
            'index_count': int(raw_meta.get('index_count', 0)),
            'indices': [],
            'submeshes': [tuple(s) for s in (raw_meta.get('submeshes') or ())],
            'bone_paths': list(raw_meta.get('bone_paths') or ()),
            'bone_index_paths': list(raw_meta.get('bone_index_paths') or ()),
        }, False
    meta = _read_mesh_slot_meta(path, eiem_format, need_indices=False)
    cache_entries[fname] = {
        'size': st.st_size,
        'mtime_ns': st.st_mtime_ns,
        'meta': {
            'name': meta['name'],
            'vertex_count': int(meta['vertex_count']),
            'index_count': int(meta['index_count']),
            'submeshes': [list(s) for s in (meta['submeshes'] or ())],
            'bone_paths': list(meta['bone_paths'] or ()),
            'bone_index_paths': list(meta['bone_index_paths'] or ()),
        },
    }
    return meta, True


def build_bone_slot_map(
    mod_root: Path,
    pkg_dir: Path,
    out_path: Path,
    *,
    profile: dict[str, Any] | None = None,
    adapter_switches: dict[str, bool] | None = None,
) -> dict[str, Any]:
    """Build and write the EFF bone-slot map JSON for ``mod_root`` and ``pkg_dir``."""
    eiem_format = _load_eiem_format()
    parsed = emr.parse_mod(
        mod_root,
        profile=profile,
        adapter_switches=adapter_switches,
    )
    ranges = parse_merged_skeleton_ranges(parsed)
    boss_target = pkg_dir.name.casefold() == 'eny_0134_jsspsi_postmodel.eff'

    slot_cache_file = _slot_meta_cache_path(pkg_dir)
    slot_cache_entries = _load_slot_meta_cache(slot_cache_file)
    slot_cache_dirty = False
    meshes: list[dict[str, Any]] = []
    hash_only = _needs_ib_hashes(parsed.components)
    for mesh_path in _discover_package_meshes(pkg_dir):
        lod_match = _LOD_TOKEN_RE.search(mesh_path.stem)
        lod = int(lod_match.group(1)) if lod_match else 0
        need_idx = hash_only or (boss_target and lod == 0)
        meta, mutated = _read_mesh_slot_meta_cached(
            mesh_path, eiem_format, slot_cache_entries, need_indices=need_idx,
        )
        slot_cache_dirty = slot_cache_dirty or mutated
        meshes.append({
            'file': mesh_path.name,
            'path': mesh_path,
            'name': meta['name'],
            'lod': lod,
            'index_count': meta['index_count'],
            'index_hash': index_hash(meta['indices']) if need_idx and meta['index_count'] else None,
            'vertex_count': meta['vertex_count'],
            'submeshes': meta['submeshes'],
            'bone_paths': meta['bone_paths'],
            'bone_index_paths': meta['bone_index_paths'],
        })
    if slot_cache_dirty:
        _save_slot_meta_cache(slot_cache_file, slot_cache_entries)

    collisions = collision_counts(parsed.components, meshes)
    for mesh in meshes:
        if mesh['index_count'] in collisions and mesh['index_count'] and not mesh['index_hash']:
            meta = _read_mesh_slot_meta(mesh['path'], eiem_format, need_indices=True)
            mesh['index_hash'] = index_hash(meta['indices'])

    is_static_package = bool(meshes) and all(
        len(m['bone_paths'] or m['bone_index_paths'] or []) == 0 for m in meshes
    )
    result: dict[str, Any] = {
        'mod_root': str(mod_root),
        'source_package': str(pkg_dir),
        'has_merged_skeleton': bool(
            getattr(parsed, 'has_merged_skeleton', bool(ranges))
        ),
        'is_static_package': is_static_package,
        'components': {},
        'donor_only_components': {},
        'total_slots': 0,
        'warnings': [],
    }
    result['skipped_global_textures'] = []
    result['texture_sections'], texture_warnings = resolve_texture_sections(
        parsed, pkg_dir, skipped_globals=result['skipped_global_textures'],
    )
    hash_static_sections, result['texture_variants'], variant_warnings = resolve_texture_variants(
        parsed, pkg_dir
    )
    # A primary-INI static binding is inspected by both resolvers.
    result['warnings'].extend(dict.fromkeys(texture_warnings + variant_warnings))
    # Hash-matched static overrides (`if $object_detected / this = Resource*`)
    # resolve to the same ``authorSection -> mod file`` mapping as slot-syntax
    # texture sections.  They must flow into the same consumer path or every
    # face/hair/weapon texture bound purely by content hash is silently dropped
    # (Void Raider Camille: 18 of 25 overrides lost, character renders black).
    # Slot-syntax entries win on conflict since they are the more explicit
    # author intent.
    for section_key, section_path in (hash_static_sections or {}).items():
        result['texture_sections'].setdefault(section_key, section_path)
    result['conditional_texture_sections'] = _resolve_conditional_texture_sections(
        parsed, pkg_dir, result['warnings'], result['skipped_global_textures'],
    )

    if ranges:
        range_items: list[tuple[int, int, int | None]] = [
            (cid, ranges[cid][0], ranges[cid][1]) for cid in sorted(ranges)
        ]
        next_extra_off = max(
            (off + cnt for _, off, cnt in range_items if cnt is not None),
            default=0,
        )
        next_extra_off = ((next_extra_off // 4096) + 1) * 4096
        for cid, comp in sorted(parsed.components.items()):
            if cid not in ranges and not getattr(comp, 'cpu_posed', False):
                range_items.append((cid, next_extra_off, None))
                next_extra_off += 4096
    else:
        range_items = [
            (cid, comp.bone_index_offset, None)
            for cid, comp in sorted(parsed.components.items())
        ]

    boss_maps: dict = {}
    if boss_target:
        try:
            boss_maps = boss_palette_plan(parsed, meshes)
        except ValueError as exc:
            # The author-mapped SiBoss palette is an optional optimisation, not
            # a requirement: Si-Dragon ships its compatibility layer as a
            # DISABLED_* ini that neither 3dmigoto nor this pipeline loads, yet
            # the mod is meant to run without it.  Falling back to the regular
            # merged-skeleton mapping produces a usable package; crashing here
            # would produce none at all.
            result['warnings'].append(
                f'boss palette unavailable, using merged-skeleton fallback: {exc}'
            )
    if boss_maps:
        range_items = []
        offset = 0
        for cid, (target, _) in sorted(boss_maps.items()):
            count = len(target['bone_paths'])
            range_items.append((cid, offset, count))
            offset += count
        result['boss_mesh_scale'] = parsed.defaults['$si_boss_mesh_scale']

    seen_global_slots: dict[str, int] = {}
    deferred_orphan_ranges: list[tuple[int, int, int | None]] = []
    claimed_mesh_files: set[str] = set()
    known_hashes = {
        str(c.hash).strip().lower()
        for c in parsed.components.values()
        if getattr(c, 'hash', None)
    }

    switch_vars = set(getattr(parsed, 'key_swaps', {}) or {}) | set(
        getattr(parsed, 'float_key_swaps', {}) or {}
    )

    matches = match_components(parsed.components, meshes, pkg_dir=pkg_dir)
    unmatched_range_items: list[tuple[int, int, int | None]] = []
    for cid, off, count in range_items:
        comp = parsed.components.get(cid)
        if comp is None:
            deferred_orphan_ranges.append((cid, off, count))
            continue
        _check_missing_texture_refs(cid, comp, parsed, mod_root, result['warnings'])
        mesh, sub, material_slot = (
            (boss_maps[cid][0], None, 0)
            if boss_maps
            else matches[cid]
        )
        if mesh is None:
            unmatched_range_items.append((cid, off, count))
            continue
        if material_slot is None:
            result['warnings'].append(
                f'component {cid}: official mesh has multiple submeshes but no '
                f'exact submesh match'
            )
            material_slot = 0
        claimed_mesh_files.add(mesh['file'])
        paths = mesh['bone_paths'] or mesh['bone_index_paths'] or []
        # EFMI mod authors skin replacement meshes against the LOD0 palette
        # order (the framework remaps other LODs through LodRemaps), but hash
        # matching can pick a higher-LOD official mesh whose palette carries
        # the same bones in a different order.  When the matched mesh is not
        # LOD0 and its family LOD0 has the identical bone set, the LOD0 order
        # is the authoritative merged-skeleton order for weight resolution.
        if mesh['lod'] != 0 and paths:
            family = _FAMILY_RE.sub('', mesh['name'])
            for candidate in meshes:
                if (
                    candidate['lod'] == 0
                    and _FAMILY_RE.sub('', candidate['name']) == family
                ):
                    lod0_paths = candidate['bone_paths'] or candidate['bone_index_paths'] or []
                    if len(lod0_paths) == len(paths) and set(lod0_paths) == set(paths):
                        paths = lod0_paths
                    break
        if count is None:
            count = len(paths)
        if len(paths) < count:
            result['warnings'].append(
                f'component {cid}: official palette {len(paths)} shorter than '
                f'merged range {count}'
            )
        palette = paths[:count]
        textures: dict[str, dict[str, str]] = {}
        for kind, resource_name in comp.texture_refs.items():
            resource = parsed.resources.get(resource_name)
            if resource and resource.normalized_filename:
                textures[kind] = {
                    'resource': resource_name,
                    'path': resource.normalized_filename,
                }
        pass_stacks = [
            list(stack)
            for stack in getattr(comp, 'pass_through_conditions', ())
        ]
        color_bindings = {
            str(cond): dict(arm)
            for cond, arm in (getattr(comp, 'color_bindings', None) or {}).items()
        }
        used_vars: set[str] = set()
        for draw in comp.draws:
            used_vars |= condition_variables(draw.conditions)
            # A texture-only arm (`$hosiery == 0`) exists on the draw, not on
            # the component; without it the switch would report as unmapped.
            for cond in (getattr(draw, 'color_bindings', None) or {}):
                used_vars |= condition_variables([str(cond)])
        for stack in pass_stacks:
            used_vars |= condition_variables(stack)
        for cond in color_bindings:
            used_vars |= condition_variables([cond])
        entry: dict[str, Any] = {
            'offset': off,
            'count': count,
            'mesh': mesh['file'],
            'matched_lod': mesh['lod'],
            'official_name': mesh['name'],
            'official_vertex_count': mesh['vertex_count'],
            'official_index_count': mesh['index_count'],
            'official_submeshes': mesh.get('submeshes', []),
            'matched_submesh': sub,
            'material_slot': material_slot,
            'textures': textures,
            'is_static': len(paths) == 0,
            'ib_skip_only': bool(getattr(comp, 'ib_skip_only', False)),
            'taken_over': bool(getattr(comp, 'taken_over', False)),
            'cpu_posed': bool(getattr(comp, 'cpu_posed', False)),
            'local_bone_indices': bool(
                getattr(parsed, 'has_merged_skeleton', False)
                and getattr(comp, 'merged_skeleton_id', None) is None
                and not getattr(comp, 'cpu_posed', False)
                and not comp.texture_only_passthrough
            ),
            'pass_through_conditions': pass_stacks,
            'color_bindings': color_bindings,
            'pass_through_visible': pass_through_visible(
                pass_stacks,
                getattr(parsed, 'defaults', {}) or {},
                switch_vars,
            ),
            'switch_variables': sorted(used_vars),
            'texture_only_passthrough': comp.texture_only_passthrough,
            'vanilla_fallback_conditions': list(
                getattr(comp, 'vanilla_fallback_conditions', ()) or []
            ),
            'source_hash': str(getattr(comp, 'hash', '') or '').lower(),
            'source_match_index_count': comp.match_index_count,
            'official_index_hash': mesh['index_hash'],
            'source_draw_count': len(getattr(comp, 'draws', ()) or ()),
            'palette_count': len(paths),
            'palette_matches_count': len(paths) == count,
            'slots': {},
        }
        for local, path in enumerate(palette):
            gs = str(off + local)
            if gs in seen_global_slots:
                raise RuntimeError(
                    f'bone slot collision: global slot {gs} claimed by both '
                    f'Component {seen_global_slots[gs]} and Component {cid}'
                )
            seen_global_slots[gs] = cid
            entry['slots'][gs] = {
                'local_index': local,
                'path': path,
                'leaf': path.rsplit('/', 1)[-1] or 'root',
            }
        result['components'][str(cid)] = entry

    # Deterministic split-mesh matching: if an EFMI component authored against
    # an older game build no longer matches any single official mesh, check
    # whether its index count and bone palette correspond uniquely to a pair of
    # unclaimed LOD0 official meshes that the game later split apart.  Recover
    # exact per-slot bone indices via nearest-vertex skin-weight correlation
    # and route each draw to its matching official mesh target.
    if unmatched_range_items and not boss_maps:
        from studio.pipeline.blender.split_mesh_solver import (
            assign_draws_to_split_targets,
            find_split_mesh_match,
            solve_split_bone_palette,
        )

        claimed_families = {
            _FAMILY_RE.sub('', Path(f).stem) for f in claimed_mesh_files
        }
        unclaimed_lod0 = [
            m
            for m in meshes
            if m['lod'] == 0
            and _FAMILY_RE.sub('', Path(m['file']).stem) not in claimed_families
        ]
        for cid, off, count in unmatched_range_items:
            comp = parsed.components[cid]
            split_pair = find_split_mesh_match(
                comp,
                unclaimed_lod0,
                mod_root=mod_root,
                parsed=parsed,
                expected_bone_count=count,
            )
            if not split_pair:
                reason = (
                    f'no unique official mesh for IB hash {comp.hash}'
                    if comp.match_index_count is None
                    else f'no official mesh matches index count {comp.match_index_count}'
                )
                result['warnings'].append(f'component {cid}: {reason}')
                continue

            primary = split_pair[0]
            companions = split_pair[1:]
            for m in split_pair:
                claimed_mesh_files.add(m['file'])
                if m in unclaimed_lod0:
                    unclaimed_lod0.remove(m)

            resolved_slots = solve_split_bone_palette(
                mod_root,
                parsed,
                comp,
                split_pair,
                pkg_dir=pkg_dir,
                all_meshes=meshes,
                expected_slot_count=count,
            )
            draw_targets = assign_draws_to_split_targets(
                mod_root,
                parsed,
                comp,
                split_pair,
                pkg_dir=pkg_dir,
            )
            draw_targets_by_range: dict[str, str] = {}
            for idx_str, target_stem in draw_targets.items():
                idx_i = int(idx_str)
                if 0 <= idx_i < len(comp.draws):
                    d_obj = comp.draws[idx_i]
                    rkey = f'{int(d_obj.first)}:{int(d_obj.count)}'
                    draw_targets_by_range.setdefault(rkey, target_stem)

            effective_count = count if count is not None else len(resolved_slots)
            textures: dict[str, dict[str, str]] = {}
            for kind, resource_name in comp.texture_refs.items():
                resource = parsed.resources.get(resource_name)
                if resource and resource.normalized_filename:
                    textures[kind] = {
                        'resource': resource_name,
                        'path': resource.normalized_filename,
                    }
            pass_stacks = [
                list(stack)
                for stack in getattr(comp, 'pass_through_conditions', ())
            ]
            color_bindings = {
                str(cond): dict(arm)
                for cond, arm in (getattr(comp, 'color_bindings', None) or {}).items()
            }
            used_vars: set[str] = set()
            for draw in comp.draws:
                used_vars |= condition_variables(draw.conditions)
                for cond in (getattr(draw, 'color_bindings', None) or {}):
                    used_vars |= condition_variables([str(cond)])
            for stack in pass_stacks:
                used_vars |= condition_variables(stack)
            for cond in color_bindings:
                used_vars |= condition_variables([cond])

            split_slots: dict[str, dict[str, Any]] = {}
            for sinfo in resolved_slots:
                gs = str(off + int(sinfo['local_index']))
                if gs in seen_global_slots:
                    raise RuntimeError(
                        f'bone slot collision: global slot {gs} claimed by both '
                        f'Component {seen_global_slots[gs]} and Component {cid}'
                    )
                seen_global_slots[gs] = cid
                split_slots[gs] = dict(sinfo)

            split_entry: dict[str, Any] = {
                'offset': off,
                'count': effective_count,
                'mesh': primary['file'],
                'matched_lod': primary['lod'],
                'official_name': primary['name'],
                'official_vertex_count': primary['vertex_count'],
                'official_index_count': primary['index_count'],
                'official_submeshes': primary.get('submeshes', []),
                'matched_submesh': None,
                'material_slot': 0,
                'textures': textures,
                'is_static': len(resolved_slots) == 0,
                'ib_skip_only': bool(getattr(comp, 'ib_skip_only', False)),
                'taken_over': bool(getattr(comp, 'taken_over', False)),
                'cpu_posed': bool(getattr(comp, 'cpu_posed', False)),
                'local_bone_indices': bool(
                    getattr(parsed, 'has_merged_skeleton', False)
                    and getattr(comp, 'merged_skeleton_id', None) is None
                    and not getattr(comp, 'cpu_posed', False)
                    and not comp.texture_only_passthrough
                ),
                'pass_through_conditions': pass_stacks,
                'color_bindings': color_bindings,
                'pass_through_visible': pass_through_visible(
                    pass_stacks,
                    getattr(parsed, 'defaults', {}) or {},
                    switch_vars,
                ),
                'switch_variables': sorted(used_vars),
                'texture_only_passthrough': comp.texture_only_passthrough,
                'vanilla_fallback_conditions': list(
                    getattr(comp, 'vanilla_fallback_conditions', ()) or []
                ),
                'source_hash': str(getattr(comp, 'hash', '') or '').lower(),
                'source_match_index_count': comp.match_index_count,
                'official_index_hash': primary['index_hash'],
                'source_draw_count': len(getattr(comp, 'draws', ()) or ()),
                'palette_count': len(resolved_slots),
                'palette_matches_count': len(resolved_slots) == effective_count,
                'split_companion_meshes': [m['name'] for m in companions],
                'split_companion_files': [m['file'] for m in companions],
                'split_companion_submeshes': {
                    Path(m['file']).stem: len(m.get('submeshes') or [])
                    for m in companions
                },
                'slots': split_slots,
            }
            if draw_targets:
                split_entry['draw_official_targets'] = draw_targets
            if draw_targets_by_range:
                split_entry['draw_official_targets_by_range'] = draw_targets_by_range
            result['components'][str(cid)] = split_entry
            print(
                f'SPLIT_MESH_MATCH component={cid} primary={primary["name"]} '
                f'companions={[m["name"] for m in companions]} '
                f'slots={len(split_slots)} draw_targets={draw_targets}'
            )
    elif unmatched_range_items:
        for cid, _off, _count in unmatched_range_items:
            comp = parsed.components[cid]
            reason = (
                f'no unique official mesh for IB hash {comp.hash}'
                if comp.match_index_count is None
                else f'no official mesh matches index count {comp.match_index_count}'
            )
            result['warnings'].append(f'component {cid}: {reason}')

    # Discover auxiliary `[TextureOverride*]` skip-only sections (such as
    # secondary weapon attachments `WedgeSight` / `WedgePart` with `handling = skip`
    # and no custom VB/IB draw) if not already emitted in `parsed.components`.
    all_ini_sections = list(
        getattr(parsed, 'all_sections', None)
        or getattr(parsed, 'sections', ())
        or ()
    )
    next_aux_cid = max(list(parsed.components.keys()) + [999]) + 1
    for sec in all_ini_sections:
        if not sec.name.lower().startswith('textureoverride'):
            continue
        sec_hash = str(sec.kv.get('hash') or '').strip().lower()
        if not sec_hash or sec_hash in known_hashes:
            continue
        raw_ic = sec.kv.get('match_index_count')
        if raw_ic is None:
            continue
        try:
            ic_val = int(str(raw_ic).strip())
        except ValueError:
            continue
        body_lines = [
            raw.partition(';')[0].strip().lower() for raw in (sec.lines or ())
        ]
        has_skip = any(
            re.match(r'^handling\s*=\s*skip$', ln) for ln in body_lines
        )
        has_custom_draw = any(
            ln.startswith((
                'drawindexed',
                'run = commandlist_draw_',
                'callback_component_drawcustom',
            ))
            or 'commandlist_draw_' in ln
            for ln in body_lines
        )
        if not has_skip or has_custom_draw:
            continue
        known_hashes.add(sec_hash)
        dummy_comp = type('AuxSkipComp', (), {'match_index_count': ic_val})()
        aux_mesh, aux_sub, aux_slot = _match_mesh(dummy_comp, meshes)
        if aux_mesh is None:
            result['warnings'].append(
                f'{sec.name}: no official mesh matches skip-only index count {ic_val}'
            )
            continue
        aux_paths = aux_mesh['bone_paths'] or aux_mesh['bone_index_paths'] or []
        result['components'][str(next_aux_cid)] = {
            'offset': 0,
            'count': len(aux_paths),
            'mesh': aux_mesh['file'],
            'matched_lod': aux_mesh['lod'],
            'official_name': aux_mesh['name'],
            'official_vertex_count': aux_mesh['vertex_count'],
            'official_index_count': aux_mesh['index_count'],
            'official_submeshes': aux_mesh['submeshes'],
            'matched_submesh': aux_sub,
            'material_slot': 0 if aux_slot is None else aux_slot,
            'textures': {},
            'is_static': len(aux_paths) == 0,
            'ib_skip_only': True,
            'cpu_posed': False,
            'pass_through_conditions': [],
            'color_bindings': {},
            'pass_through_visible': False,
            'switch_variables': [],
            'texture_only_passthrough': False,
            'vanilla_fallback_conditions': [],
            'palette_count': len(aux_paths),
            'palette_matches_count': True,
            'slots': {},
        }
        claimed_mesh_files.add(aux_mesh['file'])
        next_aux_cid += 1

    # Resolve merged-skeleton slot ranges for intentionally unreferenced vanilla
    # components (e.g. deleted entrypoints keeping vanilla hair/iris untouched)
    # against remaining unclaimed LOD0 official meshes by exact palette length,
    # so cross-component skinning slots still resolve without exporting/hiding
    # those untouched meshes or emitting spurious warnings.
    if deferred_orphan_ranges:
        claimed_families = {
            _FAMILY_RE.sub('', Path(f).stem) for f in claimed_mesh_files
        }
        unclaimed_lod0 = [
            m
            for m in meshes
            if m['lod'] == 0
            and _FAMILY_RE.sub('', Path(m['file']).stem) not in claimed_families
        ]
        for cid, off, count in deferred_orphan_ranges:
            if not count or count <= 0:
                continue
            donor_mesh = next(
                (
                    m
                    for m in unclaimed_lod0
                    if len(m['bone_paths'] or m['bone_index_paths'] or [])
                    == count
                ),
                None,
            )
            if donor_mesh is None:
                continue
            unclaimed_lod0.remove(donor_mesh)
            paths = (
                donor_mesh['bone_paths']
                or donor_mesh['bone_index_paths']
                or []
            )
            donor_slots: dict[str, dict[str, Any]] = {}
            collision = False
            for local, path in enumerate(paths[:count]):
                gs = str(off + local)
                if gs in seen_global_slots:
                    collision = True
                    break
                donor_slots[gs] = {
                    'local_index': local,
                    'path': path,
                    'leaf': path.rsplit('/', 1)[-1] or 'root',
                }
            if collision:
                continue
            for gs in donor_slots:
                seen_global_slots[gs] = cid
            result['donor_only_components'][str(cid)] = {
                'offset': off,
                'count': count,
                'mesh': donor_mesh['file'],
                'matched_lod': donor_mesh['lod'],
                'official_name': donor_mesh['name'],
                'palette_count': len(paths),
                'slots': donor_slots,
            }

    if boss_maps:
        shared: dict[str, list[list[int | float]]] = {}
        for cid, (_, matrix) in sorted(boss_maps.items()):
            entry = result['components'][str(cid)]
            local_rows: dict[str, list[list[int | float]]] = {}
            for row in matrix:
                slots: list[list[int | float]] = [
                    [entry['offset'] + i, float(weight)]
                    for i, weight in enumerate(row[1:])
                    if weight > 0
                ]
                local_rows[str(int(row[0]))] = slots
                shared.setdefault(str(int(row[0])), slots)
            entry['boss_rows'] = local_rows
        result['boss_shared_rows'] = shared

    from studio.pipeline.efmi.switch_states import classify_meta_control_switches

    meta_controls = classify_meta_control_switches(parsed)
    if meta_controls:
        result['meta_control_switches'] = meta_controls

    # Run Stage-2 slot_map adapters (e.g. profile_supplement explicit component
    # targets & drifted texture hash aliases) before LOD deduplication and
    # total-slot accounting.
    from studio.pipeline.adapters import AdapterContext, run_slot_map_adapters

    slot_map_adapter_records = run_slot_map_adapters(
        result,
        meshes,
        AdapterContext(
            mod_root=mod_root,
            package=None,
            official_package=pkg_dir,
            parsed=parsed,
            profile=profile,
        ),
        switches=adapter_switches,
    )
    if slot_map_adapter_records:
        result['slot_map_adapters'] = slot_map_adapter_records
        print('SLOT_MAP_ADAPTERS', slot_map_adapter_records)

    # Drop higher-LOD duplicates of the same mesh family since LOD0 is expanded
    # across all requested LOD tiers on export.
    tiers = {
        int(cid_str): (_FAMILY_RE.sub('', Path(entry['mesh']).stem), entry['matched_lod'])
        for cid_str, entry in result['components'].items()
    }
    filtered = result['filtered_lod_components'] = []
    for cid, best in sorted(lod_tier_duplicates(tiers).items()):
        fam, lod = tiers[cid]
        entry = result['components'][str(cid)]
        filtered.append({'component': cid, 'family': fam, 'lod': lod, 'kept_lod': best,
                         'source_hash': entry.get('source_hash'),
                         'official_index_hash': entry.get('official_index_hash'),
                         'official_name': entry.get('official_name')})
        print(f'INFO component {cid}: duplicate {fam} LOD{lod}, kept LOD{best}')
        del result['components'][str(cid)]

    local_bone_reports = _apply_part_local_bone_palettes(
        result, mod_root, parsed
    )
    if local_bone_reports:
        print('LOCAL_BONE_PALETTES', local_bone_reports)

    all_slot_entries = list(result['components'].values()) + list(
        result['donor_only_components'].values()
    )
    result['total_slots'] = max(
        (
            int(slot) + 1
            for entry in all_slot_entries
            for slot in entry.get('slots', {})
        ),
        default=0,
    )

    # Record official skeleton bone paths (for EFF v3 [Interact*] / bone_pose matching).
    official_bone_paths = sorted({
        path
        for mesh in meshes
        if mesh.get('lod') == 0
        for path in (mesh.get('bone_paths') or mesh.get('bone_index_paths') or [])
        if path
    })
    if not official_bone_paths:
        official_bone_paths = sorted({
            path
            for mesh in meshes
            for path in (mesh.get('bone_paths') or mesh.get('bone_index_paths') or [])
            if path
        })
    result['official_bone_paths'] = official_bone_paths

    # Match conditional native IB subset overrides (e.g. Tail_Toggle.ini)
    # against official meshes, deduplicating higher LODs when LOD0 is present.
    native_ib_matches: list[dict[str, Any]] = []
    claimed_targets_cf = {
        str(entry.get('official_name') or '').casefold()
        for entry in result['components'].values()
        if entry.get('official_name')
    }
    for entry in result['components'].values():
        for comp_name in entry.get('split_companion_meshes') or ():
            if comp_name:
                claimed_targets_cf.add(str(comp_name).casefold())
    raw_nib_entries: list[tuple[str, int, dict[str, Any]]] = []
    for nib in getattr(parsed, 'native_ib_overrides', None) or ():
        dummy = type('NibComp', (), {'match_index_count': nib.match_index_count})()
        matched_mesh, matched_sub, matched_slot = _match_mesh(dummy, meshes)
        if matched_mesh is None:
            continue
        off_name = str(matched_mesh.get('name') or '')
        if off_name.casefold() in claimed_targets_cf:
            continue
        fam = _FAMILY_RE.sub('', Path(matched_mesh['file']).stem)
        lod = int(matched_mesh.get('lod', 0))
        switch_vars = sorted({
            var
            for cond in nib.conditions
            for var in re.findall(r'\$[\\\w]+', cond)
        })
        raw_nib_entries.append((
            fam,
            lod,
            {
                'section': nib.section,
                'hash': nib.hash,
                'official_name': off_name,
                'mesh': matched_mesh['file'],
                'matched_lod': lod,
                'official_submeshes': matched_mesh.get('submeshes', []),
                'matched_submesh': matched_sub,
                'material_slot': 0 if matched_slot is None else matched_slot,
                'conditions': list(nib.conditions),
                'ib_resource': nib.ib_resource,
                'ib_path': nib.ib_filename,
                'ib_format': nib.ib_format,
                'switch_variables': switch_vars,
            },
        ))
    best_lod_by_fam: dict[str, int] = {}
    for fam, lod, _item in raw_nib_entries:
        if fam not in best_lod_by_fam or lod < best_lod_by_fam[fam]:
            best_lod_by_fam[fam] = lod
    for fam, lod, item in raw_nib_entries:
        if lod == best_lod_by_fam.get(fam):
            native_ib_matches.append(item)
    if native_ib_matches:
        result['native_ib_overrides'] = native_ib_matches
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8'
    )
    print('wrote', out_path)
    for cid_str, entry in result['components'].items():
        print(
            cid_str,
            entry['offset'],
            entry['count'],
            entry['mesh'],
            'palette',
            entry['palette_count'],
            'match',
            entry['palette_matches_count'],
            'sub',
            entry['matched_submesh'],
        )
    for warning in result['warnings']:
        print('WARNING', warning)
    return result


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for building the merged-skeleton bone-slot map JSON."""
    from studio.pipeline.efmi.texture_heuristics import texture_probe_session

    probe_dir = None
    args = list(sys.argv[1:] if argv is None else argv)
    if '--' in args:
        args = args[args.index('--') + 1 :]
    profile_data: dict[str, Any] | None = None
    adapter_switches: dict[str, bool] | None = None
    positional: list[str] = []
    i = 0
    while i < len(args):
        if args[i] == '--probe-dir' and i + 1 < len(args):
            probe_dir = Path(args[i + 1])
            i += 2
            continue
        if args[i] == '--profile' and i + 1 < len(args):
            p = Path(args[i + 1])
            if p.is_file():
                profile_data = json.loads(p.read_text(encoding='utf-8-sig'))
            i += 2
            continue
        if args[i] == '--adapters' and i + 1 < len(args):
            try:
                adapter_switches = {
                    str(k): bool(v) for k, v in json.loads(args[i + 1]).items()
                }
            except (TypeError, ValueError):
                adapter_switches = None
            i += 2
            continue
        positional.append(args[i])
        i += 1
    if len(positional) >= 3:
        mod_root = Path(positional[0])
        pkg_dir = Path(positional[1])
        out_path = Path(positional[2])
    else:
        data = _data_root()
        mod_root = data / 'inputs/efmi-mods/zhuangfangyi-summer-1.1'
        pkg_dir = data / 'inputs/eff-character-sources/chr_0030_zhuangfy_postmodel.eff'
        out_path = data / 'outputs/reports/merged-skeleton-bone-slot-map.json'
    with texture_probe_session(probe_dir):
        build_bone_slot_map(
            mod_root,
            pkg_dir,
            out_path,
            profile=profile_data,
            adapter_switches=adapter_switches,
        )
    return 0


if __name__ == '__main__':
    main()
