"""Bounded scalar expressions for a static EFMI panel frame."""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import math
import operator
import re

_MAX_CHARS = 4096
_MAX_TOKENS = 256
_MAX_DEPTH = 32

# A qualified variable may include an INI filename in its namespace. Never
# resolve a missing qualified name to an unrelated local with the same leaf.
_NAME = re.compile(r'\$\\?(?:[\w.-]+\\)*\w+|[a-z_]\w*')
_TOKEN = re.compile(
    r'(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:e[+-]?[0-9]+)?'
    rf'|{_NAME.pattern}|//|&&|\|\||==|!=|<=|>=|\S'
)
_PRECEDENCE = {
    '||': 1, '&&': 2, '==': 3, '!=': 3,
    '<': 4, '<=': 4, '>': 4, '>=': 4,
    '+': 5, '-': 5, '*': 6, '/': 6, '//': 6, '%': 6,
}
_UNARY = {'+': 'u+', '-': 'u-', '!': '!'}
_OPERATIONS = {
    'u+': operator.pos, 'u-': operator.neg, '!': operator.not_,
    '+': operator.add, '-': operator.sub, '*': operator.mul,
    '/': operator.truediv, '//': operator.floordiv, '%': operator.mod,
    '==': operator.eq, '!=': operator.ne, '<': operator.lt,
    '<=': operator.le, '>': operator.gt, '>=': operator.ge,
    'abs': abs, 'floor': math.floor, 'ceil': math.ceil, 'round': round,
    'min': min, 'max': max, 'clamp': lambda x, lo, hi: min(max(x, lo), hi),
    'sin': math.sin, 'cos': math.cos, 'sqrt': math.sqrt,
}


@dataclass(frozen=True, slots=True)
class _Call:
    op: str
    args: tuple[_Expr, ...]


_Expr = float | str | _Call


def _expression(tokens: list[str], depth: int = 0, precedence: int = 1) -> _Expr:
    """Precedence climbing over a reversed token stack with an empty sentinel."""
    if depth > _MAX_DEPTH:
        raise ValueError
    token = tokens.pop()
    if token in _UNARY:
        left = _Call(_UNARY[token], (_expression(tokens, depth + 1, 7),))
    elif token == '(':
        left = _expression(tokens, depth + 1)
        if tokens.pop() != ')':
            raise ValueError
    elif _NAME.fullmatch(token):
        if tokens[-1] == '(':
            tokens.pop()
            args = [_expression(tokens, depth + 1)]
            while tokens[-1] == ',':
                tokens.pop()
                args.append(_expression(tokens, depth + 1))
            if tokens.pop() != ')':
                raise ValueError
            left = _Call(token, tuple(args))
        elif token in ('true', 'false'):
            left = float(token == 'true')
        else:
            left = token
    else:
        left = float(token)

    while (level := _PRECEDENCE.get(tokens[-1], 0)) >= precedence:
        op = tokens.pop()
        right = _expression(tokens, depth + 1, level + 1)
        left = _Call(op, (left, right))
    return left


@lru_cache(maxsize=1024)
def _parse(expr: str) -> _Expr | None:
    # The final \S alternative keeps unrecognized syntax from disappearing.
    tokens = []
    for match in _TOKEN.finditer(expr.casefold()):
        if len(tokens) == _MAX_TOKENS:
            return None
        tokens.append(match[0])
    tokens.append('')
    tokens.reverse()
    try:
        tree = _expression(tokens)
    except ValueError:
        return None
    return tree if len(tokens) == 1 else None


def _finite(value: float) -> float:
    if not math.isfinite(value):
        raise ValueError
    return float(value)


def _resolve(node: _Expr, env: dict[str, float]) -> float:
    if isinstance(node, float):
        return _finite(node)
    if isinstance(node, str):
        # Frame variables are normally already casefolded. Avoid copying the
        # entire environment for each assignment in a slot loop.
        if node in env:
            return _finite(env[node])
        for name, value in env.items():
            if name.casefold() == node:
                return _finite(value)
        raise ValueError
    op, args = node.op, node.args
    if op == '&&':
        return float(bool(_resolve(args[0], env)) and bool(_resolve(args[1], env)))
    if op == '||':
        return float(bool(_resolve(args[0], env)) or bool(_resolve(args[1], env)))
    return _finite(_OPERATIONS[op](*(_resolve(arg, env) for arg in args)))


def evaluate(expr: str, env: dict[str, float]) -> float | None:
    """Return a finite scalar, or None for unsupported or unresolved expressions."""
    if len(expr) > _MAX_CHARS:
        return None
    tree = _parse(expr)
    if tree is None:
        return None
    try:
        return _resolve(tree, env)
    except (ArithmeticError, KeyError, TypeError, ValueError):
        # Includes undefined operations, bad arity, and invalid math domains.
        return None
