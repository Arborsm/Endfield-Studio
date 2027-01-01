"""Cross-stage conversion analyzer: EFMI source vs exported EFF package.

Independent-truth numeric checks that the self-consistent audit trio cannot cover:

- bone round-trip: per-vertex dominant bone path comparison (EFMI VB2 -> official
  palette vs EFF skin -> exported palette), joined by the shared position key.
- coverage: voxel occupancy diff between source visible geometry and exported
  default-visible parts (missing arms/legs/hair class).
- inflation: vertex duplication ratio per exported mesh (lost custom normals class).
- textures: material bindings point at existing files; ``linear=`` agrees with
  the colour space the DDS declares; no texture sits in a colour slot and a
  data slot of one material; no two-channel map in a colour slot; source draw
  textures the source package does not ship (dark base maps are listed only).
- normals: exported normals against a replay of the official-frame transfer.
- parser consistency: multiple entry sections per component (tier overwrite class),
  primary match_index_count vs official LOD tiers.
- mirror sanity: X-mirrored vertex pairs dominant bone L/R consistency; exported
  bone paths missing from the official skeleton.

Baselines: --write-baseline stores the report; --diff compares two reports.

Usage:
    python studio/cli/analyze.py --package <dir|library-name> [--mod <dir>]
        [--eff <dir>] [--report out.json] [--write-baseline] [--diff other.json]
    python studio/cli/analyze.py --batch [--only substr,...] [--workers 4]
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import contextlib
import hashlib
import io

import json
import math
import os
import re
import struct
import sys
import time
import weakref
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from studio.paths import data_root as _data_root, migrate_work_layout  # noqa: E402
from studio.pipeline.blender.export.conditions import _KIND_BOXES  # noqa: E402
from studio.pipeline.blender.export.conditions import _KIND_GUARD  # noqa: E402
from studio.pipeline.blender.export.conditions import _EvalContext  # noqa: E402
from studio.pipeline.blender.export.conditions import _parse_boolean_ast  # noqa: E402
from studio.pipeline.adapters import AdapterContext  # noqa: E402
from studio.pipeline.adapters import apply_adapters  # noqa: E402
from studio.pipeline.blender.export.conditions import combine_conditions  # noqa: E402
from studio.pipeline.blender.export import naming  # noqa: E402
from studio.pipeline.efmi.draw_plan import build_draw_plan  # noqa: E402
from studio.pipeline.efmi.draw_plan import expand_condition  # noqa: E402
from studio.pipeline.efmi.draw_plan import expand_toggle_aliases  # noqa: E402
from studio.pipeline.efmi.draw_plan import sample_product  # noqa: E402
from studio.pipeline.efmi.guard_variants import find_guard_variants  # noqa: E402
from studio.pipeline.efmi.guard_variants import solved_visibility  # noqa: E402
from studio.pipeline.efmi.bone_offsets import resolve_draw_bone_offset  # noqa: E402
from studio.pipeline.shared.bone_slots import parse_merged_skeleton_ranges  # noqa: E402
DATA = _data_root()

MOD_LIBRARY = Path('E:/Games/GRYPHLINK/games/Arknights Endfield/plugin/mod_library')
GAME_MODS = Path('E:/Games/GRYPHLINK/games/Arknights Endfield/plugin/mods')
BASELINES = DATA / 'outputs' / 'analysis' / 'baselines'


def _load_eiem_format():
    import importlib.util
    for cand in [
        Path(r'C:\Users\26537\AppData\Roaming\Blender Foundation\Blender\5.2\scripts\addons\EFF_Blender\eiem_format.py'),
        ROOT / 'upstream' / 'EFF-blender' / 'eiem_format.py',
    ]:
        if cand.is_file():
            spec = importlib.util.spec_from_file_location('eiem_format', cand)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod
    raise RuntimeError('eiem_format.py not found')


# ---------------------------------------------------------------------------
# INI parsing helpers (exported package side)
# ---------------------------------------------------------------------------

def parse_export_ini(path: Path) -> dict:
    sections: dict[str, dict[str, str]] = {}
    order: list[str] = []
    cur: str | None = None
    for raw in path.read_text(encoding='utf-8', errors='replace').splitlines():
        s = raw.strip()
        if not s or s.startswith(';'):
            continue
        m = re.fullmatch(r'\[(.+)\]', s)
        if m:
            cur = m.group(1)
            sections.setdefault(cur, {})
            order.append(cur)
            continue
        if cur is not None and '=' in s:
            k, v = s.split('=', 1)
            sections[cur][k.strip()] = v.strip()
    return {'sections': sections, 'order': order}


def eval_visible_expr(expr: str, variables: dict[str, int]) -> bool | None:
    """Evaluate simple EFF visibility expressions against persisted switch state.

    Supports `$var == n`, `!=`, `&&`, `||`, parentheses, unary `!`. Returns None
    when evaluation is impossible (unknown variable or unparsable).
    """
    if not expr:
        return True
    tokens = re.findall(r'\$\w+|==|!=|&&|\|\||!|\(|\)|-?\d+|true|false', expr)
    if not tokens:
        return None
    pos = [0]
    unknown = [False]

    def peek():
        return tokens[pos[0]] if pos[0] < len(tokens) else None

    def eat():
        t = peek()
        pos[0] += 1
        return t

    def parse_or():
        v = parse_and()
        while peek() == '||':
            eat()
            r = parse_and()
            v = None if v is None or r is None else bool(v or r)
        return v

    def parse_and():
        v = parse_cmp()
        while peek() == '&&':
            eat()
            r = parse_cmp()
            v = None if v is None or r is None else bool(v and r)
        return v

    def parse_cmp():
        if peek() == '(':
            eat()
            v = parse_or()
            if peek() == ')':
                eat()
            return v
        if peek() == '!':
            eat()
            v = parse_cmp()
            return None if v is None else not v
        tok = eat()
        if tok in ('true', 'false'):
            return tok == 'true'
        if tok and tok.startswith('$'):
            op = eat()
            val = eat()
            if op in ('==', '!=') and val and re.fullmatch(r'-?\d+', val):
                if tok not in variables:
                    unknown[0] = True
                    return None
                res = variables[tok] == int(val)
                return res if op == '==' else not res
            unknown[0] = True
            return None
        if tok and tok.isdigit():
            return bool(int(tok))
        unknown[0] = True
        return None

    try:
        result = parse_or()
    except (IndexError, ValueError, TypeError):
        return None
    if unknown[0]:
        return None
    return result


# ---------------------------------------------------------------------------
# EFMI source side
# ---------------------------------------------------------------------------

#: Both sides are quantised to whole millimetres.  The source vertex buffer and
#: the exported mesh lie in the same axes (a source vertex and its export keep
#: their coordinates), so one key serves both sides.  Blender round-trip error
#: (~1e-6) almost never crosses a 1 mm cell boundary; the vertices a cell does
#: merge are neighbours, which share dominant bones in practice.
_POS_SCALE = 1000.0


def position_keys(arr) -> np.ndarray:
    """Return the ``(n, 3)`` int64 millimetre keys of an ``(n, 3)`` position array."""
    return np.round(np.asarray(arr, dtype=np.float64)[:, :3] * _POS_SCALE).astype(np.int64)


def _quantized_position_records(positions, quantum: float = 1e-5) -> np.ndarray:
    """Return one fixed-width lexical record per quantized position."""
    pos = np.asarray(positions, dtype=np.float64)[:, :3]
    if not len(pos):
        return np.empty(0, dtype='S24')
    quant = np.rint(pos / quantum).astype('<i8')
    flat = np.ascontiguousarray(quant)
    return flat.view('S24').reshape(-1)


def _ordered_triangle_records(positions, tri_indices, quantum: float = 1e-5) -> np.ndarray | None:
    """Return fixed-width corner records with each triangle canonically ordered.

    Triangle identity is independent of winding, vertex rotation, and index
    order.  Corners are quantized to 1e-5 before ordering so exact copies do
    not depend on irrelevant binary noise, while zero-area filtering still uses
    the unquantized positions.  ``None`` means the index count is not a
    multiple of three.
    """
    tri = np.asarray(tri_indices, dtype=np.int64)
    if tri.size % 3:
        return None
    tri = tri.reshape(-1, 3)
    raw_pos = np.asarray(positions, dtype=np.float64)[:, :3]
    if tri.size:
        tri = tri[np.all((tri >= 0) & (tri < len(raw_pos)), axis=1)]
    if not len(raw_pos) or not len(tri):
        return np.empty(0, dtype='S72')
    raw_corners = raw_pos[tri]
    area2 = np.linalg.norm(
        np.cross(raw_corners[:, 1] - raw_corners[:, 0], raw_corners[:, 2] - raw_corners[:, 0]),
        axis=1,
    )
    tri = tri[area2 > 0]
    if not len(tri):
        return np.empty(0, dtype='S72')

    quant = np.rint(raw_pos / quantum).astype(np.int64)
    corners = quant[tri]
    x, y, z = corners[:, :, 0], corners[:, :, 1], corners[:, :, 2]

    def lex_less(i: int, j: int):
        return (
            (x[:, i] < x[:, j])
            | ((x[:, i] == x[:, j]) & (y[:, i] < y[:, j]))
            | ((x[:, i] == x[:, j]) & (y[:, i] == y[:, j]) & (z[:, i] < z[:, j]))
        )

    ab, ac, bc = lex_less(0, 1), lex_less(0, 2), lex_less(1, 2)
    order = np.empty((len(corners), 3), dtype=np.int64)
    order[:] = (0, 1, 2)  # a<b<c
    order[ac & ~bc] = (0, 2, 1)  # a<c<b
    order[~ab & bc & ac] = (1, 0, 2)  # b<a<c
    order[~ab & bc & ~ac] = (1, 2, 0)  # b<c<a
    order[~ac & ab] = (2, 0, 1)  # c<a<b
    order[~ac & ~bc & ~ab] = (2, 1, 0)  # c<b<a
    ordered = np.take_along_axis(corners, order[:, :, None], axis=1)
    flat = np.ascontiguousarray(ordered.astype('<i8', copy=False)).reshape(len(ordered), 9)
    return flat.view('S72').reshape(-1)


def surface_digest(positions, tri_indices) -> frozenset | None:
    """Return the triangles of a surface as order-independent corner-position keys.

    Positions are quantized to 0.01 mm.  Each triangle is represented by its
    three corner positions sorted lexicographically, so the set does not
    depend on vertex order, index order, or triangle winding.  Zero-area
    triangles are dropped because reconstruction drops them.  ``None`` means
    the index count is not a multiple of three.
    """
    records = _ordered_triangle_records(positions, tri_indices)
    if records is None:
        return None
    return frozenset(record.tobytes() for record in np.unique(records))


def same_surface(left, right) -> bool:
    """Return whether two triangle sets (``surface_digest``) draw the same surface."""
    return left is not None and right is not None and bool(left) and left == right


#: Two positions this close are one vertex: the 1e-5 grid of
#: ``surface_digest`` alone splits a vertex whose copies straddle a cell edge
#: (Si Ink Mist C7, the official iris re-encoded with 3e-7 noise: 28 of its
#: 488 triangles changed cell).
SNAP_TOLERANCE = 1e-5


def snap_to_reference(positions, reference, tolerance: float = SNAP_TOLERANCE) -> np.ndarray:
    """Return ``positions`` with each vertex replaced by a ``reference`` vertex
    within ``tolerance`` (Chebyshev distance), when there is one.

    Used only to decide whether a draw is the official surface: a vertex with
    no reference vertex that close keeps its own position, so a real edit
    still makes the surfaces differ.
    """
    pos = np.asarray(positions, dtype=np.float64)[:, :3].copy()
    ref = np.asarray(reference, dtype=np.float64)[:, :3]
    if not len(pos) or not len(ref):
        return pos
    cells: dict[tuple[int, int, int], list[int]] = {}
    for index, cell in enumerate(map(tuple, np.floor(ref / tolerance).astype(np.int64))):
        cells.setdefault(cell, []).append(index)
    steps = [(dx, dy, dz) for dx in (-1, 0, 1) for dy in (-1, 0, 1) for dz in (-1, 0, 1)]
    for row, cell in enumerate(map(tuple, np.floor(pos / tolerance).astype(np.int64))):
        best = None
        best_distance = tolerance
        for dx, dy, dz in steps:
            for index in cells.get((cell[0] + dx, cell[1] + dy, cell[2] + dz), ()):
                distance = float(np.max(np.abs(ref[index] - pos[row])))
                if distance <= best_distance:
                    best, best_distance = index, distance
        if best is not None:
            pos[row] = ref[best]
    return pos


#: Strips the ``_lod<N>`` tail of an official mesh name.
_LOD_FAMILY_RE = re.compile(r'_lod\d+(?:_\d+)?$', re.IGNORECASE)


def read_official_meshes(eff_source: Path | None, eiem) -> list[dict]:
    """Return the official meshes an ``.eff`` source holds, as plain records."""
    meshes: list[dict] = []
    if not eff_source or not (eff_source / 'meshes').is_dir():
        return meshes
    lod_token = re.compile(r'_lod(\d+)', re.IGNORECASE)
    for p in sorted((eff_source / 'meshes').glob('*_lod*.mesh')):
        lm = lod_token.search(p.stem)
        try:
            m = eiem.read_mesh(p)
        except (OSError, ValueError, KeyError, struct.error):
            continue
        meshes.append({
            'file': p.name,
            'name': str(m.get('name') or p.stem),
            'lod': int(lm.group(1)) if lm else 0,
            'index_count': m['index_count'],
            'submeshes': [tuple(sub) for sub in (m.get('submeshes') or [])],
            'bone_paths': [b.rsplit('/', 1)[-1] for b in (m.get('bone_paths') or [])],
            'vertices': np.asarray(m.get('vertices') or [], dtype=np.float64).reshape(-1, 3),
            'indices': np.asarray(m.get('indices') or [], dtype=np.int64),
            'uv_dimensions': uv_dimensions(m.get('uvs'), len(m.get('vertices') or []) // 3),
            'normals': _vertex_array(m.get('normals'), len(m.get('vertices') or []) // 3, 3),
            'tangents': _vertex_array(m.get('tangents'), len(m.get('vertices') or []) // 3, 4),
            'uv0': _vertex_array((m.get('uvs') or [None])[0], len(m.get('vertices') or []) // 3, 2),
        })
    return meshes


def _vertex_array(values, vertex_count: int, width: int):
    """``values`` as a ``(vertex_count, width)`` float array, or ``None``."""
    if not values or not vertex_count or len(values) != vertex_count * width:
        return None
    return np.asarray(values, dtype=np.float64).reshape(vertex_count, width)


def uv_dimensions(uvs, vertex_count: int) -> dict[int, int]:
    """Return ``{UV channel: component count}`` of an EFFMESH ``uvs`` list."""
    out: dict[int, int] = {}
    for channel, values in enumerate(uvs or ()):
        if values and vertex_count and len(values) % vertex_count == 0:
            out[channel] = len(values) // vertex_count
    return out


def merged_skeleton(parsed) -> bool:
    """Return whether the mod's VB2 blend indices are global skeleton slots."""
    return bool(getattr(parsed, 'has_merged_skeleton', False)) or bool(
        parse_merged_skeleton_ranges(parsed)
    )

def draw_key_map(parsed) -> dict[tuple[int, int], tuple]:
    """Return ``{(component id, draw ordinal): unique draw key}``.

    The historical report key ``(cid, first, count)`` is kept whenever it is
    unique.  When several draws share that range (for example the same range
    of two rebound cross-component buffers), the ordinal is appended so their
    geometry and visibility cannot overwrite one another.
    """
    counts: dict[tuple[int, int, int], int] = {}
    for cid, component in parsed.components.items():
        for draw in component.draws:
            base = (cid, int(draw.first), int(draw.count))
            counts[base] = counts.get(base, 0) + 1
    keys: dict[tuple[int, int], tuple] = {}
    for cid, component in parsed.components.items():
        for index, draw in enumerate(component.draws):
            base = (cid, int(draw.first), int(draw.count))
            keys[(cid, index)] = base if counts[base] == 1 else (*base, index)
    return keys


def draw_base_key(key: tuple) -> tuple[int, int, int]:
    """Return the reportable ``(cid, first, count)`` part of a unique draw key."""
    return int(key[0]), int(key[1]), int(key[2])


def draw_label(key: tuple) -> str:
    """Return the compact report label of a unique draw key."""
    cid, first, count = draw_base_key(key)
    label = f'C{cid}:{first}:{count}'
    return label if len(key) == 3 else f'{label}#{key[3]}'


def planned_key(keymap: dict[tuple[int, int], tuple], cid: int, draw) -> tuple:
    """Return the unique source key of a ``PlannedDraw``."""
    index = getattr(draw, 'source_index', None)
    if index is not None and (cid, index) in keymap:
        return keymap[(cid, index)]
    return (cid, int(draw.first), int(draw.count))


def draw_resources(comp, draw) -> tuple[str, str, str]:
    """Return the ``ib``/``vb0``/``vb2`` resource names a draw is bound to.

    A draw may rebind any of them (a buffer of another component, an LOD
    variant); the component's own binding is only the default.
    """
    names = dict(comp.resources or {})
    names.update(draw.resources or {})
    return tuple(str(names.get(key) or '') for key in ('ib', 'vb0', 'vb2'))


def decode_draw_buffers(mod_dir: Path, parsed, comp, draw, cache: dict) -> dict | None:
    """Decode the buffers of ``draw``'s own binding, or ``None`` when they do not decode.

    ``cache`` holds one decode per distinct binding, shared by every caller.
    """
    from studio.pipeline.efmi.buffers import draw_buffer_cache_key
    from studio.pipeline.efmi.buffers import draw_resource_names
    from studio.pipeline.efmi.buffers import load_draw_mesh_buffers

    names = draw_resource_names(comp, draw)
    binding = draw_buffer_cache_key(names)
    if binding not in cache:
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                cache[binding] = load_draw_mesh_buffers(mod_dir, parsed, comp, draw)
        except (OSError, ValueError, KeyError, struct.error):
            cache[binding] = None
    return cache[binding]


def official_matches(
    parsed, official: list[dict], eff_source: Path | None = None, *, profile=None,
) -> dict[int, tuple[dict | None, tuple | None]]:
    """Return ``{component id: (official mesh, matched submesh or None)}``.

    Chosen as the exporter's slot map chooses (``bone_slots.match_components``):
    a whole mesh by exact index count, then a submesh by exact count, lowest
    LOD tier first, with an index count shared by several families settled by
    the families the other components matched. Without a count, require a
    unique native IB match, including the same prefab-scoped aliases as export.
    """
    from studio.pipeline.blender.bone_slots import match_components

    matches = {
        cid: (mesh, sub)
        for cid, (mesh, sub, _slot) in match_components(
            parsed.components, official, pkg_dir=eff_source,
        ).items()
    }
    # Stage-2 targets run before LOD deduplication in the exporter too.
    if profile:
        from studio.pipeline.supplement import _find_official_mesh, extract_supplement
        targets = extract_supplement(profile)['slot_map'].get('component_targets') or {}
        for key, spec in targets.items():
            if not str(key).isdecimal() or int(key) not in matches:
                continue
            if isinstance(spec, str):
                spec = {'official_mesh': spec}
            if not isinstance(spec, dict):
                continue
            mesh = _find_official_mesh(official, spec.get('official_mesh', ''))
            if mesh is not None:
                slot = int(spec.get('submesh') or 0)
                subs = mesh.get('submeshes') or []
                sub = subs[slot] if len(subs) > 1 and 0 <= slot < len(subs) else None
                matches[int(key)] = mesh, sub
    return matches


def lod_tier_duplicate_components(parsed, matches) -> dict[int, int]:
    """Return ``{component id: kept LOD}`` for the components the export drops as reduced-LOD tiers.

    The exporter's slot map rule (``bone_slots.lod_tier_duplicates``): a
    component whose family another component matches at a lower LOD is
    dropped, and the lower tier is expanded over every LOD.  The game shows
    the dropped component's draws only while the reduced LOD is active, so
    they are no part of what the export must reproduce.  A CPU-posed
    component outside the merged ranges has no slot map entry and takes no
    part, as in the exporter.
    """
    from studio.pipeline.blender.bone_slots import lod_tier_duplicates
    from studio.pipeline.blender.bone_slots import mesh_family

    ranges = parse_merged_skeleton_ranges(parsed)
    return lod_tier_duplicates({
        cid: (mesh_family(mesh), int(mesh['lod']))
        for cid, (mesh, _sub) in matches.items()
        if mesh is not None
        and not (ranges and cid not in ranges and getattr(parsed.components[cid], 'cpu_posed', False))
    })


def official_surface(mesh: dict, sub: tuple | None) -> frozenset | None:
    """Return the triangles of an official mesh, or of one matched submesh of it."""
    return surface_digest(mesh['vertices'], official_sub_indices(mesh, sub))


def official_sub_indices(mesh: dict, sub: tuple | None) -> np.ndarray:
    """Return the indices of an official mesh, or of one matched submesh of it."""
    indices = mesh['indices']
    if sub is not None:
        indices = indices[int(sub[1]):int(sub[1]) + int(sub[2])]
    return indices


def lod0_palette(mesh: dict, official: list[dict]) -> list[str]:
    """Return ``mesh``'s palette in the order of its family's LOD0.

    A hash may match a higher LOD that orders the same bones differently; the
    LOD0 order is the one mod authors skin against.
    """
    if mesh['lod'] != 0:
        family = _LOD_FAMILY_RE.sub('', mesh['name'])
        lod0 = next(
            (m for m in official
             if m['lod'] == 0 and _LOD_FAMILY_RE.sub('', m['name']) == family),
            None,
        )
        if lod0 is not None and sorted(lod0['bone_paths']) == sorted(mesh['bone_paths']):
            return list(lod0['bone_paths'])
    return list(mesh['bone_paths'])


def merged_slot_table(parsed, eff_source: Path | None, eiem, *, official=None, matches=None) -> tuple[dict[int, str], list[str]]:
    """Return ``({global bone slot: bone leaf}, warnings)`` for a merged-skeleton mod.

    A merged-skeleton mod stores *global* slots in VB2: the INI declares each
    component's range (``parse_merged_skeleton_ranges``) and the mod loader
    copies the palette of the component's official mesh into it.  The table is
    built the same way, so a VB2 value is looked up as is.
    """
    ranges = parse_merged_skeleton_ranges(parsed)
    if not ranges:
        return {}, []
    if official is None:
        official = read_official_meshes(eff_source, eiem)
    if not official:
        return {}, ['merged skeleton: no official mesh readable, bone slots unresolved']
    table: dict[int, str] = {}
    warnings: list[str] = []
    owner: dict[int, int] = {}
    conflicts: set[int] = set()
    if matches is None:
        matches = official_matches(parsed, official, eff_source)
    for cid, (offset, count) in sorted(ranges.items()):
        if cid not in parsed.components:
            continue
        mesh, _sub = matches[cid]
        if mesh is None:
            warnings.append(f'merged skeleton: C{cid} matches no official mesh, its slots are unresolved')
            continue
        leaves = lod0_palette(mesh, official)
        if len(leaves) < count:
            warnings.append(
                f'merged skeleton: C{cid} palette has {len(leaves)} bones, '
                f'fewer than its {count} declared slots'
            )
        for local, leaf in enumerate(leaves[:count]):
            slot = offset + local
            if slot in owner and owner[slot] != cid:
                conflicts.add(slot)
                warnings.append(
                    f'merged skeleton: slot {slot} is declared by both C{owner[slot]} and C{cid}, unresolved'
                )
                continue
            owner.setdefault(slot, cid)
            table[slot] = leaf
    for slot in conflicts:
        table.pop(slot, None)
    return table, warnings


def load_efmi_side(
    mod_dir: Path,
    eff_source: Path | None,
    eiem,
    *,
    profile: dict | None = None,
):
    """Decode source geometry positions and bone assignments independent of the
    pipeline's own slot map.

    The position key is the same millimetre key the exported side uses
    (``position_keys``).  A merged-skeleton mod's VB2 holds global slots, looked
    up in ``merged_slot_table`` as is, with no offset added.  Otherwise a draw's
    VB2 holds an index local to its component's palette, shifted by that
    component's offset (``resolve_draw_bone_offset``; ``reconstruct``'s rule).
    """
    import studio.pipeline.efmi.parser as emr

    if profile is None:
        from studio.core.characters import load_mod_profile
        profile, _ = load_mod_profile(None, mod_dir)

    # The parser prints progress notes of its own; they are not part of a report.
    with contextlib.redirect_stdout(io.StringIO()):
        parsed = emr.parse_mod(mod_dir, profile=profile)

    # position key -> [(dominant bone leaf, dominant weight, component id)]
    pos_bone: dict[tuple, list[tuple[str, float]]] = {}
    comp_info: dict[int, dict] = {}
    warnings: list[str] = []

    official = read_official_meshes(eff_source, eiem)
    matched = official_matches(parsed, official, eff_source, profile=profile)
    lod_tiers = lod_tier_duplicate_components(parsed, matched)
    palettes: dict[int, list[str]] = {}       # component id -> palette
    for cid, comp in sorted(parsed.components.items()):
        if not comp.draws:
            continue
        mesh, _sub = matched[cid]
        if mesh is not None:
            palettes[cid] = lod0_palette(mesh, official)
    merged = merged_skeleton(parsed)
    table: dict[int, str] = {}
    if merged:
        table, warnings = merged_slot_table(parsed, eff_source, eiem, official=official, matches=matched)
    else:
        # ``reconstruct`` shifts a draw's VB2 by the offset of the component
        # its VB2 came from (``resolve_draw_bone_offset``); the exporter's slot
        # map then places that component's palette at its own offset.
        for cid, palette in palettes.items():
            offset = int(getattr(parsed.components[cid], 'bone_index_offset', 0) or 0)
            for local, leaf in enumerate(palette):
                table[offset + local] = leaf

    draw_splits: dict[tuple, tuple[int, int]] = {}
    # UV channels each draw's VB1 carries, numbered as the export must write them.
    draw_uv_channels: dict[tuple, dict[int, int]] = {}
    draw_uv_corners = {}
    # One digest of each draw's triangle set (``surface_digest`` order-free).
    draw_surface_hashes: dict[tuple, str] = {}
    passthrough_draws: set[tuple] = set()
    draw_position_keys: dict[tuple, set[tuple[int, int, int]]] = {}
    keymap = draw_key_map(parsed)
    cache: dict[tuple, dict | None] = {}
    for cid, comp in sorted(parsed.components.items()):
        if not comp.draws or getattr(comp, 'cpu_posed', False):
            continue
        mesh = matched.get(cid, (None, None))[0]
        official_uvs = mesh.get('uv_dimensions', {}) if mesh else {}
        comp_info[cid] = {
            'match_index_count': comp.match_index_count,
            'hash': comp.hash,
            'official_mesh': mesh['file'] if mesh else None,
            'official_lod': mesh['lod'] if mesh else None,
            'palette_size': len(palettes.get(cid, [])),
            'draws': len(comp.draws),
            'lod_tier_of_lod': lod_tiers.get(cid),
        }
        if cid in lod_tiers:
            # The export drops a reduced-LOD tier and shows the family's lower
            # tier at every LOD; this component's draws are not its source.
            continue
        for draw_index, draw in enumerate(comp.draws):
            draw_key = keymap[(cid, draw_index)]
            buffers = decode_draw_buffers(mod_dir, parsed, comp, draw, cache)
            if buffers is None:
                warnings.append(f'C{cid}: buffer decode failed')
                continue
            try:
                ib = buffers['ib']
                pos = buffers['positions']
                weights = buffers['weights']
                blend = buffers['blend_indices']
            except (KeyError, TypeError):
                continue
            first, count = int(draw.first), int(draw.count)
            if first + count > len(ib):
                count = len(ib) - first
            if count <= 0:
                continue
            tri_idx = np.asarray(ib[first:first + count], dtype=np.uint64)
            uniq = np.unique(tri_idx)
            uniq = uniq[(uniq >= 0) & (uniq < len(pos))]
            if not len(uniq):
                continue
            keys = position_keys(pos[uniq])
            draw_position_keys[draw_key] = {tuple(row) for row in keys}
            draw_splits[draw_key] = (
                len(uniq), len(np.unique(np.round(pos[uniq].astype(np.float64), 5), axis=0)),
            )
            draw_uv_channels[draw_key] = source_uv_channels(buffers, official_uvs)
            if (draw.texture_refs or comp.texture_refs) and not draw.inverse_atlas_uv:
                corners = _uv_corners(pos, buffers.get('uv'), tri_idx)
                if corners is not None:
                    draw_uv_corners[draw_key] = corners
            records = _ordered_triangle_records(pos, tri_idx)
            if records is not None and len(records):
                draw_surface_hashes[draw_key] = hashlib.sha256(np.unique(records).tobytes()).hexdigest()
            # A draw whose triangles are the official mesh's own is geometrically
            # unmodified.  Whether the official mesh covers it depends on
            # whether the export carries a replacement Part; the checks decide.
            mesh, sub = matched.get(cid, (None, None))
            if mesh is not None and count == len(official_sub_indices(mesh, sub)):
                want = official_surface(mesh, sub)
                same = same_surface(surface_digest(pos, tri_idx), want)
                if not same:
                    snapped = np.asarray(pos, dtype=np.float64)[:, :3].copy()
                    snapped[uniq] = snap_to_reference(snapped[uniq], mesh['vertices'])
                    same = same_surface(surface_digest(snapped, tri_idx), want)
                if same:
                    passthrough_draws.add(draw_key)
            if not len(weights) or weights.shape[1] == 0:
                # A static mesh has no dominant-bone truth to compare.  Its
                # vertices are already in ``draw_position_keys`` for coverage.
                continue
            w = weights[uniq]
            dom = w.argmax(axis=1)
            slots = blend[uniq][np.arange(len(uniq)), dom].astype(np.int64)
            if not merged:
                # The same rule reconstruct applies to a non-merged mod.  A
                # merged mod's VB2 already holds global slots and is used as is.
                slots = slots + resolve_draw_bone_offset(comp, draw, parsed.components)
            for key, slot, row in zip(map(tuple, keys), slots, range(len(uniq))):
                leaf = table.get(int(slot), f'OOB{int(slot)}')
                pos_bone.setdefault(key, []).append((leaf, float(w[row, dom[row]]), cid))
    return {
        'parsed': parsed,
        'mod_dir': mod_dir,
        'pos_bone': pos_bone,
        'comp_info': comp_info,
        'warnings': warnings,
        'merged_skeleton': merged,
        'official': official,
        'draw_splits': draw_splits,
        'draw_uv_channels': draw_uv_channels,
        'draw_uv_corners': draw_uv_corners,
        'passthrough_draws': passthrough_draws,
        'draw_position_keys': draw_position_keys,
        'draw_surface_hashes': draw_surface_hashes,
        'lod_tier_duplicates': lod_tiers,
    }

# ---------------------------------------------------------------------------
# Exported package side
# ---------------------------------------------------------------------------

def load_export_side(pkg_dir: Path, eiem):
    ini_file = pkg_dir / 'mod.ini'
    if not ini_file.is_file():
        ini_file = pkg_dir / 'mod.ini.off'  # library-disabled packages
    ini = parse_export_ini(ini_file)
    sections = ini['sections']

    persist: dict[str, int] = {}
    for sec_name, kv in sections.items():
        if sec_name.lower() == 'constants':
            for k, v in kv.items():
                m = re.fullmatch(r'persist\s+(\$\w+)', k)
                if m:
                    try:
                        persist[m.group(1)] = int(v)
                    except ValueError:
                        pass
    # Format-3 exports carry the runtime default in ``[Parameter_*]``; the
    # ``persist=true`` line there is a flag, not the value.  ``[Constants]``
    # ``persist $x = n`` remains accepted for older hand-written packages.
    for sec_name, kv in sections.items():
        if not sec_name.startswith('Parameter'):
            continue
        variable = kv.get('variable', '')
        if variable.startswith('$'):
            try:
                persist[variable] = int(kv.get('default', ''))
            except ValueError:
                pass

    parts = []
    for name in ini['order']:
        if not name.startswith('Part'):
            continue
        kv = sections[name]
        mesh_ref = kv.get('mesh', '')
        mesh_sec = sections.get(mesh_ref, {})
        mesh_path = mesh_sec.get('path', '')
        visible_expr = kv.get('visible', '')
        parts.append({
            'part': name,
            'mesh_ref': mesh_ref,
            'mesh_path': mesh_path,
            'visible_expr': visible_expr,
            'visible_default': eval_visible_expr(visible_expr, persist),
            'material': kv.get('material', ''),
            'target': kv.get('target.asset') or kv.get('target', ''),
        })

    meshes = []
    for part in parts:
        mp = pkg_dir / part['mesh_path'] if part['mesh_path'] else None
        if mp is None or not mp.is_file():
            continue
        try:
            m = eiem.read_format3_mesh_resource(mp)
        except (OSError, ValueError, KeyError, struct.error) as exc:
            meshes.append({'part': part['part'], 'error': str(exc)})
            continue
        vtx = np.asarray(m['vertices'][: m['vertex_count'] * 3], dtype=np.float32).reshape((-1, 3))
        skin = m['skin']
        bone_paths = [p.rsplit('/', 1)[-1] for p in (m.get('bone_paths') or [])]
        dom_leaf = []
        dom_weight = []
        for rec in skin[: len(vtx)]:
            ws, idxs = rec[0], rec[1]
            k = int(np.argmax(ws))
            bi = idxs[k]
            leaf = bone_paths[bi] if 0 <= bi < len(bone_paths) else f'OOB{bi}'
            dom_leaf.append(leaf)
            dom_weight.append(float(ws[k]))
        meshes.append({
            'part': part['part'],
            'visible_default': part['visible_default'],
            'visible_expr': part['visible_expr'],
            'vertex_count': int(m['vertex_count']),
            'positions': vtx,
            'dom_leaf': dom_leaf,
            'dom_weight': dom_weight,
            'bone_paths': bone_paths,
            'bone_sources': m.get('bone_sources') or [],
            'index_count': int(m['index_count']),
            'indices': np.asarray(m.get('indices') or [], dtype=np.int64),
            'surface': surface_digest(vtx, m.get('indices') or []),
            'uv_dimensions': uv_dimensions(m.get('uvs'), int(m['vertex_count'])),
            'normals': _vertex_array(m.get('normals'), int(m['vertex_count']), 3),
            'uv0': _vertex_array((m.get('uvs') or [None])[0], int(m['vertex_count']), 2),
            'file': part['mesh_path'],
        })

    textures = []
    for name in ini['order']:
        kv = sections[name]
        if 'dds' in kv and name.startswith('Texture'):
            textures.append({'section': name, 'dds': kv['dds'], 'source_asset': kv.get('source.asset', '')})

    return {'parts': parts, 'meshes': meshes, 'textures': textures, 'persist': persist, 'ini': ini}


# ---------------------------------------------------------------------------
# Checks
# ---------------------------------------------------------------------------


def mirror_leaf_name(leaf: str) -> str:
    """Return ``leaf`` with its side letter swapped (``Bip001_L_Calf`` <-> ``Bip001_R_Calf``).

    A diagnostic only: it names the bone a vertex would be skinned to if the
    export had mirrored the model, which tells a side swap from any other
    bone error.  It is not what the bone comparison expects (see
    ``check_bone_roundtrip``).
    """
    def repl(m):
        return 'R' if m.group(0) == 'L' else 'L'
    out = re.sub(r'(?<=[_\s])L(?=_|)', 'R', leaf)
    out = re.sub(r'(?<=[_\s])R(?=_|)', 'L', out) if out == leaf else out
    if out == leaf:
        if '_L' in leaf:
            out = leaf.replace('_L', '_R', 1)
        elif '_R' in leaf:
            out = leaf.replace('_R', '_L', 1)
    return out


def check_bone_roundtrip(efmi, export, sample_per_mesh=3000):
    """Per-vertex dominant bone comparison joined by the position key.

    Both sides are keyed by ``position_keys``; a vertex matches when the
    exported mesh skins it to the same bone the source buffer gives the
    highest weight.  A side swap is a mismatch like any other: the source and
    the export lie in the same axes, so no bone is expected to change side.
    How many of the mismatches *would* pass under a mirror is reported as
    ``mirror_compatible`` for diagnosis only.
    """
    pos_bone = efmi['pos_bone']
    if not pos_bone:
        return {'status': 'skip', 'reason': 'no source bone data'}
    per_mesh = []
    total_cmp = total_match = total_unmatched_pos = 0
    mismatches: dict[tuple[str, str], int] = {}
    mirrored = 0
    for mesh in export['meshes']:
        if 'positions' not in mesh or not len(mesh['positions']):
            continue
        keys = position_keys(mesh['positions'])
        n = len(keys)
        step = max(1, n // sample_per_mesh)
        cmp_n = match = unmatched = 0
        mismatch_examples = []
        for i in range(0, n, step):
            src = pos_bone.get(tuple(keys[i]))
            if not src:
                unmatched += 1
                continue
            # dominant source bone = highest weight entry
            src_dom = max(src, key=lambda it: it[1])[0]
            cmp_n += 1
            got = mesh['dom_leaf'][i]
            if src_dom == got:
                match += 1
                continue
            if mirror_leaf_name(src_dom) == got:
                mirrored += 1
            mismatches[(src_dom, got)] = mismatches.get((src_dom, got), 0) + 1
            if len(mismatch_examples) < 3:
                mismatch_examples.append(f'{got}<-{src_dom}')
        total_cmp += cmp_n
        total_match += match
        total_unmatched_pos += unmatched
        rate = (match / cmp_n) if cmp_n else None
        per_mesh.append({
            'part': mesh['part'],
            'compared': cmp_n,
            'matched': match,
            'match_rate': round(rate, 4) if rate is not None else None,
            'unmatched_positions': unmatched,
            'examples': mismatch_examples,
        })
    overall = (total_match / total_cmp) if total_cmp else None
    worst = sorted((p for p in per_mesh if p['match_rate'] is not None and p['compared'] > 20),
                   key=lambda p: p['match_rate'])[:8]
    status = 'ok'
    if overall is not None and overall < 0.9:
        status = 'fail'
    elif overall is not None and overall < 0.97:
        status = 'warn'
    return {
        'status': status,
        'overall_match_rate': round(overall, 4) if overall is not None else None,
        'compared': total_cmp,
        'unmatched_positions': total_unmatched_pos,
        # Diagnostic: mismatches that a mirrored export would explain.  Not
        # part of the pass condition.
        'mirror_compatible': mirrored,
        'mismatched_bones': sum(mismatches.values()),
        'mismatches': [
            {'source_bone': source, 'export_bone': got, 'vertices': count}
            for (source, got), count in sorted(mismatches.items(), key=lambda row: -row[1])[:12]
        ],
        'worst_meshes': worst,
    }


def check_coverage(efmi, export, voxel=0.02):
    """Compare where the source draws geometry with where the export does.

    Both sides are reduced to voxels derived from the same millimetre position
    key (``position_keys``), independent of switch visibility.  Only a source
    draw whose triangles are exactly the official mesh *and which the export
    does not carry* is covered by the official mesh left in place; its voxels
    are reported as ``passthrough_voxels`` and excluded from the missing-ratio
    denominator.
    """
    pos_bone = efmi['pos_bone']
    if not (pos_bone or efmi.get('draw_position_keys')) or not export['meshes']:
        return {'status': 'skip', 'reason': 'insufficient data'}

    def voxel_of(key) -> tuple[int, int, int]:
        # keys are millimetres; floor division is the voxel they fall in
        return tuple(int(value // (_POS_SCALE * voxel)) for value in key)

    passthrough = efmi.get('passthrough_draws') or set()
    parsed = efmi.get('parsed')
    if parsed is not None:
        identities = source_draw_identities(parsed)
        exported_keys = canonical_part_keys(
            (part['part'] for part in export['parts']), parsed,
            {part['part']: part.get('mesh_ref', '') for part in export['parts']},
        )
        # Only an unmodified draw the export does not carry is covered by the
        # official mesh left in place.  When the export does carry a Part for
        # the draw, that Part replaces the official mesh and must be checked.
        passthrough = {
            draw for draw in passthrough
            if identities.get(draw) not in exported_keys
        }
    src_vox: set[tuple[int, int, int]] = set()
    passed_vox: set[tuple[int, int, int]] = set()
    draw_keys = efmi.get('draw_position_keys') or {}
    if draw_keys:
        for draw, keys in draw_keys.items():
            target = passed_vox if draw in passthrough else src_vox
            for key in keys:
                target.add(voxel_of(key))
    else:
        # Compatibility with a caller that built ``efmi`` itself: without
        # per-draw keys the passthrough draws cannot be separated out.
        for key in pos_bone:
            src_vox.add(voxel_of(key))

    exp_vox: set[tuple[int, int, int]] = set()
    hidden_parts = 0
    for mesh in export['meshes']:
        if mesh.get('visible_default') is False:
            hidden_parts += 1
        # Coverage is visibility-agnostic: switch_alignment decides whether a
        # Part is shown in the right states.  Here a converted mesh counts as
        # present wherever it is keyed, even when its default state hides it.
        pos = mesh.get('positions')
        if pos is None or not len(pos):
            continue
        keys = position_keys(pos)
        for key in keys[::max(1, len(keys) // 20000)]:
            exp_vox.add(voxel_of(key))

    missing = src_vox - exp_vox
    extra = exp_vox - src_vox
    missing_ratio = len(missing) / max(1, len(src_vox))
    # where are the missing voxels? height histogram gives arms/legs/head hints
    zs = sorted(z * voxel for _, _, z in sorted(missing)) if missing else []
    zmin = round(min(zs), 2) if zs else None
    zmax = round(max(zs), 2) if zs else None
    status = 'ok'
    if missing_ratio > 0.15:
        status = 'fail'
    elif missing_ratio > 0.05:
        status = 'warn'
    return {
        'status': status,
        'source_voxels': len(src_vox),
        'export_voxels': len(exp_vox),
        'missing_voxels': len(missing),
        'missing_ratio': round(missing_ratio, 4),
        'extra_voxels': len(extra),
        'missing_z_range': [zmin, zmax],
        'hidden_parts': hidden_parts,
        # Voxels occupied only by source draws that redraw official geometry;
        # the game keeps the official mesh for those, so they are covered.
        'passthrough_voxels': len(passed_vox),
    }


_COLOUR_SLOTS = frozenset({'_BaseMap', '_MainTex', '_EmissionMap', '_EmissiveTex', '_EmissionTex'})
_DATA_SLOTS = frozenset({'_BumpMap', '_NormalMap', '_SplitNormalMap', '_MetallicGlossMap'})
#: DXGI BC4/BC5/R8G8 formats: at most two channels.
_TWO_CHANNEL_DXGI = frozenset({49, 50, 51, 52, 80, 81, 83, 84})


def check_textures(pkg_dir: Path, export, efmi):
    from studio.pipeline.efmi.dds_files import dds_dxgi_format
    from studio.pipeline.efmi.dds_files import resolve_case_folded
    from studio.pipeline.efmi.texture_heuristics import TextureKindInference
    helper = TextureKindInference(pkg_dir, {})
    dark = []
    missing_files = []
    sampled = 0
    # Only a base map is expected to carry visible colour: emission maps,
    # masks and light maps are black or near-black by design.
    base_sections = {
        value
        for name, kv in ((export.get('ini') or {}).get('sections') or {}).items()
        if name.startswith('Material')
        for key, value in kv.items()
        if key in ('texture._BaseMap', 'texture._MainTex')
    }
    for tex in export['textures']:
        p = pkg_dir / tex['dds']
        if not p.is_file():
            missing_files.append(tex['dds'])
            continue
        if tex['section'] not in base_sections:
            continue
        stats = helper.sample_dds_rgb_stats(p)
        if stats is None:
            continue
        sampled += 1
        rgb_mean_max, nonzero_ratio, alpha_mean, trans_alpha = stats
        name = tex['dds']
        if nonzero_ratio < 0.02:
            dark.append({'texture': name, 'nonzero_ratio': round(nonzero_ratio, 4), 'asset': tex['source_asset']})
        elif rgb_mean_max < 0.08 and alpha_mean > 0.9:
            dark.append({'texture': name, 'rgb_mean_max': round(rgb_mean_max, 4), 'asset': tex['source_asset']})
    # Every ``texture.<slot>=`` a Material binds must name a Texture section
    # with a file.  (The old count of "source .dds resources vs exported
    # Texture sections" compared a resource pool with official donor textures
    # and warned on every package; it is gone.)
    sections = (export.get('ini') or {}).get('sections') or {}
    dangling = []
    bindings = 0
    # The runtime decodes a DDS by ``linear=`` (the Texture2D colour space);
    # the EFMI source decoded it by the format the file declares.
    from studio.pipeline.efmi.package_ini import dds_declared_linear
    colorspace = []
    for name, kv in sections.items():
        if not name.startswith('Texture') or not kv.get('dds') or 'linear' not in kv:
            continue
        declared = dds_declared_linear(pkg_dir / kv['dds'])
        if declared is not None and declared != (kv['linear'] == 'true'):
            colorspace.append({'texture': name, 'dds': kv['dds'], 'linear': kv['linear']})
    # One texture in a colour slot and a data slot of the same material is
    # one binding classified twice (Kay Sugar Rush hair: the diffuse as
    # ``_MetallicGlossMap``); a two-channel BC4/BC5 map in a colour slot is a
    # normal or mask map in the wrong place.
    cross_kind = []
    two_channel = []
    for name, kv in sections.items():
        if not name.startswith('Material'):
            continue
        slots_by_texture: dict[str, set[str]] = {}
        for key, value in kv.items():
            if not key.startswith('texture.'):
                continue
            bindings += 1
            tex = sections.get(value)
            if tex is None or not tex.get('dds'):
                dangling.append({'material': name, 'slot': key, 'texture': value})
                continue
            slot = key[len('texture.'):]
            slots_by_texture.setdefault(value, set()).add(slot)
            if slot in _COLOUR_SLOTS and dds_dxgi_format(pkg_dir / tex['dds']) in _TWO_CHANNEL_DXGI:
                two_channel.append({'material': name, 'slot': slot, 'texture': value})
        for value, slots in slots_by_texture.items():
            if slots & _COLOUR_SLOTS and slots & _DATA_SLOTS:
                cross_kind.append({'material': name, 'texture': value, 'slots': sorted(slots)})
    # EFF v2.0.23+ rejects BC5/BC7 DDS whose base side is below four pixels
    # (``[MOD-DDS-SOURCE-FALLBACK]``); the exporter must write RGBA8 instead.
    # EFF v2.0.34+ emits ``[MOD-DDS-WARNING]`` when a single-mip DDS carries
    # >= 32 MiB of encoded pixel data (``WarnLargeSingleMip``).
    narrow_bc = []
    large_single_mip = []
    checked_dds_paths: set[str] = set()
    texture_candidates: list[tuple[str, str]] = []
    for name, kv in sections.items():
        if name.startswith('Texture') and kv.get('dds'):
            texture_candidates.append((name, kv['dds']))
    for tex in export.get('textures') or ():
        dds = tex.get('dds')
        if dds:
            texture_candidates.append((tex.get('section') or dds, dds))
    for name, dds in texture_candidates:
        dds_key = dds.replace('\\', '/').casefold()
        if dds_key in checked_dds_paths:
            continue
        checked_dds_paths.add(dds_key)
        path = pkg_dir / dds
        if not path.is_file():
            continue
        try:
            file_size = path.stat().st_size
            with path.open('rb') as stream:
                hdr = stream.read(148)
        except OSError:
            continue
        if len(hdr) < 128 or hdr[:4] != b'DDS ':
            continue
        height, width = struct.unpack_from('<II', hdr, 12)
        mips = struct.unpack_from('<I', hdr, 28)[0] or 1
        pf_flags = struct.unpack_from('<I', hdr, 80)[0]
        fourcc = hdr[84:88]
        header_bytes = (
            148 if ((pf_flags & 4) and fourcc == b'DX10' and len(hdr) >= 148)
            else 128
        )
        encoded_bytes = max(0, file_size - header_bytes)
        if mips == 1 and encoded_bytes >= _LARGE_SINGLE_MIP_DDS_BYTES:
            large_single_mip.append({
                'texture': name,
                'dds': dds,
                'width': int(width),
                'height': int(height),
                'mips': int(mips),
                'encoded_bytes': int(encoded_bytes),
                'reason': 'largeSingleMip',
            })
        if width == 0 or height == 0 or (width >= 4 and height >= 4):
            continue
        narrow_bc_format = fourcc in (b'ATI2', b'BC5U', b'BC5S')
        if fourcc == b'DX10' and len(hdr) >= 148:
            dxgi_fmt = struct.unpack_from('<I', hdr, 128)[0]
            narrow_bc_format = dxgi_fmt in (83, 84, 98, 99)
        if narrow_bc_format:
            narrow_bc.append({
                'texture': name, 'dds': dds,
                'width': int(width), 'height': int(height),
            })
    # The draws' own textures that the source package does not ship: the
    # export cannot carry them, so the Parts fall back to the donor material.
    source_bound = set()
    source_missing = set()
    parsed = efmi.get('parsed')
    mod_dir = efmi.get('mod_dir')
    if parsed is not None and mod_dir is not None:
        for comp in parsed.components.values():
            names = list((comp.texture_refs or {}).values())
            for draw in comp.draws:
                names.extend((draw.texture_refs or {}).values())
            for res_name in names:
                res = parsed.resources.get(res_name)
                filename = getattr(res, 'normalized_filename', None)
                if not filename:
                    continue
                source_bound.add(filename)
                # The exporter, like 3DMigoto on Windows, accepts a file that
                # differs from the INI spelling only in letter case.
                if resolve_case_folded(Path(mod_dir) / filename) is None:
                    source_missing.add(filename)
    # A source that ships no texture file at all is a stripped package (the
    # sample library: INIs and buffers only).  That is one fact about the
    # source, said once as a note, not a per-texture shortfall of the export;
    # a source that ships some textures and misses others still warns.
    ships_no_textures = bool(source_missing) and source_missing == source_bound and not any(
        path.suffix.casefold() == '.dds' for path in Path(mod_dir).rglob('*')
    )
    status = 'ok'
    if (
        missing_files or dangling or colorspace or cross_kind or two_channel
        or narrow_bc
    ):
        status = 'fail'
    elif (source_missing and not ships_no_textures) or large_single_mip:
        status = 'warn'
    return {
        'status': status,
        'note': (
            'the source package ships no texture files; every Part keeps its donor textures'
            if ships_no_textures else ''
        ),
        'exported_textures': len(export['textures']),
        'material_texture_bindings': bindings,
        'dangling_bindings': dangling[:8],
        'missing_files': missing_files[:8],
        'colorspace_mismatch': len(colorspace),
        'colorspace_examples': colorspace[:8],
        'cross_kind_bindings': cross_kind[:8],
        'two_channel_colour_bindings': two_channel[:8],
        'narrow_bc_textures': narrow_bc[:8],
        'large_single_mip_dds': large_single_mip[:8],
        'source_bound_textures': len(source_bound),
        'source_missing_textures': len(source_missing),
        'source_missing_examples': sorted(source_missing)[:8],
        'sampled': sampled,
        'dark_or_flat': dark[:8],
    }


_LARGE_SINGLE_MIP_DDS_BYTES = 32 * 1024 * 1024
_V3_RULE_SECTION_PREFIXES = ('Spring', 'Interact', 'Audio', 'ChainDriver',
                              'RigProfile', 'Variant', 'Stage', 'ActorSlot',
                              'ActorPrefab', 'ActorPool', 'Contact', 'Anchor')
_UI_LAYOUT_TYPES = frozenset({'group', 'row', 'tabs', 'tab'})
_EFF_BOOL_TRUE = frozenset({'true', '1'})
_EFF_BOOL_FALSE = frozenset({'false', '0'})
_EFF_BONE_POSE_PHASES = frozenset({'', 'auto', 'pre_cloth', 'pre', 'post_cloth', 'post', 'both'})
_EFF_EXPR_FUNCTIONS = frozenset({'abs', 'sqrt', 'min', 'max', 'clamp', 'lerp', 'smoothstep'})
_EFF_RESERVED_LOCALS = frozenset({
    'true', 'false', 'if', 'else', 'elseif', 'endif', 'let', 'call',
    'play', 'pause', 'stop', *_EFF_EXPR_FUNCTIONS,
})
_EFF_FUNC_CALL_RE = re.compile(r'\b(abs|sqrt|min|max|clamp|lerp|smoothstep)\s*\(')


def _is_valid_eff_bone_path(path: str) -> bool:
    """Mirror ``EiemAuthorBoneAnimation::ValidPath`` from EFF v2.0.37."""
    if (
        not path
        or path.startswith('/')
        or path.endswith('/')
        or '\\' in path
        or '//' in path
        or '\x00' in path
        or '\r' in path
        or '\n' in path
    ):
        return False
    return all(part and part not in ('.', '..') for part in path.split('/'))


def _parse_eff_bool(raw: str) -> bool | None:
    low = str(raw).strip().lower()
    if low in _EFF_BOOL_TRUE:
        return True
    if low in _EFF_BOOL_FALSE:
        return False
    return None


def _inline_rule_body(lines: list[str]) -> list[str]:
    """Return a Rule/UI section's logical lines with continuation joins."""
    out: list[str] = []
    for raw in lines:
        line = raw.rstrip()
        stripped = line.strip()
        if not stripped or stripped.startswith((';', '#')):
            continue
        if line.startswith((' ', '\t')) and out:
            out[-1] = out[-1] + '\n' + stripped
        else:
            out.append(stripped)
    return out


def check_ini_rules(pkg_dir: Path) -> dict:
    """Validate ``[Rule*]``/``[Spring*]``/``[Interact*]``/``[UI*]`` sections."""
    from studio.pipeline.efmi.ini_parser import parse_ini

    pkg_dir = Path(pkg_dir)
    ini_path = pkg_dir / 'mod.ini'
    if not ini_path.is_file():
        ini_path = pkg_dir / 'mod.ini.off'
    if not ini_path.is_file():
        return {'status': 'skip', 'reason': 'no mod.ini'}
    _pre, parsed_sections = parse_ini(ini_path)
    sections = {section.name: section for section in parsed_sections}
    rule_like = [
        name for name, sec in sections.items()
        if name.startswith(('Rule', 'Transition', 'Spring', 'Interact', 'UI',
                            'Parameter', 'Dissolve', 'CharacterSurface',
                            'ClothProfile'))
        or (name.startswith('Animation') and any(k.startswith('parent_bone.') for k in sec.kv))
        or (name.startswith('Skeleton') and 'mount_bone' in sec.kv)
    ]
    has_checkable_sections = any(
        name.startswith(('Rule', 'Transition', 'Spring', 'Interact', 'UI',
                         'ClothProfile', 'Dissolve', 'CharacterSurface'))
        or (name.startswith('Animation') and any(k.startswith('parent_bone.') for k in sec.kv))
        or (name.startswith('Skeleton') and 'mount_bone' in sec.kv)
        for name, sec in sections.items()
    )
    if not has_checkable_sections:
        return {'status': 'skip', 'reason': 'no INI rule sections'}
    mod = sections.get('Mod')
    mod_kv = mod.kv if mod else {}
    mod_type = (mod_kv.get('type') or '').strip()
    try:
        script_version = int((mod_kv.get('script_version') or '0').strip() or 0)
    except ValueError:
        script_version = 0
    failures: list[str] = []
    # Declared variables: Constants + Parameter/Spring declarations.
    declared_vars: set[str] = set()
    constants = sections.get('Constants')
    if constants is not None:
        for raw in constants.lines:
            text = raw.partition(';')[0].strip()
            m = re.match(r'^(?:global\s+)?(?:persist\s+)?(\$[\w\\]+)\s*=', text)
            if m:
                declared_vars.add(m.group(1).casefold())
    params: dict[str, dict[str, str]] = {}
    param_by_var: dict[str, tuple[str, dict[str, str]]] = {}
    for name, section in sections.items():
        if name.startswith('Parameter'):
            variable = (section.kv.get('variable') or '').strip()
            if variable.startswith('$'):
                declared_vars.add(variable.casefold())
                param_by_var[variable.casefold()] = (name, section.kv)
            params[name] = section.kv
        if name.startswith('Spring'):
            variable = (section.kv.get('variable') or '').strip()
            if variable.startswith('$'):
                declared_vars.add(variable.casefold())
                param_by_var[variable.casefold()] = (name, section.kv)
            params[name] = section.kv
    # Section-level version / type gates.
    for name, section in sections.items():
        if name.startswith(('Dissolve', 'CharacterSurface')) and mod_type != 'logic':
            failures.append(f'{name}: global render rules require type=logic')
        if name.startswith(_V3_RULE_SECTION_PREFIXES) and script_version < 3:
            failures.append(f'{name}: requires script_version >= 3')
        if not name.startswith('Rule'):
            continue
        body = '\n'.join(_inline_rule_body(section.lines))
        kv = section.kv
        scope = (kv.get('scope') or 'mod').strip()
        if scope == 'global' and mod_type != 'logic':
            failures.append(f'{name}: global Rules require type=logic')
        target = (kv.get('target') or '').strip()
        if 'where' in section.kv and script_version < 3:
            failures.append(f'{name}: where= requires script_version >= 3')
        if target.startswith('game.renderers') and script_version < 3:
            failures.append(f'{name}: target=game.renderers requires script_version >= 3')
        if target == 'game.character.bone_pose':
            if script_version < 3:
                failures.append(
                    f'{name}: target=game.character.bone_pose requires script_version >= 3'
                )
            if 'phase' in kv:
                phase_raw = kv['phase']
                phase_norm = phase_raw.strip().lower()
                if phase_norm not in _EFF_BONE_POSE_PHASES:
                    failures.append(
                        f'{name}: invalid bone pose phase (expected auto, pre_cloth, '
                        f'pre, post_cloth, post, or both): {phase_raw}'
                    )
                elif (
                    phase_norm in ('pre_cloth', 'pre')
                    and _parse_eff_bool(kv.get('chain.post_cloth_clamp', '')) is True
                ):
                    failures.append(
                        f'{name}: phase=pre_cloth conflicts with chain.post_cloth_clamp=true'
                    )
        elif 'phase' in kv and target.startswith('Bone'):
            phase_raw = kv['phase']
            if phase_raw.strip().lower() not in _EFF_BONE_POSE_PHASES:
                failures.append(
                    f'{name}: invalid bone pose phase (expected auto, pre_cloth, '
                    f'pre, post_cloth, post, or both): {phase_raw}'
                )
        if script_version < 2:
            for fn_match in _EFF_FUNC_CALL_RE.finditer(body):
                failures.append(
                    f'{name}: expression function {fn_match.group(1)}() requires script_version >= 2'
                )
        for local_name in re.findall(r'\blet\s+([A-Za-z_][A-Za-z0-9_]*)', body):
            if local_name in _EFF_RESERVED_LOCALS:
                failures.append(f'{name}: reserved local variable name: {local_name}')
        v3_syntax = any(token in body for token in (
            'target.per_draw.', 'target.material.keyword.',
            'target.material.shader', 'on=interact.',
        )) or (
            scope != 'global' and 'on=part.visibility.changed' in body
        )
        do_text = '\n'.join(
            line for line in _inline_rule_body(section.lines)
            if line.lstrip().startswith('do=')
        )
        if do_text.count('\n') > 1 and any(
            line.strip().startswith('target.') and '=' in line
            for line in do_text.splitlines()[1:]
        ) and script_version < 3:
            # Multiple renderer assignments in one do block are v3.
            target_lines = [
                line for line in do_text.splitlines()
                if line.strip().startswith('target.') and '=' in line
            ]
            if len(target_lines) > 1 and not any(
                token in do_text for token in ('if ', 'let ')
            ):
                failures.append(f'{name}: multi-action renderer Rule requires script_version >= 3')
        if v3_syntax and script_version < 3:
            failures.append(f'{name}: v3 Rule syntax requires script_version >= 3')
        if target.startswith('Material') and script_version < 2:
            failures.append(f'{name}: Material Rule target requires script_version >= 2')
    # References: targets, variables, UI graph, transitions.
    part_ids = {name for name in sections if name.startswith('Part')}
    material_ids = {
        name for name in sections
        if name.startswith('Material')
        and not name.startswith(('MaterialTrack', 'MaterialAnimation'))
    }
    for name, section in sections.items():
        if not name.startswith('Rule'):
            continue
        body_text = '\n'.join(section.lines)
        target = (section.kv.get('target') or '').strip()
        if target:
            base = target.split('.', 1)[0]
            if base.startswith('Part') and base not in part_ids:
                failures.append(f'{name}: target Part absent: {base}')
            if base.startswith('Part') and base in part_ids:
                part = sections[base]
                mesh_id = (part.kv.get('mesh') or '').strip()
                mesh = sections.get(mesh_id)
                mesh_path = (mesh.kv.get('path') or '').strip() if mesh else ''
                if mesh_path and not (pkg_dir / mesh_path).is_file():
                    failures.append(
                        f'{name}: Part {base} mesh resource file absent: {mesh_path}'
                    )
            if base.startswith('Material'):
                if base not in material_ids:
                    failures.append(f'{name}: target Material absent: {base}')
                else:
                    mat = sections[base]
                    mat_path = (mat.kv.get('path') or '').strip()
                    if mat_path and not (pkg_dir / mat_path).is_file():
                        failures.append(
                            f'{name}: target Material resource file absent: {mat_path}'
                        )
        # variable declarations used by the rule (skip let-local names)
        local_names = set(re.findall(r'\blet\s+([A-Za-z_][A-Za-z0-9_]*)', body_text))
        for token in re.findall(r'\$[A-Za-z_][A-Za-z0-9_\\]*', body_text):
            low = token.casefold()
            if low == '$dt' or low in declared_vars:
                continue
            if any(low == '$' + local.casefold() for local in local_names):
                continue
            failures.append(f'{name}: undeclared variable {token}')
    # UI references and acyclicity (mirrors ``eiem_control_program.h:3784-3791``).
    ui = {name: section for name, section in sections.items() if name.startswith('UI')}
    for name, section in ui.items():
        kv = section.kv
        parent = (kv.get('parent') or '').strip()
        if parent and parent not in ui:
            failures.append(f'{name}: UI parent absent: {parent}')
        utype = (kv.get('type') or '').strip().lower()
        variable = (kv.get('variable') or '').strip()
        if variable:
            if variable.casefold() not in declared_vars:
                failures.append(f'{name}: UI variable absent: {variable}')
            elif utype in ('slider', 'number', 'checkbox', 'dropdown'):
                param_entry = param_by_var.get(variable.casefold())
                if param_entry is None:
                    failures.append(f'{name}: UI {utype} requires a [Parameter*] declaration for {variable}')
                else:
                    pname, pkv = param_entry
                    if (pkv.get('public') or 'false').strip().lower() not in ('true', '1'):
                        failures.append(f'{name}: parameter {pname} ({variable}) must be public (public=true)')
                    if utype == 'checkbox' and (pkv.get('type') or 'float').strip().lower() != 'bool':
                        failures.append(f'{name}: UI checkbox requires bool parameter ({pname})')
        action = (kv.get('action') or '').strip()
        if action and action not in sections:
            failures.append(f'{name}: UI action absent: {action}')
    for start in ui:
        seen: set[str] = set()
        node = start
        while node:
            if node in seen:
                failures.append(f'{start}: UI parent cycle')
                break
            seen.add(node)
            parent = (ui[node].kv.get('parent') or '').strip()
            node = parent if parent in ui else ''
    for name, section in sections.items():
        if name.startswith('Animation'):
            parent_bone_fields = [
                (k, v) for k, v in section.kv.items() if k.startswith('parent_bone.')
            ]
            if parent_bone_fields:
                if script_version < 3:
                    failures.append(
                        f'{name}: Animation parent_bone schedule requires script_version >= 3'
                    )
                duration: float | None = None
                if 'duration' in section.kv:
                    try:
                        parsed_dur = float(section.kv['duration'].strip())
                        if math.isfinite(parsed_dur):
                            duration = parsed_dur
                    except ValueError:
                        duration = None
                indexed_entries: dict[int, str] = {}
                key_error = False
                for key, raw_spec in parent_bone_fields:
                    idx_str = key[len('parent_bone.'):]
                    if not re.fullmatch(r'\d+', idx_str):
                        failures.append(f'{name}: invalid Animation parent_bone key: {key}')
                        key_error = True
                        continue
                    indexed_entries[int(idx_str)] = raw_spec
                if not key_error and indexed_entries:
                    sorted_indices = sorted(indexed_entries)
                    if sorted_indices != list(range(len(sorted_indices))):
                        failures.append(
                            f'{name}: Animation parent_bone indices must be contiguous '
                            f'0..{len(sorted_indices) - 1}'
                        )
                    prev_time: float | None = None
                    for idx in sorted_indices:
                        raw_spec = indexed_entries[idx]
                        if ':' not in raw_spec:
                            failures.append(
                                f'{name}: invalid Animation parent_bone.{idx} value '
                                f'(expected <time>:<bone>): {raw_spec}'
                            )
                            continue
                        time_str, bone_raw = raw_spec.split(':', 1)
                        bone = bone_raw.strip()
                        try:
                            ts = float(time_str.strip())
                        except ValueError:
                            ts = math.nan
                        ts_ok = math.isfinite(ts) and ts >= 0.0 and (
                            duration is None or ts <= duration + 1e-3
                        )
                        if not ts_ok or not bone or len(bone) > 256:
                            failures.append(
                                f'{name}: invalid Animation parent_bone.{idx} timestamp '
                                f'or bone name: {raw_spec}'
                            )
                            continue
                        if prev_time is not None and not (ts > prev_time + 1e-6):
                            failures.append(
                                f'{name}: Animation parent_bone timestamps must be '
                                f'strictly increasing'
                            )
                        prev_time = ts
        elif name.startswith('Skeleton') and 'mount_bone' in section.kv:
            mount_bone = section.kv['mount_bone'].strip()
            if not _is_valid_eff_bone_path(mount_bone):
                failures.append(f'{name}: invalid Skeleton mount_bone path: {mount_bone}')
            if any(k.startswith('retarget.') for k in section.kv):
                failures.append(
                    f'{name}: mount_bone is mutually exclusive with retarget.*'
                )
            skel_id = name[len('Skeleton'):]
            skel_refs = {name}
            if skel_id:
                skel_refs.add(skel_id)
            for part_name, part_sec in sections.items():
                if not part_name.startswith('Part'):
                    continue
                mesh_id = (part_sec.kv.get('mesh') or '').strip()
                mesh_sec = sections.get(mesh_id)
                mesh_skel = (mesh_sec.kv.get('skeleton') or '').strip() if mesh_sec else ''
                part_skel = (part_sec.kv.get('skeleton') or '').strip()
                if mesh_skel in skel_refs or part_skel in skel_refs:
                    if _parse_eff_bool(part_sec.kv.get('additive', 'false')) is not True:
                        failures.append(
                            f'{part_name}: Skeleton {name} mount_bone requires additive=true'
                        )
        elif name.startswith('ClothProfile'):
            if mod_type != 'logic':
                failures.append(f'{name}: ClothProfile requires type=logic')
            has_chain = 'chain' in section.kv and bool(section.kv['chain'].strip())
            chain_val: bool | None = None
            if has_chain:
                chain_val = _parse_eff_bool(section.kv['chain'])
                if chain_val is None:
                    failures.append(
                        f'{name}: ClothProfile chain must be a boolean: {section.kv["chain"]}'
                    )
            if 'chain_depth' in section.kv and section.kv['chain_depth'].strip():
                raw_depth = section.kv['chain_depth'].strip()
                try:
                    depth_num = float(raw_depth)
                except ValueError:
                    depth_num = math.nan
                if not (
                    math.isfinite(depth_num)
                    and depth_num == math.trunc(depth_num)
                    and 0 <= depth_num <= 32
                ):
                    failures.append(
                        f'{name}: ClothProfile chain_depth must be an integer '
                        f'between 0 and 32: {raw_depth}'
                    )
                elif has_chain and chain_val is False and int(depth_num) > 0:
                    failures.append(
                        f'{name}: ClothProfile cannot set chain=false with chain_depth > 0'
                    )
            if 'collider_mode' in section.kv and section.kv['collider_mode'].strip():
                cmode = section.kv['collider_mode'].strip().lower()
                if cmode not in ('point', 'edge'):
                    failures.append(
                        f'{name}: ClothProfile collider_mode must be point or edge: {cmode}'
                    )
        elif name.startswith('Transition'):
            seconds = section.kv.get('seconds')
            if seconds is not None:
                try:
                    value = float(seconds)
                except ValueError:
                    failures.append(f'{name}: invalid seconds {seconds}')
                else:
                    if not (0.05 <= value <= 2.0):
                        failures.append(f'{name}: seconds out of range 0.05..2.0: {seconds}')
            for key, value in section.kv.items():
                if key.startswith('texture.') and value and not value.startswith('game:assets/'):
                    failures.append(f'{name}: {key} must use game:assets/ prefix: {value}')
    # Single writer per (target, property, component) across Rule sections.
    writers: dict[tuple[str, str, str], str] = {}
    for name, section in sections.items():
        if not name.startswith('Rule'):
            continue
        target = (section.kv.get('target') or '').strip()
        if not target:
            continue
        text = '\n'.join(section.lines)
        for match in re.finditer(
            r'target\.(?:material\.)?(float|color|vector|keyword)\.([A-Za-z0-9_]+)'
            r'(?:\.([rgbaxyzw]?))?',
            text,
        ):
            prop = f'{match.group(1)}.{match.group(2)}.{match.group(3) or ""}'
            key = (target, match.group(1), match.group(2) + ('.' + match.group(3) if match.group(3) else ''))
            previous = writers.get(key)
            if previous is not None and previous != name:
                failures.append(
                    f'{name}: duplicate writer of {target} {key[1]}.{key[2]} '
                    f'(already written by {previous})'
                )
            else:
                writers[key] = name
    return {
        'status': 'fail' if failures else 'ok',
        'script_version': script_version,
        'rule_sections': len([n for n in sections if n.startswith('Rule')]),
        'ui_sections': len(ui),
        'parameter_sections': len(params),
        'failures': failures[:16],
        'failures_count': len(failures),
        'sections_checked': len(rule_like),
    }


#: An entry section's own component and LOD assignments.  The component id an
#: entry assigns outranks the number in its name (Zhuang Fangyi: section
#: ``TextureOverride_Component7`` assigns component 6), and a literal LOD
#: level outranks a ``_LODn`` suffix (its ``_LOD0`` sections set level 1).
_ENTRY_CID_RE = re.compile(r'^\$\\EFMIv1\\component_id\s*=\s*(\d+)\s*$', re.IGNORECASE)
_ENTRY_LOD_RE = re.compile(r'^\$(?:\\EFMIv1\\)?lod_level\s*=\s*(\d+)\s*$', re.IGNORECASE)
_ENTRY_NAME_RE = re.compile(r'TextureOverride_(?:EntryPoint_)?Component(\d+)(?:_LOD(\d+))?', re.IGNORECASE)


def check_parser_consistency(mod_dir: Path, efmi):
    """Re-scan the INIs for the entry sections of each component (tier overwrite
    class) and report matched official LOD tiers.

    Every ``TextureOverride*`` section with a hash and an index count that
    names a component (its own ``$\\EFMIv1\\component_id`` assignment, else the
    number of a ``..._Component<N>`` name) is an entry of that component.  Only
    entries whose index count names an official mesh of the source the export
    replaces are candidates (``other_source_entries`` lists the rest: hooks of
    another form, e.g. Si-Dragon's boss model); when none does, all are.  Of
    the candidates the primary one names the lowest official LOD, then has the
    lowest INI tier (a literal LOD level, else ``_LOD<n>`` as tier n+1), then
    the most indices; the parser must adopt its index count.

    A component matched to a reduced-LOD official mesh fails unless another
    component matches the same family at a lower LOD: the export then drops
    it as that family's reduced tier (``lod_tier_duplicates``, reported, not
    a defect).  Otherwise the export would carry reduced-LOD geometry and
    palette for the family.
    """
    text_sections: dict[str, list[str]] = {}
    try:
        ini_files = [
            ini for ini in sorted(mod_dir.glob('*.ini'))
            if 'backup' not in ini.name.lower() and not ini.name.lower().startswith('disabled')
        ]
        if not ini_files and mod_dir.is_dir():
            from studio.core.modular_ini import modular_inis
            core_inis, mod_inis = modular_inis(mod_dir)
            ini_files = [*core_inis, *mod_inis]
        for ini in ini_files:
            cur = None
            for raw in ini.read_text(encoding='utf-8', errors='replace').splitlines():
                s = raw.partition(';')[0].strip()
                m = re.fullmatch(r'\[(.+)\]', s)
                if m:
                    cur = m.group(1)
                    text_sections.setdefault(cur, [])
                elif cur and s:
                    text_sections[cur].append(s)
    except OSError:
        pass
    per_comp: dict[int, list] = {}
    for name, lines in text_sections.items():
        if not name.lower().startswith('textureoverride'):
            continue
        kv: dict[str, str] = {}
        for line in lines:
            if '=' in line:
                key, value = line.split('=', 1)
                kv.setdefault(key.strip().lower(), value.strip())
        if 'hash' not in kv:
            continue
        try:
            mic = int(kv.get('match_index_count', ''))
        except ValueError:
            continue
        named = _ENTRY_NAME_RE.fullmatch(name)
        assigned = next((int(m.group(1)) for m in map(_ENTRY_CID_RE.match, lines) if m), None)
        cid = assigned if assigned is not None else (int(named.group(1)) if named else None)
        if cid is None:
            continue
        level = next((int(m.group(1)) for m in map(_ENTRY_LOD_RE.match, lines) if m), None)
        if level is None:
            level = int(named.group(2)) + 1 if named and named.group(2) is not None else 0
        per_comp.setdefault(cid, []).append({'section': name, 'tier': level, 'match_index_count': mic})
    # The LOD of the official mesh (or submesh) each index count names, in the
    # source the export replaces meshes of.  An entry whose count names none
    # hooks another form or character (Si-Dragon's `SiBossVariant_*` sections
    # hook the boss model `eny_0134_jsspsi`, 88683/46842 indices, while the
    # export replaces the player `chr_0036_jsspsi`, 88650/46884).
    official_lod: dict[int, int] = {}
    for mesh in efmi.get('official') or ():
        lod = int(mesh['lod'])
        for count in (mesh['index_count'], *(sub[2] for sub in mesh.get('submeshes') or ())):
            official_lod[count] = min(lod, official_lod.get(count, lod))
    multi = []
    for cid, lst in sorted(per_comp.items()):
        # A component that draws nothing (or is CPU-posed) adopts no geometry,
        # so its tier cannot be wrong: only components with draws are judged.
        if len(lst) > 1 and cid in efmi['comp_info']:
            in_source = [x for x in lst if x['match_index_count'] in official_lod]
            judged = in_source or lst
            # The entry naming the lowest official LOD is the one the mod was
            # authored against; INI tier, then size, break ties (and decide
            # alone when no count names an official mesh).
            primary = min(judged, key=lambda x: (
                official_lod.get(x['match_index_count'], 0), x['tier'], -x['match_index_count'],
            ))
            adopted = efmi['comp_info'].get(cid, {}).get('match_index_count')
            multi.append({
                'component': cid,
                'sections': len(judged),
                'counts': sorted({x['match_index_count'] for x in judged}),
                'primary_count': primary['match_index_count'],
                'primary_official_lod': official_lod.get(primary['match_index_count']),
                'adopted_count': adopted,
                'correct_tier': adopted == primary['match_index_count'],
                # Hooks of meshes the export's source does not hold: no
                # candidates for this component's geometry.
                'other_source_entries': [
                    {'section': x['section'], 'match_index_count': x['match_index_count']}
                    for x in lst if in_source and x not in in_source
                ],
            })
    lod_mismatches = []
    lod_tiers = []
    for cid, info in sorted(efmi['comp_info'].items()):
        if not (info.get('official_lod') and info['official_lod'] > 0):
            continue
        row = {'component': cid, 'official_mesh': info['official_mesh'], 'lod': info['official_lod']}
        if info.get('lod_tier_of_lod') is not None:
            lod_tiers.append({**row, 'kept_lod': info['lod_tier_of_lod']})
        else:
            lod_mismatches.append(row)
    status = 'ok'
    if any(not x['correct_tier'] for x in multi) or lod_mismatches:
        status = 'fail'
    return {
        'status': status,
        'multi_entry_components': multi,
        'reduced_lod_matches': lod_mismatches,
        # Reduced-LOD tiers of a family another component replaces at a lower
        # LOD: the source declares one component per LOD and the export keeps
        # the lowest tier for every LOD.  A property of the mod, not a defect.
        'lod_tier_components': lod_tiers,
    }


#: A side token: ``L``/``R`` as a whole name part, at the start
#: (``L_breast_01_jnt``), between underscores (``Bip001_L_Calf``) or at the
#: end, optionally followed by digits (``arm_L``, ``hair_R2``).
_SIDE_TOKEN = re.compile(r'(?:^|(?<=_))([LR])(?=_|\d|$)')


def mirrored_side_name(leaf: str) -> str | None:
    """Return ``leaf`` with its side swapped, or ``None`` when it names no side.

    ``Left``/``Right`` swap as words; otherwise every ``L``/``R`` side token
    swaps (``L_breast_01_jnt`` <-> ``R_breast_01_jnt``).
    """
    if 'Left' in leaf or 'Right' in leaf:
        return leaf.replace('Left', '\0').replace('Right', 'Left').replace('\0', 'Right')
    swapped, count = _SIDE_TOKEN.subn(lambda m: 'R' if m.group(1) == 'L' else 'L', leaf)
    return swapped if count else None


def check_mirror_sanity(export, max_pairs=4000):
    """X-mirrored vertex pairs should have mirrored L/R dominant bones."""
    def mirror_of(leaf):
        mirrored = mirrored_side_name(leaf)
        return mirrored, mirrored is not None

    total_pairs = consistent = 0
    worst = []
    for mesh in export['meshes']:
        pos = mesh.get('positions')
        dom_leaf = mesh.get('dom_leaf') or []
        if pos is None or len(pos) < 100 or len(dom_leaf) < len(pos):
            continue
        idx_by_key = {}
        qx = np.round(pos[:, 0] * 10000.0).astype(np.int64)
        qy = np.round(pos[:, 1] * 10000.0).astype(np.int64)
        qz = np.round(pos[:, 2] * 10000.0).astype(np.int64)
        for i in range(len(pos)):
            idx_by_key.setdefault((int(qx[i]), int(qy[i]), int(qz[i])), i)
        pairs = 0
        good = 0
        examples = []
        for i in range(0, len(pos), max(1, len(pos) // max_pairs)):
            if pos[i, 0] == 0:
                continue
            k = (-int(qx[i]), int(qy[i]), int(qz[i]))
            j = idx_by_key.get(k)
            if j is None:
                continue
            leaf_a = mesh['dom_leaf'][i]
            leaf_b = mesh['dom_leaf'][j]
            mir, is_lr = mirror_of(leaf_a)
            if not is_lr:
                continue
            pairs += 1
            if mir == leaf_b or leaf_a == leaf_b:
                good += 1
            elif len(examples) < 3:
                examples.append(f'{leaf_a}!~{leaf_b}')
        total_pairs += pairs
        consistent += good
        if pairs > 30:
            rate = good / pairs
            if rate < 0.7:
                worst.append({'part': mesh['part'], 'pairs': pairs, 'consistency': round(rate, 3), 'examples': examples})
    rate = (consistent / total_pairs) if total_pairs else None
    status = 'ok'
    if rate is not None and rate < 0.6:
        status = 'fail'
    elif rate is not None and rate < 0.8:
        status = 'warn'
    return {'status': status, 'pairs': total_pairs, 'consistency': round(rate, 4) if rate is not None else None, 'worst_meshes': sorted(worst, key=lambda x: x['consistency'])[:6]}


def check_unresolved_bones(export, eff_source: Path | None, eiem):
    if not eff_source or not (eff_source / 'meshes').is_dir():
        return {'status': 'skip', 'reason': 'no official source'}
    official_bones = set()
    for p in (eff_source / 'meshes').glob('*_lod0*.mesh'):
        try:
            m = eiem.read_mesh(p)
        except (OSError, ValueError, KeyError, struct.error):
            continue
        for bp in (m.get('bone_paths') or []):
            official_bones.add(bp.rsplit('/', 1)[-1])
    missing: dict[str, list] = {}
    for mesh in export['meshes']:
        for leaf in mesh.get('bone_paths') or []:
            if leaf not in official_bones:
                missing.setdefault(leaf, []).append(mesh['part'])
    status = 'fail' if missing else 'ok'
    return {'status': status, 'missing_bones': [{'bone': k, 'parts': sorted(set(v))[:4]} for k, v in sorted(missing.items())][:12]}


# ---------------------------------------------------------------------------
# Invariant checks (roadmap 2.3)
# ---------------------------------------------------------------------------

#: Past this many exported switch states the visibility comparison samples.
#: Walking a state costs about 0.4 ms (Tangtang: 138240 states in 55 s with
#: the plan side), so the cap admits every package of both corpora whose
#: product is below it as a whole-space comparison; past it, it samples.
MAX_EXPORT_STATES = 262144

#: Suffix of an exported Part that repeats its base draw: one per material
#: pass (``__mpassN``), per disjoint disjunction box (``__altN``), per colour
#: state (``__diffuse_N``, ``__cvarN``) and cutout group (``__cutN``)
#: (``studio/pipeline/blender/export/naming.py``), and the upstream
#: exporter's per-slot form (``_matN``).  They all show the same source
#: geometry.
_VARIANT_SUFFIX_RE = re.compile(r'(?:__(?:mpass|alt|cvar|cut|diffuse_)\d+)+$')
_MAT_SUFFIX_RE = re.compile(r'_mat\d+$')
_BAD_NAME_RE = re.compile(r'[<>:"/\\|?*]')

#: Names above this length are exported under a compact id.
_COMPACT_ID_LIMIT = 28


def draw_condition_suffix(conditions: list[str]) -> str:
    """Return the condition suffix ``reconstruct`` appends to a draw's object name."""
    if not conditions:
        return ''
    return '__' + '_'.join(
        c.replace('$', '').replace(' ', '').replace('==', '=') for c in conditions
    )


def draw_object_name(cid: int, mesh_name: str, conditions: list[str]) -> str:
    """Return the Blender object name ``reconstruct`` gives a draw.

    ``C<cid>_<mesh>`` plus the raw-condition suffix (``draw_condition_suffix``),
    sanitised and cut to 58 characters (``reconstruct.safe_name``).
    """
    return _BAD_NAME_RE.sub('_', f'C{cid}_{mesh_name}{draw_condition_suffix(conditions)}')[:58]


def export_token(value: str) -> str:
    """``eiem_native_export.token``: the characters an exported id may hold."""
    return re.sub(r'[^A-Za-z0-9_.-]', '_', str(value))


def compact_part_stem(name: str) -> str:
    """Return the readable stem of the compact id of Blender object ``name``.

    This is ``eiem_native_export.mesh_part_id``'s rule for names longer than
    ``_COMPACT_ID_LIMIT``: the tokenised stem cut to 14 characters, with an
    official ``S_actor_..._<part>_lodN_<index>`` name reduced to
    ``<part>_<index>`` first.  The full id is this stem plus the digest of the
    complete name (``part_identities``).
    """
    stem = export_token(name).removeprefix('Mesh')
    match = re.fullmatch(r'S_actor_.+?_(?P<part>[A-Za-z]+_\d+)_lod\d+_?(?P<index>.*)', stem)
    if match:
        stem = '_'.join(filter(None, (match['part'], match['index'])))
    return stem[:14].strip('._-') or 'Section'


def part_identity_pair(blender_name: str) -> tuple[str, set[str]]:
    """Return ``(canonical identity, acceptable identities)`` of a Blender object.

    The identities carry no ``Part``/``Mesh`` prefix.  The continuous exporter
    compacts long identifiers as ``<stem 14>_<sha256(name)[:10]>``; older
    exporters wrote the full sanitised identifier.  The compact form is the
    canonical comparison key, while both forms are accepted when reading a
    package so old and new exports compare against the same source draw.
    """
    original = str(blender_name)
    token = export_token(original)
    digest = hashlib.sha256(original.encode('utf-8')).hexdigest()
    normalized = token if token == original else token + '_' + digest[:16]
    legacy = normalized.removeprefix('Mesh')
    raw = original.removeprefix('Mesh')
    if len('Mesh' + legacy) <= _COMPACT_ID_LIMIT:
        return legacy, {legacy, raw}
    compact = compact_part_stem(original) + '_' + digest[:10]
    return compact, {compact, legacy, raw}


def part_identities(blender_name: str) -> set[str]:
    """Return every Part identity the exporter may give Blender object ``blender_name``."""
    return part_identity_pair(blender_name)[1]


def part_identity_key(part_name: str) -> str:
    """Return the comparison key of an exported Part section name.

    The ``Part`` prefix and a repeat suffix (``__mpassN``, ``__altN``,
    ``_matN``) are dropped; what is left identifies the draw.
    """
    name = part_name[4:] if part_name.startswith('Part') else part_name
    name = _MAT_SUFFIX_RE.sub('', name)
    return _VARIANT_SUFFIX_RE.sub('', name)


def blender_unique_names(names: list[str]) -> list[str]:
    """Return ``names`` as Blender stores them: a repeat gets ``.001``, ``.002``, ...

    Blender renames a new object whose name an earlier one already holds, in
    creation order.  ``reconstruct`` creates the draws of each component in
    draw order and the components in ascending id, which is the order the
    caller passes.
    """
    seen: dict[str, int] = {}
    unique = []
    for name in names:
        count = seen.get(name, 0)
        seen[name] = count + 1
        unique.append(name if count == 0 else f'{name}.{count:03d}')
    return unique


def source_draw_identity_maps(parsed) -> tuple[dict[tuple[int, int, int], str], dict[str, str]]:
    """Return ``(canonical identities, exported-id aliases)`` for source draws.

    The canonical identity is the continuous exporter's compact id for long
    object names.  The alias map also accepts the legacy full-length id and
    resolves either form to the canonical identity, so packages exported by
    old and new EFF Blender versions use one comparison key.
    """
    keymap = draw_key_map(parsed)
    draws = [
        (keymap[(cid, index)],
         draw_object_name(cid, draw.mesh_name, draw.conditions))
        for cid, component in sorted(parsed.components.items())
        for index, draw in enumerate(component.draws)
    ]
    names = blender_unique_names([name for _, name in draws])
    canonical: dict[tuple[int, int, int], str] = {}
    accepted: dict[tuple[int, int, int], set[str]] = {}
    for key, name in zip((key for key, _ in draws), names):
        canonical[key], accepted[key] = part_identity_pair(name)

    aliases: dict[str, str] = {}
    ambiguous: set[str] = set()
    for key, names_for_key in accepted.items():
        for name in names_for_key:
            if name in aliases and aliases[name] != canonical[key]:
                ambiguous.add(name)
            else:
                aliases[name] = canonical[key]
    for name in ambiguous:
        aliases.pop(name, None)
    return canonical, aliases


def source_draw_identities(parsed) -> dict[tuple[int, int, int], str]:
    """Return ``{(cid, first, count): canonical exported Part identity}``."""
    return source_draw_identity_maps(parsed)[0]


#: How the exporter names the copies it makes of a draw's Blender object
#: (``studio/pipeline/blender/export/naming.py``), stage by stage in the order
#: it makes them, with the most copies of each kind looked for: per further
#: disjoint box of a disjunction (``__altN``), per extra renderer material
#: pass (``__mpassN``, ``N`` the slot) and, in the colour stage, per TTL
#: diffuse state (``__diffuse_N``) or per colour-variant cell (``__cvarN``),
#: never both.  Every copy shows the draw's own geometry.  A short name keeps
#: its suffix readable in the Part id (``part_identity_key`` strips it); a long
#: one is compacted with a digest of the whole name, so the copy can only be
#: recognised by naming it again.
#:
#: Each kind is ``(most copies, current rule, legacy rules)``.  The legacy
#: rules are those of exporters before M21, which cut the source name to a
#: fixed length and so let sources that share a prefix name their copies
#: alike (Blender then renames the later ones ``.001``, in creation order):
#: ``__altN`` ``name[:60 - len(suffix)] + suffix`` (72d63e0 to M20) and
#: ``(name + suffix)[:60]`` (before), ``__mpassN``
#: ``(name[:60 - len(suffix)] + suffix)[:60]``, ``__diffuse_N``
#: ``name[:48] + suffix``, ``__cvarN`` ``name[:46] + suffix``.  For a name
#: short enough to keep its suffix every rule gives the same name.
_DRAW_COPY_STAGES = (
    ((16, naming.disjunction_box_name, (
        lambda name, i: name[:60 - len(f'__alt{i}')] + f'__alt{i}',
        lambda name, i: f'{name}__alt{i}'[:60],
    )),),
    ((8, naming.material_pass_name, (
        lambda name, i: (name[:60 - len(f'__mpass{i}')] + f'__mpass{i}')[:60],
    )),),
    (
        (16, naming.diffuse_variant_name, (lambda name, i: f'{name[:48]}__diffuse_{i}',)),
        (64, naming.colour_cell_name, (lambda name, i: f'{name[:46]}__cvar{i}',)),
    ),
)

#: Cutout variants (``entry.py``: one object per cutout state group) are cut
#: from a draw's object or from one of its copies above; the first keeps that
#: object's name, the others are ``naming.cutout_variant_name(source, N)``
#: (M20 on; before, ``f'{name[:46]}__cutN'[:60]``).  Material passes are
#: looked for after them too.
_CUT_COPY_KIND = (32, naming.cutout_variant_name, (lambda name, i: f'{name[:46]}__cut{i}'[:60],))
#: A legacy copy name several objects may hold is renamed ``.001`` … by
#: Blender; repeats are counted up to this many.
_REPEAT_LIMIT = 16


def _copy_names(kind, base: str, legacy: bool) -> list[str]:
    """Return the names copies of ``base`` of one kind may have, once per copy."""
    limit, current, older = kind
    rules = (current, *older) if legacy else (current,)
    return [
        name
        for index in range(1, limit + 1)
        for name in dict.fromkeys(rule(base, index) for rule in rules)
    ]


def draw_copy_names(name: str, legacy: bool = False) -> list[str]:
    """Return the Blender object names the exporter may give a copy of draw object ``name``.

    ``legacy`` adds the names earlier exporters gave (``_DRAW_COPY_STAGES``).
    Cutout variants are not among them: they are named after the object they
    were cut from (``cut_copy_names``).  A name appears once per object that
    may hold it, so a repeated name tells how many objects compete for it.
    """
    names = [name]
    for stage in _DRAW_COPY_STAGES:
        names += [copy for base in names for kind in stage for copy in _copy_names(kind, base, legacy)]
    return names[1:]


def cut_copy_names(source: str, legacy: bool = False) -> list[str]:
    """Return every Blender object name the exporter may give a cutout variant of object ``source``."""
    (mpass,) = _DRAW_COPY_STAGES[1]
    cuts = _copy_names(_CUT_COPY_KIND, source, legacy)
    return cuts + [copy for cut in cuts for copy in _copy_names(mpass, cut, legacy)]


_COMPACT_ID_RE = re.compile(r'(?P<stem>.+)_[0-9a-f]{10}')


#: ``{id(parsed): (weakref to parsed, {arguments: result})}``: every check of
#: one package resolves the same Parts, and with the legacy rules that costs
#: half a minute on Si-Dragon.
_PART_NAMING_CACHE: dict[int, tuple[weakref.ref, dict]] = {}


def resolve_part_naming(
    part_names, parsed, part_meshes: dict[str, str] | None = None, *, legacy: bool = True,
) -> tuple[dict[str, frozenset[str]], list[str]]:
    """Return ``_resolve_part_naming`` for these arguments, once per parsed mod."""
    names = tuple(part_names)
    key = (names, tuple(sorted((part_meshes or {}).items())), legacy)
    entry = _PART_NAMING_CACHE.get(id(parsed))
    if entry is None or entry[0]() is not parsed:
        entry = (weakref.ref(parsed, lambda _ref, i=id(parsed): _PART_NAMING_CACHE.pop(i, None)), {})
        _PART_NAMING_CACHE[id(parsed)] = entry
    if key not in entry[1]:
        entry[1][key] = _resolve_part_naming(names, parsed, part_meshes, legacy=legacy)
    candidates, legacy_parts = entry[1][key]
    return dict(candidates), list(legacy_parts)


def _resolve_part_naming(
    part_names, parsed, part_meshes: dict[str, str] | None = None, *, legacy: bool = True,
) -> tuple[dict[str, frozenset[str]], list[str]]:
    """Return ``({exported Part section name: identities of the source draws it may show}, legacy Parts)``.

    A Part shows the draw whose own Part, repeat (``part_identity_key``) or
    exporter copy (``draw_copy_names``, ``cut_copy_names``) it is named after.
    Copy names are tried by the current rules first (``naming``); a Part none
    of them names is tried by the rules of exporters before M21 too, when
    ``legacy`` is set, and is then listed among the legacy Parts: the package
    was exported with the old naming.

    An old copy name is not always one draw's: the colour-cell rule cut the
    name to 46 characters before its suffix, so draws whose names share that
    prefix gave their copies the same name, and Blender renamed the later
    ones in creation order (Si-Dragon: ``C5:39240:2277`` and
    ``C5:1791366:5880#21``/``#22`` all named a copy
    ``C5_Component5__(Legbelt=0__Legbelt=1)&&Legbelt__cvar1``; Endministrator
    Chromium's ``…_swapkey7=0``/``=1`` draws both named one ``…_sw__cvar1``
    and the second became ``…_sw__cvar1.001``).  Such a name is narrowed by
    ``part_meshes`` (``{Part: mesh section}``): the exporter shares one mesh
    resource between Parts of identical geometry, so the draws other Parts of
    the same mesh name unambiguously are the only ones it can show.  An empty
    set means the Part answers to no source draw.
    """
    identities, aliases = source_draw_identity_maps(parsed)
    keymap = draw_key_map(parsed)
    draws = [
        (keymap[(cid, index)], draw_object_name(cid, draw.mesh_name, draw.conditions))
        for cid, component in sorted(parsed.components.items())
        for index, draw in enumerate(component.draws)
    ]
    by_stem: dict[str, list[tuple[tuple, str]]] = {}
    for (key, _raw), name in zip(draws, blender_unique_names([n for _, n in draws])):
        by_stem.setdefault(compact_part_stem(name), []).append((key, name))
    present = {part_identity_key(name) for name in part_names}
    copies: dict[tuple[str, bool], dict[str, set[str]]] = {}

    def copy_identities(stem: str, old: bool) -> dict[str, set[str]]:
        """``{copy identity: draw identities}`` for the draws whose compact stem is ``stem``.

        Only identities some Part of the package has are kept: the legacy
        rules give a stem's draws millions of names (Si-Dragon C5).
        """
        if (stem, old) not in copies:
            # ``{name: draw identity}`` while one object may hold the name,
            # ``{name: [count, {draw identities}]}`` once several may.
            givers: dict[str, str | list] = {}
            for key, name in by_stem.get(stem, ()):
                drawn = identities[key]
                for copy in draw_copy_names(name, old):
                    held = givers.get(copy)
                    if held is None:
                        givers[copy] = drawn
                    elif isinstance(held, str):
                        givers[copy] = [2, {held, drawn}]
                    else:
                        held[0] += 1
                        held[1].add(drawn)
            # A name k objects may hold: Blender renames all but the first
            # ``.001`` ... ``.(k-1)``, in an order the names do not tell, so
            # each renamed one may show any of the draws that give the name
            # (庄方宜墨韵 C4 before M21: a draw and its disjunction box both
            # named a colour cell ``name[:46] + '__cvar1'``).  The current
            # rules give every copy a name of its own.
            for copy, held in list(givers.items()):
                if isinstance(held, list):
                    givers[copy] = held[1]
                    for repeat in range(1, min(held[0], _REPEAT_LIMIT)):
                        givers[f'{copy}.{repeat:03d}'] = held[1]
            found: dict[str, set[str]] = {}
            # A cutout variant is named after the object it was cut from,
            # which keeps its own name as variant 0 and so is one of the
            # package's Parts: only those are tried as sources.
            sources = [
                (name, {identities[key]}) for key, name in by_stem.get(stem, ())
                if part_identities(name) & present
            ]
            for copy, drawn in givers.items():
                drawn = {drawn} if isinstance(drawn, str) else drawn
                copy_names = part_identities(copy) & present
                for identity in copy_names:
                    found.setdefault(identity, set()).update(drawn)
                if copy_names:
                    sources.append((copy, drawn))
            del givers
            # Cutout variants of different sources may share a legacy name
            # too (``name[:46] + '__cutN'``): Blender renamed the later ones
            # ``.001`` ... just as above (庄方宜墨韵 M19: C0's ``..._peishi1``
            # and ``..._peishi_s`` both cut ``..._0f9e1087_peish__cut1``-``5``,
            # C4's ``...&&swap`` and ``...&&__alt1`` both cut
            # ``...&&cheongsam_m__cut1``/``2``; the later one of each pair
            # holds ``.001``).
            merged: dict[str, set[str]] = {}
            for source, drawn in sources:
                merged.setdefault(source, set()).update(drawn)
            cut_givers: dict[str, list] = {}
            for source, drawn in merged.items():
                for cut in cut_copy_names(source, old):
                    held = cut_givers.setdefault(cut, [0, set()])
                    held[0] += 1
                    held[1].update(drawn)
            for cut, (count, drawn) in list(cut_givers.items()):
                for repeat in range(1, min(count, _REPEAT_LIMIT)):
                    cut_givers.setdefault(f'{cut}.{repeat:03d}', [0, set()])[1].update(drawn)
            for cut, (_count, drawn) in cut_givers.items():
                for identity in part_identities(cut) & present:
                    found.setdefault(identity, set()).update(drawn)
            copies[(stem, old)] = found
        return copies[(stem, old)]

    candidates: dict[str, frozenset[str]] = {}
    legacy_parts: list[str] = []
    for name in part_names:
        raw = part_identity_key(name)
        key = aliases.get(raw)
        if key is not None:
            candidates[name] = frozenset((key,))
            continue
        compact = _COMPACT_ID_RE.fullmatch(raw)
        found = frozenset(copy_identities(compact['stem'], False).get(raw, ())) if compact else frozenset()
        if not found and compact and legacy:
            found = frozenset(copy_identities(compact['stem'], True).get(raw, ()))
            if found:
                legacy_parts.append(name)
        candidates[name] = found
    if part_meshes:
        named: dict[str, set[str]] = {}
        for name, found in candidates.items():
            if len(found) == 1 and part_meshes.get(name):
                named.setdefault(part_meshes[name], set()).update(found)
        for name, found in candidates.items():
            narrowed = found & named.get(part_meshes.get(name, ''), set())
            if len(found) > 1 and narrowed:
                candidates[name] = frozenset(narrowed)
    return candidates, legacy_parts


def resolve_part_candidates(
    part_names, parsed, part_meshes: dict[str, str] | None = None,
) -> dict[str, frozenset[str]]:
    """Return ``{exported Part section name: identities of the source draws it may show}`` (``resolve_part_naming``)."""
    return resolve_part_naming(part_names, parsed, part_meshes)[0]


def resolve_part_keys(
    part_names, parsed, part_meshes: dict[str, str] | None = None,
) -> dict[str, str]:
    """Return ``{exported Part section name: comparison key}``.

    The key is the canonical identity of the one source draw the Part shows
    (``resolve_part_candidates``).  A Part that answers to no source draw, or
    to several that nothing tells apart, keeps its own key, so the caller can
    test membership in ``source_draw_identities`` to tell the cases apart.
    Legacy full-length, raw object-name, and continuous compact ids all
    resolve through the same alias map.
    """
    names = list(part_names)
    found = resolve_part_candidates(names, parsed, part_meshes)
    return {
        name: next(iter(found[name])) if len(found[name]) == 1 else part_identity_key(name)
        for name in names
    }


def canonical_part_keys(part_names, parsed, part_meshes: dict[str, str] | None = None) -> set[str]:
    """Return the comparison keys of exported Part section names (``resolve_part_keys``)."""
    return set(resolve_part_keys(part_names, parsed, part_meshes).values())


def _parse_key_switches(sections: dict[str, dict[str, str]]) -> dict[str, list[int]]:
    """Return ``{exported switch variable: [values in cycle order]}``."""
    switches: dict[str, list[int]] = {}
    for name, kv in sections.items():
        if not name.startswith('KeySwitch'):
            continue
        for key, value in kv.items():
            if not key.startswith('$'):
                continue
            try:
                switches[key] = [int(v) for v in value.split(',') if v.strip()]
            except ValueError:
                continue
    return switches


def _export_state_product(
    switches: dict[str, list[int]],
    max_states: int,
    default_values: dict[str, int] | None = None,
):
    """Return ``(states, total, truncated)`` for the exported switch product.

    A switch no ``visible=`` expression mentions carries no state and is
    dropped first, so it cannot push the product past the cap.  ``truncated``
    is true when the product is larger than ``max_states``; the states are
    then the sample of ``sample_product`` (the DrawPlan's rule), which keeps
    the default state first: it is the state a user is most likely to
    inspect.  A switch with no default takes the first value of its cycle.
    """
    variables = [v for v in switches]
    defaults = default_values or {}
    combos, total = sample_product(
        [switches[v] for v in variables],
        [defaults.get(v, switches[v][0]) for v in variables],
        max_states,
    )
    states = [dict(zip(variables, combo, strict=True)) for combo in combos]
    return states, total, total > max_states


#: The plan is built exhaustively up to this many states, the limit the
#: ``body_base`` adapter also uses; past it the comparison is a sample.
EXHAUSTIVE_STATE_LIMIT = 4096

#: ``switch_alignment`` builds its plan up to the export side's cap: a plan
#: of 138240 states takes 4 s, and a sampled side turns any mismatch into a
#: warning that proves nothing (Si Ink Mist, Tangtang in M18).
ALIGNMENT_PLAN_STATE_LIMIT = MAX_EXPORT_STATES


def _plan_solver(parsed, plan) -> _EvalContext:
    """Return a solver context over exactly the switches the plan enumerates."""
    from studio.pipeline.efmi.time_variables import parsed_time_variables

    time_variables = parsed_time_variables(parsed)
    return _EvalContext(
        {v: values for v, values in plan.switch_domains.items()
         if all(isinstance(x, int) for x in values)},
        {str(k): v for k, v in (parsed.defaults or {}).items()},
        set(parsed.dynamic_variables or ()),
        dict(parsed.toggle_aliases or {}),
        set(parsed.persist_variables or ()),
        {},
        time_variables,
    )


def _draw_is_comparable(ctx: _EvalContext, plan, conditions) -> bool:
    """Return whether a draw's visibility is decided by enumerated switches.

    The solver is given the alias-expanded condition, as the exporter is
    (``entry.py::object_condition_text``), so the answer is about what the
    author gated the draw on, not about the alias the parser folded it to.
    A draw is comparable when the result is decided: a box over plan
    switches, or constant.  An undecidable guard is not: the exporter leaves
    it unconditional and the plan likewise keeps it visible rather than hide
    geometry on a guess.  Runtime/time variables already folded to a constant
    by the shared solver are therefore still comparable.
    """
    if not conditions:
        return True
    ast = _parse_boolean_ast(combine_conditions(conditions))
    if ast is None:
        return False
    enumerated = set(plan.switch_domains)
    kind, boxes = ctx.eval_node(ast)
    if kind == _KIND_GUARD:
        return False
    return all(variable in enumerated for box in boxes for variable in box)


def _runtime_gated_variables(plan, conditions) -> list[str]:
    """Return the runtime-gate variables a draw's conditions mention.

    The DrawPlan classifies every condition variable it cannot enumerate
    (``DrawPlan.non_user``, reason -> variable).  A variable it reports as a
    runtime gate or time-driven state (``$lod_level``, per-frame input state
    such as a jet-mode flag) is set by the running game, not by a user switch.
    The caller only treats the draw as undecidable when the shared solver
    could not already fold the condition to a constant or switch box.
    """
    gates = {
        variable
        for variable, reason in plan.non_user.items()
        if reason in {'runtime gate', 'time-driven state'}
    }
    if not gates:
        return []
    return sorted(gates & set(_CONDITION_VARIABLE_RE.findall(combine_conditions(conditions))))


#: Variables in a condition text, after alias expansion.
_CONDITION_VARIABLE_RE = re.compile(r'\$[\\\w]+')


_AUTOLOD_PART_RE = re.compile(r'_autolod[1-9]\d*(?:_\d+)?$', re.IGNORECASE)


def export_naming(parsed, pkg_dir: Path) -> dict:
    """Report whether the package's copy Parts follow the current naming or a pre-M21 one.

    ``legacy_parts`` are the Parts only the old copy rules name
    (``resolve_part_naming``): the package was exported before M21 and its
    copy ids depend on the order Blender made the copies in.  The checks read
    such a package all the same; this says which naming they read it by.
    """
    if parsed is None:
        return {'naming': 'unknown', 'reason': 'no efmi source'}
    mod_ini = pkg_dir / 'mod.ini'
    if not mod_ini.is_file():
        mod_ini = pkg_dir / 'mod.ini.off'
    if not mod_ini.is_file():
        return {'naming': 'unknown', 'reason': 'no mod.ini'}
    sections = parse_export_ini(mod_ini)['sections']
    parts = [
        name for name, section in sections.items()
        if name.startswith('Part') and section and not _AUTOLOD_PART_RE.search(name)
    ]
    _found, legacy_parts = resolve_part_naming(
        parts, parsed, {name: sections[name].get('mesh', '') for name in parts},
    )
    return {
        'naming': 'legacy' if legacy_parts else 'current',
        'parts': len(parts),
        'legacy_parts': sorted(legacy_parts),
    }


def check_switch_alignment(parsed, pkg_dir: Path, max_states: int = MAX_EXPORT_STATES,
                           efmi: dict | None = None, export: dict | None = None) -> dict:
    """Invariant 2: every switch state shows the same draws in the export as in the plan.

    Both sides are reduced to a *family* of visible-draw sets, one set per
    state, and the two families are compared.  The package does not record
    which exported ``$switch_<id>`` stands for which source variable, so
    comparing families needs no name mapping.  It does record which Part is
    which draw: a Part id is built from the draw's Blender object name
    (``part_identities``), or from the name of a copy the exporter made of
    that object (``resolve_part_keys``), so both sides are keyed by the
    draw's id.

    Four kinds of draw are left out of both families and listed; each is a
    limit of the comparison, not a pass:

    - a draw gated by a runtime condition (``_draw_is_comparable``,
      ``_runtime_gated_variables``): neither side can place it in a user
      state, in ``excluded_undecided_draws`` and ``known_limitations``;
    - a source draw whose geometry is the official mesh it replaces and
      whose Part the export does not carry (``omitted_unmodified_draws``):
      the official mesh left in place already shows that geometry;
    - an exported Part whose geometry is the official mesh it replaces and
      which answers to no source draw (``excluded_official_passthrough_parts``):
      the official mesh redrawn as is;
    - a draw of a reduced-LOD tier the export drops
      (``lod_tier_duplicate_components``, ``omitted_lod_tier_draws``): the
      game shows it only at that LOD, the export shows the lower tier there.

    Copies of one draw take turns, so two Parts that show the same draw
    through the same material slot in one state are a mismatch too
    (``doubled_parts``): that state draws the geometry twice.

    A Part the source cannot account for is reported: an unknown id is kept
    as itself and shows as a mismatch.  When either side is sampled the
    result says so.  A mismatch is ``fail`` when both state spaces were
    walked whole and ``warn`` when either was a sample: the families then
    compared are both incomplete, so the mismatch is reported, not proved.
    When not one export Part answers to a source draw the package did not
    come from the current exporter's naming: the result then carries a
    ``stale_export`` entry in ``known_limitations`` and the mismatch is
    reported as it was, as evidence of nothing.
    """
    if parsed is None:
        return {'status': 'skip', 'reason': 'no efmi source'}
    mod_ini = pkg_dir / 'mod.ini'
    if not mod_ini.is_file():
        mod_ini = pkg_dir / 'mod.ini.off'
    sections = parse_export_ini(mod_ini)['sections']
    parts = [
        name for name, section in sections.items()
        if name.startswith('Part') and section and not _AUTOLOD_PART_RE.search(name)
    ]
    if not parts:
        return {'status': 'skip', 'reason': 'no Part sections'}
    with contextlib.redirect_stdout(io.StringIO()):
        plan = build_draw_plan(parsed, max_states=ALIGNMENT_PLAN_STATE_LIMIT)

    sources = expand_toggle_aliases(parsed)
    solver = _plan_solver(parsed, plan)
    identities = source_draw_identities(parsed)
    keymap = draw_key_map(parsed)
    comparable: dict[tuple, bool] = {}
    limitations: list[dict] = []
    for cid, component in parsed.components.items():
        for draw_index, draw in enumerate(component.draws):
            key = keymap[(cid, draw_index)]
            expanded = [expand_condition(c, sources) for c in draw.conditions]
            gates = _runtime_gated_variables(plan, expanded)
            decidable = _draw_is_comparable(solver, plan, expanded)
            comparable.setdefault(key, decidable)
            if gates and not decidable:
                limitations.append({
                    'kind': 'runtime_gated_draw',
                    'draw': draw_label(key),
                    'variables': gates,
                    'reason': 'shown only while a runtime state the switch keys cannot hold is active',
                })
    passthrough = efmi.get('passthrough_draws', set()) if efmi else set()
    lod_tiers = (efmi or {}).get('lod_tier_duplicates') or {}
    source_ids = set(identities.values())
    pre_export_keys = resolve_part_keys(
        parts, parsed, {name: sections[name].get('mesh', '') for name in parts},
    )
    export_source_ids = {key for key in pre_export_keys.values() if key in source_ids}
    # An exact-official source draw is visually covered by the official mesh
    # only when the export does not carry a Part for it.  If such a Part
    # exists it replaces the official mesh, so its visibility is checked like
    # any other draw.  A draw of a reduced-LOD tier the export drops
    # (``lod_tier_duplicate_components``) is shown by the game only at that
    # LOD; the export shows the family's lower tier instead, at every LOD.
    omitted_passthrough = {
        key for key in passthrough if identities.get(key) not in export_source_ids
    }
    omitted_lod_tiers = {
        key for key in identities
        if key[0] in lod_tiers and identities[key] not in export_source_ids
    }
    omitted_passthrough |= omitted_lod_tiers
    excluded = {
        draw_label(key) for key, ok in comparable.items() if not ok
    }

    def plan_key(key: tuple) -> str | None:
        """The comparison key of a planned draw: its Part id, or ``None`` when left out."""
        if not comparable[key] or key in omitted_passthrough:
            return None
        return identities[key]

    # Ids of the draws that take part in the comparison.
    compared_ids = {
        identities[key] for key, ok in comparable.items() if ok and key not in omitted_passthrough
    }

    # The exporter keeps one Part where two come out identical in every key
    # (``resource_dedupe.dedupe_part_sections``): two draws of one surface,
    # one material and one visibility (champagne C0 draws the same 83172
    # indices from two runtime branches).  A draw with no Part of its own is
    # then shown by the Part of a draw with the same triangles that the plan
    # shows in exactly the same states, and the plan names that twin for it.
    # A draw the export carries is never renamed, and neither is one whose
    # twin is shown in other states: a lost or misplaced variant is still a
    # mismatch.
    plan_states: list[set[str]] = []
    for state_key in plan.state_keys:
        visible = set()
        for cid, component in plan.components.items():
            for draw in component.states.get(state_key, ()):
                name = plan_key(planned_key(keymap, cid, draw))
                if name is not None:
                    visible.add(name)
        plan_states.append(visible)
    shown_in: dict[str, set[int]] = {}
    for index, visible in enumerate(plan_states):
        for name in visible:
            shown_in.setdefault(name, set()).add(index)
    surface_of = (efmi or {}).get('draw_surface_hashes') or {}
    exported_twins: dict[str, list[str]] = {}
    for key in sorted(surface_of, key=lambda k: identities.get(k, '')):
        if identities.get(key) in export_source_ids:
            exported_twins.setdefault(surface_of[key], []).append(identities[key])
    same_surface_as: dict[str, str] = {}
    for key, surface in surface_of.items():
        name = identities.get(key)
        if name is None or name in export_source_ids or name not in shown_in:
            continue
        twin = next(
            (other for other in exported_twins.get(surface, ())
             if shown_in.get(other) == shown_in[name]),
            None,
        )
        if twin is not None:
            same_surface_as[name] = twin
    plan_family = {
        frozenset(same_surface_as.get(name, name) for name in visible)
        for visible in plan_states
    }

    expressions = {name: sections[name].get('visible', '') for name in parts}
    used = {token for expr in expressions.values() for token in re.findall(r'\$\w+', expr)}
    unparsed = sorted(name for name, expr in expressions.items() if eval_visible_expr(expr, dict.fromkeys(used, 0)) is None)
    passthrough_parts = set()
    if export is not None and efmi and efmi.get('official'):
        passthrough_parts = official_passthrough_parts(
            export, efmi['official'], replace_targets(pkg_dir)[1]
        )
    export_keys: dict[str, str | None] = dict(pre_export_keys)
    unknown_parts: list[str] = []
    matched_parts = sum(1 for key in pre_export_keys.values() if key in source_ids)
    # A Part of a draw left out as runtime-gated is left out too.
    excluded_ids = {identities[key] for key, ok in comparable.items() if not ok}
    passthrough_ids = {identities[key] for key in omitted_passthrough if key in identities}
    for name in parts:
        if export_keys[name] in excluded_ids or export_keys[name] in passthrough_ids:
            export_keys[name] = None
        if export_keys[name] is not None and export_keys[name] not in compared_ids \
                and export_keys[name] not in source_ids and name not in passthrough_parts:
            # No draw of the source has this id: it stays as itself, so it
            # shows in the comparison instead of vanishing.
            unknown_parts.append(name)
    for name in passthrough_parts:
        # A passthrough export Part that answers to no source draw (for
        # example an imported official skill mesh) is visual identity, not a
        # replacement decision.  One that does answer to a source draw still
        # replaces that draw and is compared normally.
        if export_keys[name] not in source_ids:
            export_keys[name] = None
    # Only switches a compared Part's expression mentions carry state: the
    # family and the doubled-Part check read no other Part, so a switch that
    # gates only official passthrough or runtime-gated Parts adds states that
    # are identical here and would only push the product past the cap.
    compared_used = {
        token for name in parts if export_keys[name] is not None
        for token in re.findall(r'\$\w+', expressions[name])
    }
    switches = {
        v: values for v, values in _parse_key_switches(sections).items() if v in compared_used
    }
    states, total, truncated = _export_state_product(
        switches, max_states, (export or {}).get('persist') or {}
    )
    export_family: set[frozenset[str]] = set()
    # A draw and the copies the exporter made of it (disjunction boxes,
    # colour cells) take turns: in no state may two Parts that show one draw
    # through the same material slot be visible together, or the geometry is
    # drawn twice.  Material passes and per-slot Parts carry their own slot.
    slot_of = {name: sections[name].get('material_slot', '0') for name in parts}
    doubled: dict[tuple[str, ...], dict] = {}
    for state in states:
        shown = [
            name for name in parts
            if export_keys[name] is not None and eval_visible_expr(expressions[name], state) is not False
        ]
        export_family.add(frozenset(export_keys[name] for name in shown))
        by_slot: dict[tuple[str, str], list[str]] = {}
        for name in shown:
            by_slot.setdefault((export_keys[name], slot_of[name]), []).append(name)
        for together in by_slot.values():
            if len(together) > 1 and tuple(together) not in doubled:
                doubled[tuple(together)] = {
                    'parts': together,
                    'example_state': ','.join(f'{k}={v}' for k, v in sorted(state.items())),
                }

    only_export = export_family - plan_family
    only_plan = plan_family - export_family
    mismatches = []
    for family, other, side in (
        (only_export, plan_family, 'export'),
        (only_plan, export_family, 'plan'),
    ):
        for visible in sorted(only_export if side == 'export' else only_plan, key=lambda s: (len(s), sorted(s)))[:3]:
            # Ties on the distance are broken by content, not by set order:
            # set iteration follows string hashing, so the reported nearest
            # state (and the report) would change with PYTHONHASHSEED.
            nearest = min(
                other, key=lambda s: (len(s ^ visible), len(s), sorted(s))
            ) if other else frozenset()
            mismatches.append({
                'side': side,
                'shown_here_not_there': sorted(visible - nearest)[:8],
                'shown_there_not_here': sorted(nearest - visible)[:8],
            })
    sampled = truncated or plan.truncated
    mismatches_found = bool(only_export or only_plan or doubled)
    # A Part answers to a source draw when its id is one the current exporter
    # would give a draw.  When none does, the export did not come from the
    # current exporter's naming (a package exported before it changed), so
    # the comparison has nothing to stand on and the warning says so instead
    # of blaming the draw logic.  One matching Part is enough to keep the
    # comparison meaningful: the others are then reported one by one in
    # ``unknown_parts``.
    if not matched_parts:
        limitations.append({
            'kind': 'stale_export',
            'parts': sorted(parts),
            'reason': STALE_EXPORT_REASON,
        })
    # A mismatch found in a sample is still a mismatch, but with a state
    # space neither side walked whole it is not proof of one: the families
    # compared are both incomplete.  It is reported, as a warning; only a
    # comparison of whole state spaces fails.
    status = ('ok' if not mismatches_found else 'warn' if sampled else 'fail')
    result = {
        'status': status,
        'export_state_count': len(states),
        'export_total_state_count': total,
        'sampled': sampled,
        'plan_state_count': len(plan.state_keys),
        'plan_total_state_count': plan.total_state_count,
        'compared_draws': sum(
            1 for key, ok in comparable.items() if ok and key not in omitted_passthrough
        ),
        'excluded_undecided_draws': sorted(excluded),
        'official_passthrough_draws': sorted(draw_label(key) for key in passthrough),
        'omitted_unmodified_draws': sorted(
            draw_label(key) for key in omitted_passthrough - omitted_lod_tiers
        ),
        'omitted_lod_tier_draws': sorted(draw_label(key) for key in omitted_lod_tiers),
        'shown_by_identical_twin': sorted(
            draw_label(key) for key in identities if identities[key] in same_surface_as
        ),
        'official_passthrough_parts': sorted(passthrough_parts),
        'excluded_official_passthrough_parts': sorted(
            name for name in passthrough_parts if export_keys.get(name) is None
        ),
        'unknown_parts': sorted(unknown_parts),
        'known_limitations': limitations,
        'unparsed_expressions': unparsed,
        'mismatches': mismatches,
        'doubled_parts': [doubled[key] for key in sorted(doubled)][:8],
    }
    return result


def replace_targets(pkg_dir: Path) -> tuple[dict[int, str], dict[str, str]]:
    """Return ``({component id: official asset}, {Part name: official asset})``.

    Both come from the package's Replace sections: ``parts`` lists the Parts
    that replace ``target.asset``.  A Part id starts with ``C<component id>_``
    when it is an author's draw, or with another name when it redraws an
    imported official Part.
    """
    mod_ini = pkg_dir / 'mod.ini'
    if not mod_ini.is_file():
        mod_ini = pkg_dir / 'mod.ini.off'
    targets: dict[int, str] = {}
    part_targets: dict[str, str] = {}
    for name, section in parse_export_ini(mod_ini)['sections'].items():
        if not name.startswith('Replace'):
            continue
        target = section.get('target.asset', '')
        if not target:
            continue
        for part in (section.get('parts') or '').split(','):
            part = part.strip()
            if not part:
                continue
            part_targets[part] = target
            found = re.match(r'PartC(\d+)_', part)
            if found:
                targets.setdefault(int(found.group(1)), target)
    return targets, part_targets


def exported_targets(pkg_dir: Path) -> dict[int, str]:
    """Return ``{component id: official mesh}`` from the package's Replace sections.

    Each author draw's Part id is ``PartC<component id>_...`` and its Replace
    section names the mesh that Part replaces, so the package records the
    grouping invariant 1 needs without a Blender slot map.
    """
    return replace_targets(pkg_dir)[0]


def overlap_targets(pkg_dir: Path, efmi) -> dict[int, str]:
    """Return the Replace grouping for overlap, including omitted unmodified draws.

    The export has no ``Replace`` entry for a source draw it intentionally
    leaves to the official mesh (for example an unmodified iris or hair
    shadow).  The package therefore cannot name that component's target, but
    the independent official-mesh match in ``efmi['comp_info']`` can.  Fill
    only those gaps; package Replace data stays authoritative where present.
    """
    targets = exported_targets(pkg_dir)
    for cid, info in (efmi.get('comp_info') or {}).items():
        official = (info or {}).get('official_mesh')
        if cid not in targets and official:
            targets[cid] = str(official).rsplit('.mesh', 1)[0]
    return targets


def official_surfaces(mesh: dict) -> list[frozenset | None]:
    """Return the triangle sets an official mesh draws: itself, and each of its submeshes."""
    surfaces = [surface_digest(mesh['vertices'], mesh['indices'])]
    for sub in mesh['submeshes']:
        surfaces.append(surface_digest(
            mesh['vertices'], mesh['indices'][int(sub[1]):int(sub[1]) + int(sub[2])]
        ))
    return surfaces


def official_passthrough_parts(export, official: list[dict], part_targets: dict[str, str]) -> set[str]:
    """Return the exported Parts whose triangles are those of the mesh they replace.

    Such a Part shows the official geometry unchanged (the whole mesh, or one
    of its submeshes); the source mod shows the same geometry by drawing the
    same triangles, so the two are one and the same surface.  Decided on the
    vertex and index data, never on the Part's name.
    """
    by_asset = {mesh['file'].rsplit('.', 1)[0]: mesh for mesh in official}
    surfaces_by_file: dict[str, list[frozenset | None]] = {}
    passed: set[str] = set()
    for mesh in export['meshes']:
        target = by_asset.get(part_targets.get(mesh['part']) or '')
        if target is None or 'surface' not in mesh:
            continue
        if target['file'] not in surfaces_by_file:
            surfaces_by_file[target['file']] = official_surfaces(target)
        surfaces = surfaces_by_file[target['file']]
        if any(same_surface(mesh['surface'], want) for want in surfaces):
            passed.add(mesh['part'])
    return passed


def source_uv_channels(buffers: dict, official_uvs: dict[int, int]) -> dict[int, int]:
    """Return the UV channels a draw's VB1 carries, as ``{channel: components}``.

    Channel numbers follow the exporter: the decoded channels, moved to the
    channel the official mesh uses (``buffers.texcoord_channel_moves``).
    """
    from studio.pipeline.efmi.buffers import texcoord_channel_moves

    dims = {0: 2}
    for channel, values in (buffers.get('extra_uvs') or {}).items():
        shape = getattr(values, 'shape', ())
        if len(shape) == 2 and shape[1] in (2, 4):
            dims[int(channel)] = int(shape[1])
    for src, dst in texcoord_channel_moves(dims, official_uvs).items():
        dims[dst] = dims.pop(src)
    return dims


def _uv_corners(positions, uv, indices):
    """Pair UV0 by triangle and corner position, independent of vertex IDs and winding."""
    if positions is None or uv is None or indices is None:
        return None
    indices = np.asarray(indices)
    if (not indices.size or indices.size % 3 or indices.min() < 0
            or indices.max() >= min(len(positions), len(uv))):
        return None
    triangles = indices.reshape(-1, 3)
    xyz = np.rint(np.asarray(positions, dtype=np.float64)[:, :3] * 1e5).astype('<i8')
    order = np.lexsort(xyz[triangles].transpose(2, 0, 1), axis=1)
    corners = np.take_along_axis(triangles, order, axis=1)
    keys = xyz[corners].reshape(-1, 9)
    # Coincident triangles and collapsed corners cannot establish a unique correspondence.
    if np.any(np.all(np.diff(keys.reshape(-1, 3, 3), axis=1) == 0, axis=2)):
        return None
    sequence = np.lexsort(keys.T)
    ordered = keys[sequence]
    if np.any(np.all(ordered[1:] == ordered[:-1], axis=1)):
        return None
    values = np.asarray(uv)[corners[sequence]]
    if not np.isfinite(values).all():
        return None
    return hashlib.sha256(ordered.tobytes()).digest(), values


def check_uv_channels(export, efmi=None) -> dict:
    """Fail when an exported mesh lacks a UV channel its source draw carries.

    The source side is what the draw's VB1 decodes to (``source_uv_channels``);
    a channel the official mesh has but the author's buffer does not is not
    the export's to supply and is only counted.  A Part several draws could
    give is judged only when they all carry the same channels.
    """
    parsed = (efmi or {}).get('parsed')
    channels = (efmi or {}).get('draw_uv_channels') or {}
    if parsed is None or not channels:
        return {'status': 'skip', 'reason': 'no efmi source'}
    identities = source_draw_identities(parsed)
    by_identity = {identity: key for key, identity in identities.items()}
    part_candidates = resolve_part_candidates(
        [mesh['part'] for mesh in export['meshes']], parsed,
        {part['part']: part.get('mesh_ref', '') for part in export.get('parts') or ()},
    )
    checked = 0
    undecided = 0
    missing = []
    comparisons = []
    source_corners = efmi.get('draw_uv_corners', {})
    for mesh in export['meshes']:
        if 'uv_dimensions' not in mesh:
            continue
        found = {
            tuple(sorted(channels[by_identity[identity]].items()))
            for identity in part_candidates.get(mesh['part'], ())
            if by_identity.get(identity) in channels
        }
        if len(found) != 1:
            undecided += bool(found)
            continue
        checked += 1
        candidates = part_candidates.get(mesh['part'], ())
        if len(candidates) == 1:
            key = by_identity.get(next(iter(candidates)))
            if key in source_corners:
                digest, uv = source_corners[key]
                actual = _uv_corners(mesh.get('positions'), mesh.get('uv0'), mesh.get('indices'))
                if actual and actual[0] == digest:
                    error = np.abs(uv - actual[1])
                    comparisons.append({'part': mesh['part'], 'triangles': len(uv),
                                        'max_abs_uv0': float(error.max()),
                                        'changed_triangles': int((error > 1e-6).any(axis=(1, 2)).sum())})
        expected = dict(next(iter(found)))
        exported = mesh['uv_dimensions']
        lost = sorted(ch for ch, dim in expected.items() if exported.get(ch) != dim)
        if lost:
            missing.append({
                'part': mesh['part'],
                'source': {f'UV{ch}': dim for ch, dim in sorted(expected.items())},
                'exported': {f'UV{ch}': dim for ch, dim in sorted(exported.items())},
            })
    changed = [r for r in comparisons if r['changed_triangles']]
    return {
        'status': 'fail' if missing else 'warn' if changed else 'ok',
        'uv0_checked': len(comparisons),
        'uv0_changed': len(changed),
        'uv0_comparisons': (changed + [r for r in comparisons if not r['changed_triangles']])[:24],
        'checked_meshes': checked,
        'undecided_meshes': undecided,
        'missing_channel_meshes': len(missing),
        'missing': missing[:8],
    }


#: Official-frame transfer threshold of ``materials.transfer_author_channels``.
FRAME_TRANSFER_MIN_COVERAGE = 0.8
#: Largest angle an inherited official normal may move through export.
NORMAL_TOLERANCE_DEG = 2.0


def _angles_deg(a, b):
    an = np.linalg.norm(a, axis=1)
    bn = np.linalg.norm(b, axis=1)
    dot = np.einsum('ij,ij->i', a, b) / np.maximum(an * bn, 1e-12)
    return np.degrees(np.arccos(np.clip(dot, -1.0, 1.0)))


def check_normals(export, efmi, pkg_dir: Path) -> dict:
    """Compare exported normals with a replay of the official-frame transfer.

    For each author Part the official mesh it replaces is matched vertex by
    vertex with ``materials.match_official_vertices`` (the exporter's own
    rule, on the exported positions and UV0).  Where the replayed exact
    coverage reaches the transfer threshold, every vertex the replay gives
    an official vertex must carry that vertex's official normal: one that
    moved by more than ``NORMAL_TOLERANCE_DEG`` fails.  Below the threshold
    the transfer does not run; those Parts are only counted, with how far the
    matched vertices' normals are from the official ones (what opening the
    threshold would change).  Unmatched vertices keep the author's normal,
    which has no reference to compare with.
    """
    from studio.pipeline.blender.export.materials import match_official_vertices

    official = {m['name'].casefold(): m for m in (efmi or {}).get('official') or ()}
    if not official:
        return {'status': 'skip', 'reason': 'no official meshes'}
    part_targets = replace_targets(pkg_dir)[1]
    checked = gated = 0
    failing = []
    gated_parts = []
    moved_total = matched_total = 0

    def quantize(values):
        return np.rint(values.astype(np.float64) * 100000.0).astype(np.int64)

    for mesh in export['meshes']:
        target = official.get(part_targets.get(mesh.get('part', ''), '').casefold())
        if (
            target is None or not mesh.get('part', '').startswith('PartC')
            or mesh.get('normals') is None or mesh.get('uv0') is None
            or target.get('normals') is None or target.get('uv0') is None
        ):
            continue
        frames = target['normals'] if target.get('tangents') is None else np.concatenate(
            [target['tangents'], target['normals']], axis=1)
        matches, counts = match_official_vertices(
            quantize(mesh['positions']), quantize(mesh['uv0']), mesh['indices'].reshape(-1, 3),
            quantize(target['vertices']), quantize(target['uv0']), target['indices'].reshape(-1, 3),
            frames,
        )
        n = len(matches)
        hit = matches >= 0
        if not n or not hit.any():
            continue
        angles = _angles_deg(mesh['normals'][hit], target['normals'][matches[hit]])
        coverage = counts['exact'] / n
        row = {
            'part': mesh['part'], 'coverage': round(coverage, 3), 'matched': int(hit.sum()),
            'moved': int((angles > NORMAL_TOLERANCE_DEG).sum()),
            'median_deg': round(float(np.median(angles)), 2),
            'max_deg': round(float(angles.max()), 1),
        }
        if coverage < FRAME_TRANSFER_MIN_COVERAGE:
            gated += 1
            gated_parts.append(row)
            continue
        checked += 1
        matched_total += row['matched']
        moved_total += row['moved']
        if row['moved']:
            failing.append(row)
    gated_parts.sort(key=lambda r: -r['matched'])
    return {
        'status': 'fail' if failing else 'ok',
        'checked_parts': checked,
        'matched_vertices': matched_total,
        'moved_vertices': moved_total,
        'failing': failing[:8],
        'gated_parts': gated,
        'gated_matched_vertices': sum(r['matched'] for r in gated_parts),
        'gated_differing_vertices': sum(r['moved'] for r in gated_parts),
        'gated': gated_parts[:8],
    }


def check_inflation(export, efmi=None) -> dict:
    """Report how far each exported mesh duplicates vertex positions, against its source draw.

    A mesh repeats a position wherever the author split one vertex into
    several for a UV or normal seam.  That is in the source buffer already, so
    it is not something the export added: the mesh is judged by how much more
    it duplicates than the source draw it was made from (``ratio_delta``).
    A mesh with no source draw to compare (an official mesh redrawn as is) is
    listed with ``source_ratio=None`` and not judged.
    """
    per_mesh = []
    parsed = (efmi or {}).get('parsed')
    identities = source_draw_identities(parsed) if parsed is not None else {}
    # A Part whose name several draws could give is still judged when every
    # one of them has the same split: then the comparison does not depend on
    # which it is.
    part_candidates = (
        resolve_part_candidates(
            [mesh['part'] for mesh in export['meshes']], parsed,
            {part['part']: part.get('mesh_ref', '') for part in export.get('parts') or ()},
        )
        if parsed is not None else {}
    )
    by_identity = {identity: key for key, identity in identities.items()}
    splits = (efmi or {}).get('draw_splits') or {}

    def source_split(part: str):
        found = {splits.get(by_identity.get(identity)) for identity in part_candidates.get(part, ())}
        return next(iter(found)) if len(found) == 1 else None
    worst_delta = 0.0
    worst_ratio = 1.0
    for mesh in export['meshes']:
        pos = mesh.get('positions')
        if pos is None or not len(pos):
            continue
        n = len(pos)
        distinct = len(np.unique(np.round(pos, 5), axis=0))
        ratio = n / max(1, distinct)
        worst_ratio = max(worst_ratio, ratio)
        split = source_split(mesh['part'])
        source_ratio = (split[0] / max(1, split[1])) if split else None
        delta = ratio - source_ratio if source_ratio is not None else None
        if delta is not None:
            worst_delta = max(worst_delta, delta)
        if ratio > _INFLATION_REPORT_RATIO:
            per_mesh.append({
                'part': mesh['part'],
                'vertices': n,
                'distinct_positions': distinct,
                'ratio': round(ratio, 3),
                'source_ratio': round(source_ratio, 3) if source_ratio is not None else None,
                'ratio_delta': round(delta, 3) if delta is not None else None,
            })
    # A mesh is inflated by the export when it repeats at least this much
    # more of its positions than its source draw does.  0.05 is five times the
    # float error of a Blender round trip (which never merges or splits a
    # vertex) and well under the smallest real split, a single seam vertex
    # doubled in a 40-vertex mesh (delta 0.025 for 1 in 40... see the tests),
    # so it separates noise from a lost custom-normal or UV split.
    inflated = [m for m in per_mesh if m['ratio_delta'] is not None and m['ratio_delta'] > _INFLATION_DELTA]
    status = 'ok'
    if any(m['ratio_delta'] > _INFLATION_FAIL_DELTA for m in inflated):
        status = 'fail'
    elif inflated:
        status = 'warn'
    return {
        'status': status,
        'worst_ratio': round(worst_ratio, 3),
        'worst_ratio_delta': round(worst_delta, 3),
        'inflated_meshes': sorted(inflated, key=lambda x: -x['ratio_delta'])[:8],
        'split_meshes': sorted(per_mesh, key=lambda x: -x['ratio'])[:8],
    }


#: Meshes above this duplication ratio are listed (they repeat a position).
_INFLATION_REPORT_RATIO = 1.15
#: Duplication the export added over the source draw: warn above, fail at
#: double this.
_INFLATION_DELTA = 0.05
_INFLATION_FAIL_DELTA = 0.4
# ---------------------------------------------------------------------------
# Material legality (roadmap 2.3 invariant 3)
# ---------------------------------------------------------------------------

#: Edit key kinds the runtime EFFMAT parser accepts, plus its header keys
#: (``upstream/EFF/src/eiem_author_material_edits.h``).  A key of
#: any other kind throws there and the whole Material is rejected.
EFFMAT_EDIT_KINDS = frozenset({
    'float', 'int', 'value4', 'color', 'texture_scale', 'texture_offset',
    'keyword', 'remove', 'tag', 'texture', 'render_queue',
    'format', 'version', 'overrides', 'source', 'name', 'shader',
})


def _effmat_lines(path: Path) -> list[str] | None:
    """Return the lines of a material payload, or ``None`` when there is none.

    Covers both spellings the exporter writes: plain-text ``format=EFFMAT``
    and a Format-3 kind-2 envelope whose payload is the same text.
    """
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    if raw.startswith(b'format=EFFMAT'):
        payload = raw
    elif raw.startswith(b'EFF_AUTHOR_FILE3') and len(raw) >= 72:
        try:
            _magic, _version, kind, metadata_bytes, payload_bytes = struct.unpack('<16sIIQQ', raw[:40])
        except struct.error:
            return None
        if kind != 2:
            return None
        payload = raw[72 + metadata_bytes:72 + metadata_bytes + payload_bytes]
    else:
        return None
    try:
        return payload.decode('utf-8-sig', 'strict').splitlines()
    except UnicodeDecodeError:
        return None


def check_material_edits(pkg_dir: Path) -> dict:
    """Invariant 3: every ``.mat`` edit key uses a kind the runtime accepts.

    Scans ``.mat`` files and ``materials/*.effres`` resources.  An unknown
    kind makes the runtime reject that Material, so the mod falls back to the
    official one; the offending keys are reported per file.
    """
    bad: dict[str, list[str]] = {}
    scanned = 0
    for path in sorted(pkg_dir.rglob('*')):
        if not path.is_file():
            continue
        suffix = path.suffix.lower()
        if not (suffix == '.mat' or (suffix == '.effres' and path.parent.name.lower() == 'materials')):
            continue
        lines = _effmat_lines(path)
        if lines is None:
            continue
        scanned += 1
        keys = set()
        for line in lines:
            line = line.strip()
            if not line or line.startswith((';', '#')) or '=' not in line:
                continue
            key = line.split('=', 1)[0].strip()
            if key.split('.', 1)[0] not in EFFMAT_EDIT_KINDS:
                keys.add(key)
        if keys:
            bad[path.relative_to(pkg_dir).as_posix()] = sorted(keys)
    if not scanned:
        return {'status': 'skip', 'reason': 'no material resources in the package'}
    return {
        'status': 'fail' if bad else 'ok',
        'materials_scanned': scanned,
        'bad_keys': [{'file': name, 'keys': keys} for name, keys in sorted(bad.items())][:12],
    }


# ---------------------------------------------------------------------------
# Source geometry (roadmap 2.3 invariant 1)
# ---------------------------------------------------------------------------

#: Vertices closer than this on every axis count as the same point.  0.01 mm
#: is far below any authored offset between separate shells and well above
#: the float error of a buffer round trip.
_COINCIDENT_TOLERANCE = 1e-5

#: Two draws count as the same surface when they share at least this many
#: vertex positions *and* at least this fraction of the smaller draw.  Both
#: are needed: a seam between two neighbouring meshes shares a handful of
#: vertices however large the draws are, and a tiny sub-mesh can share many
#: with a big one while being a layer drawn over it rather than a copy.
_COINCIDENT_MIN_VERTICES = 16
_COINCIDENT_MIN_FRACTION = 0.1


def missing_buffer_reason(parsed, mod_dir: Path) -> str | None:
    """Return why the mod's vertex buffers cannot be read, or ``None`` if they can.

    Checked before any decode so a summary can say its numbers are
    unavailable rather than report the empty result a missing file leaves.
    """
    # A component's mesh streams are whatever its ``ib`` and ``vb0`` bind
    # to.  Mod authors name the resources freely (``Resource102``,
    # ``Resource_IB``, ``Meshes/...-Index.buf``), so the resource *name*
    # says nothing; the binding does.  Per-vertex streams a draw does not
    # use (``vb1`` onwards) are left to the decoder.
    drawn = [component for component in parsed.components.values() if component.draws]
    absent: list[str] = []
    for component in drawn:
        for draw in component.draws:
            names = dict(component.resources or {})
            names.update(draw.resources or {})
            for slot in ('ib', 'vb0'):
                resource = (parsed.resources or {}).get(names.get(slot))
                # No resource, or a buffer with no file (an in-memory pool): the
                # decoder resolves where such bytes come from, or fails trying.
                if resource is None or not resource.filename:
                    continue
                filename = resource.normalized_filename
                if not (mod_dir / filename).is_file() and filename not in absent:
                    absent.append(filename)
    if absent:
        return f'{len(absent)} declared mesh buffer file(s) are absent, e.g. {absent[0]}'
    if not drawn:
        return 'the mod has no component with a draw'
    return None


def load_draw_geometry(parsed, mod_dir: Path) -> tuple[dict, str | None]:
    """Return ``({(cid, first, count): {'z', 'points', 'triangles'}}, reason)``.

    ``reason`` explains why the geometry is unavailable when it is; the
    dict is then empty.  Each draw is read from its own ``ib``/``vb0``
    binding (``decode_draw_buffers``), so a draw that rebinds another
    component's index buffer is read from that buffer, not from its
    component's.  ``points`` are the quantised (x, y, z) keys of the draw's
    vertices and ``triangles`` the set of its triangles (as corner-key
    triples), for the coincident-surface tests.
    """
    reason = missing_buffer_reason(parsed, mod_dir)
    if reason is not None:
        return {}, reason
    geometry: dict[tuple, dict] = {}
    decoded: dict[tuple, dict | None] = {}
    failures: list[str] = []
    keymap = draw_key_map(parsed)
    for cid, component in sorted(parsed.components.items()):
        for draw_index, draw in enumerate(component.draws):
            draw_key = keymap[(cid, draw_index)]
            buffers = decode_draw_buffers(mod_dir, parsed, component, draw, decoded)
            if buffers is None:
                if f'C{cid}' not in failures:
                    failures.append(f'C{cid}')
                continue
            indices = np.asarray(buffers['ib'])
            positions = buffers['positions']
            span = indices[draw.first:draw.first + draw.count]
            if span.size == 0:
                continue
            used = np.unique(span)
            used = used[(used >= 0) & (used < len(positions))]
            point_records = _quantized_position_records(positions[used], _COINCIDENT_TOLERANCE)
            in_range = span[(span >= 0) & (span < len(positions))]
            if in_range.size == 0:
                continue
            triangle_span = in_range[:in_range.size // 3 * 3]
            triangle_records = _ordered_triangle_records(positions, triangle_span, _COINCIDENT_TOLERANCE)
            if triangle_records is None:
                triangle_records = np.empty(0, dtype='S72')
            # Corner keys rather than vertex ids: a triangle another draw
            # builds from its own vertices at the same positions is the same.
            geometry[draw_key] = {
                'z': (float(positions[in_range, 2].min()), float(positions[in_range, 2].max())),
                'points': frozenset(record.tobytes() for record in np.unique(point_records)),
                'triangles': frozenset(record.tobytes() for record in np.unique(triangle_records)),
            }
    if failures and not geometry:
        return {}, 'mesh buffers failed to decode: ' + ', '.join(failures[:4])
    return geometry, None


def draw_z_summary(parsed, mod_dir: Path) -> dict:
    """Return the per-draw ``z`` ranges of the mod's draws.

    The snapshot (roadmap 2.4) stores this instead of geometry: it is what
    invariant 1 needs, it is small, and it carries no authored vertex data.
    When the buffers are absent the result says so and holds no numbers.
    """
    geometry, reason = load_draw_geometry(parsed, mod_dir)
    if reason is not None:
        return {
            'status': 'unavailable',
            'reason': reason,
            'draw_count': sum(len(c.draws) for c in parsed.components.values()),
        }
    return {
        'status': 'ok',
        'draw_count': len(geometry),
        'ranges': {
            draw_label(key): [round(low, 4), round(high, 4)]
            for key, draw in sorted(geometry.items())
            for low, high in (draw['z'],)
        },
    }


#: Why two draws draw one surface in the same state, in report order.
OVERLAP_CAUSES = (
    'same_range_guard_variant',
    'shared_index_range',
    'disjoint_range_exclusive_branch',
)


def _index_spans(parsed, keymap: dict[tuple[int, int], tuple]) -> dict[tuple, tuple[str, int, int]]:
    """Return ``{draw key: (index buffer resource, first, end)}`` for every draw."""
    from studio.pipeline.efmi.buffers import draw_resource_names

    return {
        keymap[(cid, index)]: (
            draw_resource_names(component, draw).get('ib', ''),
            draw.first,
            draw.first + draw.count,
        )
        for cid, component in parsed.components.items()
        for index, draw in enumerate(component.draws)
    }


def _shares_index_range(left: tuple[str, int, int] | None, right: tuple[str, int, int] | None) -> bool:
    """Whether two draws read intersecting index ranges of one index buffer."""
    if left is None or right is None or not left[0] or left[0] != right[0]:
        return False
    return max(left[1], right[1]) < min(left[2], right[2])


def _guard_variant_pairs(groups: list[dict], keymap: dict[tuple[int, int], tuple]) -> set[frozenset]:
    """Return the draw keys of every pair of members of one guard-variant group.

    ``groups`` is ``guard_variants.find_guard_variants`` output and ``keymap``
    maps ``(component id, draw index)`` to the key ``check_overlap`` reports.
    """
    return {
        frozenset((keymap[(group['component'], a['index'])], keymap[(group['component'], b['index'])]))
        for group in groups
        for i, a in enumerate(group['members'])
        for b in group['members'][i + 1:]
    }


def check_overlap(parsed, mod_dir: Path, targets: dict[int, str] | None = None, plan=None) -> dict:
    """Invariant 1: no two simultaneously visible Parts of one Replace draw the same surface.

    Every overlapping pair carries a ``cause``: ``same_range_guard_variant``
    (both draws are members of one group of draws that differ only by a
    runtime guard, see ``studio.pipeline.efmi.guard_variants``) or
    ``shared_index_range`` (both read intersecting ranges of one index
    buffer, so the source draws those triangles twice as well: Zhuang Fangyi
    Shu's ``$cloth`` range contains its ``$choker`` and ``$earrings``
    ranges, each in its own ``if``) or ``disjoint_range_exclusive_branch``
    (the draws cover different index ranges: two mutually exclusive branches
    that each draw their own geometry over the same surface).  The cause
    explains a failure; it never decides it.

    Three steps, each narrowing the last:

    1. Same Replace target: only Parts replacing the same official mesh
       compete for depth.
    2. Same switch state, overlapping ``z`` range: the ``z`` band alone is
       not proof.  Stockings over legs and a jacket over a shirt legitimately
       overlap in ``z``, so an overlap here is only a candidate.
    3. Shared vertices, then shared triangles: two draws are the same
       surface when they share a substantial number of vertex positions
       *and* a substantial number of triangles.  Sharing vertices alone is
       not a copy: a flat patch laid over a mesh (a decal, an eye shadow)
       is built from the mesh's own vertices but has no triangle in common
       with it.  Such a pair is listed as a shared-vertex layer, not as an
       overlap.

    The source mod is the only place both the state and the geometry are
    known, so the check runs on it rather than on the export.

    ``targets`` maps a component id to the official mesh it replaces.  The
    parse does not record that (a component names its target only by hash;
    the exporter resolves the hash to a mesh in its slot map), so without
    ``targets`` step 1 cannot group draws and *every* pair is considered.
    That widens the candidates, never narrows them, and the result says the
    grouping was not applied.
    """
    if parsed is None:
        return {'status': 'skip', 'reason': 'no efmi source'}
    geometry, reason = load_draw_geometry(parsed, mod_dir)
    if reason is not None:
        return {'status': 'skip', 'reason': f'vertex buffers unavailable: {reason}'}
    if plan is None:
        with contextlib.redirect_stdout(io.StringIO()):
            plan = build_draw_plan(parsed, max_states=EXHAUSTIVE_STATE_LIMIT)
    target_of = {cid: str(targets[cid]) for cid in parsed.components if cid in (targets or {})}
    with_draws = sum(1 for c in parsed.components.values() if c.draws)
    fully_grouped = len(target_of) == with_draws

    def compete(left: int, right: int) -> bool:
        """Whether draws of components ``left`` and ``right`` replace the same mesh."""
        if left in target_of and right in target_of:
            return target_of[left] == target_of[right]
        # A component whose target is unknown is compared with everything.
        return True

    keymap = draw_key_map(parsed)
    groups = find_guard_variants(
        parsed.components, solved_visibility(plan, parsed.components)
    )
    guard_pairs = _guard_variant_pairs(groups, keymap)
    spans = _index_spans(parsed, keymap)
    # Geometry does not depend on the switch state, so solve it once per
    # pair of draws and only test visibility per state afterwards.
    draws = sorted(geometry)
    coincident: dict[tuple[tuple, tuple], dict] = {}
    for index, left in enumerate(draws):
        for right in draws[index + 1:]:
            if not compete(left[0], right[0]):
                continue
            low_left, high_left = geometry[left]['z']
            low_right, high_right = geometry[right]['z']
            # A band of zero height (a flat shell) still meets another that
            # touches it; only bands that lie apart are ruled out here.
            if min(high_left, high_right) < max(low_left, low_right):
                continue
            shared = len(geometry[left]['points'] & geometry[right]['points'])
            smaller = min(len(geometry[left]['points']), len(geometry[right]['points']))
            fraction = shared / smaller if smaller else 0.0
            shared_triangles = len(geometry[left]['triangles'] & geometry[right]['triangles'])
            if not shared_triangles and (
                shared < _COINCIDENT_MIN_VERTICES or fraction < _COINCIDENT_MIN_FRACTION
            ):
                continue
            smaller_triangles = min(len(geometry[left]['triangles']), len(geometry[right]['triangles']))
            triangle_fraction = shared_triangles / smaller_triangles if smaller_triangles else 0.0
            # Even one exactly shared triangle is strong evidence of a copied
            # surface: neighbouring shells may share border vertices, but they
            # do not normally reuse the same three corners in connectivity.
            is_copy = shared_triangles > 0
            coincident[(left, right)] = {
                'pair': (left, right),
                'draws': [draw_label(left), draw_label(right)],
                'shared_vertices': shared,
                'fraction_of_smaller': round(fraction, 4),
                'shared_triangles': shared_triangles,
                'triangle_fraction_of_smaller': round(triangle_fraction, 4),
                'shares_triangles': is_copy,
                'z_overlap': [round(max(low_left, low_right), 4), round(min(high_left, high_right), 4)],
                'states': [],
                'shown_together': False,
                'cause': (
                    'same_range_guard_variant' if frozenset((left, right)) in guard_pairs
                    else 'shared_index_range'
                    if _shares_index_range(spans.get(left), spans.get(right))
                    else 'disjoint_range_exclusive_branch'
                ),
            }

    for state_key in plan.state_keys:
        shown = {
            planned_key(keymap, cid, draw) for cid, component in plan.components.items()
            for draw in component.states.get(state_key, ())
        }
        for found in coincident.values():
            if found['pair'][0] in shown and found['pair'][1] in shown:
                found['shown_together'] = True
                if found['shares_triangles']:
                    found['states'].append(state_key)

    def listed(found: dict) -> dict:
        return {
            'draws': found['draws'],
            'shared_vertices': found['shared_vertices'],
            'fraction_of_smaller': found['fraction_of_smaller'],
            'shared_triangles': found['shared_triangles'],
            'triangle_fraction_of_smaller': found['triangle_fraction_of_smaller'],
            'z_overlap': found['z_overlap'],
        }

    overlaps = [
        {**listed(found),
         'cause': found['cause'],
         'overlapping_states': len(found['states']),
         'example_states': found['states'][:3]}
        for found in coincident.values() if found['states']
    ]
    overlaps.sort(key=lambda o: (-o['overlapping_states'], o['draws']))
    layers = [
        {**listed(found), 'overlapping_states': None}
        for found in coincident.values() if found['shown_together'] and not found['shares_triangles']
    ]
    layers.sort(key=lambda o: (-o['fraction_of_smaller'], o['draws']))
    return {
        'status': 'fail' if overlaps else 'ok',
        'state_count': len(plan.state_keys),
        'total_state_count': plan.total_state_count,
        'sampled': plan.truncated,
        'same_replace_grouping': fully_grouped,
        'targets_known': len(target_of),
        'components_with_draws': with_draws,
        'coincident_pairs': len(coincident),
        'overlapping_pairs': len(overlaps),
        # How many overlapping pairs each cause explains; the counts sum to
        # ``overlapping_pairs``.
        'overlapping_by_cause': {
            cause: sum(1 for overlap in overlaps if overlap['cause'] == cause)
            for cause in OVERLAP_CAUSES
        },
        'overlaps': overlaps[:16],
        # Shown together, vertices in common, no triangle in common: a patch
        # laid over a mesh.  Reported, not a failure.
        'shared_vertex_layers': layers[:16],
    }


# ---------------------------------------------------------------------------
# Report / baseline
# ---------------------------------------------------------------------------
def analyze_one(
    pkg_dir: Path,
    mod_dir: Path | None,
    eff_source: Path | None,
    eiem,
    *,
    profile: dict | None = None,
) -> dict:
    t0 = time.time()
    report = {'package': pkg_dir.name, 'checks': {}, 'errors': []}
    export = load_export_side(pkg_dir, eiem)
    report['export_summary'] = {
        'parts': len(export['parts']),
        'meshes_decoded': sum(1 for m in export['meshes'] if 'positions' in m),
        'mesh_errors': [m for m in export['meshes'] if 'error' in m][:4],
        'textures': len(export['textures']),
    }
    efmi = {'pos_bone': {}, 'comp_info': {}, 'warnings': [], 'parsed': None}
    if mod_dir and mod_dir.is_dir():
        try:
            efmi = load_efmi_side(mod_dir, eff_source, eiem, profile=profile)
        except Exception as exc:  # noqa: BLE001 - Broad catch: report EFMI parse failure without aborting package checks
            report['errors'].append(f'efmi parse failed: {exc}')
            # The source was named but could not be read: every source check
            # below skips, so without this the verdict would say nothing
            # about the package.  It fails instead of passing by omission.
            report['checks']['efmi_source'] = {
                'status': 'fail',
                'reason': 'the named EFMI source could not be parsed; source checks skipped',
                'error': str(exc),
            }
    else:
        report['errors'].append('no efmi source resolved; source-dependent checks skipped')

    report['checks']['bone_roundtrip'] = check_bone_roundtrip(efmi, export) if efmi['pos_bone'] else {'status': 'skip', 'reason': 'no efmi source'}
    report['checks']['coverage'] = (
        check_coverage(efmi, export)
        if efmi['pos_bone'] or efmi.get('draw_position_keys')
        else {'status': 'skip', 'reason': 'no efmi source'}
    )
    report['checks']['inflation'] = check_inflation(export, efmi)
    report['checks']['uv_channels'] = check_uv_channels(export, efmi)
    report['checks']['normals'] = check_normals(export, efmi, pkg_dir)
    report['checks']['textures'] = check_textures(pkg_dir, export, efmi)
    from studio.pipeline.texture_parity import check_texture_parity
    report['checks']['texture_parity'] = check_texture_parity(
        mod_dir, pkg_dir, efmi['parsed'], lod_duplicates=efmi.get('lod_tier_duplicates', {}),
    )
    report['checks']['ini_rules'] = check_ini_rules(pkg_dir)
    if mod_dir and mod_dir.is_dir():
        report['checks']['parser_consistency'] = check_parser_consistency(mod_dir, efmi)
    report['checks']['mirror_sanity'] = check_mirror_sanity(export)
    report['checks']['unresolved_bones'] = check_unresolved_bones(export, eff_source, eiem)
    report['checks']['material_edits'] = check_material_edits(pkg_dir)
    from studio.pipeline.material_visibility import check_alpha_visibility
    report['checks']['alpha_visibility'] = check_alpha_visibility(pkg_dir, export, eff_source)
    report['export_naming'] = export_naming(efmi['parsed'], pkg_dir)
    report['checks']['switch_alignment'] = check_switch_alignment(efmi['parsed'], pkg_dir, efmi=efmi, export=export)
    report['checks']['overlap'] = (
        check_overlap(efmi['parsed'], mod_dir, overlap_targets(pkg_dir, efmi))
        if efmi['parsed'] is not None and mod_dir and mod_dir.is_dir()
        else {'status': 'skip', 'reason': 'no efmi source'}
    )
    if efmi['warnings']:
        report['errors'].extend(efmi['warnings'][:6])
    report['seconds'] = round(time.time() - t0, 1)

    worst = 'ok'
    for c in report['checks'].values():
        if c.get('status') == 'fail':
            worst = 'fail'
        elif c.get('status') == 'warn' and worst == 'ok':
            worst = 'warn'
    report['verdict'] = worst
    return report


def print_report(report: dict, verbose=False):
    print(f"== {report['package']}  verdict={report['verdict']}  ({report['seconds']}s)")
    es = report.get('export_summary', {})
    print(f"   export: parts={es.get('parts')} meshes={es.get('meshes_decoded')} textures={es.get('textures')}")
    naming_info = report.get('export_naming') or {}
    if naming_info.get('naming') == 'legacy':
        print(
            f"   naming: legacy export (pre-M21 copy names) on"
            f" {len(naming_info['legacy_parts'])}/{naming_info['parts']} Parts"
        )
    for name, c in report['checks'].items():
        status = c.get('status')
        line = f"   [{status:4s}] {name}"
        details = []
        if name == 'bone_roundtrip' and c.get('overall_match_rate') is not None:
            details.append(f"match={c['overall_match_rate']:.1%} compared={c['compared']} unmatched_pos={c['unmatched_positions']}")
            for w in (c.get('worst_meshes') or [])[:3]:
                details.append(f"  worst {w['part']}: {w['match_rate']:.0%} ex={w['examples']}")
        if name == 'coverage':
            mr = c.get("missing_ratio")
            details.append(f"missing_ratio={mr:.1%} ({c.get('missing_voxels')}/{c.get('source_voxels')}) z={c.get('missing_z_range')} hidden_parts={c.get('hidden_parts')}" if mr is not None else f"skip: {c.get('reason','')}")
        if name == 'inflation':
            details.append(f"worst_ratio={c.get('worst_ratio')}")
            for im in (c.get('inflated_meshes') or [])[:3]:
                details.append(f"  {im['part']}: {im['vertices']}v/{im['distinct_positions']}p = {im['ratio']}")
        if name == 'uv_channels' and c.get('status') != 'skip':
            details.append(
                f"checked={c['checked_meshes']} undecided={c['undecided_meshes']}"
                f" missing_channel_meshes={c['missing_channel_meshes']}"
            )
            for m in (c.get('missing') or [])[:3]:
                details.append(f"  {m['part']}: source {m['source']} exported {m['exported']}")
        if name == 'normals' and c.get('status') != 'skip':
            details.append(
                f"checked={c.get('checked_parts')} matched={c.get('matched_vertices')}"
                f" moved={c.get('moved_vertices')} gated_parts={c.get('gated_parts')}"
                f" gated_matched={c.get('gated_matched_vertices')}"
                f" gated_differing={c.get('gated_differing_vertices')}"
            )
            for row in (c.get('failing') or [])[:3]:
                details.append(f"  moved {row}")
            for row in (c.get('gated') or [])[:3]:
                details.append(f"  gated {row}")
        if name == 'textures':
            details.append(
                f"exp={c.get('exported_textures')} bindings={c.get('material_texture_bindings')}"
                f" dangling={len(c.get('dangling_bindings') or [])} missing={len(c.get('missing_files') or [])}"
                f" source_missing={c.get('source_missing_textures')}/{c.get('source_bound_textures')}"
                f" sampled={c.get('sampled')} dark={len(c.get('dark_or_flat') or [])}"
                f" colorspace={c.get('colorspace_mismatch')}"
                f" cross_kind={len(c.get('cross_kind_bindings') or [])}"
                f" two_channel={len(c.get('two_channel_colour_bindings') or [])}"
            )
            if c.get('note'):
                details.append(f"  note: {c['note']}")
            for d in (c.get('colorspace_examples') or [])[:3]:
                details.append(f"  colorspace {d['dds']} linear={d['linear']}")
            for d in (c.get('cross_kind_bindings') or [])[:3]:
                details.append(f"  cross-kind {d['material']} {d['texture']} {d['slots']}")
            for d in (c.get('two_channel_colour_bindings') or [])[:3]:
                details.append(f"  two-channel {d['material']}.{d['slot']} {d['texture']}")
            for d in (c.get('dark_or_flat') or [])[:3]:
                details.append(f"  dark {d}")
        if name == 'parser_consistency':
            for x in (c.get('multi_entry_components') or [])[:4]:
                details.append(f"  C{x['component']}: sections={x['sections']} primary={x['primary_count']} adopted={x['adopted_count']} correct={x['correct_tier']}")
            for x in (c.get('reduced_lod_matches') or [])[:4]:
                details.append(f"  C{x['component']} matched lod{x['lod']} {x['official_mesh']}")
        if name == 'mirror_sanity' and c.get('consistency') is not None:
            details.append(f"consistency={c['consistency']:.1%} pairs={c['pairs']}")
            for w in (c.get('worst_meshes') or [])[:3]:
                details.append(f"  worst {w['part']}: {w['consistency']:.0%} ex={w['examples']}")
        if name == 'unresolved_bones' and c.get('missing_bones'):
            for b in c['missing_bones'][:4]:
                details.append(f"  missing {b['bone']} in {b['parts']}")
        if name == 'ini_rules' and c.get('status') != 'skip':
            details.append(
                f"script_version={c.get('script_version')} rules={c.get('rule_sections')} "
                f"ui={c.get('ui_sections')} params={c.get('parameter_sections')} "
                f"failures={c.get('failures_count')}"
            )
            for failure in (c.get('failures') or [])[:3]:
                details.append(f"  {failure}")
        if name == 'material_edits' and c.get('materials_scanned') is not None:
            details.append(
                f"materials={c['materials_scanned']} bad_keys={sum(len(b['keys']) for b in c.get('bad_keys') or [])}"
            )
            for b in (c.get('bad_keys') or [])[:3]:
                details.append(f"  {b['file']}: {b['keys']}")
        if name == 'switch_alignment' and c.get('status') != 'skip':
            sample = ' (sampled)' if c.get('sampled') else ''
            details.append(
                f"export_states={c['export_state_count']}/{c['export_total_state_count']}"
                f"{sample} plan_states={c['plan_state_count']}/{c['plan_total_state_count']}"
                f" compared_draws={c['compared_draws']}"
                f" excluded={len(c['excluded_undecided_draws'])}"
            )
            if any(item.get('kind') == 'stale_export' for item in c.get('known_limitations') or []):
                details.append(f'  stale export: {STALE_EXPORT_REASON}')
            for m in (c.get('mismatches') or [])[:3]:
                details.append(
                    f"  {m['side']} shows {m['shown_here_not_there']} but not {m['shown_there_not_here']}"
                )
        if name == 'overlap' and c.get('status') != 'skip':
            sample = ' (sampled)' if c.get('sampled') else ''
            details.append(
                f"states={c['state_count']}/{c['total_state_count']}{sample}"
                f" coincident_pairs={c['coincident_pairs']}"
                f" overlapping_pairs={c['overlapping_pairs']}"
                f" by_cause={c['overlapping_by_cause']}"
                f" same_replace_grouping={c['same_replace_grouping']}"
            )
            for o in (c.get('overlaps') or [])[:3]:
                details.append(
                    f"  {' + '.join(o['draws'])}: {o['fraction_of_smaller']:.0%} shared,"
                    f" visible together in {o['overlapping_states']} states"
                )
        print(line + (('  ' + details[0]) if details else ''))
        for extra in details[1:]:
            print('     ' + extra)
    for err in report.get('errors', [])[:5]:
        print(f"   [err ] {err}")


#: A check's own summary fields, reported by ``--diff`` when they change.
_CHECK_SUMMARY_FIELDS = (
    'overall_match_rate', 'missing_ratio', 'worst_ratio', 'consistency',
    'coincident_pairs', 'overlapping_pairs', 'compared_draws',
)


def diff_reports(old: dict, new: dict) -> list[str]:
    lines = []
    for name in sorted(set(old.get('checks', {})) | set(new.get('checks', {}))):
        oc, nc = old['checks'].get(name, {}), new['checks'].get(name, {})
        if oc.get('status') != nc.get('status'):
            lines.append(f'{name}: {oc.get("status")} -> {nc.get("status")}')
        for key in _CHECK_SUMMARY_FIELDS:
            ov, nv = oc.get(key), nc.get(key)
            if isinstance(ov, (int, float)) and isinstance(nv, (int, float)) and abs(ov - nv) > 0.02:
                lines.append(f'{name}.{key}: {ov} -> {nv}')
    return lines


def resolve_mod_source(pkg_name: str) -> tuple[Path | None, str]:
    """Reuse the batch reconvert source resolution."""
    import importlib.util as iu
    spec = iu.spec_from_file_location('reconvert_batch', ROOT / 'scripts' / 'batch' / 'reconvert.py')
    mod = iu.module_from_spec(spec)
    try:
        spec.loader.exec_module(mod)
    except SystemExit:
        pass
    except Exception:  # noqa: BLE001 - Broad catch: optional batch reconvert script import boundary
        return None, 'reconvert import failed'
    dl_index = {}
    if mod.DOWNLOADS.is_dir():
        for f in mod.DOWNLOADS.iterdir():
            if f.is_file() and len(f.stem) == 40 and re.fullmatch(r'[0-9A-Fa-f]+', f.stem):
                dl_index[f.stem[:6].upper()] = str(f)
    res = mod.resolve_source(pkg_name, dl_index)
    if res.get('status') == 'ok':
        return Path(res['mod_dir']), res.get('origin', '')
    return None, res.get('note', res.get('status', 'unresolved'))


def resolve_eff_source(pkg_dir: Path) -> Path | None:
    """Return the official character source the export replaces meshes of.

    The actor token comes from the export's ``target.path`` entries.  Every
    unpacked official source of that actor (``official_sources``: the
    canonical directory and the legacy caches the converter also reads) is a
    candidate; the one holding the most of the export's ``target.asset``
    meshes wins, ties going to the canonical ``chr_*postmodel.eff`` order.
    One actor can have several sources (Zhuang Fangyi: ``chr_0030_zhuangfy``
    and ``chr_0030_zhuangfy_ult``); only the one the export targets resolves
    the source's bone slots.
    """
    from studio.core.official_sources import iter_official_source_dirs

    ini_path = pkg_dir / 'mod.ini'
    if not ini_path.is_file():
        ini_path = pkg_dir / 'mod.ini.off'
    if not ini_path.is_file():
        return None
    char = None
    assets: set[str] = set()
    for line in ini_path.read_text(encoding='utf-8', errors='replace').splitlines():
        line = line.strip()
        mm = re.match(r'target\.path=.*?/actor/[^/]+/([^/]+)/', line)
        if mm and char is None:
            char = mm.group(1)
        if line.startswith('target.asset='):
            assets.add(line.split('=', 1)[1].strip())
    if not char:
        return None
    src_root = DATA / 'inputs' / 'eff-character-sources'
    candidates = [
        *sorted(src_root.glob(f'chr_*{char}*postmodel.eff')),
        *(cand for cand in sorted(src_root.glob(f'*{char}*')) if (cand / 'meshes').is_dir()),
        *(cand for cand in iter_official_source_dirs(DATA) if char.lower() in cand.name.lower()),
    ]
    best: tuple[int, int, Path] | None = None
    for order, cand in enumerate(dict.fromkeys(candidates)):
        held = sum((cand / 'meshes' / f'{asset}.mesh').is_file() for asset in assets)
        if best is None or held > best[0]:
            best = (held, order, cand)
    return best[2] if best else None


# ---------------------------------------------------------------------------
# Corpus snapshots (roadmap 2.4)
# ---------------------------------------------------------------------------

#: Sample library root.  Tests that need it skip when unset or absent.
CORPUS_ROOT_ENV = 'EFMI_CORPUS_ROOT'
SNAPSHOT_DIR = ROOT / 'tests' / 'fixtures' / 'corpus'
# Format 2: draw-level cross-buffer z keys and shared time-variable folding.
SNAPSHOT_FORMAT = 2

#: Why a switch-alignment comparison can trust none of the export's Parts.
#: Their ids are not the ones the current exporter gives, so the package was
#: exported by an earlier version and says nothing about the current one.
STALE_EXPORT_REASON = (
    'export Part ids do not follow the current exporter naming; the package was '
    'probably exported by an older version and must be exported again with the '
    'current code before this comparison means anything'
)
#: Most states a snapshot lists per package.  The product of switch domains
#: reaches 7.7e10 in the corpus, so a snapshot keeps a bounded sample and
#: records whether it is the whole space.
SNAPSHOT_MAX_STATES = 64

#: Texture-semantics snapshots (roadmap batch M6): one per package, beside the
#: DrawPlan snapshots, under the same file stem.  Kept in their own directory
#: with their own format number, so a texture snapshot change is reported as
#: such and never forces a DrawPlan snapshot regeneration.
# Format 2: adds ``decisions`` (the adapters' material decisions per draw);
# format 1 held parser output only.  A TTL draw also names its origin
# (``ttl_source``: ``library``, ``borrowed`` or ``unknown``) and a decided draw its
# opacity, which is why Ardelia's and Kay-Sugar Rush's borrowed TTL draws
# show no decision.  A decision row names the adapter behind each kind it
# settles (``kind_sources``), which is not always its ``source``.
TEXTURE_SNAPSHOT_FORMAT = 2
TEXTURE_SNAPSHOT_DIR = ROOT / 'tests' / 'fixtures' / 'corpus_textures'


def corpus_root(cli_value: str | None = None) -> Path | None:
    """Return the sample library root: the CLI value, else the environment.

    ``None`` when neither names an existing directory.
    """
    for candidate in (cli_value, os.environ.get(CORPUS_ROOT_ENV)):
        if candidate and Path(candidate).is_dir():
            return Path(candidate)
    return None


def corpus_mod_root(package_dir: Path) -> dict[str, Any] | None:
    """Return the one mod a sample package stands for, or ``None``.

    The result is ``{'parsed': ParsedMod, 'root': Path}``.  A package may
    nest its mod one level down or ship extra GUI stub INIs beside it.  The
    root with the most draws is the mod; ties go to the shallowest path,
    then the first in sorted order.
    """
    candidates = sorted(
        {ini.parent for ini in package_dir.rglob('*.ini')
         if not ini.stem.lower().startswith('disabled')},
        key=lambda path: (len(path.parts), path),
    )
    if not candidates:
        return None
    best: tuple[int, Path] | None = None
    for root in candidates:
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                parsed = parse_mod_quiet(root)
        except Exception:  # noqa: BLE001 - Broad catch: a non-mod INI directory is simply not a candidate
            continue
        drawn = sum(len(c.draws) for c in parsed.components.values())
        if best is None or drawn > best[0]:
            best = (drawn, parsed, root)
    return {'parsed': best[1], 'root': best[2]} if best else None


def parse_mod_quiet(mod_dir: Path):
    """Parse a mod without the parser's progress notes on stdout."""
    import studio.pipeline.efmi.parser as emr

    with contextlib.redirect_stdout(io.StringIO()):
        return emr.parse_mod(mod_dir)


def _safe_stem(name: str) -> str:
    """Return a directory-safe, stable file stem for a package name."""
    stem = re.sub(r'[^\w.-]+', '_', name, flags=re.UNICODE).strip('._')
    digest = hashlib.sha1(name.encode('utf-8'), usedforsecurity=False).hexdigest()[:8]
    return f'{stem[:48]}-{digest}' if stem else digest


def build_snapshot(parsed, mod_root: Path, package: str, max_states: int = SNAPSHOT_MAX_STATES) -> dict:
    """Return the derived snapshot of one sample mod.

    Holds only what the pipeline derives: the DrawPlan, a ``z`` range per
    draw, and what the adapters establish from the source alone.  No mod
    text, texture or buffer is copied.  A part that cannot be computed says
    why instead of carrying made-up numbers.

    ``parsed`` is the parse of ``mod_root`` (see ``corpus_mod_root``).
    """
    with contextlib.redirect_stdout(io.StringIO()):
        plan = build_draw_plan(parsed, max_states=EXHAUSTIVE_STATE_LIMIT)
        z_summary = draw_z_summary(parsed, mod_root)
        adapters = apply_adapters(AdapterContext(
            mod_root=mod_root, package=Path(os.devnull), official_package=Path(os.devnull),
            parsed=parsed,
        ))

    keymap = draw_key_map(parsed)
    names = {
        keymap[(cid, index)]: (
            f'C{cid}:{draw.mesh_name}'
            + ('' if len(keymap[(cid, index)]) == 3 else f'#{index}')
        )
        for cid, component in parsed.components.items()
        for index, draw in enumerate(component.draws)
    }
    state_rows = []
    for key in plan.state_keys[:max_states]:
        shown = sorted(
            names[planned_key(keymap, cid, draw)]
            for cid, component in plan.components.items()
            for draw in component.states.get(key, ())
        )
        state_rows.append({'state': key, 'visible_draws': shown})
    return {
        'format': SNAPSHOT_FORMAT,
        'package': package,
        'ini': parsed.ini_path.name,
        'component_count': len(parsed.components),
        'draw_count': sum(len(c.draws) for c in parsed.components.values()),
        'taken_over_components': sorted(
            cid for cid, component in parsed.components.items() if component.taken_over
        ),
        'draw_plan': {
            'switch_domains': plan.switch_domains,
            'total_state_count': plan.total_state_count,
            'state_count': len(plan.state_keys),
            'sampled': plan.truncated,
            'non_user': plan.non_user,
            'unknown_variables': plan.unknown_variables,
            'default_state_key': plan.default_state_key,
            'always_covered_components': sorted(
                cid for cid, component in plan.components.items() if component.always_covered
            ),
        },
        'states': state_rows,
        'states_truncated': len(plan.state_keys) > max_states,
        'z_summary': z_summary,
        'adapters': [
            {
                'name': report['name'],
                'enabled': report['enabled'],
                'reason': report['reason'],
                'taken_over_components': report['evidence'].get('taken_over_components', []),
                'unmet_preconditions': sorted(
                    key for key, met in report['preconditions'].items() if not met
                ),
            }
            for report in adapters
        ],
        'adapters_note': (
            'source-only: no exported package or official mesh is in the sample '
            'library, so coverage is not evaluated and nothing is applied'
        ),
    }


def _sorted_bindings(bindings: dict) -> dict[str, str]:
    """Return a binding table with its keys in a fixed order.

    The parser's dicts follow the order the INI binds the slots in; the
    snapshot must not.
    """
    return {str(kind): str(resource) for kind, resource in sorted(bindings.items())}


def build_texture_snapshot(
    parsed, package: str, mod_root: Path | None = None
) -> dict:
    """Return the texture semantics of every draw of one sample mod.

    What the parser infers about textures, and nothing else: which semantic
    kind (``Diffuse``, ``Mask``, ...) each draw binds to which resource, which
    cutout masks it selects, and whether it is a TTL draw.  No state
    enumeration, buffer decoding or adapter runs here, so the snapshot is
    cheap to rebuild and stays byte-identical as long as the inference does.

    ``decisions`` is the one thing beyond the parser: the material decisions
    the effect-library adapters reach for this mod (``mod_root`` given), one
    row per decided draw with the kinds where the decision differs from what
    the parser bound.  It is what shows a decision-channel change, which
    leaves every parser field untouched.

    Draws are keyed the way the DrawPlan snapshot keys them (``C<cid>:<first>:
    <count>``, ``#<ordinal>`` appended when the range is not unique), and
    every draw is listed, with an empty ``texture_refs`` when it binds none.
    """
    keymap = draw_key_map(parsed)
    rows = []
    for cid, component in sorted(parsed.components.items()):
        for index, draw in enumerate(component.draws):
            rows.append({
                'draw': draw_label(keymap[(cid, index)]),
                'mesh': draw.mesh_name,
                'texture_refs': _sorted_bindings(draw.texture_refs),
                'cutout_refs': [
                    {'conditions': list(conditions), 'resource': resource}
                    for conditions, resource in draw.cutout_refs
                ],
                'ttl': draw.ttl,
                **({'ttl_alpha': draw.ttl_alpha} if draw.ttl_alpha is not None else {}),
                **({'ttl_alpha_expr': draw.ttl_alpha_expr} if draw.ttl_alpha_expr is not None else {}),
                **({'ttl_mask_channel': draw.ttl_mask_channel}
                   if draw.ttl_mask_channel is not None else {}),
                **({'ttl_source': draw.ttl_source} if draw.ttl else {}),
            })
    return {
        'format': TEXTURE_SNAPSHOT_FORMAT,
        'package': package,
        'ini': parsed.ini_path.name,
        'component_count': len(parsed.components),
        'draw_count': len(rows),
        'texture_ref_count': sum(len(row['texture_refs']) for row in rows),
        'cutout_ref_count': sum(len(row['cutout_refs']) for row in rows),
        'ttl_draw_count': sum(1 for row in rows if row['ttl']),
        'decisions': _decision_rows(parsed, mod_root),
        'components': [
            {
                'component': cid,
                'texture_refs': _sorted_bindings(component.texture_refs),
                'color_bindings': [
                    {
                        'conditions': str(conditions),
                        'texture_refs': _sorted_bindings(bindings),
                    }
                    for conditions, bindings in sorted(
                        component.color_bindings.items(), key=lambda item: str(item[0])
                    )
                ],
                'pass_through_conditions': [list(c) for c in component.pass_through_conditions],
            }
            for cid, component in sorted(parsed.components.items())
        ],
        'draws': rows,
    }


def _decision_rows(parsed, mod_root: Path | None) -> list[dict[str, Any]]:
    """Return one row per draw an adapter decided, for the texture snapshot.

    A row names the draw the way ``draws`` does, the adapter whose decision
    came first (``source``), the adapter behind each kind the decision settles
    (``kind_sources``, the ``opacity`` included; absent when it settles none),
    and the kinds where the
    decision differs from the parser's binding (``changed``: ``kind: [parser
    resource, decided resource]``).  Empty without ``mod_root``: the adapters read the mod's
    files, so nothing can be decided from a parse alone.
    """
    if mod_root is None:
        return []
    from studio.pipeline.adapters import AdapterContext, decide_materials
    from studio.pipeline.efmi.material_decisions import DECISION_PROP

    decisions = decide_materials(AdapterContext(
        mod_root=mod_root, package=None, official_package=None, parsed=parsed,
    ))
    keymap = draw_key_map(parsed)
    rows: list[dict[str, Any]] = []
    for (cid, index), decision in sorted(decisions.items()):
        draw = parsed.components[cid].draws[index]
        parser_refs = dict(getattr(draw, 'texture_refs', {}) or {})
        changed = {
            kind: [parser_refs.get(kind), resource]
            for kind, resource in sorted(decision.textures.items())
            if parser_refs.get(kind) != resource
        }
        rows.append({
            'draw': draw_label(keymap[(cid, index)]),
            'property': DECISION_PROP,
            'source': decision.source,
            **({'kind_sources': dict(sorted(decision.kind_sources.items()))}
               if decision.kind_sources else {}),
            'textures': dict(sorted(decision.textures.items())),
            'changed': changed,
            **({'opacity': _opacity_row(decision.opacity)} if decision.opacity is not None else {}),
            'downgrade': list(decision.downgrade),
        })
    return rows


def _opacity_row(opacity: Any) -> dict[str, Any]:
    """Return an opacity decision as the snapshot writes it."""
    return {
        'kind': opacity.kind,
        **({'alpha': opacity.alpha} if opacity.alpha is not None else {}),
        'mask': opacity.mask,
        **({'variable': opacity.variable} if opacity.variable else {}),
        'mask_channel': opacity.mask_channel,
        'mask_invert': opacity.mask_invert,
        'levels': [[level.value, level.alpha] for level in opacity.levels],
    }


def write_texture_snapshots(root: Path, out_dir: Path = TEXTURE_SNAPSHOT_DIR) -> list[Path]:
    """Write one texture-semantics snapshot per sample package under ``root``."""
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for package_dir in sorted(p for p in root.iterdir() if p.is_dir()):
        found = corpus_mod_root(package_dir)
        if found is None:
            continue
        snapshot = build_texture_snapshot(
            found['parsed'], package_dir.name, found['root']
        )
        target = out_dir / f'{_safe_stem(package_dir.name)}.json'
        target.write_text(
            json.dumps(snapshot, ensure_ascii=False, indent=1, sort_keys=True) + '\n',
            encoding='utf-8', newline='\n',
        )
        written.append(target)
    return written


def compare_texture_snapshots(
    root: Path, snapshot_dir: Path = TEXTURE_SNAPSHOT_DIR,
) -> list[str]:
    """Return one line per difference between stored texture snapshots and the samples."""
    lines: list[str] = []
    stored = {path.stem: path for path in snapshot_dir.glob('*.json')}
    seen: set[str] = set()
    for package_dir in sorted(p for p in root.iterdir() if p.is_dir()):
        found = corpus_mod_root(package_dir)
        if found is None:
            continue
        stem = _safe_stem(package_dir.name)
        seen.add(stem)
        path = stored.get(stem)
        if path is None:
            lines.append(f'{package_dir.name}: no stored texture snapshot')
            continue
        old = json.loads(path.read_text(encoding='utf-8'))
        new = build_texture_snapshot(found['parsed'], package_dir.name, found['root'])
        for section in sorted(set(old) | set(new)):
            if old.get(section) != new.get(section):
                lines.append(f'{package_dir.name}: texture {section} changed')
    for stem in sorted(set(stored) - seen):
        lines.append(f'{stem}: stored texture snapshot has no sample')
    return lines


def write_snapshots(root: Path, out_dir: Path = SNAPSHOT_DIR) -> list[Path]:
    """Write one snapshot per sample package under ``root``; return the files."""
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for package_dir in sorted(p for p in root.iterdir() if p.is_dir()):
        found = corpus_mod_root(package_dir)
        if found is None:
            continue
        snapshot = build_snapshot(found['parsed'], found['root'], package_dir.name)
        target = out_dir / f'{_safe_stem(package_dir.name)}.json'
        target.write_text(
            json.dumps(snapshot, ensure_ascii=False, indent=1, sort_keys=True) + '\n',
            encoding='utf-8', newline='\n',
        )
        written.append(target)
    return written


def compare_snapshots(root: Path, snapshot_dir: Path = SNAPSHOT_DIR) -> list[str]:
    """Return one line per difference between stored snapshots and the samples."""
    lines: list[str] = []
    stored = {path.stem: path for path in snapshot_dir.glob('*.json')}
    seen: set[str] = set()
    for package_dir in sorted(p for p in root.iterdir() if p.is_dir()):
        found = corpus_mod_root(package_dir)
        if found is None:
            continue
        stem = _safe_stem(package_dir.name)
        seen.add(stem)
        path = stored.get(stem)
        if path is None:
            lines.append(f'{package_dir.name}: no stored snapshot')
            continue
        old = json.loads(path.read_text(encoding='utf-8'))
        new = build_snapshot(found['parsed'], found['root'], package_dir.name)
        for section in sorted(set(old) | set(new)):
            if old.get(section) != new.get(section):
                lines.append(f'{package_dir.name}: {section} changed')
    for stem in sorted(set(stored) - seen):
        lines.append(f'{stem}: stored snapshot has no sample')
    return lines


def find_package(name_or_path: str) -> Path | None:
    p = Path(name_or_path)
    if p.is_dir():
        return p
    for base in (MOD_LIBRARY, GAME_MODS):
        cand = base / name_or_path
        if cand.is_dir():
            return cand
    matches = [d for base in (MOD_LIBRARY, GAME_MODS) if base.is_dir() for d in base.iterdir() if d.is_dir() and name_or_path.lower() in d.name.lower()]
    return matches[0] if matches else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--corpus-root', help='sample library root (default: $EFMI_CORPUS_ROOT)')
    ap.add_argument('--write-snapshots', action='store_true',
                    help='write one DrawPlan snapshot and one texture-semantics snapshot '
                         'per sample package (tests/fixtures/corpus, corpus_textures)')
    ap.add_argument('--check-snapshots', action='store_true',
                    help='compare the stored DrawPlan and texture snapshots against the sample library')
    ap.add_argument('--package', help='package dir or library name substring')
    ap.add_argument('--mod', help='EFMI source dir (auto-resolved when omitted)')
    ap.add_argument('--eff', help='official character .eff source dir')
    ap.add_argument('--report', help='write JSON report here')
    ap.add_argument('--write-baseline', action='store_true')
    ap.add_argument('--diff', help='compare report against this baseline JSON')
    ap.add_argument('--batch', action='store_true', help='analyze all library packages')
    ap.add_argument('--only', help='comma separated substrings for batch selection')
    ap.add_argument('--workers', type=int, default=3)
    args = ap.parse_args()
    migrate_work_layout(DATA)

    if args.write_snapshots or args.check_snapshots:
        root = corpus_root(args.corpus_root)
        if root is None:
            print(f'sample library not found: set {CORPUS_ROOT_ENV} or pass --corpus-root')
            sys.exit(2)
        if args.write_snapshots:
            written = write_snapshots(root)
            print(f'[snapshots] wrote {len(written)} to {SNAPSHOT_DIR}')
            written = write_texture_snapshots(root)
            print(f'[texture snapshots] wrote {len(written)} to {TEXTURE_SNAPSHOT_DIR}')
            return
        differences = [
            *(f'[snapshots] {line}' for line in compare_snapshots(root)),
            *(f'[texture snapshots] {line}' for line in compare_texture_snapshots(root)),
        ]
        print('[snapshots] up to date' if not differences else '[snapshots] differences:')
        for line in differences:
            print('  ' + line)
        sys.exit(1 if differences else 0)

    eiem = _load_eiem_format()

    def run_one(pkg_dir: Path) -> dict:
        mod_dir = Path(args.mod) if args.mod else None
        note = ''
        if mod_dir is None:
            mod_dir, note = resolve_mod_source(pkg_dir.name)
        eff_source = Path(args.eff) if args.eff else resolve_eff_source(pkg_dir)
        rep = analyze_one(pkg_dir, mod_dir, eff_source, eiem)
        if note and not mod_dir:
            rep['errors'].append(f'source: {note}')
        rep['mod_source'] = str(mod_dir) if mod_dir else None
        return rep

    if args.batch:
        pkgs = sorted(p for p in MOD_LIBRARY.iterdir() if p.is_dir() and p.name.endswith('-eff'))
        if args.only:
            keys = [k.strip().lower() for k in args.only.split(',') if k.strip()]
            pkgs = [p for p in pkgs if any(k in p.name.lower() for k in keys)]
        # active mods folder packages may be missing from library
        if args.only and GAME_MODS.is_dir():
            have = {p.name for p in pkgs}
            for d in GAME_MODS.iterdir():
                if d.is_dir() and any(k in d.name.lower() for k in keys) and d.name not in have:
                    pkgs.append(d)
        print(f'[analyze] {len(pkgs)} packages')
        reports = []
        with cf.ThreadPoolExecutor(max_workers=args.workers) as pool:
            futs = {pool.submit(run_one, p): p for p in pkgs}
            for fut in cf.as_completed(futs):
                rep = fut.result()
                reports.append(rep)
                print_report(rep)
                sys.stdout.flush()
        out = DATA / 'outputs' / 'analysis'
        out.mkdir(parents=True, exist_ok=True)
        (out / 'batch-report.json').write_text(json.dumps(reports, ensure_ascii=False, indent=1), encoding='utf-8')
        fails = [r['package'] for r in reports if r['verdict'] == 'fail']
        warns = [r['package'] for r in reports if r['verdict'] == 'warn']
        print(f'[analyze] done: {len(reports)} packages, fail={len(fails)} warn={len(warns)}')
        if fails:
            print('FAIL:', *fails, sep='\n  ')
        if warns:
            print('WARN:', *warns, sep='\n  ')
        return

    pkg_dir = find_package(args.package) if args.package else None
    if pkg_dir is None:
        print(f'package not found: {args.package}')
        sys.exit(2)
    rep = run_one(pkg_dir)
    print_report(rep, verbose=True)
    if args.report:
        Path(args.report).parent.mkdir(parents=True, exist_ok=True)
        Path(args.report).write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding='utf-8')
    if args.write_baseline:
        BASELINES.mkdir(parents=True, exist_ok=True)
        (BASELINES / f'{pkg_dir.name}.json').write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding='utf-8')
        print(f'baseline written: {BASELINES / (pkg_dir.name + ".json")}')
    if args.diff:
        old = json.loads(Path(args.diff).read_text(encoding='utf-8'))
        lines = diff_reports(old, rep)
        print('diff:')
        for line in lines or ['  (no significant change)']:
            print('  ' + line)


if __name__ == '__main__':
    main()
