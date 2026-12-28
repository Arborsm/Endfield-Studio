"""Five-ledger deterministic conversion gap detector (``actionable_gaps``).

Cross-checks raw INI sections, ``ParsedMod``, ``DrawPlan``, ``slot_map``,
conversion report outputs, and the official source package to produce compact,
evidence-backed diagnostic records for both the UI and the in-app AI assistant.
"""
from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
import re
import struct
from typing import Any

__all__ = ['build_actionable_gaps']

_DRAW_LINE_RE = re.compile(
    r'^\s*(?:drawindexed(?:instanced)?\s*=|run\s*=\s*CommandList\\EFMITTL\\Draw\b)',
    re.I,
)
_IB_BIND_RE = re.compile(r'^\s*ib\s*=\s*(?:(?:ref|res|reference)\s+)?(\S+)', re.I)
_TEX_HASH_RE = re.compile(r'(?:^|[^0-9a-f])t=([0-9a-f]{8})(?:[^0-9a-f]|$)', re.I)


def _collect_official_catalog(
    pkg_dir: Path | None,
    slot_map: Mapping[str, Any] | None = None,
    *,
    tiers: list[dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Return ``(lod0_meshes, official_texture_names)`` from ``pkg_dir``."""
    if pkg_dir is None or not Path(pkg_dir).is_dir():
        return [], []
    pkg_path = Path(pkg_dir)
    claimed_by_file: dict[str, list[int]] = {}
    for cid_str, entry in ((slot_map or {}).get('components') or {}).items():
        mfile = str(entry.get('mesh') or '').casefold()
        if mfile:
            claimed_by_file.setdefault(mfile, []).append(int(cid_str))
        for comp_file in entry.get('split_companion_files') or ():
            cf = str(comp_file or '').casefold()
            if cf and int(cid_str) not in claimed_by_file.get(cf, ()):
                claimed_by_file.setdefault(cf, []).append(int(cid_str))
        for comp_name in entry.get('split_companion_meshes') or ():
            cf = (str(comp_name or '').strip() + '.mesh').casefold()
            if cf and int(cid_str) not in claimed_by_file.get(cf, ()):
                claimed_by_file.setdefault(cf, []).append(int(cid_str))

    lod0_meshes: list[dict[str, Any]] = []
    try:
        from studio.pipeline.blender.bone_slots import (
            _LOD_TOKEN_RE,
            _discover_package_meshes,
            read_effmesh_slot_metadata,
        )

        for mesh_path in _discover_package_meshes(pkg_path):
            lod_match = _LOD_TOKEN_RE.search(mesh_path.stem)
            lod = int(lod_match.group(1)) if lod_match else 0
            if lod != 0 and tiers is None:
                continue
            try:
                meta = read_effmesh_slot_metadata(mesh_path, need_indices=False)
            except Exception:
                continue
            if tiers is not None:
                tiers.append({'name': meta['name'], 'file': mesh_path.name, 'lod': lod,
                              'index_count': int(meta['index_count'])})
            if lod != 0:
                continue
            paths = meta.get('bone_paths') or meta.get('bone_index_paths') or []
            lod0_meshes.append({
                'name': meta['name'],
                'file': mesh_path.name,
                'index_count': int(meta['index_count']),
                'vertex_count': int(meta['vertex_count']),
                'submesh_count': len(meta.get('submeshes') or ()),
                'palette_count': len(paths),
                'claimed_by': claimed_by_file.get(mesh_path.name.casefold(), []),
            })
    except Exception:
        pass

    official_textures: list[str] = []
    ini_path = pkg_path / 'mod.ini'
    if ini_path.is_file():
        try:
            cur_sec = ''
            for raw in ini_path.read_text(encoding='utf-8-sig', errors='replace').splitlines():
                line = raw.strip()
                if line.startswith('[') and line.endswith(']'):
                    cur_sec = line[1:-1].strip()
                    continue
                if cur_sec.lower().startswith('texture') and '=' in line:
                    k, _, v = line.partition('=')
                    if k.strip().lower() == 'path':
                        stem = Path(v.strip()).stem
                        if stem and stem not in official_textures:
                            official_textures.append(stem)
        except OSError:
            pass
    return lod0_meshes, sorted(official_textures)


_DRAW_INDEXED_RANGE_RE = re.compile(
    r'^\s*drawindexed\s*=\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)',
    re.I,
)
_RUN_TARGET_RE = re.compile(r'^\s*run\s*=\s*(\S+)', re.I)


def _index_collisions(parsed, pkg_dir, tiers, slot_map):
    from studio.pipeline.blender.bone_slots import collision_counts, read_effmesh_slot_metadata
    from studio.pipeline.efmi.boss_palettes import index_hash

    rows = []
    for count in sorted(collision_counts(parsed.components, tiers)):
        candidates = []
        for mesh in tiers:
            if mesh['index_count'] != count or not count:
                continue
            try:
                meta = read_effmesh_slot_metadata(Path(pkg_dir) / 'meshes' / mesh['file'], need_indices=True)
                digest = index_hash(meta['indices'])
            except (ValueError, OSError, KeyError, struct.error):
                continue
            candidates.append({'official_mesh': mesh['name'], 'lod': mesh['lod'], 'hash': digest})
        for cid, comp in parsed.components.items():
            if comp.match_index_count != count:
                continue
            hits = [m for m in candidates if m['hash'] == str(comp.hash).lower()]
            current = ((slot_map or {}).get('components') or {}).get(str(cid), {}).get('official_name')
            exact = hits[0]['official_mesh'] if len(hits) == 1 else None
            rows.append({'component': cid, 'index_count': count, 'source_hash': comp.hash,
                         'candidates': candidates, 'unique_ib_match': exact, 'mapped': current,
                         'conflict': bool(current and exact and current != exact)})
    return rows


def _find_orphan_ini_draw_sections(parsed: Any) -> list[dict[str, Any]]:
    """Find INI sections carrying drawindexed/ib statements not linked to any draw."""
    consumed_meshes = {
        str(d.mesh_name or '').casefold()
        for c in parsed.components.values()
        for d in c.draws
    }
    consumed_ranges = {
        (int(d.first), int(d.count))
        for c in parsed.components.values()
        for d in c.draws
    }
    referenced_runs: set[str] = set()
    for sec in getattr(parsed, 'all_sections', ()) or ():
        for raw in sec.lines:
            code_line = raw.partition(';')[0].strip()
            m_run = _RUN_TARGET_RE.match(code_line)
            if m_run:
                target = m_run.group(1).strip().casefold()
                referenced_runs.add(target)
                if '\\' in target:
                    referenced_runs.add(target.rsplit('\\', 1)[-1])

    orphans: list[dict[str, Any]] = []
    for sec in getattr(parsed, 'all_sections', ()) or ():
        low_name = sec.name.casefold()
        if low_name.startswith(('resource', 'constants', 'present', 'key', 'shader', 'filter')):
            continue
        draw_count = 0
        sec_ranges: list[tuple[int, int]] = []
        ib_refs: list[str] = []
        for raw in sec.lines:
            code_line = raw.partition(';')[0].strip()
            if not code_line:
                continue
            m_rng = _DRAW_INDEXED_RANGE_RE.match(code_line)
            if m_rng:
                draw_count += 1
                sec_ranges.append((int(m_rng.group(2)), int(m_rng.group(1))))
            elif _DRAW_LINE_RE.match(code_line):
                draw_count += 1
            m_ib = _IB_BIND_RE.match(code_line)
            if m_ib:
                ib_refs.append(m_ib.group(1))
        if draw_count == 0:
            continue
        # If every drawindexed range in this section is already represented in
        # parsed draws AND the section was reached via run=/entry, it is not an orphan.
        if low_name in consumed_meshes:
            continue
        if sec_ranges and all(rng in consumed_ranges for rng in sec_ranges):
            continue
        if low_name in referenced_runs and not sec_ranges:
            continue
        orphans.append({
            'section': sec.name,
            'source_ini': str(sec.source_ini.name) if getattr(sec, 'source_ini', None) else '',
            'draw_statements': draw_count,
            'unmatched_ranges': [
                {'first': f, 'count': c} for f, c in sec_ranges if (f, c) not in consumed_ranges
            ][:8],
            'ib_refs': ib_refs[:6],
        })
    return orphans[:24]


def _find_unresolved_resources(
    parsed: Any,
    slot_map: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Identify declared texture/buffer resources not bound by slot_map or any draw."""
    used_resources: set[str] = set()
    for comp in parsed.components.values():
        used_resources.update(r.casefold() for r in comp.resources.values() if r)
        used_resources.update(r.casefold() for r in comp.texture_refs.values() if r)
        for draw in comp.draws:
            used_resources.update(r.casefold() for r in draw.resources.values() if r)
            used_resources.update(r.casefold() for r in draw.texture_refs.values() if r)
            for arm in draw.color_bindings.values():
                used_resources.update(r.casefold() for r in arm.values() if r)
            for _conds, res_name in draw.cutout_refs:
                used_resources.add(res_name.casefold())
            for _f, _s, _l, _k, res_name in draw.handoffs:
                used_resources.add(res_name.casefold())

    resolved_paths: set[str] = set()
    for p in ((slot_map or {}).get('texture_sections') or {}).values():
        if isinstance(p, str):
            resolved_paths.add(p.replace('\\', '/').casefold())
    for centry in ((slot_map or {}).get('components') or {}).values():
        for info in (centry.get('textures') or {}).values():
            if isinstance(info, Mapping) and info.get('path'):
                resolved_paths.add(str(info['path']).replace('\\', '/').casefold())
    for item in ((slot_map or {}).get('skipped_global_textures') or ()):
        if isinstance(item, Mapping) and item.get('path'):
            resolved_paths.add(str(item['path']).replace('\\', '/').casefold())

    unresolved_textures: list[dict[str, Any]] = []
    unused_buffers: list[dict[str, Any]] = []
    for rname, rdef in sorted(parsed.resources.items()):
        fname = rdef.normalized_filename or ''
        if not fname:
            continue
        low_ext = Path(fname).suffix.lower()
        if low_ext in ('.dds', '.png', '.jpg', '.jpeg', '.tga'):
            if rname.casefold() in used_resources or fname.casefold() in resolved_paths:
                continue
            m_hash = _TEX_HASH_RE.search(fname)
            unresolved_textures.append({
                'resource': rname,
                'filename': fname,
                'hash': m_hash.group(1).lower() if m_hash else '',
            })
        elif low_ext in ('.ib', '.vb', '.buf'):
            if rname.casefold() not in used_resources:
                unused_buffers.append({
                    'resource': rname,
                    'filename': fname,
                })

    # Also pull explicit hash warnings from slot_map warnings.
    hash_warnings = [
        str(w) for w in ((slot_map or {}).get('warnings') or ())
        if 'hash' in str(w).lower() or 'texture' in str(w).lower()
    ]
    return {
        'unresolved_textures': unresolved_textures[:32],
        'unused_buffers': unused_buffers[:24],
        'texture_warnings': hash_warnings[:24],
    }


def build_actionable_gaps(
    mod_root: Path | str,
    *,
    parsed: Any = None,
    slot_map: Mapping[str, Any] | None = None,
    official_package: Path | str | None = None,
    skipped_unmapped_components: list[int] | None = None,
    skipped_unmodified_targets: list[dict[str, Any]] | None = None,
    adapter_reports: list[dict[str, Any]] | None = None,
    skin_sanitized: list[dict[str, Any]] | None = None,
    hidden_targets: list[str] | None = None,
    switches_unmapped: list[str] | None = None,
) -> dict[str, Any]:
    """Compute structured 5-ledger ``actionable_gaps`` for diagnostics & AI."""
    from studio.pipeline.blender.export.switches import collect_unmapped_switches
    from studio.pipeline.efmi.draw_plan import build_draw_plan
    from studio.pipeline.efmi.parser import parse_mod
    from studio.pipeline.efmi.switch_states import classify_meta_control_switches

    mod_path = Path(mod_root)
    if parsed is None:
        parsed = parse_mod(mod_path)
    pkg_dir = Path(official_package) if official_package else (
        Path(slot_map['source_package'])
        if slot_map and slot_map.get('source_package')
        else None
    )

    tiers = []
    lod0_meshes, official_textures = _collect_official_catalog(pkg_dir, slot_map, tiers=tiers)
    collisions = _index_collisions(parsed, pkg_dir, tiers, slot_map)

    # 1. Unmapped components.
    mapped_cids = {int(k) for k in ((slot_map or {}).get('components') or {})}
    filtered_lod_cids = {
        int(row['component'])
        for row in ((slot_map or {}).get('filtered_lod_components') or ())
        if isinstance(row, Mapping) and 'component' in row
    }
    if skipped_unmapped_components is not None:
        unmapped_cids = sorted(int(c) for c in skipped_unmapped_components)
    elif slot_map is not None:
        unmapped_cids = sorted(
            cid for cid, comp in parsed.components.items()
            if comp.draws and cid not in mapped_cids and cid not in filtered_lod_cids
        )
    else:
        unmapped_cids = []

    unmapped_records: list[dict[str, Any]] = []
    for cid in unmapped_cids:
        comp = parsed.components.get(cid)
        if comp is None:
            continue
        want_ic = comp.match_index_count
        candidates: list[dict[str, Any]] = []
        if lod0_meshes:
            scored = sorted(
                lod0_meshes,
                key=lambda m: (
                    bool(m['claimed_by']),
                    abs(m['index_count'] - want_ic) if want_ic is not None else 0,
                ),
            )
            candidates = scored[:6]
        unmapped_records.append({
            'component_id': cid,
            'hash': str(comp.hash or ''),
            'match_index_count': want_ic,
            'draw_count': len(comp.draws),
            'triangles': sum(d.triangle_count for d in comp.draws),
            'draws': [
                {
                    'draw_index': i,
                    'mesh_name': d.mesh_name,
                    'first': d.first,
                    'count': d.count,
                    'conditions': list(d.conditions),
                }
                for i, d in enumerate(comp.draws[:12])
            ],
            'nearest_official_candidates': candidates,
        })

    # 2. Skipped unmodified targets.
    unmodified_records = [
        dict(row) for row in (skipped_unmodified_targets or ()) if isinstance(row, Mapping)
    ]

    # 3. Branch & draw anomalies (via DrawPlan + orphan INI scan).
    plan = build_draw_plan(parsed)
    visible_draws: set[tuple[int, int]] = set()
    uncovered_components: list[dict[str, Any]] = []
    for cid, cplan in sorted(plan.components.items()):
        for draws in cplan.states.values():
            for pdraw in draws:
                if pdraw.source_index is not None:
                    visible_draws.add((int(cid), int(pdraw.source_index)))
        if cplan.taken_over and cplan.uncovered_states:
            uncovered_components.append({
                'component_id': int(cid),
                'uncovered_state_count': len(cplan.uncovered_states),
                'sample_states': list(cplan.uncovered_states[:8]),
            })

    always_hidden_draws: list[dict[str, Any]] = []
    for cid, comp in sorted(parsed.components.items()):
        for idx, draw in enumerate(comp.draws):
            if (int(cid), idx) not in visible_draws:
                always_hidden_draws.append({
                    'component_id': int(cid),
                    'draw_index': idx,
                    'mesh_name': draw.mesh_name,
                    'first': draw.first,
                    'count': draw.count,
                    'conditions': list(draw.conditions),
                })

    orphan_sections = _find_orphan_ini_draw_sections(parsed)
    dropped_shader_variants = list(
        (parsed.shader_variants or {}).get('dropped') or ()
    )[:16]

    meta_control_switches = classify_meta_control_switches(parsed)
    meta_cf = {k.casefold() for k in meta_control_switches}
    if switches_unmapped is not None:
        unmapped_switches_list = [
            str(v) for v in switches_unmapped
            if str(v).strip() and str(v).casefold() not in meta_cf
        ]
    else:
        consumed_vars: set[str] = set(meta_control_switches.keys())
        for sk, sv in (getattr(parsed, 'shape_controls', None) or {}).items():
            if isinstance(sk, str) and sk.startswith('$'):
                consumed_vars.add(sk)
            driver = getattr(sv, 'driver_var', None)
            if driver:
                consumed_vars.add(str(driver))
        unmapped_switches_list = collect_unmapped_switches(
            getattr(parsed, 'key_swaps', None) or {},
            set((plan.switch_domains or {}).keys()),
            (),
            consumed_variables=consumed_vars,
            use_efmi_switches=True,
        )

    # 4. Unresolved resources.
    resources_gap = _find_unresolved_resources(parsed, slot_map)

    # 5. Downgraded / unsupported effects from adapter reports.
    downgraded_effects: list[dict[str, Any]] = []
    for rep in adapter_reports or ():
        if not isinstance(rep, Mapping):
            continue
        for diag in rep.get('diagnostics') or ():
            if isinstance(diag, Mapping) and diag.get('tier') in ('approximate', 'unsupported'):
                downgraded_effects.append(dict(diag))

    # 6. Split-mesh vanilla overlap detection: when a mapped component's original
    # match_index_count exceeds its mapped official mesh by an unclaimed, non-hidden
    # LOD0 official mesh's index count, that secondary vanilla mesh will render as a
    # duplicate overlay unless hidden via export.hide_official_targets.
    hidden_cf = {str(h).strip().casefold() for h in (hidden_targets or ()) if str(h).strip()}
    unclaimed_visible = [
        m for m in lod0_meshes
        if not m.get('claimed_by')
        and str(m.get('name') or '').casefold() not in hidden_cf
        and not any(str(m.get('name') or '').casefold() in h for h in hidden_cf)
    ]
    split_mesh_overlaps: list[dict[str, Any]] = []
    for cid_str, centry in sorted(((slot_map or {}).get('components') or {}).items(), key=lambda kv: str(kv[0])):
        if not isinstance(centry, Mapping):
            continue
        src_ic = centry.get('source_match_index_count')
        off_ic = centry.get('official_index_count')
        if not isinstance(src_ic, int) or not isinstance(off_ic, int) or src_ic <= off_ic:
            continue
        delta = src_ic - off_ic
        tol = max(6, int(delta * 0.02))
        for cand in unclaimed_visible:
            cand_ic = int(cand.get('index_count') or 0)
            if cand_ic > 0 and abs(cand_ic - delta) <= tol:
                split_mesh_overlaps.append({
                    'component_id': int(cid_str),
                    'mapped_official': str(centry.get('official_name') or ''),
                    'source_match_index_count': src_ic,
                    'official_index_count': off_ic,
                    'index_delta': delta,
                    'overlapping_vanilla_mesh': str(cand.get('name') or ''),
                    'overlapping_index_count': cand_ic,
                    'overlapping_palette_count': int(cand.get('palette_count') or 0),
                })

    skin_sanitized_records = [
        dict(row) for row in (skin_sanitized or ())
        if isinstance(row, Mapping) and (row.get('removed_groups') or row.get('reassigned_vertices'))
    ]

    layouts = getattr(parsed, 'buffer_layouts', [])
    counts = {
        'index_hash_conflicts': sum(row['conflict'] for row in collisions),
        'buffer_layouts': sum(row['state'] == 'candidate' for row in layouts),
        'unmapped_components': len(unmapped_records),
        'skipped_unmodified_targets': len(unmodified_records),
        'unknown_condition_variables': len(plan.unknown_variables),
        'always_hidden_draws': len(always_hidden_draws),
        'uncovered_switch_components': len(uncovered_components),
        'switches_unmapped': len(unmapped_switches_list),
        'orphan_ini_draw_sections': len(orphan_sections),
        'unresolved_textures': len(resources_gap['unresolved_textures']),
        'downgraded_effects': len(downgraded_effects),
        'split_mesh_overlaps': len(split_mesh_overlaps),
        'skin_sanitized': len(skin_sanitized_records),
    }
    # Benign informational ledgers (`skipped_unmodified_targets` preserves untouched
    # vanilla meshes in-game; `uncovered_switch_components` is normal for parts hidden
    # in toggle-off states) are reported for visibility without triggering `has_gaps`.
    _INFO_ONLY_GAP_KEYS = frozenset({'skipped_unmodified_targets', 'uncovered_switch_components'})
    has_gaps = any(v > 0 for k, v in counts.items() if k not in _INFO_ONLY_GAP_KEYS)

    return {
        'has_gaps': has_gaps,
        'summary_counts': counts,
        'index_count_collisions': collisions,
        'filtered_lod_components': (slot_map or {}).get('filtered_lod_components', []),
        'buffer_layouts': layouts,
        'unmapped_components': unmapped_records,
        'skipped_unmodified_targets': unmodified_records,
        'split_mesh_overlaps': split_mesh_overlaps,
        'skin_sanitized': skin_sanitized_records[:24],
        'branch_and_draw_anomalies': {
            'unknown_condition_variables': list(plan.unknown_variables),
            'always_hidden_draws': always_hidden_draws[:24],
            'uncovered_switch_states': uncovered_components[:16],
            'switches_unmapped': unmapped_switches_list[:32],
            'meta_control_switches': meta_control_switches,
            'orphan_ini_draw_sections': orphan_sections,
            'dropped_shader_variants': dropped_shader_variants,
        },
        'unresolved_resources': resources_gap,
        'downgraded_effects': downgraded_effects[:24],
        'official_catalog': {
            'lod0_meshes': lod0_meshes,
            'textures': official_textures[:120],
        },
    }
