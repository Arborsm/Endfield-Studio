"""Canonical switch-state domain, condition intersection, and default visibility.

Consolidates EFMI switch variable domain/initial-value resolution and
pass-through draw default-visibility checks used across the EFMI/BEM pipelines
and viewer bridges.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
import re

from studio.pipeline.efmi.expressions import eval_condition_default
from studio.pipeline.efmi.switch_names import switch_aliases_for

#: Namespaced EFMI variables keep their namespace prefix; matching only the
#: first ``$word`` would silently collapse ``$\A\style`` and ``$\B\style``.
_VARIABLE_RE = re.compile(r'\$[\\\w]+')

__all__ = [
    'classify_meta_control_switches',
    'condition_variables',
    'intersect_switch_conditions',
    'pass_through_visible',
    'switch_states',
    'visible_at_defaults',
]


def condition_variables(conditions: Iterable[str] | None) -> set[str]:
    """Return the ``$variable`` names referenced by ``conditions``.

    Args:
        conditions: Optional iterable of raw INI condition expressions.

    Returns:
        Set of ``$``-prefixed variable names appearing in the expressions.
    """
    found: set[str] = set()
    for condition in conditions or ():
        found.update(_VARIABLE_RE.findall(str(condition)))
    return found


def visible_at_defaults(
    conditions: Iterable[str] | None,
    defaults: Mapping[str, int],
    switch_variables: Iterable[str] | None = None,
) -> bool:
    """Return True when no switch condition blocks a draw at default values.

    Conditions that only reference framework/runtime variables (not a key-swap
    variable) are ignored because their INI default says nothing about runtime
    reachability.

    Args:
        conditions: Active condition expressions for a single draw.
        defaults: Declared INI variable defaults keyed by ``$variable``.
        switch_variables: Known key-swap variable names.

    Returns:
        True if the draw can run at default switch values, False otherwise.
    """
    known = set(switch_variables or ())
    if not known:
        return True
    for condition in conditions or ():
        variables = condition_variables([condition])
        # Conditions that mix runtime/framework variables (e.g.
        # `$mask && $mod_enabled`) cannot be judged from INI defaults; stay
        # conservative and keep the draw.
        if not variables or not variables <= known:
            continue
        if eval_condition_default(str(condition), dict(defaults)) is False:
            return False
    return True


def pass_through_visible(
    condition_stacks: Iterable[Iterable[str]] | None,
    defaults: Mapping[str, int],
    switch_variables: Iterable[str] | None = None,
) -> bool:
    """Return True when at least one pass-through draw runs at default values.

    Several EFMI patterns depend on runtime toggle variables without owning an
    author mesh: ``drawindexed = INDEX_COUNT, FIRST_INDEX, FIRST_VERTEX`` inside
    ``if $mask == 1`` redraws the native renderer. EFF can only hide a native
    renderer unconditionally (``[Replace] handling=skip``), so the converter
    reproduces the default state when every pass-through draw is blocked.

    Args:
        condition_stacks: Active condition stack for each placeholder draw
            (``[]`` for an unconditional ``draw = from_caller``).
        defaults: Declared INI variable defaults keyed by ``$variable``.
        switch_variables: Known key-swap variable names.

    Returns:
        True if no placeholder stacks exist or at least one stack is visible at
        default switch values.
    """
    stacks = list(condition_stacks or ())
    if not stacks:
        return True
    return any(
        visible_at_defaults(stack, defaults, switch_variables)
        for stack in stacks
    )


def intersect_switch_conditions(
    conditions: Iterable[tuple[str, int | Iterable[int]]],
) -> dict[str, tuple[int, ...]] | None:
    """Intersect per-variable switch state constraints for an object variant.

    Args:
        conditions: Pairs of ``(variable, allowed_value_or_values)``. Variable
            lookup is case-insensitive while preserving the first seen spelling.

    Returns:
        Mapping from canonical variable name to sorted tuple of allowed state
        integers, or ``None`` if any variable's intersection is empty
        (unreachable variant).
    """
    allowed: dict[str, set[int]] = {}
    spellings: dict[str, str] = {}
    for variable, values in conditions:
        variable = spellings.setdefault(variable.casefold(), variable)
        if isinstance(values, int):
            state_iter: Iterable[int] = (values,)
        else:
            state_iter = values
        states = set(state_iter)
        if variable in allowed:
            states.intersection_update(allowed[variable])
        if not states:
            return None
        allowed[variable] = states
    return {
        variable: tuple(sorted(states)) for variable, states in allowed.items()
    }


def switch_states(
    variable: str,
    declared: Iterable[int | float],
    observed: Iterable[int],
    defaults: Mapping[str, int],
) -> tuple[list[int], int]:
    """Resolve the ordered state domain and initial default for a switch.

    Preserves explicit ``[Key*]`` cycle order before appending additional
    observed draw/colour states, expands single-state booleans to ``[0, 1]`` or
    ``[v, v + 1]``, and falls back to ``1`` when only state ``1`` is observed
    without an explicit default.

    Args:
        variable: Switch variable name (e.g. ``'$coat'``).
        declared: Cycle values declared in ``[Key*]`` sections.
        observed: State values observed across draw/material conditions.
        defaults: Declared INI variable defaults keyed by ``$variable``.

    Returns:
        Tuple of ``(ordered_values, default_value)``.
    """
    values = list(
        dict.fromkeys(int(v) for v in declared if isinstance(v, (int, float)))
    )
    seen = set(observed)
    for value in sorted(seen):
        if value not in values:
            values.append(value)
    if not values or values in ([0], [1]):
        values = [0, 1]
    elif len(values) == 1:
        values.append(values[0] + 1)
    fallback = 1 if 1 in seen and 0 not in seen else values[0]
    default_raw = defaults.get(variable)
    if default_raw is None and '\\' in variable:
        # Machine-rewritten persist variables commonly keep only the leaf
        # `$foo = 1` declaration while runtime conditions use the full
        # `$\Namespace\...\foo` spelling.
        default_raw = defaults.get('$' + variable.rsplit('\\', 1)[-1])
    if default_raw is None:
        variable_cf = variable.casefold()
        leaf_cf = (
            ('$' + variable.rsplit('\\', 1)[-1]).casefold()
            if '\\' in variable
            else ''
        )
        for key, value in defaults.items():
            key_cf = str(key).casefold()
            if key_cf == variable_cf or (leaf_cf and key_cf == leaf_cf):
                default_raw = value
                break
    default = int(default_raw) if default_raw is not None else fallback
    return values, default if default in values else values[0]


_FULL_VAR_RE = re.compile(r'\$[\\\w]+')
_META_ASSIGN_RE = re.compile(
    r'^(?:(?:post|pre|local)\s+)?(\$[\\\w]+)\s*=(?!=)\s*(.+)$', re.IGNORECASE
)
_META_RENDER_CMD_RE = re.compile(
    r'^(?:(?:pre|post)\s+)?(?:draw\w*|handling|ib|vb\d+|ps-t\d+|this)\s*=',
    re.IGNORECASE,
)


def _norm_switch_name(value: object) -> str:
    s = str(value or '').strip()
    if s and not s.startswith('$'):
        s = '$' + s
    return s


def classify_meta_control_switches(parsed: object) -> dict[str, list[str]]:
    """Identify menu/batch meta-control switches (e.g. "all on / all off").

    Returns ``{switch_var: [mutated_other_switch_vars...]}`` for every declared
    ``key_swaps`` variable that:

    1. Never appears in any draw condition, vanilla fallback, cutout, color
       binding, texture/IB override, toggle alias, shape control, or
       ``[TextureOverride*]`` condition.
    2. Guards (or directly shares a ``[Key*]`` section with) assignments to at
       least one other declared switch variable (or >= 2 distinct other
       ``$variables``) without issuing any geometry/texture/skip commands.
    """
    key_swaps: Mapping[str, object] = getattr(parsed, 'key_swaps', None) or {}
    if not key_swaps:
        return {}

    aliases = switch_aliases_for(parsed)
    declared_by_cf = {str(name).casefold(): str(name) for name in key_swaps}

    def _resolve(name: object) -> str:
        token = _norm_switch_name(name)
        if not token:
            return ''
        return aliases.get(token.casefold(), token)

    def _declared(name: object) -> str | None:
        return declared_by_cf.get(_resolve(name).casefold())

    render_referenced: set[str] = set()

    def _mark_expr(text: object) -> None:
        for tok in _FULL_VAR_RE.findall(str(text or '')):
            actual = _declared(tok)
            if actual is not None:
                render_referenced.add(actual.casefold())

    for comp in (getattr(parsed, 'components', None) or {}).values():
        for cond in getattr(comp, 'vanilla_fallback_conditions', ()) or ():
            _mark_expr(cond)
        for cond in getattr(comp, 'entry_conditions', ()) or ():
            _mark_expr(cond)
        for stack in getattr(comp, 'pass_through_conditions', ()) or ():
            for cond in stack:
                _mark_expr(cond)
        for cond in getattr(comp, 'color_bindings', None) or ():
            _mark_expr(cond)
        for draw in getattr(comp, 'draws', ()) or ():
            for cond in getattr(draw, 'conditions', ()) or ():
                _mark_expr(cond)
            for cond in getattr(draw, 'color_bindings', None) or ():
                _mark_expr(cond)
            for c_conds, _res in getattr(draw, 'cutout_refs', ()) or ():
                for cond in c_conds:
                    _mark_expr(cond)

    for ov in getattr(parsed, 'conditional_texture_overrides', ()) or ():
        if isinstance(ov, Mapping):
            for cond in ov.get('conditions') or ():
                _mark_expr(cond)
    for nib in getattr(parsed, 'native_ib_overrides', ()) or ():
        for cond in getattr(nib, 'conditions', ()) or ():
            _mark_expr(cond)

    for alias_k, alias_v in (getattr(parsed, 'toggle_aliases', None) or {}).items():
        _mark_expr(alias_k)
        _mark_expr(alias_v)

    for sc_k, sc_v in (getattr(parsed, 'shape_controls', None) or {}).items():
        _mark_expr(sc_k)
        driver = getattr(sc_v, 'driver_var', None)
        if driver:
            _mark_expr(driver)

    sections = (
        getattr(parsed, 'controller_sections', None)
        or getattr(parsed, 'all_sections', None)
        or ()
    )
    for sec in sections:
        sec_low = str(getattr(sec, 'name', '') or '').casefold()
        if sec_low.startswith('textureoverride'):
            for raw in getattr(sec, 'lines', ()) or ():
                line = str(raw).partition(';')[0].strip()
                if line.lower().startswith(('if ', 'elif ', 'else if ')):
                    _mark_expr(line)

    candidates = [
        str(v) for v in key_swaps
        if str(v).casefold() not in render_referenced
    ]
    if not candidates:
        return {}

    candidate_cf = {cvar.casefold() for cvar in candidates}

    def _candidate(name: object) -> str | None:
        actual = _declared(name)
        if actual is not None and actual.casefold() in candidate_cf:
            return actual
        return None

    def _mentioned_candidates(text: object) -> set[str]:
        mentioned: set[str] = set()
        for tok in _FULL_VAR_RE.findall(str(text or '')):
            cand = _candidate(tok)
            if cand is not None:
                mentioned.add(cand)
        return mentioned

    writes_by_cand: dict[str, set[str]] = {c: set() for c in candidates}
    switch_writes_by_cand: dict[str, set[str]] = {c: set() for c in candidates}
    render_touched: set[str] = set()

    for sec in sections:
        sec_low = str(getattr(sec, 'name', '') or '').casefold()
        if sec_low == 'constants':
            continue
        lines = getattr(sec, 'lines', ()) or ()
        if sec_low.startswith('key'):
            kv = getattr(sec, 'kv', None) or {}
            key_cands = [
                cand
                for raw_k in kv
                if str(raw_k).startswith('$')
                for cand in (_candidate(raw_k),)
                if cand is not None
            ]
            if key_cands:
                for raw_k in kv:
                    if not str(raw_k).startswith('$'):
                        continue
                    own = _candidate(raw_k)
                    other_switch = _declared(raw_k)
                    for cvar in key_cands:
                        if own is not None and own.casefold() == cvar.casefold():
                            continue
                        writes_by_cand[cvar].add(str(raw_k))
                        if other_switch and other_switch.casefold() != cvar.casefold():
                            switch_writes_by_cand[cvar].add(other_switch)
            continue

        if not (sec_low == 'present' or sec_low.startswith('commandlist')):
            continue

        cond_stack: list[set[str]] = []
        for raw in lines:
            line = str(raw).partition(';')[0].strip()
            if not line:
                continue
            low = line.lower()
            if low.startswith('if '):
                mentioned = _mentioned_candidates(line[3:])
                cond_stack.append(mentioned)
                continue
            if low.startswith('elif '):
                mentioned = _mentioned_candidates(line[5:])
                if cond_stack:
                    cond_stack[-1] = cond_stack[-1] | mentioned
                continue
            if low.startswith('else if '):
                mentioned = _mentioned_candidates(line[8:])
                if cond_stack:
                    cond_stack[-1] = cond_stack[-1] | mentioned
                continue
            if low == 'else':
                continue
            if low == 'endif':
                if cond_stack:
                    cond_stack.pop()
                continue

            active_cands: set[str] = set()
            for frame in cond_stack:
                active_cands |= frame
            if not active_cands:
                continue

            if _META_RENDER_CMD_RE.match(line):
                render_touched |= active_cands
                continue

            am = _META_ASSIGN_RE.match(line)
            if am:
                lhs = am.group(1)
                lhs_switch = _declared(lhs)
                for cvar in active_cands:
                    if lhs_switch is not None and lhs_switch.casefold() == cvar.casefold():
                        continue
                    writes_by_cand[cvar].add(lhs)
                    if lhs_switch is not None and lhs_switch.casefold() != cvar.casefold():
                        switch_writes_by_cand[cvar].add(lhs_switch)

    meta_controls: dict[str, list[str]] = {}
    for cvar in sorted(candidates):
        if cvar in render_touched:
            continue
        if switch_writes_by_cand[cvar]:
            meta_controls[cvar] = sorted(switch_writes_by_cand[cvar])
        elif len(writes_by_cand[cvar]) >= 2:
            meta_controls[cvar] = sorted(writes_by_cand[cvar])
    return meta_controls
