"""Per-state draw plan for a parsed mod: what the author draws in each switch state.

The Blender exporter turns draw conditions into EFF ``visible=`` expressions.
This module answers the pure-Python question other passes need before Blender
runs (for example whether an official-body base Part is ever required): for
every user-selectable switch state, which author draws cover a component, and
is the official (vanilla) geometry still drawn underneath them?

Conditions are solved with the exporter's own solver
(``studio.pipeline.blender.export.conditions``: the same finite-domain box
algebra that produces the exported ``visible=`` expressions, which imports no
``bpy``), so the plan and the export cannot disagree.  A draw's condition stack
becomes a set of Cartesian boxes over the switch variables; a state shows the
draw when it lies inside one of them.  Runtime-only gates (``$lod_level``,
``ps``/``vs``, ``$jet_mode_active`` ...) are not user state: the solver already
folds them to their steady value and reports the rest as an unknown guard,
which this plan treats as visible (never hide geometry on a guess).

State enumeration is the Cartesian product of the user switch domains the
parser resolved (``ParsedMod.key_swaps`` / ``float_key_swaps``, which already
include panel cycles and the ``$draw_*`` -> ``$swapvar_toggle_*`` foldings).
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from itertools import product
import math
import re
from typing import Any

from studio.pipeline.blender.export.conditions import _KIND_FALSE
from studio.pipeline.blender.export.conditions import _KIND_GUARD
from studio.pipeline.blender.export.conditions import _KIND_TRUE
from studio.pipeline.blender.export.conditions import _EvalContext
from studio.pipeline.blender.export.conditions import _is_efmi_framework_guard_var
from studio.pipeline.blender.export.conditions import _parse_boolean_ast
from studio.pipeline.blender.export.conditions import combine_conditions
from studio.pipeline.efmi.model import ParsedMod
from studio.pipeline.efmi.switch_names import variable_tail
from studio.pipeline.efmi.time_variables import parsed_time_variables
from studio.pipeline.efmi.visibility import is_runtime_scope_variable

__all__ = [
    'DEFAULT_MAX_STATES',
    'UNKNOWN',
    'ComponentPlan',
    'DrawPlan',
    'PlannedDraw',
    'build_draw_plan',
    'collect_switch_domains',
    'expand_condition',
    'expand_toggle_aliases',
]

DEFAULT_MAX_STATES = 200

#: Reported for a yes/no fact that depends on a condition which is not a user
#: switch expression (neither provable true nor false from the mod alone).
UNKNOWN = 'unknown'

_VAR_RE = re.compile(r'\$[\\\w]+')
_DRAW_FLAG_RE = re.compile(
    r'^\$draw_(?:component_|c)\d+_(?:component_\d+_)?[0-9a-f]{8}(?:_\d{3})?$',
    re.IGNORECASE,
)
_PAREN_EXPR_RE = re.compile(r'^(\$[\\\w]+)\s*=\s*(\(.+\))$')
_EQ_EXPR_RE = re.compile(r'^(\$[\\\w]+)\s*=\s*(\$[\\\w]+)\s*==\s*(-?\d+)$')


@dataclass(frozen=True)
class PlannedDraw:
    """One draw as it applies in one switch state."""

    first: int
    count: int
    textures: dict[str, str]
    cutout_refs: tuple[tuple[tuple[str, ...], str], ...]
    ttl: bool
    mesh_name: str
    source: str = 'draw'  # ``draw``: author geometry, ``vanilla``: official redraw
    #: Ordinal of the originating ``ComponentDef.draws`` entry.  Draw ranges
    #: alone are not unique: two draws may use the same ``first``/``count`` of
    #: different rebound buffers, or the same range under different conditions.
    source_index: int | None = None

    @property
    def triangles(self) -> int:
        return self.count // 3


@dataclass
class ComponentPlan:
    """Per-state draws of one component and how the original geometry is treated."""

    component_id: int
    #: ``{state_key: [PlannedDraw, ...]}``
    states: dict[str, list[PlannedDraw]] = field(default_factory=dict)
    taken_over: bool = False
    ib_skip_only: bool = False
    vanilla_fallback_conditions: list[str] = field(default_factory=list)
    #: State keys in which no author draw covers the component.  When the plan
    #: is truncated these are the uncovered *sampled* states, not all of them;
    #: ``always_covered`` is the conclusion that holds for every state.
    uncovered_states: list[str] = field(default_factory=list)
    #: True when a draw that no switch or runtime gate restricts covers every
    #: state.  This holds whatever the sample, unlike an empty
    #: ``uncovered_states`` under truncation.
    always_covered: bool = False
    #: State keys whose author draws are gated by a non-user runtime condition.
    runtime_gated_states: list[str] = field(default_factory=list)

    def vanilla_drawn(self, state_key: str) -> bool | str:
        """Return whether the official geometry is drawn in ``state_key``.

        A taken-over component never draws the official geometry: its entry
        point skipped the original and only the author's list draws.  An
        unconditional ``ib_skip_only`` override suppresses it the same way.  A
        conditional skip restores the official geometry only where
        ``vanilla_fallback_conditions`` holds; that condition is a runtime
        scope guard rather than a user switch, so it is reported as ``UNKNOWN``
        instead of being guessed per state.
        """
        if self.taken_over or self.ib_skip_only:
            return False
        if self.vanilla_fallback_conditions:
            return UNKNOWN
        return True


@dataclass
class DrawPlan:
    """``DrawPlan.components[cid].states[state_key]`` -> draws shown in that state."""

    components: dict[int, ComponentPlan]
    #: ``{variable: [values...]}`` in enumeration order.
    switch_domains: dict[str, list[int | float]]
    state_keys: list[str]
    default_state_key: str
    total_state_count: int
    #: True when ``state_keys`` is a sample of ``total_state_count`` states.
    #: Every per-state list (``ComponentPlan.states``, ``uncovered_states``,
    #: ``vanilla_drawn``) then describes the sampled states only: "uncovered in
    #: no sampled state" does not mean "covered in every state".
    truncated: bool
    max_states: int
    #: Variables referenced by conditions but held at their default instead of
    #: being enumerated, with the reason.
    non_user: dict[str, str]
    #: Condition variables with no known domain and no declared default.
    unknown_variables: list[str]

    @property
    def states(self) -> dict[int, dict[str, list[PlannedDraw]]]:
        return {cid: plan.states for cid, plan in self.components.items()}

    def to_json(self) -> dict[str, Any]:
        """Return a JSON-serialisable summary for reports and audits."""
        return {
            'switch_domains': self.switch_domains,
            'state_count': len(self.state_keys),
            'total_state_count': self.total_state_count,
            'truncated': self.truncated,
            'max_states': self.max_states,
            'non_user': self.non_user,
            'unknown_variables': self.unknown_variables,
            'default_state_key': self.default_state_key,
            'components': {
                str(cid): {
                    'taken_over': plan.taken_over,
                    'ib_skip_only': plan.ib_skip_only,
                    'vanilla_fallback_conditions': list(
                        plan.vanilla_fallback_conditions
                    ),
                    'always_covered': plan.always_covered,
                    'uncovered_states': list(plan.uncovered_states),
                    'runtime_gated_states': list(plan.runtime_gated_states),
                    'vanilla_drawn': {
                        key: plan.vanilla_drawn(key) for key in self.state_keys
                    },
                    'states': {
                        key: [
                            {
                                'mesh': draw.mesh_name,
                                'first': draw.first,
                                'count': draw.count,
                                'ttl': draw.ttl,
                                'source': draw.source,
                                'textures': dict(draw.textures),
                            }
                            for draw in draws
                        ]
                        for key, draws in plan.states.items()
                    },
                }
                for cid, plan in sorted(self.components.items())
            },
        }


def _number(value: Any) -> int | float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(float(value)):
        return None
    number = float(value)
    return int(number) if number.is_integer() else number


_COMPARISON = re.compile(r'(\$[\\\w]+)\s*(?:==|!=)\s*(-?\d+)(?![\w.])')


def synthesize_persist_switch_domains(
    condition_texts: Iterable[str],
    persist_variables: Iterable[str],
    switch_domains: dict[str, list[int]],
    float_switch_domains: dict[str, Any],
    dynamic_variables: Iterable[str],
    key_swaps: dict[str, dict[str, Any]],
    efmi_defaults: Mapping[str, Any],
    *, legacy_names: bool = True,
) -> list[str]:
    """Complete finite domains before solving, in the same order for plan and export.

    New scenes already carry scoped names. Only older snapshots lack section
    ownership: there a short/full pair is usable if no other namespace claims it.
    """
    text = '\n'.join(condition_texts)
    referenced = set(_VAR_RE.findall(text))
    persist = set(persist_variables)
    dynamic = {name.casefold() for name in dynamic_variables}
    observed: dict[str, set[int]] = {}
    for var, value in _COMPARISON.findall(text):
        observed.setdefault(var, set()).add(int(value))
    if legacy_names:
        owners: dict[str, set[str]] = {}
        for name in persist | referenced | key_swaps.keys() | float_switch_domains.keys() | switch_domains.keys():
            if '\\' in name:
                owners.setdefault(variable_tail(name).casefold(), set()).add(name.casefold())
        known = {name.casefold(): name for name in key_swaps}
        for name in sorted(referenced - switch_domains.keys()):
            tail = variable_tail(name).casefold()
            candidates = owners.get(tail, set())
            if len(candidates) != 1:
                continue
            source = known.get(tail if '\\' in name else next(iter(candidates)))
            if not source or source not in switch_domains or name in key_swaps:
                continue
            if '\\' in name and (name not in persist or not key_swaps[source].get('key')
                                   or source in float_switch_domains):
                continue
            key_swaps[name] = dict(key_swaps[source])
            switch_domains[name] = list(switch_domains[source])
            if source in float_switch_domains:
                float_switch_domains[name] = float_switch_domains[source]

    synthesized: list[str] = []
    for var in sorted(referenced & (persist | switch_domains.keys())):
        if (var in float_switch_domains or var.casefold() in dynamic
                or _is_efmi_framework_guard_var(var, key_swaps) or _DRAW_FLAG_RE.fullmatch(var)):
            continue
        cycle = switch_domains.get(var, [])
        values = observed.get(var, set())
        if len(cycle) >= 2 and values.issubset(cycle):
            continue
        default = _number(efmi_defaults.get(var))
        if isinstance(default, int) and not cycle:
            values.add(default)
        if len(values.union(cycle)) < 2:
            values.update((0, 1))
        domain = list(dict.fromkeys(cycle)) + sorted(values.difference(cycle))
        if not cycle:
            synthesized.append(var)
        switch_domains[var] = domain
        meta = key_swaps.get(var) or {'section': '', 'key': '', 'type': 'cycle', 'condition': ''}
        key_swaps[var] = {**meta, 'values': domain}
    return synthesized


def collect_switch_domains(
    parsed: ParsedMod,
    conditions: Iterable[str] = (),
) -> dict[str, list[int | float]]:
    """Enumerate only referenced switches, keeping float values (not their export indices)."""
    texts = list(conditions)
    referenced = set(_VAR_RE.findall('\n'.join(texts)))
    key_swaps = dict(parsed.key_swaps or {})
    domains = {}
    floats = dict(parsed.float_key_swaps or {})
    for var, meta in key_swaps.items():
        if var not in referenced or var in floats:
            continue
        values = [n for v in meta.get('values', ()) if (n := _number(v)) is not None]
        if any(isinstance(n, float) for n in values):
            floats[var] = values
        elif values:
            domains[var] = values
    synthesize_persist_switch_domains(
        texts, parsed.persist_variables or (), domains, floats,
        parsed.dynamic_variables or (), key_swaps, parsed.defaults or {},
        legacy_names=False,
    )
    domains.update({var: list(values) for var, values in floats.items() if len(values) >= 2})
    return {var: values for var, values in domains.items() if var in referenced and len(values) >= 2}


def alias_reach_conditions(
    toggle_aliases: Mapping[str, Any] | None,
    referenced: Iterable[str],
) -> list[str]:
    """Return condition text for the switches ``referenced`` aliases resolve to.

    ``toggle_aliases`` is ``ParsedMod.toggle_aliases``; its value shapes are
    the ones the export solver (``conditions._EvalContext.eval_alias``)
    follows: ``['expr', text]``, ``['joint', [[src, visible, states], ...]]``,
    ``[src, visible, states]`` and ``[src, value(s)]``.  Each reached alias
    contributes its expression (``expr``) or ``src == value`` comparisons, so
    :func:`collect_switch_domains` keeps the source switches and synthesises
    the domains of persisted ones from the compared values, the same as for a
    condition that names them directly.  Aliases of other aliases are
    followed; markers with no source switch (``draw_type``, ``shader_pass``)
    contribute nothing.
    """
    aliases = {str(k).casefold(): v for k, v in (toggle_aliases or {}).items()}
    found: list[str] = []
    seen: set[str] = set()
    pending = [str(v) for v in referenced]
    while pending:
        name = pending.pop()
        key = name.casefold()
        if key in seen or key not in aliases:
            continue
        seen.add(key)
        alias = aliases[key]
        if not isinstance(alias, (list, tuple)) or not alias:
            continue
        head = alias[0]
        texts: list[str] = []
        if head == 'expr' and len(alias) >= 2:
            texts.append(str(alias[1]))
        elif head == 'joint' and len(alias) >= 2:
            for item in alias[1] or ():
                if isinstance(item, (list, tuple)) and item:
                    values = list(item[1] or ()) + (list(item[2] or ()) if len(item) >= 3 else [])
                    texts.append(' || '.join(f'{item[0]} == {int(v)}' for v in values) or str(item[0]))
        elif head in ('draw_type', 'shader_pass'):
            continue
        elif len(alias) in (2, 3) and str(head).startswith('$'):
            raw = list(alias[1:]) if len(alias) == 3 else [alias[1]]
            values: list[int] = []
            for part in raw:
                parts = part if isinstance(part, (list, tuple, set)) else [part]
                for v in parts:
                    number = _number(v)
                    if isinstance(number, int):
                        values.append(number)
            texts.append(' || '.join(f'{head} == {v}' for v in values) or str(head))
        for text in texts:
            found.append(text)
            pending.extend(_VAR_RE.findall(text))
    return found


def expand_toggle_aliases(parsed: ParsedMod) -> dict[str, str]:
    """Return ``{alias: source boolean expression}`` for ``[CommandListProcessToggles]``.

    The parser folds ``$draw_x = ($a == 1) && ($b == 2)`` into an alias of a
    synthesised composite variable (``$swapvar_a_x_b``) that is declared nowhere
    and driven by no switch.  The source expression is the only statement of
    what the author actually gated the draw on, so the plan substitutes it back
    before solving; the solver itself is unchanged.
    """
    sources: dict[str, str] = {}
    scan_sections = getattr(parsed, 'controller_sections', None) or parsed.all_sections
    for section in scan_sections:
        if section.name.casefold() != 'commandlistprocesstoggles':
            continue
        ns = str(getattr(section, 'namespace', '') or '').strip().strip('\\')
        for raw in section.lines:
            line = raw.partition(';')[0].strip()
            paren = _PAREN_EXPR_RE.fullmatch(line)
            if paren:
                alias, expr = paren.group(1), paren.group(2)
                sources.setdefault(alias, expr)
                if ns and '\\' not in alias and alias.startswith('$'):
                    sources.setdefault(f'$\\{ns}\\{alias[1:]}', expr)
                continue
            equals = _EQ_EXPR_RE.fullmatch(line)
            if equals:
                alias = equals.group(1)
                expr = f'({equals.group(2)} == {equals.group(3)})'
                sources.setdefault(alias, expr)
                if ns and '\\' not in alias and alias.startswith('$'):
                    sources.setdefault(f'$\\{ns}\\{alias[1:]}', expr)
    return sources


def expand_condition(text: str, sources: Mapping[str, str]) -> str:
    """Substitute ``[CommandListProcessToggles]`` aliases in stored condition text.

    The parser folds ``$draw_x = ($a == -1) && ($b == 0)`` into an alias of a
    synthesised variable (``$swapvar_a_x_b``) that no switch drives.  Text read
    back from a stored draw condition (an object custom property, a colour
    binding) still names that alias, so callers feeding such text to the
    exporter solver expand it first with the sources of
    :func:`expand_toggle_aliases`; the solver then sees the switches the author
    actually gated the draw on.
    """
    return _expand(text, sources)


def _expand(text: str, sources: Mapping[str, str], depth: int = 0) -> str:
    if depth > 8 or not sources:
        return text
    sources_cf = {str(k).casefold(): v for k, v in sources.items()}

    def replace(match: re.Match[str]) -> str:
        token = match.group(0)
        expr = sources.get(token)
        if expr is None:
            expr = sources_cf.get(token.casefold())
        if expr is not None:
            return '(' + _expand(expr, sources, depth + 1) + ')'
        return token

    return _VAR_RE.sub(replace, text)


def _draw_conditions(parsed: ParsedMod) -> list[str]:
    """Return every expanded condition expression a draw is gated by."""
    found: list[str] = []
    for comp in parsed.components.values():
        for condition in getattr(comp, 'vanilla_fallback_conditions', ()) or ():
            found.append(str(condition))
        for draw in comp.draws:
            for condition in draw.conditions:
                found.append(str(condition))
            found.extend(str(condition) for condition in draw.color_bindings)
            for cutout_conditions, _resource in draw.cutout_refs:
                for condition in cutout_conditions:
                    found.append(str(condition))
        for condition in comp.color_bindings:
            found.append(str(condition))
    for override in parsed.conditional_texture_overrides:
        found.extend(override.get('conditions') or ())
    for override in parsed.native_ib_overrides:
        found.extend(override.conditions)
    return found


def switch_conditions(parsed: ParsedMod, sources: Mapping[str, str] | None = None) -> list[str]:
    """Collect visible state tests and the indirect controls those tests reach."""
    if sources is None:
        sources = expand_toggle_aliases(parsed)
    expanded = [_expand(condition, sources) for condition in _draw_conditions(parsed)]
    if parsed.toggle_aliases:
        variables = {v for text in expanded for v in _VAR_RE.findall(text)}
        expanded.extend(alias_reach_conditions(parsed.toggle_aliases, variables))
    return expanded


def _state_key(values: Mapping[str, int | float]) -> str:
    return ','.join(f'{var}={value}' for var, value in sorted(values.items()))


def _snap_to_domain(values: list[int | float], wanted: int | float | None) -> int | float:
    """Return ``wanted`` when the domain holds it, else the nearest value.

    A wanted value that is absent or not a number snaps to the first value
    of the domain.
    """
    number = _number(wanted)
    if number is None:
        return values[0]
    if number in values:
        return number
    return min(values, key=lambda value: abs(float(value) - float(number)))


def sample_product(
    domain_lists: list[list[int | float]],
    wanted_values: list[int | float | None],
    max_states: int,
) -> tuple[list[tuple[int | float, ...]], int]:
    """Return up to ``max_states`` states of the product and its full size.

    ``domain_lists[j]`` is the domain of the j-th variable and
    ``wanted_values[j]`` the value its default asks for.  The full size
    ``total`` is the product of the domain sizes and is returned unsampled.
    ``max_states`` must be at least 1.

    When ``total <= max_states`` this is the complete product in
    ``itertools.product`` order.  Otherwise the retained sample is, in this
    order of precedence, each state taken only once:

    1. the default state: every variable at its wanted value, snapped to the
       nearest value of its domain when the wanted one is off-list;
    2. for ``k = 1 .. D - 1`` (``D`` the largest domain size) the state where
       every variable takes the value ``k`` places after its default.  With
       the default state, these ``D`` states show every value of every
       variable once, as far as ``max_states`` allows;
    3. the all-largest and the all-smallest state;
    4. states of a rank-1 lattice over the mixed-radix index of the product
       (the first variable is the lowest digit): position ``i * g mod total``,
       where ``g`` is the first integer from
       ``floor(total * (sqrt(5) - 1) / 2)`` upward that is coprime with
       ``total``.

    Because ``g`` is coprime with ``total``, the positions ``i * g mod
    total`` for ``i < total`` are pairwise distinct, so the lattice visits
    ``total`` distinct states.  The first variable (the lowest digit) takes
    the value ``(i * g) mod d0`` at step ``i``, so it runs through all
    ``d0`` values every ``d0`` steps.  The higher digits carry no such
    guarantee: their values need not repeat with their own domain size as
    the period.  That every value of every variable appears is guaranteed
    by steps 1 and 2 above whenever ``max_states >= D``.  The result depends
    only on the inputs, and the sample is chosen with integer arithmetic
    only.
    """
    if max_states < 1:
        raise ValueError(f'max_states must be at least 1, got {max_states}')
    total = math.prod(len(values) for values in domain_lists)
    if total <= max_states:
        return list(product(*domain_lists)), total

    default_indices: list[int] = []
    default_state: list[int | float] = []
    for values, wanted in zip(domain_lists, wanted_values, strict=True):
        value = _snap_to_domain(values, wanted)
        default_indices.append(values.index(value))
        default_state.append(value)

    states: list[tuple[int | float, ...]] = [tuple(default_state)]
    seen = {states[0]}

    def add(combo: list[int | float]) -> bool:
        """Append ``combo`` unless seen; false once the sample is full."""
        if len(states) >= max_states:
            return False
        state = tuple(combo)
        if state not in seen:
            seen.add(state)
            states.append(state)
        return True

    for step in range(1, max(len(values) for values in domain_lists)):
        # A domain of one value repeats the default state here; that is no
        # reason to stop before the other variables have shown every value.
        if not add([
            values[(index + step) % len(values)]
            for values, index in zip(domain_lists, default_indices, strict=True)
        ]):
            return states, total
    for edge in (-1, 0):
        if not add([values[edge] for values in domain_lists]):
            return states, total

    # The lattice step is the first integer from floor(total * (sqrt(5) - 1)
    # / 2) upward, written with integers only, that is coprime with ``total``.
    # The scan stops: it is reached only when total > max_states >= 1, so
    # total >= 2, and among any ``total`` consecutive integers one is
    # congruent to 1 modulo ``total`` and coprime with it.
    candidate = (math.isqrt(5 * total * total) - total) // 2
    while candidate % total == 0 or math.gcd(candidate % total, total) != 1:
        candidate += 1
    stride = candidate % total

    for index in range(total):
        remainder = (index * stride) % total
        combo: list[int | float] = []
        for values in domain_lists:
            combo.append(values[remainder % len(values)])
            remainder //= len(values)
        if not add(combo):
            break
    return states, total


def enumerate_states(
    domains: Mapping[str, list[int | float]],
    default_values: Mapping[str, int | float],
    max_states: int,
) -> tuple[list[dict[str, int | float]], int]:
    """Return the Cartesian product of ``domains`` and the unsampled size.

    Up to ``max_states`` states are returned.  Past that limit the result is
    the sample of ``sample_product``: the default state (every variable at
    its declared default, snapped to its domain, or the first value of its
    domain) comes first, then states that show every value of every variable,
    the all-largest and all-smallest states, and a lattice walk of the rest.
    """
    variables = list(domains)
    combos, total = sample_product(
        [list(domains[variable]) for variable in variables],
        [default_values.get(variable) for variable in variables],
        max_states,
    )
    return [dict(zip(variables, combo, strict=True)) for combo in combos], total


def _in_box(state: Mapping[str, int | float], box: Mapping[str, tuple[int, ...]]) -> bool:
    for variable, allowed in box.items():
        if state.get(variable) not in allowed:
            return False
    return True


def _non_user_variables(
    parsed: ParsedMod,
    domains: Mapping[str, list[int | float]],
    referenced: Iterable[str],
) -> dict[str, str]:
    """Report every condition variable that is not a user switch, with the reason.

    A variable is a user switch when ``collect_switch_domains`` gave it a
    domain.  Everything else stays at the value the solver folds it to:
    runtime scope flags (``$lod_level``), framework guards, per-frame menu and
    input state, generated ``$draw_*`` flags, and the parser's synthesised
    composite aliases.  Variables with neither a domain nor a declared default
    are unknown rather than folded, and listed separately by the plan.
    """
    non_user: dict[str, str] = {}
    declared = {str(name).casefold() for name in (parsed.defaults or {})}
    dynamic = {str(name).casefold() for name in (parsed.dynamic_variables or ())}
    time_variables = {str(name).casefold() for name in parsed_time_variables(parsed)}
    for variable in sorted(set(referenced)):
        if variable in domains:
            continue
        if is_runtime_scope_variable(variable):
            non_user[variable] = 'runtime gate'
        elif variable.casefold() in time_variables:
            non_user[variable] = 'time-driven state'
        elif variable.casefold() in dynamic:
            non_user[variable] = 'runtime gate'
        elif _DRAW_FLAG_RE.fullmatch(variable):
            non_user[variable] = 'generated draw flag'
        elif _is_efmi_framework_guard_var(variable, parsed.key_swaps):
            non_user[variable] = 'framework guard'
        elif variable in (parsed.toggle_aliases or {}):
            non_user[variable] = 'toggle alias'
        elif variable.casefold() in declared:
            non_user[variable] = 'declared constant, not a switch'
        else:
            continue
    return non_user


def build_draw_plan(
    parsed: ParsedMod,
    max_states: int = DEFAULT_MAX_STATES,
) -> DrawPlan:
    """Build the per-state draw plan of ``parsed`` (see the module docstring)."""
    if max_states < 1:
        raise ValueError('max_states must be at least 1')
    defaults: dict[str, int | float] = {
        str(name): value
        for name, value in (parsed.defaults or {}).items()
        if _number(value) is not None
    }
    sources = expand_toggle_aliases(parsed)
    expanded = switch_conditions(parsed, sources)
    referenced = {v for text in expanded for v in _VAR_RE.findall(text)}
    domains = collect_switch_domains(parsed, expanded)
    states, total = enumerate_states(domains, defaults, max_states)
    state_keys = [_state_key(state) for state in states]
    # The default state is every variable at its declared default, snapped to
    # its domain the way the sample is (``_snap_to_domain``: an off-list value
    # takes the nearest one).  A whole product is listed in ``product`` order
    # and does not open with it, so the key is derived rather than read off
    # the first state.
    default_key = _state_key({
        variable: _snap_to_domain(values, defaults.get(variable))
        for variable, values in domains.items()
    })
    if default_key not in state_keys:
        default_key = state_keys[0]

    float_domains: dict[str, list[float]] = {}
    for variable, values in domains.items():
        if variable in parsed.float_key_swaps or any(isinstance(v, float) and not v.is_integer() for v in values):
            float_domains[variable] = [float(v) for v in values]
    solver_domains: dict[str, list[int]] = {
        variable: list(range(len(values))) if variable in float_domains else [int(value) for value in values]
        for variable, values in domains.items()
    }
    # The solver returns integer collection indices, but public states and
    # comparisons retain the author's exact scalar values.
    for name, values in float_domains.items():
        indices = {value: index for index, value in enumerate(values)}
        for state in states:
            state[name] = indices[state[name]]
    dynamic = set(parsed.dynamic_variables or ())
    persist = set(parsed.persist_variables or ())
    time_variables = parsed_time_variables(parsed)

    plans: dict[int, ComponentPlan] = {}
    untracked: set[str] = set()
    for cid, comp in sorted(parsed.components.items()):
        plan = ComponentPlan(
            component_id=cid,
            taken_over=bool(getattr(comp, 'taken_over', False)),
            ib_skip_only=bool(comp.ib_skip_only),
            vanilla_fallback_conditions=list(comp.vanilla_fallback_conditions),
        )
        per_state: dict[str, list[PlannedDraw]] = {key: [] for key in state_keys}
        gated_states: set[str] = set()
        always_covered = False
        for draw_index, draw in enumerate(comp.draws):
            condition = _expand(combine_conditions(draw.conditions), sources)
            planned = PlannedDraw(
                first=draw.first,
                count=draw.count,
                textures={str(k): str(v) for k, v in (draw.texture_refs or {}).items()},
                cutout_refs=tuple(
                    (tuple(str(c) for c in conds), str(resource))
                    for conds, resource in draw.cutout_refs
                ),
                ttl=bool(draw.ttl),
                mesh_name=str(draw.mesh_name or ''),
                source='draw',
                source_index=draw_index,
            )
            if not condition:
                for key in state_keys:
                    per_state[key].append(planned)
                always_covered = True
                continue
            ast = _parse_boolean_ast(condition)
            if ast is None:
                untracked.update(_VAR_RE.findall(condition))
                for key in state_keys:
                    per_state[key].append(planned)
                    gated_states.add(key)
                continue
            ctx = _EvalContext(
                solver_domains,
                defaults,
                dynamic,
                dict(parsed.toggle_aliases or {}),
                persist,
                float_domains,
                time_variables,
            )
            kind, boxes = ctx.eval_node(ast)
            if kind == _KIND_FALSE:
                continue
            if kind in (_KIND_TRUE, _KIND_GUARD):
                for key in state_keys:
                    per_state[key].append(planned)
                if kind == _KIND_GUARD:
                    gated_states.update(state_keys)
                else:
                    always_covered = True
                continue
            outside = {
                variable
                for box in boxes
                for variable in box
                if variable not in domains
            }
            if outside:
                # The draw depends on a variable the plan cannot place a value
                # on; keep it visible everywhere and say so.
                untracked.update(outside)
                for key in state_keys:
                    per_state[key].append(planned)
                    gated_states.add(key)
                continue
            matched = False
            for index, state in enumerate(states):
                if any(_in_box(state, box) for box in boxes):
                    matched = True
                    per_state[state_keys[index]].append(planned)
            if not matched:
                # Solvable in principle, but only in states past the cap.
                gated_states.update(state_keys)
        plan.states = per_state
        plan.uncovered_states = [key for key in state_keys if not per_state[key]]
        plan.runtime_gated_states = [key for key in state_keys if key in gated_states]
        plan.always_covered = always_covered
        plans[cid] = plan

    non_user = _non_user_variables(parsed, domains, referenced)
    unknown = sorted(
        variable
        for variable in referenced | untracked
        if variable not in domains and variable not in non_user
    )
    return DrawPlan(
        components=plans,
        switch_domains=domains,
        state_keys=state_keys,
        default_state_key=default_key,
        total_state_count=total,
        truncated=total > max_states,
        max_states=max_states,
        non_user=non_user,
        unknown_variables=unknown,
    )
