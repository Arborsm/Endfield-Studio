"""Rewrite ``[Present]``-derived EFMI aliases back to their controller switch.

EFMI mods commonly derive a draw-condition variable from the real key-swap
controller inside ``[Present]``::

    $gilberta_gloves = ($arm_style == 4)
    if $arm_style == 0 || $arm_style == 4
      $swapvar_shoubi = 3
    elif $arm_style == 1
      $swapvar_shoubi = -1
    elif $arm_style == 2
      $swapvar_shoubi = 1
    else
      $swapvar_shoubi = 2
    endif

The draw conditions then talk about ``$swapvar_shoubi`` / ``$gilberta_gloves``,
which are not key swaps at all: a converter that treats them as independent
switches emits every variant at once, and a converter that cannot bind them drops
the variants entirely.  Substituting the controller value set (``$arm_style``)
keeps the author's intent and makes the ordinary switch pipeline work.

Only complete, mutually exclusive if/elif/else chains over a single controller and
plain boolean aliases of one controller value are recognised; anything else is
left untouched so a partially understood derivation can never corrupt conditions.
"""
from __future__ import annotations

import re
from typing import Any, Iterable

_GUARD_ATOM_RE = re.compile(r'^\(?\s*\$([\\\w]+)\s*(==|!=)\s*(-?\d+)\s*\)?$')
_ASSIGN_RE = re.compile(r'^\$([\\\w]+)\s*=\s*(-?\d+)$')
_IDENTITY_ASSIGN_RE = re.compile(r'^\$([\\\w]+)\s*=\s*\$([\\\w]+)$')
_ALIAS_RE = re.compile(r'^\$([\\\w]+)\s*=\s*(\(.+\))$')
_IF_RE = re.compile(r'^if\s+(.+)$', re.IGNORECASE)
_ELIF_RE = re.compile(r'^(?:elif|else\s+if)\s+(.+)$', re.IGNORECASE)
_ENDIF = 'endif'

__all__ = [
    'collect_present_derivations',
    'collect_present_identity_copies',
    'expand_derived_conditions',
    'rewrite_condition',
]


def _clean(line: str) -> str:
    return line.partition(';')[0].strip()


def _unwrap(expr: str) -> str:
    text = expr.strip()
    while text.startswith('(') and text.endswith(')'):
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


def _guard_values(expr: str) -> tuple[str, frozenset[int], bool] | None:
    """Return ``(controller, values, negated)`` for a single-controller guard."""
    text = _unwrap(expr)
    if not text:
        return None
    parts = [part.strip() for part in re.split(r'\|\|', text)]
    controller = ''
    operator = ''
    values: set[int] = set()
    for part in parts:
        match = _GUARD_ATOM_RE.fullmatch(part)
        if not match:
            return None
        var, op, number = match.group(1), match.group(2), int(match.group(3))
        if not controller:
            controller, operator = var, op
        elif controller != var or operator != op:
            return None
        if op == '==':
            values.add(number)
        else:
            values.update()  # `!=` chains are rare; keep parsing strict below
    if not controller or not values:
        return None
    return controller, frozenset(values), operator == '!='


def _controller_domain(
    controller: str, key_swaps: dict[str, Any] | None, seen: Iterable[int]
) -> set[int]:
    for name, info in (key_swaps or {}).items():
        if name.casefold() == f'${controller}'.casefold():
            values = [int(v) for v in (info.get('values') or [])
                      if isinstance(v, (int, float))]
            if values:
                return set(values)
    return set(seen)


def collect_present_derivations(
    sections: list[Any],
    key_swaps: dict[str, Any] | None = None,
) -> dict[str, dict[str, Any]]:
    """Return ``{derived_var: {'controller': '$c', 'values': {value: frozenset}}}``."""
    derivations: dict[str, dict[str, Any]] = {}
    swaps_cf = {name.casefold() for name in (key_swaps or {})}

    for section in sections:
        if section.name.casefold() != 'present':
            continue
        lines = [_clean(raw) for raw in section.lines]
        index = 0
        while index < len(lines):
            line = lines[index]
            alias = _ALIAS_RE.fullmatch(line)
            if alias:
                variable, guard = alias.group(1), _guard_values(alias.group(2))
                if guard is not None and f'${variable}'.casefold() not in swaps_cf:
                    controller, chosen, negated = guard
                    if not negated:
                        domain = _controller_domain(controller, key_swaps, chosen)
                        derivations[f'${variable}'] = {
                            'controller': f'${controller}',
                            'values': {
                                1: chosen,
                                0: frozenset(domain - set(chosen)),
                            },
                            'boolean': True,
                        }
                index += 1
                continue
            if _IF_RE.match(line):
                consumed = _parse_chain(lines, index, key_swaps, swaps_cf, derivations)
                index = consumed or index + 1
                continue
            index += 1
    return derivations


def _parse_chain(
    lines: list[str],
    start: int,
    key_swaps: dict[str, Any] | None,
    swaps_cf: set[str],
    derivations: dict[str, dict[str, Any]],
) -> int | None:
    """Parse an if/elif/else chain that maps one controller to one integer."""
    branches: list[tuple[str | None, str]] = []
    index = start
    condition: str | None = lines[index][3:].strip() if _IF_RE.match(lines[index]) else None
    if condition is None:
        return None
    while True:
        index += 1
        if index + 1 >= len(lines) + 1:
            return None
        if index >= len(lines):
            return None
        assignment = _ASSIGN_RE.fullmatch(lines[index])
        if not assignment:
            return None
        branches.append((condition, lines[index]))
        index += 1
        if index >= len(lines):
            return None
        line = lines[index]
        if _ENDIF == line.casefold():
            has_else = any(cond is None for cond, _ in branches)
            if not has_else:
                return None
            index += 1
            break
        elif_match = _ELIF_RE.match(line)
        if elif_match:
            condition = elif_match.group(1).strip()
            continue
        if line.casefold() == 'else':
            condition = None
            continue
        return None

    variable = ''
    # ``None`` keys the `else` branch; `-1` is a real assigned value here.
    mapping: dict[int | None, set[int]] = {}
    controller = ''
    negated_any = False
    for cond, statement in branches:
        assigned = _ASSIGN_RE.fullmatch(statement)
        value = int(assigned.group(2))
        if not variable:
            variable = assigned.group(1)
        elif variable != assigned.group(1):
            return None
        if cond is None:
            mapping.setdefault(None, set()).add(value)
            continue
        guard = _guard_values(cond)
        if guard is None:
            return None
        ctrl, values, negated = guard
        if not controller:
            controller = ctrl
        elif controller != ctrl:
            return None
        negated_any = negated_any or negated
        if negated:
            return None
        mapping.setdefault(value, set()).update(values)

    if not variable or not controller or negated_any:
        return None
    if f'${variable}'.casefold() in swaps_cf:
        return None

    values_map: dict[int, frozenset[int]] = {}
    for value, ctrl_values in mapping.items():
        if value is None:
            continue
        values_map[value] = frozenset(ctrl_values)
    else_value = next(iter(mapping.get(None, ())), None)
    if else_value is None:
        return None
    domain = _controller_domain(
        controller, key_swaps, [v for values in values_map.values() for v in values]
    )
    covered: set[int] = set()
    for values in values_map.values():
        covered |= set(values)
    remainder = frozenset(domain - covered)
    if not remainder:
        return None
    values_map[else_value] = remainder
    derivations[f'${variable}'] = {'controller': f'${controller}', 'values': values_map}
    return index


def collect_present_identity_copies(
    sections: list[Any],
    known_switches: dict[str, Any] | None = None,
) -> dict[str, str]:
    """Return ``{'$dst': '$src'}`` for unconditional ``[Present]`` identity copies.

    QAQM dual-bridge mods commonly update ``Bridge_A\\var_value_N`` in one INI
    and copy it unconditionally inside ``[Present]`` to
    ``Bridge_B\\var_key_N = Bridge_A\\var_value_N`` while draw conditions only
    read ``key_N``.  Only top-level (``if_depth == 0``), conflict-free copies
    whose RHS is a known switch and whose LHS is not already a known switch are
    returned.
    """
    canonical_swaps = {name.casefold(): name for name in (known_switches or {})}
    if not canonical_swaps:
        return {}
    candidates: dict[str, tuple[str, str]] = {}
    all_writes: dict[str, set[str]] = {}
    for section in sections:
        if section.name.casefold() != 'present':
            continue
        if_depth = 0
        for raw in section.lines:
            line = _clean(raw)
            if not line:
                continue
            low = line.casefold()
            if low.startswith('if '):
                if_depth += 1
                continue
            if low == 'endif' or low.startswith('endif '):
                if_depth = max(0, if_depth - 1)
                continue
            wm = re.match(r'^\$([\\\w]+)\s*=(?!=)\s*(.+)$', line)
            if not wm:
                continue
            dst_raw = '$' + wm.group(1)
            dst_cf = dst_raw.casefold()
            rhs = wm.group(2).strip()
            all_writes.setdefault(dst_cf, set()).add(rhs.casefold() if if_depth == 0 else f'<cond:{if_depth}>:{rhs.casefold()}')
            if if_depth != 0:
                continue
            im = _IDENTITY_ASSIGN_RE.fullmatch(line)
            if not im:
                continue
            src_raw = '$' + im.group(2)
            src_cf = src_raw.casefold()
            if dst_cf == src_cf or dst_cf in canonical_swaps:
                continue
            src_canon = canonical_swaps.get(src_cf)
            if src_canon is None:
                continue
            candidates[dst_cf] = (dst_raw, src_canon)
    result: dict[str, str] = {}
    for dst_cf, (dst_raw, src_canon) in candidates.items():
        if all_writes.get(dst_cf) == {src_canon.casefold()}:
            result[dst_raw] = src_canon
    return result


def _controller_expression(controller: str, values: frozenset[int]) -> str:
    if not values:
        return '(0)'
    ordered = sorted(values)
    return '(' + ' || '.join(f'{controller} == {value}' for value in ordered) + ')'


def rewrite_condition(condition: str, derivations: dict[str, dict[str, Any]]) -> str:
    """Substitute derived variables in ``condition`` with their controller sets."""
    text = str(condition or '')
    for variable, info in sorted(
        derivations.items(), key=lambda kv: len(kv[0]), reverse=True
    ):
        controller = info['controller']
        if info.get('identity'):
            id_pat = re.compile(re.escape(variable) + r'(?![\\\w])', re.IGNORECASE)
            text = id_pat.sub(lambda _m, c=controller: c, text)
            continue
        pattern = re.compile(
            re.escape(variable) + r'\s*(==|!=)\s*(-?\d+)',
            re.IGNORECASE,
        )
        table: dict[int, frozenset[int]] = info['values']

        boolean = bool(info.get('boolean'))

        def replace(match: re.Match[str], controller: str = controller,
                    table: dict[int, frozenset[int]] = table,
                    boolean: bool = boolean) -> str:
            operator, number = match.group(1), int(match.group(2))
            if boolean:
                expression = _controller_expression(controller, table.get(1, frozenset()))
                positive = (operator == '==' and number == 1) or (
                    operator == '!=' and number == 0
                )
                return expression if positive else f'!{expression}'
            chosen = table.get(number, frozenset())
            expression = _controller_expression(controller, chosen)
            return expression if operator == '==' else f'!{expression}'

        text = pattern.sub(replace, text)
    return text


def _rewrite_color_binding_keys(
    bindings: dict[str, dict[str, str]] | None,
    derivations: dict[str, dict[str, Any]],
) -> int:
    if not bindings:
        return 0
    changed = 0
    rebuilt: dict[str, dict[str, str]] = {}
    for cond_key, arm in bindings.items():
        updated = rewrite_condition(str(cond_key), derivations)
        changed += int(updated != str(cond_key))
        rebuilt.setdefault(updated, {}).update(arm)
    if changed:
        bindings.clear()
        bindings.update(rebuilt)
    return changed


def expand_derived_conditions(
    components: dict[int, Any], derivations: dict[str, dict[str, Any]]
) -> int:
    """Rewrite every draw/pass-through condition in place; returns the count."""
    if not derivations:
        return 0
    rewritten = 0
    for component in components.values():
        for draw in component.draws:
            new_conditions = []
            for condition in draw.conditions:
                updated = rewrite_condition(condition, derivations)
                rewritten += int(updated != condition)
                new_conditions.append(updated)
            draw.conditions = new_conditions
            if draw.geometry_conditions:
                draw.geometry_conditions = [
                    rewrite_condition(cond, derivations)
                    for cond in draw.geometry_conditions
                ]
            if draw.cutout_refs:
                draw.cutout_refs = [
                    (tuple(rewrite_condition(cond, derivations) for cond in conds), res)
                    for conds, res in draw.cutout_refs
                ]
            rewritten += _rewrite_color_binding_keys(
                getattr(draw, 'color_bindings', None), derivations
            )
        rewritten += _rewrite_color_binding_keys(
            getattr(component, 'color_bindings', None), derivations
        )
        if component.pass_through_conditions:
            component.pass_through_conditions = [
                tuple(rewrite_condition(cond, derivations) for cond in stack)
                for stack in component.pass_through_conditions
            ]
        if component.vanilla_fallback_conditions:
            component.vanilla_fallback_conditions = [
                rewrite_condition(cond, derivations)
                for cond in component.vanilla_fallback_conditions
            ]
    return rewritten
