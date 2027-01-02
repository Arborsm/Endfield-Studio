"""Command-list execution, texture slot state, cutouts, and variant harvesting."""
from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from dataclasses import field
from itertools import product
from pathlib import Path
import re
from typing import Any

from studio.pipeline.efmi.component_scan import PASS_THROUGH_DRAW_RE
from studio.pipeline.efmi.component_scan import resolve_section_name
from studio.pipeline.efmi.expressions import eval_condition_default
from studio.pipeline.efmi.expressions import eval_default_expression
from studio.pipeline.efmi.model import ComponentDef
from studio.pipeline.efmi.model import ConditionExpr
from studio.pipeline.efmi.model import DrawRange
from studio.pipeline.efmi.model import IniSection
from studio.pipeline.efmi.pass_eval import (
    MAIN_COLOR_PASS,
    PassPartialEvaluator,
    is_non_main_pass_condition,
)
from studio.pipeline.efmi.rabbitfx_slots import LIBRARY_SLOT_KINDS, handoff_kind, slot_restore_lines
from studio.pipeline.efmi.visibility import default_condition_visible
from studio.pipeline.efmi.visibility import is_runtime_scope_variable

PS_SLOT_TO_KIND: dict[str, str] = {
    'ps-t0': 'Diffuse',
    'ps-t1': 'NormalMap',
    'ps-t2': 'LightMap',
    'ps-t3': 'LightMap',
    'ps-t4': 'Mask',
    'ps-t19': 'Emissive',
    'ps-t20': 'Emissive',
    'ps-t22': 'Emissive',
}

_COLOR_CONDITION_RE = re.compile(
    r'\$(\w*(?:color|makeup|style|variant)\w*)\s*==\s*(-?\d+)', re.IGNORECASE
)
_COLOR_CONDITION_NEGATED_RE = re.compile(
    r'!\(\s*\$(\w*(?:color|makeup|style|variant)\w*)\s*==\s*(-?\d+)\s*\)',
    re.IGNORECASE,
)
_REF_KW = r'(?:(?:ref|res|reference)\s+)?'
_MESH_SAVE_RE = re.compile(
    r'^(Resource[^\s=;]+)\s*=\s*(?:ref|res|reference)\s+(ib|vb[0-3])$', re.I
)
_ATOM_EQ_RE = re.compile(r'^\(?\s*(\$[\\\w]+)\s*==\s*(-?\d+)\s*\)?$')
_VAR_ASSIGN_RE = re.compile(r'^(?:local\s+)?\$([\\\w]+)\s*=\s*(-?\d+)\s*$', re.IGNORECASE)
_ANY_VAR_ASSIGN_RE = re.compile(r'^(?:local\s+)?(\$[\\\w]+)\s*=(?!=)\s*(.+)$', re.IGNORECASE)
_FORMAT_TERM_RE = re.compile(r'\bps-t\d+->Format\b', re.IGNORECASE)
_PREDICATE_USE_RE = re.compile(r'^\$([\\\w]+)(?:\s*==\s*1)?$', re.IGNORECASE)


def _extract_format_predicate_assign(code: str) -> tuple[str, str] | None:
    """Return ``('$var', rhs)`` for ``$var = ps-tK->Format == ...`` lines."""
    m = _ANY_VAR_ASSIGN_RE.match(code)
    if not m:
        return None
    rhs = m.group(2).strip()
    if not _FORMAT_TERM_RE.search(rhs):
        return None
    return m.group(1), rhs


def _expand_format_predicates(cond: str, predicates: dict[str, str]) -> str:
    """Expand positive ``$slot_matchK`` / ``$slot_matchK == 1`` terms."""
    if not predicates or '$' not in cond:
        return cond
    parts = _split_top_and(_strip_parens(cond))
    if not parts:
        return cond
    changed = False
    out: list[str] = []
    for part in parts:
        stripped = _strip_parens(part)
        pm = _PREDICATE_USE_RE.fullmatch(stripped)
        if pm:
            replacement = predicates.get(('$' + pm.group(1)).casefold())
            if replacement is not None:
                out.append(f'({replacement})')
                changed = True
                continue
        out.append(part)
    return ' && '.join(out) if changed else cond


def _forget_local_var(variables: dict[str, int], var_name: str) -> None:
    key_cf = var_name.lstrip('$').casefold()
    for existing in [k for k in variables if k.lstrip('$').casefold() == key_cf]:
        variables.pop(existing, None)
_VAR_TOKEN_RE = re.compile(r'\$([\\\w]+)')
_CUTOUT_SLOTS = frozenset({'ps-t61', 'ps-t116'})

# ``Alias !== null``: a test on whether a resource alias is bound.
_ALIAS_NULL_TEST_RE = re.compile(
    r'\b(Resource\w+)\s*(!?==+)\s*null\b', re.IGNORECASE
)
# ``Alias = ref ResourceX`` / ``Alias = ResourceX`` / ``Alias = null``: a named
# slot holding a texture until a helper binds it to ``ps-tN``.
_RESOURCE_ALIAS_ASSIGN_RE = re.compile(
    rf'^(Resource[^\s=;\\]+)\s*=\s*{_REF_KW}(Resource[^\s;]+|null)\s*$',
    re.IGNORECASE,
)
_POOL_COPY_RE = re.compile(
    r'^(Pool\w+)\s*\[[^\]]*\]\s*=\s*copy\s+(Resource[^\s,;]+)', re.IGNORECASE
)
_SMALL_INT_ASSIGN_RE = re.compile(r'^\$[A-Za-z0-9_]+\s*=\s*(\d+)\s*$')


def scan_pool_copy_initializers(sections, components) -> tuple[dict, dict]:
    """Pre-scan ``PoolNNN[...] = copy ResourceX`` initializers.

    EFMI shape-key pipelines copy each component's rest vertex data into
    RWBuffer pool elements and then bind ``vb0 = ref Pool008[$v021]`` at draw
    time; the pool element itself has no CPU-side bytes, so the draw must fall
    back to the copied source resource.  Initializer blocks set a
    small-integer variable to the component id immediately before each copy
    (e.g. ``$v004 = 3`` for component 3), which we track per section in line
    order.  Returns ``(pool_copies, pool_first_copy)`` mapping
    ``(pool, component_id) -> resource`` and ``pool -> first resource``.
    """
    pool_copies: dict[tuple[str, int], str] = {}
    pool_first_copy: dict[str, str] = {}
    for init_sec in sections:
        last_ints: list[int] = []
        for raw in init_sec.lines:
            line = raw.split(';', 1)[0].strip()
            si = _SMALL_INT_ASSIGN_RE.match(line)
            if si:
                last_ints.append(int(si.group(1)))
                if len(last_ints) > 4:
                    last_ints.pop(0)
                continue
            pm = _POOL_COPY_RE.match(line)
            if not pm:
                continue
            pool_name = pm.group(1).casefold()
            copy_res = pm.group(2)
            pool_first_copy.setdefault(pool_name, copy_res)
            for hint in reversed(last_ints):
                key = (pool_name, hint)
                if key not in pool_copies and hint in components:
                    pool_copies[key] = copy_res
                    break
    return pool_copies, pool_first_copy


def make_pool_copy_resolver(sections, components):
    """Build a ``resolve_pool_copy(pool_name, component_id)`` closure."""
    pool_copies, pool_first_copy = scan_pool_copy_initializers(sections, components)

    def resolve_pool_copy(pool_name: str, cid: int) -> str | None:
        key = (pool_name.casefold(), cid)
        if key in pool_copies:
            return pool_copies[key]
        return pool_first_copy.get(pool_name.casefold())

    return resolve_pool_copy


def _strip_parens(text: str) -> str:
    """Strip balanced enclosing parentheses."""
    s = str(text or '').strip()
    while len(s) >= 2 and s[0] == '(' and s[-1] == ')':
        depth = 0
        wraps = True
        for idx, ch in enumerate(s):
            if ch == '(':
                depth += 1
            elif ch == ')':
                depth -= 1
                if depth == 0 and idx < len(s) - 1:
                    wraps = False
                    break
        if wraps and depth == 0:
            s = s[1:-1].strip()
        else:
            break
    return s


def _split_top_and(expr: str) -> list[str]:
    """Split top-level ``&&`` conjunctions outside parentheses."""
    parts: list[str] = []
    depth = 0
    start = 0
    idx = 0
    while idx < len(expr):
        ch = expr[idx]
        if ch == '(':
            depth += 1
        elif ch == ')':
            depth = max(0, depth - 1)
        elif depth == 0 and expr.startswith('&&', idx):
            part = expr[start:idx].strip()
            if part:
                parts.append(part)
            idx += 2
            start = idx
            continue
        idx += 1
    tail = expr[start:].strip()
    if tail:
        parts.append(tail)
    return parts


def _split_top_or(expr: str) -> list[str]:
    """Split top-level ``||`` disjunctions outside parentheses."""
    parts: list[str] = []
    depth = 0
    start = 0
    idx = 0
    while idx < len(expr):
        ch = expr[idx]
        if ch == '(':
            depth += 1
        elif ch == ')':
            depth = max(0, depth - 1)
        elif depth == 0 and expr.startswith('||', idx):
            part = expr[start:idx].strip()
            if part:
                parts.append(part)
            idx += 2
            start = idx
            continue
        idx += 1
    tail = expr[start:].strip()
    if tail:
        parts.append(tail)
    return parts


def _eval_sc(expr: str, values: dict) -> bool | None:
    """Three-valued evaluation with ``&&``/``||`` short-circuiting.

    Unlike :func:`eval_condition_default`, a conjunction with one definitely
    false term is false even when sibling terms are unknowable (runtime probes
    such as ``ps->cb_size``).  Variables resolve only from ``values`` — callers
    pass just the command-list-tracked assignments so user switch defaults
    never collapse runtime variant branches.
    """
    text = str(expr or '').strip()
    if not text:
        return None
    stripped = _strip_parens(text)
    if stripped != text and stripped:
        return _eval_sc(stripped, values)
    or_parts = _split_top_or(text)
    if len(or_parts) > 1:
        verdicts = [_eval_sc(part, values) for part in or_parts]
        if any(v is True for v in verdicts):
            return True
        if all(v is False for v in verdicts):
            return False
        return None
    and_parts = _split_top_and(text)
    if len(and_parts) > 1:
        verdicts = [_eval_sc(part, values) for part in and_parts]
        if any(v is False for v in verdicts):
            return False
        if all(v is True for v in verdicts):
            return True
        return None
    vars_in = re.findall(r'\$[\\\w]+', text)
    if vars_in:
        values_cf = {str(k).casefold() for k in values}

        def _resolvable(name: str) -> bool:
            if name in values or name.casefold() in values_cf:
                return True
            if '\\' in name:
                leaf = '$' + name.rsplit('\\', 1)[-1]
                if leaf in values or leaf.casefold() in values_cf:
                    return True
            return False

        if any(not _resolvable(v) for v in vars_in):
            return None
    return eval_condition_default(text, values)


def _conjunction_equalities(expr: str) -> dict[str, int] | None:
    """Return ``{var_cf: int_val}`` if ``expr`` is a pure conjunction of ``$v == N``."""
    stripped = _strip_parens(expr)
    if '||' in stripped:
        return None
    terms = _split_top_and(stripped)
    if not terms:
        return None
    mapping: dict[str, int] = {}
    for term in terms:
        m = _ATOM_EQ_RE.fullmatch(_strip_parens(term))
        if not m:
            return None
        mapping[m.group(1).casefold()] = int(m.group(2))
    return mapping


def _arm_contradicts_prior(prior_arm: str, current_eqs: dict[str, int] | None) -> bool:
    """Return True when ``current_eqs`` logically entails ``!(prior_arm)``."""
    if not current_eqs:
        return False
    prior_eqs = _conjunction_equalities(prior_arm)
    if not prior_eqs:
        return False
    if not set(prior_eqs).issubset(current_eqs):
        return False
    return any(prior_eqs[var] != current_eqs[var] for var in prior_eqs)


def compose_branch_condition(
    prior_arms: list[str], current_arm: str | None
) -> str:
    """Build exact branch condition ``!(A1) && !(A2) && B`` with sound pruning."""
    current_clean = str(current_arm).strip() if current_arm is not None else None
    current_eqs = (
        _conjunction_equalities(current_clean)
        if current_clean is not None
        else None
    )
    negated_terms: list[str] = []
    for arm in prior_arms:
        clean = _strip_parens(arm)
        if not clean:
            continue
        if _arm_contradicts_prior(clean, current_eqs):
            continue
        term = f'!({clean})'
        if term not in negated_terms:
            negated_terms.append(term)
    if current_clean is None:
        return ' && '.join(negated_terms)
    if not negated_terms:
        return current_clean
    wrapped_cur = (
        f'({current_clean})'
        if ('||' in current_clean and not (current_clean.startswith('(') and current_clean.endswith(')')))
        else current_clean
    )
    return ' && '.join([*negated_terms, wrapped_cur])


def simplify_else_over_domain(
    expr: str, switch_domains: dict[str, list[int]]
) -> str:
    """Simplify ``!($v == 0) && !($v == 1)`` to ``$v == 2`` when domain leaves 1 value."""
    terms = _split_top_and(expr)
    if not terms:
        return expr
    var_name = ''
    excluded: set[int] = set()
    for term in terms:
        t = _strip_parens(term)
        if not t.startswith('!'):
            return expr
        inner = _strip_parens(t[1:])
        m = _ATOM_EQ_RE.fullmatch(inner)
        if not m:
            return expr
        if not var_name:
            var_name = m.group(1)
        elif m.group(1).casefold() != var_name.casefold():
            return expr
        excluded.add(int(m.group(2)))
    domain = switch_domains.get(var_name.casefold())
    if not domain:
        return expr
    remaining = [val for val in domain if val not in excluded]
    if len(remaining) == 1:
        return f'{var_name} == {remaining[0]}'
    return expr


@dataclass
class BranchTracker:
    """Stack of active ``if / elif / else / endif`` conditional frames."""

    frames: list[tuple[list[str], str]] = field(default_factory=list)

    def push_if(self, cond: str) -> None:
        self.frames.append(([], cond.strip()))

    def next_elif(self, cond: str) -> None:
        if self.frames:
            priors, cur = self.frames[-1]
            if cur:
                priors.append(cur)
            self.frames[-1] = (priors, cond.strip())

    def next_else(self) -> None:
        if self.frames:
            priors, cur = self.frames[-1]
            if cur:
                priors.append(cur)
            self.frames[-1] = (priors, '')

    def pop_endif(self) -> str:
        if not self.frames:
            return ''
        priors, cur = self.frames.pop()
        return compose_branch_condition(priors, cur if cur else None)

    @property
    def conditions(self) -> list[str]:
        out: list[str] = []
        for priors, cur in self.frames:
            built = compose_branch_condition(priors, cur if cur else None)
            if built:
                out.append(built)
        return out

    def __bool__(self) -> bool:
        return bool(self.frames)


class VariableStateTracker:
    """Branch-aware integer variable state for linear CommandList tracing.

    Integer assignments inside one ``if`` arm must be visible to draws in that
    same arm, but must not leak into sibling arms.  When an arm is the path
    taken at default state, its final assignments remain visible after
    ``endif`` (matching the previous default-state approximation); otherwise
    the pre-branch state is restored.
    """

    def __init__(self, variables: dict[str, int], branches: BranchTracker, defaults: dict | None,
                 assigned_on_path: Iterable[str] | None = None):
        self.variables = variables
        self.branches = branches
        self.defaults = dict(defaults or {})
        self.frames: list[dict[str, Any]] = []
        #: Names whose current value was assigned on the path taken to the
        #: current line.  A name assigned inside any arm stops counting as
        #: proven once ``endif`` merges the arms, even when it was proven
        #: before the ``if``: the value after the branch depends on the path
        #: (``local $x = 0`` / ``if .. $x = 1 endif``), and the trace only
        #: carries the default-arm approximation.
        self.assigned_on_path: set[str] = set(assigned_on_path or ())

    def assign(self, name: str, value: int) -> None:
        """Record ``$name = value`` and mark it proven on the current path."""
        self.variables[name] = int(value)
        self.assigned_on_path.add(name)
        if self.frames:
            self.frames[-1]['arm_assigned'].add(name)

    def forget(self, name: str) -> None:
        """Drop any stale integer value for ``$name`` (e.g. non-integer RHS)."""
        key_cf = name.lstrip('$').casefold()
        for existing in [k for k in self.variables if k.lstrip('$').casefold() == key_cf]:
            self.variables.pop(existing, None)
        for existing in [k for k in self.assigned_on_path if k.lstrip('$').casefold() == key_cf]:
            self.assigned_on_path.discard(existing)
        if self.frames:
            self.frames[-1]['arm_assigned'].add(name.lstrip('$'))

    def _replace(self, values: dict[str, int]) -> None:
        self.variables.clear()
        self.variables.update(values)

    def push_if(self) -> None:
        self.frames.append({
            'saved': dict(self.variables),
            'default_vars': None,
            'saved_assigned': set(self.assigned_on_path),
            'arm_assigned': set(),
        })

    def _finish_arm(self) -> None:
        if not self.frames:
            return
        frame = self.frames[-1]
        if _branch_arms_active_at_defaults(
            self.branches, _merged_var_values(self.defaults, self.variables)
        ):
            frame['default_vars'] = dict(self.variables)
        self._replace(frame['saved'])
        self.assigned_on_path = set(frame['saved_assigned'])

    def switch_arm(self) -> None:
        self._finish_arm()

    def pop_endif(self) -> None:
        if not self.frames:
            return
        self._finish_arm()
        frame = self.frames.pop()
        self._replace(frame['default_vars'] or frame['saved'])
        self.assigned_on_path = frame['saved_assigned'] - frame['arm_assigned']
        if self.frames:
            self.frames[-1]['arm_assigned'] |= frame['arm_assigned']


def _merged_var_values(
    defaults: dict | None, variables: dict[str, int] | None
) -> dict:
    """Combine ``$``-prefixed defaults with walk-tracked ``variables`` (no prefix)."""
    merged = dict(defaults or {})
    for key, value in (variables or {}).items():
        merged['$' + str(key).lstrip('$')] = value
    return merged


def _branch_arms_active_at_defaults(branches, values) -> bool:
    """True when every current arm on the stack is the arm taken at default state.

    ``priors`` holds the preceding ``if``/``elif`` arms of a chain: the current arm
    only executes when all of them are false. The current arm itself must evaluate
    true unless it is an ``else`` arm (empty condition). Unknown runtime probes
    (``ps->cb_size`` etc.) evaluate ``None`` and therefore count as inactive,
    preserving the shader-probe protection this guards against.
    """
    for priors, cur in branches.frames:
        for prior in priors:
            if eval_condition_default(prior, values) is not False:
                return False
        if cur and eval_condition_default(cur, values) is not True:
            return False
    return True


def color_condition(
    condition: str, defaults: dict[str, int | float]
) -> tuple[str, int] | None:
    """Legacy single-variable colour condition helper kept for compatibility."""
    text = _strip_parens(str(condition or ''))
    match = _COLOR_CONDITION_RE.fullmatch(text)
    if match:
        return '$' + match.group(1), int(match.group(2))
    match = _COLOR_CONDITION_NEGATED_RE.fullmatch(text)
    if match:
        variable = '$' + match.group(1)
        excluded = int(match.group(2))
        value = defaults.get(variable)
        if value is None:
            return None
        value = int(value)
        return (variable, value) if value != excluded else None
    return None


# DXGI numeric format ids observed in object-system mods (e.g. Si Ink Mist
# writes ``ps-t17->Format == 99`` instead of the textual DXGI_FORMAT_* name).
# Only entries that influence semantic kind inference need canonical names.
DXGI_NUMERIC_FORMAT_NAMES = {
    28: 'DXGI_FORMAT_R8G8B8A8_UNORM',
    29: 'DXGI_FORMAT_R8G8B8A8_UNORM_SRGB',
    71: 'DXGI_FORMAT_BC1_UNORM',
    72: 'DXGI_FORMAT_BC1_UNORM_SRGB',
    74: 'DXGI_FORMAT_BC2_UNORM',
    75: 'DXGI_FORMAT_BC2_UNORM_SRGB',
    77: 'DXGI_FORMAT_BC3_UNORM',
    78: 'DXGI_FORMAT_BC3_UNORM_SRGB',
    83: 'DXGI_FORMAT_BC5_UNORM',
    84: 'DXGI_FORMAT_BC5_SNORM',
    87: 'DXGI_FORMAT_B8G8R8A8_UNORM',
    91: 'DXGI_FORMAT_B8G8R8A8_UNORM_SRGB',
    95: 'DXGI_FORMAT_BC6H_UF16',
    96: 'DXGI_FORMAT_BC6H_SF16',
    98: 'DXGI_FORMAT_BC7_UNORM',
    99: 'DXGI_FORMAT_BC7_UNORM_SRGB',
}


def normalize_dxgi_format_token(token: str) -> str:
    """Normalize a DXGI format token (textual or numeric) to canonical name."""
    tok = token.strip()
    if tok.isdigit():
        mapped = DXGI_NUMERIC_FORMAT_NAMES.get(int(tok))
        if mapped:
            return mapped
        return f'DXGI_FORMAT_UNKNOWN_{tok}'
    return tok.upper()


_FORMAT_VARIABLE_ASSIGN_RE = re.compile(
    r'^\s*(\$[\\\w]+(?:\[\s*\d+\s*\])?)\s*=\s*(ps-t\d+)->Format\s*$', re.IGNORECASE
)
_FORMAT_VARIABLE_TEST_RE = re.compile(
    r'(\$[\\\w]+(?:\[\s*\d+\s*\])?)\s*==\s*(DXGI_FORMAT_[A-Z0-9_]+|\d+)', re.IGNORECASE
)


def _format_variable_key(token: str) -> str:
    return re.sub(r'\s+', '', token).casefold()


def format_variable_slots(sections: Any) -> dict[str, str]:
    """Map variables that hold a slot's format to that slot.

    ``$PoolSlotBackupC1[19] = ps-t19->Format`` (Kay Sugar Rush, Si-Dragon)
    copies the format of ``ps-t19``; a later ``$PoolSlotBackupC1[19] ==
    DXGI_FORMAT_*`` guard is the same test as ``ps-t19->Format == ...``.  A
    variable assigned from more than one slot names none of them.
    """
    found: dict[str, set[str]] = {}
    for section in sections:
        for line in getattr(section, 'lines', ()):
            m = _FORMAT_VARIABLE_ASSIGN_RE.match(line.partition(';')[0])
            if m:
                found.setdefault(_format_variable_key(m.group(1)), set()).add(m.group(2).lower())
    return {var: next(iter(slots)) for var, slots in found.items() if len(slots) == 1}


_INJECTED_SLOT_RE = re.compile(r'^\s*dcl_resource\w*\b.*\bt(\d+)\s*$', re.IGNORECASE)

#: Kinds that become EFF material texture slots.
MATERIAL_MAP_KINDS = frozenset({'Diffuse', 'NormalMap', 'LightMap', 'HighLightMap', 'Emissive'})


def shader_injected_slots(sections: Any) -> frozenset[str]:
    """Pixel-shader slots a mod adds to game shaders itself.

    ``[ShaderRegex*.InsertDeclarations]`` declares new ``tN`` registers that
    only the mod's patched shader code samples (Perlica Velvet Nocturne's
    stocking weave on t108..t111, RabbitFX's t60/t61/t70..t74).  A texture
    bound there is input to that code, not a material map of the game
    material, and no EFF material slot reads it.
    """
    slots: set[str] = set()
    for section in sections:
        name = str(getattr(section, 'name', '')).casefold()
        if not (name.startswith('shaderregex') and name.endswith('.insertdeclarations')):
            continue
        for line in getattr(section, 'lines', ()):
            m = _INJECTED_SLOT_RE.match(line.partition(';')[0])
            if m:
                slots.add(f'ps-t{int(m.group(1))}')
    return frozenset(slots)


def extract_slot_format_hints(
    cond_stack: list[str], format_variables: dict[str, str] | None = None,
) -> dict[str, str]:
    """Extract ``ps-tN->Format == DXGI_FORMAT_*`` hints from active guards.

    ``format_variables`` (see ``format_variable_slots``) lets a test on a
    variable holding a slot's format count as a test on that slot.
    """
    hints: dict[str, str] = {}
    for cond in cond_stack:
        for fm in re.finditer(
            r'(ps-t\d+)->Format\s*==\s*(DXGI_FORMAT_[A-Z0-9_]+|\d+)',
            cond,
            re.IGNORECASE,
        ):
            hints[fm.group(1).lower()] = normalize_dxgi_format_token(fm.group(2))
        if format_variables:
            for fm in _FORMAT_VARIABLE_TEST_RE.finditer(cond):
                slot = format_variables.get(_format_variable_key(fm.group(1)))
                if slot is not None:
                    hints[slot] = normalize_dxgi_format_token(fm.group(2))
    return hints


def _format_bound_material_slots(
    guard: str,
    slots: dict[str, tuple[str, str]],
    changes: dict[str, str],
) -> dict[str, tuple[str, str]]:
    """Find texture assignments backed by a positive format test in this arm."""
    if '$' in guard or _eval_sc(guard, {}) is False:
        return {}
    formats = {
        'Diffuse': 'DXGI_FORMAT_BC7_UNORM_SRGB',
        'LightMap': 'DXGI_FORMAT_BC7_UNORM',
        'NormalMap': 'DXGI_FORMAT_BC5_UNORM',
    }
    hints = extract_slot_format_hints([
        _strip_parens(term) for term in _split_top_and(_strip_parens(guard))
        if re.fullmatch(
            r'ps-t\d+->Format\s*==\s*(?:DXGI_FORMAT_[A-Z0-9_]+|\d+)',
            _strip_parens(term), re.IGNORECASE,
        )
    ])
    bindings = {}
    for slot, (kind, resource) in slots.items():
        if kind not in formats or changes.get(kind) != resource or hints.get(slot) != formats[kind]:
            continue
        if kind in bindings:
            return {}
        bindings[kind] = (slot, resource)
    return bindings


def _switch_arm_bindings(
    arms: list[tuple[str, dict[str, str]]],
    saved: dict[str, str],
    outer_conditions: list[str],
    saw_else: bool,
    switch_domains_cf: dict[str, list[int]],
    dynamic_cf: set[str],
) -> dict[str, dict[str, str]]:
    """Fold the arms of a user-switch block into ``{condition: {key: value}}`` entries.

    ``arms`` are ``(branch condition, net change)`` pairs where an empty value
    clears the key and ``saved`` is the state on block entry.  The same merge
    serves texture kinds and resource aliases.  Without an ``else`` the states
    matching no arm get a complementary entry restoring ``saved``; keys that do
    not vary between arms are dropped, except that a repeated value is still
    recorded so that the neighbours' values do not leak into it.
    """
    if not arms or not all(
        _is_user_switch_branch(c, switch_domains_cf, dynamic_cf) for c, _ in arms if c
    ):
        return {}
    non_empty_arms = [(c, d) for c, d in arms if d]
    all_arms = list(arms)
    if not saw_else:
        comp_cond = simplify_else_over_domain(
            compose_branch_condition([c for c, _ in all_arms], None),
            switch_domains_cf,
        )
        comp_vars = sorted({v for c, _ in all_arms for v in re.findall(r'\$[\\\w]+', c)})
        is_satisfiable = True
        if comp_vars and len(comp_vars) <= 4:
            dom_lists: list[list[int]] = []
            for cv in comp_vars:
                dl = switch_domains_cf.get(cv.casefold())
                if not dl:
                    dom_lists = []
                    break
                dom_lists.append(dl)
            if dom_lists:
                is_satisfiable = any(
                    eval_condition_default(comp_cond, dict(zip(comp_vars, combo)))
                    is True
                    for combo in product(*dom_lists)
                )
        if is_satisfiable:
            touched = {k for _, d in non_empty_arms for k in d}
            all_arms.append(
                (comp_cond, {k: saved.get(k, '') for k in touched})
            )
    distinct_per_key: dict[str, set[str]] = {}
    for _, delta in all_arms:
        for k, v in delta.items():
            distinct_per_key.setdefault(k, set()).add(v)
    varying = {k for k, vals in distinct_per_key.items() if len(vals) >= 2}
    if varying:
        record_arms, record_keys = all_arms, varying
    else:
        # An independent `if $var == N` chain can repeat the same texture: the
        # arm of the last value then equals the state already applied at
        # defaults and does not vary.  It still has to be recorded, or that
        # value falls through to the vanilla material while its neighbours use
        # the authored texture.
        record_arms = non_empty_arms
        record_keys = {k for _, d in non_empty_arms for k, v in d.items() if v}
    out: dict[str, dict[str, str]] = {}
    for arm_cond, delta in record_arms:
        arm_entry = {k: v for k, v in delta.items() if k in record_keys}
        if not arm_entry:
            continue
        # Nested branches (`if $writing … if $haircolor`) must keep the outer
        # condition; otherwise every outer arm overwrites the inner key and
        # only the default texture survives.
        full_arm_cond = (
            ' && '.join(
                f'({part})'
                for part in [*outer_conditions, *([arm_cond] if arm_cond else [])]
                if part
            )
            if outer_conditions
            else arm_cond
        )
        norm_cond = simplify_else_over_domain(full_arm_cond, switch_domains_cf)
        out.setdefault(norm_cond, {}).update(arm_entry)
    return out


def _is_secondary_filter_slot(slot_tok: str, current_tex: dict[str, str], kind: str) -> bool:
    """Return True when ``ps-t[Filter_*_MaxPot]`` would clobber base ``Diffuse``."""
    if not slot_tok.startswith('ps-t['):
        return False
    low = slot_tok.lower()
    if any(tok in low for tok in ('maxpot', 'max_pot', 'potential', 'variant')):
        return kind in current_tex
    return False


def _lookup_filter(slot_tok: str, owner: Any) -> Any:
    """Resolve ``ps-t[<FilterSectionName>]`` against ``owner.filters``."""
    if not (slot_tok.startswith('ps-t[') and slot_tok.endswith(']')):
        return None
    filters = getattr(owner, 'filters', None)
    if not isinstance(filters, dict) or not filters:
        return None
    name = slot_tok[5:-1].strip()
    if not name:
        return None
    if name in filters:
        return filters[name]
    name_cf = name.casefold()
    for key, fdef in filters.items():
        if key.casefold() == name_cf:
            return fdef
    if '\\' in name:
        tail_cf = ('filter' + name.rsplit('\\', 1)[-1]).casefold()
        for key, fdef in filters.items():
            if key.casefold() == tail_cf:
                return fdef
    return None


def _infer_ps_slot_kind(
    slot_tok: str,
    resource_name: str,
    condition_stack: list[str],
    infer_texture_kind: Any,
) -> str | None:
    """Infer texture role for ``ps-t*`` via ``infer_texture_kind`` before ``PS_SLOT_TO_KIND``."""
    owner = getattr(infer_texture_kind, '__self__', None)
    if slot_tok.startswith('ps-t[') and slot_tok.endswith(']'):
        # EFMI ALPHA-14 ``ps-t[<FilterSectionName>] = ref <ResourceName>``:
        # classify from resource name / filename hints / actual DDS header /
        # EFMI-Tools v0.7.1 filename clue first so actual DDS header truth is
        # never overridden by the filter's ``match_format``; fall back to the
        # filter section name and finally ``[Filter*].match_format``.
        kind = infer_texture_kind(resource_name, format_hint=None)
        if kind is None:
            kind = infer_texture_kind(slot_tok)
        if kind is None:
            fdef = _lookup_filter(slot_tok, owner)
            if (
                fdef is not None
                and getattr(fdef, 'match_format', None)
                and re.fullmatch(r'filtertexture\d+', str(fdef.name), re.IGNORECASE)
            ):
                kind = infer_texture_kind(
                    resource_name,
                    format_hint=normalize_dxgi_format_token(fdef.match_format),
                )
        if kind in MATERIAL_MAP_KINDS and slot_tok in getattr(owner, 'injected_slots', ()):
            return None
        return kind
    hints = extract_slot_format_hints(
        condition_stack, getattr(owner, 'format_variables', None)
    )
    hint = hints.get(slot_tok)
    mod_wide_hint = False
    if hint is None:
        slot_hints = getattr(owner, 'slot_format_hints', None)
        if isinstance(slot_hints, dict):
            hint = slot_hints.get(slot_tok)
            mod_wide_hint = hint is not None
    # Slots outside PS_SLOT_TO_KIND (ps-t14/ps-t15 and friends) have no fixed
    # semantic: in the corpus they are bound to name-inferable material maps
    # (mostly Diffuse, some Normal/LightMap), to backups of game slots
    # swapped in and out (usually guarded by ``ps-tN->Format`` checks, either
    # directly or through match variables computed from them), and to opaque
    # names such as ``Resource082``.  They are NOT RabbitFx effect-data
    # slots: RabbitFX's own slots are ps-t60/61/70..74 (see
    # ``rabbitfx_slots.LIBRARY_SLOTS``), and the corpus mods
    # that feed RabbitFX bind ps-t14/15 only to ordinary material maps or
    # game-slot backups, handing textures over via ``Resource\RabbitFX\*``.
    # Their ``ps-tN->Format`` guards
    # describe the pixel format of the bound texture, NOT its semantic role —
    # an SRGB texture is not necessarily a Diffuse map.  For slots outside
    # PS_SLOT_TO_KIND only a name-driven classification is trusted; the bare
    # format hint is not.
    standard_slot = slot_tok in PS_SLOT_TO_KIND
    if standard_slot and mod_wide_hint:
        # The mod-wide vote is what the slot holds under guards elsewhere in
        # the mod, not necessarily in this binding's pass.  When the bound
        # DDS declares its own format, that is the better witness: Kay
        # Champagne Tide binds a BC7_UNORM_SRGB emission map on ps-t22 in a
        # pass whose slots are shifted by one, other passes guard ps-t22 as
        # BC5_UNORM, and the vote turned the emission map into a normal map.
        # A guard written around the binding itself stays authoritative:
        # frame dumps are often saved in another format than the game slot
        # (Kay Sugar Rush ``... BC7-sRGB.dds`` with a BC7_UNORM header under a
        # ``ps-t19`` SRGB guard).
        declared = owner.declared_dxgi_format(resource_name)
        if declared is not None:
            hint = normalize_dxgi_format_token(str(declared))
    kind = infer_texture_kind(resource_name, format_hint=hint if standard_slot else None)
    if kind is None and '[' in slot_tok:
        kind = infer_texture_kind(slot_tok)
    if kind is None:
        kind = PS_SLOT_TO_KIND.get(slot_tok)
    if kind in MATERIAL_MAP_KINDS and slot_tok in getattr(owner, 'injected_slots', ()):
        return None
    return kind


#: Pixel-shader slots RabbitFX 2.8 owns, and the kind a binding written
#: straight against one is recorded as (``efmi/rabbitfx_slots.py`` keeps the
#: table).  Such a binding is the same hand-off as
#: ``Resource\\RabbitFX\\<Name>``, so it is recorded as one and never
#: guessed into a material kind by name/format inference.
RABBITFX_OWNED_SLOTS: frozenset[str] = frozenset(LIBRARY_SLOT_KINDS)
_RABBITFX_SLOT_KINDS: dict[str, str] = LIBRARY_SLOT_KINDS
#: RabbitFX hand-offs that never enter EFF's heuristic texture_refs table:
#: the adapter settles them (DiscardMap -> _HairBrowMask, RainMap downgrade,
#: FXMap cutout pipeline).  They still travel as DrawRange.handoffs.
_HANDOFF_ONLY_KINDS: frozenset[str] = frozenset({'DiscardMap', 'RainMap'})


def _handoff_source(section: IniSection, mod_root: Any = None) -> str:
    """Return ``section``'s INI relative to the mod root, as the adapters name it.

    The same spelling ``adapters/ini_lines.py::section_source`` gives a
    binding, so a draw's hand-off and the adapter's verdict on it meet.
    """
    source_ini = getattr(section, 'source_ini', None)
    if source_ini is None:
        return ''
    path = Path(source_ini)
    if mod_root is not None:
        try:
            return path.relative_to(Path(mod_root)).as_posix()
        except ValueError:
            return path.name
    return path.name


def _handoff_line(section: IniSection, line_index: int) -> int:
    """Return the 1-based file line of ``section.lines[line_index]``."""
    header = getattr(section, 'source_line', None)
    return line_index + 1 if header is None else header + line_index + 1


def _is_backup_or_null_resource(name: str) -> bool:
    """Return True when ``name`` is ``null`` or a transient backup/alias slot."""
    low = str(name or '').strip().lower()
    return not low or low == 'null' or any(
        tok in low for tok in ('backup', 'saved', 'slotentry', 'cutoutselected')
    )


def _consume_draw_handoffs(
    pending,
    previous_glow,
    textures,
    colors,
    *,
    condition_stack=(),
    active_glow_run=None,
):
    """A single Run can feed several draws. Keep its exact binding line while
    that map is still in the draw's scoped texture/colour state or active
    ``RabbitFX\\Run`` branch scope."""
    if not any(item[3] in ('GlowMap', 'Emissive') for item in pending):
        if previous_glow and (
            textures.get('Emissive') == previous_glow[4]
            or any(arm.get('Emissive') == previous_glow[4] for arm in colors.values())
        ):
            pending.append(previous_glow)
        elif active_glow_run is not None:
            run_glow, run_conds = active_glow_run
            if (
                len(condition_stack) >= len(run_conds)
                and tuple(condition_stack[:len(run_conds)]) == run_conds
            ):
                pending.append(run_glow)
    result = tuple(pending)
    pending.clear()
    glow = next((item for item in result if item[3] == 'Emissive' and item[4].lower() != 'null'), None)
    return result, glow


def _clear_color_kind(colors: dict[str, dict[str, str]], kind: str) -> None:
    for key in list(colors):
        colors[key].pop(kind, None)
        if not colors[key]:
            del colors[key]


def _is_cutout_resource(resource_name: str, slot_tok: str = '') -> bool:
    low = resource_name.lower()
    if any(bad in low for bad in ('backup', 'saved', 'selected', 'outlinemask')):
        return False
    if slot_tok in _CUTOUT_SLOTS:
        return True
    return 'fxmap' in low or 'cutout' in low


def _is_user_switch_branch(
    cond: str,
    switch_domains_cf: dict[str, list[int]],
    dynamic_cf: set[str],
) -> bool:
    """Return True when ``cond`` tests at least one user switch variable."""
    vars_in = re.findall(r'\$[\\\w]+', cond)
    if not vars_in:
        return False
    has_switch = False
    for var in vars_in:
        low = var.casefold()
        if is_runtime_scope_variable(var) or low in dynamic_cf:
            continue
        if low in switch_domains_cf:
            has_switch = True
        else:
            return False
    return has_switch


def _filter_user_conditions(
    cond_stack: list[str],
    dynamic_cf: set[str],
) -> tuple[str, ...]:
    """Keep only user-state conditions from ``cond_stack`` (dropping shader/pass guards)."""
    kept: list[str] = []
    for cond in cond_stack:
        low = cond.lower()
        # A test on a resource alias (``Alias !== null``) is the caller's own
        # binding state, resolved while tracing, never a switch a user sets.
        low = _ALIAS_NULL_TEST_RE.sub('', low).strip()
        if not low:
            continue
        if any(
            tok in low
            for tok in (
                'draw_type',
                'ps->cb_',
                'hammingdistance',
                '->format',
                'o0 ===',
                'o0 !==',
                'rt_width',
                'cutout_scope_active',
            )
        ):
            continue
        if re.search(r'\b(?:vs|ps)\s*[!=]=', low):
            continue
        vars_in = re.findall(r'\$[\\\w]+', cond)
        if vars_in and all(
            is_runtime_scope_variable(v) or v.casefold() in dynamic_cf
            for v in vars_in
        ):
            continue
        if not vars_in and re.search(r'\bx\d+\s*==', low):
            continue
        kept.append(cond)
    return tuple(kept)


def is_non_lod0_branch(stack: list[str]) -> bool:
    """Return True when ``stack`` is unreachable in the LOD0 main colour pass."""
    return any(is_non_main_pass_condition(str(cond)) for cond in stack)


_PASS_GUARD_COND_RE = re.compile(
    r'rt_width|rt_height|o0\s*===|o0\s*!==|->format', re.IGNORECASE
)


def _strip_pass_guard_conditions(conds: list[str]) -> list[str]:
    """Drop render-target/format pass guards (``rt_width``, ``o0``, ``*->Format``).

    These are structural pass selectors already resolved by
    ``_is_shadow_only_guard`` pruning; keeping them only splits one logical
    draw into per-pass duplicates.  ``$var`` state conditions and shader
    terms (``vs ==``/``ps ==``/``$pass``/``$vNN``) stay untouched — the
    shader-variant collapser and non-colour-pass filter still need them.
    """
    return [c for c in conds if not _PASS_GUARD_COND_RE.search(str(c))]


# Mixed-transparency capture helpers bind their coverage mask onto a high
# scratch slot (``ps-t112`` for ZhuangFangyiMixed, ``ps-t118`` for
# ArdeliaMixed). A helper using another scratch slot must save that slot
# before replacing it. High slots alone also carry shader-private data.
_MIXED_MASK_RE = re.compile(
    r'^(ps-t(?!116\b)1\d\d)\s*=\s*((?:ref|res|reference)\s+)?([^\s;]+)', re.IGNORECASE
)
_SAVED_MASK_SLOT_RE = re.compile(
    r'^resource\w+\s*=\s*(?:ref|res|reference)\s+(ps-t1\d\d)$',
    re.IGNORECASE | re.MULTILINE,
)
_GREY_SCALE_RE = re.compile(
    r'^\$[\\\w]*grey_opacity_scale\s*=\s*(-?[\d.]+)\s*$', re.IGNORECASE
)


def _mixed_mask_alpha(defaults) -> float | None:
    """Resolve ``$grey_opacity_scale`` (possibly namespaced) from parsed defaults."""
    for key, value in (defaults or {}).items():
        leaf = str(key).rsplit('\\', 1)[-1].lstrip('$').casefold()
        if leaf == 'grey_opacity_scale' and isinstance(value, (int, float)):
            return float(value)
    return None


def _resolve_tracked_conditions(
    conds: list[str],
    variables: dict[str, int],
    defaults: dict | None = None,
    switch_vars_cf: set[str] | None = None,
    dynamic_cf: set[str] | None = None,
    proven: Iterable[str] | None = None,
) -> tuple[list[str], bool]:
    """Fold conditions over tracked constants and non-switch defaults.

    Returns ``(kept_conditions, drop)`` where ``drop`` marks a branch that can
    never execute (e.g. ``if $part_id == 2`` while ``$part_id`` is pinned to
    ``3``, or ``!($enabled == 1)`` when ``$enabled`` is a non-switch constant
    default ``1``).  A condition is only folded when every ``$var`` it names
    is resolvable; user-controlled variables (key/panel/float switches and
    ``persist`` constants, all supplied via ``switch_vars_cf``) are never
    folded to defaults.

    ``proven`` names tracked variables whose value was assigned on the path
    taken to the current line (``VariableStateTracker.assigned_on_path``),
    e.g. a call site's ``$\\NS\\draw_count = 816`` right before ``run =``.
    That value is the one the invoked helper sees, so it folds even when the
    variable is runtime-dynamic, and it overrides the declared default of the
    same leaf name.  A value merged out of an ``if`` arm is not proven and
    keeps the old protection (the ``$BShot`` case below).
    """
    proven_set = set(proven or ())
    env: dict[str, int] = {}
    for key, value in (defaults or {}).items():
        if not isinstance(value, (int, float)):
            continue
        k = str(key)
        cf = k.casefold()
        leaf_k = '$' + k.rsplit('\\', 1)[-1].lstrip('$')
        if is_runtime_scope_variable(k) or is_runtime_scope_variable(leaf_k):
            continue
        is_dynamic = dynamic_cf and (
            cf in dynamic_cf
            or ('$' + k.lstrip('$')).casefold() in dynamic_cf
            or leaf_k.casefold() in dynamic_cf
        )
        if not is_dynamic and switch_vars_cf and (
            cf in switch_vars_cf
            or ('$' + k.lstrip('$')).casefold() in switch_vars_cf
            or leaf_k.casefold() in switch_vars_cf
        ):
            continue
        env[k if k.startswith('$') else '$' + k] = value
        if '\\' in k:
            env.setdefault('$' + k.rsplit('\\', 1)[-1], value)
    for key, value in variables.items():
        # Ephemeral runtime variables (dynamic) and user switches must never be
        # folded from the linear trace either: a one-shot transient write such
        # as ``$BShot = -1`` inside a first-frame sync branch freezes into the
        # trace and would otherwise kill every steady-state draw as a dead
        # branch.  The defaults loop above already skips them; apply the same
        # protection to tracked assignments.
        tk = str(key)
        tcf = tk.casefold()
        leaf_tk = '$' + tk.rsplit('\\', 1)[-1].lstrip('$')
        if is_runtime_scope_variable(tk) or is_runtime_scope_variable(leaf_tk):
            continue
        is_switch = bool(switch_vars_cf and (
            tcf in switch_vars_cf
            or ('$' + tk.lstrip('$')).casefold() in switch_vars_cf
            or ('$' + tk.rsplit('\\', 1)[-1].lstrip('$')).casefold() in switch_vars_cf
        ))
        is_dynamic = bool(dynamic_cf and (
            tcf in dynamic_cf
            or ('$' + tk.lstrip('$')).casefold() in dynamic_cf
            or ('$' + tk.rsplit('\\', 1)[-1].lstrip('$')).casefold() in dynamic_cf
        ))
        is_proven = key in proven_set
        # Callers may fold the dynamic names into ``switch_vars_cf`` too
        # (``replay_external_draws``); a proven value lifts only the dynamic
        # protection, never that of a user switch or persist variable.
        if is_dynamic:
            if not is_proven:
                continue
        elif is_switch:
            continue
        env['$' + tk.lstrip('$')] = value
        if '\\' in tk:
            leaf_key = '$' + tk.rsplit('\\', 1)[-1]
            if is_proven:
                env[leaf_key] = value
            else:
                env.setdefault(leaf_key, value)
    if not env:
        return list(conds), False
    kept: list[str] = []
    for cond in conds:
        vars_in = re.findall(r'\$[\\\w]+', cond)
        if not vars_in or not all(v in env for v in vars_in):
            kept.append(cond)
            continue
        result = eval_condition_default(cond, env)
        if result is False:
            return kept, True
        if result is True:
            continue
        kept.append(cond)
    return kept, False


_is_shadow_only_guard = is_non_main_pass_condition


_SKIP_HELPER_SUBSTRINGS = (
    'efmiv1\\',
    'rabbitfx\\',
    'efmittl\\',
    'restore',
    'texturesend',
    'cutoutend',
    'nativeend',
    'exit',
    'customshader_',
    'mergedskeleton',
    'clear',
)
_DRAW_COMP_EXACT_RE = re.compile(r'CommandList_Draw_Component\d+')
_HELPER_ALIAS_RE = re.compile(
    rf'^(Resource[^\s=;]+)\s*=\s*{_REF_KW}(Resource[^\s;]+)', re.IGNORECASE
)
_HELPER_PS_ASSIGN_RE = re.compile(
    rf'^(ps-t(?:\d+|\[[^\]]+\]))\s*=\s*{_REF_KW}(Resource[^\s;]+)',
    re.IGNORECASE,
)
_HELPER_RUN_RE = re.compile(r'run\s*=\s*(\S+)', re.IGNORECASE)


class TextureHelperTracer:
    """Tracer for non-draw texture setup helpers."""

    def __init__(
        self,
        section_map,
        draw_re,
        ttl_run_re,
        texture_bind_re,
        resources,
        defaults,
        infer_texture_kind,
        key_swaps=None,
        dynamic_variables=None,
    ):
        self.section_map = section_map
        self.draw_re = draw_re
        self.ttl_run_re = ttl_run_re
        self.texture_bind_re = texture_bind_re
        self.resources = resources
        self.defaults = defaults
        self.infer_texture_kind = infer_texture_kind
        self.key_swaps = key_swaps or {}
        self.dynamic_variables = set(dynamic_variables or ())
        self._dynamic_cf = frozenset(str(v).casefold() for v in self.dynamic_variables)

    @staticmethod
    def _record_alias_arms(
        out_color_bindings: dict | list | None,
        alias_arms: dict[str, str] | None,
        cond_str: str,
        kind: str | None,
    ) -> None:
        """Add ``{caller switch condition: {kind: resource}}`` arms for one alias bind."""
        if not isinstance(out_color_bindings, dict) or not alias_arms or kind is None:
            return
        for c_expr, c_res in alias_arms.items():
            if cond_str:
                c_expr = f'{c_expr} && ({cond_str})'
            out_color_bindings.setdefault(ConditionExpr(c_expr), {})[kind] = c_res

    @staticmethod
    def extract_slot_format_hints(cond_stack: list[str]) -> dict[str, str]:
        return extract_slot_format_hints(cond_stack)

    def _trace_texture_helper(
        self,
        helper_name: str,
        out_textures: dict[str, str],
        out_color_bindings: dict[str, dict[str, str]] | list[dict],
        visited: set[str] | None = None,
        direct_colors: dict[str, dict[str, str]] | None = None,
        var_env: dict[str, int] | None = None,
        caller_aliases: dict[str, str] | None = None,
        caller_alias_bindings: dict[str, dict[str, str]] | None = None,
        out_slots: dict[str, tuple[str, str]] | None = None,
        caller_slot_kinds: dict[str, str] | None = None,
    ) -> None:
        """Trace ``helper_name``; ``caller_aliases`` / ``caller_alias_bindings`` are the
        resource aliases the calling command list holds, unconditional and per
        switch condition, used to resolve ``ps-tN = Alias`` binds;
        ``caller_slot_kinds`` maps the sampler slots the caller already bound to
        their texture kind.

        ``out_slots`` receives the final ``ps-tN`` binds as ``{slot: (kind,
        resource)}``; an empty resource means the helper rebinds the slot to
        nothing, which retires whatever the caller had bound there.
        """
        root_trace = direct_colors is None
        if direct_colors is None:
            direct_colors = {}
        if visited is None:
            visited = set()
        if helper_name in visited or len(visited) > 8:
            return
        low_name = helper_name.lower()
        if any(skip in low_name for skip in _SKIP_HELPER_SUBSTRINGS):
            return
        sec = resolve_section_name(self.section_map, helper_name)
        if sec is None or _DRAW_COMP_EXACT_RE.fullmatch(sec.name):
            return
        if any(
            self.draw_re.search(raw.strip()) or self.ttl_run_re.match(raw.strip())
            for raw in sec.lines
        ):
            return
        visited.add(helper_name)
        branches = BranchTracker()
        aliases: dict[str, str] = {
            name.casefold(): target
            for name, target in (caller_aliases or {}).items()
            if target
        }
        # Caller arms arrive as ``{condition: {alias: resource}}``; the tracer
        # indexes them the other way round.
        alias_colors: dict[str, dict[str, str]] = {}
        for cond, arms in (caller_alias_bindings or {}).items():
            for name, res_name in arms.items():
                if res_name:
                    alias_colors.setdefault(name.casefold(), {})[cond] = res_name
        # Namespaced aliases (``Resource\Ns\CurrentD = ref Resource\Ns\Outfit_D``,
        # Perlica Velvet Nocturne) are aliases too; the RabbitFX/EFMITTL handoff
        # namespaces keep their own path below.
        alias_re = _HELPER_ALIAS_RE
        ps_assign_re = _HELPER_PS_ASSIGN_RE
        dynamic_cf = self._dynamic_cf

        # Object-system texture dispatch (Si Ink Mist CommandList019 style):
        # helpers branch on plain integer variables such as ``$v076`` that the
        # *caller* assigned immediately before ``run =``.  Those values are
        # deterministic runtime state for this invocation, so arms that cannot
        # execute must be skipped instead of first/last-seen merged.  Variables
        # absent from the tracked environment (user switches, object-detection
        # flags, shader probes) keep the verdict unknown and the arm is still
        # explored, preserving colour-variant harvesting.
        local_vars: dict[str, int] = dict(var_env or {})
        format_predicates: dict[str, str] = {}
        eval_frames: list[dict[str, bool]] = []

        def _verdict(cond: str) -> bool | None:
            # ``Alias !== null`` asks whether the caller left the alias bound.
            cond = _ALIAS_NULL_TEST_RE.sub(_alias_null_test, cond)
            env = {'$' + str(k).lstrip('$'): v for k, v in local_vars.items()}
            return _eval_sc(cond, env)

        def _alias_null_test(match: re.Match) -> str:
            value = aliases.get(match.group(1).casefold())
            if value is None:
                return match.group(0)
            bound = bool(value)
            return '1 == 1' if bound == (match.group(2) == '!==') else '1 == 0'

        def _frames_active() -> bool:
            return all(fr['active'] for fr in eval_frames)

        def user_condition_key(cond_stack: list[str]) -> str:
            user_conds = _filter_user_conditions(cond_stack, dynamic_cf)
            return ' && '.join(user_conds) if user_conds else ''

        for raw in sec.lines:
            st = raw.partition(';')[0].strip()
            if not st:
                continue
            low = st.lower()
            if low.startswith('if '):
                cond = _expand_format_predicates(st[3:].strip(), format_predicates)
                branches.push_if(cond)
                verdict = _verdict(cond)
                eval_frames.append({
                    'closed': verdict is True,
                    'active': verdict is not False,
                })
                continue
            if low.startswith('elif ') or low.startswith('else if '):
                raw_cond = st[5:].strip() if low.startswith('elif ') else st[8:].strip()
                cond = _expand_format_predicates(raw_cond, format_predicates)
                branches.next_elif(cond)
                if eval_frames:
                    fr = eval_frames[-1]
                    if fr['closed']:
                        fr['active'] = False
                    else:
                        verdict = _verdict(cond)
                        fr['active'] = verdict is not False
                        if verdict is True:
                            fr['closed'] = True
                continue
            if low == 'else':
                branches.next_else()
                if eval_frames:
                    fr = eval_frames[-1]
                    fr['active'] = not fr['closed']
                continue
            if low.startswith('endif'):
                branches.pop_endif()
                if eval_frames:
                    eval_frames.pop()
                continue
            if not _frames_active():
                continue
            var_assign = _VAR_ASSIGN_RE.match(st)
            if var_assign:
                try:
                    local_vars[var_assign.group(1)] = int(var_assign.group(2))
                except (TypeError, ValueError):
                    pass
                format_predicates.pop(('$' + var_assign.group(1)).casefold(), None)
                continue
            fmt_pred = _extract_format_predicate_assign(st)
            if fmt_pred is not None:
                _forget_local_var(local_vars, fmt_pred[0])
                format_predicates[fmt_pred[0].casefold()] = fmt_pred[1]
                continue
            any_assign = _ANY_VAR_ASSIGN_RE.match(st)
            if any_assign:
                _forget_local_var(local_vars, any_assign.group(1))
                format_predicates.pop(any_assign.group(1).casefold(), None)
            h_conds = branches.conditions
            am = None if self.texture_bind_re.search(st) else alias_re.match(st)
            if am:
                alias_name, target_res = am.group(1).casefold(), am.group(2)
                if (
                    not target_res.lower().startswith('ps-t')
                    and 'backup' not in alias_name
                    and 'saved' not in alias_name
                ):
                    vis = default_condition_visible(h_conds, self.defaults)
                    if vis or alias_name not in aliases:
                        aliases[alias_name] = target_res
                    cond_str = user_condition_key(h_conds)
                    if cond_str:
                        alias_colors.setdefault(alias_name, {})[cond_str] = target_res
                    else:
                        # An unconditional reassignment retires the caller's
                        # conditional arms of this alias.
                        alias_colors.pop(alias_name, None)
                continue
            rm = _HELPER_RUN_RE.fullmatch(st)
            if rm:
                self._trace_texture_helper(
                    rm.group(1),
                    out_textures,
                    out_color_bindings,
                    visited,
                    direct_colors,
                    var_env=dict(local_vars),
                    caller_aliases=aliases,
                    caller_alias_bindings=alias_colors,
                )
                continue
            tx = self.texture_bind_re.search(st)
            if tx:
                kind = handoff_kind(tx.group(1))
                res_name = aliases.get(tx.group(2).casefold(), tx.group(2))
                if (
                    res_name in self.resources
                    and self.resources[res_name].normalized_filename
                ):
                    if default_condition_visible(h_conds, self.defaults) or kind not in out_textures:
                        out_textures[kind] = res_name
                continue
            pm = ps_assign_re.match(st)
            if pm:
                slot_name = pm.group(1).lower()
                raw_res = pm.group(2)
                raw_cf = raw_res.casefold()
                resolved, chain = raw_res, [raw_cf]
                while resolved.casefold() in aliases:
                    resolved = aliases[resolved.casefold()]
                    if resolved.casefold() in chain:
                        break
                    chain.append(resolved.casefold())
                # The alias chain back to the caller names the binding's role
                # (``ResourceCurrentN``); the static slot table only answers
                # when no link does.
                kind = next(
                    (
                        named for link in chain[:-1]
                        if (named := self.infer_texture_kind(link)) is not None
                    ),
                    None,
                )
                if kind is None:
                    kind = _infer_ps_slot_kind(
                        slot_name, resolved, h_conds, self.infer_texture_kind
                    )
                if kind is None:
                    kind = (caller_slot_kinds or {}).get(slot_name)
                # Last-write-wins unless an arm visible at defaults binds
                # the slot, exactly like ``out_textures`` below.
                records_slot = out_slots is not None and kind is not None and (
                    slot_name not in out_slots
                    or default_condition_visible(h_conds, self.defaults)
                )
                if (
                    resolved not in self.resources
                    or not self.resources[resolved].normalized_filename
                ):
                    if records_slot:
                        out_slots[slot_name] = (kind, '')
                    self._record_alias_arms(
                        out_color_bindings, alias_colors.get(raw_cf),
                        user_condition_key(h_conds) if kind is not None else '',
                        kind,
                    )
                    continue
                if records_slot:
                    out_slots[slot_name] = (kind, resolved)
                if kind in ('Diffuse', 'NormalMap', 'LightMap', 'HighLightMap', 'Emissive'):
                    if _is_secondary_filter_slot(slot_name, out_textures, kind):
                        continue
                    if default_condition_visible(h_conds, self.defaults) or kind not in out_textures:
                        out_textures[kind] = resolved
                    cond_str = user_condition_key(h_conds)
                    if cond_str:
                        direct_colors.setdefault(cond_str, {})[kind] = resolved
                    # The caller's switch arms of this alias are texture arms
                    # of this slot whatever its current value is.
                    self._record_alias_arms(
                        out_color_bindings, alias_colors.get(raw_cf), cond_str, kind
                    )

        if root_trace and isinstance(out_color_bindings, dict):
            for c_expr, slot_map in direct_colors.items():
                for kind, res_name in slot_map.items():
                    # The unconditional/base texture already represents the default
                    # branch.  Emit only true variant arms; otherwise the exporter
                    # would clone an extra object whose material is identical to the
                    # default state.
                    if out_textures.get(kind) != res_name:
                        out_color_bindings.setdefault(
                            ConditionExpr(c_expr), {}
                        )[kind] = res_name


def _tracked_var_key(
    token: str,
    variables: dict[str, int],
    namespace: str | None = None,
) -> str | None:
    """Return the ``variables`` key a ``$token`` resolves to, if any.

    Cross-namespace assignments (``$\\NS\\var = N``) are stored under their
    qualified key; an unqualified ``$var`` inside a section whose
    ``namespace`` is ``NS`` resolves to it, and a unique leaf suffix match is
    accepted as a last resort for helpers lacking a declared namespace.  An
    ambiguous leaf names no single value, so it resolves to nothing.
    """
    if token in variables:
        return token
    if '\\' not in token:
        if namespace:
            ns_key = '\\' + namespace + '\\' + token
            if ns_key in variables:
                return ns_key
        suffix = '\\' + token
        matches = [k for k in variables if k.casefold().endswith(suffix.casefold())]
        if len(matches) == 1:
            return matches[0]
        return None
    leaf = token.rsplit('\\', 1)[-1]
    return leaf if leaf in variables else None


def _substitute_draw_vars(
    line: str,
    variables: dict[str, int],
    namespace: str | None = None,
) -> str:
    """Replace ``$name`` tokens inside a drawindexed line with tracked int assignments.

    See ``_tracked_var_key`` for how a token resolves to a tracked key.
    """

    def repl(m: re.Match) -> str:
        key = _tracked_var_key(m.group(1), variables, namespace)
        return m.group(0) if key is None else str(variables[key])

    return _VAR_TOKEN_RE.sub(repl, line)


def _extract_ttl_alpha_expr(raw_rhs: str) -> str | None:
    """Return cleaned expression when ``$\\EFMITTL\\alpha`` references a ``$var``."""
    cleaned = raw_rhs.partition(';')[0].strip()
    if '$' in cleaned:
        return cleaned
    return None


@dataclass
class _TexBranchFrame:
    """State saved on entering an ``if`` block inside a draw command list."""

    outer_conditions: list[str]
    saved_tex: dict[str, str]
    saved_ps_slots: dict[str, tuple[str, str]]
    saved_colors: dict[str, dict[str, str]] = field(default_factory=dict)
    # Resource aliases in force on block entry, and the net change the current
    # arm made to them (``''`` = cleared); merged exactly like texture arms.
    saved_aliases: dict[str, str] = field(default_factory=dict)
    current_alias_delta: dict[str, str] = field(default_factory=dict)
    had_draw: bool = False
    arms: list[tuple[str, dict[str, str]]] = field(default_factory=list)
    alias_arms: list[tuple[str, dict[str, str]]] = field(default_factory=list)
    material_passes: dict[str, dict[str, tuple[str, str]]] = field(default_factory=dict)
    current_delta: dict[str, str] = field(default_factory=dict)
    # Texture kinds whose variant conditions were already emitted by a nested
    # draw-free ``if/else`` block inside this frame; still carried in
    # ``current_delta`` for default-arm resolution, but excluded from the outer
    # frame's coarser ``_switch_arm_bindings`` output.
    nested_color_kinds: set[str] = field(default_factory=set)
    saw_else: bool = False
    saved_ttl: tuple[int | None, int | None, float | None, str | None, int | None] = (
        None,
        None,
        None,
        None,
        None,
    )
    default_ttl: tuple[int | None, int | None, float | None, str | None, int | None] | None = (
        None
    )
    saved_res: dict[str, str] = field(default_factory=dict)
    default_res: dict[str, str] | None = None
    ttl_arms: list[
        tuple[str, tuple[int | None, int | None, float | None, str | None, int | None]]
    ] = field(default_factory=list)

    def record_arm(self, condition, guard, slots):
        self.arms.append((condition, dict(self.current_delta)))
        self.alias_arms.append((condition, dict(self.current_alias_delta)))
        self.current_alias_delta = {}
        bindings = _format_bound_material_slots(guard, slots, self.current_delta)
        if bindings:
            self.material_passes[condition] = bindings

    def companion_slots(self, condition, delta):
        """Use one matching main material pass to complete a diffuse-only draw."""
        selected = self.material_passes.get(condition, {})
        if delta.keys() != {'Diffuse'} or selected.keys() != {'Diffuse'}:
            return {}
        companion_kinds = ('LightMap', 'NormalMap')
        candidates = {
            tuple(bindings[kind] for kind in companion_kinds)
            for bindings in self.material_passes.values()
            if bindings.keys() == {'Diffuse', *companion_kinds}
            and bindings['Diffuse'][1] == delta['Diffuse']
        }
        if len(candidates) != 1:
            return {}
        return dict(zip(companion_kinds, candidates.pop()))


def collect_component_draws(
    sections,
    draw_section_to_cids,
    components,
    mesh_comment_re,
    alpha_draw_comment_re,
    draw_re,
    texture_bind_re,
    ps_tex_bind_re,
    resources,
    defaults,
    infer_texture_kind,
    resolve_ttl_alpha,
    ttl_value_re,
    ttl_run_re,
    trace_texture_helper,
    var_dispatch_textures,
    var_dispatch_all,
    material_sites=None,
    *,
    key_swaps=None,
    section_map=None,
    dynamic_variables=None,
    dds_dims=None,
    protected_variables=None,
):
    """Collect DrawRange records across active component draw command lists."""
    external_invocations: list[tuple] = []
    has_explicit_entrypoints = bool(draw_section_to_cids)
    switch_domains_cf: dict[str, list[int]] = {}
    for k, v in (key_swaps or {}).items():
        vals = [int(x) for x in (v.get('values') or ()) if isinstance(x, (int, float))]
        if vals:
            switch_domains_cf[k.casefold()] = vals
    dynamic_cf = {str(v).casefold() for v in (dynamic_variables or ())}
    dynamic_set = set(dynamic_variables or ())
    protected_cf = set(switch_domains_cf) | dynamic_cf
    for _pv in (protected_variables or ()):
        _s = str(_pv)
        protected_cf.add(_s.casefold())
        protected_cf.add(('$' + _s.lstrip('$')).casefold())
        if '\\' in _s:
            protected_cf.add(
                ('$' + _s.rsplit('\\', 1)[-1].lstrip('$')).casefold()
            )

    seen_section_keys: set[tuple[str, str]] = set()
    backup_from_ps_re = re.compile(
        rf'^(Resource[^\s=;]+)\s*=\s*{_REF_KW}(ps-t\d+)\s*$', re.IGNORECASE
    )
    ps_any_assign_re = re.compile(
        rf'^(ps-t(?:\d+|\[[^\]]+\]))\s*=\s*{_REF_KW}([^\s;]+)\s*$',
        re.IGNORECASE,
    )
    rabbitfx_null_re = re.compile(
        rf'^Resource\\(?:EFMITTL|RabbitFX)\\([A-Za-z0-9_]+)\s*=\s*{_REF_KW}null\s*$',
        re.IGNORECASE,
    )
    cutout_alias_re = re.compile(
        rf'^(Resource\w*Cutout\w*Selected\w*)\s*=\s*{_REF_KW}([^\s;]+)\s*$',
        re.IGNORECASE,
    )

    def _resource_area(res_name: str) -> int:
        if dds_dims is None:
            return 0
        rd = resources.get(res_name)
        if rd is None or not rd.normalized_filename:
            return 0
        root_dir = getattr(sections[0], 'source_ini', None)
        if root_dir is None:
            return 0
        # Infer root via TextureKindInference bound root if available.
        bound_self = getattr(infer_texture_kind, '__self__', None)
        base = getattr(bound_self, 'root', root_dir.parent)
        w, h = dds_dims(base / rd.normalized_filename)
        return w * h

    resolve_pool_copy = make_pool_copy_resolver(sections, components)

    for section in sections:
        sec_key = (section.namespace.casefold(), section.name.casefold())
        cids_for_section: list[int] = []
        if section.name in draw_section_to_cids:
            cids_for_section = list(draw_section_to_cids[section.name])
        else:
            m = re.fullmatch(r'CommandList_Draw_Component(\d+)', section.name)
            if m and not has_explicit_entrypoints:
                cids_for_section = [int(m.group(1))]
        if not cids_for_section:
            continue
        if sec_key in seen_section_keys:
            # Skip duplicate same-name CommandList_Draw_ComponentN sections
            # (e.g. appended template residue in Mod 1 Component 16).
            continue
        seen_section_keys.add(sec_key)

        if any(PASS_THROUGH_DRAW_RE.match(raw.strip()) for raw in section.lines):
            for pass_cid in cids_for_section:
                components.setdefault(pass_cid, ComponentDef(pass_cid)).cpu_posed = True

        cid = cids_for_section[0]
        comp = components.setdefault(cid, ComponentDef(cid))

        branches = BranchTracker()
        tex_stack: list[_TexBranchFrame] = []
        pending_mesh_name = f'Component{cid}'
        pending_vertex_count: int | None = None
        pending_color_bindings: dict[str, dict[str, str]] = {}
        pending_ttl_first: int | None = None
        pending_ttl_count: int | None = None
        pending_ttl_alpha: float | None = None
        pending_ttl_alpha_expr: str | None = None
        pending_ttl_mask_channel: int | None = None
        pending_ttl_arms: list[
            tuple[list[str], int, int, float | None, str | None, int | None]
        ] = []
        pending_mask_res: str | None = None
        pending_mask_alpha: float | None = None
        current_resources: dict[str, str] = {}
        mesh_saves: dict[str, str] = {}
        current_texture_refs: dict[str, str] = {}
        current_ps_slots: dict[str, tuple[str, str]] = {}
        # Resource aliases (``Diffuse = ref ResourceX``) the caller holds, and
        # the switch-conditional alias arms reachable from this command list.
        current_aliases: dict[str, str] = {}
        pending_alias_bindings: dict[str, dict[str, str]] = {}
        slot_backups: dict[str, tuple[str, str] | None] = {}
        cutout_selected_res: str | None = None
        active_cutouts: list[tuple[tuple[str, ...], str]] = []
        variables: dict[str, int] = {}
        variable_branches = VariableStateTracker(variables, branches, defaults)
        format_predicates: dict[str, str] = {}
        pass_eval = PassPartialEvaluator(
            pass_ctx=MAIN_COLOR_PASS,
            defaults=defaults,
            symbolic_vars=protected_cf,
            dynamic_vars=dynamic_cf,
        )

        def _default_branch_visible(conds: Iterable[str]) -> bool:
            simplified: list[str] = []
            for c in conds:
                verdict, residual = pass_eval.simplify_condition(str(c))
                if verdict is False:
                    return False
                if verdict is True:
                    continue
                if residual:
                    simplified.append(residual)
            return default_condition_visible(simplified, defaults, dynamic_set)
        seen_draws: set[tuple] = set()
        previous_glow = None
        active_glow_run: tuple[tuple[str, str, int, str, str], tuple[str, ...]] | None = None
        # Hand-offs to effect libraries seen since the previous draw, newest
        # per ``(kind)`` last: ``(file, section, line, kind, resource)``.
        pending_handoffs: list[tuple[str, str, int, str, str]] = []
        _handoff_mod_root = getattr(
            getattr(infer_texture_kind, '__self__', None), 'root', None
        )

        def _record_handoff(
            section: IniSection,
            line_index: int,
            kind: str,
            resource: str,
            extra_conditions: list[str] | tuple[str, ...] = (),
        ) -> None:
            conditions = list(branches.conditions) + list(extra_conditions)
            if is_non_lod0_branch(conditions) or any(
                _is_shadow_only_guard(c) for c in conditions
            ):
                return
            kept = [item for item in pending_handoffs if item[3] != kind]
            kept.append((
                _handoff_source(section, _handoff_mod_root), section.name,
                _handoff_line(section, line_index), kind, resource,
            ))
            pending_handoffs[:] = kept

        def _recompute_from_ps_slots(
            removed_kind: str | None,
        ) -> None:
            if removed_kind is None:
                return
            replacement = None
            for _s, (k, r) in current_ps_slots.items():
                if k == removed_kind:
                    replacement = r
            if replacement is not None:
                current_texture_refs[removed_kind] = replacement
            else:
                current_texture_refs.pop(removed_kind, None)

        def _set_cutout(
            cond_tuple: tuple[str, ...],
            res_name: str,
            raw_conds: Iterable[str] | None = None,
        ) -> None:
            nonlocal active_cutouts
            if not pass_eval.is_active:
                return
            check_conds = branches.conditions if raw_conds is None else raw_conds
            if any(is_non_main_pass_condition(c) for c in check_conds):
                return
            rd = resources.get(res_name)
            if rd is None or not rd.normalized_filename:
                return
            norm_tuple = tuple(
                simplify_else_over_domain(c, switch_domains_cf)
                for c in cond_tuple
            )
            if not norm_tuple:
                active_cutouts = [((), res_name)]
                return
            active_cutouts = [
                (c, r) for c, r in active_cutouts if c != norm_tuple
            ]
            active_cutouts.append((norm_tuple, res_name))

        def _clear_cutouts(
            cond_tuple: tuple[str, ...],
            raw_conds: Iterable[str] | None = None,
        ) -> None:
            nonlocal active_cutouts
            if not pass_eval.is_active:
                return
            check_conds = branches.conditions if raw_conds is None else raw_conds
            if any(is_non_main_pass_condition(c) for c in check_conds):
                return
            if not cond_tuple:
                active_cutouts = []

        def _record_tex_binding(
            kind: str,
            resource_name: str,
            from_ps_slot: str = '',
        ) -> None:
            if is_non_lod0_branch(branches.conditions):
                return
            # Shadow/depth-only passes (``rt_width == rt_height`` square-target
            # guard and friends) bind scratch textures purely for the shadow
            # cast — e.g. Chen Qianyu's ``ps-t[FilterTexture_C0_Diffuse]`` atlas
            # inside the Sun ShadowMap stage, after which ``RestoreInitialTextures``
            # returns the colour pass to native vanilla textures.  Letting those
            # bindings into the colour-material state machine poisons every mesh
            # drawn by the nested ``run`` with the shadow-pass texture.
            if any(_is_shadow_only_guard(c) for c in branches.conditions):
                return
            if _is_secondary_filter_slot(from_ps_slot, current_texture_refs, kind):
                return
            if (
                kind == 'Emissive'
                and from_ps_slot
                and 'Emissive' in current_texture_refs
                and not tex_stack
            ):
                old_area = _resource_area(current_texture_refs['Emissive'])
                new_area = _resource_area(resource_name)
                if old_area > new_area > 0:
                    return
            current_texture_refs[kind] = resource_name
            if from_ps_slot:
                current_ps_slots[from_ps_slot] = (kind, resource_name)
            if tex_stack:
                tex_stack[-1].current_delta[kind] = resource_name
            else:
                # Top-level unconditional texture assignment supersedes any
                # earlier conditional colour variant on the same texture kind.
                _clear_color_kind(pending_color_bindings, kind)

        def _run_inline_state_helper(
            helper_sec: IniSection, depth: int = 0
        ) -> None:
            nonlocal cutout_selected_res, current_texture_refs
            if depth > 6 or not pass_eval.is_active:
                return
            h_branches = BranchTracker()
            for index, h_raw in enumerate(helper_sec.lines):
                hst = h_raw.partition(';')[0].strip()
                if not hst:
                    continue
                hlow = hst.lower()
                if hlow.startswith('if '):
                    cond_h = hst[3:].strip()
                    h_branches.push_if(cond_h)
                    pass_eval.push_if(cond_h)
                    continue
                if hlow.startswith('elif '):
                    cond_h = hst[5:].strip()
                    h_branches.next_elif(cond_h)
                    pass_eval.next_elif(cond_h)
                    continue
                if hlow.startswith('else if '):
                    cond_h = hst[8:].strip()
                    h_branches.next_elif(cond_h)
                    pass_eval.next_elif(cond_h)
                    continue
                if hlow == 'else':
                    h_branches.next_else()
                    pass_eval.next_else()
                    continue
                if hlow.startswith('endif'):
                    h_branches.pop_endif()
                    pass_eval.pop_endif()
                    continue
                if not pass_eval.is_active:
                    continue
                if pass_eval.assign_line(hst):
                    continue
                full_conds = branches.conditions + h_branches.conditions
                user_conds = _filter_user_conditions(full_conds, dynamic_cf)

                bkp = backup_from_ps_re.match(hst)
                if bkp:
                    slot_backups[bkp.group(1).casefold()] = current_ps_slots.get(
                        bkp.group(2).lower()
                    )
                    continue

                ca = cutout_alias_re.match(hst)
                if ca:
                    rhs_tok = ca.group(2)
                    if rhs_tok.lower() == 'null':
                        cutout_selected_res = None
                        _clear_cutouts(user_conds, full_conds)
                    elif rhs_tok in resources and resources[rhs_tok].normalized_filename:
                        cutout_selected_res = rhs_tok
                        _set_cutout(user_conds, rhs_tok, full_conds)
                    continue

                sub_run = re.fullmatch(r'run\s*=\s*(\S+)', hst, re.IGNORECASE)
                if sub_run and section_map is not None:
                    sub_name = sub_run.group(1)
                    sub_low = sub_name.lower()
                    if any(
                        tok in sub_low
                        for tok in ('saferabbitfx', 'rabbitfx\\run', 'rabbitfx\\clean')
                    ):
                        continue
                    sub_sec = resolve_section_name(section_map, sub_name)
                    if sub_sec is not None and sub_sec is not helper_sec:
                        has_sub_d = any(
                            draw_re.search(x.strip()) or ttl_run_re.match(x.strip())
                            for x in sub_sec.lines
                        )
                        if not has_sub_d:
                            _run_inline_state_helper(sub_sec, depth + 1)
                            continue

                rnull = rabbitfx_null_re.match(hst)
                if rnull:
                    k = handoff_kind(rnull.group(1))
                    current_texture_refs.pop(k, None)
                    if not full_conds:
                        _clear_color_kind(pending_color_bindings, k)
                        pending_handoffs[:] = [item for item in pending_handoffs if item[3] != k]
                    continue

                tx = texture_bind_re.search(hst)
                if tx:
                    k = handoff_kind(tx.group(1))
                    rname = tx.group(2)
                    _record_handoff(helper_sec, index, k, rname, h_branches.conditions)
                    if k == 'FXMap' and _is_cutout_resource(rname):
                        _set_cutout(user_conds, rname, full_conds)
                    elif (
                        k not in _HANDOFF_ONLY_KINDS
                        and not _is_backup_or_null_resource(rname)
                        and default_condition_visible(full_conds, defaults, dynamic_set)
                    ):
                        _record_tex_binding(k, rname)
                    continue

                pm = ps_any_assign_re.match(hst)
                if pm:
                    slot_tok = pm.group(1).lower()
                    rhs_tok = pm.group(2)
                    rhs_cf = rhs_tok.casefold()
                    if rhs_cf in current_aliases:
                        rhs_tok = current_aliases[rhs_cf] or 'null'
                        rhs_cf = rhs_tok.casefold()
                    if rhs_cf == 'null' or rhs_cf in slot_backups or (
                        rhs_tok not in resources
                        and ('backup' in rhs_cf or 'saved' in rhs_cf or 'save' in rhs_cf or 'slotentry' in rhs_cf)
                    ) or (
                        rhs_tok in resources
                        and not resources[rhs_tok].normalized_filename
                        and not rhs_cf.endswith('cutoutselected')
                        and rhs_cf != (cutout_selected_res or '').casefold()
                    ):
                        if slot_tok in _CUTOUT_SLOTS:
                            if rhs_cf != 'null':
                                _clear_cutouts(user_conds, full_conds)
                            continue
                        restored = slot_backups.get(rhs_cf)
                        old = current_ps_slots.pop(slot_tok, None)
                        if restored is not None:
                            current_ps_slots[slot_tok] = restored
                            current_texture_refs[restored[0]] = restored[1]
                        elif old is not None:
                            _recompute_from_ps_slots(old[0])
                        continue
                    if slot_tok in _CUTOUT_SLOTS:
                        if rhs_cf.endswith('cutoutselected'):
                            if not active_cutouts and cutout_selected_res:
                                _set_cutout(user_conds, cutout_selected_res, full_conds)
                            continue
                        if _is_cutout_resource(rhs_tok, slot_tok):
                            _set_cutout(user_conds, rhs_tok, full_conds)
                        continue
                    if slot_tok in RABBITFX_OWNED_SLOTS:
                        # A slot RabbitFX owns: its meaning is the library's
                        # (``LIBRARY_SLOT_KINDS``), not a guess from the resource
                        # name.  Record the hand-off for the decision channel
                        # and let the draw that follows carry it.
                        _record_handoff(
                            helper_sec, index, _RABBITFX_SLOT_KINDS[slot_tok],
                            rhs_tok if rhs_cf != 'null' else 'null',
                            extra_conditions=h_branches.conditions,
                        )
                        continue
                    if (
                        slot_tok.startswith('ps-t')
                        and slot_tok[4:].isdigit()
                        and int(slot_tok[4:]) >= 60
                    ):
                        # Other high slots: the name is the only evidence.
                        kind = infer_texture_kind(rhs_tok)
                    else:
                        kind = _infer_ps_slot_kind(
                            slot_tok, rhs_tok, full_conds, infer_texture_kind
                        )
                    if (
                        kind
                        and rhs_tok in resources
                        and resources[rhs_tok].normalized_filename
                        and default_condition_visible(full_conds, defaults, dynamic_set)
                    ):
                        _record_tex_binding(kind, rhs_tok, from_ps_slot=slot_tok)

        restores = slot_restore_lines(section.lines)
        for line_index, raw in enumerate(section.lines):
            stripped = raw.strip()
            if not stripped:
                continue

            mm = mesh_comment_re.search(stripped)
            if mm:
                pending_mesh_name = mm.group(1)
                pending_vertex_count = int(mm.group(2))
                continue
            am = alpha_draw_comment_re.match(stripped)
            if am:
                pending_mesh_name = am.group(1).strip()
                pending_vertex_count = None
                continue

            is_ttl_comment = stripped.startswith(';') and 'EFMI TTL:' in stripped
            if stripped.startswith(';') and not is_ttl_comment:
                continue

            code = stripped.partition(';')[0].strip() if not is_ttl_comment else stripped
            if not code:
                continue
            low_code = code.lower()

            # Detect local shader-probe flags like `local $is_maxpot = 0` vs `$is_maxpot = 1`
            # inside HammingDistance / Format checks: keep the initial `0` default!
            var_assign = _VAR_ASSIGN_RE.match(code)
            if var_assign:
                variable_branches.assign(
                    var_assign.group(1), int(var_assign.group(2))
                )
                format_predicates.pop(('$' + var_assign.group(1)).casefold(), None)
            else:
                fmt_pred = _extract_format_predicate_assign(code)
                if fmt_pred is not None:
                    variable_branches.forget(fmt_pred[0])
                    format_predicates[fmt_pred[0].casefold()] = fmt_pred[1]
                else:
                    any_assign = _ANY_VAR_ASSIGN_RE.match(code)
                    if any_assign:
                        variable_branches.forget(any_assign.group(1))
                        format_predicates.pop(any_assign.group(1).casefold(), None)

            if low_code.startswith('if '):
                outer_conds = branches.conditions
                cond_expr = _expand_format_predicates(code[3:].strip(), format_predicates)
                variable_branches.push_if()
                branches.push_if(cond_expr)
                pass_eval.push_if(cond_expr)
                tex_stack.append(
                    _TexBranchFrame(
                        outer_conditions=outer_conds,
                        saved_tex=dict(current_texture_refs),
                        saved_ps_slots=dict(current_ps_slots),
                        saved_colors={c: dict(arm) for c, arm in pending_color_bindings.items()},
                        saved_aliases=dict(current_aliases),
                        saved_ttl=(
                            pending_ttl_first,
                            pending_ttl_count,
                            pending_ttl_alpha,
                            pending_ttl_alpha_expr,
                            pending_ttl_mask_channel,
                        ),
                        saved_res=dict(current_resources),
                    )
                )
                continue
            if low_code.startswith('elif ') or low_code.startswith('else if '):
                rhs_cond = _expand_format_predicates(
                    code[5:].strip() if low_code.startswith('elif ') else code[8:].strip(),
                    format_predicates,
                )
                arm_was_active = pass_eval.is_active
                if tex_stack and branches:
                    cur_cond = branches.conditions[-1]
                    if arm_was_active:
                        tex_stack[-1].record_arm(cur_cond, branches.frames[-1][1], current_ps_slots)
                        if (
                            pending_ttl_first is not None
                            and pending_ttl_count is not None
                            and (pending_ttl_first, pending_ttl_count)
                            != (tex_stack[-1].saved_ttl[0], tex_stack[-1].saved_ttl[1])
                        ):
                            tex_stack[-1].ttl_arms.append((
                                cur_cond,
                                (
                                    pending_ttl_first,
                                    pending_ttl_count,
                                    pending_ttl_alpha,
                                    pending_ttl_alpha_expr,
                                    pending_ttl_mask_channel,
                                ),
                            ))
                        if _default_branch_visible(branches.conditions):
                            tex_stack[-1].default_ttl = (
                                pending_ttl_first,
                                pending_ttl_count,
                                pending_ttl_alpha,
                                pending_ttl_alpha_expr,
                                pending_ttl_mask_channel,
                            )
                            tex_stack[-1].default_res = dict(current_resources)
                    current_texture_refs = dict(tex_stack[-1].saved_tex)
                    if tex_stack[-1].had_draw:
                        pending_color_bindings = {c: dict(arm) for c, arm in tex_stack[-1].saved_colors.items()}
                    current_ps_slots = dict(tex_stack[-1].saved_ps_slots)
                    current_resources = dict(tex_stack[-1].saved_res)
                    current_aliases = dict(tex_stack[-1].saved_aliases)
                    tex_stack[-1].current_delta = {}
                    tex_stack[-1].current_alias_delta = {}
                    (
                        pending_ttl_first,
                        pending_ttl_count,
                        pending_ttl_alpha,
                        pending_ttl_alpha_expr,
                        pending_ttl_mask_channel,
                    ) = tex_stack[-1].saved_ttl
                variable_branches.switch_arm()
                branches.next_elif(rhs_cond)
                pass_eval.next_elif(rhs_cond)
                if active_glow_run is not None and len(branches.conditions) <= len(active_glow_run[1]):
                    active_glow_run = None
                continue
            if low_code == 'else':
                arm_was_active = pass_eval.is_active
                if tex_stack and branches:
                    cur_cond = branches.conditions[-1]
                    if arm_was_active:
                        tex_stack[-1].record_arm(cur_cond, branches.frames[-1][1], current_ps_slots)
                        if (
                            pending_ttl_first is not None
                            and pending_ttl_count is not None
                            and (pending_ttl_first, pending_ttl_count)
                            != (tex_stack[-1].saved_ttl[0], tex_stack[-1].saved_ttl[1])
                        ):
                            tex_stack[-1].ttl_arms.append((
                                cur_cond,
                                (
                                    pending_ttl_first,
                                    pending_ttl_count,
                                    pending_ttl_alpha,
                                    pending_ttl_alpha_expr,
                                    pending_ttl_mask_channel,
                                ),
                            ))
                        if _default_branch_visible(branches.conditions):
                            tex_stack[-1].default_ttl = (
                                pending_ttl_first,
                                pending_ttl_count,
                                pending_ttl_alpha,
                                pending_ttl_alpha_expr,
                                pending_ttl_mask_channel,
                            )
                            tex_stack[-1].default_res = dict(current_resources)
                    current_texture_refs = dict(tex_stack[-1].saved_tex)
                    if tex_stack[-1].had_draw:
                        pending_color_bindings = {c: dict(arm) for c, arm in tex_stack[-1].saved_colors.items()}
                    current_ps_slots = dict(tex_stack[-1].saved_ps_slots)
                    current_resources = dict(tex_stack[-1].saved_res)
                    current_aliases = dict(tex_stack[-1].saved_aliases)
                    tex_stack[-1].current_delta = {}
                    tex_stack[-1].current_alias_delta = {}
                    tex_stack[-1].saw_else = True
                    (
                        pending_ttl_first,
                        pending_ttl_count,
                        pending_ttl_alpha,
                        pending_ttl_alpha_expr,
                        pending_ttl_mask_channel,
                    ) = tex_stack[-1].saved_ttl
                variable_branches.switch_arm()
                branches.next_else()
                pass_eval.next_else()
                if active_glow_run is not None and len(branches.conditions) <= len(active_glow_run[1]):
                    active_glow_run = None
                continue
            if low_code.startswith('endif'):
                arm_was_active = pass_eval.is_active
                variable_branches.pop_endif()
                pass_eval.pop_endif()
                guard = branches.frames[-1][1] if branches else ''
                last_cond = branches.pop_endif()
                if active_glow_run is not None and len(branches.conditions) < len(active_glow_run[1]):
                    active_glow_run = None
                if tex_stack:
                    frame = tex_stack.pop()
                    if last_cond and arm_was_active:
                        frame.record_arm(last_cond, guard, current_ps_slots)
                        full_last = [*frame.outer_conditions, last_cond]
                        if (
                            pending_ttl_first is not None
                            and pending_ttl_count is not None
                            and (pending_ttl_first, pending_ttl_count)
                            != (frame.saved_ttl[0], frame.saved_ttl[1])
                        ):
                            frame.ttl_arms.append((
                                last_cond,
                                (
                                    pending_ttl_first,
                                    pending_ttl_count,
                                    pending_ttl_alpha,
                                    pending_ttl_alpha_expr,
                                    pending_ttl_mask_channel,
                                ),
                            ))
                        if _default_branch_visible(full_last):
                            if frame.default_ttl is None:
                                frame.default_ttl = (
                                    pending_ttl_first,
                                    pending_ttl_count,
                                    pending_ttl_alpha,
                                    pending_ttl_alpha_expr,
                                    pending_ttl_mask_channel,
                                )
                            if frame.default_res is None:
                                frame.default_res = dict(current_resources)
                    if not frame.had_draw and frame.ttl_arms:
                        distinct_ttl = {
                            (t[0], t[1])
                            for _, t in frame.ttl_arms
                            if t[0] is not None and t[1] is not None
                        }
                        if len(distinct_ttl) >= 2 and all(
                            _is_user_switch_branch(c, switch_domains_cf, dynamic_cf)
                            for c, _ in frame.ttl_arms
                            if c
                        ):
                            pending_ttl_arms = [
                                (
                                    [*frame.outer_conditions, arm_cond],
                                    t[0],
                                    t[1],
                                    t[2],
                                    t[3],
                                    t[4],
                                )
                                for arm_cond, t in frame.ttl_arms
                                if t[0] is not None and t[1] is not None
                            ]
                    if frame.default_ttl is not None and not frame.had_draw:
                        (
                            pending_ttl_first,
                            pending_ttl_count,
                            pending_ttl_alpha,
                            pending_ttl_alpha_expr,
                            pending_ttl_mask_channel,
                        ) = frame.default_ttl
                    if frame.had_draw:
                        # Draws occurred inside the conditional block: restore
                        # pre-block texture/resource state unless saved_res was empty.
                        current_texture_refs = dict(frame.saved_tex)
                        pending_color_bindings = frame.saved_colors
                        current_ps_slots = dict(frame.saved_ps_slots)
                        current_aliases = dict(frame.saved_aliases)
                        if frame.saved_res:
                            current_resources = dict(frame.saved_res)
                        elif frame.default_res is not None:
                            current_resources = dict(frame.default_res)
                    else:
                        if frame.default_res is not None:
                            current_resources = dict(frame.default_res)
                        else:
                            current_resources = dict(frame.saved_res)
                        # Draw-free block: apply ONLY the arm true at defaults, and
                        # capture structural texture variants across switch arms.
                        merged = dict(frame.saved_tex)
                        non_empty_arms = [
                            (c, d) for c, d in frame.arms if d
                        ]
                        applied_default = False
                        current_ps_slots = dict(frame.saved_ps_slots)
                        merged_aliases = dict(frame.saved_aliases)
                        for arm_cond, delta in frame.alias_arms:
                            if _default_branch_visible(
                                [*frame.outer_conditions, *([arm_cond] if arm_cond else [])],
                            ):
                                for ak, av in delta.items():
                                    if av:
                                        merged_aliases[ak] = av
                                    else:
                                        merged_aliases.pop(ak, None)
                                break
                        current_aliases = merged_aliases
                        for arm_cond, delta in frame.arms:
                            full_arm = [*frame.outer_conditions, arm_cond]
                            if is_non_lod0_branch(full_arm):
                                continue
                            if _default_branch_visible(full_arm):
                                for dk, dv in delta.items():
                                    if dv:
                                        merged[dk] = dv
                                    else:
                                        merged.pop(dk, None)
                                for kind, (slot, resource) in frame.companion_slots(arm_cond, delta).items():
                                    if kind not in merged:
                                        merged[kind] = resource
                                        current_ps_slots[slot] = (kind, resource)
                                applied_default = True
                                break
                        current_texture_refs = merged if applied_default else dict(frame.saved_tex)
                        if tex_stack:
                            # Propagate the inner block's default-arm net delta into
                            # the enclosing branch frame so nested draw-free
                            # ``if/else`` blocks (e.g. transparency × diffuse) do not
                            # drop the binding when the outer ``endif`` restores
                            # ``frame.saved_tex``.
                            parent_frame = tex_stack[-1]
                            for dk, dv in current_texture_refs.items():
                                if frame.saved_tex.get(dk) != dv:
                                    parent_frame.current_delta[dk] = dv
                            for dk in frame.saved_tex:
                                if dk not in current_texture_refs:
                                    parent_frame.current_delta[dk] = ''
                            for ak, av in current_aliases.items():
                                if frame.saved_aliases.get(ak) != av:
                                    parent_frame.current_alias_delta[ak] = av
                            for ak in frame.saved_aliases:
                                if ak not in current_aliases:
                                    parent_frame.current_alias_delta[ak] = ''

                        inner_color_bindings = _switch_arm_bindings(
                            frame.arms,
                            frame.saved_tex,
                            frame.outer_conditions,
                            frame.saw_else,
                            switch_domains_cf,
                            dynamic_cf,
                        )
                        for cond, arm in inner_color_bindings.items():
                            filtered_arm = {
                                k: v
                                for k, v in arm.items()
                                if k not in frame.nested_color_kinds
                            }
                            if filtered_arm:
                                pending_color_bindings.setdefault(
                                    ConditionExpr(cond), {}
                                ).update(filtered_arm)
                        if tex_stack and inner_color_bindings:
                            for arm in inner_color_bindings.values():
                                tex_stack[-1].nested_color_kinds.update(arm.keys())
                        for cond, arm in _switch_arm_bindings(
                            frame.alias_arms,
                            frame.saved_aliases,
                            frame.outer_conditions,
                            frame.saw_else,
                            switch_domains_cf,
                            dynamic_cf,
                        ).items():
                            pending_alias_bindings.setdefault(cond, {}).update(
                                arm
                            )
                continue

            if not pass_eval.is_active:
                continue

            # Propagate concrete/finite-set variable assignments (including
            # variable-to-variable copies such as `$efmi_guard_*_pass = $slot_pass`).
            pass_eval.assign_line(code)

            condition_stack = branches.conditions

            bkp = backup_from_ps_re.match(code)
            if bkp:
                slot_backups[bkp.group(1).casefold()] = current_ps_slots.get(
                    bkp.group(2).lower()
                )
                continue

            if _save_mesh_binding(code, current_resources, mesh_saves):
                continue
            alias_assign = _RESOURCE_ALIAS_ASSIGN_RE.match(code)
            if alias_assign and not cutout_alias_re.match(code):
                alias_name = alias_assign.group(1).casefold()
                target = alias_assign.group(2)
                resolved = current_aliases.get(target, target)
                if resolved.lower() == 'null' or (
                    resolved not in resources
                    or not resources[resolved].normalized_filename
                ):
                    new_value = ''
                else:
                    new_value = resolved
                current_aliases[alias_name] = new_value
                if tex_stack:
                    tex_stack[-1].current_alias_delta[alias_name] = new_value
                else:
                    # A top-level assignment supersedes earlier conditional arms.
                    for arm in pending_alias_bindings.values():
                        arm.pop(alias_name, None)
                continue
            ca = cutout_alias_re.match(code)
            if ca:
                user_conds = _filter_user_conditions(condition_stack, dynamic_cf)
                rhs_tok = ca.group(2)
                if rhs_tok.lower() == 'null':
                    cutout_selected_res = None
                    _clear_cutouts(user_conds, condition_stack)
                elif rhs_tok in resources and resources[rhs_tok].normalized_filename:
                    cutout_selected_res = rhs_tok
                    _set_cutout(user_conds, rhs_tok, condition_stack)
                continue

            bind = re.match(
                rf'^(ib|vb0|vb1|vb2|vb3)\s*=\s*{_REF_KW}(?:(Resource[^\s,;]+)|(Pool\w+)\s*\[[^\]]*\])',
                code,
                re.IGNORECASE,
            )
            if bind:
                key = bind.group(1).lower()
                resource_name = bind.group(2)
                if resource_name is None:
                    # `vb0 = ref Pool008[$v021]` — the RWBuffer pool element is
                    # a GPU-side shape-key/deformer scratch copy; fall back to
                    # the CPU-side resource it was initialised from.
                    resource_name = resolve_pool_copy(bind.group(3), cid)
                else:
                    resource_name = mesh_saves.get(resource_name.casefold(), resource_name)
            if bind and resource_name:
                if not is_non_lod0_branch(condition_stack):
                    current_resources[key] = resource_name
                    if (
                        not condition_stack
                        or default_condition_visible(
                            condition_stack, defaults, dynamic_set
                        )
                    ) and key not in comp.resources:
                        comp.resources[key] = resource_name
                elif key not in current_resources and key not in comp.resources:
                    comp.resources[key] = resource_name
                    current_resources[key] = resource_name

            if PASS_THROUGH_DRAW_RE.match(code):
                comp.cpu_posed = True
                pass_stack = tuple(condition_stack)
                if (
                    pass_stack not in comp.pass_through_conditions
                    and not any(
                        _is_shadow_only_guard(c) for c in condition_stack
                    )
                ):
                    comp.pass_through_conditions.append(pass_stack)
                    if not pass_stack:
                        # Vanilla geometry redrawn with no condition: the
                        # textures in force are this component's material.
                        for kind, res_name in current_texture_refs.items():
                            comp.texture_refs.setdefault(kind, res_name)
                for cond, arm in pending_color_bindings.items():
                    comp.color_bindings.setdefault(str(cond), {}).update(arm)

            disp_assign = re.fullmatch(
                r'(\$\w*draw\w*)\s*=\s*(\d+)', code, re.IGNORECASE
            )
            if disp_assign:
                dvar, dval = disp_assign.group(1), int(disp_assign.group(2))
                if dval != 0:
                    matched_tex = dict(var_dispatch_all.get(dvar, {}))
                    matched_tex.update(
                        var_dispatch_textures.get((dvar, dval), {})
                    )
                    for mk, mv in matched_tex.items():
                        _record_tex_binding(mk, mv)
                continue

            if re.fullmatch(
                r'run\s*=\s*CommandList\\RabbitFX\\Run',
                code,
                re.IGNORECASE,
            ):
                if not is_non_lod0_branch(condition_stack) and not any(
                    _is_shadow_only_guard(c) for c in condition_stack
                ):
                    run_glow = next(
                        (item for item in reversed(pending_handoffs) if item[3] in ('GlowMap', 'Emissive')),
                        None,
                    )
                    if run_glow is not None and run_glow[4].lower() != 'null':
                        active_glow_run = (run_glow, tuple(condition_stack))
                    else:
                        active_glow_run = None
                        previous_glow = None
                continue

            if re.fullmatch(
                r'run\s*=\s*CommandList\\RabbitFX\\Clean(?:Textures)?',
                code,
                re.IGNORECASE,
            ):
                if not any(_is_shadow_only_guard(c) for c in condition_stack) and low_code.endswith('\\clean'):
                    active_cutouts = []
                    current_texture_refs.pop('Emissive', None)
                    _clear_color_kind(pending_color_bindings, 'Emissive')
                    pending_handoffs[:] = [item for item in pending_handoffs if item[3] != 'Emissive']
                    previous_glow = None
                    active_glow_run = None
                continue

            if re.fullmatch(
                r'run\s*=\s*CommandList_RestoreNativeTextures',
                code,
                re.IGNORECASE,
            ) or re.fullmatch(
                r'run\s*=\s*RestoreInitialTextures',
                code,
                re.IGNORECASE,
            ):
                current_texture_refs = {}
                current_ps_slots = {}
                active_cutouts = []
                pending_color_bindings.clear()
                previous_glow = None
                active_glow_run = None
                continue

            rnull = rabbitfx_null_re.match(code)
            if rnull:
                kind = handoff_kind(rnull.group(1))
                current_texture_refs.pop(kind, None)
                if tex_stack:
                    tex_stack[-1].current_delta[kind] = ''
                else:
                    _clear_color_kind(pending_color_bindings, kind)
                    pending_handoffs[:] = [item for item in pending_handoffs if item[3] != kind]
                if kind == 'Emissive' and (
                    not tex_stack
                    or (active_glow_run is not None and len(condition_stack) <= len(active_glow_run[1]))
                ):
                    active_glow_run = None
                    previous_glow = None
                continue

            tex = texture_bind_re.search(code)
            if tex:
                kind = handoff_kind(tex.group(1))
                resource_name = tex.group(2)
                _record_handoff(section, line_index, kind, resource_name)
                if kind == 'FXMap' and _is_cutout_resource(resource_name):
                    user_conds = _filter_user_conditions(condition_stack, dynamic_cf)
                    _set_cutout(user_conds, resource_name)
                elif (
                    kind not in _HANDOFF_ONLY_KINDS
                    and not _is_backup_or_null_resource(resource_name)
                ):
                    _record_tex_binding(kind, resource_name)
                continue

            pm = ps_any_assign_re.match(code)
            if pm:
                slot_tok = pm.group(1).lower()
                rhs_tok = pm.group(2)
                rhs_cf = rhs_tok.casefold()
                if slot_tok in RABBITFX_OWNED_SLOTS and line_index not in restores:
                    _record_handoff(
                        section, line_index, _RABBITFX_SLOT_KINDS[slot_tok],
                        rhs_tok if rhs_cf != 'null' else 'null',
                    )
                user_conds = _filter_user_conditions(condition_stack, dynamic_cf)
                if rhs_cf == 'null' or rhs_cf in slot_backups or (
                    rhs_tok not in resources
                    and ('backup' in rhs_cf or 'saved' in rhs_cf or 'save' in rhs_cf or 'slotentry' in rhs_cf)
                ) or (
                    rhs_tok in resources
                    and not resources[rhs_tok].normalized_filename
                    and not rhs_cf.endswith('cutoutselected')
                    and rhs_cf != (cutout_selected_res or '').casefold()
                ):
                    if slot_tok in _CUTOUT_SLOTS:
                        if rhs_cf != 'null':
                            _clear_cutouts(user_conds)
                    else:
                        restored = slot_backups.get(rhs_cf)
                        old = current_ps_slots.pop(slot_tok, None)
                        if restored is not None:
                            current_ps_slots[slot_tok] = restored
                            current_texture_refs[restored[0]] = restored[1]
                        elif old is not None:
                            _recompute_from_ps_slots(old[0])
                        if slot_tok == 'ps-t60' and (
                            not tex_stack
                            or (active_glow_run is not None and len(condition_stack) <= len(active_glow_run[1]))
                        ):
                            active_glow_run = None
                            previous_glow = None
                elif slot_tok in _CUTOUT_SLOTS:
                    if rhs_cf.endswith('cutoutselected'):
                        if not active_cutouts and cutout_selected_res:
                            _set_cutout(user_conds, cutout_selected_res)
                    elif _is_cutout_resource(rhs_tok, slot_tok):
                        _set_cutout(user_conds, rhs_tok)
                elif not (
                    slot_tok.startswith('ps-t')
                    and slot_tok[4:].isdigit()
                    and int(slot_tok[4:]) >= 60
                ):
                    kind = _infer_ps_slot_kind(
                        slot_tok, rhs_tok, condition_stack, infer_texture_kind
                    )
                    if (
                        kind
                        and rhs_tok in resources
                        and resources[rhs_tok].normalized_filename
                    ):
                        _record_tex_binding(kind, rhs_tok, from_ps_slot=slot_tok)
                continue

            ttl_value = ttl_value_re.match(code)
            if ttl_value:
                if not tex_stack:
                    pending_ttl_arms = []
                if ttl_value.group(1).lower() == 'first':
                    pending_ttl_first = int(ttl_value.group(2))
                else:
                    pending_ttl_count = int(ttl_value.group(2))
                continue

            if low_code.startswith(r'$\efmittl\alpha') and '=' in code:
                rhs_alpha = code.split('=', 1)[1]
                pending_ttl_alpha = resolve_ttl_alpha(rhs_alpha)
                pending_ttl_alpha_expr = _extract_ttl_alpha_expr(rhs_alpha)
                continue
            if low_code.startswith(r'$\efmittl\mask_channel') and '=' in code:
                try:
                    pending_ttl_mask_channel = int(code.split('=', 1)[1].strip())
                except ValueError:
                    pass
                continue

            is_ttl_draw = is_ttl_comment
            ttl_source = 'unknown'
            if ttl_run_re.match(code):
                ttl_source = 'library'
                if pending_ttl_arms:
                    arms_to_emit = list(pending_ttl_arms)
                    pending_ttl_arms = []
                    pending_ttl_count = None
                    pending_ttl_first = None
                    pending_ttl_alpha = None
                    pending_ttl_alpha_expr = None
                    pending_ttl_mask_channel = None
                    for tf in tex_stack:
                        tf.had_draw = True
                    if is_non_lod0_branch(condition_stack) or any(
                        _is_shadow_only_guard(c) for c in condition_stack
                    ):
                        continue
                    draw_resources = dict(current_resources)
                    draw_textures = dict(current_texture_refs)
                    draw_cutouts = list(active_cutouts)
                    draw_colors = {
                        ConditionExpr(k): dict(v)
                        for k, v in pending_color_bindings.items()
                    }
                    selection = (
                        material_sites.get((id(section), line_index))
                        if material_sites
                        else None
                    )
                    handoffs, previous_glow = _consume_draw_handoffs(
                        pending_handoffs,
                        previous_glow,
                        draw_textures,
                        draw_colors,
                        condition_stack=condition_stack,
                        active_glow_run=active_glow_run,
                    )
                    for (
                        arm_conds,
                        arm_first,
                        arm_count,
                        arm_alpha,
                        arm_alpha_expr,
                        arm_mask_ch,
                    ) in arms_to_emit:
                        if arm_count <= 3:
                            comp.degenerate_draw_count += 1
                            continue
                        arm_conditions, arm_dead = _resolve_tracked_conditions(
                            list(arm_conds),
                            variables,
                            defaults,
                            protected_cf,
                            dynamic_cf,
                        )
                        if arm_dead:
                            continue
                        arm_conditions = _strip_pass_guard_conditions(arm_conditions)
                        arm_key = (
                            arm_count,
                            arm_first,
                            tuple(arm_conditions),
                            True,
                            arm_alpha,
                            arm_alpha_expr,
                            arm_mask_ch,
                            tuple(sorted(draw_resources.items())),
                            tuple(sorted(draw_textures.items())),
                            tuple(draw_cutouts),
                        )
                        if arm_key in seen_draws:
                            continue
                        seen_draws.add(arm_key)
                        arm_draw = DrawRange(
                            component_id=cid,
                            count=arm_count,
                            first=arm_first,
                            conditions=arm_conditions,
                            mesh_name=pending_mesh_name,
                             commented_vertex_count=pending_vertex_count,
                             ttl=True,
                             ttl_source='library',
                             ttl_alpha=arm_alpha,
                            ttl_alpha_expr=arm_alpha_expr,
                            ttl_mask_channel=arm_mask_ch,
                            color_bindings=draw_colors,
                            cutout_refs=draw_cutouts,
                            resources=draw_resources,
                            texture_refs=draw_textures,
                            handoffs=handoffs,
                        )
                        comp.draws.extend(
                            selection.draws(arm_draw) if selection else [arm_draw]
                        )
                    continue
                if pending_ttl_first is None or pending_ttl_count is None:
                    continue
                count, first = pending_ttl_count, pending_ttl_first
                ttl_alpha = pending_ttl_alpha
                ttl_alpha_expr = pending_ttl_alpha_expr
                ttl_mask_channel = pending_ttl_mask_channel
                pending_ttl_count = None
                pending_ttl_first = None
                pending_ttl_alpha = None
                pending_ttl_alpha_expr = None
                pending_ttl_mask_channel = None
                is_ttl_draw = True
            else:
                ttl_alpha = None
                ttl_alpha_expr = None
                ttl_mask_channel = None
                run = re.fullmatch(r'run\s*=\s*(\S+)', code, re.IGNORECASE)
                if run:
                    helper_name = run.group(1)
                    target_sec = (
                        resolve_section_name(section_map, helper_name)
                        if section_map is not None
                        else None
                    )
                    # Replay starts with the caller's buffers, not the helper's
                    # final bindings (which may be a restore after the last draw).
                    entry_resources = current_resources
                    entry_saves = mesh_saves.copy() if mesh_saves else None
                    if target_sec is not None:
                        helper_mesh_res = _extract_mesh_buffer_bindings(
                            target_sec,
                            section_map,
                            resolve_pool_copy,
                            cid,
                            current=entry_resources,
                            saves=mesh_saves,
                        )
                        if helper_mesh_res and not any(
                            _is_shadow_only_guard(c) for c in condition_stack
                        ):
                            current_resources = dict(current_resources)
                            for _mk, _mr in helper_mesh_res.items():
                                if not is_non_lod0_branch(condition_stack):
                                    current_resources[_mk] = _mr
                                    if (
                                        not condition_stack
                                        or default_condition_visible(
                                            condition_stack, defaults, dynamic_set
                                        )
                                    ) and _mk not in comp.resources:
                                        comp.resources[_mk] = _mr
                                elif (
                                    _mk not in current_resources
                                    and _mk not in comp.resources
                                ):
                                    comp.resources[_mk] = _mr
                                    current_resources[_mk] = _mr
                        # Track mixed-transparency mask helpers
                        # (``ps-t112 = ResourceMask`` bind / ``= ref`` restore)
                        # such as CommandList\ZhuangFangyiMixed\Bind|Restore.
                        helper_lines = [
                            line.partition(';')[0].strip() for line in target_sec.lines
                        ]
                        saved_slots = {
                            slot.casefold()
                            for slot in _SAVED_MASK_SLOT_RE.findall('\n'.join(helper_lines))
                        }
                        for line in helper_lines:
                            _mm = _MIXED_MASK_RE.match(line)
                            if _mm:
                                slot, ref, _rhs = _mm.groups()
                                _rd = resources.get(_rhs)
                                _rhs_cf = _rhs.casefold()
                                _is_ref = bool(ref)
                                if _is_ref and not any(
                                    k in _rhs_cf for k in ('saved', 'save', 'backup')
                                ):
                                    # Capture-pipeline internal reference such as
                                    # ``ps-t117 = ref ResourcePart05Depth`` (depth
                                    # peel feed): neither a mask bind nor a restore,
                                    # leave the pending mask untouched.
                                    pass
                                elif (
                                    _is_ref
                                    or _rhs_cf == 'null'
                                    or _rd is None
                                    or not _rd.normalized_filename
                                ):
                                    pending_mask_res = None
                                    pending_mask_alpha = None
                                elif slot.casefold() in saved_slots or slot.casefold() == 'ps-t112':
                                    pending_mask_res = _rhs
                            _ma = _GREY_SCALE_RE.match(line)
                            if _ma:
                                try:
                                    pending_mask_alpha = float(_ma.group(1))
                                except ValueError:
                                    pass
                    has_ext_draws = target_sec is not None and any(
                        draw_re.search(r.strip())
                        or 'drawindexed' in r.lower()
                        or ttl_run_re.match(r.strip())
                        or (
                            re.match(r'^\s*run\s*=\s*(\S+)', r, re.IGNORECASE)
                            and not any(
                                k in r.lower()
                                for k in (
                                    'texturesbegin',
                                    'texturesend',
                                    'cutoutbegin',
                                    'cutoutend',
                                    'cutoutapply',
                                    'nativebegin',
                                    'nativeend',
                                    'bindfxmap',
                                    'fxmap',
                                    'saferabbitfx',
                                    'clearrabbitfx',
                                    'rabbitfx\\run',
                                    'rabbitfx\\clean',
                                )
                            )
                        )
                        for r in target_sec.lines
                    )
                    helper_low = helper_name.lower()
                    if (
                        target_sec is not None
                        and not has_ext_draws
                        and pass_eval.exec_pure_state_helper(target_sec, section_map)
                    ):
                        continue
                    if (
                        target_sec is not None
                        and not has_ext_draws
                        and (
                            any(
                                tok in helper_low
                                for tok in (
                                    'texturesbegin',
                                    'texturesend',
                                    'cutoutbegin',
                                    'cutoutend',
                                    'cutoutapply',
                                    'nativebegin',
                                    'nativeend',
                                    'restore',
                                    'bindfxmap',
                                    'fxmap',
                                    'clearrabbitfx',
                                )
                            )
                            or (
                                'rabbitfx' in helper_low
                                and 'rabbitfx\\run' not in helper_low
                                and 'rabbitfx\\clean' not in helper_low
                            )
                        )
                    ):
                        if any(_is_shadow_only_guard(c) for c in condition_stack):
                            continue
                        if 'bindfxmap' in helper_low and not _filter_user_conditions(
                            condition_stack, dynamic_cf
                        ):
                            active_cutouts = []
                        _run_inline_state_helper(target_sec)
                        continue
                    helper_tex: dict[str, str] = {}
                    helper_colors: dict[str, dict[str, str]] = {}
                    helper_slots: dict[str, tuple[str, str]] = {}
                    trace_texture_helper(
                        helper_name,
                        helper_tex,
                        helper_colors,
                        var_env=dict(variables),
                        caller_aliases=current_aliases,
                        caller_alias_bindings={
                            str(k): dict(v)
                            for k, v in pending_alias_bindings.items()
                        },
                        out_slots=helper_slots,
                        caller_slot_kinds={
                            slot: kind for slot, (kind, _res) in current_ps_slots.items()
                        },
                    )
                    # A helper rebinding a sampler slot replaces whatever the
                    # caller held there, including binding it to nothing.
                    for slot, (kind, res_name) in helper_slots.items():
                        old = current_ps_slots.pop(slot, None)
                        if old is not None and old[0] != kind:
                            _recompute_from_ps_slots(old[0])
                        if res_name:
                            _record_tex_binding(kind, res_name, from_ps_slot=slot)
                        else:
                            _recompute_from_ps_slots(kind)
                    if helper_tex:
                        for hk, hv in helper_tex.items():
                            if not any(kind == hk for kind, _ in helper_slots.values()):
                                _record_tex_binding(hk, hv)
                    if helper_colors:
                        for ck, cv in helper_colors.items():
                            pending_color_bindings.setdefault(
                                ConditionExpr(ck), {}
                            ).update(cv)
                    if has_ext_draws and any(
                        _is_shadow_only_guard(c) for c in condition_stack
                    ):
                        continue
                    if has_ext_draws:
                        for tf in tex_stack:
                            tf.had_draw = True
                    external_invocations.append((
                        helper_name,
                        cid,
                        list(condition_stack),
                        dict(entry_resources) if entry_resources is current_resources else entry_resources,
                        dict(current_texture_refs),
                        list(active_cutouts),
                        dict(variables),
                        {
                            ConditionExpr(k): dict(v)
                            for k, v in pending_color_bindings.items()
                        },
                        pending_ttl_first,
                        pending_ttl_count,
                        pending_ttl_alpha,
                        pending_ttl_alpha_expr,
                        pending_ttl_mask_channel,
                        (
                            pending_mask_res,
                            pending_mask_alpha
                            if pending_mask_alpha is not None
                            else _mixed_mask_alpha(defaults),
                        )
                        if pending_mask_res
                        else None,
                        # Variables the caller assigned on the path to this
                        # ``run`` (same arm, or unconditional): the invoked
                        # helper's guards on them are decidable per invocation.
                        set(variable_branches.assigned_on_path),
                        entry_saves,
                    ))
                    continue
                dm = draw_re.search(
                    _substitute_draw_vars(code, variables, section.namespace)
                )
                if not dm:
                    continue
                count = int(dm.group(1) or dm.group(3))
                first = int(dm.group(2) or dm.group(4))

            for tf in tex_stack:
                tf.had_draw = True
            if count <= 3:
                comp.degenerate_draw_count += 1
                continue
            conditions, _dead_branch = _resolve_tracked_conditions(
                list(condition_stack),
                variables,
                defaults,
                protected_cf,
                dynamic_cf,
            )
            if _dead_branch:
                continue
            simplified_conds: list[str] = []
            for c in conditions:
                verdict, residual = pass_eval.simplify_condition(c)
                if verdict is False:
                    _dead_branch = True
                    break
                if verdict is True:
                    continue
                if residual:
                    simplified_conds.append(residual)
            if _dead_branch:
                continue
            conditions = _strip_pass_guard_conditions(simplified_conds)
            draw_resources = dict(current_resources)
            draw_textures = dict(current_texture_refs)
            draw_cutouts = list(active_cutouts)
            draw_colors = {
                ConditionExpr(k): dict(v)
                for k, v in pending_color_bindings.items()
            }
            key = (
                count,
                first,
                tuple(conditions),
                is_ttl_draw,
                ttl_alpha,
                ttl_alpha_expr,
                ttl_mask_channel,
                tuple(sorted(draw_resources.items())),
                tuple(sorted(draw_textures.items())),
                tuple(draw_cutouts),
            )
            if key in seen_draws:
                continue
            seen_draws.add(key)
            handoffs, previous_glow = _consume_draw_handoffs(
                pending_handoffs,
                previous_glow,
                draw_textures,
                draw_colors,
                condition_stack=condition_stack,
                active_glow_run=active_glow_run,
            )
            draw = DrawRange(
                component_id=cid,
                count=count,
                first=first,
                conditions=conditions,
                mesh_name=pending_mesh_name,
                commented_vertex_count=pending_vertex_count,
                ttl=is_ttl_draw,
                ttl_source=ttl_source,
                ttl_alpha=ttl_alpha,
                ttl_alpha_expr=ttl_alpha_expr,
                ttl_mask_channel=ttl_mask_channel,
                color_bindings=draw_colors,
                cutout_refs=draw_cutouts,
                resources=draw_resources,
                texture_refs=draw_textures,
                handoffs=handoffs,
            )
            selection = (
                material_sites.get((id(section), line_index))
                if material_sites
                else None
            )
            comp.draws.extend(selection.draws(draw) if selection else [draw])

        if not comp.draws and not comp.cpu_posed and not comp.texture_only_passthrough:
            # Component has an entry point that skips native drawing and emits
            # no custom draws (e.g. hidden cloth/mask replacement).
            comp.ib_skip_only = True

    return external_invocations


def _save_mesh_binding(
    code: str, current: Mapping[str, str], saves: dict[str, str],
    updates: Mapping[str, str] | None = None,
) -> bool:
    """A slot snapshot names its current buffer, not a file-backed resource."""
    save = _MESH_SAVE_RE.fullmatch(code)
    if not save:
        return False
    name, slot = save[1].casefold(), save[2].casefold()
    if updates and slot in updates:
        saves[name] = updates[slot]
    elif slot in current:
        saves[name] = current[slot]
    else:
        saves.pop(name, None)
    return True


def _extract_mesh_buffer_bindings(
    section: Any,
    section_map: Mapping[str, Any] | None,
    resolve_pool_copy: Callable[[str, int], str | None],
    cid: int,
    *,
    current: Mapping[str, str],
    saves: dict[str, str],
    visited: set[int] | None = None,
    depth: int = 0,
) -> dict[str, str]:
    """Collect unconditional ``ib/vb0/vb1/vb2/vb3`` bindings from a mesh-bind helper."""
    if section is None or depth > 6:
        return {}
    if visited is None:
        visited = set()
    sec_id = id(section)
    if sec_id in visited:
        return {}
    visited.add(sec_id)

    found: dict[str, str] = {}
    cond_depth = 0
    for raw in section.lines:
        code = raw.partition(';')[0].strip()
        if not code:
            continue
        low = code.lower()
        if low.startswith('if '):
            cond_depth += 1
            continue
        if low.startswith('endif'):
            cond_depth = max(0, cond_depth - 1)
            continue
        if low.startswith(('elif ', 'else if ')) or low == 'else':
            continue
        if cond_depth > 0:
            continue
        if _save_mesh_binding(code, current, saves, found):
            continue
        bind = re.match(
            rf'^(ib|vb0|vb1|vb2|vb3)\s*=\s*{_REF_KW}(?:(Resource[^\s,;]+)|(Pool\w+)\s*\[[^\]]*\])',
            code,
            re.IGNORECASE,
        )
        if bind:
            key = bind.group(1).lower()
            rname = bind.group(2)
            if rname is None:
                rname = resolve_pool_copy(bind.group(3), cid)
            if rname:
                found[key] = saves.get(rname.casefold(), rname)
            continue
        sub = re.fullmatch(r'run\s*=\s*(\S+)', code, re.IGNORECASE)
        if sub and section_map is not None:
            sub_sec = resolve_section_name(section_map, sub.group(1))
            if sub_sec is not None:
                found.update(
                    _extract_mesh_buffer_bindings(
                        sub_sec,
                        section_map,
                        resolve_pool_copy,
                        cid,
                        current={**current, **found} if found else current,
                        saves=saves,
                        visited=visited,
                        depth=depth + 1,
                    )
                )
    visited.remove(sec_id)
    return found


_ANY_DRAW_RE = re.compile(r'\bdrawindexed(?:instanced)?\s*=', re.IGNORECASE)


def _section_has_draws(
    section: Any,
    section_map: Mapping[str, Any] | None,
    draw_re: re.Pattern[str],
    ttl_run_re: re.Pattern[str],
    *,
    visited: set[int] | None = None,
    depth: int = 0,
) -> bool:
    """Return True when ``section`` (or a nested ``run =`` helper) emits a draw."""
    if section is None or depth > 6:
        return False
    if visited is None:
        visited = set()
    sec_id = id(section)
    if sec_id in visited:
        return False
    visited.add(sec_id)
    for raw in getattr(section, 'lines', ()):
        stripped = raw.strip()
        if not stripped:
            continue
        if stripped.startswith(';') and 'EFMI TTL:' in stripped:
            return True
        code = stripped.partition(';')[0].strip()
        if not code:
            continue
        if ttl_run_re.match(code) or _ANY_DRAW_RE.search(code) or draw_re.search(code):
            return True
        sub = re.fullmatch(r'run\s*=\s*(\S+)', code, re.IGNORECASE)
        if sub and section_map is not None:
            sub_sec = resolve_section_name(section_map, sub.group(1))
            if sub_sec is not None and _section_has_draws(
                sub_sec,
                section_map,
                draw_re,
                ttl_run_re,
                visited=visited,
                depth=depth + 1,
            ):
                return True
    return False


def replay_external_draws(
    external_invocations,
    section_map,
    draw_re,
    ttl_run_re,
    ttl_value_re,
    mesh_comment_re,
    texture_bind_re,
    ps_tex_bind_re,
    resources,
    components,
    infer_texture_kind,
    resolve_ttl_alpha,
    material_sites=None,
    *,
    defaults=None,
    key_swaps=None,
    dynamic_variables=None,
    protected_variables=None,
    trace_texture_helper=None,
) -> None:
    """Replay external ``run = CommandList* / CustomShader*`` draw helpers."""
    external_draw_seen: set[tuple] = set()
    defaults_map = dict(defaults or {})
    dynamic_set = set(dynamic_variables or ())
    dynamic_cf = {str(v).casefold() for v in dynamic_set}
    replay_switch_cf: set[str] = set()
    for _sw_name in (key_swaps or {}):
        replay_switch_cf.add(str(_sw_name).casefold())
        replay_switch_cf.add(
            ('$' + str(_sw_name).lstrip('$')).casefold()
        )
        if '\\' in str(_sw_name):
            replay_switch_cf.add(
                ('$' + str(_sw_name).rsplit('\\', 1)[-1].lstrip('$')).casefold()
            )
    for _pv in (protected_variables or ()):
        _s = str(_pv)
        replay_switch_cf.add(_s.casefold())
        replay_switch_cf.add(('$' + _s.lstrip('$')).casefold())
        if '\\' in _s:
            replay_switch_cf.add(
                ('$' + _s.rsplit('\\', 1)[-1].lstrip('$')).casefold()
            )
    for _dv in dynamic_set:
        _s = str(_dv)
        replay_switch_cf.add(_s.casefold())
        replay_switch_cf.add(('$' + _s.lstrip('$')).casefold())
        if '\\' in _s:
            replay_switch_cf.add(
                ('$' + _s.rsplit('\\', 1)[-1].lstrip('$')).casefold()
            )
    deduped_sections = list({id(s): s for s in section_map.values()}.values())
    resolve_pool_copy = make_pool_copy_resolver(deduped_sections, components)
    _handoff_mod_root = getattr(
        getattr(infer_texture_kind, '__self__', None), 'root', None
    )

    def append_external_draws(
        section_name: str,
        prefix_conditions: list[str],
        caller_component: int,
        inherited_resources: dict[str, str],
        inherited_textures: dict[str, str],
        depth: int = 0,
        inherited_variables: dict[str, int] | None = None,
        inherited_runtime_slots: dict[str, str] | None = None,
        inherited_cutouts: list[tuple[tuple[str, ...], str]] | None = None,
        inherited_colors: dict[str, dict[str, str]] | None = None,
        inherited_ttl: tuple[
            int | None, int | None, float | None, str | None, int | None
        ] = (None, None, None, None, None),
        inherited_mask: tuple[str, float | None] | None = None,
        inherited_parameters: Iterable[str] | None = None,
        inherited_saves: dict[str, str] | None = None,
    ) -> None:
        if depth >= 8:
            return
        target = resolve_section_name(section_map, section_name)
        if target is None or re.fullmatch(
            r'CommandList_Draw_Component\d+', target.name
        ):
            return
        has_draw = any(
            draw_re.search(raw.strip())
            or 'drawindexed' in raw.lower()
            or re.match(r'\s*run\s*=', raw, re.IGNORECASE)
            or ttl_run_re.match(raw.strip())
            for raw in target.lines
        )
        if not has_draw:
            return

        is_additive_overlay_shader = target.name.lower().startswith(
            'customshader'
        ) and any(
            re.match(
                r'^\s*blend(?:\[\d+\])?\s*=\s*add\s+\S+\s+one\b', r, re.I
            )
            for r in target.lines
        )

        target_component = caller_component
        target_comp = components.setdefault(
            target_component, ComponentDef(target_component)
        )
        target_resources = dict(inherited_resources)
        mesh_saves = inherited_saves or {}
        target_texture_refs = dict(inherited_textures)
        runtime_slots = dict(inherited_runtime_slots or {})
        slot_branches = []
        for key, value in target_resources.items():
            target_comp.resources.setdefault(key, value)

        pending_name = target.name
        pending_vertex_count: int | None = None
        local_branches = BranchTracker()
        (
            pending_ttl_first,
            pending_ttl_count,
            pending_ttl_alpha,
            pending_ttl_alpha_expr,
            pending_ttl_mask_channel,
        ) = inherited_ttl
        local_variables: dict[str, int] = dict(inherited_variables or {})
        local_variable_branches = VariableStateTracker(
            local_variables, local_branches, defaults_map,
            assigned_on_path=inherited_parameters,
        )
        local_format_predicates: dict[str, str] = {}
        local_pass_eval = PassPartialEvaluator(
            pass_ctx=MAIN_COLOR_PASS,
            defaults=defaults_map,
            symbolic_vars=replay_switch_cf,
            dynamic_vars=dynamic_cf,
            initial_vars=local_variables,
            proven_vars=inherited_parameters,
        )
        ps_any_re = re.compile(
            rf'^(ps-t(?:\d+|\[[^\]]+\]))\s*=\s*{_REF_KW}(Resource[^\s;]+)',
            re.IGNORECASE,
        )
        # Hand-offs to effect libraries seen since the previous draw of this
        # helper, newest per kind last: ``(file, section, line, kind, resource)``.
        pending_handoffs: list[tuple[str, str, int, str, str]] = []

        def _record_handoff(
            kind: str, resource: str, extra_conditions: list[str] | tuple[str, ...]
        ) -> None:
            conditions = list(prefix_conditions) + list(extra_conditions)
            if is_non_lod0_branch(conditions) or any(
                _is_shadow_only_guard(c) for c in conditions
            ):
                return
            kept = [item for item in pending_handoffs if item[3] != kind]
            kept.append((
                _handoff_source(target, _handoff_mod_root), target.name,
                _handoff_line(target, line_index), kind, resource,
            ))
            pending_handoffs[:] = kept

        restores = slot_restore_lines(target.lines)
        for line_index, raw in enumerate(target.lines):
            stripped = raw.strip()
            if not stripped:
                continue
            statement = stripped.partition(';')[0].strip().lower()
            if statement.startswith('if '):
                slot_branches.append((dict(runtime_slots), [], False))
            elif slot_branches and (
                statement == 'else'
                or statement.startswith(('elif ', 'else if '))
            ):
                before, exits, _ = slot_branches[-1]
                exits.append(runtime_slots)
                runtime_slots = dict(before)
                slot_branches[-1] = before, exits, statement == 'else'
            elif slot_branches and statement == 'endif':
                before, exits, has_else = slot_branches.pop()
                if not has_else:
                    exits.append(before)
                runtime_slots = {
                    k: v
                    for k, v in runtime_slots.items()
                    if all(path.get(k) == v for path in exits)
                }

            slot_write = re.match(r'^(ps-t\d+)\s*=', statement)
            if slot_write:
                slot = slot_write[1]
                runtime_slots.pop(slot, None)
                assignment = ps_any_re.match(stripped.partition(';')[0].strip())
                if assignment and int(slot[4:]) < 60:
                    resource = resources.get(assignment.group(2))
                    if (
                        resource
                        and not resource.filename
                        and (resource.type or '').casefold() == 'texture2d'
                    ):
                        runtime_slots[slot] = assignment.group(2)

            mm = mesh_comment_re.search(stripped)
            if mm:
                pending_name = mm.group(1)
                pending_vertex_count = int(mm.group(2))
                continue

            is_ttl_comment = stripped.startswith(';') and 'EFMI TTL:' in stripped
            if stripped.startswith(';') and not is_ttl_comment:
                continue
            code = stripped.partition(';')[0].strip() if not is_ttl_comment else stripped
            if not code:
                continue
            low_code = code.lower()

            var_assign = _VAR_ASSIGN_RE.match(code)
            if var_assign:
                local_variable_branches.assign(
                    var_assign.group(1), int(var_assign.group(2))
                )
                local_format_predicates.pop(('$' + var_assign.group(1)).casefold(), None)
            else:
                fmt_pred = _extract_format_predicate_assign(code)
                if fmt_pred is not None:
                    local_variable_branches.forget(fmt_pred[0])
                    local_format_predicates[fmt_pred[0].casefold()] = fmt_pred[1]
                else:
                    any_assign = _ANY_VAR_ASSIGN_RE.match(code)
                    if any_assign:
                        local_variable_branches.forget(any_assign.group(1))
                        local_format_predicates.pop(any_assign.group(1).casefold(), None)

            if low_code.startswith('if '):
                cond_expr = _expand_format_predicates(code[3:].strip(), local_format_predicates)
                local_variable_branches.push_if()
                local_branches.push_if(cond_expr)
                local_pass_eval.push_if(cond_expr)
                continue
            if low_code.startswith('elif '):
                cond_expr = _expand_format_predicates(code[5:].strip(), local_format_predicates)
                local_variable_branches.switch_arm()
                local_branches.next_elif(cond_expr)
                local_pass_eval.next_elif(cond_expr)
                continue
            if low_code.startswith('else if '):
                cond_expr = _expand_format_predicates(code[8:].strip(), local_format_predicates)
                local_variable_branches.switch_arm()
                local_branches.next_elif(cond_expr)
                local_pass_eval.next_elif(cond_expr)
                continue
            if low_code == 'else':
                local_variable_branches.switch_arm()
                local_branches.next_else()
                local_pass_eval.next_else()
                continue
            if low_code.startswith('endif'):
                local_variable_branches.pop_endif()
                local_branches.pop_endif()
                local_pass_eval.pop_endif()
                continue

            if not local_pass_eval.is_active:
                continue
            local_pass_eval.assign_line(code)

            local_conditions = local_branches.conditions

            if _save_mesh_binding(code, target_resources, mesh_saves):
                continue
            bind = re.match(
                rf'^(ib|vb0|vb1|vb2|vb3)\s*=\s*{_REF_KW}(?:(Resource[^\s,;]+)|(Pool\w+)\s*\[[^\]]*\])',
                code,
                re.IGNORECASE,
            )
            if bind:
                key = bind.group(1).lower()
                resource_name = bind.group(2)
                if resource_name is None:
                    resource_name = resolve_pool_copy(
                        bind.group(3), target_component
                    )
                else:
                    resource_name = mesh_saves.get(resource_name.casefold(), resource_name)
            if bind and resource_name:
                if not is_non_lod0_branch(prefix_conditions + local_conditions):
                    target_comp.resources.setdefault(key, resource_name)
                    target_resources[key] = resource_name
                continue

            tex = texture_bind_re.search(code)
            if tex:
                kind = handoff_kind(tex.group(1))
                _record_handoff(kind, tex.group(2), local_conditions)
                if (
                    kind not in _HANDOFF_ONLY_KINDS
                    and not _is_backup_or_null_resource(tex.group(2))
                ):
                    target_texture_refs[kind] = tex.group(2)
                continue

            ps_tex = ps_any_re.match(code)
            if ps_tex:
                slot_tok = ps_tex.group(1).lower()
                res_name = ps_tex.group(2)
                if slot_tok in RABBITFX_OWNED_SLOTS:
                    if line_index in restores:
                        continue
                    # A slot RabbitFX owns keeps the library's meaning (see
                    # ``collect_component_draws``); record it, do not guess.
                    _record_handoff(
                        _RABBITFX_SLOT_KINDS[slot_tok],
                        res_name if res_name.casefold() != 'null' else 'null',
                        local_conditions,
                    )
                    continue
                is_high_slot = (
                    slot_tok.startswith('ps-t')
                    and slot_tok[4:].isdigit()
                    and int(slot_tok[4:]) >= 60
                )
                if not is_high_slot or is_additive_overlay_shader or 'emissive' in res_name.lower():
                    kind = _infer_ps_slot_kind(
                        slot_tok,
                        res_name,
                        local_conditions,
                        infer_texture_kind,
                    )
                    if is_additive_overlay_shader and kind in (
                        None,
                        'Diffuse',
                        'Emissive',
                    ):
                        kind = 'Emissive'
                    if (
                        kind
                        and res_name in resources
                        and resources[res_name].normalized_filename
                        and not _is_secondary_filter_slot(
                            slot_tok, target_texture_refs, kind
                        )
                    ):
                        target_texture_refs[kind] = res_name
                continue

            nested_run = re.fullmatch(r'run\s*=\s*(\S+)', code, re.IGNORECASE)
            if nested_run and not ttl_run_re.match(code):
                nested_name = nested_run.group(1)
                nested_sec = resolve_section_name(section_map, nested_name)
                if (
                    nested_sec is not None
                    and not any(
                        _is_shadow_only_guard(c)
                        for c in prefix_conditions + local_conditions
                    )
                ):
                    entry_saves = mesh_saves.copy() if mesh_saves else None
                    nested_mesh_res = _extract_mesh_buffer_bindings(
                        nested_sec,
                        section_map,
                        resolve_pool_copy,
                        target_component,
                        current=target_resources,
                        saves=mesh_saves,
                    )
                    entry_resources = target_resources
                    if nested_mesh_res and not is_non_lod0_branch(
                        prefix_conditions + local_conditions
                    ):
                        target_resources = dict(target_resources)
                        for _mk, _mr in nested_mesh_res.items():
                            target_comp.resources.setdefault(_mk, _mr)
                            target_resources[_mk] = _mr
                    if trace_texture_helper is not None and not _section_has_draws(
                        nested_sec, section_map, draw_re, ttl_run_re
                    ):
                        helper_tex: dict[str, str] = {}
                        helper_colors: dict[str, dict[str, str]] = {}
                        trace_texture_helper(
                            nested_name,
                            helper_tex,
                            helper_colors,
                            var_env=dict(local_variables),
                        )
                        for hk, hv in helper_tex.items():
                            if (
                                hk not in _HANDOFF_ONLY_KINDS
                                and not _is_backup_or_null_resource(hv)
                            ):
                                target_texture_refs[hk] = hv
                        continue
                    append_external_draws(
                        nested_name,
                        prefix_conditions + local_conditions,
                        target_component,
                        entry_resources,
                        target_texture_refs,
                        depth + 1,
                        local_variables,
                        runtime_slots,
                        inherited_cutouts,
                        inherited_colors,
                        (
                            pending_ttl_first,
                            pending_ttl_count,
                            pending_ttl_alpha,
                            pending_ttl_alpha_expr,
                            pending_ttl_mask_channel,
                        ),
                        inherited_mask,
                        set(local_variable_branches.assigned_on_path),
                        entry_saves,
                    )
                continue

            ttl_value = ttl_value_re.match(code)
            if ttl_value:
                if ttl_value.group(1).lower() == 'first':
                    pending_ttl_first = int(ttl_value.group(2))
                else:
                    pending_ttl_count = int(ttl_value.group(2))
                continue

            if low_code.startswith(r'$\efmittl\alpha') and '=' in code:
                rhs_alpha = code.split('=', 1)[1]
                pending_ttl_alpha = resolve_ttl_alpha(rhs_alpha)
                pending_ttl_alpha_expr = _extract_ttl_alpha_expr(rhs_alpha)
                continue
            if low_code.startswith(r'$\efmittl\mask_channel') and '=' in code:
                try:
                    pending_ttl_mask_channel = int(code.split('=', 1)[1].strip())
                except ValueError:
                    pass
                continue

            is_ttl_draw = is_ttl_comment
            # The commented ``;EFMI TTL:`` form names no library call: its
            # origin is undetermined until a ``CommandList\EFMITTL\Draw`` line
            # is seen.
            ttl_source = 'unknown'
            if ttl_run_re.match(code):
                if pending_ttl_first is None or pending_ttl_count is None:
                    continue
                ttl_source = 'library'
                count, first = pending_ttl_count, pending_ttl_first
                ttl_alpha = pending_ttl_alpha
                ttl_alpha_expr = pending_ttl_alpha_expr
                ttl_mask_channel = pending_ttl_mask_channel
                pending_ttl_count = None
                pending_ttl_first = None
                pending_ttl_alpha = None
                pending_ttl_alpha_expr = None
                pending_ttl_mask_channel = None
                is_ttl_draw = True
            else:
                dm = draw_re.search(
                    _substitute_draw_vars(
                        code, local_variables, getattr(target, 'namespace', None)
                    )
                )
                if not dm:
                    continue
                count = int(dm.group(1) or dm.group(3))
                first = int(dm.group(2) or dm.group(4))
                ttl_alpha = None
                ttl_alpha_expr = None
                ttl_mask_channel = None

            conditions = prefix_conditions + local_conditions
            conditions, _dead_branch = _resolve_tracked_conditions(
                conditions, local_variables, defaults_map, replay_switch_cf,
                dynamic_cf, local_variable_branches.assigned_on_path,
            )
            if _dead_branch:
                continue
            simplified_ext: list[str] = []
            for c in conditions:
                verdict, residual = local_pass_eval.simplify_condition(c)
                if verdict is False:
                    _dead_branch = True
                    break
                if verdict is True:
                    continue
                if residual:
                    simplified_ext.append(residual)
            if _dead_branch:
                continue
            conditions = _strip_pass_guard_conditions(simplified_ext)
            if count <= 3:
                target_comp.degenerate_draw_count += 1
                continue

            if is_additive_overlay_shader:
                # Fold additive CustomShader overlays onto the matching base
                # draw (if they supply an Emissive texture) or drop them when
                # procedural (e.g. `blend = ADD SRC_ALPHA ONE` + custom HLSL PS)
                # instead of duplicating opaque actor/weapon geometry!
                matched_base = [
                    d
                    for d in target_comp.draws
                    if d.first == first
                    and d.count == count
                    and d.resources.get('ib') == target_resources.get('ib')
                ]
                if matched_base:
                    emissive_res = target_texture_refs.get('Emissive')
                    if emissive_res and emissive_res != inherited_textures.get(
                        'Emissive'
                    ):
                        local_var_cf = {
                            f'${k.casefold()}' for k in local_variables
                        }
                        eval_env = {
                            **defaults_map,
                            **{f'${k}': v for k, v in local_variables.items()},
                        }
                        effective_dyn = {
                            d
                            for d in dynamic_set
                            if d.casefold() not in local_var_cf
                        }
                        is_default_overlay = default_condition_visible(
                            conditions, eval_env, effective_dyn
                        )
                        if is_default_overlay:
                            for base_d in matched_base:
                                base_d.texture_refs.setdefault(
                                    'Emissive', emissive_res
                                )
                    continue

            draw_resources = dict(target_resources)
            draw_textures = dict(target_texture_refs)
            if inherited_mask and not is_ttl_draw:
                # Mixed-transparency helper bound ``ps-t112 = <mask>`` before
                # submitting this draw (e.g. ``CommandList\ZhuangFangyiMixed\
                # Bind/Draw/Restore``): at runtime the pixel shader writes
                # ``alpha = mask.x * $grey_opacity_scale`` and discards only
                # mask==0 texels, which maps onto the TTL alpha-bake path.
                draw_textures.setdefault('Mask', inherited_mask[0])
                is_ttl_draw = True
                ttl_alpha = inherited_mask[1]
                ttl_mask_channel = 0
                ttl_source = 'borrowed'
            draw_cutouts = list(inherited_cutouts or ())
            draw_colors = {
                ConditionExpr(k): dict(v)
                for k, v in (inherited_colors or {}).items()
            }
            key = (
                target_component,
                count,
                first,
                tuple(conditions),
                is_ttl_draw,
                ttl_alpha,
                ttl_alpha_expr,
                ttl_mask_channel,
                tuple(sorted(draw_resources.items())),
                tuple(sorted(draw_textures.items())),
                tuple(sorted(runtime_slots.items())),
                tuple(draw_cutouts),
                # The drawing section: shader branches over one range
                # (``CustomShaderPrivateC2`` / ``...Transparent`` / the plain
                # fallback) are distinct draws; same-range merging belongs to
                # ``drop_shader_variant_draws``, which reports what it merges.
                pending_name,
            )
            if key in external_draw_seen:
                continue
            external_draw_seen.add(key)
            handoffs = tuple(pending_handoffs)
            pending_handoffs.clear()
            draw = DrawRange(
                component_id=target_component,
                count=count,
                first=first,
                conditions=conditions,
                mesh_name=pending_name,
                commented_vertex_count=pending_vertex_count,
                ttl=is_ttl_draw,
                ttl_alpha=ttl_alpha,
                ttl_alpha_expr=ttl_alpha_expr,
                ttl_mask_channel=ttl_mask_channel,
                ttl_source=ttl_source,
                color_bindings=draw_colors,
                cutout_refs=draw_cutouts,
                resources=draw_resources,
                texture_refs=draw_textures,
                runtime_texture_slots=dict(runtime_slots),
                handoffs=handoffs,
            )
            selection = (
                material_sites.get((id(target), line_index))
                if material_sites
                else None
            )
            target_comp.draws.extend(selection.draws(draw) if selection else [draw])

        if target_comp.draws:
            target_comp.ib_skip_only = False

    for item in external_invocations:
        (
            section_name,
            cid,
            conditions,
            inherited_resources,
            inherited_textures,
            *rest,
        ) = item
        inherited_cutouts = rest[0] if len(rest) > 0 else []
        inherited_vars = rest[1] if len(rest) > 1 else None
        inherited_colors = rest[2] if len(rest) > 2 else None
        inherited_ttl = (
            tuple(rest[3:8])
            if len(rest) >= 8
            else (None, None, None, None, None)
        )
        inherited_mask = rest[8] if len(rest) > 8 else None
        inherited_params = rest[9] if len(rest) > 9 else None
        append_external_draws(
            section_name,
            conditions,
            cid,
            inherited_resources,
            inherited_textures,
            0,
            inherited_vars,
            None,
            inherited_cutouts,
            inherited_colors,
            inherited_ttl,
            inherited_mask,
            inherited_params,
            rest[10] if len(rest) > 10 else None,
        )


def harvest_variable_dispatch_textures(
    sections: list[IniSection],
    resources: dict,
    defaults: dict[str, int | float],
    infer_texture_kind,
) -> tuple[dict, dict]:
    """Harvest variable-dispatched ``[TextureOverride_Texture*]`` sections."""
    var_dispatch_textures: dict[tuple[str, int], dict[str, str]] = {}
    var_dispatch_all: dict[str, dict[str, str]] = {}
    _this_re_early = re.compile(
        rf'^this\s*=\s*{_REF_KW}(Resource[^\s;]+)', re.IGNORECASE
    )
    for sec in sections:
        if not sec.name.lower().startswith('textureoverride_texture'):
            continue
        branches = BranchTracker()
        for raw in sec.lines:
            st = raw.partition(';')[0].strip()
            if not st:
                continue
            low = st.lower()
            if low.startswith('if '):
                branches.push_if(st[3:].strip())
                continue
            if low.startswith('elif '):
                branches.next_elif(st[5:].strip())
                continue
            if low.startswith('else if '):
                branches.next_elif(st[8:].strip())
                continue
            if low == 'else':
                branches.next_else()
                continue
            if low.startswith('endif'):
                branches.pop_endif()
                continue
            tm = _this_re_early.match(st)
            if not tm:
                continue
            res_name = tm.group(1)
            res_obj = resources.get(res_name)
            if not res_obj or not res_obj.normalized_filename:
                continue
            kind = infer_texture_kind(res_name)
            if kind not in ('Diffuse', 'NormalMap', 'LightMap', 'HighLightMap', 'Emissive'):
                continue
            dispatch_targets: list[tuple[str, int]] = []
            dispatch_bare_vars: list[str] = []
            other_conds: list[str] = []
            for cond in branches.conditions:
                eq_matches = re.findall(
                    r'(\$\w*draw\w*)\s*==\s*(\d+)', cond, re.IGNORECASE
                )
                if eq_matches:
                    for vname, vval in eq_matches:
                        dispatch_targets.append((vname, int(vval)))
                    continue
                bare_m = re.findall(r'(\$\w*draw\w*)\b', cond, re.IGNORECASE)
                if bare_m and '==' not in cond and '!=' not in cond:
                    for vname in bare_m:
                        dispatch_bare_vars.append(vname)
                    continue
                other_conds.append(cond)
            if not dispatch_targets and not dispatch_bare_vars:
                continue
            nested_ok = True
            for oc in other_conds:
                val = eval_condition_default(oc, defaults)
                if val is False:
                    nested_ok = False
                    break
            if not nested_ok:
                continue
            if dispatch_targets:
                for key_disp in dispatch_targets:
                    var_dispatch_textures.setdefault(key_disp, {}).setdefault(
                        kind, res_name
                    )
            elif dispatch_bare_vars:
                for vname in dispatch_bare_vars:
                    var_dispatch_all.setdefault(vname, {}).setdefault(
                        kind, res_name
                    )
    return var_dispatch_textures, var_dispatch_all


_SHADER_EQ_TOKEN_RE = re.compile(
    r'\b(?:ps|vs)(?:\s*==\s*\S+|->cb_size\(\d+\)\s*==\s*\d+)',
    re.IGNORECASE,
)


def _classify_shader_term(term: str) -> tuple[bool, str] | None:
    """Return ``(is_positive, normalized_predicate)`` for a shader guard, or ``None``."""
    s = str(term or '').strip()
    if not s:
        return None
    if s.startswith('!'):
        inner = _strip_parens(s[1:])
        if _SHADER_EQ_TOKEN_RE.search(inner):
            return False, inner
        return None
    inner = _strip_parens(s)
    if _SHADER_EQ_TOKEN_RE.search(inner):
        return True, inner
    return None


def _shader_terms(
    conditions: list[str],
) -> tuple[dict[str, str], dict[str, str], tuple[str, ...]]:
    """Split draw conditions into positive shader map, negated shader map, and the rest."""
    pos_shader: dict[str, str] = {}
    neg_shader: dict[str, str] = {}
    rest: list[str] = []
    for condition in conditions or ():
        condition_text = str(condition).strip()
        split_parts = _split_top_and(condition_text)
        if len(split_parts) > 1 and all(
            _classify_shader_term(part) is not None for part in split_parts
        ):
            terms_to_classify = split_parts
        else:
            terms_to_classify = [condition_text]
        for text in terms_to_classify:
            classified = _classify_shader_term(text)
            if classified is None:
                rest.append(text)
            elif classified[0]:
                pos_shader.setdefault(classified[1], text)
            else:
                neg_shader.setdefault(classified[1], text)
    return pos_shader, neg_shader, tuple(sorted(rest))


def _remove_condition_term(condition: str, term: str) -> str:
    """Remove one atomic term from a possibly compounded ``&&`` condition."""
    wanted = str(term).strip()
    if not wanted:
        return str(condition).strip()
    parts = _split_top_and(str(condition).strip())
    if len(parts) <= 1:
        return '' if str(condition).strip() == wanted else str(condition).strip()
    kept = [part for part in parts if part.strip() != wanted]
    return ' && '.join(kept)


_RUNTIME_IMPLEMENTATION_LEAF_VARS = frozenset({
    'merged_skeleton_instance_id',
    'draw_call_instance_id',
    'instance_config_vs_cb_slot',
    'double_sided',
})


def _is_runtime_implementation_atom(atom: str) -> bool:
    """Whether one condition atom only selects a renderer implementation path."""
    text = _strip_parens(str(atom or '').strip())
    if text.startswith('!'):
        text = _strip_parens(text[1:].strip())
    if not text:
        return False
    if _classify_shader_term(text) is not None:
        return True
    low = text.casefold()
    if 'vs-cb' in low or 'ps-cb' in low:
        return True
    variables = re.findall(r'\$[\\\w]+', text)
    if not variables:
        return False
    for var in variables:
        leaf = var.rsplit('\\', 1)[-1].lstrip('$').casefold()
        if leaf in _RUNTIME_IMPLEMENTATION_LEAF_VARS:
            continue
        if leaf.startswith(('alpha_ready_', 'alpha_pending_')):
            continue
        return False
    return True


def _strip_runtime_implementation_conditions(conditions: list[str]) -> tuple[str, ...]:
    """Remove renderer implementation guards while preserving user-facing state."""
    stripped: list[str] = []
    for condition in conditions or ():
        parts = _split_top_and(str(condition).strip())
        if len(parts) > 1:
            kept = [
                part.strip()
                for part in parts
                if part.strip() and not _is_runtime_implementation_atom(part)
            ]
            if kept:
                text = ' && '.join(kept)
            elif any(_is_runtime_implementation_atom(part) for part in parts):
                continue
            else:
                text = str(condition).strip()
        elif _is_runtime_implementation_atom(str(condition)):
            continue
        else:
            text = str(condition).strip()
        if text and text not in stripped:
            stripped.append(text)
    return tuple(stripped)


def drop_shader_variant_draws(
    components: dict,
    *,
    collapsed: list[dict[str, Any]] | None = None,
    dropped_rows: list[dict[str, Any]] | None = None,
) -> int:
    """Drop custom-shader draws when their plain fallback draws the same range.

    ``collapsed`` collects one row per draw the last pass merges away: its
    component and index range, the draw kept in its place, and the conditions
    the two share.  ``dropped_rows`` collects one row per draw any pass
    *drops* outright: its component, index range, mesh name and conditions
    before the drop.  Nothing is collected for a list that is omitted.
    """
    dropped = 0

    def _note_dropped(component: Any, ids: set[int], rows: list[dict[str, Any]] | None) -> None:
        if rows is None:
            return
        for draw in component.draws:
            if id(draw) in ids:
                rows.append({
                    'component': component.component_id,
                    'first': int(draw.first),
                    'count': int(draw.count),
                    'dropped': str(getattr(draw, 'mesh_name', '') or ''),
                    'conditions': [str(c) for c in (draw.conditions or ())],
                })

    def _is_negated_pass_chain(cond: str, pass_vars: set[str]) -> bool:
        parts = [part.strip() for part in str(cond).split('&&')]
        if not parts:
            return False
        matched_vars = set()
        for part in parts:
            m = re.fullmatch(r'!\((\$v\d+)\s*==\s*\d+\)', part, re.IGNORECASE)
            if not m:
                return False
            matched_vars.add(m.group(1))
        return bool(matched_vars) and matched_vars.issubset(pass_vars)

    pass_index_re = re.compile(r'^(\$v\d+)\s*==\s*\d+$', re.IGNORECASE)
    object_guard_re = re.compile(
        r'^\$v\d+\s*&&\s*\(?x\d+\s*==\s*\d+', re.IGNORECASE
    )
    for component in components.values():
        # EFMI object-system shaders may fan one visual draw out into P1..Pn
        # implementation passes, with a plain fallback in the final else arm.
        # Those passes are alternate render implementations of the same
        # geometry, not independent visual states.  Keep the fallback and
        # collapse the pass selector before the generic shader-variant pass.
        pre_groups: dict[tuple[int, int, bool, str], list] = {}
        for draw in component.draws:
            ib_name = str((getattr(draw, 'resources', None) or {}).get('ib', ''))
            pre_groups.setdefault(
                (int(draw.first), int(draw.count), bool(draw.ttl), ib_name), []
            ).append(draw)
        pre_drop_ids: set[int] = set()
        for draws in pre_groups.values():
            pass_draws = []
            pass_vars: set[str] = set()
            for draw in draws:
                if not re.fullmatch(
                    r'CustomShaderP\d+', str(getattr(draw, 'mesh_name', '')), re.IGNORECASE
                ):
                    continue
                vars_for_draw = {
                    m.group(1)
                    for cond in (draw.conditions or ())
                    if (m := pass_index_re.fullmatch(str(cond).strip()))
                }
                if vars_for_draw:
                    pass_draws.append(draw)
                    pass_vars.update(vars_for_draw)
            fallbacks = [draw for draw in draws if id(draw) not in {
                id(pass_draw) for pass_draw in pass_draws
            }]
            if not pass_draws or not fallbacks:
                continue
            pre_drop_ids.update(id(draw) for draw in pass_draws)
            for fallback in fallbacks:
                fallback.conditions = [
                    cond
                    for cond in (fallback.conditions or ())
                    if not _is_negated_pass_chain(cond, pass_vars)
                ]
            for positive in list(fallbacks):
                if id(positive) in pre_drop_ids:
                    continue
                for guard in list(positive.conditions or ()):
                    guard_text = str(guard).strip()
                    if not object_guard_re.match(guard_text):
                        continue
                    negated_guard = '!(' + guard_text + ')'
                    positive_rest = [
                        str(c).strip()
                        for c in (positive.conditions or ())
                        if str(c).strip() != guard_text
                    ]
                    for fallback in fallbacks:
                        if fallback is positive or id(fallback) in pre_drop_ids:
                            continue
                        fallback_conditions = [
                            str(c).strip() for c in (fallback.conditions or ())
                        ]
                        if negated_guard not in fallback_conditions:
                            continue
                        fallback_rest = [
                            c for c in fallback_conditions if c != negated_guard
                        ]
                        if (
                            fallback_rest == positive_rest
                            and dict(fallback.texture_refs) == dict(positive.texture_refs)
                        ):
                            pre_drop_ids.add(id(positive))
                            fallback.conditions = [
                                cond
                                for cond in (fallback.conditions or ())
                                if str(cond).strip() != negated_guard
                            ]
                            break
                    if id(positive) in pre_drop_ids:
                        break
        _note_dropped(component, pre_drop_ids, dropped_rows)
        if pre_drop_ids:
            component.draws = [
                draw for draw in component.draws if id(draw) not in pre_drop_ids
            ]
            dropped += len(pre_drop_ids)

        groups: dict[tuple[int, int, bool, str], list] = {}
        for draw in component.draws:
            ib_name = str((getattr(draw, 'resources', None) or {}).get('ib', ''))
            groups.setdefault(
                (int(draw.first), int(draw.count), bool(draw.ttl), ib_name), []
            ).append(draw)
        drop_ids: set[int] = set()
        drop_target_by_id: dict[int, int] = {}
        strip_terms_by_id: dict[int, set[str]] = {}
        draw_by_id: dict[int, Any] = {}
        for draws in groups.values():
            if len(draws) < 2:
                continue
            variants = []
            for draw in draws:
                draw_by_id[id(draw)] = draw
                pos_s, neg_s, rest = _shader_terms(draw.conditions)
                variants.append((draw, pos_s, neg_s, rest))
            for draw, pos_s, _neg_s, rest in variants:
                if not pos_s:
                    continue
                rest_set = set(rest)
                for other, _other_pos, other_neg, other_rest in variants:
                    if other is draw or id(other) in drop_ids:
                        continue
                    shared_preds = [
                        pred for pred in pos_s if pred in other_neg
                    ]
                    if not shared_preds:
                        continue
                    exact_match = other_rest == rest
                    subset_match = (
                        set(other_rest).issubset(rest_set)
                        and dict(other.texture_refs) == dict(draw.texture_refs)
                    )
                    if exact_match or subset_match:
                        drop_ids.add(id(draw))
                        drop_target_by_id[id(draw)] = id(other)
                        for pred in shared_preds:
                            strip_terms_by_id.setdefault(
                                id(other), set()
                            ).add(other_neg[pred])
                        break
        redirected_strip_terms: dict[int, set[str]] = {}
        for other_id, raw_terms in strip_terms_by_id.items():
            survivor_id = other_id
            seen_targets: set[int] = set()
            while survivor_id in drop_ids and survivor_id in drop_target_by_id:
                if survivor_id in seen_targets:
                    break
                seen_targets.add(survivor_id)
                survivor_id = drop_target_by_id[survivor_id]
            if survivor_id in drop_ids:
                continue
            redirected_strip_terms.setdefault(survivor_id, set()).update(raw_terms)

        for other_id, raw_terms in redirected_strip_terms.items():
            if other_id in drop_ids:
                continue
            other_draw = draw_by_id[other_id]
            rewritten_conditions = []
            for condition in other_draw.conditions:
                rewritten = str(condition)
                for term in raw_terms:
                    rewritten = _remove_condition_term(rewritten, term)
                if rewritten.strip():
                    rewritten_conditions.append(rewritten)
            other_draw.conditions = rewritten_conditions
        _note_dropped(component, drop_ids, dropped_rows)
        if drop_ids:
            component.draws = [
                draw for draw in component.draws if id(draw) not in drop_ids
            ]
            dropped += len(drop_ids)

        implementation_groups: dict[tuple, list] = {}
        for draw in component.draws:
            resources_key = tuple(
                sorted((getattr(draw, 'resources', None) or {}).items())
            )
            textures_key = tuple(
                sorted((getattr(draw, 'texture_refs', None) or {}).items())
            )
            # ``ttl_source`` is part of the key: a library TTL draw and a mask
            # the parser lent the TTL path to are one range drawn twice, but
            # they are two different things that happen to bake alike.
            implementation_groups.setdefault(
                (
                    int(draw.first),
                    int(draw.count),
                    bool(draw.ttl),
                    str(getattr(draw, 'ttl_source', '') or ''),
                    resources_key,
                    textures_key,
                ),
                [],
            ).append(draw)
        runtime_drop_ids: set[int] = set()
        for impl_draws in implementation_groups.values():
            if len(impl_draws) < 2:
                continue
            by_stripped_conditions: dict[tuple[str, ...], list] = {}
            for draw in impl_draws:
                stripped_conditions = _strip_runtime_implementation_conditions(
                    draw.conditions
                )
                by_stripped_conditions.setdefault(stripped_conditions, []).append(draw)
            for stripped_conditions, equivalent_draws in by_stripped_conditions.items():
                if len(equivalent_draws) < 2:
                    continue
                survivor = equivalent_draws[0]
                survivor.conditions = list(stripped_conditions)
                runtime_drop_ids.update(
                    id(draw) for draw in equivalent_draws[1:]
                )
                if collapsed is not None:
                    for draw in equivalent_draws[1:]:
                        collapsed.append({
                            'component': component.component_id,
                            'first': int(draw.first),
                            'count': int(draw.count),
                            'kept': str(survivor.mesh_name),
                            'dropped': str(draw.mesh_name),
                            'ttl_source': str(getattr(draw, 'ttl_source', '') or ''),
                            'conditions': list(stripped_conditions),
                        })
        _note_dropped(component, runtime_drop_ids, dropped_rows)
        if runtime_drop_ids:
            component.draws = [
                draw
                for draw in component.draws
                if id(draw) not in runtime_drop_ids
            ]
            dropped += len(runtime_drop_ids)
    return dropped
