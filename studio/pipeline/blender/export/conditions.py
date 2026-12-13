"""EFMI switch condition boolean algebra and disjoint DNF visibility solver.

EFMI draw and material conditions mix three classes of predicates:

* discrete or float-cycle user switch variables (``$shoe == 1``,
  ``$swapkey9 < 2``, ``$stocking_opacity < 1``) that become EFF switch states,
* framework/runtime pass guards (``$mod_enabled``, ``$lod_level``, ``ps``,
  ``vs``, ``DRAW_TYPE``) that hold at render time and carry no user state,
* static or unmapped ``persist`` ``[Constants]`` variables (``$hb``,
  ``$gauze_op``) whose truth value is determined by their declared defaults.

This module parses full 3DMigoto boolean expressions (``||``, ``&&``, ``!``,
parentheses, ``==``, ``!=``, ``<``, ``<=``, ``>``, ``>=``, arithmetic terms,
integer and floating-point literals) and evaluates them in a four-valued
finite-domain algebra (``TRUE``, ``FALSE``, ``GUARD``, and pairwise-disjoint
Cartesian state boxes).  Every satisfiable switch condition is solved into an
exact, mutually exclusive cover with zero ``CONDITION_OR_OVERLAP`` fallbacks.
"""
from __future__ import annotations

from collections.abc import Iterable
from collections.abc import Mapping
from collections.abc import Sequence
import itertools
import math
import re
from typing import Any

_RUNTIME_NON_TOGGLE_RE = re.compile(
    r'^\$(?:lod_level|mesh_lod|pass|slot_pass|slot_active|cutout_scope_active|'
    r'efmi_guard_\w+_pass|velo_\w+_pass|mod_enabled|object_detected|active\d*|'
    r'gui_\w+|menu\w*|ssmtdrag_\w+|outfit_draw|hair_draw|face_skin_draw|'
    r'window_\w+|hover\w*|hold\w*|drag|slot\w*|dt|ts|cpx|cpy|ww|wh|mx|my|'
    r'ui_scale|ui_px|inputmode|nav\w*)$',
    re.IGNORECASE,
)

_LOD_TIER_VAR_RE = re.compile(
    r'^\$(?:lod_level|mesh_lod)$',
    re.IGNORECASE,
)
# that are never user-facing toggles unless explicitly bound in ``[Key*]``.
_EFMI_FRAMEWORK_GUARD_RE = re.compile(
    r'^\$\\efmiv\d+\\(?:enable_mods|merged_skeleton_\w+|initialized|connected|'
    r'active|mod_enabled|version|required_version|object_guid|mod_id)$',
    re.IGNORECASE,
)

_VAR_RE = re.compile(r'\$[\\\w]+')
_TOKEN_RE = re.compile(
    r'\s*(?:'
    r'(\|\||&&|===|!==|==|!=|<=|>=|[!()<>+\-*/%])'
    r'|(\$[A-Za-z0-9_\\]+)'
    r'|(\d+(?:\.\d+)?|\.\d+)'
    r'|((?:ps|vs|cs|gs|hs|ds)-t\d+(?:->[A-Za-z0-9_]+(?:\([^()]*\))?)?'
    r'|[A-Za-z_][A-Za-z0-9_]*(?:->[A-Za-z0-9_]+(?:\([^()]*\))?)?)'
    r')'
)

#: Sentinel returned when a condition can never be true.
FALSE: list[Any] = []

Box = dict[str, tuple[int, ...]]

_KIND_TRUE = 'TRUE'
_KIND_FALSE = 'FALSE'
_KIND_GUARD = 'GUARD'
_KIND_BOXES = 'BOXES'

_RUNTIME_SCALAR = object()


def _matching_close(text: str, start: int) -> int:
    depth = 0
    for index in range(start, len(text)):
        if text[index] == '(':
            depth += 1
        elif text[index] == ')':
            depth -= 1
            if depth == 0:
                return index
    return -1


def strip_outer_parens(text: str | None) -> str:
    """Remove redundant outer parentheses (``(($x == 1))`` -> ``$x == 1``)."""
    cleaned = str(text or '').strip()
    while (
        len(cleaned) >= 2
        and cleaned[0] == '('
        and _matching_close(cleaned, 0) == len(cleaned) - 1
    ):
        cleaned = cleaned[1:-1].strip()
    return cleaned


def split_top_level(text: str, separator: str) -> list[str]:
    """Split ``text`` on ``separator`` only outside parentheses."""
    parts: list[str] = []
    depth = 0
    start = 0
    index = 0
    while index < len(text):
        char = text[index]
        if char == '(':
            depth += 1
        elif char == ')':
            depth = max(0, depth - 1)
        elif depth == 0 and text.startswith(separator, index):
            parts.append(text[start:index].strip())
            index += len(separator)
            start = index
            continue
        index += 1
    parts.append(text[start:].strip())
    return [part for part in parts if part]


def combine_conditions(conditions: Iterable[str] | None) -> str:
    """Join one draw's condition stack so OR terms cannot swallow AND terms."""
    terms = [
        str(condition).strip()
        for condition in conditions or ()
        if str(condition).strip()
    ]
    return ' && '.join(f'({term})' for term in terms)


def _is_efmi_framework_guard_var(
    var_name: str,
    key_swaps: Mapping[str, Any] | None = None,
) -> bool:
    low = str(var_name or '').strip().lower()
    if key_swaps and (
        var_name in key_swaps
        or any(str(k).lower() == low for k in key_swaps)
    ):
        return False
    if _EFMI_FRAMEWORK_GUARD_RE.fullmatch(low):
        return True
    if low.endswith('\\merged_skeleton_connected') or low.endswith(
        '\\merged_skeleton_initialized'
    ):
        return True
    if '\\efmittl\\' in low or low.startswith('$ttl_'):
        return True
    return False


def _is_runtime_guard_var(
    var_name: str,
    toggle_aliases: Mapping[str, Any] | None = None,
    key_swaps: Mapping[str, Any] | None = None,
) -> bool:
    if key_swaps and (
        var_name in key_swaps
        or any(str(k).casefold() == var_name.casefold() for k in key_swaps)
    ):
        return False
    if _RUNTIME_NON_TOGGLE_RE.fullmatch(var_name):
        return True
    if _is_efmi_framework_guard_var(var_name, key_swaps):
        return True
    if toggle_aliases:
        alias = toggle_aliases.get(var_name)
        if alias is None:
            for k, v in toggle_aliases.items():
                if str(k).casefold() == var_name.casefold():
                    alias = v
                    break
        if isinstance(alias, (list, tuple)) and alias and alias[0] in (
            'draw_type',
            'shader_pass',
        ):
            return True
    return False


# ---------------------------------------------------------------------------
# Disjoint Cartesian Box Algebra over Finite Switch Domains
# ---------------------------------------------------------------------------


def _canonical_domain(values: Iterable[int]) -> tuple[int, ...]:
    return tuple(sorted({int(v) for v in values}))


def _canonicalize_box(
    raw: Mapping[str, Iterable[int]],
    domains: Mapping[str, tuple[int, ...]],
) -> Box | None:
    box: Box = {}
    for var in sorted(raw):
        allowed = tuple(sorted({int(v) for v in raw[var]}))
        dom = domains.get(var)
        if dom is not None:
            allowed = tuple(v for v in allowed if v in dom)
            if not allowed:
                return None
            if len(allowed) == len(dom):
                continue
        elif not allowed:
            return None
        box[var] = allowed
    return box


def _box_intersect(
    left: Box,
    right: Box,
    domains: Mapping[str, tuple[int, ...]],
) -> Box | None:
    merged: dict[str, tuple[int, ...]] = {}
    for var in left.keys() | right.keys():
        if var in left and var in right:
            rset = set(right[var])
            inter = tuple(v for v in left[var] if v in rset)
            if not inter:
                return None
            merged[var] = inter
        elif var in left:
            merged[var] = left[var]
        else:
            merged[var] = right[var]
    return _canonicalize_box(merged, domains)


def _box_subtract(
    target: Box,
    cut: Box,
    domains: Mapping[str, tuple[int, ...]],
) -> list[Box]:
    """Partition ``target \\ cut`` into pairwise-disjoint Cartesian boxes."""
    if _box_intersect(target, cut, domains) is None:
        return [dict(target)]
    if not cut:
        return []
    out: list[Box] = []
    rem: dict[str, tuple[int, ...]] = dict(target)
    for var in sorted(cut):
        dom = domains.get(var, ())
        rem_vals = rem.get(var, dom)
        if not rem_vals:
            return [dict(target)]
        cut_set = set(cut[var])
        outside = tuple(v for v in rem_vals if v not in cut_set)
        inside = tuple(v for v in rem_vals if v in cut_set)
        if outside:
            sliced = dict(rem)
            sliced[var] = outside
            canon = _canonicalize_box(sliced, domains)
            if canon is not None:
                out.append(canon)
        if not inside:
            return out
        if dom and len(inside) == len(dom):
            rem.pop(var, None)
        else:
            rem[var] = inside
    return out


def _coalesce_boxes(
    boxes: list[Box],
    domains: Mapping[str, tuple[int, ...]],
) -> list[Box]:
    """Merge sibling disjoint boxes that differ in only one variable."""
    work = [dict(b) for b in boxes]
    changed = True
    while changed and len(work) > 1:
        changed = False
        for i in range(len(work)):
            for j in range(i + 1, len(work)):
                b1, b2 = work[i], work[j]
                all_vars = sorted(b1.keys() | b2.keys())
                diff_vars: list[str] = []
                for var in all_vars:
                    v1 = b1.get(var, domains.get(var, ()))
                    v2 = b2.get(var, domains.get(var, ()))
                    if v1 != v2:
                        if not v1 or not v2:
                            diff_vars = ['__cannot__', '__merge__']
                            break
                        diff_vars.append(var)
                        if len(diff_vars) > 1:
                            break
                if len(diff_vars) == 1:
                    dvar = diff_vars[0]
                    v1 = b1.get(dvar, domains.get(dvar, ()))
                    v2 = b2.get(dvar, domains.get(dvar, ()))
                    merged_raw = dict(b1)
                    merged_raw[dvar] = tuple(sorted(set(v1) | set(v2)))
                    canon = _canonicalize_box(merged_raw, domains)
                    if canon is not None:
                        work[i] = canon
                        work.pop(j)
                        changed = True
                        break
            if changed:
                break
    return work


def and_condition_boxes(
    left: list[Box],
    right: list[Box],
    domains: Mapping[str, Iterable[int]],
) -> list[Box]:
    """Exact pairwise-disjoint intersection of two disjoint box covers."""
    canon_domains = {k: _canonical_domain(v) for k, v in domains.items()}
    result: list[Box] = []
    for b1 in left:
        for b2 in right:
            inter = _box_intersect(b1, b2, canon_domains)
            if inter is not None:
                result.append(inter)
    return _coalesce_boxes(result, canon_domains)


def or_condition_boxes(
    left: list[Box],
    right: list[Box],
    domains: Mapping[str, Iterable[int]],
) -> list[Box]:
    """Exact pairwise-disjoint union ``left U (right \\ left)``."""
    canon_domains = {k: _canonical_domain(v) for k, v in domains.items()}
    rem = [dict(b) for b in right]
    for existing in left:
        next_rem: list[Box] = []
        for candidate in rem:
            next_rem.extend(_box_subtract(candidate, existing, canon_domains))
        rem = next_rem
        if not rem:
            break
    return _coalesce_boxes([dict(b) for b in left] + rem, canon_domains)


def subtract_condition_boxes(
    target: list[Box],
    subtract: list[Box],
    domains: Mapping[str, Iterable[int]],
) -> list[Box]:
    """Exact pairwise-disjoint set difference ``target \\ subtract``."""
    canon_domains = {k: _canonical_domain(v) for k, v in domains.items()}
    rem = [dict(b) for b in target]
    for cut in subtract:
        next_rem: list[Box] = []
        for candidate in rem:
            next_rem.extend(_box_subtract(candidate, cut, canon_domains))
        rem = next_rem
        if not rem:
            break
    return _coalesce_boxes(rem, canon_domains)


def not_condition_boxes(
    boxes: list[Box],
    domains: Mapping[str, Iterable[int]],
) -> list[Box]:
    """Exact pairwise-disjoint complement ``TRUE \\ boxes`` over ``domains``."""
    return subtract_condition_boxes([{}], boxes, domains)


# ---------------------------------------------------------------------------
# 3DMigoto Boolean & Comparison Expression Parser
# ---------------------------------------------------------------------------


def _tokenize(text: str) -> list[tuple[str, str]] | None:
    tokens: list[tuple[str, str]] = []
    pos = 0
    n = len(text)
    while pos < n:
        if text[pos].isspace():
            pos += 1
            continue
        m = _TOKEN_RE.match(text, pos)
        if not m:
            return None
        op, var, num, ident = m.groups()
        if op is not None:
            tokens.append(('OP', op))
        elif var is not None:
            tokens.append(('VAR', var))
        elif num is not None:
            tokens.append(('NUM', num))
        elif ident is not None:
            tokens.append(('IDENT', ident))
        pos = m.end()
    return tokens


class _Parser:
    def __init__(self, tokens: list[tuple[str, str]]) -> None:
        self.tokens = tokens
        self.pos = 0

    def peek(self) -> tuple[str, str] | None:
        return self.tokens[self.pos] if self.pos < len(self.tokens) else None

    def consume(self) -> tuple[str, str]:
        tok = self.tokens[self.pos]
        self.pos += 1
        return tok

    def match_op(self, *ops: str) -> str | None:
        tok = self.peek()
        if tok is not None and tok[0] == 'OP' and tok[1] in ops:
            self.pos += 1
            return tok[1]
        return None

    def parse(self) -> tuple[Any, ...]:
        node = self.parse_or()
        if self.pos != len(self.tokens):
            raise ValueError('unexpected trailing tokens')
        return node

    def parse_or(self) -> tuple[Any, ...]:
        left = self.parse_and()
        while self.match_op('||'):
            right = self.parse_and()
            left = ('or', left, right)
        return left

    def parse_and(self) -> tuple[Any, ...]:
        left = self.parse_not()
        while self.match_op('&&'):
            right = self.parse_not()
            left = ('and', left, right)
        return left

    def parse_not(self) -> tuple[Any, ...]:
        if self.match_op('!'):
            return ('not', self.parse_not())
        return self.parse_comparison()

    def parse_comparison(self) -> tuple[Any, ...]:
        # Careful with `(`: `(expr)` may be either a boolean sub-expression or
        # an arithmetic sub-expression `(a + b) == 1`. Speculatively parse
        # `(expr)` when starting with `(` and check if followed by comparison/arith!
        if self.peek() == ('OP', '('):
            save = self.pos
            self.consume()
            inner = self.parse_or()
            if self.match_op(')'):
                next_tok = self.peek()
                if next_tok is None or (
                    next_tok[0] == 'OP' and next_tok[1] in ('&&', '||', ')')
                ):
                    return inner
            self.pos = save

        left = self.parse_add()
        cmp_op = self.match_op('===', '!==', '==', '!=', '<=', '>=', '<', '>')
        if cmp_op is not None:
            right = self.parse_add()
            norm_op = {'===': '==', '!==': '!='}.get(cmp_op, cmp_op)
            return ('cmp', norm_op, left, right)
        return ('truthy', left)

    def parse_add(self) -> tuple[Any, ...]:
        left = self.parse_mul()
        while True:
            op = self.match_op('+', '-')
            if op is None:
                break
            right = self.parse_mul()
            left = ('binop', op, left, right)
        return left

    def parse_mul(self) -> tuple[Any, ...]:
        left = self.parse_unary()
        while True:
            op = self.match_op('*', '/', '%')
            if op is None:
                break
            right = self.parse_unary()
            left = ('binop', op, left, right)
        return left

    def parse_unary(self) -> tuple[Any, ...]:
        op = self.match_op('-', '+')
        if op == '-':
            return ('neg', self.parse_unary())
        if op == '+':
            return self.parse_unary()
        if self.match_op('('):
            inner = self.parse_add()
            if not self.match_op(')'):
                raise ValueError('unclosed parenthesis')
            return inner
        tok = self.peek()
        if tok is None:
            raise ValueError('unexpected EOF')
        kind, val = self.consume()
        if kind == 'NUM':
            return ('num', float(val))
        if kind == 'VAR':
            return ('var', val)
        if kind == 'IDENT':
            low = val.lower()
            if low == 'true':
                return ('num', 1.0)
            if low in ('false', 'null'):
                return ('num', 0.0)
            return ('ident', val)
        raise ValueError(f'unexpected token {tok}')


def _parse_boolean_ast(text: str) -> tuple[Any, ...] | None:
    tokens = _tokenize(text)
    if tokens is None or not tokens:
        return None
    try:
        return _Parser(tokens).parse()
    except ValueError:
        return None


def _collect_ast_vars(node: tuple[Any, ...], out: list[str]) -> None:
    kind = node[0]
    if kind == 'var':
        if node[1] not in out:
            out.append(node[1])
        return
    for item in node[1:]:
        if isinstance(item, tuple):
            _collect_ast_vars(item, out)


def _eval_arith(node: tuple[Any, ...], env: Mapping[str, float]) -> Any:
    kind = node[0]
    if kind == 'num':
        return float(node[1])
    if kind == 'ident':
        return _RUNTIME_SCALAR
    if kind == 'var':
        val = env.get(node[1])
        return _RUNTIME_SCALAR if val is None else float(val)
    if kind == 'neg':
        sub = _eval_arith(node[1], env)
        return _RUNTIME_SCALAR if sub is _RUNTIME_SCALAR else -float(sub)
    if kind == 'binop':
        op = node[1]
        lv = _eval_arith(node[2], env)
        rv = _eval_arith(node[3], env)
        if lv is _RUNTIME_SCALAR or rv is _RUNTIME_SCALAR:
            return _RUNTIME_SCALAR
        lf, rf = float(lv), float(rv)
        if op == '+':
            return lf + rf
        if op == '-':
            return lf - rf
        if op == '*':
            return lf * rf
        if op == '/':
            return _RUNTIME_SCALAR if abs(rf) < 1e-12 else lf / rf
        if op == '%':
            return _RUNTIME_SCALAR if abs(rf) < 1e-12 else math.fmod(lf, rf)
    return _RUNTIME_SCALAR


def eval_scalar_expression(
    text: str | None,
    env: Mapping[str, int | float] | None = None,
) -> float | None:
    """Evaluate a 3DMigoto scalar arithmetic expression under ``env``."""
    cleaned = strip_outer_parens(text or '')
    if not cleaned:
        return None
    tokens = _tokenize(cleaned)
    if not tokens:
        return None
    parser = _Parser(tokens)
    try:
        node = parser.parse_add()
    except ValueError:
        return None
    if parser.pos != len(tokens):
        return None
    cf_env: dict[str, float] = {}
    for key, val in (env or {}).items():
        try:
            fval = float(val)
        except (TypeError, ValueError):
            continue
        skey = str(key)
        cf_env[skey] = fval
        cf_env[skey.casefold()] = fval
        if not skey.startswith('$'):
            cf_env['$' + skey] = fval
            cf_env['$' + skey.casefold()] = fval

    def lookup(ast_node: tuple[Any, ...]) -> tuple[Any, ...]:
        if ast_node[0] == 'var':
            vname = str(ast_node[1])
            if vname not in cf_env and vname.casefold() in cf_env:
                return ('var', vname.casefold())
            return ast_node
        return (
            ast_node[0],
            *(
                lookup(child) if isinstance(child, tuple) else child
                for child in ast_node[1:]
            ),
        )

    result = _eval_arith(lookup(node), cf_env)
    if result is _RUNTIME_SCALAR or not math.isfinite(float(result)):
        return None
    return float(result)


def _compare_scalars(op: str, lv: float, rv: float) -> bool:
    if op == '==':
        return math.isclose(lv, rv, abs_tol=1e-6)
    if op == '!=':
        return not math.isclose(lv, rv, abs_tol=1e-6)
    if op == '<':
        return lv < rv - 1e-9
    if op == '<=':
        return lv <= rv + 1e-6
    if op == '>':
        return lv > rv + 1e-9
    if op == '>=':
        return lv >= rv - 1e-6
    return False


class _EvalContext:
    def __init__(
        self,
        switch_domains: Mapping[str, Sequence[int]],
        defaults: Mapping[str, int | float],
        dynamic: set[str],
        toggle_aliases: Mapping[str, Any],
        persist_variables: set[str],
        float_switch_domains: Mapping[str, Sequence[float]],
        time_variables: set[str] | None = None,
    ) -> None:
        self.time_cf = {str(v).casefold() for v in (time_variables or set())}
        self.domains: dict[str, tuple[int, ...]] = {}
        self.canon_var: dict[str, str] = {}
        self.float_domains: dict[str, tuple[float, ...]] = {}
        for name, values in (switch_domains or {}).items():
            sname = str(name)
            dom = _canonical_domain(values)
            if dom:
                self.domains[sname] = dom
                self.canon_var[sname.casefold()] = sname
        for name, fvals in (float_switch_domains or {}).items():
            sname = self.canon_var.get(str(name).casefold(), str(name))
            flist = tuple(float(v) for v in fvals)
            if flist:
                self.float_domains[sname] = flist
                if sname not in self.domains:
                    self.domains[sname] = tuple(range(len(flist)))
                self.canon_var[sname.casefold()] = sname
        self.defaults: dict[str, float] = {}
        for k, v in (defaults or {}).items():
            sk = self.canon_var.get(str(k).casefold(), str(k))
            try:
                self.defaults[sk] = float(v)
                self.canon_var.setdefault(sk.casefold(), sk)
            except (TypeError, ValueError):
                pass
        for lod_var in ('$lod_level', '$mesh_lod'):
            sk = self.canon_var.get(lod_var.casefold(), lod_var)
            if sk not in self.domains:
                self.defaults[sk] = 0.0
                self.canon_var.setdefault(sk.casefold(), sk)
        self.dynamic_cf = {str(v).casefold() for v in (dynamic or set())}
        self.persist_cf = {str(v).casefold() for v in (persist_variables or set())}
        self.aliases: dict[str, Any] = {}
        for k, v in (toggle_aliases or {}).items():
            sk = self.canon_var.get(str(k).casefold(), str(k))
            self.aliases[sk] = v
            self.canon_var.setdefault(sk.casefold(), sk)

    def resolve_var(self, raw_name: str) -> str:
        return self.canon_var.get(raw_name.casefold(), raw_name)

    def is_static_var(self, var: str) -> bool:
        cf = var.casefold()
        if var in self.domains or var in self.aliases:
            return False
        if _LOD_TIER_VAR_RE.fullmatch(var):
            return True
        if _is_runtime_guard_var(var, self.aliases, self.domains):
            return False
        if var not in self.defaults:
            return False
        if cf in self.persist_cf:
            return True
        if cf in self.time_cf:
            return False
        # Countdown-gated transient flags (``$jet_mode_active``) sit at their
        # declared default outside a brief activation window, so the default IS
        # the steady state: folding ``$jet_mode_active == 1`` FALSE kills the
        # activation-frame-only draws that would otherwise freeze into every
        # steady-state render.  Self-modifying counters ride the time_cf path.
        return True

    def scalar_for_state(self, var: str, state_int: int) -> float:
        fdom = self.float_domains.get(var)
        if fdom is not None and 0 <= state_int < len(fdom):
            return fdom[state_int]
        return float(state_int)

    def eval_alias(
        self,
        alias: Any,
        truth: bool,
        visited: frozenset[str],
    ) -> tuple[str, list[Box]]:
        if isinstance(alias, str) or not isinstance(alias, (list, tuple)):
            return (_KIND_GUARD, [])
        if len(alias) == 0:
            return (_KIND_GUARD, [])
        head = alias[0]
        if head in ('draw_type', 'shader_pass'):
            return (_KIND_GUARD, [])
        if head == 'expr' and len(alias) >= 2:
            sub_ast = _parse_boolean_ast(str(alias[1]))
            if sub_ast is None:
                return (_KIND_GUARD, [])
            res = self.eval_node(sub_ast, visited)
            return res if truth else self.negate(res)
        if head == 'joint' and len(alias) >= 2:
            acc: tuple[str, list[Box]] = (_KIND_TRUE, [{}])
            for item in alias[1]:
                src = self.resolve_var(str(item[0]))
                vis = [int(v) for v in item[1]]
                dom = _canonical_domain(item[2]) if len(item) >= 3 and item[2] else ()
                if src not in self.domains and dom:
                    self.domains[src] = dom
                box_res = self.restrict_var(src, set(vis))
                acc = self.conjunct(acc, box_res)
            return acc if truth else self.negate(acc)
        if len(alias) == 3:
            src = self.resolve_var(str(alias[0]))
            visible = [int(v) for v in (alias[1] or ())]
            states = [int(v) for v in (alias[2] or ())]
            if src not in self.domains and states:
                self.domains[src] = _canonical_domain(states)
            allowed = (
                set(visible)
                if truth
                else (
                    set(states)
                    if not visible
                    else {v for v in states if v not in visible}
                )
            )
            return self.restrict_var(src, allowed)
        if len(alias) == 2:
            src = self.resolve_var(str(head))
            raw = alias[1]
            vals = (
                {int(v) for v in raw}
                if isinstance(raw, (list, tuple, set))
                else {int(raw)}
            )
            dom = self.domains.get(src)
            if truth:
                return self.restrict_var(src, vals)
            if not dom:
                if vals <= {0, 1}:
                    self.domains[src] = (0, 1)
                    dom = (0, 1)
                else:
                    return (_KIND_GUARD, [])
            return self.restrict_var(src, {v for v in dom if v not in vals})
        return (_KIND_GUARD, [])

    def restrict_var(self, var: str, allowed: set[int]) -> tuple[str, list[Box]]:
        dom = self.domains.get(var)
        if dom is not None:
            kept = tuple(v for v in dom if v in allowed)
            if not kept:
                return (_KIND_FALSE, [])
            if len(kept) == len(dom):
                return (_KIND_TRUE, [{}])
            return (_KIND_BOXES, [{var: kept}])
        if not allowed:
            return (_KIND_FALSE, [])
        return (_KIND_BOXES, [{var: tuple(sorted(allowed))}])

    def negate(self, val: tuple[str, list[Box]]) -> tuple[str, list[Box]]:
        kind, boxes = val
        if kind == _KIND_TRUE:
            return (_KIND_FALSE, [])
        if kind == _KIND_FALSE:
            return (_KIND_TRUE, [{}])
        if kind == _KIND_GUARD:
            return (_KIND_GUARD, [])
        comp = not_condition_boxes(boxes, self.domains)
        if not comp:
            return (_KIND_FALSE, [])
        if comp == [{}]:
            return (_KIND_TRUE, [{}])
        return (_KIND_BOXES, comp)

    def conjunct(
        self,
        left: tuple[str, list[Box]],
        right: tuple[str, list[Box]],
    ) -> tuple[str, list[Box]]:
        lk, lb = left
        rk, rb = right
        if lk == _KIND_FALSE or rk == _KIND_FALSE:
            return (_KIND_FALSE, [])
        if lk == _KIND_GUARD and rk == _KIND_GUARD:
            return (_KIND_GUARD, [])
        if lk in (_KIND_TRUE, _KIND_GUARD):
            return right if rk != _KIND_GUARD else left
        if rk in (_KIND_TRUE, _KIND_GUARD):
            return left
        merged = and_condition_boxes(lb, rb, self.domains)
        if not merged:
            return (_KIND_FALSE, [])
        if merged == [{}]:
            return (_KIND_TRUE, [{}])
        return (_KIND_BOXES, merged)

    def disjunct(
        self,
        left: tuple[str, list[Box]],
        right: tuple[str, list[Box]],
    ) -> tuple[str, list[Box]]:
        lk, lb = left
        rk, rb = right
        if lk == _KIND_TRUE or rk == _KIND_TRUE:
            return (_KIND_TRUE, [{}])
        if lk == _KIND_FALSE:
            return right
        if rk == _KIND_FALSE:
            return left
        if lk == _KIND_GUARD and rk == _KIND_GUARD:
            return (_KIND_GUARD, [])
        if lk == _KIND_GUARD or rk == _KIND_GUARD:
            # An unknown render-pass guard OR'd with a switch term (e.g.
            # `o0 === null || $alpha < 0.05` shadow-pass check) cannot constrain
            # user switch visibility without risking hiding valid passes.
            return (_KIND_GUARD, [])
        merged = or_condition_boxes(lb, rb, self.domains)
        if not merged:
            return (_KIND_FALSE, [])
        if merged == [{}]:
            return (_KIND_TRUE, [{}])
        return (_KIND_BOXES, merged)

    def eval_predicate(
        self,
        op: str | None,
        lhs: tuple[Any, ...],
        rhs: tuple[Any, ...] | None,
        visited: frozenset[str],
    ) -> tuple[str, list[Box]]:
        raw_vars: list[str] = []
        _collect_ast_vars(lhs, raw_vars)
        if rhs is not None:
            _collect_ast_vars(rhs, raw_vars)
        vars_canon = [self.resolve_var(v) for v in raw_vars]

        # Direct alias predicate (`$alias`, `$alias == 1`, `$alias == 0`, etc.)
        if len(vars_canon) == 1:
            v0 = vars_canon[0]
            if v0 not in self.domains and v0 in self.aliases and v0 not in visited:
                alias = self.aliases[v0]
                if alias == []:
                    # Declared static `$draw_component_*` flag never written.
                    dval = self.defaults.get(v0, 1.0)
                    if op is None:
                        return (_KIND_TRUE, [{}]) if dval != 0.0 else (_KIND_FALSE, [])
                    rv = _eval_arith(rhs, {}) if rhs is not None else _RUNTIME_SCALAR
                    if rv is _RUNTIME_SCALAR:
                        return (_KIND_GUARD, [])
                    ok = _compare_scalars(op, dval, float(rv))
                    return (_KIND_TRUE, [{}]) if ok else (_KIND_FALSE, [])
                if op is None and lhs == ('var', raw_vars[0]):
                    return self.eval_alias(alias, True, visited | {v0})
                if (
                    op in ('==', '!=')
                    and lhs == ('var', raw_vars[0])
                    and rhs is not None
                ):
                    rv = _eval_arith(rhs, {})
                    if rv is not _RUNTIME_SCALAR and float(rv) in (0.0, 1.0):
                        truth = (op == '==') == (float(rv) != 0.0)
                        return self.eval_alias(alias, truth, visited | {v0})

        for v in vars_canon:
            if (
                not _LOD_TIER_VAR_RE.fullmatch(v)
                and _is_runtime_guard_var(v, self.aliases, self.domains)
            ):
                return (_KIND_GUARD, [])

        # Steady-state fold for comparisons against per-frame ``$var = time``
        # aliases (``$v117 > $v127`` animation-in-progress checks).  Render-pass
        # guards must stay TRUE at runtime, but wall-clock time grows without
        # bound, so once the trigger animation finishes these comparisons settle
        # to a constant.  Folding them keeps the remaining switch algebra (e.g.
        # ``($v108 == 2 || $v151 > $v127)``) expressible instead of poisoning
        # the whole predicate into a always-true guard.
        if op is not None and self.time_cf and rhs is not None:
            lhs_vars: list[str] = []
            _collect_ast_vars(lhs, lhs_vars)
            rhs_vars: list[str] = []
            _collect_ast_vars(rhs, rhs_vars)

            def _is_time_side(vs: list[str]) -> bool:
                return any(
                    v.casefold() == 'time'
                    or self.resolve_var(v).casefold() in self.time_cf
                    or v.casefold() in self.time_cf
                    for v in vs
                )

            lt = _is_time_side(lhs_vars)
            rt = _is_time_side(rhs_vars)
            if lt != rt:
                inf = float('inf')
                ok = _compare_scalars(
                    op,
                    inf if lt else 0.0,
                    inf if rt else 0.0,
                )
                return (_KIND_TRUE, [{}]) if ok else (_KIND_FALSE, [])

        switch_vars: list[str] = []
        static_env: dict[str, float] = {}
        for raw_v, canon_v in zip(raw_vars, vars_canon):
            if canon_v in self.domains:
                if canon_v not in switch_vars:
                    switch_vars.append(canon_v)
            elif self.is_static_var(canon_v):
                static_env[raw_v] = self.defaults[canon_v]
            else:
                return (_KIND_GUARD, [])

        raw_by_canon: dict[str, list[str]] = {}
        for raw_v, canon_v in zip(raw_vars, vars_canon):
            if canon_v in self.domains:
                raw_by_canon.setdefault(canon_v, []).append(raw_v)

        if not switch_vars:
            lv = _eval_arith(lhs, static_env)
            if lv is _RUNTIME_SCALAR:
                return (_KIND_GUARD, [])
            if op is None:
                ok = float(lv) != 0.0
            else:
                assert rhs is not None
                rv = _eval_arith(rhs, static_env)
                if rv is _RUNTIME_SCALAR:
                    return (_KIND_GUARD, [])
                ok = _compare_scalars(op, float(lv), float(rv))
            return (_KIND_TRUE, [{}]) if ok else (_KIND_FALSE, [])

        # Exact finite-domain evaluation over referenced switch variables.
        if len(switch_vars) == 1:
            sv = switch_vars[0]
            dom = self.domains[sv]
            allowed: set[int] = set()
            saw_runtime = False
            for st in dom:
                env = dict(static_env)
                sval = self.scalar_for_state(sv, st)
                for rv_name in raw_by_canon[sv]:
                    env[rv_name] = sval
                lv = _eval_arith(lhs, env)
                if lv is _RUNTIME_SCALAR:
                    saw_runtime = True
                    break
                if op is None:
                    ok = float(lv) != 0.0
                else:
                    assert rhs is not None
                    rv = _eval_arith(rhs, env)
                    if rv is _RUNTIME_SCALAR:
                        saw_runtime = True
                        break
                    ok = _compare_scalars(op, float(lv), float(rv))
                if ok:
                    allowed.add(st)
            if saw_runtime:
                return (_KIND_GUARD, [])
            return self.restrict_var(sv, allowed)

        # Multi-variable relational atom (e.g. `$a == $b`).
        dom_lists = [self.domains[sv] for sv in switch_vars]
        boxes: list[Box] = []
        for combo in itertools.product(*dom_lists):
            env = dict(static_env)
            for sv, st in zip(switch_vars, combo):
                sval = self.scalar_for_state(sv, st)
                for rv_name in raw_by_canon[sv]:
                    env[rv_name] = sval
            lv = _eval_arith(lhs, env)
            if lv is _RUNTIME_SCALAR:
                return (_KIND_GUARD, [])
            if op is None:
                ok = float(lv) != 0.0
            else:
                assert rhs is not None
                rv = _eval_arith(rhs, env)
                if rv is _RUNTIME_SCALAR:
                    return (_KIND_GUARD, [])
                ok = _compare_scalars(op, float(lv), float(rv))
            if ok:
                b = _canonicalize_box(
                    {sv: (st,) for sv, st in zip(switch_vars, combo)},
                    self.domains,
                )
                if b is not None:
                    boxes = or_condition_boxes(boxes, [b], self.domains)
        if not boxes:
            return (_KIND_FALSE, [])
        if boxes == [{}]:
            return (_KIND_TRUE, [{}])
        return (_KIND_BOXES, boxes)

    def eval_node(
        self,
        node: tuple[Any, ...],
        visited: frozenset[str] = frozenset(),
    ) -> tuple[str, list[Box]]:
        kind = node[0]
        if kind == 'or':
            return self.disjunct(
                self.eval_node(node[1], visited),
                self.eval_node(node[2], visited),
            )
        if kind == 'and':
            return self.conjunct(
                self.eval_node(node[1], visited),
                self.eval_node(node[2], visited),
            )
        if kind == 'not':
            return self.negate(self.eval_node(node[1], visited))
        if kind == 'cmp':
            return self.eval_predicate(node[1], node[2], node[3], visited)
        if kind == 'truthy':
            return self.eval_predicate(None, node[1], None, visited)
        return (_KIND_GUARD, [])


def disjoint_condition_boxes(
    text: str | None,
    switch_domains: Mapping[str, Sequence[int]] | None,
    defaults: Mapping[str, int | float] | None = None,
    dynamic: Iterable[str] | None = None,
    toggle_aliases: Mapping[str, Any] | None = None,
    *,
    persist_variables: Iterable[str] | None = None,
    float_switch_domains: Mapping[str, Sequence[float]] | None = None,
    time_variables: Iterable[str] | None = None,
) -> list[Box] | None:
    """Solve ``text`` into pairwise-disjoint Cartesian switch-state boxes.

    Returns ``None`` when unconstrained by switch variables (unconditional or
    runtime-guard-only), ``[]`` (``FALSE``) when unsatisfiable, or a list of
    pairwise-disjoint ``{variable: sorted_tuple_of_allowed_states}`` boxes.
    """
    cleaned = strip_outer_parens(text or '')
    if not cleaned:
        return None
    ast = _parse_boolean_ast(cleaned)
    if ast is None:
        return None
    ctx = _EvalContext(
        switch_domains=switch_domains or {},
        defaults=defaults or {},
        dynamic=set(dynamic or ()),
        toggle_aliases=toggle_aliases or {},
        persist_variables=set(persist_variables or ()),
        float_switch_domains=float_switch_domains or {},
        time_variables=set(time_variables or ()),
    )
    kind, boxes = ctx.eval_node(ast)
    if kind in (_KIND_TRUE, _KIND_GUARD):
        return None
    if kind == _KIND_FALSE:
        return FALSE
    return boxes


def condition_alternatives(
    text: str | None,
    switch_domains: Mapping[str, Sequence[int]] | None,
    defaults: Mapping[str, int | float] | None = None,
    dynamic: Iterable[str] | None = None,
    toggle_aliases: Mapping[str, Any] | None = None,
    *,
    compact_boxes: bool = False,
    persist_variables: Iterable[str] | None = None,
    float_switch_domains: Mapping[str, Sequence[float]] | None = None,
    time_variables: Iterable[str] | None = None,
) -> list[list[tuple[str, Any]]] | None:
    """Translate an EFMI visibility condition into mutually exclusive DNF terms.

    When ``compact_boxes=False`` (default), each alternative is a sorted list
    of ``(variable, int_value)`` pairs.  When ``compact_boxes=True``, multi-state
    Cartesian slices stay grouped as ``(variable, tuple_of_ints)`` so a single
    EFF Part can cover ``($x == 0 || $x == 2) && ($y == 1)`` without mesh
    duplication.
    """
    boxes = disjoint_condition_boxes(
        text,
        switch_domains,
        defaults=defaults,
        dynamic=dynamic,
        toggle_aliases=toggle_aliases,
        persist_variables=persist_variables,
        float_switch_domains=float_switch_domains,
        time_variables=time_variables,
    )
    if boxes is None:
        return None
    if boxes == FALSE:
        return FALSE
    if compact_boxes:
        return [
            [
                (var, vals[0] if len(vals) == 1 else vals)
                for var, vals in sorted(box.items())
            ]
            for box in boxes
        ]
    expanded: list[list[tuple[str, int]]] = []
    for box in boxes:
        items = sorted(box.items())
        vars_ordered = [v for v, _ in items]
        val_lists = [vals for _, vals in items]
        for combo in itertools.product(*val_lists):
            alt = list(zip(vars_ordered, combo))
            if alt not in expanded:
                expanded.append(alt)
    return expanded


def switch_condition_alternatives(
    obj: Mapping[str, Any],
    toggle_aliases: Mapping[str, Any] | None,
    switch_domains: Mapping[str, Sequence[int]] | None = None,
    defaults: Mapping[str, int | float] | None = None,
    dynamic: Iterable[str] | None = None,
    *,
    compact_boxes: bool = False,
    persist_variables: Iterable[str] | None = None,
    float_switch_domains: Mapping[str, Sequence[float]] | None = None,
    time_variables: Iterable[str] | None = None,
) -> list[list[tuple[str, Any]]] | None:
    """Return mutually exclusive switch requirements for one reconstructed object."""
    text = str(obj.get('efmi_conditions', '')).strip()
    if not text:
        return None
    return condition_alternatives(
        text,
        switch_domains or {},
        defaults=defaults or {},
        dynamic=dynamic or (),
        toggle_aliases=toggle_aliases or {},
        compact_boxes=compact_boxes,
        persist_variables=persist_variables,
        float_switch_domains=float_switch_domains,
        time_variables=time_variables,
    )


def _is_non_user_guard(
    expr: str,
    toggle_aliases: Mapping[str, Any],
    key_swaps: Mapping[str, Any] | None = None,
) -> bool:
    low = expr.strip().lower()
    if not low:
        return True
    render_flag = re.fullmatch(
        r'!?\(?\s*(\$[\\\w]+)(?:\s*(?:==\s*[01]|!=\s*0))?\s*\)?',
        expr.strip(),
    )
    if render_flag:
        var = render_flag[1]
        if toggle_aliases.get(var) == ['draw_type']:
            return True
        if _is_efmi_framework_guard_var(var, key_swaps):
            return True
    if re.fullmatch(
        r'\$\\efmiv\d+\\enable_mods|\$\\efmiv\d+\\version\s*>=\s*\d+(?:\.\d+)?',
        low,
    ):
        return True
    if re.fullmatch(
        r'\(\s*draw_type\s*==\s*\d+(?:\s*\|\|\s*draw_type\s*==\s*\d+)*\s*\)',
        low,
    ):
        return True
    guard = re.fullmatch(r'\(?\s*(\$[\\\w]+)\s*==\s*[01]\s*\)?', expr.strip())
    if guard and toggle_aliases.get(guard[1]) == ['shader_pass']:
        return True
    if '\\efmittl\\' in low or '$ttl_' in low:
        return True
    if re.search(
        r'(?:\bvs\b|\bps\b|\$pass\b|\$slot_pass\b|\$slot_active\b|'
        r'\$efmi_guard_\w+_pass\b|\$velo_\w+_pass\b|\$lod_level\b|\$mesh_lod\b)',
        low,
    ):
        return True
    return False


def simple_swapkey_condition(
    obj: Mapping[str, Any],
    toggle_aliases: Mapping[str, Any],
    key_swaps: Mapping[str, Any] | None = None,
) -> tuple[str, int | tuple[int, ...]] | None:
    """Extract a single-variable switch constraint when representable."""
    text = str(obj.get('efmi_conditions', '')).strip()
    if not text:
        return None
    parts = [p.strip() for p in split_top_level(text, '&&') if p.strip()]
    user_parts = [
        p for p in parts if not _is_non_user_guard(p, toggle_aliases, key_swaps)
    ]
    if len(user_parts) != 1:
        return None
    expr = user_parts[0].strip()
    neg = False
    while True:
        if expr.startswith('!') and len(expr) > 1 and expr[1:].lstrip().startswith('('):
            sub = expr[1:].lstrip()
            if _matching_close(sub, 0) == len(sub) - 1:
                neg = not neg
                expr = sub[1:-1].strip()
                continue
        stripped = strip_outer_parens(expr)
        if stripped != expr:
            expr = stripped
            continue
        break
    if '||' in expr:
        or_terms = split_top_level(expr, '||')
        alternatives = [
            re.fullmatch(r'\(?\s*(\$[\\\w]+)\s*==\s*(-?\d+)\s*\)?', term.strip())
            for term in or_terms
        ]
        if all(alternatives):
            var = alternatives[0][1]  # type: ignore[index]
            if (
                all(term[1].casefold() == var.casefold() for term in alternatives if term)
                and not _RUNTIME_NON_TOGGLE_RE.fullmatch(var)
            ):
                chosen = sorted({int(term[2]) for term in alternatives if term})
                if not neg:
                    return var, tuple(chosen)
                domain = (key_swaps or {}).get(var, {}).get('values', ())
                if domain:
                    comp = tuple(int(v) for v in domain if int(v) not in chosen)
                    return (var, comp) if comp else None
                return None
    m = re.fullmatch(r'(\$[\\\w]+)\s*(==|!=|<=|>=|<|>)\s*(-?\d+)', expr)
    if m:
        var, op, val = m.group(1), m.group(2), int(m.group(3))
        if _RUNTIME_NON_TOGGLE_RE.fullmatch(var):
            return None
        alias = toggle_aliases.get(var)
        if alias and len(alias) == 3 and op in ('==', '!=') and val in (0, 1):
            source, visible, states = alias
            enabled = bool(val) ^ (op == '!=') ^ neg
            return source, tuple(
                state for state in states if (state in visible) == enabled
            )
        if op in ('==', '!='):
            if (op == '==' and not neg) or (op == '!=' and neg):
                return var, val
            domain = (key_swaps or {}).get(var, {}).get('values', ())
            if domain:
                return var, tuple(int(value) for value in domain if int(value) != val)
            if val in (0, 1):
                return var, (1 - val)
            return None
        domain = (key_swaps or {}).get(var, {}).get('values', ())
        if domain:
            matched = [
                int(v)
                for v in domain
                if _compare_scalars(op, float(v), float(val)) != neg
            ]
            if matched:
                return var, matched[0] if len(matched) == 1 else tuple(matched)
        return None
    m_bool = re.fullmatch(r'(!)?\s*(\$[\\\w]+)', expr)
    if m_bool:
        is_neg = bool(m_bool.group(1)) ^ neg
        var = m_bool.group(2)
        if _RUNTIME_NON_TOGGLE_RE.fullmatch(var):
            return None
        if var in toggle_aliases:
            alias = toggle_aliases[var]
            if alias == []:
                return None
            if isinstance(alias, (list, tuple)) and len(alias) == 3:
                variable, visible, domain = alias
                values = tuple(
                    value for value in domain if (value in visible) != is_neg
                )
                return str(variable), values
            if isinstance(alias, (list, tuple)) and len(alias) == 2 and alias[0] == 'expr':
                if is_neg:
                    return None
                sub = strip_outer_parens(str(alias[1]))
                m_cmp = re.fullmatch(r'\s*(\$[\\\w]+)\s*==\s*(-?\d+)\s*', sub)
                if m_cmp:
                    return m_cmp.group(1), int(m_cmp.group(2))
                return None
            if not is_neg and isinstance(alias, (list, tuple)) and len(alias) == 2:
                if isinstance(alias[1], (list, tuple, set)):
                    return str(alias[0]), tuple(int(v) for v in alias[1])
                return str(alias[0]), int(alias[1])
        return var, (0 if is_neg else 1)
    return None


def draw_switch_conditions(
    obj: Mapping[str, Any],
    toggle_aliases: Mapping[str, Any],
    key_swaps: Mapping[str, Any] | None = None,
) -> list[tuple[str, Any]]:
    """Recognize a conjunction of independent, parenthesized switch predicates."""
    text = strip_outer_parens(str(obj.get('efmi_conditions', '')).strip())
    if not text:
        return []
    top_or = split_top_level(text, '||')
    if len(top_or) > 1:
        single_or = simple_swapkey_condition(obj, toggle_aliases, key_swaps)
        return [single_or] if single_or else []

    joined: list[tuple[str, Any]] = []
    remaining: list[str] = []
    for term in split_top_level(text, '&&'):
        stripped_term = strip_outer_parens(term)
        match = re.fullmatch(r'\s*(\$[\\\w]+)(?:\s*==\s*1)?\s*', stripped_term)
        alias = toggle_aliases.get(match[1]) if match else None
        if alias and alias[0] == 'joint':
            joined.extend((name, tuple(values)) for name, values, _ in alias[1])
        else:
            remaining.append(term)
    if joined:
        user_remaining = [
            t
            for t in remaining
            if t.strip() and not _is_non_user_guard(t.strip(), toggle_aliases, key_swaps)
        ]
        if not user_remaining:
            return joined
        other = draw_switch_conditions(
            {'efmi_conditions': combine_conditions(user_remaining)},
            toggle_aliases,
            key_swaps,
        )
        return joined + other if other else []
    single = simple_swapkey_condition(obj, toggle_aliases, key_swaps)
    if single:
        return [single]
    terms = [
        t.strip()
        for t in split_top_level(text, '&&')
        if t.strip() and not _is_non_user_guard(t.strip(), toggle_aliases, key_swaps)
    ]
    if len(terms) < 2:
        return []
    result: list[tuple[str, Any]] = []
    for term in terms:
        if term.count('(') != term.count(')'):
            return []
        condition = simple_swapkey_condition(
            {'efmi_conditions': term}, toggle_aliases, key_swaps
        )
        if not condition:
            return []
        result.append(condition)
    return result


def _is_static_component_wrapper(
    var_name: str,
    objs_for_var: Sequence[Any],
    comp_obj_counts: Mapping[int, int],
    key_swaps: Mapping[str, Any],
) -> bool:
    if var_name in key_swaps:
        return False
    if _is_efmi_framework_guard_var(var_name, key_swaps):
        return True
    low = var_name.lower()
    if low.endswith('_velo_sync'):
        return True
    if re.fullmatch(
        r'\$draw_(?:component_|c)\d+_(?:component_\d+_)?[0-9a-f]{8}(?:_\d{3})?',
        low,
    ):
        if (
            len(objs_for_var) == 1
            and comp_obj_counts.get(int(objs_for_var[0]['efmi_component']), 0)
            <= 1
        ):
            return True
    return False


__all__ = [
    'Box',
    'FALSE',
    '_is_efmi_framework_guard_var',
    '_is_non_user_guard',
    '_is_static_component_wrapper',
    'and_condition_boxes',
    'combine_conditions',
    'condition_alternatives',
    'disjoint_condition_boxes',
    'draw_switch_conditions',
    'eval_scalar_expression',
    'not_condition_boxes',
    'or_condition_boxes',
    'simple_swapkey_condition',
    'split_top_level',
    'strip_outer_parens',
    'subtract_condition_boxes',
    'switch_condition_alternatives',
]
