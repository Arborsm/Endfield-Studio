"""Default-state visibility evaluation for EFMI draw conditions."""
from __future__ import annotations

import ast
from collections.abc import Iterable
from collections.abc import Mapping
import re

_RUNTIME_VAR_RE = re.compile(
    r'^\$(?:slot_pass|efmi_guard_\w+_pass|velo_\w+_pass|lod_level|lod_detected|'
    r'mesh_lod|slot_active|mod_enabled|object_detected|wardrobe_character_detected|'
    r'component_\d+_detected|pass|\\efmiv\d+\\\w+)$',
    re.IGNORECASE,
)
_VAR_TOKEN_RE = re.compile(r'\$[\\\w]+')


def is_runtime_scope_variable(name: str) -> bool:
    """Return True if ``name`` is an ephemeral framework/render-pass state flag."""
    return bool(_RUNTIME_VAR_RE.fullmatch(str(name or '').strip()))


def _three_valued(
    expr: str,
    defaults: Mapping[str, int | float],
    dynamic_cf: set[str],
    defaults_cf: dict[str, int | float],
    counter_cf: set[str] | None = None,
) -> bool | None:
    """Evaluate a condition with ``True``/``False``/``None`` (unknown) semantics."""
    counter_cf = counter_cf or set()
    var_table: dict[str, str] = {}

    def _replace_var(match: re.Match[str]) -> str:
        token = f'__efmi_v{len(var_table)}__'
        var_table[token] = match.group(0)
        return token

    source = _VAR_TOKEN_RE.sub(_replace_var, str(expr or ''))
    source = source.replace('&&', ' and ').replace('||', ' or ')
    source = re.sub(r'(?<![=!<>])!(?!=)', ' not ', source)
    try:
        tree = ast.parse(source.strip(), mode='eval')
    except SyntaxError:
        return None

    def variable_value(name: str) -> int | float | None:
        low = name.casefold()
        if _RUNTIME_VAR_RE.fullmatch(name):
            return None
        if low in dynamic_cf:
            # Countdown-gated transient flags (e.g. `$jet_mode_active`) sit at
            # their declared default outside a brief activation window, so the
            # default IS the steady state.  Self-modifying counters are excluded
            # — their steady state saturates away from the default and the
            # export-layer counter folding owns them.
            if counter_cf and low in counter_cf:
                return None
            if name in defaults:
                return defaults[name]
            if low in defaults_cf:
                return defaults_cf[low]
            return None
        if name in defaults:
            return defaults[name]
        if low in defaults_cf:
            return defaults_cf[low]
        if '\\' in name:
            leaf = '$' + name.rsplit('\\', 1)[-1]
            leaf_cf = leaf.casefold()
            if leaf_cf in dynamic_cf:
                if counter_cf and leaf_cf in counter_cf:
                    return None
                if leaf in defaults:
                    return defaults[leaf]
                if leaf_cf in defaults_cf:
                    return defaults_cf[leaf_cf]
                return None
            if leaf in defaults:
                return defaults[leaf]
            if leaf_cf in defaults_cf:
                return defaults_cf[leaf_cf]
        return None

    def walk(node: ast.AST) -> int | float | bool | None:
        if isinstance(node, ast.Expression):
            return walk(node.body)
        if isinstance(node, ast.Constant):
            return (
                node.value
                if isinstance(node.value, (int, float, bool))
                else None
            )
        if isinstance(node, ast.Name):
            raw_var = var_table.get(node.id)
            if raw_var is None:
                return None  # `ps` / `vs` / `DRAW_TYPE` render-pass predicates
            return variable_value(raw_var)
        if isinstance(node, ast.UnaryOp):
            value = walk(node.operand)
            if value is None:
                return None
            if isinstance(node.op, ast.Not):
                return not value
            if isinstance(node.op, ast.USub):
                return -value
            if isinstance(node.op, ast.UAdd):
                return +value
            return None
        if isinstance(node, ast.BoolOp):
            values = []
            for operand in node.values:
                operand_value = walk(operand)
                values.append(
                    None if operand_value is None else bool(operand_value)
                )
            if isinstance(node.op, ast.And):
                if any(value is False for value in values):
                    return False
                return True if all(value is True for value in values) else None
            if any(value is True for value in values):
                return True
            return False if all(value is False for value in values) else None
        if isinstance(node, ast.BinOp):
            left, right = walk(node.left), walk(node.right)
            if left is None or right is None:
                return None
            try:
                operations = {
                    ast.Add: lambda: left + right,
                    ast.Sub: lambda: left - right,
                    ast.Mult: lambda: left * right,
                    ast.Div: lambda: left / right,
                    ast.Mod: lambda: left % right,
                }
                operation = operations.get(type(node.op))
                return operation() if operation else None
            except ZeroDivisionError:
                return None
        if isinstance(node, ast.Compare):
            left = walk(node.left)
            if left is None:
                return None
            for operator, comparator in zip(node.ops, node.comparators):
                right = walk(comparator)
                if right is None:
                    return None
                if isinstance(operator, ast.Eq):
                    ok = left == right
                elif isinstance(operator, ast.NotEq):
                    ok = left != right
                elif isinstance(operator, ast.Lt):
                    ok = left < right
                elif isinstance(operator, ast.LtE):
                    ok = left <= right
                elif isinstance(operator, ast.Gt):
                    ok = left > right
                elif isinstance(operator, ast.GtE):
                    ok = left >= right
                else:
                    return None
                if not ok:
                    return False
                left = right
            return True
        return None

    result = walk(tree)
    return None if result is None else bool(result)


def default_condition_visible(
    conditions: Iterable[str],
    defaults: Mapping[str, int | float],
    dynamic: set[str] | None = None,
    counters: set[str] | None = None,
) -> bool:
    """Evaluate default-state visibility for EFMI draw conditions.

    Runtime pass guards (``$lod_level``, ``$mesh_lod``, ``ps``/``vs``),
    ephemeral runtime variables, and undeclared variables are treated as unknown
    rather than guessed; a condition is only reported invisible when it is
    definitely false at default state.
    """
    dynamic_cf = {str(v).casefold() for v in (dynamic or ())}
    defaults_cf = {str(k).casefold(): v for k, v in (defaults or {}).items()}
    for condition in conditions:
        state = _three_valued(
            str(condition), defaults, dynamic_cf, defaults_cf,
            {str(c).casefold() for c in (counters or ())},
        )
        if state is False:
            return False
    return True



_COUNTER_INCR_RE = re.compile(
    r'^(\$[\w]+)\s*=\s*(\$[\w]+)\s*[+-]',
    re.IGNORECASE,
)


def collect_counter_variables(sections):
    """Return ``$variables`` self-incremented/decremented inside command lists.

    A counter's steady state saturates away from its declared default (frame
    counters grow towards +inf), unlike countdown-gated transient flags which
    reset to their default.  The distinction decides whether a default-state
    evaluation may substitute the declared default.
    """
    counters = set()
    for section in sections:
        for raw in getattr(section, 'lines', ()) or ():
            stripped = str(raw).partition(';')[0].strip()
            match = _COUNTER_INCR_RE.match(stripped)
            if match and match.group(1).casefold() == match.group(2).casefold():
                counters.add(match.group(1))
    return counters


def collect_dynamic_variables(
    sections: Iterable[object],
    *,
    persist_variables: Iterable[str] | None = None,
    switch_variables: Iterable[str] | None = None,
) -> set[str]:
    """Return ephemeral runtime ``$variables`` written by command lists.

    When ``persist_variables`` or ``switch_variables`` are supplied (as in
    ``parse_mod()``), user-persisted ``[Constants]`` variables and discrete or
    float switch/panel variables are excluded so GUI click handlers and menu
    panels never masquerade as unknown render-pass temporaries. Variables
    explicitly reset per frame via ``post $var = 0`` in ``[Present]`` always
    remain dynamic.
    """
    protected_cf: set[str] = set()
    for group in (persist_variables, switch_variables):
        for name in group or ():
            s = str(name)
            protected_cf.add(s.casefold())
            if '\\' in s:
                protected_cf.add(('$' + s.rsplit('\\', 1)[-1]).casefold())

    post_reset_cf: set[str] = set()
    dynamic: set[str] = set()
    for section in sections:
        sec_name = str(getattr(section, 'name', '') or '').lower()
        if sec_name.startswith('key') or sec_name.startswith('keyswap'):
            continue
        is_present = sec_name == 'present'
        is_process_toggles = sec_name == 'commandlistprocesstoggles'
        sec_ns = str(getattr(section, 'namespace', '') or '').strip('\\')
        for raw in getattr(section, 'lines', ()) or ():
            stripped = str(raw).partition(';')[0].strip()
            if not stripped:
                continue
            if is_present:
                post_m = re.match(
                    r'^post\s+(\$[\\\w]+)\s*=\s*0(?:\.0+)?\s*$',
                    stripped,
                    re.IGNORECASE,
                )
                if post_m:
                    post_reset_cf.add(post_m.group(1).casefold())
                    dynamic.add(post_m.group(1))
                    continue
            if is_process_toggles and protected_cf:
                # CommandListProcessToggles computes deterministic boolean
                # aliases already folded into defaults and toggle_aliases.
                continue
            match = re.match(r'^(\$[\\\w]+)\s*=(?!=)', stripped)
            if not match:
                continue
            var = match.group(1)
            var_cf = var.casefold()
            leaf_cf = (
                ('$' + var.rsplit('\\', 1)[-1]).casefold()
                if '\\' in var
                else var_cf
            )
            ns_cf = (
                f'$\\{sec_ns}\\{var[1:]}'.casefold()
                if (sec_ns and '\\' not in var)
                else ''
            )
            if var_cf not in post_reset_cf and (
                var_cf in protected_cf
                or leaf_cf in protected_cf
                or (ns_cf and ns_cf in protected_cf)
            ):
                continue
            dynamic.add(var)
    return dynamic
