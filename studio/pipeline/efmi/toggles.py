"""Default variable, persist variable, and ProcessToggles alias extraction."""
from __future__ import annotations

from itertools import product
from math import prod
from pathlib import Path
import re
from typing import Any

from studio.pipeline.efmi.expressions import apply_command_defaults
from studio.pipeline.efmi.expressions import eval_condition_default
from studio.pipeline.efmi.expressions import eval_default_expression
from studio.pipeline.efmi.key_swaps import collect_key_swaps
from studio.pipeline.efmi.model import IniSection
from studio.pipeline.efmi.panel_cycles import panel_cycle_domains


def collect_persist_variables(
    pre_kv: dict[str, str], sections: list[IniSection]
) -> set[str]:
    """Return all ``$var`` names declared ``persist`` in ``[Constants]``."""
    persist: set[str] = set()
    persist_re = re.compile(
        r'^\s*global\s+(?:locked\s+)?persist\s+(?:locked\s+)?(\$[\\\w]+)\b',
        re.IGNORECASE,
    )
    for key in pre_kv:
        m = persist_re.match(key)
        if m:
            persist.add(m.group(1))
    for section in sections:
        if section.name.casefold() != 'constants':
            continue
        for raw in section.lines:
            line = raw.partition(';')[0].strip()
            m = persist_re.match(line)
            if not m:
                continue
            var = m.group(1)
            persist.add(var)
            if section.namespace and '\\' not in var:
                persist.add(f'$\\{section.namespace}\\{var[1:]}')
    return persist


def _derived_flags(sections, domains, defaults):
    """Infer a reset flag's truth table when all writes depend on finite selectors."""
    records: dict[str, list[tuple[IniSection, tuple, str]]] = {}
    for section in sections:
        if section.name.casefold() != 'present' and not section.name.casefold().startswith(
            'commandlist'
        ):
            continue
        stack: list[list[str | None]] = []
        for raw in section.lines:
            line = raw.partition(';')[0].strip()
            branch = re.fullmatch(r'(if|elif|else if)\s+(.+)', line, re.IGNORECASE)
            if branch:
                if branch[1].lower() == 'if':
                    stack.append([branch[2]])
                elif stack:
                    stack[-1].append(branch[2])
            elif line.lower() == 'else' and stack:
                stack[-1].append(None)
            elif line.lower() == 'endif' and stack:
                stack.pop()
            else:
                write = re.fullmatch(r'(\$[\\\w]+)\s*=\s*(.+)', line)
                if write:
                    records.setdefault(write[1], []).append((
                        section,
                        tuple(tuple(group) for group in stack),
                        write[2],
                    ))
    for flag, writes in records.items():
        owner, context, initial = writes[0]
        present = owner.name.casefold() == 'present'
        if (
            (context and not present)
            or initial not in ('0', '1')
            or len(writes) < 2
            or flag in domains
        ):
            continue
        if any(sec is not owner or rhs not in ('0', '1') for sec, _, rhs in writes):
            continue
        predicates = {
            p
            for _, groups, _ in writes
            for group in groups
            for p in group
            if p is not None
        }
        atom = r'\$[\\\w]+\s*(?:==|!=|<=|>=|<|>)\s*-?\d+'
        if not predicates or not all(
            re.fullmatch(rf'{atom}(?:\s*(?:&&|\|\|)\s*{atom})*', p)
            for p in predicates
        ):
            continue
        sources = {name for p in predicates for name in re.findall(r'\$[\\\w]+', p)}
        if not sources or len(sources) > 3 or not sources.issubset(domains):
            continue
        axes = sorted(sources)
        states = [
            list(range(domains[name][0], domains[name][1] + 1)) for name in axes
        ]
        if prod(map(len, states)) > 1024:
            continue
        names = {name: f'$state{i}' for i, name in enumerate(axes)}
        expressions = {
            p: re.sub(r'\$[\\\w]+', lambda m: names[m[0]], p)
            for p in predicates
        }
        visible = []
        default_state = tuple(defaults.get(name) for name in axes)
        complete = True
        for state in product(*states):
            values = dict(zip(names.values(), state))
            truth = {
                p: eval_default_expression(expr, values)
                for p, expr in expressions.items()
            }
            value = None if context else int(initial)
            for _, groups, rhs in (writes if context else writes[1:]):
                if all(
                    not any(truth[p] for p in group[:-1])
                    and truth.get(group[-1], True)
                    for group in groups
                ):
                    value = int(rhs)
            if value is None:
                complete = False
            elif present and state == default_state:
                defaults[flag] = value
            if value:
                visible.append(state)
        if not complete or not visible:
            continue
        projections = [sorted({row[i] for row in visible}) for i in range(len(axes))]
        if set(product(*projections)) != set(visible):
            continue
        terms = [
            [name, selected, domain]
            for name, selected, domain in zip(axes, projections, states)
            if selected != domain
        ]
        if len(terms) == 1:
            yield flag, terms[0], owner.namespace
        elif terms:
            yield flag, ['joint', terms], owner.namespace


def _strip_outer_parens(text: str) -> str:
    text = str(text or '').strip()
    while len(text) >= 2 and text[0] == '(' and text[-1] == ')':
        depth = 0
        balanced = True
        for index, char in enumerate(text):
            if char == '(':
                depth += 1
            elif char == ')':
                depth -= 1
                if depth == 0 and index != len(text) - 1:
                    balanced = False
                    break
        if not balanced or depth != 0:
            break
        text = text[1:-1].strip()
    return text


def _single_variable_or_values(rhs: str):
    """Return ``(variable, [values])`` for ``($v == a) || ($v == b)`` chains."""
    text = _strip_outer_parens(str(rhs or ''))
    parts = []
    depth = 0
    start = 0
    index = 0
    while index < len(text):
        char = text[index]
        if char == '(':
            depth += 1
        elif char == ')':
            depth = max(0, depth - 1)
        elif depth == 0 and text.startswith('||', index):
            parts.append(text[start:index])
            index += 2
            start = index
            continue
        index += 1
    parts.append(text[start:])
    if len(parts) < 2:
        return None
    variable = None
    values = set()
    for part in parts:
        atom = _strip_outer_parens(part)
        match = re.fullmatch(r'(\$[\\\w]+)==(-?\d+)', atom)
        if not match:
            return None
        name, value = match.group(1), int(match.group(2))
        if variable is not None and name != variable:
            return None
        variable = name
        values.add(value)
    if variable is None or not values:
        return None
    return variable, sorted(values)


def _collect_qaqm_persistbak_defaults(
    sections: list[IniSection],
    global_re: re.Pattern[str],
    defaults: dict[str, int | float],
) -> None:
    """Backfill QAQM Persist Bridge defaults from sibling ``*.qaqm-persistbak`` INIs.

    QAQM strips ``global persist $swapvar_* = <val>`` out of ``[Constants]`` and
    rewrites references to ``$\\QAQM\\Persist\\<bridge>\\<leaf>``, leaving the
    original defaults only inside ``*.qaqm-persistbak``.  Values are only filled
    when missing from ``defaults`` so explicit main-INI defaults always win.
    """
    ini_paths: list[Path] = []
    seen_inis: set[Path] = set()
    for section in sections:
        src = getattr(section, 'source_ini', None)
        if isinstance(src, Path) and src not in seen_inis:
            seen_inis.add(src)
            ini_paths.append(src)
    if not ini_paths:
        return

    backup_files: list[Path] = []
    seen_backups: set[Path] = set()
    for ini_path in ini_paths:
        direct = ini_path.with_name(ini_path.name + '.qaqm-persistbak')
        candidates: list[Path] = [direct] if direct.is_file() else []
        try:
            candidates.extend(sorted(ini_path.parent.glob('*.qaqm-persistbak')))
        except OSError:
            pass
        for cand in candidates:
            if cand.is_file() and cand not in seen_backups:
                seen_backups.add(cand)
                backup_files.append(cand)
    if not backup_files:
        return

    backup_by_leaf: dict[str, int | float] = {}
    backup_raw: dict[str, int | float] = {}
    section_header_re = re.compile(r'^\s*\[([^\]]+)\]\s*(?:;.*)?$')
    for bak_path in backup_files:
        try:
            text = bak_path.read_text(encoding='utf-8-sig', errors='replace')
        except OSError:
            continue
        in_constants = False
        for raw in text.splitlines():
            hdr = section_header_re.match(raw)
            if hdr:
                in_constants = hdr.group(1).strip().casefold() == 'constants'
                continue
            if not in_constants:
                continue
            line = raw.partition(';')[0].strip()
            match = global_re.fullmatch(line)
            if not match:
                continue
            value = float(match[2])
            coerced: int | float = int(value) if value.is_integer() else value
            var = match[1]
            backup_raw.setdefault(var, coerced)
            leaf_cf = var.lstrip('$').rsplit('\\', 1)[-1].casefold()
            backup_by_leaf.setdefault(leaf_cf, coerced)

    if not backup_raw:
        return

    for raw_var, coerced in backup_raw.items():
        defaults.setdefault(raw_var, coerced)

    qaqm_var_re = re.compile(r'\$\\QAQM\\Persist\\[\\\w]+', re.IGNORECASE)
    for section in sections:
        for raw in section.lines:
            line = raw.partition(';')[0]
            if 'qaqm' not in line.lower():
                continue
            for qvar in qaqm_var_re.findall(line):
                if qvar in defaults:
                    continue
                leaf_cf = qvar.rsplit('\\', 1)[-1].casefold()
                if leaf_cf in backup_by_leaf:
                    defaults[qvar] = backup_by_leaf[leaf_cf]


def _ns_qualify_var(var: str, namespace: str) -> str | None:
    """Return ``$\\<namespace>\\<leaf>`` for a bare ``$var`` inside ``namespace``."""
    ns = str(namespace or '').strip().strip('\\')
    if not ns or '\\' in var or not var.startswith('$'):
        return None
    return f'$\\{ns}\\{var[1:]}'


def _record_default(
    defaults: dict[str, int | float],
    var: str,
    value: int | float,
    namespace: str = '',
) -> None:
    defaults[var] = value
    qualified = _ns_qualify_var(var, namespace)
    if qualified:
        defaults[qualified] = value


def _record_alias(
    toggle_aliases: dict[str, list[Any]],
    alias_var: str,
    rule: list[Any],
    namespace: str = '',
    *,
    only_if_absent: bool = False,
) -> None:
    if only_if_absent:
        toggle_aliases.setdefault(alias_var, rule)
        qualified = _ns_qualify_var(alias_var, namespace)
        if qualified:
            toggle_aliases.setdefault(qualified, rule)
    else:
        toggle_aliases[alias_var] = rule
        qualified = _ns_qualify_var(alias_var, namespace)
        if qualified:
            toggle_aliases[qualified] = rule


def collect_defaults_and_toggle_aliases(
    pre_kv: dict[str, str], sections: list[IniSection]
) -> tuple[dict[str, int | float], dict[str, list[Any]]]:
    """Collect declared defaults and ``[CommandListProcessToggles]`` aliases."""
    defaults: dict[str, int | float] = {}
    number = r'[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?'
    global_re = re.compile(
        rf'global\s+(?:(?:persist|locked)\s+)*(\$[\\\w]+)\s*=\s*({number})',
        re.IGNORECASE,
    )
    initializers: list[str] = []
    declarations: list[tuple[str, str]] = [
        (f'{key}={value}', '') for key, value in pre_kv.items()
    ]
    for section in sections:
        if section.name.casefold() == 'constants':
            for raw in section.lines:
                line = raw.partition(';')[0].strip()
                declarations.append((line, section.namespace))
                run = re.fullmatch(
                    r'(?:post\s+)?run\s*=\s*(CommandList\w+)',
                    line,
                    re.IGNORECASE,
                )
                if run:
                    initializers.append(run[1])
    for raw, _ns in declarations:
        match = global_re.fullmatch(raw)
        if match:
            value = float(match[2])
            coerced: int | float = int(value) if value.is_integer() else value
            defaults[match[1]] = coerced
    _collect_qaqm_persistbak_defaults(sections, global_re, defaults)
    by_name = {s.name.casefold(): s for s in sections}
    for name in initializers:
        if source := by_name.get(name.casefold()):
            apply_command_defaults(sections, source.name, defaults)
    apply_command_defaults(sections, 'CommandListProcessToggles', defaults)

    domains = dict(panel_cycle_domains(sections))
    key_var_namespaces: dict[str, set[str]] = {}
    for section in sections:
        if section.namespace and section.name.casefold().startswith('key'):
            for k in section.kv:
                if k.startswith('$') and '\\' not in k:
                    key_var_namespaces.setdefault(k, set()).add(section.namespace)
    for sw_var, sw_meta in collect_key_swaps(sections).items():
        vals = [int(v) for v in (sw_meta.get('values') or ())]
        if vals and max(vals) - min(vals) + 1 == len(set(vals)):
            dom = (min(vals), max(vals))
            domains.setdefault(sw_var, dom)
            for ns in key_var_namespaces.get(sw_var, ()):
                qualified = _ns_qualify_var(sw_var, ns)
                if qualified:
                    domains.setdefault(qualified, dom)

    toggle_aliases: dict[str, list[Any]] = {}
    pt_sections = [
        s for s in sections if s.name.casefold() == 'commandlistprocesstoggles'
    ]
    if pt_sections:
        alias_eq_re = re.compile(
            r'^(\$[\\\w]+)\s*=\s*\(?\s*(\$[\\\w]+)\s*==\s*(-?\d+)\s*\)?$'
        )
        assign_re = re.compile(r'^(\$[\\\w]+)\s*=\s*(.+)$')
        cmp_re = re.compile(r'(\$[\\\w]+)\s*(==|!=)\s*(-?\d+)')

        def _split_bool_top(expr: str, sep: str) -> list[str]:
            # Naive str.split slices through parenthesised nested terms:
            # ``((a) || (b)) && c`` split on ``||`` yields a bare ``((a`` shard
            # that evaluates TRUE on its own, short-circuiting the whole RHS.
            parts: list[str] = []
            depth = 0
            start = 0
            i = 0
            while i < len(expr):
                ch = expr[i]
                if ch == '(':
                    depth += 1
                elif ch == ')':
                    depth -= 1
                elif depth == 0 and expr.startswith(sep, i):
                    parts.append(expr[start:i])
                    i += len(sep)
                    start = i
                    continue
                i += 1
            parts.append(expr[start:])
            return parts

        def _eval_toggle_rhs(expr: str) -> bool | None:
            or_terms = [t.strip() for t in _split_bool_top(expr, '||')]
            any_true = False
            for ot in or_terms:
                and_terms = [a.strip() for a in _split_bool_top(ot, '&&')]
                all_true = True
                for at in and_terms:
                    at = at.strip('() ')
                    cm = cmp_re.fullmatch(at)
                    if not cm:
                        return eval_condition_default(expr, defaults)
                    vname, op, rhs_v = cm.group(1), cm.group(2), int(cm.group(3))
                    cur_v = int(defaults.get(vname, 0))
                    ok = (cur_v == rhs_v) if op == '==' else (cur_v != rhs_v)
                    if not ok:
                        all_true = False
                        break
                if all_true:
                    any_true = True
                    break
            return any_true

        compound_entries: list[tuple[str, str, tuple[str, ...], str, bool]] = []
        for pt_sec in pt_sections:
            pt_ns = pt_sec.namespace
            for raw in pt_sec.lines:
                s = raw.partition(';')[0].strip()
                if not s:
                    continue
                am = alias_eq_re.fullmatch(s)
                if am:
                    alias_var, src_var, target_val = (
                        am.group(1),
                        am.group(2),
                        int(am.group(3)),
                    )
                    _record_alias(toggle_aliases, alias_var, [src_var, target_val], pt_ns)
                    _record_default(
                        defaults,
                        alias_var,
                        1 if int(defaults.get(src_var, 0)) == target_val else 0,
                        pt_ns,
                    )
                    continue
                gm = assign_re.fullmatch(s)
                if gm:
                    alias_var, rhs = gm.group(1), gm.group(2).strip()
                    if (
                        '&&' in rhs
                        or '||' in rhs
                        or '!=' in rhs
                        or '!' in rhs
                    ) and '$' in rhs:
                        ev = _eval_toggle_rhs(rhs)
                        if ev is not None:
                            _record_default(defaults, alias_var, 1 if ev else 0, pt_ns)
                            vars_used = tuple(
                                sorted(set(re.findall(r'\$[\\\w]+', rhs)))
                            )
                            rhs_norm = re.sub(r'\s+', '', rhs)
                            single = _single_variable_or_values(rhs_norm)
                            if (
                                single is not None
                                and len(vars_used) == 1
                                and single[0] == vars_used[0]
                            ):
                                _record_alias(
                                    toggle_aliases,
                                    alias_var,
                                    [single[0], single[1]],
                                    pt_ns,
                                )
                            elif not set(vars_used).issubset(domains):
                                compound_entries.append(
                                    (alias_var, pt_ns, vars_used, rhs_norm, ev)
                                )

        by_var_group: dict[
            tuple[str, ...], dict[str, tuple[list[tuple[str, str]], bool]]
        ] = {}
        for alias_var, pt_ns, vars_used, rhs_norm, ev in compound_entries:
            grp = by_var_group.setdefault(vars_used, {})
            entry = grp.setdefault(rhs_norm, ([], ev))
            entry[0].append((alias_var, pt_ns))

        for vars_used, expr_map in by_var_group.items():
            clean_parts = [
                re.sub(
                    r'^swapvar_',
                    '',
                    v.lstrip('$').rsplit('\\', 1)[-1],
                    flags=re.IGNORECASE,
                )
                for v in vars_used
            ]
            if len(vars_used) == 1:
                synth_var = f'$swapvar_{clean_parts[0]}_alt'
            else:
                synth_var = '$swapvar_' + '_x_'.join(clean_parts)
            if len(expr_map) >= 2:
                default_state = 0
                for state_idx, (_rhs_norm, (aliases, ev)) in enumerate(
                    expr_map.items()
                ):
                    if ev:
                        default_state = state_idx
                    for a, a_ns in aliases:
                        _record_alias(toggle_aliases, a, [synth_var, state_idx], a_ns)
                defaults[synth_var] = default_state
            else:
                _rhs_norm, (aliases, ev) = next(iter(expr_map.items()))
                for a, a_ns in aliases:
                    _record_alias(toggle_aliases, a, [synth_var, 1], a_ns)
                defaults[synth_var] = 1 if ev else 0

    for flag, alias, flag_ns in _derived_flags(sections, domains, defaults):
        _record_alias(toggle_aliases, flag, alias, flag_ns, only_if_absent=True)

    for section in pt_sections:
        sec_ns = section.namespace
        for raw in section.lines:
            assignment = re.fullmatch(
                r'(\$[\\\w]+)\s*=\s*(.+)', raw.partition(';')[0].strip()
            )
            if not assignment:
                continue
            alias, expr = assignment.groups()
            variables = sorted(set(re.findall(r'\$[\\\w]+', expr)))
            if not variables or len(variables) > 3 or not set(variables).issubset(domains):
                continue
            if len(variables) == 1:
                variable = variables[0]
                first, last = domains[variable]
                predicate = re.sub(r'\$[\\\w]+', '$state', expr)
                states = list(range(first, last + 1))
                results = [
                    eval_default_expression(predicate, {'$state': value})
                    for value in states
                ]
                if not all(isinstance(result, bool) for result in results):
                    continue
                visible = [
                    value for value, result in zip(states, results) if result
                ]
                if visible and len(visible) < len(states):
                    _record_alias(toggle_aliases, alias, [variable, visible, states], sec_ns)
                    _record_default(
                        defaults,
                        alias,
                        int(defaults.get(variable, first) in visible),
                        sec_ns,
                    )
                continue

            # Multi-variable boolean expression over known switch domains
            # (e.g. `neiku2` / `neiyi2` in Mod 11a).
            states_by_axis = [
                list(range(domains[v][0], domains[v][1] + 1)) for v in variables
            ]
            if prod(map(len, states_by_axis)) > 1024:
                continue
            var_tokens = {v: f'$axis{i}' for i, v in enumerate(variables)}
            predicate = re.sub(
                r'\$[\\\w]+', lambda m: var_tokens[m.group(0)], expr
            )
            visible_rows = []
            valid_eval = True
            for combo in product(*states_by_axis):
                res = eval_condition_default(
                    predicate, dict(zip(var_tokens.values(), combo))
                )
                if res is None:
                    valid_eval = False
                    break
                if res:
                    visible_rows.append(combo)
            if not valid_eval or not visible_rows:
                continue
            projections = [
                sorted({row[i] for row in visible_rows})
                for i in range(len(variables))
            ]
            if set(product(*projections)) == set(visible_rows):
                terms = [
                    [name, selected, dom]
                    for name, selected, dom in zip(
                        variables, projections, states_by_axis
                    )
                    if selected != dom
                ]
                if len(terms) == 1:
                    _record_alias(toggle_aliases, alias, terms[0], sec_ns)
                elif terms:
                    _record_alias(toggle_aliases, alias, ['joint', terms], sec_ns)
            elif len(visible_rows) < prod(map(len, states_by_axis)):
                _record_alias(toggle_aliases, alias, ['expr', expr], sec_ns)
                cur_env = {
                    var_tokens[v]: defaults.get(v, domains[v][0])
                    for v in variables
                }
                cur_res = eval_condition_default(predicate, cur_env)
                if isinstance(cur_res, bool):
                    _record_default(defaults, alias, int(cur_res), sec_ns)

    # Generated draw flags declared but never written are static visibility guards.
    draw_flags = {
        name for name in defaults if name.casefold().startswith('$draw_component_')
    }
    writes = set()
    draw_type_flags = set()
    other_writes = set()
    for section in sections:
        for line in section.lines:
            match = re.match(
                r'^\s*(?:post\s+|pre\s+)?(\$[\\\w]+)\s*=(?!=)',
                line,
                re.IGNORECASE,
            )
            if match:
                writes.add(match[1].casefold())
                rhs = line[match.end() :].partition(';')[0].strip()
                if re.fullmatch(r'DRAW_TYPE\s*==\s*\d+', rhs, re.IGNORECASE):
                    draw_type_flags.add(match[1])
                elif rhs != '0' or section.name.casefold().startswith('key'):
                    other_writes.add(match[1].casefold())
    for name in sorted(draw_type_flags):
        if name.casefold() not in other_writes:
            toggle_aliases[name] = ['draw_type']
    for name in sorted(draw_flags):
        if name.casefold() not in writes:
            toggle_aliases[name] = []
    for section in sections:
        if not section.name.casefold().startswith('shaderoverride'):
            continue
        commands = [line.partition(';')[0].strip() for line in section.lines]
        for first, second in zip(commands, commands[1:]):
            assignment = re.fullmatch(r'(\$[\\\w]+)\s*=\s*1', first, re.IGNORECASE)
            if assignment and re.fullmatch(
                r'post\s+' + re.escape(assignment[1]) + r'\s*=\s*0',
                second,
                re.IGNORECASE,
            ):
                toggle_aliases.setdefault(assignment[1], ['shader_pass'])

    # Generalized translation-layer extraction. EFMI v1 mods (e.g. Tangtang)
    # compute derived boolean variables in an unconditional per-frame
    # CommandList instead of the conventional CommandListProcessToggles
    # section.  A variable qualifies as a pure derived flag when every write
    # to it is unconditional (no ``if`` context), assigns the same boolean
    # expression, and every referenced variable is either a finite-domain
    # variable or an already-extracted alias.  These become ``expr`` aliases
    # the export boolean solver substitutes recursively, so chained
    # derivations (``$v025 = $v043 && $v073``) work.
    assign_scan = re.compile(
        r'^(?:post\s+|pre\s+)?(\$[\\\w]+)\s*=(?!=)\s*(.+)$', re.IGNORECASE
    )
    bool_op_re = re.compile(r'==|!=|&&|\|\||<=|>=|<|>|!')
    writes_detail: dict[str, list[tuple[bool, str, str]]] = {}
    for section in sections:
        low = section.name.casefold()
        if low != 'present' and not low.startswith('commandlist'):
            continue
        depth = 0
        for raw in section.lines:
            line = raw.partition(';')[0].strip()
            if not line:
                continue
            llow = line.lower()
            if llow.startswith('if '):
                depth += 1
                continue
            if llow.startswith(('elif ', 'else if')) or llow == 'else':
                continue
            if llow == 'endif':
                depth = max(0, depth - 1)
                continue
            m = assign_scan.match(line)
            if m:
                writes_detail.setdefault(m.group(1), []).append(
                    (depth > 0, m.group(2).strip(), section.namespace)
                )

    expr_token_re = re.compile(
        r'^(?:[\s()!&|<>=+*/%\-]|\d+(?:\.\d+)?|\$[\\\w]+)+$'
    )
    alias_names = {k.casefold() for k in toggle_aliases}
    domain_names = {k.casefold() for k in domains}
    for _pass in range(6):
        progress = False
        for var, writes in sorted(writes_detail.items()):
            vcf = var.casefold()
            if vcf in alias_names or vcf in domain_names:
                continue
            if any(cond for cond, _, _ in writes):
                continue
            rhss = {rhs for _, rhs, _ in writes}
            if len(rhss) != 1:
                continue
            rhs_norm = re.sub(r'\s+', '', next(iter(rhss)))
            if not bool_op_re.search(rhs_norm):
                continue
            if not expr_token_re.fullmatch(rhs_norm):
                continue
            refs = sorted(set(re.findall(r'\$[\\\w]+', rhs_norm)))
            if not refs or var in refs:
                continue
            if not all(
                r.casefold() in domain_names or r.casefold() in alias_names
                for r in refs
            ):
                continue
            rhs_display = next(iter(rhss))
            ev = eval_condition_default(rhs_display, defaults)
            write_nss = {ns for _, _, ns in writes if ns}
            if not write_nss:
                _record_alias(toggle_aliases, var, ['expr', rhs_display], '')
                alias_names.add(vcf)
                if ev is not None:
                    _record_default(defaults, var, 1 if ev else 0, '')
            else:
                for ns in sorted(write_nss):
                    _record_alias(toggle_aliases, var, ['expr', rhs_display], ns)
                    alias_names.add(vcf)
                    q = _ns_qualify_var(var, ns)
                    if q:
                        alias_names.add(q.casefold())
                    if ev is not None:
                        _record_default(defaults, var, 1 if ev else 0, ns)
            progress = True
        if not progress:
            break
    return defaults, toggle_aliases
