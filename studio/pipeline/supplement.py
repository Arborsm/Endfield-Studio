"""Declarative per-mod supplementary parsing schema, applier, and validator.

This module intentionally uses only the Python standard library (plus internal
``studio.pipeline`` modules) so it runs identically inside both the host
Python backend and Blender's embedded Python runtime.

A mod profile (``efmi2eff.json`` or ``config/mod-profiles/<stem>.json``) may
carry a ``supplement`` section (schema v2) that repairs parsing, slot mapping,
material decisions, and export filtering without modifying pipeline source code.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
import copy
import json
from pathlib import Path
import re
from typing import Any

from studio.pipeline.efmi.switch_names import switch_aliases_for

__all__ = [
    'ALLOWED_EFFMAT_PREFIXES',
    'SUPPLEMENT_SCHEMA_VERSION',
    'apply_parse_supplement',
    'apply_slot_map_supplement',
    'build_material_decisions_from_supplement',
    'extract_export_policy',
    'extract_supplement',
    'has_supplement',
    'match_draws',
    'summarize_supplement_items',
    'validate_supplement',
]

SUPPLEMENT_SCHEMA_VERSION = 2

#: Allowed EFF Format-3 EFFMAT edit key prefixes (see AGENTS.md runtime rules).
#: Writing any other key aborts the whole prefab dependency group in-game.
ALLOWED_EFFMAT_PREFIXES: tuple[str, ...] = (
    'float.',
    'int.',
    'value4.',
    'color.',
    'texture_scale.',
    'texture_offset.',
    'keyword.',
    'remove.',
    'tag.',
    'texture.',
)
ALLOWED_EFFMAT_EXACT: frozenset[str] = frozenset({'render_queue'})

_ALLOWED_TEX_KINDS: frozenset[str] = frozenset({
    'Diffuse',
    'NormalMap',
    'LightMap',
    'Emissive',
    'Mask',
    'DiscardMap',
    'DissolveMap',
    'HairBrowMask',
    'EmotionMap',
    'DiffRamp',
    'SpecRamp',
    'SDFMask',
    'Highlight',
    'ShadowLut',
    'MRO',
})

_HASH_TOKEN_RE = re.compile(r'(?:^|[^0-9a-f])(?:t=)?([0-9a-f]{8})(?:[^0-9a-f]|$)', re.I)
_VAR_TOKEN_RE = re.compile(r'\$[\\\w]+')


def _norm_var(name: str) -> str:
    cleaned = str(name or '').strip()
    if cleaned and not cleaned.startswith('$'):
        cleaned = '$' + cleaned
    return cleaned


def _var_leaf(name: str) -> str:
    cleaned = _norm_var(name)
    if '\\' not in cleaned:
        return cleaned
    leaf = cleaned.rsplit('\\', 1)[-1].strip()
    return ('$' + leaf) if leaf else cleaned


def _canonicalize_var_name(name: str, parsed: Any) -> str:
    """Resolve namespaced/short variable aliases to the mod's canonical switch name.

    When an INI declares ``$draw_short_hair`` inside ``namespace = Foo\\Bar``
    while cross-section conditions write ``$\\Foo\\Bar\\draw_short_hair``,
    supplement rules referencing either spelling must resolve to the same
    canonical key in ``parsed.key_swaps`` / ``parsed.defaults`` so the author's
    original hotkey and switch domain are preserved.
    """
    var = _norm_var(name)
    if not var or parsed is None:
        return var
    hit = switch_aliases_for(parsed).get(var.casefold())
    if hit:
        return hit

    pools = (
        list((getattr(parsed, 'key_swaps', None) or {}).keys())
        + list((getattr(parsed, 'float_key_swaps', None) or {}).keys()),
        list((getattr(parsed, 'toggle_aliases', None) or {}).keys())
        + list((getattr(parsed, 'defaults', None) or {}).keys())
        + list(getattr(parsed, 'persist_variables', None) or ()),
    )
    vcf = var.casefold()
    for pool in pools:
        for candidate in pool:
            if str(candidate).casefold() == vcf:
                return str(candidate)
    return var


def _canonicalize_condition_vars(expr: str, parsed: Any) -> str:
    """Rewrite namespace-qualified ``$var`` tokens in ``expr`` to canonical names."""
    text = str(expr or '').strip()
    if not text or parsed is None or '$' not in text:
        return text
    return _VAR_TOKEN_RE.sub(
        lambda m: _canonicalize_var_name(m.group(0), parsed),
        text,
    )


def _norm_hash(raw: str) -> str:
    cleaned = str(raw or '').strip().lower()
    if cleaned.startswith('t='):
        cleaned = cleaned[2:]
    return cleaned


def is_allowed_effmat_key(key: str) -> bool:
    """Return True iff ``key`` is a runtime-accepted EFFMAT edit key."""
    k = str(key or '').strip()
    if k in ALLOWED_EFFMAT_EXACT:
        return True
    return any(k.startswith(prefix) for prefix in ALLOWED_EFFMAT_PREFIXES)


def extract_supplement(profile: Mapping[str, Any] | None) -> dict[str, Any]:
    """Return canonical ``{parse, slot_map, material_decisions, export}`` dict."""
    empty = {
        'parse': {},
        'slot_map': {},
        'material_decisions': [],
        'export': {},
    }
    if not isinstance(profile, Mapping):
        return empty

    raw = profile.get('supplement')
    base: Mapping[str, Any] = raw if isinstance(raw, Mapping) else {}

    parse_sec: dict[str, Any] = {}
    if isinstance(profile.get('parse_overrides'), Mapping):
        parse_sec.update(profile['parse_overrides'])
    if isinstance(base.get('parse'), Mapping):
        parse_sec.update(base['parse'])

    slot_sec: dict[str, Any] = {}
    if isinstance(profile.get('slot_map_overrides'), Mapping):
        slot_sec.update(profile['slot_map_overrides'])
    if isinstance(base.get('slot_map'), Mapping):
        slot_sec.update(base['slot_map'])

    mat_list: list[dict[str, Any]] = []
    for src in (profile.get('material_decisions'), base.get('material_decisions')):
        if isinstance(src, list):
            for entry in src:
                if isinstance(entry, Mapping):
                    mat_list.append(dict(entry))

    export_sec: dict[str, Any] = {}
    if isinstance(profile.get('export_overrides'), Mapping):
        export_sec.update(profile['export_overrides'])
    if isinstance(base.get('export'), Mapping):
        export_sec.update(base['export'])

    return {
        'parse': parse_sec,
        'slot_map': slot_sec,
        'material_decisions': mat_list,
        'export': export_sec,
    }


def has_supplement(profile: Mapping[str, Any] | None) -> bool:
    """Return True when ``profile`` contains any non-empty supplement rule."""
    sup = extract_supplement(profile)
    return bool(
        sup['parse']
        or sup['slot_map']
        or sup['material_decisions']
        or sup['export']
    )


def match_draws(
    parsed: Any,
    selector: Mapping[str, Any],
) -> list[tuple[int, int, Any]]:
    """Locate ``(component_id, draw_index, DrawRange)`` matching ``selector``."""
    if not isinstance(selector, Mapping):
        return []
    want_cid = selector.get('component')
    want_idx = selector.get('draw_index')
    want_range = selector.get('range') if isinstance(selector.get('range'), Mapping) else None
    want_first = want_range.get('first') if want_range is not None else selector.get('first')
    want_count = want_range.get('count') if want_range is not None else selector.get('count')
    want_mesh = str(selector.get('mesh_name') or '').strip().casefold()
    want_cond = str(selector.get('condition_contains') or '').strip().casefold()

    hits: list[tuple[int, int, Any]] = []
    components = getattr(parsed, 'components', None) or {}
    for cid, comp in sorted(components.items()):
        if want_cid is not None and int(cid) != int(want_cid):
            continue
        for idx, draw in enumerate(getattr(comp, 'draws', None) or ()):
            if want_idx is not None and idx != int(want_idx):
                continue
            if want_first is not None and int(draw.first) != int(want_first):
                continue
            if want_count is not None and int(draw.count) != int(want_count):
                continue
            if want_mesh and want_mesh not in str(draw.mesh_name or '').casefold():
                continue
            if want_cond:
                joined = ' && '.join(str(c) for c in (draw.conditions or ())).casefold()
                if want_cond not in joined:
                    continue
            hits.append((int(cid), idx, draw))
    return hits


def _ensure_component(parsed: Any, cid: int) -> Any:
    from studio.pipeline.efmi.model import ComponentDef

    comp = parsed.components.get(cid)
    if comp is None:
        comp = ComponentDef(component_id=cid)
        parsed.components[cid] = comp
    return comp


def apply_parse_supplement(parsed: Any, parse_sup: Mapping[str, Any]) -> list[str]:
    """Apply ``supplement.parse`` mutations to ``parsed`` in place.

    Returns human-readable descriptions of every applied mutation.
    """
    if not isinstance(parse_sup, Mapping) or not parse_sup:
        return []

    applied: list[str] = []

    # 1. Ignore noisy/conflicting sections.
    ignore_raw = parse_sup.get('ignore_sections') or []
    if isinstance(ignore_raw, list) and ignore_raw:
        ignore_cf = {str(s).strip().casefold() for s in ignore_raw if str(s).strip()}
        before_sec = len(parsed.sections)
        before_all = len(parsed.all_sections)
        parsed.sections = [s for s in parsed.sections if s.name.casefold() not in ignore_cf]
        parsed.all_sections = [s for s in parsed.all_sections if s.name.casefold() not in ignore_cf]
        removed = (before_sec - len(parsed.sections)) + (before_all - len(parsed.all_sections))
        if removed:
            applied.append(f'ignore_sections: removed {removed} section entries ({sorted(ignore_cf)})')

    # 2. Variable defaults.
    var_defaults = parse_sup.get('variable_defaults')
    if isinstance(var_defaults, Mapping):
        for raw_var, val in var_defaults.items():
            var = _canonicalize_var_name(raw_var, parsed)
            if not var or not isinstance(val, (int, float)):
                continue
            parsed.defaults[var] = val
            applied.append(f'variable_default: {var} = {val}')

    # 3. Switch domains (register or update parsed.key_swaps).
    switch_domains = parse_sup.get('switch_domains')
    if isinstance(switch_domains, Mapping):
        for raw_var, spec in switch_domains.items():
            var = _canonicalize_var_name(raw_var, parsed)
            if not var:
                continue
            if isinstance(spec, list):
                values = [int(v) if isinstance(v, bool) or float(v).is_integer() else float(v) for v in spec]
                default_val = values[0] if values else 0
                key_str = ''
                label = ''
            elif isinstance(spec, Mapping):
                raw_vals = spec.get('values') or []
                values = [
                    int(v) if isinstance(v, bool) or float(v).is_integer() else float(v)
                    for v in raw_vals
                ]
                default_val = spec.get('default', values[0] if values else 0)
                key_str = str(spec.get('key') or '')
                label = str(spec.get('label') or '')
            else:
                continue
            if not values:
                continue
            if all(isinstance(v, int) for v in values):
                existing = parsed.key_swaps.get(var) or {}
                entry = {
                    'section': existing.get('section', ''),
                    'key': key_str or existing.get('key', ''),
                    'type': existing.get('type', 'cycle'),
                    'condition': existing.get('condition', ''),
                    'values': values,
                }
                if label or existing.get('label'):
                    entry['label'] = label or existing.get('label', '')
                parsed.key_swaps[var] = entry
            else:
                parsed.float_key_swaps[var] = tuple(float(v) for v in values)
            if default_val is not None:
                parsed.defaults[var] = default_val
            parsed.dynamic_variables.discard(var)
            applied.append(f'switch_domain: {var} = {values} (default={default_val})')

    # 4. Toggle aliases (inject into parsed.toggle_aliases as ['expr', expr]).
    aliases = parse_sup.get('toggle_aliases')
    if isinstance(aliases, Mapping):
        for raw_var, expr in aliases.items():
            var = _canonicalize_var_name(raw_var, parsed)
            expr_str = _canonicalize_condition_vars(str(expr or '').strip(), parsed)
            if not var or not expr_str:
                continue
            parsed.toggle_aliases[var] = ['expr', expr_str]
            applied.append(f'toggle_alias: {var} := {expr_str}')

    # 5. Explicit runtime guards (mark non-user variables so they never hide draws).
    guards = parse_sup.get('runtime_guards')
    if isinstance(guards, list):
        for raw_var in guards:
            var = _canonicalize_var_name(raw_var, parsed)
            if not var:
                continue
            parsed.dynamic_variables.add(var)
            applied.append(f'runtime_guard: {var}')

    # 6. Component-level patches.
    comp_patches = parse_sup.get('component_patches')
    if isinstance(comp_patches, Mapping):
        for cid_raw, patch in comp_patches.items():
            if not isinstance(patch, Mapping):
                continue
            try:
                cid = int(cid_raw)
            except (TypeError, ValueError):
                continue
            comp = _ensure_component(parsed, cid)
            changes: list[str] = []
            if patch.get('buffer_layout_id'):
                from studio.pipeline.efmi.buffer_layouts import select_layout

                if select_layout(parsed, cid, patch['buffer_layout_id'], apply=True):
                    changes.append(f"buffer_layout_id={patch['buffer_layout_id']}")
            for attr in ('taken_over', 'ib_skip_only', 'cpu_posed', 'texture_only_passthrough'):
                if attr in patch and patch[attr] is not None:
                    setattr(comp, attr, bool(patch[attr]))
                    changes.append(f'{attr}={bool(patch[attr])}')
            for attr in ('match_index_count', 'bone_index_offset', 'merged_skeleton_id'):
                if attr in patch and patch[attr] is not None:
                    setattr(comp, attr, int(patch[attr]))
                    changes.append(f'{attr}={int(patch[attr])}')
            if 'hash' in patch and patch['hash'] is not None:
                comp.hash = str(patch['hash']).strip().lower()
                changes.append(f'hash={comp.hash}')
            if isinstance(patch.get('vanilla_fallback_conditions'), list):
                fb_list = [
                    _canonicalize_condition_vars(str(c).strip(), parsed)
                    for c in patch['vanilla_fallback_conditions']
                    if str(c).strip()
                ]
                comp.vanilla_fallback_conditions = fb_list
                changes.append(f'vanilla_fallback_conditions={fb_list}')
                if fb_list and 'taken_over' not in patch and comp.taken_over:
                    comp.taken_over = False
                    changes.append('taken_over=False(auto)')
            if isinstance(patch.get('texture_refs'), Mapping):
                for kind, res in patch['texture_refs'].items():
                    if str(kind).strip() and str(res).strip():
                        comp.texture_refs[str(kind).strip()] = str(res).strip()
                changes.append(f'texture_refs+={len(patch["texture_refs"])}')
            if changes:
                applied.append(f'component_patch[{cid}]: {", ".join(changes)}')

    # 7. Replay missed CommandList / TextureOverride entry sections using native BranchTracker.
    extra_runs = parse_sup.get('extra_entry_runs')
    if isinstance(extra_runs, list) and extra_runs:
        from studio.pipeline.efmi.command_parser import (
            TextureHelperTracer,
            collect_component_draws,
            replay_external_draws,
        )
        from studio.pipeline.efmi.component_scan import build_section_map
        from studio.pipeline.efmi.expressions import eval_default_expression
        from studio.pipeline.efmi.texture_heuristics import TextureKindInference

        sec_map = build_section_map(parsed.all_sections)
        section_by_cf = {s.name.casefold(): s for s in parsed.all_sections}
        infer = TextureKindInference(parsed.root, parsed.resources)
        mesh_comment_re = re.compile(
            r'^\s*;\s*Drawing\s+(.+?)(?:\s*\((\d+)\s+vertices\))?\s*$', re.IGNORECASE
        )
        alpha_draw_comment_re = re.compile(
            r'^\s*;\s*EFMI\s*TTL:\s*drawindexed\s*=\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)',
            re.IGNORECASE,
        )
        draw_re = re.compile(
            r'^drawindexed\s*=\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)', re.IGNORECASE
        )
        texture_bind_re = re.compile(
            r'^(ps-t\d+|Resource\\[^\s=]+)\s*=\s*(?:(?:ref|res|reference)\s+)?(\S+)',
            re.IGNORECASE,
        )
        ps_tex_bind_re = re.compile(
            r'^(ps-t\d+)\s*=\s*(?:(?:ref|res|reference)\s+)?(\S+)',
            re.IGNORECASE,
        )
        ttl_value_re = re.compile(
            r'^\$\\EFMITTL\\(first|count)\s*=\s*(\d+)\s*$', re.IGNORECASE
        )
        ttl_run_re = re.compile(
            r'^run\s*=\s*CommandList\\EFMITTL\\Draw\s*$', re.IGNORECASE
        )
        all_known_switches = {
            **parsed.key_swaps,
            **{k: {'values': list(v)} for k, v in parsed.float_key_swaps.items()},
        }
        helper_tracer = TextureHelperTracer(
            sec_map,
            draw_re,
            ttl_run_re,
            texture_bind_re,
            parsed.resources,
            parsed.defaults,
            infer.infer_texture_kind,
            key_swaps=all_known_switches,
            dynamic_variables=parsed.dynamic_variables,
        )

        def _resolve_ttl_alpha(expr: str) -> float | None:
            val = eval_default_expression(expr, parsed.defaults)
            return float(val) if isinstance(val, (int, float)) else None

        for item in extra_runs:
            if not isinstance(item, Mapping):
                continue
            try:
                cid = int(item['component'])
            except (KeyError, TypeError, ValueError):
                continue
            sec_name = str(item.get('section') or '').strip()
            sec = section_by_cf.get(sec_name.casefold())
            if sec is None:
                continue
            pre_conds = [
                _canonicalize_condition_vars(str(c).strip(), parsed)
                for c in (item.get('pre_conditions') or ())
                if str(c).strip()
            ]
            comp = _ensure_component(parsed, cid)
            before_count = len(comp.draws)
            existing_sigs = {
                (d.first, d.count, tuple(d.conditions), tuple(sorted(d.resources.items())))
                for d in comp.draws
            }
            temp_comp = copy.copy(comp)
            temp_comp.draws = []
            temp_components = {cid: temp_comp}
            ext_invocations = collect_component_draws(
                [sec],
                {sec.name: [cid]},
                temp_components,
                mesh_comment_re,
                alpha_draw_comment_re,
                draw_re,
                texture_bind_re,
                ps_tex_bind_re,
                parsed.resources,
                parsed.defaults,
                infer.infer_texture_kind,
                _resolve_ttl_alpha,
                ttl_value_re,
                ttl_run_re,
                helper_tracer._trace_texture_helper,
                {},
                {},
                {},
                key_swaps=all_known_switches,
                section_map=sec_map,
                dynamic_variables=parsed.dynamic_variables,
            )
            if ext_invocations:
                replay_external_draws(
                    ext_invocations,
                    sec_map,
                    draw_re,
                    ttl_run_re,
                    ttl_value_re,
                    mesh_comment_re,
                    texture_bind_re,
                    ps_tex_bind_re,
                    parsed.resources,
                    temp_components,
                    infer.infer_texture_kind,
                    _resolve_ttl_alpha,
                    {},
                    defaults=parsed.defaults,
                    key_swaps=all_known_switches,
                    dynamic_variables=parsed.dynamic_variables,
                    trace_texture_helper=helper_tracer._trace_texture_helper,
                )
            added = 0
            for draw in temp_comp.draws:
                draw.component_id = cid
                if pre_conds:
                    draw.conditions = list(pre_conds) + list(draw.conditions)
                sig = (
                    draw.first,
                    draw.count,
                    tuple(draw.conditions),
                    tuple(sorted(draw.resources.items())),
                )
                if sig not in existing_sigs:
                    comp.draws.append(draw)
                    existing_sigs.add(sig)
                    added += 1
            if added or len(comp.draws) != before_count:
                applied.append(
                    f'extra_entry_run: component {cid} <- [{sec.name}] (+{added} draws)'
                )

    # 8. Patch existing draws (conditions, resources, textures, drop).
    patch_draws = parse_sup.get('patch_draws')
    if isinstance(patch_draws, list):
        drops_by_cid: dict[int, set[int]] = {}
        for item in patch_draws:
            if not isinstance(item, Mapping):
                continue
            selector = item.get('match') if isinstance(item.get('match'), Mapping) else item
            hits = match_draws(parsed, selector)
            if not hits:
                continue
            if item.get('drop'):
                for cid, idx, _draw in hits:
                    drops_by_cid.setdefault(cid, set()).add(idx)
                applied.append(f'patch_draw: dropped {len(hits)} draw(s) matching {dict(selector)}')
                continue
            for cid, idx, draw in hits:
                ops: list[str] = []
                if isinstance(item.get('set_conditions'), list):
                    draw.conditions = [
                        _canonicalize_condition_vars(str(c).strip(), parsed)
                        for c in item['set_conditions']
                        if str(c).strip()
                    ]
                    ops.append('set_conditions')
                if isinstance(item.get('remove_conditions'), list):
                    rem = set()
                    for raw_rc in item['remove_conditions']:
                        rc = str(raw_rc).strip()
                        if rc:
                            rem.add(rc.casefold())
                            rem.add(_canonicalize_condition_vars(rc, parsed).casefold())
                    draw.conditions = [
                        c for c in draw.conditions
                        if str(c).strip().casefold() not in rem
                        and not any(r in str(c).strip().casefold() for r in rem)
                    ]
                    ops.append('remove_conditions')
                if isinstance(item.get('add_conditions'), list):
                    for cond in item['add_conditions']:
                        c_str = _canonicalize_condition_vars(str(cond).strip(), parsed)
                        if c_str and c_str not in draw.conditions:
                            draw.conditions.append(c_str)
                    ops.append('add_conditions')
                if isinstance(item.get('set_resources'), Mapping):
                    for slot, res_name in item['set_resources'].items():
                        draw.resources[str(slot).strip().lower()] = str(res_name).strip()
                    ops.append('set_resources')
                if isinstance(item.get('set_textures'), Mapping):
                    for kind, res_name in item['set_textures'].items():
                        draw.texture_refs[str(kind).strip()] = str(res_name).strip()
                    ops.append('set_textures')
                if isinstance(item.get('set_color_bindings'), Mapping):
                    from studio.pipeline.efmi.model import ConditionExpr

                    for cond_key, tex_map in item['set_color_bindings'].items():
                        if isinstance(tex_map, Mapping):
                            canon_ck = _canonicalize_condition_vars(str(cond_key), parsed)
                            draw.color_bindings[ConditionExpr(canon_ck)] = {
                                str(k): str(v) for k, v in tex_map.items()
                            }
                    ops.append('set_color_bindings')
                if 'ttl' in item:
                    draw.ttl = bool(item['ttl'])
                    ops.append(f'ttl={draw.ttl}')
                if 'ttl_alpha' in item and item['ttl_alpha'] is not None:
                    draw.ttl_alpha = float(item['ttl_alpha'])
                    ops.append(f'ttl_alpha={draw.ttl_alpha}')
                if 'ttl_mask_channel' in item and item['ttl_mask_channel'] is not None:
                    draw.ttl_mask_channel = int(item['ttl_mask_channel'])
                    ops.append(f'ttl_mask_channel={draw.ttl_mask_channel}')
                if ops:
                    applied.append(f'patch_draw[c{cid}#{idx}]: {", ".join(ops)}')

        for cid, drop_indices in drops_by_cid.items():
            comp = parsed.components.get(cid)
            if comp is not None:
                comp.draws = [d for i, d in enumerate(comp.draws) if i not in drop_indices]

    # 9. Insert explicit / cloned draws.
    insert_draws = parse_sup.get('insert_draws')
    if isinstance(insert_draws, list):
        from studio.pipeline.efmi.model import DrawRange

        for item in insert_draws:
            if not isinstance(item, Mapping):
                continue
            try:
                cid = int(item['component'])
            except (KeyError, TypeError, ValueError):
                continue
            comp = _ensure_component(parsed, cid)
            template = None
            clone_sel = item.get('clone_from')
            if isinstance(clone_sel, Mapping):
                clone_hits = match_draws(parsed, clone_sel)
                if clone_hits:
                    template = clone_hits[0][2]

            if template is not None:
                first = int(item.get('first', template.first))
                count = int(item.get('count', template.count))
                mesh_name = str(item.get('mesh_name') or f'{template.mesh_name}_sup')
                conditions = (
                    [
                        _canonicalize_condition_vars(str(c).strip(), parsed)
                        for c in item['conditions']
                        if str(c).strip()
                    ]
                    if isinstance(item.get('conditions'), list)
                    else list(template.conditions)
                )
                resources = dict(template.resources)
                texture_refs = dict(template.texture_refs)
                ttl = bool(item.get('ttl', template.ttl))
                ttl_alpha = item.get('ttl_alpha', template.ttl_alpha)
                ttl_mask_channel = item.get('ttl_mask_channel', template.ttl_mask_channel)
            else:
                if 'first' not in item or 'count' not in item:
                    continue
                first = int(item['first'])
                count = int(item['count'])
                mesh_name = str(item.get('mesh_name') or f'Component{cid}_Supplement_{len(comp.draws)}')
                conditions = [
                    _canonicalize_condition_vars(str(c).strip(), parsed)
                    for c in (item.get('conditions') or ())
                    if str(c).strip()
                ]
                resources = dict(comp.resources)
                texture_refs = dict(comp.texture_refs)
                ttl = bool(item.get('ttl', False))
                ttl_alpha = item.get('ttl_alpha')
                ttl_mask_channel = item.get('ttl_mask_channel')

            if isinstance(item.get('resources'), Mapping):
                for slot, res_name in item['resources'].items():
                    resources[str(slot).strip().lower()] = str(res_name).strip()
            if isinstance(item.get('texture_refs'), Mapping):
                for kind, res_name in item['texture_refs'].items():
                    texture_refs[str(kind).strip()] = str(res_name).strip()

            new_draw = DrawRange(
                component_id=cid,
                count=count,
                first=first,
                conditions=conditions,
                mesh_name=mesh_name,
                commented_vertex_count=None,
                ttl=ttl,
                ttl_alpha=float(ttl_alpha) if ttl_alpha is not None else None,
                ttl_mask_channel=int(ttl_mask_channel) if ttl_mask_channel is not None else None,
                resources=resources,
                texture_refs=texture_refs,
            )
            comp.draws.append(new_draw)
            applied.append(
                f'insert_draw[c{cid}]: {mesh_name} (first={first}, count={count}, conds={conditions})'
            )

    # Legacy shorthand: extra_draw_textures
    extra_tex = parse_sup.get('extra_draw_textures')
    if isinstance(extra_tex, list):
        for item in extra_tex:
            if not isinstance(item, Mapping):
                continue
            hits = match_draws(parsed, item)
            kind = str(item.get('kind') or '').strip()
            res = str(item.get('resource') or '').strip()
            if not hits or not kind or not res:
                continue
            for cid, idx, draw in hits:
                draw.texture_refs[kind] = res
                applied.append(f'extra_draw_texture[c{cid}#{idx}]: {kind} = {res}')

    return applied


def _find_official_mesh(
    meshes: list[dict[str, Any]],
    target_name: str,
) -> dict[str, Any] | None:
    needle = str(target_name or '').strip().casefold()
    if not needle:
        return None
    # Strip extension if caller passed filename.
    needle_stem = Path(needle).stem.casefold()
    exact: list[dict[str, Any]] = []
    for mesh in meshes:
        m_name = str(mesh.get('name') or '').casefold()
        m_file = str(mesh.get('file') or '').casefold()
        m_stem = Path(m_file).stem.casefold()
        if needle in (m_name, m_file, m_stem) or needle_stem in (m_name, m_stem):
            exact.append(mesh)
    if exact:
        exact.sort(key=lambda m: int(m.get('lod', 0)))
        return exact[0]
    partial = [
        m for m in meshes
        if needle_stem in str(m.get('name') or '').casefold()
        or needle_stem in Path(str(m.get('file') or '')).stem.casefold()
    ]
    if partial:
        partial.sort(key=lambda m: int(m.get('lod', 0)))
        return partial[0]
    return None


def _official_texture_section_map(pkg_dir: Path | None) -> dict[str, str]:
    """Return ``{lower_stem_or_section: canonical_section_name}`` from official ``mod.ini``."""
    if pkg_dir is None:
        return {}
    ini_path = Path(pkg_dir) / 'mod.ini'
    if not ini_path.is_file():
        return {}
    mapping: dict[str, str] = {}
    cur_sec = ''
    try:
        lines = ini_path.read_text(encoding='utf-8-sig', errors='replace').splitlines()
    except OSError:
        return {}
    for raw in lines:
        line = raw.strip()
        if line.startswith('[') and line.endswith(']'):
            cur_sec = line[1:-1].strip()
            if cur_sec.lower().startswith('texture'):
                mapping[cur_sec.casefold()] = cur_sec
                stripped = re.sub(r'^Texture', '', cur_sec, flags=re.I)
                stripped = re.sub(r'_\d+$', '', stripped)
                if stripped:
                    mapping.setdefault(stripped.casefold(), cur_sec)
            continue
        if cur_sec.lower().startswith('texture') and '=' in line:
            k, _, v = line.partition('=')
            if k.strip().lower() == 'path':
                stem = Path(v.strip()).stem
                if stem:
                    mapping.setdefault(stem.casefold(), cur_sec)
                    mapping.setdefault(Path(v.strip()).name.casefold(), cur_sec)
    return mapping


def _find_mod_texture_for_hash(
    parsed: Any,
    src_hash: str,
    explicit_resource: str | None = None,
) -> tuple[str | None, str | None]:
    """Return ``(resource_name, normalized_filename)`` for a mod texture hash."""
    if explicit_resource:
        res = parsed.resources.get(explicit_resource)
        if res and res.normalized_filename:
            return res.name, res.normalized_filename
        # Case-insensitive fallback
        low = explicit_resource.casefold()
        for rname, rdef in parsed.resources.items():
            if rname.casefold() == low and rdef.normalized_filename:
                return rname, rdef.normalized_filename

    want = _norm_hash(src_hash)
    if not want:
        return None, None
    # 1. Check TextureOverride* section with matching hash.
    for sec in getattr(parsed, 'all_sections', ()) or ():
        if not sec.name.lower().startswith('textureoverride'):
            continue
        sec_hash = str(sec.kv.get('hash') or '').strip().lower()
        if sec_hash != want:
            continue
        for raw in sec.lines:
            code_line = raw.partition(';')[0].strip()
            m = re.match(r'^this\s*=\s*(?:(?:ref|res|reference)\s+)?(\S+)', code_line, re.I)
            if m:
                rname = m.group(1)
                res = parsed.resources.get(rname)
                if res and res.normalized_filename:
                    return res.name, res.normalized_filename
    # 2. Check resource name or filename containing t=<hash> or <hash>.
    for rname, rdef in parsed.resources.items():
        fname = rdef.normalized_filename or ''
        if not fname.lower().endswith(('.dds', '.png', '.jpg', '.jpeg', '.tga')):
            continue
        if want in fname.lower() or want in rname.lower():
            return rname, fname
    return None, None


def apply_slot_map_supplement(
    slot_map: dict[str, Any],
    meshes: list[dict[str, Any]],
    parsed: Any,
    slot_map_sup: Mapping[str, Any],
    *,
    pkg_dir: Path | None = None,
) -> list[str]:
    """Apply ``supplement.slot_map`` component & texture-hash mappings to ``slot_map``."""
    if not isinstance(slot_map_sup, Mapping) or not slot_map_sup:
        return []

    from studio.pipeline.efmi.switch_states import condition_variables, pass_through_visible
    from studio.pipeline.shared.bone_slots import parse_merged_skeleton_ranges

    applied: list[str] = []
    ranges = parse_merged_skeleton_ranges(parsed) if parsed is not None else {}
    switch_vars = (
        set(getattr(parsed, 'key_swaps', {}) or {})
        | set(getattr(parsed, 'float_key_swaps', {}) or {})
        if parsed is not None
        else set()
    )

    # Track currently occupied global bone slots across components + donor_only.
    occupied_slots: dict[str, int] = {}
    for bucket_key in ('components', 'donor_only_components'):
        for cid_str, centry in (slot_map.get(bucket_key) or {}).items():
            for gs in (centry.get('slots') or {}):
                occupied_slots[str(gs)] = int(cid_str)

    # 1. Explicit component -> official mesh mappings.
    comp_targets = slot_map_sup.get('component_targets')
    if isinstance(comp_targets, Mapping):
        for cid_raw, spec in comp_targets.items():
            try:
                cid = int(cid_raw)
            except (TypeError, ValueError):
                continue
            if isinstance(spec, str):
                target_name = spec
                submesh_idx = 0
                mat_slot_override = None
                bone_fallback = True
                extra_bone_meshes: list[str] = []
                hide_extra_meshes: list[str] = []
            elif isinstance(spec, Mapping):
                target_name = str(spec.get('official_mesh') or '').strip()
                submesh_idx = int(spec.get('submesh', 0)) if spec.get('submesh') is not None else 0
                mat_slot_override = spec.get('material_slot')
                bone_fallback = bool(spec.get('bone_palette_fallback', True))
                extra_bone_meshes = [
                    str(m).strip()
                    for m in (spec.get('extra_bone_meshes') or ())
                    if str(m).strip()
                ]
                hide_extra_meshes = [
                    str(m).strip()
                    for m in (spec.get('hide_official_meshes') or ())
                    if str(m).strip()
                ]
            else:
                continue
            mesh = _find_official_mesh(meshes, target_name)
            if mesh is None:
                continue

            cid_str = str(cid)
            existing_entry = (slot_map.get('components') or {}).get(cid_str)
            if (
                isinstance(existing_entry, Mapping)
                and existing_entry.get('split_companion_meshes')
                and not extra_bone_meshes
                and not hide_extra_meshes
                and str(existing_entry.get('official_name') or '').casefold() == str(mesh.get('name') or '').casefold()
                and submesh_idx == 0
                and mat_slot_override is None
            ):
                applied.append(
                    f'component_target: component {cid} -> {mesh["name"]} (kept auto split-mesh solution with {len(existing_entry.get("slots") or {})} slots)'
                )
                continue
            comp = parsed.components.get(cid) if parsed is not None else None
            # Free any previous slots owned by this cid.
            for gs in [k for k, owner in occupied_slots.items() if owner == cid]:
                del occupied_slots[gs]
            (slot_map.get('donor_only_components') or {}).pop(cid_str, None)

            # Build bone palette: primary official mesh + optional split-mesh companions.
            merged_bone_sources = extra_bone_meshes or hide_extra_meshes
            companion_objs: list[dict[str, Any]] = []
            for m_tok in merged_bone_sources:
                c_mesh = _find_official_mesh(meshes, m_tok)
                if c_mesh is not None and c_mesh is not mesh and c_mesh not in companion_objs:
                    companion_objs.append(c_mesh)

            paths: list[str] = []
            seen_bone_paths: set[str] = set()
            for b_mesh in (mesh, *companion_objs):
                for bp in (b_mesh.get('bone_paths') or b_mesh.get('bone_index_paths') or ()):
                    if bp not in seen_bone_paths:
                        seen_bone_paths.add(bp)
                        paths.append(bp)
            if cid in ranges:
                off, rcount = ranges[cid]
                count = int(rcount) if rcount is not None else len(paths)
            elif comp is not None and not getattr(parsed, 'has_merged_skeleton', False):
                off = int(getattr(comp, 'bone_index_offset', 0) or 0)
                count = len(paths)
            else:
                # Allocate non-overlapping merged range cleanly.
                max_used = max((int(k) for k in occupied_slots), default=-1)
                off = ((max_used + 1 + 4095) // 4096) * 4096 if max_used >= 0 else 0
                count = len(paths)

            mod_root_str = str(slot_map.get('mod_root') or '').strip()
            mod_root_path = Path(mod_root_str) if mod_root_str else None
            if mod_root_path is not None and not mod_root_path.is_dir():
                mod_root_path = None

            draw_targets: dict[str, str] = {}
            draw_targets_by_range: dict[str, str] = {}
            slots: dict[str, dict[str, Any]] = {}
            if companion_objs:
                from studio.pipeline.blender.split_mesh_solver import (
                    assign_draws_to_split_targets,
                    solve_split_bone_palette,
                )

                split_pair = [mesh, *companion_objs]
                resolved_slots = solve_split_bone_palette(
                    mod_root_path,
                    parsed,
                    comp,
                    split_pair,
                    pkg_dir=pkg_dir,
                    all_meshes=meshes,
                    expected_slot_count=count,
                )
                draw_targets = assign_draws_to_split_targets(
                    mod_root_path,
                    parsed,
                    comp,
                    split_pair,
                    pkg_dir=pkg_dir,
                )
                if comp is not None:
                    for idx_str, target_stem in draw_targets.items():
                        idx_i = int(idx_str)
                        if 0 <= idx_i < len(comp.draws):
                            d_obj = comp.draws[idx_i]
                            rkey = f'{int(d_obj.first)}:{int(d_obj.count)}'
                            draw_targets_by_range.setdefault(rkey, target_stem)
                for sinfo in resolved_slots:
                    gs = str(off + int(sinfo['local_index']))
                    if gs in occupied_slots and occupied_slots[gs] != cid:
                        continue
                    occupied_slots[gs] = cid
                    slots[gs] = dict(sinfo)
                palette_len = len(resolved_slots)
            else:
                palette = paths[:count] if bone_fallback else paths
                for local, path in enumerate(palette):
                    gs = str(off + local)
                    if gs in occupied_slots and occupied_slots[gs] != cid:
                        continue
                    occupied_slots[gs] = cid
                    slots[gs] = {
                        'local_index': local,
                        'path': path,
                        'leaf': path.rsplit('/', 1)[-1] or 'root',
                    }
                palette_len = len(palette)

            submeshes = mesh.get('submeshes') or []
            matched_sub = (
                submeshes[submesh_idx]
                if 0 <= submesh_idx < len(submeshes)
                else (submeshes[0] if submeshes else None)
            )
            material_slot = (
                int(mat_slot_override)
                if mat_slot_override is not None
                else submesh_idx
            )

            textures: dict[str, dict[str, str]] = {}
            pass_stacks: list[list[str]] = []
            color_bindings: dict[str, dict[str, str]] = {}
            used_vars: set[str] = set()
            if comp is not None:
                for kind, res_name in comp.texture_refs.items():
                    res = parsed.resources.get(res_name)
                    if res and res.normalized_filename:
                        textures[kind] = {
                            'resource': res_name,
                            'path': res.normalized_filename,
                        }
                pass_stacks = [list(s) for s in getattr(comp, 'pass_through_conditions', ())]
                color_bindings = {
                    str(c): dict(arm)
                    for c, arm in (getattr(comp, 'color_bindings', None) or {}).items()
                }
                for draw in comp.draws:
                    used_vars |= condition_variables(draw.conditions)
                for stack in pass_stacks:
                    used_vars |= condition_variables(stack)
                for cond in color_bindings:
                    used_vars |= condition_variables([cond])

            comp_entry: dict[str, Any] = {
                'offset': off,
                'count': palette_len if palette_len else count,
                'mesh': mesh['file'],
                'matched_lod': int(mesh.get('lod', 0)),
                'official_name': mesh['name'],
                'official_vertex_count': int(mesh.get('vertex_count', 0)),
                'official_index_count': int(mesh.get('index_count', 0)),
                'official_submeshes': submeshes,
                'matched_submesh': matched_sub,
                'material_slot': material_slot,
                'textures': textures,
                'is_static': len(paths) == 0,
                'ib_skip_only': bool(getattr(comp, 'ib_skip_only', False)) if comp else False,
                'taken_over': bool(getattr(comp, 'taken_over', False)) if comp else False,
                'cpu_posed': bool(getattr(comp, 'cpu_posed', False)) if comp else False,
                'local_bone_indices': bool(
                    comp is not None
                    and getattr(parsed, 'has_merged_skeleton', False)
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
                'texture_only_passthrough': bool(comp.texture_only_passthrough) if comp else False,
                'vanilla_fallback_conditions': (
                    list(getattr(comp, 'vanilla_fallback_conditions', ()) or []) if comp else []
                ),
                'source_hash': str(getattr(comp, 'hash', '') or '').lower() if comp else '',
                'source_match_index_count': comp.match_index_count if comp else None,
                'official_index_hash': mesh.get('index_hash'),
                'source_draw_count': len(getattr(comp, 'draws', ()) or ()) if comp else 0,
                'palette_count': len(paths),
                'palette_matches_count': len(paths) == (palette_len if palette_len else count),
                'slots': slots,
                'supplement_mapped': True,
            }
            if companion_objs:
                comp_entry['split_companion_meshes'] = [m['name'] for m in companion_objs]
                comp_entry['split_companion_files'] = [m['file'] for m in companion_objs]
                comp_entry['split_companion_submeshes'] = {
                    Path(m['file']).stem: len(m.get('submeshes') or [])
                    for m in companion_objs
                }
            if draw_targets:
                comp_entry['draw_official_targets'] = draw_targets
            if draw_targets_by_range:
                comp_entry['draw_official_targets_by_range'] = draw_targets_by_range
            slot_map.setdefault('components', {})[cid_str] = comp_entry
            # Remove stale unmapped warning for this component.
            prefix = f'component {cid}: no '
            slot_map['warnings'] = [
                w for w in (slot_map.get('warnings') or [])
                if not str(w).startswith(prefix)
            ]
            applied.append(
                f'component_target: component {cid} -> {mesh["name"]} (submesh={submesh_idx}, slots={len(slots)})'
            )

    # 2. Texture hash aliases (drifted official texture hashes -> official section or component kind).
    tex_aliases = slot_map_sup.get('texture_hash_aliases')
    if isinstance(tex_aliases, Mapping) and parsed is not None:
        official_tex_map = _official_texture_section_map(pkg_dir)
        tex_sections = slot_map.setdefault('texture_sections', {})
        for raw_hash, spec in tex_aliases.items():
            src_hash = _norm_hash(raw_hash)
            if isinstance(spec, str):
                official_tex = spec.strip()
                target_cid = None
                target_kind = None
                explicit_res = None
            elif isinstance(spec, Mapping):
                official_tex = str(spec.get('official_texture') or '').strip()
                target_cid = spec.get('component')
                target_kind = str(spec.get('kind') or '').strip() or None
                explicit_res = str(spec.get('resource') or '').strip() or None
            else:
                continue

            res_name, mod_rel_path = _find_mod_texture_for_hash(parsed, src_hash, explicit_res)
            if not mod_rel_path:
                continue
            if official_tex:
                canonical_sec = (
                    official_tex_map.get(official_tex.casefold())
                    or official_tex_map.get(Path(official_tex).stem.casefold())
                    or official_tex
                )
                tex_sections[canonical_sec] = mod_rel_path
                applied.append(
                    f'texture_hash_alias: {src_hash} -> {canonical_sec} ({mod_rel_path})'
                )
            if target_cid is not None and target_kind:
                cid_str = str(int(target_cid))
                centry = (slot_map.get('components') or {}).get(cid_str)
                if centry is not None:
                    centry.setdefault('textures', {})[target_kind] = {
                        'resource': res_name or '',
                        'path': mod_rel_path,
                    }
                    applied.append(
                        f'texture_hash_alias: {src_hash} -> component {cid_str}.{target_kind} ({mod_rel_path})'
                    )

    # Recompute total_slots cleanly.
    all_entries = list((slot_map.get('components') or {}).values()) + list(
        (slot_map.get('donor_only_components') or {}).values()
    )
    slot_map['total_slots'] = max(
        (int(slot) + 1 for entry in all_entries for slot in (entry.get('slots') or {})),
        default=int(slot_map.get('total_slots', 0) or 0),
    )
    return applied


def _lightmap_recipe(parsed: Any, item: Mapping[str, Any]):
    from studio.pipeline.efmi.material_decisions import BakeRecipe

    repair = item.get('lightmap_channel')
    if repair is None:
        return None
    if (not isinstance(repair, Mapping) or set(repair) != {'mesh_name', 'resource', 'channel', 'value'}
            or repair['channel'] not in ('R', 'G', 'B', 'A')
            or type(repair['value']) is not int or not 0 <= repair['value'] <= 255):
        raise ValueError('lightmap_channel requires one RGBA channel and an integer value in [0, 255]')
    cid, idx = item.get('component'), item.get('source_index')
    comp = parsed.components.get(cid) if parsed is not None and type(cid) is int else None
    if comp is None or type(idx) is not int or not 0 <= idx < len(comp.draws):
        raise ValueError('lightmap_channel requires a valid component and source_index')
    draw = comp.draws[idx]
    name = draw.texture_refs.get('LightMap')
    if (not name or name not in parsed.resources or not draw.mesh_name
            or repair['mesh_name'] != draw.mesh_name or repair['resource'] != name
            or (item.get('textures') or {}).get('LightMap', name) != name):
        raise ValueError('lightmap_channel must match the draw mesh_name and LightMap resource')
    if any('LightMap' in arm for arm in draw.color_bindings.values()):
        raise ValueError('lightmap_channel does not support switching LightMaps')
    return BakeRecipe('_MetallicGlossMap', 'lightmap_channel', (name,),
                      {'channel': repair['channel'], 'value': repair['value']})


def build_material_decisions_from_supplement(
    parsed: Any,
    supplement: Mapping[str, Any],
) -> list[Any]:
    """Convert ``supplement['material_decisions']`` (and component texture aliases) to MaterialDecisions."""
    from studio.pipeline.efmi.material_decisions import (
        EmissionDecision,
        MaterialDecision,
        OpacityDecision,
        TransparencyDecision,
    )

    decisions: list[MaterialDecision] = []
    raw_list = supplement.get('material_decisions') or []
    for item in raw_list:
        if not isinstance(item, Mapping):
            continue
        mor = _lightmap_recipe(parsed, item)
        try:
            cid = int(item['component'])
        except (KeyError, TypeError, ValueError):
            continue

        # Allow targeting one draw (source_index / draw_index) or all draws of a component.
        raw_idx = item.get('source_index', item.get('draw_index'))
        if raw_idx is None:
            comp = parsed.components.get(cid) if parsed is not None else None
            indices = list(range(len(comp.draws))) if comp is not None else []
        else:
            indices = [int(raw_idx)]

        textures = {
            str(k).strip(): str(v).strip()
            for k, v in (item.get('textures') or {}).items()
            if str(k).strip() and str(v).strip()
        }
        material_props = {
            str(k).strip(): v
            for k, v in (item.get('material_props') or {}).items()
            if is_allowed_effmat_key(str(k))
        }

        transparency = None
        raw_trans = item.get('transparency')
        if isinstance(raw_trans, Mapping) and raw_trans.get('mode'):
            transparency = TransparencyDecision(
                mode=str(raw_trans['mode']),
                threshold=(
                    float(raw_trans['threshold'])
                    if raw_trans.get('threshold') is not None
                    else None
                ),
                src_blend=(
                    int(raw_trans['src_blend'])
                    if raw_trans.get('src_blend') is not None
                    else None
                ),
                dst_blend=(
                    int(raw_trans['dst_blend'])
                    if raw_trans.get('dst_blend') is not None
                    else None
                ),
                zwrite=(
                    int(raw_trans['zwrite'])
                    if raw_trans.get('zwrite') is not None
                    else None
                ),
                render_queue=(
                    int(raw_trans['render_queue'])
                    if raw_trans.get('render_queue') is not None
                    else None
                ),
                donor_material=str(raw_trans.get('donor_material') or ''),
                mask_resource=str(raw_trans.get('mask_resource') or ''),
                mask_channel=int(raw_trans.get('mask_channel', 3)),
            )

        opacity = None
        raw_op = item.get('opacity')
        if isinstance(raw_op, Mapping) and raw_op.get('kind'):
            opacity = OpacityDecision(
                kind=str(raw_op['kind']),
                alpha=float(raw_op['alpha']) if raw_op.get('alpha') is not None else None,
                mask=str(raw_op.get('mask') or ''),
                variable=str(raw_op.get('variable') or ''),
                mask_channel=int(raw_op.get('mask_channel', 0)),
                mask_invert=bool(raw_op.get('mask_invert', False)),
            )

        emission = None
        raw_em = item.get('emission')
        if isinstance(raw_em, Mapping) and raw_em.get('kind'):
            emission = EmissionDecision(
                kind=str(raw_em['kind']),
                brightness=(
                    float(raw_em['brightness'])
                    if raw_em.get('brightness') is not None
                    else None
                ),
            )

        for idx in indices:
            decisions.append(
                MaterialDecision(
                    component_id=cid,
                    source_index=idx,
                    source='profile_supplement',
                    textures=dict(textures),
                    bake_recipes=(mor,) if mor else (),
                    opacity=opacity,
                    emission=emission,
                    transparency=transparency,
                    material_props=dict(material_props),
                )
            )

    # Also promote component-targeted texture_hash_aliases into draw MaterialDecisions
    # so Blender reconstruction & export bind the recovered texture directly.
    slot_sup = supplement.get('slot_map') or {}
    tex_aliases = slot_sup.get('texture_hash_aliases') if isinstance(slot_sup, Mapping) else None
    if isinstance(tex_aliases, Mapping) and parsed is not None:
        by_cid: dict[int, dict[str, str]] = {}
        for raw_hash, spec in tex_aliases.items():
            if not isinstance(spec, Mapping):
                continue
            if spec.get('component') is None or not spec.get('kind'):
                continue
            cid = int(spec['component'])
            kind = str(spec['kind']).strip()
            res_name, _fname = _find_mod_texture_for_hash(
                parsed, str(raw_hash), spec.get('resource')
            )
            if res_name:
                by_cid.setdefault(cid, {})[kind] = res_name
        for cid, tex_map in by_cid.items():
            comp = parsed.components.get(cid)
            if comp is None:
                continue
            for idx in range(len(comp.draws)):
                decisions.append(
                    MaterialDecision(
                        component_id=cid,
                        source_index=idx,
                        source='profile_supplement',
                        textures=dict(tex_map),
                    )
                )

    return decisions


def extract_export_policy(supplement: Mapping[str, Any]) -> dict[str, Any]:
    """Return normalized export-stage policy overrides."""
    exp = supplement.get('export') if isinstance(supplement, Mapping) else None
    slot_sup = supplement.get('slot_map') if isinstance(supplement, Mapping) else None
    hide_targets: list[str] = []
    if isinstance(exp, Mapping):
        for t in (exp.get('hide_official_targets') or ()):
            s = str(t).strip()
            if s and s not in hide_targets:
                hide_targets.append(s)
    # Also collect hide_official_meshes declared on slot_map.component_targets entries.
    if isinstance(slot_sup, Mapping):
        for spec in (slot_sup.get('component_targets') or {}).values():
            if isinstance(spec, Mapping):
                for t in (spec.get('hide_official_meshes') or ()):
                    s = str(t).strip()
                    if s and s not in hide_targets:
                        hide_targets.append(s)
    if not isinstance(exp, Mapping):
        return {
            'keep_unmodified_targets': [],
            'hide_official_targets': hide_targets,
            'skip_components': [],
            'force_include_components': [],
        }
    return {
        'keep_unmodified_targets': [
            str(t).strip()
            for t in (exp.get('keep_unmodified_targets') or ())
            if str(t).strip()
        ],
        'hide_official_targets': hide_targets,
        'skip_components': [
            int(c) for c in (exp.get('skip_components') or ())
        ],
        'force_include_components': [
            int(c) for c in (exp.get('force_include_components') or ())
        ],
    }


def summarize_supplement_items(supplement: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Expand ``supplement`` into discrete, UI-selectable item cards."""
    sup = extract_supplement({'supplement': supplement}) if 'supplement' not in supplement else extract_supplement(supplement)
    items: list[dict[str, Any]] = []

    slot_sup = sup['slot_map']
    for cid_str, spec in sorted((slot_sup.get('component_targets') or {}).items(), key=lambda kv: str(kv[0])):
        mesh_name = spec if isinstance(spec, str) else str(spec.get('official_mesh') or '')
        reason = '' if isinstance(spec, str) else str(spec.get('reason') or '')
        items.append({
            'id': f'slot_map.component_targets.{cid_str}',
            'stage': 'slot_map',
            'kind': 'component_target',
            'title': f'Component {cid_str} → {mesh_name}',
            'detail': reason,
            'path': ['slot_map', 'component_targets', str(cid_str)],
            'value': spec,
        })

    for h, spec in sorted((slot_sup.get('texture_hash_aliases') or {}).items()):
        target_desc = (
            spec if isinstance(spec, str)
            else str(spec.get('official_texture') or f'Component {spec.get("component")}.{spec.get("kind")}')
        )
        items.append({
            'id': f'slot_map.texture_hash_aliases.{h}',
            'stage': 'slot_map',
            'kind': 'texture_hash_alias',
            'title': f'Texture {h} → {target_desc}',
            'detail': '' if isinstance(spec, str) else str(spec.get('reason') or ''),
            'path': ['slot_map', 'texture_hash_aliases', str(h)],
            'value': spec,
        })

    parse_sup = sup['parse']
    for var, val in sorted((parse_sup.get('variable_defaults') or {}).items()):
        items.append({
            'id': f'parse.variable_defaults.{var}',
            'stage': 'parse',
            'kind': 'variable_default',
            'title': f'Default {var} = {val}',
            'detail': '',
            'path': ['parse', 'variable_defaults', str(var)],
            'value': val,
        })
    for var, spec in sorted((parse_sup.get('switch_domains') or {}).items()):
        vals = spec if isinstance(spec, list) else spec.get('values', [])
        items.append({
            'id': f'parse.switch_domains.{var}',
            'stage': 'parse',
            'kind': 'switch_domain',
            'title': f'Switch {var} ∈ {vals}',
            'detail': '' if isinstance(spec, list) else str(spec.get('label') or ''),
            'path': ['parse', 'switch_domains', str(var)],
            'value': spec,
        })
    for var, expr in sorted((parse_sup.get('toggle_aliases') or {}).items()):
        items.append({
            'id': f'parse.toggle_aliases.{var}',
            'stage': 'parse',
            'kind': 'toggle_alias',
            'title': f'Alias {var} := {expr}',
            'detail': '',
            'path': ['parse', 'toggle_aliases', str(var)],
            'value': expr,
        })
    for i, var in enumerate(parse_sup.get('runtime_guards') or ()):
        items.append({
            'id': f'parse.runtime_guards.{i}',
            'stage': 'parse',
            'kind': 'runtime_guard',
            'title': f'Runtime guard: {var}',
            'detail': '',
            'path': ['parse', 'runtime_guards', i],
            'value': str(var),
        })
    for i, sec in enumerate(parse_sup.get('ignore_sections') or ()):
        items.append({
            'id': f'parse.ignore_sections.{i}',
            'stage': 'parse',
            'kind': 'ignore_section',
            'title': f'Ignore section: [{sec}]',
            'detail': '',
            'path': ['parse', 'ignore_sections', i],
            'value': str(sec),
        })
    for cid, patch in sorted(
        (parse_sup.get('component_patches') or {}).items(),
        key=lambda kv: str(kv[0]),
    ):
        summary_kv = (
            ', '.join(f'{k}={v}' for k, v in patch.items())
            if isinstance(patch, Mapping)
            else str(patch)
        )
        items.append({
            'id': f'parse.component_patches.{cid}',
            'stage': 'parse',
            'kind': 'component_patch',
            'title': f'Patch Component {cid} ({summary_kv})',
            'detail': '',
            'path': ['parse', 'component_patches', str(cid)],
            'value': dict(patch) if isinstance(patch, Mapping) else patch,
        })
    for i, entry in enumerate(parse_sup.get('extra_entry_runs') or ()):
        items.append({
            'id': f'parse.extra_entry_runs.{i}',
            'stage': 'parse',
            'kind': 'extra_entry_run',
            'title': f'Replay [{entry.get("section")}] → Component {entry.get("component")}',
            'detail': str(entry.get('reason') or ''),
            'path': ['parse', 'extra_entry_runs', i],
            'value': entry,
        })
    for i, entry in enumerate(parse_sup.get('patch_draws') or ()):
        match = entry.get('match') or {}
        items.append({
            'id': f'parse.patch_draws.{i}',
            'stage': 'parse',
            'kind': 'patch_draw',
            'title': f'Patch draw {match}',
            'detail': str(entry.get('reason') or ''),
            'path': ['parse', 'patch_draws', i],
            'value': entry,
        })
    for i, entry in enumerate(parse_sup.get('insert_draws') or ()):
        items.append({
            'id': f'parse.insert_draws.{i}',
            'stage': 'parse',
            'kind': 'insert_draw',
            'title': f'Insert draw → Component {entry.get("component")} ({entry.get("mesh_name") or "branch"})',
            'detail': str(entry.get('reason') or ''),
            'path': ['parse', 'insert_draws', i],
            'value': entry,
        })

    for i, entry in enumerate(sup['material_decisions']):
        repair = entry.get('lightmap_channel')
        items.append({
            'id': f'material_decisions.{i}',
            'stage': 'material',
            'kind': 'material_decision',
            'title': f'Material Component {entry.get("component")}#{entry.get("source_index", "*")}'
                     + (f" · LightMap {repair.get('channel')} → {repair.get('value')}/255"
                        if isinstance(repair, Mapping) else ''),
            'detail': str(entry.get('reason') or ''),
            'path': ['material_decisions', i],
            'value': entry,
        })

    export_sup = sup['export']
    for target in export_sup.get('keep_unmodified_targets') or ():
        items.append({
            'id': f'export.keep_unmodified_targets.{target}',
            'stage': 'export',
            'kind': 'keep_unmodified_target',
            'title': f'Keep unmodified target: {target}',
            'detail': '',
            'path': ['export', 'keep_unmodified_targets', str(target)],
            'value': target,
        })
    for target in export_sup.get('hide_official_targets') or ():
        items.append({
            'id': f'export.hide_official_targets.{target}',
            'stage': 'export',
            'kind': 'hide_official_target',
            'title': f'Hide official target: {target}',
            'detail': '',
            'path': ['export', 'hide_official_targets', str(target)],
            'value': target,
        })
    for cid in export_sup.get('skip_components') or ():
        items.append({
            'id': f'export.skip_components.{cid}',
            'stage': 'export',
            'kind': 'skip_component',
            'title': f'Skip Component {cid}',
            'detail': '',
            'path': ['export', 'skip_components', int(cid)],
            'value': int(cid),
        })
    for cid in export_sup.get('force_include_components') or ():
        items.append({
            'id': f'export.force_include_components.{cid}',
            'stage': 'export',
            'kind': 'force_include_component',
            'title': f'Force include Component {cid}',
            'detail': '',
            'path': ['export', 'force_include_components', int(cid)],
            'value': int(cid),
        })

    return items


def _inspect_official_meshes_light(pkg_dir: Path | None) -> list[dict[str, Any]]:
    if pkg_dir is None or not Path(pkg_dir).is_dir():
        return []
    from studio.pipeline.blender.bone_slots import (
        _LOD_TOKEN_RE,
        _discover_package_meshes,
        read_effmesh_slot_metadata,
    )

    out: list[dict[str, Any]] = []
    for mesh_path in _discover_package_meshes(Path(pkg_dir)):
        lod_match = _LOD_TOKEN_RE.search(mesh_path.stem)
        lod = int(lod_match.group(1)) if lod_match else 0
        try:
            meta = read_effmesh_slot_metadata(mesh_path, need_indices=False)
        except Exception:
            continue
        out.append({
            'file': mesh_path.name,
            'name': meta['name'],
            'lod': lod,
            'index_count': meta['index_count'],
            'vertex_count': meta['vertex_count'],
            'submeshes': meta['submeshes'],
            'bone_paths': meta['bone_paths'],
            'bone_index_paths': meta['bone_index_paths'],
        })
    return out


def _count_always_hidden(parsed: Any, plan: Any) -> int:
    seen_visible: set[tuple[int, int]] = set()
    for cid, cplan in plan.components.items():
        for draws in cplan.states.values():
            for pdraw in draws:
                if pdraw.source_index is not None:
                    seen_visible.add((int(cid), int(pdraw.source_index)))
    hidden = 0
    for cid, comp in parsed.components.items():
        for idx in range(len(comp.draws)):
            if (int(cid), idx) not in seen_visible:
                hidden += 1
    return hidden


def _evaluate_fallback_active_in_default(
    fallback_conds: list[str],
    parsed: Any,
    plan: Any,
) -> bool:
    """Return True when ``fallback_conds`` holds in the mod's default state."""
    if not fallback_conds:
        return False
    from studio.pipeline.blender.export.conditions import (
        combine_conditions,
        switch_condition_alternatives,
    )
    from studio.pipeline.efmi.draw_plan import expand_condition, expand_toggle_aliases
    from studio.pipeline.efmi.visibility import default_condition_visible

    alias_sources = expand_toggle_aliases(parsed)
    fb_expr = expand_condition(combine_conditions(fallback_conds), alias_sources)
    if not fb_expr:
        return False

    int_domains: dict[str, list[int]] = {}
    float_domains: dict[str, list[float]] = {}
    for var, vals in (plan.switch_domains or {}).items():
        if vals and all(isinstance(v, int) and not isinstance(v, bool) for v in vals):
            int_domains[var] = [int(v) for v in vals]
        elif vals:
            float_domains[var] = [float(v) for v in vals]
    for var, meta in (getattr(parsed, 'key_swaps', None) or {}).items():
        vals = (meta or {}).get('values') or ()
        if vals and var not in int_domains:
            try:
                int_domains[var] = [int(v) for v in vals]
            except (TypeError, ValueError):
                pass
    for var, fvals in (getattr(parsed, 'float_key_swaps', None) or {}).items():
        if fvals and var not in float_domains:
            float_domains[var] = [float(v) for v in fvals]

    try:
        fb_alts = switch_condition_alternatives(
            {'efmi_conditions': fb_expr},
            getattr(parsed, 'toggle_aliases', None) or {},
            int_domains,
            getattr(parsed, 'defaults', None) or {},
            getattr(parsed, 'dynamic_variables', None) or set(),
            compact_boxes=True,
            persist_variables=getattr(parsed, 'persist_variables', None) or set(),
            time_variables=getattr(parsed, 'time_variables', None) or set(),
            float_switch_domains=float_domains,
        )
    except Exception:
        return default_condition_visible(
            fallback_conds,
            getattr(parsed, 'defaults', None) or {},
            getattr(parsed, 'dynamic_variables', None) or set(),
        )

    if fb_alts is None:
        return default_condition_visible(
            fallback_conds,
            getattr(parsed, 'defaults', None) or {},
            getattr(parsed, 'dynamic_variables', None) or set(),
        )
    if not fb_alts:
        return False
    defaults = getattr(parsed, 'defaults', None) or {}
    defaults_cf = {str(k).casefold(): v for k, v in defaults.items()}

    def _default_val_for(var: str) -> int:
        raw = defaults.get(var)
        if raw is None:
            raw = defaults_cf.get(var.casefold())
        if raw is None and '\\' in var:
            raw = defaults_cf.get(_var_leaf(var).casefold())
        dom = int_domains.get(var)
        if dom:
            if isinstance(raw, (int, float)) and not isinstance(raw, bool):
                if int(raw) in dom:
                    return int(raw)
                return min(dom, key=lambda d: abs(float(d) - float(raw)))
            return dom[0]
        if var in float_domains and float_domains[var]:
            fdom = float_domains[var]
            if isinstance(raw, (int, float)) and not isinstance(raw, bool):
                return min(range(len(fdom)), key=lambda i: abs(fdom[i] - float(raw)))
            return 0
        return int(raw) if isinstance(raw, (int, float)) and not isinstance(raw, bool) else 0

    for arm in fb_alts:
        if not arm:
            return True
        pairs = arm.items() if isinstance(arm, Mapping) else arm
        matched = True
        for var, allowed in pairs:
            allowed_vals = (
                {int(v) for v in allowed}
                if isinstance(allowed, (tuple, list, set, frozenset))
                else {int(allowed)}
            )
            if _default_val_for(str(var)) not in allowed_vals:
                matched = False
                break
        if matched:
            return True
    return False


def _compute_plan_unmapped_switches(
    parsed: Any,
    plan: Any,
) -> tuple[list[str], dict[str, list[str]]]:
    """Estimate ``(switches_unmapped, meta_control_switches)`` from ``parsed`` + ``plan``."""
    from studio.pipeline.blender.export.switches import collect_unmapped_switches
    from studio.pipeline.efmi.switch_states import classify_meta_control_switches

    meta_controls = classify_meta_control_switches(parsed)
    consumed: set[str] = set(meta_controls.keys())
    for sk, sv in (getattr(parsed, 'shape_controls', None) or {}).items():
        if isinstance(sk, str) and sk.startswith('$'):
            consumed.add(sk)
        driver = getattr(sv, 'driver_var', None)
        if driver:
            consumed.add(str(driver))

    mapped = set((plan.switch_domains or {}).keys())
    unmapped = collect_unmapped_switches(
        getattr(parsed, 'key_swaps', None) or {},
        mapped,
        (),
        consumed_variables=consumed,
        use_efmi_switches=True,
    )
    return unmapped, meta_controls


def validate_supplement(
    mod_root: Path | str,
    profile_or_supplement: Mapping[str, Any],
    *,
    official_package: Path | str | None = None,
) -> dict[str, Any]:
    """Deterministically validate a supplement against the mod and official source.

    Runs in pure Python (< 200ms): validates boolean expression ASTs, draw
    selectors, IB bounds, resource names, official meshes/textures, EFFMAT key
    whitelists, and simulates a ``DrawPlan`` before/after diff including
    default-state visibility and switch-binding diagnostics.
    """
    from studio.pipeline.blender.export.conditions import _parse_boolean_ast
    from studio.pipeline.efmi.buffers import decode_indices
    from studio.pipeline.efmi.draw_plan import build_draw_plan
    from studio.pipeline.efmi.parser import parse_mod
    from studio.pipeline.efmi.resources import resource_path

    mod_path = Path(mod_root)
    pkg_path = Path(official_package) if official_package else None
    sup = (
        extract_supplement(profile_or_supplement)
        if 'supplement' in profile_or_supplement
        or any(k in profile_or_supplement for k in ('parse_overrides', 'slot_map_overrides', 'export_overrides'))
        else extract_supplement({'supplement': profile_or_supplement})
    )

    errors: list[str] = []
    warnings: list[str] = []
    semantic_warnings: list[dict[str, Any]] = []

    if not mod_path.is_dir():
        return {
            'valid': False,
            'errors': [f'mod directory not found: {mod_path}'],
            'warnings': [],
            'semantic_warnings': [],
            'items': summarize_supplement_items(sup),
            'before_after': {},
            'simulation_diff': {},
        }

    # Parse clean baseline without auto-applying saved supplement.
    base_parsed = parse_mod(mod_path, apply_supplement=False)
    before_plan = build_draw_plan(base_parsed)
    before_draws = sum(len(c.draws) for c in base_parsed.components.values())
    before_hidden = _count_always_hidden(base_parsed, before_plan)
    before_unmapped, before_meta = _compute_plan_unmapped_switches(base_parsed, before_plan)

    patched = parse_mod(mod_path, apply_supplement=False)
    parse_sup = sup['parse']

    # Validate syntax & selectors before/during parse mutation.
    all_sec_cf = {s.name.casefold() for s in patched.all_sections}

    for var, expr in (parse_sup.get('toggle_aliases') or {}).items():
        try:
            _parse_boolean_ast(str(expr))
        except Exception as exc:
            errors.append(f'toggle_aliases[{var}]: invalid boolean expression {expr!r}: {exc}')

    for cid_raw, patch in (parse_sup.get('component_patches') or {}).items():
        if not isinstance(patch, Mapping):
            continue
        if patch.get('buffer_layout_id') is not None:
            from studio.pipeline.efmi.buffer_layouts import select_layout

            if not str(cid_raw).isdecimal() or not select_layout(patched, int(cid_raw), patch['buffer_layout_id']):
                errors.append(f'component_patches[{cid_raw}].buffer_layout_id: unknown or stale layout')
        for cond in patch.get('vanilla_fallback_conditions') or ():
            try:
                parsed_ast = _parse_boolean_ast(str(cond))
            except Exception as exc:
                errors.append(
                    f'component_patches[{cid_raw}].vanilla_fallback_conditions: '
                    f'invalid condition {cond!r}: {exc}'
                )
            else:
                if parsed_ast is None:
                    errors.append(
                        f'component_patches[{cid_raw}].vanilla_fallback_conditions: '
                        f'invalid condition {cond!r}'
                    )

    for i, entry in enumerate(parse_sup.get('extra_entry_runs') or ()):
        if not isinstance(entry, Mapping):
            errors.append(f'extra_entry_runs[{i}]: expected object')
            continue
        sec_name = str(entry.get('section') or '').strip()
        if not sec_name or sec_name.casefold() not in all_sec_cf:
            errors.append(f'extra_entry_runs[{i}]: INI section {sec_name!r} not found in mod')
        for cond in entry.get('pre_conditions') or ():
            try:
                _parse_boolean_ast(str(cond))
            except Exception as exc:
                errors.append(f'extra_entry_runs[{i}]: invalid condition {cond!r}: {exc}')

    for i, entry in enumerate(parse_sup.get('patch_draws') or ()):
        if not isinstance(entry, Mapping):
            errors.append(f'patch_draws[{i}]: expected object')
            continue
        sel = entry.get('match') if isinstance(entry.get('match'), Mapping) else entry
        if not match_draws(patched, sel):
            errors.append(f'patch_draws[{i}]: selector {dict(sel)} matched 0 draws')
        for field_name in ('set_conditions', 'add_conditions'):
            for cond in entry.get(field_name) or ():
                try:
                    _parse_boolean_ast(str(cond))
                except Exception as exc:
                    errors.append(f'patch_draws[{i}].{field_name}: invalid condition {cond!r}: {exc}')
        for slot, rname in (entry.get('set_resources') or {}).items():
            if str(rname) not in patched.resources:
                errors.append(f'patch_draws[{i}].set_resources[{slot}]: resource {rname!r} not found')
        for kind, rname in (entry.get('set_textures') or {}).items():
            if str(rname) not in patched.resources:
                errors.append(f'patch_draws[{i}].set_textures[{kind}]: resource {rname!r} not found')

    for i, entry in enumerate(parse_sup.get('insert_draws') or ()):
        if not isinstance(entry, Mapping):
            errors.append(f'insert_draws[{i}]: expected object')
            continue
        if 'component' not in entry:
            errors.append(f'insert_draws[{i}]: missing "component"')
            continue
        clone_sel = entry.get('clone_from')
        template = None
        if isinstance(clone_sel, Mapping):
            hits = match_draws(patched, clone_sel)
            if not hits:
                errors.append(f'insert_draws[{i}].clone_from: selector {dict(clone_sel)} matched 0 draws')
            else:
                template = hits[0][2]
        elif 'first' not in entry or 'count' not in entry:
            errors.append(f'insert_draws[{i}]: requires "clone_from" or both "first" and "count"')
        for cond in entry.get('conditions') or ():
            try:
                _parse_boolean_ast(str(cond))
            except Exception as exc:
                errors.append(f'insert_draws[{i}].conditions: invalid condition {cond!r}: {exc}')
        res_map = dict(template.resources) if template is not None else {}
        res_map.update({str(k).lower(): str(v) for k, v in (entry.get('resources') or {}).items()})
        for slot, rname in res_map.items():
            if rname and rname not in patched.resources:
                errors.append(f'insert_draws[{i}].resources[{slot}]: resource {rname!r} not found')
        # Check IB range bounds when the IB file is readable on disk.
        ib_name = res_map.get('ib')
        if ib_name and ib_name in patched.resources:
            ib_def = patched.resources[ib_name]
            ib_file = resource_path(mod_path, ib_def)
            if ib_file and ib_file.is_file():
                try:
                    idx_arr = decode_indices(ib_file, ib_def)
                    first_val = int(entry.get('first', template.first if template else 0))
                    count_val = int(entry.get('count', template.count if template else 0))
                    if first_val < 0 or count_val <= 0 or first_val + count_val > len(idx_arr):
                        errors.append(
                            f'insert_draws[{i}]: IB range [{first_val}, {first_val + count_val}) '
                            f'out of bounds for {ib_name} (len={len(idx_arr)})'
                        )
                except Exception as exc:
                    warnings.append(f'insert_draws[{i}]: could not verify IB bounds: {exc}')

    applied_parse = apply_parse_supplement(patched, parse_sup)
    after_plan = build_draw_plan(patched)
    after_draws = sum(len(c.draws) for c in patched.components.values())
    after_hidden = _count_always_hidden(patched, after_plan)
    after_unmapped, after_meta = _compute_plan_unmapped_switches(patched, after_plan)

    new_unknown = sorted(set(after_plan.unknown_variables) - set(before_plan.unknown_variables))
    if new_unknown:
        errors.append(
            f'supplement introduced unknown condition variable(s) with no domain or default: {new_unknown}'
        )
    if after_hidden > before_hidden:
        msg = (
            f'always-hidden draws increased from {before_hidden} to {after_hidden} '
            'after applying parse supplement'
        )
        warnings.append(msg)
        semantic_warnings.append({
            'code': 'always_hidden_draws_increased',
            'severity': 'high',
            'message': msg,
        })

    # Semantic simulation diff: inspect default-state visibility and vanilla fallback
    # per component so patches that accidentally hide a replaced part by default
    # (e.g. a hair toggle with no vanilla_fallback_conditions) are caught cleanly.
    affected_components: list[dict[str, Any]] = []
    all_cids = sorted(set(base_parsed.components.keys()) | set(patched.components.keys()))
    for cid in all_cids:
        b_comp = base_parsed.components.get(cid)
        a_comp = patched.components.get(cid)
        if a_comp is None:
            continue
        b_cplan = before_plan.components.get(cid)
        a_cplan = after_plan.components.get(cid)
        b_def = (
            len(b_cplan.states.get(before_plan.default_state_key, ()))
            if b_cplan is not None
            else 0
        )
        a_def = (
            len(a_cplan.states.get(after_plan.default_state_key, ()))
            if a_cplan is not None
            else 0
        )
        b_tot = len(b_comp.draws) if b_comp is not None else 0
        a_tot = len(a_comp.draws)
        b_fb = list(getattr(b_comp, 'vanilla_fallback_conditions', ()) or ()) if b_comp else []
        a_fb = list(getattr(a_comp, 'vanilla_fallback_conditions', ()) or ())
        b_fb_active = (
            bool(b_fb)
            and not bool(getattr(b_comp, 'taken_over', False))
            and _evaluate_fallback_active_in_default(b_fb, base_parsed, before_plan)
        ) if b_comp else False
        a_fb_active = (
            bool(a_fb)
            and not bool(a_comp.taken_over)
            and _evaluate_fallback_active_in_default(a_fb, patched, after_plan)
        )
        changed = (
            b_def != a_def
            or b_tot != a_tot
            or b_fb != a_fb
            or bool(getattr(b_comp, 'taken_over', False)) != bool(a_comp.taken_over)
        )
        replaces_target = (
            a_tot > 0
            and not bool(a_comp.ib_skip_only)
            and not bool(a_comp.texture_only_passthrough)
            and not bool(a_comp.cpu_posed)
        )
        empty_in_default = replaces_target and a_def == 0 and not a_fb_active
        was_empty_in_default = (
            b_comp is not None
            and b_tot > 0
            and not bool(b_comp.ib_skip_only)
            and not bool(b_comp.texture_only_passthrough)
            and not bool(b_comp.cpu_posed)
            and b_def == 0
            and not b_fb_active
        )
        if changed or (empty_in_default and bool(applied_parse)):
            affected_components.append({
                'component_id': int(cid),
                'default_draws_before': b_def,
                'default_draws_after': a_def,
                'total_draws_before': b_tot,
                'total_draws_after': a_tot,
                'taken_over': bool(a_comp.taken_over),
                'vanilla_fallback_conditions': a_fb,
                'vanilla_fallback_active_in_default': a_fb_active,
            })
        if empty_in_default and (changed or not was_empty_in_default):
            reason_hint = (
                'taken_over=True suppresses vanilla_fallback_conditions'
                if (a_fb and a_comp.taken_over)
                else (
                    'vanilla_fallback_conditions is False in default state'
                    if a_fb
                    else 'no vanilla_fallback_conditions declared'
                )
            )
            msg = (
                f'Component {cid} replaces its target mesh but has 0 visible draws '
                f'in the default state ({reason_hint}); the character part will be '
                f'missing by default unless parse.component_patches[{cid}].'
                'vanilla_fallback_conditions restores vanilla.'
            )
            warnings.append(msg)
            semantic_warnings.append({
                'code': 'default_state_empty_target',
                'severity': 'high',
                'component': int(cid),
                'message': msg,
            })

    # Inspect switch bindings introduced/removed by the supplement.
    before_sw = set(before_plan.switch_domains.keys())
    after_sw = set(after_plan.switch_domains.keys())
    added_switches: list[dict[str, Any]] = []
    base_switch_aliases = switch_aliases_for(base_parsed)
    for svar in sorted(after_sw - before_sw):
        meta = patched.key_swaps.get(svar) or {}
        key_str = str(meta.get('key') or '').strip()
        section_str = str(meta.get('section') or '').strip()
        added_switches.append({
            'variable': svar,
            'values': list(after_plan.switch_domains.get(svar) or ()),
            'key': key_str,
            'section': section_str,
            'fallback_hotkey': not bool(key_str),
        })
        if not key_str and svar not in (base_parsed.key_swaps or {}):
            leaf_match = base_switch_aliases.get(svar.casefold())
            if (
                leaf_match
                and leaf_match.casefold() != svar.casefold()
                and leaf_match in (base_parsed.key_swaps or {})
            ):
                msg = (
                    f'Switch {svar!r} has no INI [Key*] binding and appears to be a '
                    f'namespace variant of existing switch {leaf_match!r}; it will '
                    'receive an auto-generated fallback hotkey instead of the mod hotkey.'
                )
                warnings.append(msg)
                semantic_warnings.append({
                    'code': 'namespace_split_switch',
                    'severity': 'high',
                    'variable': svar,
                    'existing_variable': leaf_match,
                    'message': msg,
                })
            else:
                msg = (
                    f'Switch {svar!r} added by supplement has no [Key*] hotkey '
                    'binding and will receive an auto-generated fallback hotkey.'
                )
                warnings.append(msg)
                semantic_warnings.append({
                    'code': 'fallback_hotkey_switch',
                    'severity': 'medium',
                    'variable': svar,
                    'message': msg,
                })
    removed_switches = sorted(before_sw - after_sw)

    # Validate slot_map targets and texture hash aliases against official package.
    official_meshes = _inspect_official_meshes_light(pkg_path)
    official_tex_map = _official_texture_section_map(pkg_path)
    slot_sup = sup['slot_map']

    for cid_str, spec in (slot_sup.get('component_targets') or {}).items():
        mesh_name = spec if isinstance(spec, str) else str(spec.get('official_mesh') or '')
        if not mesh_name:
            errors.append(f'slot_map.component_targets[{cid_str}]: missing official_mesh')
            continue
        if official_meshes:
            found = _find_official_mesh(official_meshes, mesh_name)
            if found is None:
                lod0_names = sorted({m['name'] for m in official_meshes if m['lod'] == 0})
                errors.append(
                    f'slot_map.component_targets[{cid_str}]: official mesh {mesh_name!r} not found; '
                    f'available LOD0 meshes: {lod0_names}'
                )
            elif isinstance(spec, Mapping) and spec.get('submesh') is not None:
                sub_i = int(spec['submesh'])
                sub_count = max(1, len(found.get('submeshes') or ()))
                if sub_i < 0 or sub_i >= sub_count:
                    errors.append(
                        f'slot_map.component_targets[{cid_str}]: submesh {sub_i} out of range '
                        f'for {found["name"]} (submesh count={sub_count})'
                    )

    for raw_hash, spec in (slot_sup.get('texture_hash_aliases') or {}).items():
        src_hash = _norm_hash(raw_hash)
        explicit_res = spec.get('resource') if isinstance(spec, Mapping) else None
        _rname, fname = _find_mod_texture_for_hash(patched, src_hash, explicit_res)
        if not fname:
            errors.append(
                f'slot_map.texture_hash_aliases[{raw_hash}]: no texture file in mod matches hash {src_hash!r}'
            )
        official_tex = (
            spec.strip() if isinstance(spec, str)
            else str(spec.get('official_texture') or '').strip()
        )
        if official_tex and official_tex_map:
            if (
                official_tex.casefold() not in official_tex_map
                and Path(official_tex).stem.casefold() not in official_tex_map
            ):
                errors.append(
                    f'slot_map.texture_hash_aliases[{raw_hash}]: official texture {official_tex!r} '
                    f'not found in official package'
                )

    # Validate material_decisions.
    channel_targets = set()
    for i, entry in enumerate(sup['material_decisions']):
        try:
            if _lightmap_recipe(patched, entry):
                target = (entry['component'], entry['source_index'])
                if target in channel_targets:
                    errors.append(f'material_decisions[{i}]: only one lightmap_channel per draw')
                channel_targets.add(target)
        except ValueError as exc:
            errors.append(f'material_decisions[{i}]: {exc}')
        if 'component' not in entry:
            errors.append(f'material_decisions[{i}]: missing "component"')
            continue
        for kind, rname in (entry.get('textures') or {}).items():
            if str(kind) not in _ALLOWED_TEX_KINDS:
                warnings.append(f'material_decisions[{i}]: unusual texture kind {kind!r}')
            if str(rname) not in patched.resources:
                errors.append(
                    f'material_decisions[{i}].textures[{kind}]: resource {rname!r} not found in mod'
                )
        for prop_key in (entry.get('material_props') or {}):
            if not is_allowed_effmat_key(str(prop_key)):
                errors.append(
                    f'material_decisions[{i}].material_props: forbidden EFFMAT key {prop_key!r} '
                    f'(must start with one of {ALLOWED_EFFMAT_PREFIXES} or be "render_queue")'
                )

    # Validate export_overrides.
    exp = extract_export_policy(sup)
    if official_meshes:
        known_stems = {Path(m['file']).stem.casefold() for m in official_meshes}
        known_names = {str(m['name']).casefold() for m in official_meshes}
        for tok in exp['keep_unmodified_targets']:
            if tok == '*':
                continue
            low = tok.casefold()
            if low not in known_stems and low not in known_names:
                warnings.append(
                    f'export.keep_unmodified_targets: {tok!r} does not exactly match an official mesh name'
                )
        for tok in exp['hide_official_targets']:
            if _find_official_mesh(official_meshes, tok) is None:
                lod0_names = sorted({m['name'] for m in official_meshes if m['lod'] == 0})
                errors.append(
                    f'export.hide_official_targets: official mesh {tok!r} not found; '
                    f'available LOD0 meshes: {lod0_names}'
                )
        for cid_str, spec in (slot_sup.get('component_targets') or {}).items():
            if not isinstance(spec, Mapping):
                continue
            for extra_key in ('extra_bone_meshes', 'hide_official_meshes'):
                for mname in (spec.get(extra_key) or ()):
                    if _find_official_mesh(official_meshes, str(mname)) is None:
                        errors.append(
                            f'slot_map.component_targets[{cid_str}].{extra_key}: '
                            f'official mesh {mname!r} not found'
                        )

    return {
        'valid': not errors,
        'errors': errors,
        'warnings': warnings,
        'semantic_warnings': semantic_warnings,
        'items': summarize_supplement_items(sup),
        'applied_preview': applied_parse,
        'before_after': {
            'draws': {'before': before_draws, 'after': after_draws},
            'always_hidden_draws': {'before': before_hidden, 'after': after_hidden},
            'unknown_variables': {
                'before': list(before_plan.unknown_variables),
                'after': list(after_plan.unknown_variables),
            },
            'switch_count': {
                'before': len(before_plan.switch_domains),
                'after': len(after_plan.switch_domains),
            },
            'switches_unmapped': {
                'before': before_unmapped,
                'after': after_unmapped,
            },
            'meta_control_switches': after_meta or before_meta,
        },
        'simulation_diff': {
            'affected_components': affected_components,
            'added_switches': added_switches,
            'removed_switches': removed_switches,
        },
    }
