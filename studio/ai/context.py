"""Compact diagnostic context builder and on-demand INI slice reader for AI."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from studio import platform_compat
from studio.ai.mor import _centers, _local, mor_candidates
from studio.ai.pixel_constants import constant_evidence
from studio.pipeline.material_visibility import alpha_samples, alpha_settings, material_values, official_materials
from studio.core.characters import auto_detect_character, load_mod_profile, resolve_character
from studio.pipeline.diagnostics import build_actionable_gaps
from studio.pipeline.efmi.parser import parse_mod
from studio.pipeline.texture_parity import parity_summary

__all__ = [
    'build_ai_context',
    'inspect_conversion_report',
    'inspect_official_source',
    'list_ini_sections',
    'read_ini_sections',
    'resolve_official_package_for_mod',
]


def _host_path(path: Path | str | None) -> Path | None:
    """Resolve a host path, translating Wine ``Z:\\...`` paths back to POSIX on Linux."""
    if not path:
        return None
    raw = str(path).strip()
    if not raw:
        return None
    p = Path(raw)
    if p.exists():
        return p
    if platform_compat.is_windows_drive_path(raw):
        translated = platform_compat.to_host_path(raw)
        if translated:
            tp = Path(translated)
            if tp.exists():
                return tp
    return p


def resolve_official_package_for_mod(
    mod_root: Path,
    *,
    character: str | None = None,
    official_package: Path | str | None = None,
    report: dict[str, Any] | None = None,
    slot_map: dict[str, Any] | None = None,
) -> Path | None:
    """Resolve the official ``*.eff`` source directory for ``mod_root``."""
    if official_package:
        p = _host_path(official_package)
        if p is not None and p.is_dir():
            return p
    if slot_map and slot_map.get('source_package'):
        p = _host_path(str(slot_map['source_package']))
        if p is not None and p.is_dir():
            return p
    if report and report.get('bone_slot_map'):
        sm_path = _host_path(str(report['bone_slot_map']))
        if sm_path is not None and sm_path.is_file():
            try:
                sm = json.loads(sm_path.read_text(encoding='utf-8-sig'))
                if sm.get('source_package'):
                    p = _host_path(str(sm['source_package']))
                    if p is not None and p.is_dir():
                        return p
            except (OSError, ValueError):
                pass
    profile, _ = load_mod_profile(None, mod_root)
    char_key = character or profile.get('character')
    if not char_key:
        detected, _ = auto_detect_character(None, mod_root)
        char_key = detected
    if char_key:
        info = resolve_character(None, char_key)
        pkg = info.get('official_package')
        if pkg:
            p = _host_path(pkg)
            if p is not None and p.is_dir():
                return p
    return None


def _load_json_if_exists(path: Path | str | None) -> dict[str, Any] | None:
    p = _host_path(path)
    if p is None or not p.is_file():
        return None
    try:
        data = json.loads(p.read_text(encoding='utf-8-sig'))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _enrich_unmodified_targets(report: dict[str, Any] | None) -> list[dict[str, Any]] | None:
    """Attach ``matches`` / ``unmatched_vertices`` / ``matched_ratio`` from ``channel_transfers``."""
    if not report:
        return None
    raw = report.get('skipped_unmodified_targets')
    if not isinstance(raw, list):
        return None
    transfers_by_obj = {
        str(row.get('object')): row.get('matches')
        for row in (report.get('channel_transfers') or ())
        if isinstance(row, dict) and row.get('object') and isinstance(row.get('matches'), dict)
    }
    enriched: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        row = dict(item)
        matches = row.get('matches') or transfers_by_obj.get(str(row.get('object') or ''))
        if isinstance(matches, dict):
            matched_n = (
                int(matches.get('exact', 0))
                + int(matches.get('corner', 0))
                + int(matches.get('position', 0))
            )
            unmatched_n = int(matches.get('unmatched', 0))
            total_n = matched_n + unmatched_n
            row['matches'] = dict(matches)
            row['unmatched_vertices'] = unmatched_n
            if total_n > 0:
                row['matched_ratio'] = round(matched_n / total_n, 6)
        enriched.append(row)
    return enriched


def _cross_ib_evidence(root, parsed, report, package):
    """Join old and new conversion reports to their original material consumer."""
    materials = official_materials(package)
    assignments = (report or {}).get('material_assignments') or []
    rows = []
    for cid, comp in parsed.components.items():
        for idx, draw in enumerate(comp.draws):
            consumer = getattr(draw, 'material_component_id', None)
            if consumer is None:
                continue
            row = dict(component=cid, source_index=idx, material_component=consumer, mesh_name=draw.mesh_name)
            if len(rows) >= 24:
                return rows
            rows.append(row)
            hits = [r for r in assignments if isinstance(r, dict) and r.get('component') == cid
                    and (r.get('source_index') == idx if r.get('source_index') is not None
                         else draw.mesh_name and draw.mesh_name in str(r.get('object')))]
            if len(hits) != 1:
                continue
            hit = hits[0]
            source = str(hit.get('source_material') or '')
            row.update(source_material=source, geometry_target=hit.get('target'),
                       material_target=hit.get('material_target'))
            settings = hit.get('alpha_test')
            if settings is None:
                # Older reports only identify the source template, not its final edits.
                stem = source.removeprefix('Material').rpartition('_')[0].casefold()
                if stem in materials:
                    settings = alpha_settings(material_values(materials[stem]))
                    row['settings_from_template'] = True
            if not settings:
                continue
            row['alpha_test'] = settings
            try:
                resource = parsed.resources[draw.texture_refs['Diffuse']]
                path = _local(root, resource)
                if path.name != Path((hit.get('texture_overrides') or {}).get('_BaseMap', '')).name:
                    continue
                points = _centers(root, parsed.resources, comp, draw)
                sample = alpha_samples(path, points, float(settings['threshold']))
                if sample:
                    row['source_alpha'] = sample
                    row['near_total_clip'] = bool(settings['enabled'] and sample['below'] >= .98 * sample['samples'])
            except (KeyError, IndexError, OSError, ValueError, RuntimeError, TypeError):
                continue
    return rows


def _compact_component_table(parsed: Any) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for cid, comp in sorted(parsed.components.items()):
        draws_compact: list[dict[str, Any]] = []
        for idx, d in enumerate(comp.draws[:20]):
            drow: dict[str, Any] = {
                'draw_index': idx,
                'mesh_name': d.mesh_name,
                'first': d.first,
                'count': d.count,
            }
            if d.conditions:
                drow['conditions'] = list(d.conditions)
            if getattr(d, 'material_component_id', None) is not None:
                drow['material_component'] = d.material_component_id
            if d.texture_refs:
                drow['textures'] = dict(d.texture_refs)
            if d.ttl:
                drow['ttl'] = True
            draws_compact.append(drow)
        crow: dict[str, Any] = {
            'component_id': int(cid),
            'hash': str(comp.hash or ''),
            'match_index_count': comp.match_index_count,
            'draw_count': len(comp.draws),
            'draws': draws_compact,
        }
        if comp.taken_over:
            crow['taken_over'] = True
        if comp.ib_skip_only:
            crow['ib_skip_only'] = True
        if comp.texture_only_passthrough:
            crow['texture_only_passthrough'] = True
        if getattr(comp, 'vanilla_fallback_conditions', None):
            crow['vanilla_fallback_conditions'] = list(comp.vanilla_fallback_conditions)
        if comp.texture_refs:
            crow['texture_refs'] = dict(comp.texture_refs)
        rows.append(crow)
    return rows


def build_ai_context(
    mod_root: Path | str,
    *,
    character: str | None = None,
    official_package: Path | str | None = None,
    report_path: Path | str | None = None,
    slot_map_path: Path | str | None = None,
) -> dict[str, Any]:
    """Assemble a compact, structured diagnostic context bundle for the AI assistant."""
    mod_path = Path(mod_root).resolve()
    profile, profile_path = load_mod_profile(None, mod_path)
    report = _load_json_if_exists(report_path)
    slot_map = _load_json_if_exists(slot_map_path)
    if slot_map is None and report and report.get('bone_slot_map'):
        slot_map = _load_json_if_exists(report.get('bone_slot_map'))

    pkg_dir = resolve_official_package_for_mod(
        mod_path,
        character=character,
        official_package=official_package,
        report=report,
        slot_map=slot_map,
    )

    # Parse clean baseline without saved supplement so the LLM sees raw structure.
    parsed = parse_mod(mod_path, apply_supplement=False)
    gaps = build_actionable_gaps(
        mod_path,
        parsed=parsed,
        slot_map=slot_map,
        official_package=pkg_dir,
        skipped_unmapped_components=(
            report.get('skipped_unmapped_components') if report else None
        ),
        skipped_unmodified_targets=_enrich_unmodified_targets(report),
        adapter_reports=report.get('adapters') if report else None,
        skin_sanitized=report.get('skin_sanitized') if report else None,
        hidden_targets=report.get('hidden_targets') if report else None,
        switches_unmapped=report.get('switches_unmapped') if report else None,
    )

    # Trim long texture catalogs from the initial bundle when no texture gaps exist;
    # the agent can still call `inspect_official_assets` on demand.
    compact_gaps = {}
    constants = constant_evidence(mod_path, parsed, report, pkg_dir)
    if constants:
        compact_gaps['pixel_constants'] = constants
    cross_ib = _cross_ib_evidence(mod_path, parsed, report, pkg_dir)
    if cross_ib:
        compact_gaps['cross_ib_materials'] = cross_ib
    candidates = mor_candidates(mod_path, parsed)
    if candidates:
        compact_gaps['mor_stripe_candidates'] = {
            'guidance': (
                'Repeated directional changes near UV0 triangle centers may be intentional. '
                'Only propose a matching material_decision in supplement.material_decisions when the '
                'user reports corresponding in-game artifacts. Select at most one channel per draw '
                'and preserve existing rules on that draw. '
                'The suggested byte is the mean of matching windows. Explain that the draw-local copy '
                'loses detail across the entire selected channel. Do not infer clipping or missing geometry.'
            ),
            'candidates': candidates,
        }
    compact_gaps.update(gaps)
    if parity := parity_summary(report):
        compact_gaps['texture_parity'] = parity
        if parity.get('issues'):
            compact_gaps['has_gaps'] = True
            compact_gaps['summary_counts']['texture_parity'] = parity.get('issue_count', len(parity['issues']))
    if report and 'filtered_lod_components' in report:
        compact_gaps['filtered_lod_components'] = report['filtered_lod_components']
    failures = (report or {}).get('reconstruction_failures') or []
    if failures:
        compact_gaps['reconstruction_failures'] = failures[:24]
        compact_gaps['summary_counts']['reconstruction_failures'] = len(failures)
        compact_gaps['has_gaps'] = True
    has_tex_gap = bool(
        (compact_gaps.get('texture_parity') or {}).get('issues')
        or (gaps.get('summary_counts') or {}).get('unresolved_textures', 0)
        or (gaps.get('unresolved_resources') or {}).get('texture_warnings')
    )
    if isinstance(compact_gaps.get('official_catalog'), dict):
        cat = dict(compact_gaps['official_catalog'])
        all_tex = list(cat.get('textures') or ())
        if not has_tex_gap and len(all_tex) > 24:
            cat['textures'] = all_tex[:24]
            cat['textures_total'] = len(all_tex)
        compact_gaps['official_catalog'] = cat

    res_names_sorted = sorted(parsed.resources.keys())
    unmapped_cf = {
        str(v).casefold()
        for v in (
            (compact_gaps.get('branch_and_draw_anomalies') or {}).get('switches_unmapped')
            or ()
        )
    }
    ordered_swaps = sorted(
        parsed.key_swaps.items(),
        key=lambda kv: (0 if str(kv[0]).casefold() in unmapped_cf else 1, str(kv[0]).casefold()),
    )
    bundle: dict[str, Any] = {
        'mod_root': str(mod_path),
        'mod_name': mod_path.name,
        'actionable_gaps': compact_gaps,
        'official_package': str(pkg_dir) if pkg_dir else '',
        'profile_path': str(profile_path) if profile_path else '',
        'existing_profile': profile,
        'parse_path': parsed.parse_path,
        'has_merged_skeleton': bool(parsed.has_merged_skeleton),
        'defaults': dict(list(parsed.defaults.items())[:96]),
        'key_swaps': {
            k: {'values': v.get('values'), 'key': v.get('key', '')}
            for k, v in ordered_swaps[:96]
        },
        'components': _compact_component_table(parsed),
        'resource_count': len(res_names_sorted),
    }
    if has_tex_gap or len(res_names_sorted) <= 60:
        bundle['resource_names'] = res_names_sorted[:80]
    return bundle


def list_ini_sections(mod_root: Path | str, filter_prefix: str = '') -> list[dict[str, Any]]:
    """List INI section headers in ``mod_root`` (optionally filtered by substring)."""
    mod_path = Path(mod_root).resolve()
    parsed = parse_mod(mod_path, apply_supplement=False)
    needle = str(filter_prefix or '').strip().casefold()
    out: list[dict[str, Any]] = []
    for sec in parsed.all_sections:
        if needle and needle not in sec.name.casefold():
            continue
        out.append({
            'name': sec.name,
            'file': str(sec.source_ini.relative_to(mod_path))
            if sec.source_ini and sec.source_ini.is_relative_to(mod_path)
            else (sec.source_ini.name if sec.source_ini else ''),
            'line_count': len(sec.lines),
        })
    return out[:120]


def read_ini_sections(
    mod_root: Path | str,
    names: list[str],
    *,
    max_chars: int = 16000,
) -> dict[str, Any]:
    """Return raw INI text for requested section names, capped at ``max_chars``."""
    mod_path = Path(mod_root).resolve()
    parsed = parse_mod(mod_path, apply_supplement=False)
    by_cf = {s.name.casefold(): s for s in parsed.all_sections}
    found: dict[str, str] = {}
    missing: list[str] = []
    used = 0
    for raw_name in names[:20]:
        key = str(raw_name or '').strip()
        sec = by_cf.get(key.casefold())
        if sec is None:
            missing.append(key)
            continue
        body = f'[{sec.name}]\n' + '\n'.join(sec.lines)
        remaining = max_chars - used
        if remaining <= 0:
            break
        if len(body) > remaining:
            body = body[:remaining] + '\n; ...(truncated)'
        found[sec.name] = body
        used += len(body)
    return {'sections': found, 'missing': missing, 'truncated': used >= max_chars}


def inspect_official_source(official_package: Path | str | None) -> dict[str, Any]:
    """Inspect official meshes across LODs and texture names."""
    if not official_package or not Path(official_package).is_dir():
        return {'available': False, 'lod0_meshes': [], 'reduced_lod_meshes': [], 'textures': []}
    from studio.pipeline.diagnostics import _collect_official_catalog

    tiers = []
    meshes, textures = _collect_official_catalog(Path(official_package), tiers=tiers)
    return {
        'available': True,
        'package': str(official_package),
        'lod0_meshes': meshes,
        'reduced_lod_meshes': [
            {key: mesh[key] for key in ('name', 'lod', 'index_count')}
            for mesh in tiers if mesh['lod'] > 0
        ],
        'textures': textures[:160],
    }


def _row_matches_filter(row: Any, needle: str) -> bool:
    if not needle:
        return True
    try:
        blob = json.dumps(row, ensure_ascii=False, separators=(',', ':')).casefold()
    except TypeError:
        blob = str(row).casefold()
    return needle in blob


def inspect_conversion_report(
    report_path: Path | str | None,
    *,
    section: str = 'summary',
    filter_text: str = '',
    max_items: int = 30,
) -> dict[str, Any]:
    """Inspect slices of the latest ``conversion-report.json`` on demand.

    Supported ``section`` values:
    - ``'summary'``: export counts, hidden targets, skipped/sanitized summaries,
      and available report section counts.
    - ``'materials'``: compact ``material_assignments`` rows (object, component,
      target, material_slot, source/exported material, texture_overrides, warnings).
    - ``'bindings'``: compact exported mesh ``bindings`` rows.
    - ``'texture_parity'``: source draw resources and final Part DDS comparisons.
    - ``'transfers'``: ``channel_transfers`` rows (coverage & match breakdown).
    - ``'derived'``: ``derived_copies``, ``renderer_material_passes``, and ``cutouts``.
    """
    report = _load_json_if_exists(report_path)
    if not report:
        return {'available': False, 'error': 'No conversion report available for this mod yet.'}

    sec = str(section or 'summary').strip().lower()
    needle = str(filter_text or '').strip().casefold()
    limit = max(1, min(40, int(max_items or 30)))

    if sec in ('summary', 'overview'):
        return {
            'available': True,
            'section': 'summary',
            'texture_parity': parity_summary(report),
            'export': report.get('export') or {},
            'hidden_targets': list(report.get('hidden_targets') or ())[:40],
            'skipped_unmapped_components': list(report.get('skipped_unmapped_components') or ()),
            'skipped_unmodified_targets': _enrich_unmodified_targets(report) or [],
            'switches_unmapped': list(report.get('switches_unmapped') or ())[:40],
            'meta_control_switches': dict(report.get('meta_control_switches') or {}),
            'skin_sanitized': list(report.get('skin_sanitized') or ())[:20],
            'filtered_lod_components': report.get('filtered_lod_components', []),
            'adapters': [
                {
                    'adapter': a.get('adapter'),
                    'applied': list(a.get('applied') or ())[:8],
                }
                for a in (report.get('adapters') or ())
                if isinstance(a, dict)
            ],
            'available_sections': {
                'materials': len(report.get('material_assignments') or ()),
                'bindings': len(report.get('bindings') or ()),
                'transfers': len(report.get('channel_transfers') or ()),
                'derived': len(report.get('derived_copies') or ()),
            },
        }

    if sec == 'texture_parity':
        rows = [row for row in (report.get(sec) or {}).get('checks', []) if _row_matches_filter(row, needle)]
        return {'available': bool(report.get(sec)), 'section': sec, **parity_summary(report),
                'items': rows[:limit], 'total_matched': len(rows), 'truncated': len(rows) > limit}

    if sec in ('materials', 'material_assignments'):
        rows = []
        for row in report.get('material_assignments') or ():
            if not isinstance(row, dict) or not _row_matches_filter(row, needle):
                continue
            compact_row: dict[str, Any] = {
                'object': row.get('object'),
                'component': row.get('component'),
                'target': row.get('target'),
                'material_slot': row.get('material_slot'),
                'source_material': row.get('source_material'),
                'source_index': row.get('source_index'),
                'material_component': row.get('material_component'),
                'material_target': row.get('material_target'),
                'alpha_test': row.get('alpha_test'),
                'pixel_constants': row.get('pixel_constants'),
                'applied_material_props': row.get('applied_material_props'),
                'exported_material': row.get('exported_material'),
            }
            if row.get('texture_overrides'):
                compact_row['texture_overrides'] = {
                    str(k): Path(str(v)).name if v else ''
                    for k, v in (row.get('texture_overrides') or {}).items()
                }
            if row.get('warnings'):
                compact_row['warnings'] = list(row.get('warnings') or ())[:6]
            if row.get('passthrough'):
                compact_row['passthrough'] = True
            rows.append(compact_row)
        return {
            'available': True,
            'section': 'materials',
            'filter': filter_text,
            'total_matched': len(rows),
            'items': rows[:limit],
            'truncated': len(rows) > limit,
        }

    if sec in ('bindings', 'meshes'):
        rows = []
        for row in report.get('bindings') or ():
            if not isinstance(row, dict) or not _row_matches_filter(row, needle):
                continue
            compact_row = {
                'efmi_object': row.get('efmi_object'),
                'component': row.get('component'),
                'official_target': row.get('official_target') or row.get('target'),
                'vertices': row.get('vertices'),
                'triangles': row.get('triangles'),
                'materials': row.get('materials'),
            }
            if row.get('cutout_mode'):
                compact_row['cutout_mode'] = row.get('cutout_mode')
            rows.append(compact_row)
        return {
            'available': True,
            'section': 'bindings',
            'filter': filter_text,
            'total_matched': len(rows),
            'items': rows[:limit],
            'truncated': len(rows) > limit,
        }

    if sec in ('transfers', 'channel_transfers'):
        rows = [
            {
                'object': r.get('object'),
                'coverage': r.get('coverage'),
                'applied': r.get('applied'),
                'matches': r.get('matches'),
            }
            for r in (report.get('channel_transfers') or ())
            if isinstance(r, dict) and _row_matches_filter(r, needle)
        ]
        return {
            'available': True,
            'section': 'transfers',
            'filter': filter_text,
            'total_matched': len(rows),
            'items': rows[:limit],
            'truncated': len(rows) > limit,
        }

    if sec in ('derived', 'derived_copies', 'cutouts'):
        derived = [
            r for r in (report.get('derived_copies') or ())
            if _row_matches_filter(r, needle)
        ]
        cutouts = [
            r for r in (report.get('cutout_reports') or report.get('cutouts') or ())
            if _row_matches_filter(r, needle)
        ]
        return {
            'available': True,
            'section': 'derived',
            'filter': filter_text,
            'derived_copies': derived[:limit],
            'cutouts': cutouts[:12],
            'truncated': len(derived) > limit,
        }

    return {
        'available': True,
        'error': f'Unknown report section {section!r}; choose from summary, materials, bindings, transfers, derived.',
    }
