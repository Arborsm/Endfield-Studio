"""Structured conversion export summary builder for the batch conversion queue.

Parses ``*-conversion-report.json`` (plus job ``HEALTH`` / artifacts / options /
error tail fallbacks) into a compact, UI-ready ``ConversionExportSummary`` dict
that exposes:
- Outcome & timing (status, durationSec, exportSeconds, scriptVersion)
- Artifact counts (meshes, materials, textures, vertices, triangles, switches,
  shape controls, cutouts, repaired triangles, transcoded DDS, dedupe savings)
- Exported feature badges ("feats": EFF v2/v3 scripts, switches, 3D bone drag,
  CS live material sliders, pixel/geometry cutouts, native IB overrides,
  surface/dissolve effects, auto-LOD, texture optimization, physics, etc.)
- Adapter execution status (applied / warning / skipped / disabled + highlights)
- Actionable diagnostics & downgrades (shader effect_diagnostics, interaction
  downgrades, unmapped switches, post-export failures, unmapped components)
- Concise root-cause error summary for failed runs.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

_MAX_DIAGNOSTICS = 50
_MAX_HIGHLIGHTS = 4
_MAX_ERROR_LINES = 6


def _safe_int(val: Any, default: int = 0) -> int:
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def _safe_float(val: Any) -> float | None:
    try:
        f = float(val)
        return round(f, 2) if f >= 0 else None
    except (TypeError, ValueError):
        return None


def _find_report_file(reports_hint: str | Path | None, out_dir: str | Path | None = None) -> Path | None:
    """Locate the newest ``*-conversion-report.json`` from artifacts or output sibling dirs."""
    candidates: list[Path] = []
    if reports_hint:
        p = Path(str(reports_hint))
        if p.is_file():
            return p
        if p.is_dir():
            candidates.extend(p.glob('*-conversion-report.json'))
            if not candidates:
                candidates.extend(p.glob('*conversion-report*.json'))
    if not candidates and out_dir:
        out_p = Path(str(out_dir))
        for probe in (out_p / 'reports', out_p.parent / 'reports'):
            if probe.is_dir():
                candidates.extend(probe.glob('*-conversion-report.json'))
    if not candidates:
        return None
    try:
        candidates.sort(key=lambda item: item.stat().st_mtime, reverse=True)
    except OSError:
        candidates.sort(key=lambda item: item.name, reverse=True)
    return candidates[0]


def _parse_health(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                return parsed
        except (ValueError, TypeError):
            pass
    return {}


def _is_skipped_action(text: str) -> bool:
    low = text.strip().lower()
    return low.startswith('skipped:') or low.startswith('skipped ') or ': skipped' in low


def _is_benign_adapter_note(text: str) -> bool:
    low = text.lower()
    return (
        'cleared (bound to null)' in low
        or 'handled by the cutout pipeline' in low
        or 'staging name or vanilla dump' in low
    )


def _extract_adapters(
    report: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return ``(adapter_entries, adapter_diagnostics)``."""
    adapters_out: list[dict[str, Any]] = []
    diags_out: list[dict[str, Any]] = []
    seen_diag_keys: set[tuple[str, str, str]] = set()

    def push_diag(
        severity: str,
        category: str,
        source: str,
        title: str,
        detail: str = '',
        tier: str | None = None,
    ) -> None:
        if len(diags_out) >= _MAX_DIAGNOSTICS:
            return
        key = (category, source.strip(), title.strip()[:120])
        if key in seen_diag_keys:
            return
        seen_diag_keys.add(key)
        entry: dict[str, Any] = {
            'severity': severity,
            'category': category,
            'source': source.strip(),
            'title': title.strip(),
            'detail': detail.strip(),
        }
        if tier:
            entry['tier'] = tier
        diags_out.append(entry)

    def push_effect(item: dict[str, Any], default_name: str) -> None:
        tier = str(item.get('tier') or 'unsupported').strip().lower()
        draw = str(item.get('draw_name') or item.get('shader') or default_name).strip()
        cap = str(item.get('capability') or '').strip()
        title = str(item.get('effect_summary') or cap or draw).strip()
        why = str(item.get('why_not_exact') or '').strip()
        lost = str(item.get('what_is_lost') or '').strip()
        fallback = str(item.get('applied_fallback') or '').strip()
        parts = (why, f'lost: {lost}' if lost else '', f'fallback: {fallback}' if fallback else '')
        severity = 'info' if tier in ('baked', 'exact', 'disabled') else 'warning'
        source = f'{draw} ({cap})' if cap else draw
        push_diag(severity, 'shader', source, title, ' | '.join(filter(None, parts)), tier=tier)

    for raw in report.get('adapters') or []:
        if not isinstance(raw, dict):
            continue
        name = str(raw.get('name') or '').strip()
        if not name:
            continue
        enabled = bool(raw.get('enabled', True))
        raw_reason = str(raw.get('reason') or '').strip()
        applied_list = [str(x).strip() for x in (raw.get('applied') or []) if str(x).strip()]
        real_applied = [x for x in applied_list if not _is_skipped_action(x)]
        skipped_applied = [x for x in applied_list if _is_skipped_action(x)]
        added_parts = list(raw.get('added_parts') or [])
        removed_parts = list(raw.get('removed_parts') or [])
        downgrades = [str(x).strip() for x in (raw.get('downgrade') or []) if str(x).strip()]
        warnings = [str(x).strip() for x in (raw.get('warnings') or []) if str(x).strip()]
        structured_diags = raw.get('diagnostics') if isinstance(raw.get('diagnostics'), list) else []

        meaningful_downgrades = [d for d in downgrades if not _is_benign_adapter_note(d)]

        # Extract structured shader effect diagnostics if present (effect_diagnostics adapter).
        active_diag_count = warning_count = 0
        if structured_diags:
            for diag in structured_diags:
                if not isinstance(diag, dict):
                    continue
                push_effect(diag, name)
                tier = str(diag.get('tier') or '').strip().lower()
                if tier != 'disabled':
                    active_diag_count += 1
                    warning_count += tier not in ('baked', 'exact')
        else:
            warning_count = len(warnings) + len(meaningful_downgrades)
            if name != 'effect_diagnostics':
                for w in warnings:
                    push_diag('warning', 'adapter', name, w)
                for dg in meaningful_downgrades:
                    push_diag('warning', 'adapter', name, dg, tier='downgraded')

        applied_count = len(real_applied) + len(added_parts) + len(removed_parts)
        if not enabled:
            ad_status = 'disabled'
        elif applied_count > 0:
            ad_status = 'applied'
        elif warning_count > 0 or active_diag_count:
            ad_status = 'warning'
        else:
            ad_status = 'skipped'

        if not enabled:
            reason = raw_reason or 'disabled'
        elif real_applied:
            reason = real_applied[0]
        elif active_diag_count:
            reason = f'{active_diag_count} shader effects analyzed'
        elif meaningful_downgrades:
            reason = meaningful_downgrades[0]
        elif skipped_applied:
            reason = skipped_applied[0]
        else:
            reason = raw_reason

        highlights: list[str] = []
        for entry in real_applied[:_MAX_HIGHLIGHTS]:
            highlights.append(entry)
        if len(highlights) < _MAX_HIGHLIGHTS:
            for entry in meaningful_downgrades[: _MAX_HIGHLIGHTS - len(highlights)]:
                highlights.append(entry)
        if len(highlights) < _MAX_HIGHLIGHTS and not highlights and skipped_applied:
            highlights.append(skipped_applied[0])

        adapters_out.append({
            'name': name,
            'status': ad_status,
            'enabled': enabled,
            'appliedCount': applied_count,
            'addedParts': len(added_parts),
            'removedParts': len(removed_parts),
            'downgradeCount': len(meaningful_downgrades),
            'warningCount': warning_count,
            'reason': reason[:220],
            'highlights': [h[:220] for h in highlights],
        })

    for item in report.get('effect_diagnostics') or []:
        if isinstance(item, dict):
            push_effect(item, 'shader')

    # Sort adapters: applied -> warning -> skipped -> disabled
    rank = {'applied': 0, 'warning': 1, 'skipped': 2, 'disabled': 3}
    adapters_out.sort(key=lambda a: (rank.get(a['status'], 9), a['name']))
    return adapters_out, diags_out


def _extract_error_lines(error: str, log_tail: list[str] | None) -> tuple[str, list[str]]:
    lines = [str(ln).rstrip() for ln in (log_tail or []) if str(ln).strip()]
    picked: list[str] = []
    for ln in lines:
        up = ln.upper()
        if any(tok in up for tok in ('ERROR', 'TRACEBACK', 'EXCEPTION', 'FAILED', 'RUNTIMEERROR', 'VALUEERROR', 'FILENOTFOUND')):
            picked.append(ln.strip()[:260])
    if not picked and lines:
        picked = [
            ln.strip()[:260]
            for ln in lines[-_MAX_ERROR_LINES:]
            if not ln.lstrip().startswith('[progress]')
        ]
    picked = picked[-_MAX_ERROR_LINES:]
    summary = str(error or '').strip()
    if not summary and picked:
        summary = picked[-1]
    return summary[:320], picked


def build_conversion_summary(
    *,
    status: str,
    target_ecosystem: str = 'eff',
    artifacts: dict[str, Any] | None = None,
    options: dict[str, Any] | None = None,
    error: str = '',
    duration_sec: float | None = None,
    log_tail: list[str] | None = None,
) -> dict[str, Any]:
    """Build a compact, UI-ready ``ConversionExportSummary`` dictionary."""
    art = dict(artifacts or {})
    opts = dict(options or {})
    eco = str(target_ecosystem or opts.get('targetEcosystem') or 'eff').strip().lower()
    if eco not in ('eff', 'bem'):
        eco = 'eff'

    out_dir = str(art.get('out') or '').strip() or None
    installed_dir = str(art.get('installed') or '').strip() or None
    display_out = installed_dir or out_dir
    health = _parse_health(art.get('health'))

    report_path = _find_report_file(art.get('reports'), out_dir)
    report: dict[str, Any] = {}
    if report_path is not None:
        try:
            loaded = json.loads(report_path.read_text(encoding='utf-8'))
            if isinstance(loaded, dict):
                report = loaded
        except (OSError, ValueError, TypeError):
            report = {}

    export_info = report.get('export') if isinstance(report.get('export'), dict) else {}
    ini_rules = report.get('ini_rules') if isinstance(report.get('ini_rules'), dict) else {}
    interactions_block = report.get('interactions') if isinstance(report.get('interactions'), dict) else {}
    ini_interactions = ini_rules.get('interactions') if isinstance(ini_rules.get('interactions'), dict) else {}
    ini_surface = ini_rules.get('surface') if isinstance(ini_rules.get('surface'), dict) else {}
    ini_dissolve = ini_rules.get('dissolve') if isinstance(ini_rules.get('dissolve'), dict) else {}
    res_dedupe = report.get('resource_dedupe') if isinstance(report.get('resource_dedupe'), dict) else {}
    shader_variants = report.get('shader_variants') if isinstance(report.get('shader_variants'), dict) else {}

    # Counts
    bindings = report.get('bindings') if isinstance(report.get('bindings'), list) else []
    total_verts = sum(_safe_int(b.get('vertices')) for b in bindings if isinstance(b, dict))
    total_tris = sum(_safe_int(b.get('triangles')) for b in bindings if isinstance(b, dict))

    meshes = _safe_int(export_info.get('meshes'), _safe_int(health.get('meshes')))
    materials = _safe_int(export_info.get('materials'), _safe_int(health.get('materials')))
    textures = _safe_int(export_info.get('textures'), _safe_int(health.get('textures')))
    effects = _safe_int(export_info.get('effects'))

    switches_list = report.get('switches') if isinstance(report.get('switches'), list) else []
    switches_unmapped = report.get('switches_unmapped') if isinstance(report.get('switches_unmapped'), list) else []
    switches_count = len(switches_list) if switches_list else _safe_int(health.get('switches'))

    driven_shapes = report.get('driven_shape_bindings') if isinstance(report.get('driven_shape_bindings'), list) else []
    material_slider_params = ini_rules.get('parameters') if isinstance(ini_rules.get('parameters'), list) else []
    material_slider_rules = ini_rules.get('rules') if isinstance(ini_rules.get('rules'), list) else []
    bone_drag_interacts = ini_interactions.get('interacts') if isinstance(ini_interactions.get('interacts'), list) else []
    surface_rules = ini_surface.get('rules') if isinstance(ini_surface.get('rules'), list) else []
    dissolve_rules = ini_dissolve.get('rules') if isinstance(ini_dissolve.get('rules'), list) else []
    dissolve_springs = ini_dissolve.get('springs') if isinstance(ini_dissolve.get('springs'), list) else []

    shape_controls = _safe_int(health.get('controls'))
    if not shape_controls:
        shape_controls = len(driven_shapes) + len(material_slider_params)

    cutout_variants = report.get('cutout_variants') if isinstance(report.get('cutout_variants'), list) else []
    pixel_cutouts = geometry_cutouts = 0
    for cutout in cutout_variants:
        if not isinstance(cutout, dict):
            continue
        mode = str(cutout.get('mode') or '').lower()
        if mode == 'pixel_alpha_test':
            pixel_cutouts += 1
        elif mode == 'geometry_cull':
            geometry_cutouts += 1

    native_ib_overrides = report.get('native_ib_overrides') if isinstance(report.get('native_ib_overrides'), list) else []

    repaired_entries = report.get('degenerate_triangles_repaired')
    repaired_tris = 0
    if isinstance(repaired_entries, list):
        for entry in repaired_entries:
            if isinstance(entry, dict):
                repaired_tris += _safe_int(entry.get('uv_triangles_repaired')) + _safe_int(entry.get('position_triangles_repaired'))
    if not repaired_tris:
        repaired_tris = _safe_int(health.get('repairedTriangles'))

    transcoded_dds = len(report.get('transcoded_dds') or []) if isinstance(report.get('transcoded_dds'), list) else 0

    dedupe_meshes = res_dedupe.get('meshes') if isinstance(res_dedupe.get('meshes'), dict) else {}
    dedupe_mats = res_dedupe.get('materials') if isinstance(res_dedupe.get('materials'), dict) else {}
    dedupe_parts = res_dedupe.get('parts') if isinstance(res_dedupe.get('parts'), dict) else {}
    dedupe_switches = res_dedupe.get('switches') if isinstance(res_dedupe.get('switches'), dict) else {}
    shared_textures = report.get('texture_dedupe') if isinstance(report.get('texture_dedupe'), dict) else {}
    deduped_resources = (
        _safe_int(shared_textures.get('files'))
        + _safe_int(dedupe_meshes.get('removed_meshes'))
        + _safe_int(dedupe_mats.get('removed_materials'))
        + _safe_int(dedupe_parts.get('removed_parts'))
    )
    deduped_bytes = (
        _safe_int(shared_textures.get('savedBytes'))
        + _safe_int(dedupe_meshes.get('removed_bytes'))
        + _safe_int(dedupe_mats.get('removed_bytes'))
        + _safe_int(dedupe_parts.get('removed_bytes'))
    )
    pruned_switches = _safe_int(
        dedupe_switches.get('pruned_switches'),
        _safe_int(dedupe_switches.get('removed_switches')),
    )

    skipped_unmodified_raw = report.get('skipped_unmodified_targets') if isinstance(report.get('skipped_unmodified_targets'), list) else []
    skipped_targets: list[dict[str, Any]] = []
    for item in skipped_unmodified_raw:
        if isinstance(item, dict):
            target = str(item.get('target_token') or item.get('official_object') or item.get('object') or '').strip()
            if target:
                skipped_targets.append({
                    'target': target,
                    'coverage': round(float(item.get('coverage') or 1.0), 3),
                })

    hidden_targets = [
        str(x).strip()
        for x in (report.get('hidden_targets') or [])
        if str(x).strip()
    ]
    unmapped_components = report.get('skipped_unmapped_components') if isinstance(report.get('skipped_unmapped_components'), list) else []
    post_export_failures = report.get('post_export_failures') if isinstance(report.get('post_export_failures'), list) else []

    shader_collapsed = len(shader_variants.get('collapsed') or []) if isinstance(shader_variants.get('collapsed'), list) else 0
    shader_dropped = len(shader_variants.get('dropped') or []) if isinstance(shader_variants.get('dropped'), list) else 0

    raw_lods = report.get('lod_levels') if isinstance(report.get('lod_levels'), list) else []
    lod_levels = sorted({_safe_int(x, -1) for x in raw_lods if _safe_int(x, -1) >= 0})
    if not lod_levels and status == 'done' and eco == 'eff':
        lods_opt = str(opts.get('lods') or '').strip()
        if lods_opt:
            lod_levels = sorted({_safe_int(x, -1) for x in lods_opt.split(',') if _safe_int(x, -1) >= 0})

    script_version: int | None = None
    if 'script_version' in ini_rules:
        sv = _safe_int(ini_rules.get('script_version'), 0)
        if sv > 0:
            script_version = sv
    elif status == 'done' and eco == 'eff' and report:
        script_version = 1

    # Adapters & diagnostics
    adapters, diagnostics = _extract_adapters(report)

    # Add post_export_failures
    for fail in post_export_failures:
        if len(diagnostics) >= _MAX_DIAGNOSTICS:
            break
        if isinstance(fail, dict):
            src = str(fail.get('step') or fail.get('name') or 'post_export')
            msg = str(fail.get('error') or fail.get('message') or fail)
        else:
            src = 'post_export'
            msg = str(fail)
        diagnostics.insert(0, {
            'severity': 'error',
            'category': 'post_export',
            'source': src[:80],
            'title': msg[:220],
            'detail': '',
        })

    # Add interaction downgrades
    inter_downgrades = interactions_block.get('downgrade') if isinstance(interactions_block.get('downgrade'), list) else []
    for dg in inter_downgrades:
        if len(diagnostics) >= _MAX_DIAGNOSTICS:
            break
        diagnostics.append({
            'severity': 'warning',
            'category': 'interaction',
            'source': 'interactions',
            'title': str(dg)[:220],
            'detail': '',
            'tier': 'downgraded',
        })

    # Add unmapped switches summary
    if switches_unmapped and len(diagnostics) < _MAX_DIAGNOSTICS:
        names = [
            str(s.get('variable') or s.get('label') or s) if isinstance(s, dict) else str(s)
            for s in switches_unmapped[:6]
        ]
        suffix = f' (+{len(switches_unmapped) - 6})' if len(switches_unmapped) > 6 else ''
        diagnostics.append({
            'severity': 'warning',
            'category': 'switch',
            'source': 'switches',
            'title': f'{len(switches_unmapped)} unmapped switches',
            'detail': ', '.join(names) + suffix,
        })

    # Add unmapped components
    if unmapped_components and len(diagnostics) < _MAX_DIAGNOSTICS:
        diagnostics.append({
            'severity': 'warning',
            'category': 'component',
            'source': 'components',
            'title': f'{len(unmapped_components)} unmapped components skipped',
            'detail': ', '.join(f'C{c}' for c in unmapped_components[:8]),
        })

    for item in report.get('skipped_global_textures') or []:
        if len(diagnostics) >= _MAX_DIAGNOSTICS:
            break
        if isinstance(item, dict) and item.get('warning'):
            diagnostics.append({
                'severity': 'warning', 'category': 'shader',
                'source': f"TextureOverride {item.get('hash', '')}",
                'title': str(item['warning']), 'detail': str(item.get('path', '')),
            })

    filtered_lods = report.get('filtered_lod_components') or []
    if filtered_lods and len(diagnostics) < _MAX_DIAGNOSTICS:
        diagnostics.append({
            'severity': 'info', 'category': 'component', 'source': 'lod',
            'title': f'{len(filtered_lods)} duplicate LOD components filtered',
            'detail': '; '.join(
                f"C{row['component']} {row['family']}: LOD{row['lod']} → LOD{row['kept_lod']}"
                for row in filtered_lods[:8]
            ),
        })

    # Surface skin_sanitized (dropped unmapped vertex groups / reassigned vertices)
    skin_sanitized_raw = report.get('skin_sanitized') if isinstance(report.get('skin_sanitized'), list) else []
    if not skin_sanitized_raw and log_tail:
        # Backward-compat parse for older exports that only printed SKIN_SANITIZED.
        for ln in log_tail:
            s = str(ln).strip()
            if s.startswith('SKIN_SANITIZED '):
                rest = s[len('SKIN_SANITIZED '):]
                obj_part, _, tail = rest.partition(' removed ')
                if obj_part and tail:
                    skin_sanitized_raw.append({
                        'object': obj_part.strip(),
                        'removed_groups': [tail.strip()[:120]],
                        'reassigned_vertices': 0,
                    })
    if skin_sanitized_raw and len(diagnostics) < _MAX_DIAGNOSTICS:
        # Group duplicate __mpassN entries for cleaner display.
        seen_base: set[str] = set()
        for entry in skin_sanitized_raw:
            if not isinstance(entry, dict) or len(diagnostics) >= _MAX_DIAGNOSTICS:
                break
            obj_name = str(entry.get('object') or '').strip()
            base_name = obj_name.split('__mpass', 1)[0]
            if base_name in seen_base:
                continue
            seen_base.add(base_name)
            removed = entry.get('removed_groups') or []
            reassigned = _safe_int(entry.get('reassigned_vertices'))
            diagnostics.append({
                'severity': 'warning',
                'category': 'rigging',
                'source': base_name or 'skinning',
                'title': (
                    f'Removed {len(removed)} unmapped vertex group(s), reassigned {reassigned} vertices'
                    if reassigned > 0
                    else f'Removed {len(removed)} unmapped vertex group(s)'
                ),
                'detail': ', '.join(str(g) for g in removed[:10]) + ('…' if len(removed) > 10 else ''),
                'tier': 'rigging',
            })

    # Surface split-mesh vanilla overlaps & unresolved textures from actionable_gaps
    actionable_gaps = report.get('actionable_gaps') if isinstance(report.get('actionable_gaps'), dict) else {}
    for overlap in (actionable_gaps.get('split_mesh_overlaps') or ()):
        if not isinstance(overlap, dict) or len(diagnostics) >= _MAX_DIAGNOSTICS:
            break
        cid = overlap.get('component_id', '?')
        ov_mesh = str(overlap.get('overlapping_vanilla_mesh') or '').strip()
        mapped = str(overlap.get('mapped_official') or '').strip()
        if not ov_mesh:
            continue
        diagnostics.append({
            'severity': 'warning',
            'category': 'component',
            'source': f'C{cid}',
            'title': f'Possible duplicate vanilla mesh: {ov_mesh}',
            'detail': (
                f'C{cid} ({overlap.get("source_match_index_count")} idx) mapped to {mapped} '
                f'({overlap.get("official_index_count")} idx); unclaimed {ov_mesh} '
                f'({overlap.get("overlapping_index_count")} idx) matches the exact delta — '
                f'add to export.hide_official_targets to avoid duplicate overlap.'
            ),
            'tier': 'overlap',
        })

    unresolved_res = actionable_gaps.get('unresolved_resources') if isinstance(actionable_gaps.get('unresolved_resources'), dict) else {}
    unresolved_tex = unresolved_res.get('unresolved_textures') if isinstance(unresolved_res.get('unresolved_textures'), list) else []
    if unresolved_tex and len(diagnostics) < _MAX_DIAGNOSTICS:
        sample_names = [
            Path(str(x.get('filename') or x.get('resource') or '')).name
            for x in unresolved_tex[:5]
            if isinstance(x, dict)
        ]
        suffix = f' (+{len(unresolved_tex) - 5})' if len(unresolved_tex) > 5 else ''
        diagnostics.append({
            'severity': 'info',
            'category': 'texture',
            'source': 'textures',
            'title': f'{len(unresolved_tex)} mod texture(s) unresolved against official hashes',
            'detail': ', '.join(sample_names) + suffix,
            'tier': 'texture',
        })

    # Exported feature badges ("feats")
    features: list[dict[str, Any]] = []

    def add_feat(fid: str, *, count: int | None = None, detail: str = '', tone: str = 'info') -> None:
        badge: dict[str, Any] = {'id': fid, 'tone': tone}
        if count is not None:
            badge['count'] = count
        if detail:
            badge['detail'] = detail
        features.append(badge)

    if eco == 'bem':
        if status == 'done':
            add_feat('bem_package', detail='static' if opts.get('staticOnly') else 'dynamic', tone='accent')
            if opts.get('deploy', True) is not False:
                add_feat('bem_deploy', tone='success')
    else:
        if script_version and script_version >= 3:
            add_feat('eff_script_v3', detail='v3', tone='accent')
        elif script_version == 2:
            add_feat('eff_script_v2', detail='v2', tone='accent')

        if switches_count > 0:
            add_feat('switches', count=switches_count, tone='info')
        panel = report.get('studio_panel')
        if isinstance(panel, dict) and _safe_int(panel.get('widget_count')) > 0:
            add_feat('studio_panel', count=_safe_int(panel['widget_count']), tone='accent')
        if bone_drag_interacts:
            regions = sorted({
                str(i.get('region') or '').strip()
                for i in (interactions_block.get('interactions') or [])
                if isinstance(i, dict) and i.get('region')
            })
            add_feat('bone_drag_3d', count=len(bone_drag_interacts), detail=','.join(regions), tone='accent')
        if material_slider_params:
            add_feat('cs_material_sliders', count=len(material_slider_params), tone='accent')
        if driven_shapes:
            add_feat('driven_shapes', count=len(driven_shapes), tone='info')
        elif shape_controls > 0 and not material_slider_params:
            add_feat('shape_controls', count=shape_controls, tone='info')
        highlights = report.get('material_highlights') or {}
        if status == 'done' and _safe_int(highlights.get('changed')) > 0:
            add_feat('cloth_highlights', count=_safe_int(highlights['changed']))
        if pixel_cutouts > 0:
            add_feat('pixel_cutouts', count=pixel_cutouts, tone='success')
        if geometry_cutouts > 0:
            add_feat('geometry_cutouts', count=geometry_cutouts, tone='info')
        if native_ib_overrides:
            add_feat('native_ib_overrides', count=len(native_ib_overrides), tone='success')
        if surface_rules:
            add_feat('surface_effects', count=len(surface_rules), tone='info')
        if dissolve_rules or dissolve_springs:
            add_feat('dissolve_transitions', count=len(dissolve_rules) or len(dissolve_springs), tone='info')
        if any(a['name'] == 'efmittl_translucency' and a['status'] == 'applied' for a in adapters) or report.get('auto_ttl_donor'):
            add_feat('ttl_translucency', tone='info')
        if report.get('texture_variants'):
            tv = report.get('texture_variants')
            tv_cnt = len(tv) if isinstance(tv, (list, dict)) else 1
            add_feat('texture_variants', count=tv_cnt, tone='info')
        if status == 'done' and (opts.get('autoLod') is not False or len(lod_levels) > 1):
            preset = str(opts.get('autoLodPreset') or 'quality')
            detail = f'{preset} (LOD{"-".join(str(x) for x in lod_levels)})' if len(lod_levels) > 1 else preset
            add_feat('auto_lod', count=len(lod_levels) if len(lod_levels) > 1 else None, detail=detail, tone='success')
        if status == 'done' and opts.get('optimizeTextures') is not False:
            texopt = report.get('texture_optimization') if isinstance(report.get('texture_optimization'), dict) else {}
            tier = str(texopt.get('tier') or opts.get('textureTier') or 'smart').upper()
            policy = str(texopt.get('mipPolicy') or opts.get('textureMipPolicy') or '').lower()
            detail = f'{tier} · mips {policy}' if policy in ('keep', 'full') else tier
            if tier != 'ORIGINAL':
                validation = texopt.get('validation')
                rejected = (texopt.get('audit') or {}).get('rejectedGroups') or []
                if rejected or validation == 'NOT_APPLIED':
                    tone = 'warning'
                else:
                    tone = 'info' if validation == 'NO_CHANGES_NEEDED' else 'success'
                for group in rejected[:max(0, _MAX_DIAGNOSTICS - len(diagnostics))]:
                    diagnostics.append({
                        'source': group['groupId'], 'severity': 'warning', 'category': 'post_export',
                        'title': f"Kept original textures: {group['label']}", 'detail': group['reason'],
                    })
                add_feat('texture_opt', detail=detail, tone=tone)
        if health.get('physics') or (status == 'done' and opts.get('physics') == 'inherit'):
            add_feat('physics_inherit', tone='success')
        if deduped_resources > 0 or pruned_switches > 0:
            add_feat('resource_dedupe', count=deduped_resources + pruned_switches, tone='info')
        if repaired_tris > 0:
            add_feat('mesh_repair', count=repaired_tris, tone='warning')
        if transcoded_dds > 0:
            add_feat('dds_transcode', count=transcoded_dds, tone='info')

    from studio.i18n import tr

    failures = [row for row in report.get('reconstruction_failures') or [] if isinstance(row, dict)]
    layouts = actionable_gaps.get('buffer_layouts') or []
    handled = [str(row['component']) for row in layouts if row.get('state') == 'handled']
    candidates = {row['component'] for row in layouts if row.get('state') == 'candidate'}
    if handled:
        diagnostics.insert(0, {
            'severity': 'info', 'category': 'component', 'source': 'IB / VB',
            'title': tr('conversion.layout_handled', count=len(handled)),
            'detail': 'Component: ' + ', '.join(handled),
        })
    for cid in sorted(candidates - {r.get('component') for r in failures}):
        diagnostics.insert(0, {
            'severity': 'warning', 'category': 'component', 'source': f'Component{cid}',
            'title': tr('conversion.layout_candidate'), 'detail': '',
        })
    failure_severity = 'error' if status == 'error' else 'warning'
    for row in reversed(failures[:_MAX_DIAGNOSTICS]):
        cid = row.get('component')
        diagnostics.insert(0, {
            'severity': failure_severity, 'category': 'component', 'source': f'Component{cid}',
            'title': tr('conversion.draw_failed', count=len(row.get('draws') or [])),
            'detail': str(row.get('reason', '')) + (' · ' + tr('conversion.layout_candidate') if cid in candidates else ''),
        })
    diagnostics = diagnostics[:_MAX_DIAGNOSTICS]
    warning_count = sum(1 for d in diagnostics if d.get('severity') == 'warning')
    error_count = sum(1 for d in diagnostics if d.get('severity') == 'error')
    error_summary, error_lines = _extract_error_lines(error, log_tail) if status == 'error' else ('', [])

    if failures and status == 'error':
        error_lines = [f"{d['source']}: {d['detail']}" for d in diagnostics if d['severity'] == 'error'][:6]
        error_summary = tr('conversion.reconstruction_failed',
                           count=len({row.get('component') for row in failures}),
                           draws=sum(len(row.get('draws') or []) for row in failures))

    export_sec = _safe_float(export_info.get('exportSeconds'))
    dur_sec = _safe_float(duration_sec) if duration_sec is not None else export_sec

    return {
        'status': status,
        'targetEcosystem': eco,
        'durationSec': dur_sec,
        'exportSeconds': export_sec,
        'reportPath': str(report_path) if report_path else None,
        'outputDir': display_out,
        'installedDir': installed_dir,
        'scriptVersion': script_version,
        'lodLevels': lod_levels,
        'counts': {
            'meshes': meshes,
            'materials': materials,
            'textures': textures,
            'effects': effects,
            'bindings': len(bindings),
            'totalVertices': total_verts,
            'totalTriangles': total_tris,
            'switches': switches_count,
            'switchesUnmapped': len(switches_unmapped),
            'shapeControls': shape_controls,
            'drivenShapes': len(driven_shapes),
            'pixelCutouts': pixel_cutouts,
            'geometryCutouts': geometry_cutouts,
            'nativeIbOverrides': len(native_ib_overrides),
            'boneDragInteracts': len(bone_drag_interacts),
            'materialSliderParams': len(material_slider_params),
            'materialSliderRules': len(material_slider_rules),
            'repairedTriangles': repaired_tris,
            'transcodedDds': transcoded_dds,
            'prunedSwitches': pruned_switches,
            'dedupedResources': deduped_resources,
            'dedupedBytes': deduped_bytes,
            'skippedUnmodified': len(skipped_targets),
            'hiddenTargets': len(hidden_targets),
            'unmappedComponents': len(unmapped_components),
            'postExportFailures': len(post_export_failures),
            'shaderVariantsCollapsed': shader_collapsed,
            'shaderVariantsDropped': shader_dropped,
        },
        'features': features,
        'adapters': adapters,
        'diagnostics': diagnostics,
        'warningCount': warning_count,
        'errorCount': error_count,
        'skippedTargets': skipped_targets,
        'hiddenTargets': hidden_targets,
        'errorSummary': error_summary,
        'errorLines': error_lines,
    }
