"""Shape-control range extraction and switch-driven Format-3 ``[Binding*]`` emission.

Handles two classes of EFMI shape-key controls beyond basic ``[0, 1]`` sliders:

1. Exaggerated slider ranges (``ShapeControlSpec.max_value > 1.0``, e.g.
   ``0..2`` in Watch GUI sliders or ``$shapeKeyLimit`` multipliers),
2. Switch-driven anti-clipping shape weights (e.g. ``$jacket_mode`` ->
   ``$no_suit_weight``, ``$stocking_mode`` -> ``$stocking_weight``), emitted as
   computed Format-3 ``[ParameterEfmiDriven_*]`` + ``[BindingEfmiDriven_*]``
   declarations verified against EFF's ``eff_author_assets.dll`` compiler.
"""
from __future__ import annotations

import configparser
import math
from pathlib import Path
import re
from typing import Any

_IF_SWITCH_RE = re.compile(
    r'^if\s+\(?(\$[A-Za-z0-9_\\]+)\s*(==|!=)\s*(-?\d+)\)?$',
    re.IGNORECASE,
)
_ELIF_SWITCH_RE = re.compile(
    r'^elif\s+\(?(\$[A-Za-z0-9_\\]+)\s*(==|!=)\s*(-?\d+)\)?$',
    re.IGNORECASE,
)
_ASSIGN_FLOAT_RE = re.compile(
    r'^(?:post\s+)?(\$[A-Za-z0-9_\\]+)\s*=\s*(-?\d+(?:\.\d+)?)$',
    re.IGNORECASE,
)
_FORWARD_VAR_RE = re.compile(
    r'^(?:post\s+)?(\$[A-Za-z0-9_\\]+)\s*=\s*(\$[A-Za-z0-9_\\]+)$',
    re.IGNORECASE,
)
_WATCH_SCALE_RE = re.compile(
    r'^\$([A-Za-z0-9_\\]+)\s*=\s*\$watchSelectedValue\s*\*\s*(\d+(?:\.\d+)?)'
    r'(?:\s*\+\s*(-?\d+(?:\.\d+)?))?$',
    re.IGNORECASE,
)
_SLIDER_DIV_RE = re.compile(
    r'^\$current_slider_value\s*=\s*\$([A-Za-z0-9_\\]+)\s*/\s*(\d+(?:\.\d+)?)$',
    re.IGNORECASE,
)
_SENTINEL_GUARD_RE = re.compile(
    r'^if\s+(\$[A-Za-z0-9_\\]+)\s*==\s*-9999(?:\.0+)?$',
    re.IGNORECASE,
)


def _short_var(name: str) -> str:
    return str(name or '').strip().lstrip('$').rsplit('\\', 1)[-1]


def extract_shape_control_specs(parsed: Any) -> dict[str, dict[str, Any]]:
    """Extract normalized shape control specs keyed by bare variable name."""
    specs: dict[str, dict[str, Any]] = {}

    def merge_spec(
        var_name: str,
        *,
        min_value: float | None = None,
        max_value: float | None = None,
        default_value: float | None = None,
        driver_var: str | None = None,
        driver_values: dict[int, float] | None = None,
    ) -> None:
        key = _short_var(var_name)
        if not key:
            return
        row = specs.setdefault(
            key,
            {
                'variable': key,
                'min_value': 0.0,
                'max_value': 1.0,
                'default_value': None,
                'driver_var': None,
                'driver_values': None,
            },
        )
        if min_value is not None and math.isfinite(min_value):
            row['min_value'] = min(float(row['min_value']), float(min_value))
        if max_value is not None and math.isfinite(max_value):
            row['max_value'] = max(float(row['max_value']), float(max_value))
        if default_value is not None and math.isfinite(default_value):
            if abs(float(default_value) - (-9999.0)) > 1e-3:
                row['default_value'] = float(default_value)
        if driver_var and driver_values:
            row['driver_var'] = (
                driver_var if driver_var.startswith('$') else '$' + driver_var
            )
            row['driver_values'] = {
                str(int(k)): float(v) for k, v in driver_values.items()
            }

    # 1. Read explicit `ShapeControlSpec` entries from `parsed` if provided by
    #    `tg-efmi-parser`.
    for attr_name in ('shape_control_specs', 'shape_controls', 'shape_specs'):
        raw_specs = getattr(parsed, attr_name, None)
        if not raw_specs:
            continue
        items = (
            raw_specs.values()
            if isinstance(raw_specs, dict)
            else raw_specs
        )
        for item in items:
            if isinstance(item, dict):
                vname = str(item.get('variable') or item.get('name') or '')
                dvals = item.get('driver_values')
                merge_spec(
                    vname,
                    min_value=item.get('min_value', item.get('minimum')),
                    max_value=item.get('max_value', item.get('maximum')),
                    default_value=item.get('default_value', item.get('default')),
                    driver_var=item.get('driver_var'),
                    driver_values={int(k): float(v) for k, v in dvals.items()}
                    if isinstance(dvals, dict)
                    else None,
                )
            else:
                vname = str(
                    getattr(item, 'variable', None)
                    or getattr(item, 'name', None)
                    or ''
                )
                dvals = getattr(item, 'driver_values', None)
                merge_spec(
                    vname,
                    min_value=getattr(item, 'min_value', None),
                    max_value=getattr(item, 'max_value', None),
                    default_value=getattr(item, 'default_value', None),
                    driver_var=getattr(item, 'driver_var', None),
                    driver_values={int(k): float(v) for k, v in dvals.items()}
                    if isinstance(dvals, dict)
                    else None,
                )

    # 2. General fallback scan over INI sections so standalone runs also capture
    #    `-9999` saved-setting fallbacks, Watch GUI >1.0 scales, and `[Present]`
    #    switch-driven shape weights.
    sections = list(
        getattr(parsed, 'all_sections', None)
        or getattr(parsed, 'sections', ())
        or ()
    )
    defaults = dict(getattr(parsed, 'defaults', {}) or {})
    key_swaps = dict(getattr(parsed, 'key_swaps', {}) or {})
    sentinel_fallbacks: dict[str, str] = {}
    forwards: dict[str, str] = {}  # e.g. `Freq_No_Suit` <- `no_suit_weight`

    for sec in sections:
        sec_low = sec.name.lower()
        lines = [raw.partition(';')[0].strip() for raw in (sec.lines or ())]
        lines = [ln for ln in lines if ln]

        for idx, ln in enumerate(lines):
            m_scale = _WATCH_SCALE_RE.match(ln)
            if m_scale:
                vname, scale_s, off_s = m_scale.groups()
                offset = float(off_s) if off_s else 0.0
                scale = float(scale_s)
                merge_spec(
                    vname,
                    min_value=min(0.0, offset),
                    max_value=offset + scale,
                )
                continue
            m_div = _SLIDER_DIV_RE.match(ln)
            if m_div:
                merge_spec(m_div.group(1), max_value=float(m_div.group(2)))
                continue
            m_sent = _SENTINEL_GUARD_RE.match(ln)
            if m_sent and idx + 1 < len(lines):
                m_fwd = _FORWARD_VAR_RE.match(lines[idx + 1])
                if m_fwd and m_fwd.group(1).casefold() == m_sent.group(1).casefold():
                    sentinel_fallbacks[_short_var(m_sent.group(1))] = m_fwd.group(2)

        if sec_low == 'present' or sec_low.startswith('commandlist'):
            i = 0
            while i < len(lines):
                ln = lines[i]
                m_fwd = _FORWARD_VAR_RE.match(ln)
                if m_fwd:
                    forwards[_short_var(m_fwd.group(1))] = _short_var(
                        m_fwd.group(2)
                    )
                m_if = _IF_SWITCH_RE.match(ln)
                if m_if:
                    svar, op, sval_s = (
                        m_if.group(1),
                        m_if.group(2),
                        int(m_if.group(3)),
                    )
                    # Trace a simple deterministic `if/elif/else/endif` block assigning one target var.
                    j = i + 1
                    arms: list[tuple[str, int | None, str, float]] = []
                    target_var: str | None = None
                    cur_op: str | None = op
                    cur_val: int | None = sval_s
                    valid_block = True
                    depth = 1
                    while j < len(lines) and depth > 0:
                        sub = lines[j]
                        sub_low = sub.lower()
                        if sub_low.startswith('if '):
                            valid_block = False
                            depth += 1
                        elif sub_low == 'endif':
                            depth -= 1
                            if depth == 0:
                                break
                        elif depth == 1 and sub_low == 'else':
                            cur_op = 'else'
                            cur_val = None
                        elif depth == 1 and sub_low.startswith('elif '):
                            m_el = _ELIF_SWITCH_RE.match(sub)
                            if (
                                m_el
                                and m_el.group(1).casefold() == svar.casefold()
                            ):
                                cur_op = m_el.group(2)
                                cur_val = int(m_el.group(3))
                            else:
                                valid_block = False
                        elif depth == 1:
                            m_as = _ASSIGN_FLOAT_RE.match(sub)
                            if m_as and cur_op is not None:
                                lhs_v = m_as.group(1)
                                rhs_f = float(m_as.group(2))
                                if target_var is None:
                                    target_var = lhs_v
                                elif target_var.casefold() != lhs_v.casefold():
                                    valid_block = False
                                arms.append((cur_op, cur_val, lhs_v, rhs_f))
                            else:
                                valid_block = False
                        j += 1
                    if (
                        valid_block
                        and depth == 0
                        and target_var is not None
                        # A self-toggle is a write to a manual shape, not an
                        # inverted switch binding that can replace its slider.
                        and target_var.casefold() != svar.casefold()
                        and len(arms) >= 2
                        and any(k.casefold() == svar.casefold() for k in key_swaps)
                    ):
                        ks_key = next(
                            k for k in key_swaps if k.casefold() == svar.casefold()
                        )
                        dom = [
                            int(v)
                            for v in (key_swaps[ks_key].get('values') or [0, 1])
                            if isinstance(v, (int, float))
                        ] or [0, 1]
                        dmap: dict[int, float] = {}
                        covered: set[int] = set()
                        for a_op, a_val, _lhs, rhs_f in arms:
                            if a_op == '==' and a_val is not None:
                                if a_val in dom and a_val not in covered:
                                    dmap[a_val] = rhs_f
                                    covered.add(a_val)
                            elif a_op == '!=' and a_val is not None:
                                for st in dom:
                                    if st != a_val and st not in covered:
                                        dmap[st] = rhs_f
                                        covered.add(st)
                            elif a_op == 'else':
                                for st in dom:
                                    if st not in covered:
                                        dmap[st] = rhs_f
                                        covered.add(st)
                        if covered == set(dom) and len(set(dmap.values())) >= 2:
                            merge_spec(
                                target_var,
                                min_value=min(dmap.values()),
                                max_value=max(dmap.values()),
                                driver_var=ks_key,
                                driver_values=dmap,
                            )
                        i = j + 1
                        continue
                i += 1

    # Propagate `-9999` sentinel defaults (`$nipple_big_weight = $Freq_Nipple_big`).
    defaults_cf = {str(k).casefold(): v for k, v in defaults.items()}
    for bare_var, fallback_full in sentinel_fallbacks.items():
        fb_val = defaults_cf.get(fallback_full.casefold())
        if fb_val is not None:
            try:
                merge_spec(bare_var, default_value=float(fb_val))
            except (TypeError, ValueError):
                pass

    # Propagate specs across `post $Freq_X = $x_weight` forwarding aliases.
    for dst_bare, src_bare in forwards.items():
        if src_bare in specs:
            src_spec = specs[src_bare]
            dvals = src_spec.get('driver_values')
            merge_spec(
                dst_bare,
                min_value=src_spec.get('min_value'),
                max_value=src_spec.get('max_value'),
                default_value=src_spec.get('default_value'),
                driver_var=src_spec.get('driver_var'),
                driver_values={int(k): float(v) for k, v in dvals.items()}
                if isinstance(dvals, dict)
                else None,
            )

    return specs


def build_switch_driven_value_expr(
    eff_switch_var: str,
    eff_state_weights: dict[int, float],
) -> str:
    """Format a Format-3 arithmetic/boolean expression mapping switch states to weights."""
    nonzero = [
        (int(state), float(weight))
        for state, weight in sorted(eff_state_weights.items())
        if abs(float(weight)) > 1e-7
    ]
    if not nonzero:
        return '0'
    terms: list[str] = []
    for state, weight in nonzero:
        cond = f'({eff_switch_var} == {state})'
        if math.isclose(weight, 1.0, abs_tol=1e-6):
            terms.append(cond)
        else:
            terms.append(f'({cond} * {weight:.6g})')
    if all(math.isclose(w, 1.0, abs_tol=1e-6) for _, w in nonzero):
        return ' || '.join(terms)
    return ' + '.join(terms)


def bind_switch_driven_shapes_in_ini(
    package_dir: Path,
    driven_channels: dict[str, dict[str, Any]],
    switch_info: list[dict[str, Any]],
    read_mesh: Any,
) -> list[dict[str, Any]]:
    """Append ``[ParameterEfmiDriven_*]`` + ``[BindingEfmiDriven_*]`` to ``mod.ini``.

    Args:
        package_dir: Exported Format-3 package directory containing ``mod.ini``.
        driven_channels: Mapping ``{channel_name: {'variable': ..., 'driver_var': ..., 'driver_values': ...}}``.
        switch_info: Switch metadata returned by ``create_efmi_switch_collections``.
        read_mesh: ``eiem_format.read_format3_mesh_resource`` callable.

    Returns:
        List of emitted binding report records.
    """
    if not driven_channels or not switch_info:
        return []
    ini_path = Path(package_dir) / 'mod.ini'
    if not ini_path.is_file():
        return []

    cp = configparser.ConfigParser(interpolation=None, delimiters=('=',), strict=False)
    cp.optionxform = str  # type: ignore[assignment]
    cp.read(ini_path, encoding='utf-8-sig')

    # Map EFMI switch variable -> `(eff_switch_var, {efmi_state: eff_state})`.
    # In `mod.ini`, `[Key...]` has `label=<group_label>` and `$switch_<id>=e0,e1,...`
    # matching the exact state collection order in `switch_info['values']`.
    key_sections_by_label: dict[str, tuple[str, list[int]]] = {}
    for sec in cp.sections():
        if not sec.startswith('Key'):
            continue
        row = cp[sec]
        label = row.get('label', '').strip()
        vars_in_row = [k for k in row if k.startswith('$')]
        if not label or len(vars_in_row) != 1:
            continue
        eff_var = vars_in_row[0]
        try:
            eff_vals = [
                int(float(x.strip()))
                for x in row[eff_var].split(',')
                if x.strip()
            ]
        except ValueError:
            continue
        key_sections_by_label[label] = (eff_var, eff_vals)

    switch_lookup: dict[str, tuple[str, dict[int, int]]] = {}
    for item in switch_info:
        efmi_var = str(item.get('variable', ''))
        label = str(item.get('label') or item.get('group') or '')
        efmi_vals = [int(v) for v in (item.get('values') or [])]
        matched = key_sections_by_label.get(label)
        if matched is None:
            continue
        eff_var, eff_vals = matched
        state_map = {
            ef_v: ex_v for ef_v, ex_v in zip(efmi_vals, eff_vals)
        }
        switch_lookup[efmi_var.casefold()] = (eff_var, state_map)

    if not switch_lookup:
        return []

    # Inspect exported `.effres` meshes to discover which `[Mesh*]` sections
    # actually contain each driven blend-shape channel.
    channels_by_mesh: dict[str, list[str]] = {}
    for sec in cp.sections():
        if not sec.startswith('Mesh') or not cp[sec].get('path'):
            continue
        mesh_file = ini_path.parent / cp[sec]['path'].strip()
        if not mesh_file.is_file():
            continue
        payload = read_mesh(mesh_file)
        present = [
            ch[0]
            for ch in (payload.get('blend_channels') or ())
            if ch and ch[0] in driven_channels
        ]
        if present:
            channels_by_mesh[sec] = present

    if not channels_by_mesh:
        return []

    part_channel_pairs: list[tuple[str, str]] = []
    for sec in cp.sections():
        if not sec.startswith('Part'):
            continue
        mesh_sec = cp[sec].get('mesh', '').strip()
        for ch_name in channels_by_mesh.get(mesh_sec, ()):
            if f'shape.{ch_name}' in cp[sec]:
                continue
            part_channel_pairs.append((sec, ch_name))

    if not part_channel_pairs:
        return []

    appended: list[str] = []
    emitted_params: dict[str, str] = {}
    reports: list[dict[str, Any]] = []
    existing_sections = {s.casefold() for s in cp.sections()}
    existing_vars = {
        (k[8:] if k.startswith('persist ') else k).casefold()
        for k in (cp['Constants'] if 'Constants' in cp else ())
    }
    for sec in cp.sections():
        if sec.startswith('Parameter'):
            pvar = (cp[sec].get('variable') or '').strip()
            if pvar.startswith('$'):
                existing_vars.add(pvar.casefold())

    for ch_name in sorted({ch for _, ch in part_channel_pairs}):
        info = driven_channels[ch_name]
        driver_var = str(info.get('driver_var') or '')
        sw_match = switch_lookup.get(driver_var.casefold())
        if sw_match is None:
            continue
        eff_switch_var, state_map = sw_match
        raw_dvals = info.get('driver_values') or {}
        eff_weights: dict[int, float] = {}
        for k, v in raw_dvals.items():
            ef_state = int(k)
            if ef_state in state_map:
                eff_weights[state_map[ef_state]] = float(v)
        if not eff_weights:
            continue
        expr = build_switch_driven_value_expr(eff_switch_var, eff_weights)
        safe_tok = re.sub(r'[^A-Za-z0-9_]', '_', str(info.get('variable') or ch_name))
        param_sec = f'ParameterEfmiDriven_{safe_tok}'
        idx = 2
        while param_sec.casefold() in existing_sections:
            param_sec = f'ParameterEfmiDriven_{safe_tok}_{idx}'
            idx += 1
        existing_sections.add(param_sec.casefold())

        param_var = f'$efmi_driven_{safe_tok.lower()}'
        v_idx = 2
        while param_var.casefold() in existing_vars:
            param_var = f'$efmi_driven_{safe_tok.lower()}_{v_idx}'
            v_idx += 1
        existing_vars.add(param_var.casefold())

        low = min(0.0, min(eff_weights.values()))
        high = max(1.0, max(eff_weights.values()))
        appended.append(
            f'\n[{param_sec}]\n'
            f'variable={param_var}\n'
            f'value={expr}\n'
            f'min={low:g}\n'
            f'max={high:g}\n'
            f'label={ch_name}\n'
        )
        emitted_params[ch_name] = param_var
        reports.append({
            'channel': ch_name,
            'driver_var': driver_var,
            'eff_switch_var': eff_switch_var,
            'state_map': {str(k): v for k, v in state_map.items()},
            'parameter': param_var,
            'expression': expr,
            'parts': [],
        })

    report_by_ch = {r['channel']: r for r in reports}
    bind_index = 0
    for part_sec, ch_name in part_channel_pairs:
        param_var = emitted_params.get(ch_name)
        if not param_var:
            continue
        bind_sec = f'BindingEfmiDriven{bind_index}'
        while bind_sec.casefold() in existing_sections:
            bind_index += 1
            bind_sec = f'BindingEfmiDriven{bind_index}'
        existing_sections.add(bind_sec.casefold())
        bind_index += 1
        appended.append(
            f'\n[{bind_sec}]\n'
            f'target=shape.weight\n'
            f'part={part_sec}\n'
            f'channel={ch_name}\n'
            f'value={param_var}\n'
        )
        report_by_ch[ch_name]['parts'].append(part_sec)

    if appended:
        original = ini_path.read_text(encoding='utf-8-sig')
        ini_path.write_text(
            original.rstrip('\r\n') + '\n' + ''.join(appended),
            encoding='utf-8',
            newline='\n',
        )
    return reports
