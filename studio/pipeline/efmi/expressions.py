"""Small, safe EFMI expression evaluators used for default-state analysis."""
from __future__ import annotations

import ast
from collections.abc import Mapping
from functools import lru_cache
import re

from studio.pipeline.efmi.model import IniSection

_VAR_TOKEN_RE = re.compile(r'\$[\\\w]+')
_NOT_BANG_RE = re.compile(r'(?<![=!<>])!(?!=)')


def _lookup_var_value(
    name: str,
    values: Mapping[str, int | float],
    values_cf: dict[str, int | float],
) -> int | float:
    """Resolve exact, case-insensitive, or leaf-fallback variable value."""
    if name in values:
        return values[name]
    low = name.casefold()
    if low in values_cf:
        return values_cf[low]
    if '\\' in name:
        leaf = '$' + name.rsplit('\\', 1)[-1]
        if leaf in values:
            return values[leaf]
        leaf_cf = leaf.casefold()
        if leaf_cf in values_cf:
            return values_cf[leaf_cf]
    return 0


@lru_cache(maxsize=4096)
def _compile_default_expression(
    raw_expr: str,
) -> tuple[ast.Expression, dict[str, str]] | None:
    """Tokenize variables and parse an EFMI expression once per unique string."""
    var_table: dict[str, str] = {}

    def _replace_var(match: re.Match[str]) -> str:
        token = f'__efmi_v{len(var_table)}__'
        var_table[token] = match.group(0)
        return token

    source = _VAR_TOKEN_RE.sub(_replace_var, raw_expr)
    source = source.replace('&&', ' and ').replace('||', ' or ')
    source = _NOT_BANG_RE.sub(' not ', source)
    try:
        # `!` at the start expands to a leading space, which is an
        # IndentationError in eval mode — strip before parsing.
        tree = ast.parse(source.strip(), mode='eval')
    except SyntaxError:
        return None
    return tree, var_table


def eval_default_expression(
    expr: str, values: Mapping[str, int | float]
) -> int | float | bool | None:
    """Evaluate an EFMI scalar or boolean expression using default variable values."""
    compiled = _compile_default_expression(str(expr or ''))
    if compiled is None:
        return None
    tree, var_table = compiled
    values_cf: dict[str, int | float] | None = None

    def lookup(name: str) -> int | float:
        nonlocal values_cf
        if name in values:
            return values[name]
        if values_cf is None:
            values_cf = {str(k).casefold(): v for k, v in values.items()}
        return _lookup_var_value(name, values, values_cf)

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
            if raw_var is not None:
                return lookup(raw_var)
            return lookup('$' + node.id)
        if isinstance(node, ast.UnaryOp):
            value = walk(node.operand)
            if value is None:
                return None
            if isinstance(node.op, ast.Not):
                return not bool(value)
            if isinstance(node.op, ast.USub):
                return -value
            if isinstance(node.op, ast.UAdd):
                return +value
            return None
        if isinstance(node, ast.BoolOp):
            vals = [walk(v) for v in node.values]
            if any(v is None for v in vals):
                return None
            return (
                all(bool(v) for v in vals)
                if isinstance(node.op, ast.And)
                else any(bool(v) for v in vals)
            )
        if isinstance(node, ast.BinOp):
            left, right = walk(node.left), walk(node.right)
            if left is None or right is None:
                return None
            try:
                if isinstance(node.op, ast.Add):
                    return left + right
                if isinstance(node.op, ast.Sub):
                    return left - right
                if isinstance(node.op, ast.Mult):
                    return left * right
                if isinstance(node.op, ast.Div):
                    return left / right
                if isinstance(node.op, ast.Mod):
                    return left % right
            except ZeroDivisionError:
                return None
            return None
        if isinstance(node, ast.Compare):
            left = walk(node.left)
            if left is None:
                return None
            for op, comparator in zip(node.ops, node.comparators):
                right = walk(comparator)
                if right is None:
                    return None
                ok = (
                    left == right
                    if isinstance(op, ast.Eq)
                    else left != right
                    if isinstance(op, ast.NotEq)
                    else left < right
                    if isinstance(op, ast.Lt)
                    else left <= right
                    if isinstance(op, ast.LtE)
                    else left > right
                    if isinstance(op, ast.Gt)
                    else left >= right
                    if isinstance(op, ast.GtE)
                    else None
                )
                if ok is None or not ok:
                    return ok
                left = right
            return True
        return None

    return walk(tree)


def eval_condition_default(
    expr: str, values: Mapping[str, int | float]
) -> bool | None:
    """Boolean-context variant of :func:`eval_default_expression`."""
    value = eval_default_expression(expr, values)
    return None if value is None else bool(value)


def apply_command_defaults(
    sections: list[IniSection],
    section_name: str,
    defaults: dict[str, int | float],
) -> None:
    """Apply simple variable assignments in a command section for default state."""
    section = next(
        (s for s in sections if s.name.casefold() == section_name.casefold()),
        None,
    )
    if section is None:
        return
    frames: list[dict[str, bool]] = []
    active = True
    for raw in section.lines:
        stripped = raw.partition(';')[0].strip()
        if not stripped:
            continue
        low = stripped.lower()
        if low.startswith('if '):
            parent = active
            condition = eval_default_expression(stripped[3:].strip(), defaults)
            current = parent and bool(condition)
            frames.append({'parent': parent, 'taken': current})
            active = current
            continue
        if low.startswith('elif ') and frames:
            frame = frames[-1]
            condition = eval_default_expression(stripped[5:].strip(), defaults)
            active = frame['parent'] and not frame['taken'] and bool(condition)
            frame['taken'] = frame['taken'] or active
            continue
        if low.startswith('else if ') and frames:
            frame = frames[-1]
            condition = eval_default_expression(stripped[8:].strip(), defaults)
            active = frame['parent'] and not frame['taken'] and bool(condition)
            frame['taken'] = frame['taken'] or active
            continue
        if low == 'else' and frames:
            frame = frames[-1]
            active = frame['parent'] and not frame['taken']
            frame['taken'] = True
            continue
        if low.startswith('endif') and frames:
            active = frames.pop()['parent']
            continue
        if not active or low.startswith('post '):
            continue
        assign = re.fullmatch(r'(\$[\\\w]+)\s*=\s*(.+)', stripped)
        if assign:
            value = eval_default_expression(assign.group(2), defaults)
            if value is not None:
                try:
                    fval = float(value)
                    defaults[assign.group(1)] = (
                        int(fval) if fval.is_integer() else fval
                    )
                except (TypeError, ValueError, OverflowError):
                    pass
