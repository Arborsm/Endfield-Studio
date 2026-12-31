"""Reusable EFF Format-3 / official package descriptor and material property parser.

Extracted from ``studio.server.methods.viewer`` so ``studio.ecosystems`` and
offline tools can inspect EFF packages without importing RPC transport modules.
"""
from __future__ import annotations

import base64
import json
import math
import os
import re
import zlib
from graphlib import CycleError, TopologicalSorter
from pathlib import Path
from typing import Any

from studio.core.effres import EffresError, read_material_resource, read_mesh_resource_meta
from studio.core.export_manifest import read_export_manifest
from studio.core.official_sources import find_official_character_source
from studio.core.studio_panel import load_panel
from studio.viewer.preferences import PREFERENCES, read_preferences
from studio.viewer.warfarin_clips import resolve_character_key

_VAR_RE = re.compile(r'\$([A-Za-z0-9_]+)')
_VAR_EQ_RE = re.compile(r'\$([A-Za-z0-9_]+)\s*==\s*(-?\d+)')


def natural_key(text: str) -> list[int | str]:
    """Return a natural-sort key splitting digit runs into integers."""
    return [int(tok) if tok.isdigit() else tok.lower() for tok in re.split(r'(\d+)', text or '')]


_natural_key = natural_key


def friendly_part_name(part_name: str) -> str:
    """Strip EFF/EFMI prefixes and hashes for human-readable part labels."""
    clean = re.sub(r'^Part', '', part_name)
    clean = re.sub(r'^(?:C\d+_[0-9a-f]{6,10}-\d+-\d+|C\d+)_', '', clean)
    clean = re.sub(r'_copy(?=_|$)', '', clean)
    clean = re.sub(r'^CommandList', '', clean)
    return clean.strip(' _.') or part_name


_friendly_part_name = friendly_part_name


def friendly_component_label(target_asset: str, replace_key: str) -> str:
    """Format an Endfield asset stem into a friendly component group label."""
    raw = target_asset or replace_key
    m = re.match(r'^S_(?:actor|wpn|npc)_[a-z0-9]+_(.+?)(?:_lod\d+)?$', raw, re.I)
    if m:
        return m.group(1).replace('_', ' ').title()
    return raw


_friendly_component_label = friendly_component_label


def norm_pkg_name(name: str) -> str:
    """Normalized dedupe key for package folder names (matches efmi_scan normalization)."""
    return re.sub(r'[^a-z0-9一-鿿]+', '', name.lower().removesuffix('-eff'))


_norm_pkg_name = norm_pkg_name


def parse_package_ini(path: Path) -> dict[str, dict[str, str]]:
    """Parse a package INI with upstream-style conditional stripping.

    Sections inside ``if``/``endif`` control blocks are skipped; duplicate-key
    tolerant, case-preserving. Indented continuation lines inside multiline
    ``do=``/``code=``/``when=`` bodies are appended to the active field rather
    than splitting into new keys or tripping top-level conditional depth.
    """
    sections: dict[str, dict[str, str]] = {}
    cur: str | None = None
    last_key: str | None = None
    conditional_depth = 0
    for raw in path.read_text(encoding='utf-8', errors='replace').splitlines():
        if raw[:1] in (' ', '\t'):
            if conditional_depth == 0 and cur is not None and last_key in ('do', 'when', 'code'):
                cont = raw.strip()
                if cont and not cont.startswith((';', '#')):
                    existing = sections[cur].get(last_key, '')
                    sections[cur][last_key] = f'{existing}\n{cont}' if existing else cont
            continue
        s = raw.strip()
        if not s or s.startswith((';', '#')):
            continue
        first = s.split(None, 1)[0].lower() if s else ''
        if first in ('if', 'ifdef', 'ifndef'):
            conditional_depth += 1
            continue
        if first == 'endif':
            conditional_depth = max(0, conditional_depth - 1)
            continue
        if first in ('elif', 'else'):
            continue
        if conditional_depth:
            continue
        m = re.fullmatch(r'\[(.+)\]', s)
        if m:
            cur = m.group(1)
            sections.setdefault(cur, {})
            last_key = None
            continue
        if cur is not None and '=' in s:
            key, value = s.split('=', 1)
            k = key.strip()
            sections[cur][k] = value.strip()
            last_key = k
    return sections


def _parse_scalar(raw_value: str) -> float | int:
    low = raw_value.strip().lower()
    if low == 'true':
        return 1
    if low == 'false':
        return 0
    try:
        return int(raw_value)
    except ValueError:
        try:
            return float(raw_value)
        except ValueError:
            return 0


def _parse_constants(fields: dict[str, str]) -> dict[str, dict[str, Any]]:
    constants: dict[str, dict[str, Any]] = {}
    for raw_key, raw_value in fields.items():
        persist = False
        key = raw_key
        if key.lower().startswith('persist '):
            persist = True
            key = key.split(None, 1)[1].strip()
        if not key.startswith('$'):
            continue
        constants[key] = {'value': _parse_scalar(raw_value), 'persist': persist}
    return constants


def _parse_parameter_constants(sections: dict[str, dict[str, str]]) -> dict[str, dict[str, Any]]:
    """Extract default variable values from INI script v1 ``[Parameter*]`` sections."""
    params: dict[str, dict[str, Any]] = {}
    for section, fields in sections.items():
        if not section.startswith('Parameter'):
            continue
        var = (fields.get('variable') or '').strip()
        if not var.startswith('$'):
            continue
        if 'default' not in fields:
            continue
        persist = fields.get('persist', 'false').strip().lower() in ('1', 'true', 'yes')
        params[var] = {'value': _parse_scalar(fields['default']), 'persist': persist}
    return params


def _parse_script_version(sections: dict[str, dict[str, str]]) -> int:
    raw = (sections.get('Mod', {}).get('script_version') or '').strip()
    try:
        return int(raw)
    except ValueError:
        return 0


_SUPPORTED_FLOAT_PROPS = frozenset({
    '_EmissionBrightness',
    '_Specular',
    '_Metallic',
    '_Smoothness',
    '_SilkStockingsSpecularInt',
    '_SilkStockingsMinAffect',
    '_SilkStockingsMaxAffect',
    '_SilkStockingsSpecularFalloff',
})

_RULE_ASSIGN_RE = re.compile(
    r'^target\.(?:material\.)?(color|float)\.([A-Za-z_][A-Za-z0-9_]*)(?:\.([A-Za-z]))?\s*=\s*(.+)$'
)


def _is_valid_material_target(material: str, sections: dict[str, dict[str, str]]) -> bool:
    return (
        material.startswith('Material')
        and not material.startswith(('MaterialTrack', 'MaterialAnimation'))
        and material in sections
    )


def _normalize_part_name(raw_part: str) -> str:
    clean = raw_part.strip()
    return clean[4:] if clean.startswith('Part') and len(clean) > 4 else clean


def _combine_guards(*guards: str) -> str:
    parts = [
        ' '.join(g.split())
        for g in guards
        if g and g.strip() and g.strip().lower() not in ('true', '1')
    ]
    if not parts:
        return ''
    if len(parts) == 1:
        return parts[0]
    return ' && '.join(f'({p})' for p in parts)


def _parse_rule_assignment(line: str) -> tuple[str, str] | None:
    match = _RULE_ASSIGN_RE.match(line)
    if not match:
        return None
    kind, prop, channel, rhs = (
        match.group(1),
        match.group(2),
        match.group(3) or '',
        match.group(4).strip(),
    )
    if not rhs:
        return None
    if kind == 'color':
        if prop == '_BaseColor':
            if channel == 'a':
                return ('_BaseColor', rhs)
            if channel in ('r', 'g', 'b'):
                return (f'_BaseColor.{channel}', rhs)
        if prop == '_EmissionColor' and channel in ('r', 'g', 'b'):
            return (f'_EmissionColor.{channel}', rhs)
        return None
    if kind == 'float' and not channel and prop in _SUPPORTED_FLOAT_PROPS:
        return (prop, rhs)
    return None


def _parse_rule_do(do_body: str) -> list[tuple[str, str, str]]:
    """Extract ``(property, expr, guard)`` entries from a mod-local ``[Rule*]`` ``do=`` body."""
    raw_lines = [
        ln.strip()
        for ln in do_body.splitlines()
        if ln.strip() and not ln.strip().startswith((';', '#'))
    ]
    results: list[tuple[str, str, str]] = []
    idx = 0
    while idx < len(raw_lines):
        line = raw_lines[idx]
        low = line.lower()
        if low.startswith(('if ', 'if\t', 'if(')):
            cond = line[2:].strip()
            if not cond:
                return results
            branches: list[tuple[str | None, dict[str, str]]] = [(cond, {})]
            seen_else = False
            nested = 0
            valid = True
            closed = False
            idx += 1
            while idx < len(raw_lines):
                cur = raw_lines[idx]
                cur_low = cur.lower()
                idx += 1
                if cur_low.startswith(('if ', 'if\t', 'if(')):
                    nested += 1
                    valid = False
                    continue
                if cur_low == 'endif':
                    if nested > 0:
                        nested -= 1
                        continue
                    closed = True
                    break
                if nested > 0:
                    continue
                branch = re.match(r'(?:elseif|elif)(?=\s|\()', cur_low)
                if branch:
                    if seen_else:
                        valid = False
                        continue
                    elif_cond = cur[branch.end():].strip()
                    if not elif_cond:
                        valid = False
                        continue
                    branches.append((elif_cond, {}))
                    continue
                if cur_low == 'else':
                    if seen_else:
                        valid = False
                        continue
                    seen_else = True
                    branches.append((None, {}))
                    continue
                parsed = _parse_rule_assignment(cur)
                if parsed is not None:
                    branches[-1][1][parsed[0]] = parsed[1]
            if not closed or not valid:
                continue
            prop_order: list[str] = []
            for _, assigns in branches:
                for prop in assigns:
                    if prop not in prop_order:
                        prop_order.append(prop)
            has_else = seen_else and branches[-1][0] is None
            for prop in prop_order:
                if has_else and all(prop in assigns for _, assigns in branches):
                    expr = branches[-1][1][prop]
                    for b_cond, b_assigns in reversed(branches[:-1]):
                        assert b_cond is not None
                        expr = f'({b_cond}) ? ({b_assigns[prop]}) : ({expr})'
                    results.append((prop, expr, ''))
                else:
                    matched: list[tuple[str, str]] = []
                    prior_conds: list[str] = []
                    for b_cond, b_assigns in branches:
                        negated = [f'!({c})' for c in prior_conds]
                        if b_cond is not None:
                            branch_guard = _combine_guards(*negated, b_cond)
                            prior_conds.append(b_cond)
                        else:
                            branch_guard = _combine_guards(*negated)
                        if prop in b_assigns:
                            matched.append((branch_guard, b_assigns[prop]))
                    if len(matched) == 1:
                        results.append((prop, matched[0][1], matched[0][0]))
                    elif len(matched) > 1:
                        guard = ' || '.join(f'({g})' for g, _ in matched if g)
                        expr = matched[-1][1]
                        for m_guard, m_val in reversed(matched[:-1]):
                            expr = f'({m_guard}) ? ({m_val}) : ({expr})'
                        results.append((prop, expr, guard))
            continue
        parsed = _parse_rule_assignment(line)
        if parsed is not None:
            results.append((parsed[0], parsed[1], ''))
        idx += 1
    return results


_PULL_CMD_RE = re.compile(
    r'^pull\s+(?:interact\.|Interact)([A-Za-z0-9_]+)(?:\s+(.*))?$',
    re.IGNORECASE,
)


def _parse_pull_options(rest: str) -> dict[str, str]:
    """Parse ``weight=<expr> scale=<expr>`` tokens from a ``do=pull`` command."""
    opts: dict[str, str] = {}
    if not rest:
        return opts
    matches = list(re.finditer(r'\b(weight|scale)\s*=\s*', rest, re.IGNORECASE))
    for i, m in enumerate(matches):
        key = m.group(1).lower()
        val_start = m.end()
        val_end = matches[i + 1].start() if i + 1 < len(matches) else len(rest)
        val = rest[val_start:val_end].strip()
        if val:
            opts[key] = val
    return opts


def _parse_float_field(fields: dict[str, str], key: str, default: float) -> float:
    raw = (fields.get(key) or '').strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _parse_vec3_field(fields: dict[str, str], key: str) -> list[float]:
    raw = (fields.get(key) or '').strip()
    if not raw:
        return [0.0, 0.0, 0.0]
    nums = _csv_numbers(raw)
    if len(nums) >= 3:
        return [float(nums[0]), float(nums[1]), float(nums[2])]
    return [0.0, 0.0, 0.0]


def _viewer_bindings(sections: dict[str, dict[str, str]]) -> dict[str, Any]:
    """Expose scalar INI script expressions, 1D springs, and mod-scoped 3D bone interactions."""
    script_version = _parse_script_version(sections)
    if script_version < 1:
        return {}
    derived: dict[str, str] = {}
    bindings: dict[str, list[dict[str, str]]] = {}
    springs: list[dict[str, Any]] = []
    interacts: list[dict[str, Any]] = []
    bone_pull_rules: list[dict[str, Any]] = []
    for name, fields in sections.items():
        if name.startswith('Parameter'):
            value = fields.get('value')
            if not value:
                continue
            var = fields.get('variable', '')
            if re.fullmatch(r'\$[A-Za-z_]\w*', var, re.ASCII):
                derived[var[1:]] = value
        elif name.startswith('Spring') and script_version >= 3:
            var = (fields.get('variable') or '').strip()
            inp = (fields.get('input') or '').strip()
            if not inp or not re.fullmatch(r'\$[A-Za-z_]\w*', var, re.ASCII):
                continue
            springs.append({
                'name': var[1:],
                'input': inp,
                'stiffness': _parse_float_field(fields, 'stiffness', 90.0),
                'damping': _parse_float_field(fields, 'damping', 14.0),
                'initial': _parse_float_field(
                    fields, 'initial', _parse_float_field(fields, 'default', 0.0)
                ),
                'min': _parse_float_field(fields, 'min', 0.0),
                'max': _parse_float_field(fields, 'max', 1.0),
            })
        elif name.startswith('Interact') and len(name) > 8 and script_version >= 3:
            if fields.get('scope', '').strip().lower() == 'global':
                continue
            bone = (fields.get('bone') or fields.get('bone_a') or '').strip()
            if not bone:
                continue
            bone_b = (fields.get('bone_b') or '').strip()
            entry: dict[str, Any] = {
                'id': name,
                'name': name[8:],
                'bone': bone,
                'offset': _parse_vec3_field(
                    fields, 'offset_a' if 'offset_a' in fields else 'offset'
                ),
                'radius': _parse_float_field(fields, 'radius', 0.08),
                'maxDistance': _parse_float_field(fields, 'max_distance', 0.15),
                'springStiffness': _parse_float_field(fields, 'spring_stiffness', 140.0),
                'springDamping': _parse_float_field(fields, 'spring_damping', 16.0),
                'dragSpace': (fields.get('drag_space') or 'actor').strip().lower() or 'actor',
                'priority': int(_parse_float_field(fields, 'priority', 0.0)),
            }
            if bone_b:
                entry['boneB'] = bone_b
                entry['offsetB'] = _parse_vec3_field(fields, 'offset_b')
                entry['radiusB'] = _parse_float_field(fields, 'radius_b', entry['radius'])
            enabled = (fields.get('enabled') or '').strip()
            if enabled:
                entry['enabled'] = enabled
            interacts.append(entry)
        elif name.startswith('Binding'):
            value = fields.get('value')
            if not value:
                continue
            material = fields.get('material', '')
            target = fields.get('target')
            prop = fields.get('property', '')
            channel = fields.get('channel', '')
            if not _is_valid_material_target(material, sections):
                continue
            if target == 'material.color' and prop == '_BaseColor':
                if channel == 'a':
                    bound_prop = '_BaseColor'
                elif channel in ('r', 'g', 'b'):
                    bound_prop = f'_BaseColor.{channel}'
                else:
                    continue
            elif target == 'material.color' and prop == '_EmissionColor' and channel in ('r', 'g', 'b'):
                bound_prop = f'_EmissionColor.{channel}'
            elif target == 'material.float' and not channel and prop in _SUPPORTED_FLOAT_PROPS:
                bound_prop = prop
            else:
                continue
            part_name = _normalize_part_name(fields.get('part', ''))
            bindings.setdefault(material, []).append({
                'property': bound_prop, 'value': value, 'part': part_name,
            })
        elif name.startswith('Rule'):
            if fields.get('scope', '').strip().lower() == 'global':
                continue
            if fields.get('on', '').strip():
                continue
            target_raw = fields.get('target', '').strip()
            do_body = (fields.get('do') or '').strip()
            if not do_body:
                continue
            if target_raw == 'game.character.bone_pose' and script_version >= 3:
                pull_match = _PULL_CMD_RE.match(' '.join(do_body.split()))
                match_target = (fields.get('match.target') or '').strip()
                if pull_match and match_target:
                    targets = [t.strip() for t in re.split(r'[,\n]+', match_target) if t.strip()]
                    inline_opts = _parse_pull_options(pull_match.group(2) or '')
                    mode = (fields.get('pull.mode') or 'rotate').strip().lower()
                    if mode not in ('rotate', 'translate', 'both'):
                        mode = 'rotate'
                    pull_entry: dict[str, Any] = {
                        'id': name,
                        'interact': pull_match.group(1),
                        'matchTargets': targets,
                        'mode': mode,
                        'maxAngle': _parse_float_field(fields, 'pull.max_angle', 25.0),
                        'maxTranslate': _parse_float_field(fields, 'pull.max_translate', 0.05),
                        'weight': inline_opts.get('weight') or (fields.get('pull.weight') or '1').strip(),
                        'scale': inline_opts.get('scale') or (fields.get('pull.scale') or '1').strip(),
                        'priority': int(_parse_float_field(fields, 'priority', 0.0)),
                    }
                    when_guard = (fields.get('when') or '').strip()
                    if when_guard:
                        pull_entry['when'] = when_guard
                    bone_pull_rules.append(pull_entry)
                continue
            if not _is_valid_material_target(target_raw, sections):
                continue
            outer_guard = _combine_guards(
                fields.get('enabled', ''),
                fields.get('when', ''),
            )
            part_name = _normalize_part_name(fields.get('part', ''))
            for prop, expr, inner_guard in _parse_rule_do(do_body):
                guard = _combine_guards(outer_guard, inner_guard)
                entry = {
                    'property': prop, 'value': expr, 'part': part_name,
                }
                if guard:
                    entry['when'] = guard
                bindings.setdefault(target_raw, []).append(entry)

    if not derived and not bindings and not springs and not interacts and not bone_pull_rules:
        return {}
    # References can precede their declarations. Leave unresolved cycles unbound.
    order = TopologicalSorter({
        key: set(_VAR_RE.findall(expr)).intersection(derived) for key, expr in derived.items()
    })
    try:
        order.prepare()
    except CycleError:
        pass
    parameters = []
    while order.is_active():
        ready = order.get_ready()
        parameters.extend((key, derived[key]) for key in ready)
        order.done(*ready)
    vb: dict[str, Any] = {'parameters': parameters, 'materials': bindings}
    if springs:
        vb['springs'] = springs
    if interacts:
        vb['interacts'] = interacts
    if bone_pull_rules:
        vb['bonePullRules'] = bone_pull_rules
    return {'viewerBindings': vb}


def _csv_numbers(raw: str) -> list[int | float]:
    out: list[int | float] = []
    for piece in raw.split(','):
        piece = piece.strip()
        if not piece:
            continue
        try:
            out.append(int(piece))
        except ValueError:
            try:
                out.append(float(piece))
            except ValueError:
                pass
    return out


def _parse_bool_flag(raw: str | None, default: bool = False) -> bool:
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in ('1', 'true', 'yes')


def _parse_parameters_and_ui(
    sections: dict[str, dict[str, str]],
) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Parse ``[Parameter*]`` and ``[UI*]`` slider/checkbox control metadata."""
    param_by_var: dict[str, dict[str, Any]] = {}
    public_params: list[dict[str, Any]] = []
    ui_groups: dict[str, dict[str, Any]] = {}
    raw_ui_controls: list[dict[str, Any]] = []

    for section, fields in sections.items():
        if section.startswith('Parameter'):
            var = (fields.get('variable') or '').strip()
            if not var.startswith('$'):
                continue
            if 'value' in fields and 'default' not in fields:
                continue
            param_type = (fields.get('type') or '').strip().lower()
            default_val = _parse_scalar(fields['default']) if 'default' in fields else 0
            min_raw = (fields.get('ui.min') or fields.get('min') or '').strip()
            max_raw = (fields.get('ui.max') or fields.get('max') or '').strip()
            min_val = _parse_scalar(min_raw) if min_raw else None
            max_val = _parse_scalar(max_raw) if max_raw else None
            is_public = _parse_bool_flag(fields.get('public'), default=False)
            is_persist = _parse_bool_flag(fields.get('persist'), default=False)
            label = (fields.get('label') or '').strip()
            ui_type = (fields.get('ui.type') or '').strip().lower()
            meta = {
                'section': section,
                'variable': var,
                'type': param_type or 'float',
                'default': default_val,
                'min': min_val,
                'max': max_val,
                'minRaw': min_raw,
                'maxRaw': max_raw,
                'public': is_public,
                'persist': is_persist,
                'label': label,
                'uiType': ui_type,
            }
            folded = var.lstrip('$').casefold()
            param_by_var.setdefault(folded, meta)
            if is_public:
                public_params.append({
                    'section': section,
                    'variable': var,
                    'type': meta['type'],
                    'default': default_val,
                    'min': min_val,
                    'max': max_val,
                    'public': True,
                    'persist': is_persist,
                    'label': label,
                    'uiType': ui_type,
                })
        elif section.startswith('UI'):
            ui_kind = (fields.get('type') or '').strip().lower()
            if ui_kind == 'group':
                ui_groups[section] = {
                    'section': section,
                    'label': (fields.get('label') or '').strip(),
                    'expanded': _parse_bool_flag(fields.get('expanded'), default=True),
                }
            elif ui_kind in ('slider', 'checkbox'):
                var = (fields.get('variable') or '').strip()
                if not var.startswith('$'):
                    continue
                try:
                    order_val = int((fields.get('order') or '0').strip())
                except ValueError:
                    order_val = 0
                raw_ui_controls.append({
                    'section': section,
                    'type': ui_kind,
                    'variable': var,
                    'label': (fields.get('label') or '').strip(),
                    'parent': (fields.get('parent') or '').strip(),
                    'order': order_val,
                })

    raw_ui_controls.sort(key=lambda item: (item['order'], natural_key(item['section'])))
    ui_controls: list[dict[str, Any]] = []
    for ctrl in raw_ui_controls:
        folded = ctrl['variable'].lstrip('$').casefold()
        pmeta = param_by_var.get(folded)
        parent_group = ui_groups.get(ctrl['parent'])
        ui_controls.append({
            'section': ctrl['section'],
            'type': ctrl['type'],
            'variable': ctrl['variable'],
            'label': ctrl['label'] or (pmeta['label'] if pmeta else ''),
            'parent': ctrl['parent'],
            'groupLabel': parent_group['label'] if parent_group else '',
            'order': ctrl['order'],
            'valueType': pmeta['type'] if pmeta else ('bool' if ctrl['type'] == 'checkbox' else 'float'),
            'default': pmeta['default'] if pmeta else 0,
            'min': pmeta['min'] if pmeta else (0 if ctrl['type'] == 'checkbox' else None),
            'max': pmeta['max'] if pmeta else (1 if ctrl['type'] == 'checkbox' else None),
        })
    return param_by_var, public_params, ui_controls



def _csv_ints(raw: str) -> list[int]:
    out = []
    for piece in raw.split(','):
        piece = piece.strip()
        if not piece:
            continue
        try:
            out.append(int(piece))
        except ValueError:
            pass
    return out


def _extract_actor(
    materials: dict,
    material_payloads: dict,
    replaces: dict,
    renders: dict | None = None,
    pkg_dir: Path | None = None,
) -> str:
    for payload in material_payloads.values():
        m = re.search(r'source=assets/beyond/arts/entity/actor/[^/]+/([^/]+)/', payload or '', re.I)
        if m:
            return m.group(1).lower()
    for mat in materials.values():
        m = re.search(
            r'assets/beyond/arts/entity/actor/[^/]+/([^/]+)/',
            mat.get('sourcePath') or '',
            re.I,
        )
        if m:
            return m.group(1).lower()
    for rep in replaces.values():
        m = re.search(
            r'assets/beyond/arts/entity/actor/[^/]+/([^/]+)/',
            rep.get('targetPath') or '',
            re.I,
        )
        if m:
            return m.group(1).lower()
        m2 = re.match(r'^S_actor_([a-z0-9]+)_', rep.get('targetAsset') or '', re.I)
        if m2:
            return m2.group(1).lower()
    for ren in (renders or {}).values():
        m = re.match(r'^S_actor_(?:lod_)?([a-z0-9]+)_', ren.get('asset') or '', re.I)
        if m:
            return m.group(1).lower()
    if pkg_dir is not None:
        m = re.match(
            r'^chr_\d+_([a-z0-9]+?)(?:ink|unmasked|past)?(?:_postmodel)?(?:\.eff)?$',
            pkg_dir.name,
            re.I,
        )
        if m:
            return m.group(1).lower()
    return ''


def _parse_vec_csv(raw: str, expected: int) -> list[float] | None:
    parts = [p.strip() for p in raw.split(',')]
    if len(parts) < expected:
        return None
    try:
        return [float(parts[i]) for i in range(expected)]
    except ValueError:
        return None


# Line-oriented like the upstream reader (``eiem_format``), which visits the
# payload line by line and lets a later record replace an earlier one.
_EFF_MATERIAL_IMPORT_RE = re.compile(r'^;(EFF_MATERIAL_IMPORT(?:_ZLIB)?)=(.*)$', re.M)


def parse_eff_material_import(payload: str) -> dict[str, Any] | None:
    """Decode the ``;EFF_MATERIAL_IMPORT`` author record embedded in an EFFMAT payload.

    ``EFF_Blender`` < 0.50.43 stores the Unity JSON snapshot as plain text
    (``;EFF_MATERIAL_IMPORT={...}``); 0.50.43+ stores it as
    ``;EFF_MATERIAL_IMPORT_ZLIB=<base64(zlib(JSON))>``. Returns the decoded
    document, or ``None`` when no record is present or it cannot be decoded.
    """
    match = None
    for match in _EFF_MATERIAL_IMPORT_RE.finditer(payload):
        pass
    if match is None:
        return None
    raw = match.group(2)
    try:
        if match.group(1) == 'EFF_MATERIAL_IMPORT_ZLIB':
            raw = zlib.decompress(base64.b64decode(raw, validate=True)).decode('utf-8')
        doc = json.loads(raw)
    except (ValueError, zlib.error):
        return None
    return doc if isinstance(doc, dict) else None


def _material_feature_diagnostics(
    *,
    floats: dict[str, float],
    colors: dict[str, list[float]],
    keywords: list[str],
    effmat_textures: dict[str, str],
    baseline_floats: set[str],
    baseline_colors: set[str],
    baseline_textures: dict[str, str],
    text_floats: set[str],
    text_colors: set[str],
    text_textures: set[str],
    is_override: bool,
    ini_bindings: dict[str, str],
    ini_floats: set[str],
) -> list[dict[str, Any]]:
    """Describe the authored gate state of viewer-visible material features.

    ``origin`` separates values inherited from the embedded Unity baseline or
    official material text (source) from explicit EFFMAT/INI edits (custom).
    A gate that is absent from both snapshots is ``unknown`` rather than
    silently treated as enabled.
    """
    def origin_of(keys: tuple[str, ...]) -> str:
        source = False
        for key in keys:
            if key in ini_floats or key in ini_bindings:
                return 'custom'
            if key in text_floats or key in text_colors or key in text_textures:
                if is_override:
                    return 'custom'
                source = True
            elif key in baseline_floats or key in baseline_colors or key in baseline_textures:
                source = True
        return 'source' if source else 'unknown'

    def map_slot(slot: str) -> str:
        return ini_bindings.get(slot, effmat_textures.get(slot, baseline_textures.get(slot, '')))

    features: list[dict[str, Any]] = []

    # Iridescent specular: the authored mode only has an effect through the
    # coloured specular ramp, so both gates and the ramp texture must be live.
    spec_ramp_gate = floats.get('_UseSpecRampMap')
    spec_ramp_map = map_slot('_SpecRampMap')
    iridescent = floats.get('_SpecRampIridescentMode')
    if iridescent is None:
        iridescent_state, iridescent_reason = 'unknown', 'gateAbsent'
        iridescent_origin = 'unknown'
    elif iridescent <= 0.5:
        iridescent_state, iridescent_reason = 'disabled', 'gateOff'
        iridescent_origin = origin_of(('_SpecRampIridescentMode',))
    elif spec_ramp_gate is not None and spec_ramp_gate <= 0.5:
        iridescent_state, iridescent_reason = 'disabled', 'specRampOff'
        iridescent_origin = origin_of(('_SpecRampIridescentMode', '_UseSpecRampMap'))
    elif spec_ramp_gate is None:
        iridescent_state, iridescent_reason = 'unknown', 'specRampGateAbsent'
        iridescent_origin = origin_of(('_SpecRampIridescentMode',))
    elif not spec_ramp_map:
        iridescent_state, iridescent_reason = 'unknown', 'missingMap'
        iridescent_origin = origin_of(('_SpecRampIridescentMode', '_UseSpecRampMap', '_SpecRampMap'))
    else:
        iridescent_state, iridescent_reason = 'enabled', ''
        iridescent_origin = origin_of(('_SpecRampIridescentMode', '_UseSpecRampMap', '_SpecRampMap'))
    features.append({
        'id': 'iridescent',
        'state': iridescent_state,
        'origin': iridescent_origin,
        'reason': iridescent_reason,
        'values': {
            'mode': iridescent,
            'specRamp': spec_ramp_gate,
            'map': spec_ramp_map,
        },
    })

    # Clear coat: gate on _ClearCoat. The mask is optional; its absence does
    # not turn an authored coat off.
    coat = floats.get('_ClearCoat')
    coat_mask = map_slot('_ClearCoatMask')
    if coat is None:
        coat_state, coat_reason = 'unknown', 'gateAbsent'
    elif coat <= 0.5:
        coat_state, coat_reason = 'disabled', 'gateOff'
    else:
        coat_state, coat_reason = 'enabled', ''
    features.append({
        'id': 'clearCoat',
        'state': coat_state,
        'origin': origin_of(('_ClearCoat', '_ClearCoatMask')),
        'reason': coat_reason,
        'values': {
            'smoothness': floats.get('_ClearCoatSmoothness'),
            'metallic': floats.get('_ClearCoatMetallic'),
            'normalMode': floats.get('_ClearCoatNormalMode'),
            'color': colors.get('_ClearCoatColor'),
            'mask': coat_mask,
        },
    })

    # Coloured specular ramp: _UseSpecRampMap is the gate; a texture reference
    # alone must never re-enable a material whose author disabled it.
    if spec_ramp_gate is None:
        ramp_state, ramp_reason = 'unknown', 'gateAbsent'
    elif spec_ramp_gate <= 0.5:
        ramp_state, ramp_reason = 'disabled', 'gateOff'
    elif not spec_ramp_map:
        ramp_state, ramp_reason = 'unknown', 'missingMap'
    else:
        ramp_state, ramp_reason = 'enabled', ''
    features.append({
        'id': 'specRamp',
        'state': ramp_state,
        'origin': origin_of(('_UseSpecRampMap', '_SpecRampMap')),
        'reason': ramp_reason,
        'values': {'iridescentMode': iridescent, 'map': spec_ramp_map},
    })

    # Silk stockings use the authored _SilkStockings switch only. Deployed
    # official materials also carry the legacy _Pantyhose flag; report it but
    # never treat it as the preview gate.
    silk = floats.get('_SilkStockings')
    pantyhose = floats.get('_Pantyhose')
    if silk is None:
        silk_state = 'unknown'
        silk_reason = 'legacyPantyhose' if (pantyhose or 0) > 0.5 else 'gateAbsent'
    elif silk <= 0.5:
        silk_state, silk_reason = 'disabled', 'gateOff'
    else:
        silk_state, silk_reason = 'enabled', ''
    features.append({
        'id': 'silkStockings',
        'state': silk_state,
        'origin': origin_of(('_SilkStockings',)),
        'reason': silk_reason,
        'values': {
            'min': floats.get('_SilkStockingsMinAffect', floats.get('_SilkStocingsMinAffect')),
            'max': floats.get('_SilkStockingsMaxAffect', floats.get('_SilkStocingsMaxAffect')),
            'legacyPantyhose': pantyhose,
        },
    })

    # MatCap: only the authored switch counts; the map is required.
    matcap_gate = floats.get('_UseMatcap')
    matcap_map = map_slot('_MatcapTex')
    if matcap_gate is None:
        matcap_state, matcap_reason = 'unknown', 'gateAbsent'
    elif matcap_gate <= 0.5:
        matcap_state, matcap_reason = 'disabled', 'gateOff'
    elif not matcap_map:
        matcap_state, matcap_reason = 'unknown', 'missingMap'
    else:
        matcap_state, matcap_reason = 'enabled', ''
    features.append({
        'id': 'matcap',
        'state': matcap_state,
        'origin': origin_of(('_UseMatcap', '_MatcapTex')),
        'reason': matcap_reason,
        'values': {'map': matcap_map, 'color': colors.get('_MatcapColor')},
    })

    # Original emission map: _UseEmission strictly gates it. A white emission
    # texture (e.g. official face materials) must stay dark when the switch is
    # off. Keyword-only evidence is reported as undetermined provenance.
    emission_gate = floats.get('_UseEmission')
    emission_map = map_slot('_EmissionMap')
    emission_keyword = any('EMISSION' in kw.upper() for kw in keywords)
    if emission_gate is None:
        if emission_keyword and emission_map:
            emission_state, emission_reason = 'unknown', 'keywordInferred'
        else:
            emission_state, emission_reason = 'unknown', 'gateAbsent'
        emission_origin = 'unknown'
    elif emission_gate <= 0.5:
        emission_state, emission_reason = 'disabled', 'gateOff'
        emission_origin = origin_of(('_UseEmission',))
    elif not emission_map:
        emission_state, emission_reason = 'unknown', 'missingMap'
        emission_origin = origin_of(('_UseEmission',))
    else:
        emission_state, emission_reason = 'enabled', ''
        emission_origin = origin_of(('_UseEmission', '_EmissionMap'))
    features.append({
        'id': 'emission',
        'state': emission_state,
        'origin': emission_origin,
        'reason': emission_reason,
        'values': {
            'brightness': floats.get('_EmissionBrightness'),
            'color': colors.get('_EmissionColor'),
            'map': emission_map,
        },
    })
    return features


def extract_material_props(
    material_payloads: dict[str, str],
    material_bindings: dict[str, dict[str, str]] | None = None,
    *,
    material_sections: dict[str, dict[str, str]] | None = None,
    parsed_imports: dict[str, dict[str, Any] | None] | None = None,
) -> dict[str, dict[str, Any]]:
    """Decode EFFMAT text and embedded Unity JSON dumps into viewer shader properties."""
    out: dict[str, dict[str, Any]] = {}
    for mat_key in dict.fromkeys([*material_payloads, *(material_bindings or {})]):
        payload = material_payloads.get(mat_key, '')
        if not payload and not material_bindings:
            continue
        props: dict[str, Any] = {}
        keywords: list[str] = []
        floats: dict[str, float] = {}
        colors: dict[str, list[float]] = {}
        tex_scales: dict[str, list[float]] = {}
        tex_offsets: dict[str, list[float]] = {}
        effmat_textures: dict[str, str] = {}
        baseline_floats: set[str] = set()
        baseline_colors: set[str] = set()
        baseline_textures: dict[str, str] = {}
        text_floats: set[str] = set()
        text_colors: set[str] = set()
        text_textures: set[str] = set()
        ini_bindings = (material_bindings or {}).get(mat_key) or {}

        # 1. Embedded Unity JSON dump (vanilla pre-edit baseline in author .effres
        #    and official .mat files) — loaded first so explicit EFFMAT mod edits
        #    below (e.g. float._UseEmission=1/0, value4._EmissionColor,
        #    keyword._EMISSION=0/1) override the vanilla snapshot rather than
        #    getting clobbered by it.
        if parsed_imports is not None and mat_key in parsed_imports:
            doc = parsed_imports[mat_key]
        else:
            doc = parse_eff_material_import(payload)
            if parsed_imports is not None:
                parsed_imports[mat_key] = doc
        if doc:
            try:
                val = doc.get('value') or {}
                keywords = [kw for kw in (val.get('m_ValidKeywords') or []) if isinstance(kw, str)]
                saved = val.get('m_SavedProperties') or {}
                for row in saved.get('m_Floats') or []:
                    if isinstance(row, dict) and isinstance(row.get('first'), str):
                        try:
                            floats[row['first']] = float(row.get('second'))
                            baseline_floats.add(row['first'])
                        except (TypeError, ValueError):
                            pass
                for row in saved.get('m_TexEnvs') or []:
                    if isinstance(row, dict) and isinstance(row.get('first'), str):
                        second = row.get('second') if isinstance(row.get('second'), dict) else {}
                        texture = second.get('m_Texture') if isinstance(second.get('m_Texture'), dict) else {}
                        name = ''
                        if texture.get('m_FileID') or texture.get('m_PathID'):
                            name = str(row['first'])
                        baseline_textures[row['first']] = name
                converted_textures = doc.get('textures')
                if isinstance(converted_textures, dict):
                    for slot, entry in converted_textures.items():
                        if not isinstance(slot, str):
                            continue
                        imported = ''
                        if isinstance(entry, dict):
                            imported = str(entry.get('importedFile') or '')
                        baseline_textures[slot] = imported.rsplit('/', 1)[-1].rsplit('\\', 1)[-1]
                for row in saved.get('m_Colors') or []:
                    if (
                        isinstance(row, dict)
                        and isinstance(row.get('first'), str)
                        and isinstance(row.get('second'), dict)
                    ):
                        c = row['second']
                        baseline_colors.add(row['first'])
                        colors[row['first']] = [
                            float(c.get('r', 1)),
                            float(c.get('g', 1)),
                            float(c.get('b', 1)),
                            float(c.get('a', 1)),
                        ]
            except (ValueError, TypeError):
                pass

        # 2. Plain-text EFFMAT explicit key=value edits override the JSON baseline.
        is_override = doc is not None
        for raw_line in payload.splitlines():
            line = raw_line.strip()
            if not line or line.startswith((';', '#')) or '=' not in line:
                continue
            k, v = line.split('=', 1)
            k = k.strip()
            v = v.strip()
            if k == 'overrides':
                is_override = v.casefold() in ('true', '1')
            elif k == 'name':
                props['name'] = v
            elif k == 'source':
                props['source'] = v
            elif k == 'render_queue':
                try:
                    props['renderQueue'] = int(v)
                except ValueError:
                    pass
            elif k.startswith('float.'):
                try:
                    floats[k[6:]] = float(v)
                    text_floats.add(k[6:])
                except ValueError:
                    pass
            elif k.startswith('value4.'):
                vec = _parse_vec_csv(v, 4)
                if vec is not None:
                    colors[k[7:]] = vec
                    text_colors.add(k[7:])
            elif k.startswith('color.'):
                vec = _parse_vec_csv(v, 4)
                if vec is not None:
                    colors[k[6:]] = vec
                    text_colors.add(k[6:])
            elif k.startswith('keyword.'):
                kw_name = k[8:].strip()
                if kw_name:
                    enabled = v.lower() not in ('0', 'false', 'off', 'no')
                    if enabled:
                        if kw_name not in keywords:
                            keywords.append(kw_name)
                    else:
                        keywords = [kw for kw in keywords if kw != kw_name]
            elif k.startswith('texture_scale.'):
                vec = _parse_vec_csv(v, 2)
                if vec is not None:
                    tex_scales[k[14:]] = vec
            elif k.startswith('texture_offset.'):
                vec = _parse_vec_csv(v, 2)
                if vec is not None:
                    tex_offsets[k[15:]] = vec
            elif k.startswith('texture.'):
                effmat_textures[k[8:]] = v
                text_textures.add(k[8:])

        # INI values may be explicit user edits or copied official defaults.
        # Preserve provenance when they merely repeat a baseline scalar.
        ini_floats: set[str] = set()
        for key, value in (material_sections or {}).get(mat_key, {}).items():
            if not key.startswith('float.'):
                continue
            name = key[6:]
            try:
                scalar = float(value)
            except ValueError:
                continue
            if not math.isfinite(scalar):
                continue
            if name not in floats or not math.isclose(scalar, floats[name], rel_tol=1e-6):
                ini_floats.add(name)
            floats[name] = scalar

        if keywords:
            props['keywords'] = keywords
        if effmat_textures:
            props['effmatTextures'] = effmat_textures

        if '_EnableOIT' in floats:
            props['shaderFamily'] = 'surface'
        elif '_SplitNormalMap' in tex_scales or '_LineMap' in effmat_textures:
            props['shaderFamily'] = 'hair'
        elif '_SDFLightmap' in tex_scales:
            props['shaderFamily'] = 'skin'
        elif (
            '_MainTex' in effmat_textures
            and '_ProcedureAlpha' in floats
            and '_DisturbTex1' in effmat_textures
        ):
            props['shaderFamily'] = 'mesh-effect'
            props['meshEffect'] = {
                'floats': floats,
                'colors': colors,
                'scales': tex_scales,
                'offsets': tex_offsets,
            }
        if '_UseCharacterFur' in floats:
            props['characterFur'] = floats['_UseCharacterFur'] > 0.5

        if '_AlphaClipThreshold' in floats:
            props['cutoff'] = floats['_AlphaClipThreshold']
        elif '_Cutoff' in floats:
            props['cutoff'] = floats['_Cutoff']

        if '_AlphaClip' in floats or '_EnableAlphaTest' in floats:
            props['alphaClip'] = (
                max(floats.get('_AlphaClip', 0), floats.get('_EnableAlphaTest', 0)) > 0.5
            )
        if any('ALPHATEST' in kw.upper() for kw in keywords):
            props['alphaClip'] = True

        if '_BlendMode' in floats:
            props['blendMode'] = int(round(floats['_BlendMode']))
        if '_SrcBlend' in floats:
            props['srcBlend'] = int(round(floats['_SrcBlend']))
        if '_DstBlend' in floats:
            props['dstBlend'] = int(round(floats['_DstBlend']))
        if '_AlphaPremultiply' in floats:
            props['alphaPremultiply'] = floats['_AlphaPremultiply'] > 0.5
        if '_Cull' in floats:
            props['cull'] = int(round(floats['_Cull']))
        if '_ZWrite' in floats:
            props['depthWrite'] = floats['_ZWrite'] > 0.5
        if '_ZTest' in floats:
            props['zTest'] = int(round(floats['_ZTest']))
        if '_PreZStencilRefOption' in floats:
            props['preZStencilRef'] = int(round(floats['_PreZStencilRefOption']))
        if '_HairStencilRef' in floats:
            props['hairStencilRef'] = int(round(floats['_HairStencilRef']))
        if '_DrawUnderBrow' in floats:
            props['drawUnderBrow'] = floats['_DrawUnderBrow'] > 0.5
        if '_QueueOffset' in floats:
            props['queueOffset'] = int(round(floats['_QueueOffset']))
        if '_TransparentSortPriority' in floats:
            props['transparentSortPriority'] = int(round(floats['_TransparentSortPriority']))
        if '_ShadowOverIris' in floats:
            props['shadowOverIris'] = int(round(floats['_ShadowOverIris']))
        if '_DisableDrawUnderHair' in floats:
            props['disableDrawUnderHair'] = floats['_DisableDrawUnderHair'] > 0.5
        if '_EnablePreDepthPass' in floats:
            props['enablePreDepthPass'] = floats['_EnablePreDepthPass'] > 0.5

        # Metallic/smoothness without a packed metallic-gloss texture. The
        # conversion pipeline can disable _UseMetallicGlossMap while leaving
        # the authored scalar values in place; the preview must honour them.
        if '_UseMetallicGlossMap' in floats:
            props['useMetallicGloss'] = floats['_UseMetallicGlossMap'] > 0.5
        if '_Smoothness' in floats:
            props['smoothness'] = floats['_Smoothness']
        elif '_Glossiness' in floats:
            props['smoothness'] = floats['_Glossiness']
        if '_ClearCoat' in floats:
            props['clearCoat'] = floats['_ClearCoat'] > 0.5
        if '_ClearCoatSmoothness' in floats:
            props['clearCoatSmoothness'] = floats['_ClearCoatSmoothness']
        if '_ClearCoatMetallic' in floats:
            props['clearCoatMetallic'] = floats['_ClearCoatMetallic']
        if '_ClearCoatNormalMode' in floats:
            props['clearCoatNormalMode'] = floats['_ClearCoatNormalMode']
        if '_ClearCoatColor' in colors:
            props['clearCoatColor'] = colors['_ClearCoatColor']

        surface_explicit = '_Surface' in floats or '_SurfaceType' in floats
        surface_transparent = (
            floats.get('_Surface', 0.0) > 0.5 or floats.get('_SurfaceType', 0.0) > 0.5
        )
        blend_dst_transparent = '_DstBlend' in floats and floats['_DstBlend'] > 0.5
        blend_alpha_keyword = any(
            'ALPHABLEND' in kw.upper() or 'TRANSPARENT' in kw.upper() for kw in keywords
        )
        if (
            surface_transparent
            or (
                floats.get('_BlendMode', 0.0) >= 3.5
                and (blend_dst_transparent or not surface_explicit)
            )
            or (floats.get('_SrcBlend', 1.0) == 5.0 and floats.get('_DstBlend', 0.0) == 10.0)
            or blend_alpha_keyword
        ):
            props['transparent'] = True

        mat_id_text = f"{mat_key} {props.get('name', '')} {props.get('source', '')}".lower()
        use_gray_alpha = floats.get('_UseGrayAsAlpha', 0.0) > 0.5
        if '_UseGrayAsAlpha' in floats:
            props['useGrayAsAlpha'] = use_gray_alpha
        if (
            '_ShadowOverIris' in floats
            or use_gray_alpha
            or re.search(r'(?:eyeshadow|eyewhiteshadow|hairshadow|clothshadow)', mat_id_text)
        ):
            props['isShadowOverlay'] = True

        if '_BaseColor' in colors:
            props['baseColor'] = colors['_BaseColor']
        if '_AvatarCustomizeEnable' in floats:
            props['avatarCustomize'] = floats['_AvatarCustomizeEnable'] > 0.5
        for src_k, dst_k in (
            ('_CustomizeBaseColor', 'customizeBaseColor'),
            ('_CustomizeBaseTintColor', 'customizeBaseTintColor'),
            ('_CustomizeAddTintColor', 'customizeAddTintColor'),
            ('_HairBaseTintColor', 'hairBaseTintColor'),
            ('_HairAddTintColor', 'hairAddTintColor'),
        ):
            if src_k in colors:
                props[dst_k] = colors[src_k]

        # Gate emission strictly on _UseEmission when present (avoids face whiteout).
        if '_UseEmission' in floats:
            props['useEmission'] = floats['_UseEmission'] > 0.5
        elif any('EMISSION' in kw.upper() for kw in keywords):
            props['useEmission'] = True
        else:
            props['useEmission'] = False

        if '_EmissionColor' in colors:
            props['emissionColor'] = colors['_EmissionColor']
        if '_EmissionBrightness' in floats:
            props['emissionBrightness'] = floats['_EmissionBrightness']

        bool_map = (
            ('_UseDiffRampMap', 'useDiffRamp'),
            ('_UseSpecRampMap', 'useSpecRamp'),
            ('_UseShadowLutTex', 'useShadowLut'),
            ('_UseSDFLightmap', 'useSdf'),
            ('_UseLineMap', 'useLineMap'),
            ('_UseMatcap', 'useMatcap'),
            ('_SilkStockings', 'silkStockings'),
            ('_FurDyeEnable', 'furDyeEnable'),
            ('_FurDirMapEnable', 'furDirMapEnable'),
            ('_EnableOutline', 'enableOutline'),
            ('_EnableOutlineMask', 'enableOutlineMask'),
            ('_OutlineTransparent', 'outlineTransparent'),
            ('_EyeHighLight', 'eyeHighlight'),
        )
        for src_k, dst_k in bool_map:
            if src_k in floats:
                props[dst_k] = floats[src_k] > 0.5

        float_map = (
            ('_ShadowColorBrightness', 'shadowBrightness'),
            ('_ShadowColorSaturation', 'shadowSaturation'),
            ('_Specular', 'specular'),
            ('_SpecRampIridescentMode', 'specRampIridescence'),
            ('_MatcapNormalScale', 'eyeMatcapScale'),
            ('_SilkStockingsMinAffect', 'stockingMin'),
            ('_SilkStockingsMaxAffect', 'stockingMax'),
            ('_SilkStockingsSpecularInt', 'stockingSpecular'),
            ('_SilkStockingsSpecularFalloff', 'stockingFalloff'),
            ('_Metallic', 'metallic'),
            ('_BumpScale', 'bumpScale'),
            ('_Anisotropy', 'anisotropy'),
            ('_AnisotropyIntensity', 'anisotropyIntensity'),
            ('_AnisotropyValue', 'anisotropyValue'),
            ('_AnisotropyValue2', 'anisotropyValue2'),
            ('_AnisotropyRange2', 'anisotropyRange2'),
            ('_AnisotropyDirX', 'anisotropyDirectionX'),
            ('_AnisotropyEdgeFade', 'anisotropyEdgeFade'),
            ('_SpecBumpScale', 'specBumpScale'),
            ('_LineAmount', 'lineAmount'),
            ('_LineValue', 'lineValue'),
            ('_LineIntensity', 'lineIntensity'),
            ('_LineRange', 'lineRange'),
            ('_LineSaturation', 'lineSaturation'),
            ('_FurDyeIntensity', 'furDyeIntensity'),
            ('_OutlineWidth', 'outlineWidth'),
            ('_OutlineColorBrightness', 'outlineBrightness'),
            ('_OutlineColorSaturation', 'outlineSaturation'),
            ('_OutlineOffsetZ', 'outlineOffsetZ'),
        )
        for src_k, dst_k in float_map:
            if src_k in floats:
                props[dst_k] = floats[src_k]

        if '_LineMap' in tex_scales:
            props['lineMapScale'] = tex_scales['_LineMap']
        if '_LineMap' in tex_offsets:
            props['lineMapOffset'] = tex_offsets['_LineMap']
        if '_AnisotropyColor2' in colors:
            props['anisotropyColor2'] = colors['_AnisotropyColor2']

        if '_SDFRimColor' in colors:
            props['sdfRimColor'] = colors['_SDFRimColor']
        if '_SilkStockingsColor' in colors:
            props['stockingColor'] = colors['_SilkStockingsColor']
        if '_SilkStockingsDryColor' in colors:
            props['stockingDryColor'] = colors['_SilkStockingsDryColor']
        if '_MatcapColor' in colors:
            props['eyeMatcapColor'] = colors['_MatcapColor']
        if '_EyeHighLightColor' in colors:
            props['eyeHighlightColor'] = colors['_EyeHighLightColor']
        if '_EyeScatteringColor' in colors:
            props['eyeScatteringColor'] = colors['_EyeScatteringColor']

        props['featureDiagnostics'] = _material_feature_diagnostics(
            floats=floats,
            colors=colors,
            keywords=keywords,
            effmat_textures=effmat_textures,
            baseline_floats=baseline_floats,
            baseline_colors=baseline_colors,
            baseline_textures=baseline_textures,
            text_floats=text_floats,
            text_colors=text_colors,
            text_textures=text_textures,
            is_override=is_override,
            ini_bindings=ini_bindings,
            ini_floats=ini_floats,
        )
        out[mat_key] = props
    return out


_extract_material_props = extract_material_props


def _build_switch_groups(
    constants: dict,
    key_switches: list[dict],
    parts: dict,
    state_ini: dict | None,
    *,
    param_meta: dict[str, dict[str, Any]] | None = None,
    ui_controls: list[dict[str, Any]] | None = None,
    slider_only_vars: set[str] | None = None,
) -> list[dict]:
    """Group switch variables from KeySwitch sections, Constants, Parameters, and Part expressions."""
    param_meta = param_meta or {}
    slider_only_vars = slider_only_vars or set()
    ui_by_var: dict[str, dict[str, Any]] = {}
    for ctrl in ui_controls or ():
        folded = (ctrl.get('variable') or '').lstrip('$').casefold()
        if folded:
            ui_by_var.setdefault(folded, ctrl)

    by_var: dict[str, dict] = {}
    for var_raw, info in constants.items():
        var = var_raw.lstrip('$')
        folded = var.casefold()
        if folded in slider_only_vars:
            continue
        default_val = info.get('value', 0)
        current_val = default_val
        if state_ini and var_raw in state_ini:
            try:
                current_val = int(state_ini[var_raw])
            except ValueError:
                pass
        pmeta = param_meta.get(folded)
        umeta = ui_by_var.get(folded)
        label = (
            (umeta['label'] if umeta and umeta.get('label') else '')
            or (pmeta['label'] if pmeta and pmeta.get('label') else '')
            or var
        )
        ctrl_type = 'cycle'
        values: list[int | float] = [default_val]
        is_checkbox = (umeta and umeta.get('type') == 'checkbox') or (
            pmeta and pmeta.get('type') == 'bool'
        )
        if is_checkbox:
            ctrl_type = 'checkbox'
            values = sorted({0, 1, default_val})
        elif (
            pmeta
            and pmeta.get('type') == 'int'
            and isinstance(pmeta.get('min'), int)
            and isinstance(pmeta.get('max'), int)
            and 0 < (pmeta['max'] - pmeta['min']) <= 10
        ):
            values = sorted({*range(pmeta['min'], pmeta['max'] + 1), default_val})
        by_var[var] = {
            'variable': f'${var}',
            'name': var,
            'label': label,
            'key': '',
            'type': ctrl_type,
            'defaultValue': default_val,
            'currentValue': current_val,
            'values': values,
            'valuePartCounts': {},
        }

    for ks in key_switches:
        var = (ks.get('variable') or '').lstrip('$')
        if not var:
            continue
        entry = by_var.setdefault(
            var,
            {
                'variable': f'${var}',
                'name': var,
                'label': var,
                'key': '',
                'type': ks.get('type') or 'cycle',
                'defaultValue': 0,
                'currentValue': 0,
                'values': [0, 1],
                'valuePartCounts': {},
            },
        )
        if ks.get('label'):
            entry['label'] = ks['label']
        if ks.get('key'):
            entry['key'] = ks['key']
        vals = list(entry['values'])
        for v in ks.get('values') or []:
            if v not in vals:
                vals.append(v)
        entry['values'] = sorted(vals) if all(isinstance(v, (int, float)) for v in vals) else vals

    for pinfo in parts.values():
        vis = pinfo.get('visible') or ''
        for vm in _VAR_EQ_RE.finditer(vis):
            var, val_s = vm.group(1), vm.group(2)
            if var.casefold() in slider_only_vars:
                continue
            try:
                val = int(val_s)
            except ValueError:
                continue
            entry = by_var.setdefault(
                var,
                {
                    'variable': f'${var}',
                    'name': var,
                    'label': var,
                    'key': '',
                    'type': 'cycle',
                    'defaultValue': 0,
                    'currentValue': 0,
                    'values': [0, 1],
                    'valuePartCounts': {},
                },
            )
            if val not in entry['values']:
                entry['values'].append(val)
                entry['values'] = sorted(entry['values'])
            counts = entry['valuePartCounts']
            counts[str(val)] = counts.get(str(val), 0) + 1

    groups = list(by_var.values())
    groups.sort(key=lambda g: natural_key(g.get('label') or g.get('name') or ''))
    return groups


def _build_part_groups(parts: dict, replaces: dict) -> list[dict]:
    part_to_group: dict[str, tuple[str, str]] = {}
    for rep_key, rep in replaces.items():
        glabel = friendly_component_label(rep.get('targetAsset') or '', rep_key)
        for p in rep.get('parts') or []:
            pname = re.sub(r'^Part', '', p.strip())
            part_to_group[pname] = (rep_key, glabel)

    grouped: dict[str, dict] = {}
    for pname in parts:
        gkey, glabel = part_to_group.get(pname, ('other', 'Other Parts'))
        grp = grouped.setdefault(gkey, {'key': gkey, 'label': glabel, 'parts': []})
        entry: dict[str, Any] = {
            'name': pname,
            'displayName': friendly_part_name(pname),
        }
        if 'defaultVisible' in parts[pname]:
            entry['defaultVisible'] = parts[pname]['defaultVisible']
        grp['parts'].append(entry)
    return list(grouped.values())


def resolve_package_ini(pkg_dir: Path) -> Path | None:
    """Locate the package INI at the package root.

    Library-archived packages keep their INI disabled as ``mod.ini.off`` until
    activation renames it back, so both names are accepted.
    """
    live = pkg_dir / 'mod.ini'
    if live.is_file():
        return live
    off = pkg_dir / 'mod.ini.off'
    if off.is_file():
        return off
    return None


def _auto_cloth_config(pkg_dir: Path):
    path = pkg_dir / 'studio_autocloth.json'
    if path.is_file():
        try:
            cfg = json.loads(path.read_text(encoding='utf8'))
            if (isinstance(cfg, dict) and cfg.get('version') == 1
                    and isinstance(cfg.get('physicsParams'), dict)
                    and isinstance(cfg.get('colliders'), list) and isinstance(cfg.get('layers'), list)):
                return cfg
        except (OSError, ValueError):
            pass
    return None


def describe_package(
    pkg_dir: Path,
    *,
    parsed_imports: dict[str, dict[str, Any] | None] | None = None,
) -> dict[str, Any]:
    """Parse an EFF Format-3 or unpacked official `.eff` package into a viewer model."""
    pkg_dir = Path(pkg_dir).resolve()
    ini_path = resolve_package_ini(pkg_dir)
    if ini_path is None:
        raise FileNotFoundError(f'mod.ini not found in {pkg_dir}')
    sections = parse_package_ini(ini_path)

    mod = sections.get('Mod', {})
    textures = {}
    materials = {}
    meshes = {}
    skeletons = {}
    renders = {}
    parts: dict[str, dict[str, Any]] = {}
    replaces = {}
    key_switches = []
    shape_controls = []

    for section, fields in sections.items():
        if section.startswith('Texture'):
            textures[section] = {
                'dds': fields.get('dds', ''),
                'path': fields.get('path', ''),
                'linear': fields.get('linear', 'true').lower() not in ('false', '0'),
                'filter': fields.get('filter', ''),
                'wrap': fields.get('wrap', ''),
                'aniso': fields.get('aniso', ''),
                'mipBias': fields.get('mip_bias', ''),
                'sourceAsset': fields.get('source.asset', ''),
            }
        elif section.startswith('Material'):
            bindings = {
                k[len('texture.') :]: v
                for k, v in fields.items()
                if k.startswith('texture.')
            }
            materials[section] = {
                'path': fields.get('path', ''),
                'sourcePath': fields.get('source.path', ''),
                'textureBindings': bindings,
            }
        elif section.startswith('Mesh'):
            meshes[section] = {'path': fields.get('path', '')}
        elif section.startswith('Skeleton'):
            skeletons[section] = {'path': fields.get('path', '')}
        elif section.startswith('Render'):
            mat_slots = []
            for idx in range(16):
                mk = fields.get(f'material.{idx}')
                if not mk:
                    break
                mat_slots.append(mk)
            renders[section] = {
                'asset': fields.get('asset', ''),
                'mesh': fields.get('mesh', ''),
                'material': fields.get('material.0', ''),
                'materials': mat_slots,
            }
        elif section.startswith('Part'):
            parts[section[len('Part') :]] = {
                'mesh': fields.get('mesh', ''),
                'visible': fields.get('visible', ''),
                'materialSlot': fields.get('material_slot', ''),
                'shapeBindings': {k[6:]: v for k, v in fields.items() if k.startswith('shape.')},
                'material': fields.get('material', ''),
            }
        elif section.startswith('Replace'):
            replaces[section[len('Replace') :]] = {
                'targetAsset': fields.get('target.asset', ''),
                'targetPath': fields.get('target.path', ''),
                'parts': [p.strip() for p in fields.get('parts', '').split(',') if p.strip()],
                'handling': fields.get('handling', ''),
            }
        elif section.startswith('Key') and any(k.startswith('$') for k in fields):
            variable = ''
            values: list[int | float] = []
            for key, value in fields.items():
                if key.startswith('$'):
                    variable = key
                    values = _csv_numbers(value)
            key_switches.append(
                {
                    'section': section,
                    'key': fields.get('key', ''),
                    'type': fields.get('type', 'cycle'),
                    'variable': variable,
                    'values': values,
                    'label': fields.get('label', ''),
                }
            )
        elif section.startswith('ShapeControl') or re.fullmatch(r'Control\d+', section):
            shape_controls.append(
                {
                    'section': section,
                    'variable': (
                        fields.get('variable')
                        or next((k for k in fields if k.startswith('$')), '')
                    ),
                    'label': fields.get('label', ''),
                    'min': fields.get('min', '0'),
                    'max': fields.get('max', '1'),
                }
            )

    # Explicit program bindings may precede their Part declaration. The viewer
    # evaluates their expressions after the derived Parameter dependency graph.
    for name, fields in sections.items():
        if name.startswith('Binding') and fields.get('target') == 'shape.weight':
            part = parts.get(_normalize_part_name(fields.get('part', '')))
            if part is not None and fields.get('channel') and fields.get('value'):
                part['shapeBindings'][fields['channel']] = fields['value']

    param_by_var, public_parameters, ui_controls = _parse_parameters_and_ui(sections)
    key_switch_vars = {
        (ks.get('variable') or '').lstrip('$').casefold()
        for ks in key_switches
        if ks.get('variable')
    }
    part_vis_vars = {
        vm.group(1).casefold()
        for pinfo in parts.values()
        for vm in _VAR_EQ_RE.finditer(pinfo.get('visible') or '')
    }
    existing_shape_vars = {
        (sc.get('variable') or '').lstrip('$').casefold()
        for sc in shape_controls
        if sc.get('variable')
    }
    ui_by_var: dict[str, dict[str, Any]] = {}
    for ctrl in ui_controls:
        folded = ctrl['variable'].lstrip('$').casefold()
        ui_by_var.setdefault(folded, ctrl)

    slider_candidates: list[str] = []
    for ctrl in ui_controls:
        if ctrl['type'] == 'slider':
            slider_candidates.append(ctrl['variable'])
    for pmeta in param_by_var.values():
        if pmeta['uiType'] == 'slider' or (
            pmeta['public']
            and pmeta['type'] == 'float'
            and pmeta['min'] is not None
            and pmeta['max'] is not None
        ):
            slider_candidates.append(pmeta['variable'])

    for var in slider_candidates:
        folded = var.lstrip('$').casefold()
        if folded in existing_shape_vars:
            continue
        pmeta = param_by_var.get(folded)
        umeta = ui_by_var.get(folded)
        if (umeta and umeta['type'] == 'checkbox') or (pmeta and pmeta['type'] == 'bool'):
            continue
        if pmeta and pmeta['type'] == 'int':
            if folded in key_switch_vars:
                continue
            if pmeta['min'] == 0 and pmeta['max'] == 1:
                continue
        existing_shape_vars.add(folded)
        shape_controls.append(
            {
                'section': (pmeta['section'] if pmeta else '') or (umeta['section'] if umeta else var),
                'variable': var,
                'label': (
                    (umeta['label'] if umeta and umeta['label'] else '')
                    or (pmeta['label'] if pmeta else '')
                ),
                'min': (pmeta['minRaw'] if pmeta and pmeta['minRaw'] else '0'),
                'max': (pmeta['maxRaw'] if pmeta and pmeta['maxRaw'] else '1'),
            }
        )

    # A declared float slider remains continuous even when used by a
    # visibility test. A real [Key*] still takes precedence over inference.
    float_sliders = {var for var in existing_shape_vars if param_by_var.get(var, {}).get('type') == 'float'}
    slider_only_vars = ((existing_shape_vars - part_vis_vars) | float_sliders) - key_switch_vars

    key_switches.sort(key=lambda ks: natural_key(ks.get('label') or ks.get('section') or ''))

    # Converted packages intentionally do not register `[Skeleton*]` INI
    # sections: the game runtime parses them as Format-3 kind-8 resources and
    # rejects the whole Mod when the declaration is not a sha256-enveloped
    # payload. The `.skeleton` sidecars are viewer-only rest hierarchies, so
    # discover them straight from the `skeletons/` directory instead.
    declared_skel_paths = {entry.get('path', '') for entry in skeletons.values()}
    skel_dir = pkg_dir / 'skeletons'
    if skel_dir.is_dir():
        for skl in sorted(skel_dir.glob('*.skeleton')):
            rel = f'skeletons/{skl.name}'
            if rel in declared_skel_paths:
                continue
            skeletons.setdefault(f'Skeleton{skl.stem}_0', {'path': rel})

    mesh_meta = {}
    for mesh_key, mesh_info in meshes.items():
        rel = mesh_info.get('path') or ''
        if not rel:
            continue
        mesh_path = (pkg_dir / rel).resolve()
        try:
            mesh_path.relative_to(pkg_dir)
        except ValueError:
            continue
        if not mesh_path.is_file():
            mesh_meta[mesh_key] = {'error': 'missing', 'path': rel}
            continue
        try:
            meta = read_mesh_resource_meta(mesh_path)
            mesh_meta[mesh_key] = {
                'path': rel,
                'part': meta.part,
                'vertexCount': meta.vertex_count,
                'indexCount': meta.index_count,
                'shapeNames': meta.shape_names,
                'boneCount': len(meta.bone_paths),
                'authorOffset': meta.author_offset,
                'authorLength': meta.author_bytes,
                'authorHash': meta.author_hash,
                'material': meta.material,
            }
        except EffresError as exc:
            mesh_meta[mesh_key] = {'error': str(exc)[:120], 'path': rel}

    material_payloads = {}
    for mat_key, mat_info in materials.items():
        rel = mat_info.get('path') or ''
        if not rel:
            continue
        mat_path = (pkg_dir / rel).resolve()
        try:
            mat_path.relative_to(pkg_dir)
        except ValueError:
            continue
        if not mat_path.is_file():
            continue
        try:
            material_payloads[mat_key] = read_material_resource(mat_path).effmat_text
        except EffresError:
            pass

    state_ini = None
    state_path = pkg_dir / 'state.ini'
    if state_path.is_file() or (pkg_dir / PREFERENCES).is_file():
        try:
            state_ini, _ = read_preferences(state_path, mod.get('id') or pkg_dir.name)
        except (OSError, ValueError):
            state_ini = None

    constants = _parse_parameter_constants(sections)
    constants.update(_parse_constants(sections.get('Constants', {})))

    # Separate explicit non-LOD0 [Replace*] rules (e.g. generated LOD1/LOD2/LOD3)
    # so the 3D viewer displays LOD0 by default instead of stacking all LODs,
    # while exposing per-LOD parts for real on-disk LOD inspection.
    non_lod0_part_names: set[str] = set()
    non_lod0_parts_by_level: dict[int, dict[str, dict[str, Any]]] = {}
    lod0_replaces: dict[str, dict[str, Any]] = {}
    for rep_key, rep in replaces.items():
        t_asset = rep.get('targetAsset') or ''
        lod_match = re.search(r'(?<![a-z0-9])lod([1-9]\d*)(?![a-z0-9])', t_asset, re.I)
        part_names = [
            re.sub(r'^Part', '', raw_part.strip())
            for raw_part in rep.get('parts') or []
            if raw_part.strip()
        ]
        if lod_match and part_names:
            lvl = int(lod_match.group(1))
            bucket = non_lod0_parts_by_level.setdefault(lvl, {})
            for pname in part_names:
                non_lod0_part_names.add(pname)
                if pname in parts:
                    entry = dict(parts[pname])
                    entry['targetAsset'] = t_asset
                    bucket[pname] = entry
        else:
            lod0_replaces[rep_key] = rep
            for pname in part_names:
                if pname in parts and t_asset:
                    parts[pname]['targetAsset'] = t_asset

    if non_lod0_part_names:
        # Remove parts that belong exclusively to non-LOD0 rules from primary LOD0 view.
        lod0_claimed = {
            re.sub(r'^Part', '', raw_part.strip())
            for rep in lod0_replaces.values()
            for raw_part in rep.get('parts') or []
        }
        for pname in non_lod0_part_names - lod0_claimed:
            parts.pop(pname, None)

    weapon_parts: set[str] = set()
    has_non_weapon_replacement = False
    for rep in lod0_replaces.values():
        lower_asset = (rep.get('targetAsset') or '').lower()
        if not lower_asset:
            continue
        part_names = {
            re.sub(r'^Part', '', raw_part.strip())
            for raw_part in rep.get('parts') or []
        }
        if lower_asset.startswith('s_wpn_'):
            weapon_parts.update(part_names)
        else:
            has_non_weapon_replacement = True
        if 'vfx' in lower_asset or 'toppotential' in lower_asset or '_skill_' in lower_asset:
            for pname in part_names:
                if pname in parts:
                    parts[pname]['defaultVisible'] = False
    # Character replacement packages keep weapon parts hidden because the
    # offline viewer does not reconstruct weapon sockets. A weapon-only
    # package, however, has no other visible content; hiding its sole weapon
    # would make the viewer validation report a false empty scene.
    if has_non_weapon_replacement:
        for pname in weapon_parts:
            if pname in parts:
                parts[pname]['defaultVisible'] = False

    # Non-LOD0 entries are copies made before the default-visibility pass above.
    # Apply the same asset-level visibility rules to those copies; otherwise a
    # real disk LOD view can incorrectly show skill/VFX or weapon parts that the
    # normal LOD0 view hides by default.
    has_non_weapon_lod_replacement = has_non_weapon_replacement or any(
        (entry.get('targetAsset') or '').lower()
        and not (entry.get('targetAsset') or '').lower().startswith('s_wpn_')
        for lvl_parts in non_lod0_parts_by_level.values()
        for entry in lvl_parts.values()
    )
    for lvl_parts in non_lod0_parts_by_level.values():
        for entry in lvl_parts.values():
            lower_asset = (entry.get('targetAsset') or '').lower()
            if 'vfx' in lower_asset or 'toppotential' in lower_asset or '_skill_' in lower_asset:
                entry['defaultVisible'] = False
            elif has_non_weapon_lod_replacement and lower_asset.startswith('s_wpn_'):
                entry['defaultVisible'] = False

    actor = _extract_actor(materials, material_payloads, replaces, renders=renders, pkg_dir=pkg_dir)
    material_props = extract_material_props(
        material_payloads,
        {key: info.get('textureBindings') or {} for key, info in materials.items()},
        material_sections=sections,
        parsed_imports=parsed_imports,
    )
    switch_groups = _build_switch_groups(
        constants,
        key_switches,
        parts,
        state_ini,
        param_meta=param_by_var,
        ui_controls=ui_controls,
        slider_only_vars=slider_only_vars,
    )
    part_groups = _build_part_groups(parts, lod0_replaces)

    # Synthesize LOD0 parts from official [Render*] sections when no [Part*] exists
    if not parts and renders:
        synth_groups: dict[str, dict] = {}
        has_actor_meshes = any(r['asset'].lower().startswith('s_actor_') for r in renders.values())
        for rkey, rinfo in renders.items():
            asset = rinfo.get('asset') or rkey
            if re.search(r'_lod[1-9]\d*(?:_|$)', asset, re.I):
                continue
            pname = re.sub(r'^S_actor_(?:lod_)?[a-z0-9]+_', '', asset, flags=re.I)
            pname = re.sub(r'_lod0$', '', pname, flags=re.I) or asset
            lower_asset = asset.lower()
            effect = (
                'vfx' in lower_asset
                or 'toppotential' in lower_asset
                or '_skill_' in lower_asset
            )
            weapon = has_actor_meshes and lower_asset.startswith('s_wpn_')
            default_visible = not (effect or weapon)
            parts[pname] = {
                'sourceAsset': asset,
                'mesh': rinfo.get('mesh') or '',
                'visible': '',
                'materialSlot': '0',
                'material': rinfo.get('material') or '',
                'materials': rinfo.get('materials') or [],
                'defaultVisible': default_visible,
            }
            if (
                'face' in lower_asset
                or 'iris' in lower_asset
                or 'brow' in lower_asset
                or 'eye' in lower_asset
            ):
                gkey, glabel = ('face', 'Face & Eyes')
            elif 'hair' in lower_asset:
                gkey, glabel = ('hair', 'Hair')
            elif 'body' in lower_asset:
                gkey, glabel = ('body', 'Body')
            elif effect:
                gkey, glabel = ('vfx', 'Effects')
            else:
                gkey, glabel = ('cloth', 'Outfit')
            grp = synth_groups.setdefault(gkey, {'key': gkey, 'label': glabel, 'parts': []})
            grp['parts'].append(
                {
                    'name': pname,
                    'displayName': pname.replace('_', ' ').title(),
                    'defaultVisible': default_visible,
                }
            )
        part_groups = list(synth_groups.values())

    manifest = read_export_manifest(pkg_dir) or {}
    source_character = str(manifest.get('character') or '').strip()
    source_package = str(manifest.get('source_package') or '').strip()
    official_internal = ''
    if source_package:
        stem = Path(source_package).stem
        if stem.endswith('_postmodel'):
            stem = stem[: -len('_postmodel')]
        if stem.lower().startswith('chr_'):
            official_internal = stem
    elif source_character:
        official_internal = source_character

    lod_info = {
        'hasRealLods': bool(non_lod0_parts_by_level),
        'hasAutoLod': (pkg_dir / '.auto-lod.json').is_file(),
        'levels': sorted({0, *non_lod0_parts_by_level.keys()}),
        'baseParts': {name: dict(entry) for name, entry in parts.items()},
        'lodParts': {
            str(lvl): lvl_parts
            for lvl, lvl_parts in sorted(non_lod0_parts_by_level.items())
        },
    }

    panel = load_panel(pkg_dir, sections)
    return {
        'id': mod.get('id', pkg_dir.name),
        **({'studioPanel': panel} if panel else {}),
        'format': mod.get('format', ''),
        'actor': actor,
        'sourceCharacter': source_character,
        'sourcePackage': source_package,
        'officialInternal': official_internal,
        'keySwitchEnabled': mod.get('key_switch_enabled', '1').lower() not in ('0', 'false'),
        'constants': constants,
        **_viewer_bindings(sections),
        **({'parameters': public_parameters} if public_parameters else {}),
        **({'uiControls': ui_controls} if ui_controls else {}),
        'textures': textures,
        'materials': materials,
        'materialPayloads': material_payloads,
        'materialProps': material_props,
        'meshes': meshes,
        'skeletons': skeletons,
        'autoCloth': _auto_cloth_config(pkg_dir),
        'meshMeta': mesh_meta,
        'parts': parts,
        'partGroups': part_groups,
        'replaces': lod0_replaces,
        'lodInfo': lod_info,
        'keySwitches': key_switches,
        'switchGroups': switch_groups,
        'shapeControls': shape_controls,
        'stateIni': state_ini,
    }


def resolve_toon_textures(
    ctx: Any,
    model: dict[str, Any],
    *,
    parsed_imports: dict[str, dict[str, Any] | None] | None = None,
) -> dict[str, dict[str, Any]]:
    """Map material toon/character-source texture slots to PNGs under official character sources."""
    payloads = model.get('materialPayloads') or {}
    actor = str(model.get('actor') or '')
    if not actor:
        for payload in payloads.values():
            m = re.search(
                r'source=assets/beyond/arts/entity/actor/[^/]+/([^/]+)/',
                payload or '',
                re.I,
            )
            if m:
                actor = m.group(1)
                break
    if not actor:
        return {}
    resource_root = getattr(ctx, 'resource_root', None)
    official_internal = str(model.get('officialInternal') or '').strip()
    base_key = official_internal or resolve_character_key(actor) or ''
    src_dir = find_official_character_source(
        ctx.data_root,
        internal=base_key,
        actor=actor,
        resource_root=resource_root,
        require_textures=True,
    )
    if src_dir is None:
        return {}
    root_id = ctx.register_dynamic_root('viewer-charsrc', src_dir)
    interesting = frozenset(
        {
            '_BaseMap',
            '_BumpMap',
            '_MetallicGlossMap',
            '_DiffRampMap',
            '_SpecRampMap',
            '_SDFLightmap',
            '_SDFMask',
            '_ShadowLutTex',
            '_HighlightMap',
            '_OutlineMask',
            '_EmissionMap',
            '_LineMap',
            '_SplitNormalMap',
            '_MatcapTex',
            '_ClearCoatMask',
            '_FurDyeMap',
            '_FurDirMap',
            '_FurMap',
        }
    )
    tex_dir = src_dir / 'textures'
    existing_exact: set[str] = set()
    existing_casefold: set[str] | None = set() if os.name == 'nt' else None
    try:
        with os.scandir(tex_dir) as entries:
            for entry in entries:
                if entry.is_file():
                    name = entry.name
                    existing_exact.add(name)
                    if existing_casefold is not None:
                        existing_casefold.add(name.casefold())
    except OSError:
        return {}

    def _has_tex(fname: str) -> bool:
        if fname in existing_exact:
            return True
        return existing_casefold is not None and fname.casefold() in existing_casefold

    out: dict[str, dict[str, Any]] = {}
    for mat_key, payload in payloads.items():
        if not payload:
            continue
        slots: dict[str, Any] = {}
        # 1. Plain-text EFFMAT texture.<Slot>=Texture<asset>_<digits>
        for raw_line in payload.splitlines():
            s = raw_line.strip()
            if not s.startswith('texture.') or '=' not in s:
                continue
            k, v = s.split('=', 1)
            slot = k[8:].strip()
            if slot not in interesting:
                continue
            asset = re.sub(r'^Texture', '', v.strip())
            asset = re.sub(r'_\d+$', '', asset)
            if not asset:
                continue
            fname = f'{asset}.png'
            if _has_tex(fname):
                slots[slot] = {'rootId': root_id, 'relativePath': f'textures/{fname}', 'ref': asset}

        # 2. Embedded Unity EFF_MATERIAL_IMPORT texture patches
        if parsed_imports is not None and mat_key in parsed_imports:
            doc = parsed_imports[mat_key]
        else:
            doc = parse_eff_material_import(payload)
        if doc:
            value = doc.get('value') or {}
            props = value.get('m_SavedProperties') or {}
            texenvs = props.get('m_TexEnvs') or []
            slot_names = {}
            for idx, env in enumerate(texenvs):
                first = env.get('first') if isinstance(env, dict) else None
                if isinstance(first, str):
                    slot_names[idx] = first
            patches = doc.get('texturePatches') or doc.get('patches') or []
            if not patches:
                for v in doc.values():
                    if (
                        isinstance(v, list)
                        and v
                        and isinstance(v[0], dict)
                        and 'field' in v[0]
                    ):
                        patches = v
                        break
            slot_assets = {}
            for patch in patches:
                field = str(patch.get('field', ''))
                pm = re.match(
                    r'\$\.m_SavedProperties\.m_TexEnvs\[(\d+)\]\.second\.m_Texture',
                    field,
                )
                if pm and patch.get('asset'):
                    slot_assets[int(pm.group(1))] = str(patch['asset'])
            for idx, asset in slot_assets.items():
                slot = slot_names.get(idx, '')
                if slot not in interesting:
                    continue
                fname = f'{asset}.png'
                if _has_tex(fname):
                    slots[slot] = {'rootId': root_id, 'relativePath': f'textures/{fname}', 'ref': asset}

            # 3. Converter-embedded IMPORT `textures` table: each slot carries
            # the absolute `importedFile` of the official-source PNG captured
            # at conversion time. Mod .mat files often ship ONLY the IMPORT
            # blob (no plain-text texture.* overrides), so this table is the
            # sole binding evidence for material_binding-inherited materials.
            # Map by filename back into the official character source so the
            # viewer renders inherited materials instead of falling back to
            # blank/default shading (the rainbow/garbled-material artifact).
            tex_table = doc.get('textures')
            if isinstance(tex_table, dict):
                for slot, entry in tex_table.items():
                    if slot not in interesting or not isinstance(entry, dict):
                        continue
                    imported = str(entry.get('importedFile') or '').strip()
                    if not imported:
                        continue
                    fname = imported.replace(chr(92), '/').rsplit('/', 1)[-1]
                    if not fname:
                        continue
                    if _has_tex(fname):
                        slots.setdefault(
                            slot,
                            {'rootId': root_id, 'relativePath': f'textures/{fname}', 'ref': fname[:-4] if fname.lower().endswith('.png') else fname},
                        )
        if slots:
            out[mat_key] = slots
    return out


_resolve_toon_textures = resolve_toon_textures
