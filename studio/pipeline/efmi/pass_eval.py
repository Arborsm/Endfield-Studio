"""Unified render-pass partial evaluator for EFMI / 3DMigoto CommandLists.

Every EFMI ``[CommandList_Draw_Component*]`` runs once per GPU render pass with
different runtime state (shadow cast ``vs == 200``, depth prepass ``201``, main
character colour pass ``202``, outline pass ``203``, aux ``204/205``, or LOD1+
``$lod_detected == 1``).  EFF exports reconstruct only the primary LOD0 colour
pass.

Instead of executing every render pass into one shared mutable state and
cleaning up leaks afterwards with scattered regex filters, this module provides
a single three-valued partial evaluator (``True`` / ``False`` / ``None`` =
symbolic) over a finite-set abstract value domain:

* Concrete pass facts (``PassContext``) and variable assignments (including
  variable-to-variable copies such as ``$efmi_guard_245997_pass = $slot_pass``
  and pure pass-classifier helpers such as ``CommandListResolvePass``) are
  propagated forward.
* Unreachable render-pass branches (shadow, depth, outline-only, LOD1+) evaluate
  to ``False`` at ``if``/``elif``/``else`` entry and are never entered.
* Always-true pass guards (e.g. ``$slot_pass == 202 || $slot_pass == 203``,
  ``$lod_detected == 0``, ``o0 !== null``) evaluate to ``True`` and are stripped
  cleanly from residual draw conditions.
* User switches, persisted settings, float sliders, and counters stay symbolic
  (``None``) so every reachable user variant is explored accurately.
"""
from __future__ import annotations

import ast
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
import re
from typing import Any

from studio.pipeline.efmi.visibility import is_runtime_scope_variable

#: Finite set of possible numeric values for an abstract variable, or ``None``
#: for Top (unknown / symbolic).
AbstractVal = frozenset[int | float] | None

_MAX_ABSTRACT_SET = 8
_ENDFIELD_PASS_CODES = frozenset({200, 201, 202, 203, 204, 205})
_LOD_VAR_NAMES = frozenset({'$lod_level', '$lod_detected', '$mesh_lod'})
_VAR_TOKEN_RE = re.compile(r'\$[\\\w]+')
_PASS_VAR_LEAF_RE = re.compile(r'^\$(?:slot_pass|efmi_guard_\w+_pass|velo_\w+_pass|pass)$', re.IGNORECASE)
_ASSIGN_LINE_RE = re.compile(
    r'^(?:local\s+)?(\$[\\\w]+)\s*=(?!=)\s*(.+?)\s*$', re.IGNORECASE
)
_D16_GUARD_RE = re.compile(
    r'[A-Za-z0-9_.\[\]]+->Format\s*(==|!=)\s*DXGI_FORMAT_D16_UNORM\b',
    re.IGNORECASE,
)
_O0_NULL_RE = re.compile(r'\bo0\s*(===|!==|==|!=)\s*null\b', re.IGNORECASE)
_RT_SQUARE_RE = re.compile(
    r'\brt_width\s*(==|!=)\s*rt_height\b', re.IGNORECASE
)
_DRAW_TYPE_RE = re.compile(r'\bDRAW_TYPE\b', re.IGNORECASE)
_TRIPLE_EQ_RE = re.compile(r'===')
_TRIPLE_NE_RE = re.compile(r'!==')
_MEMBER_CALL_RE = re.compile(
    r'[A-Za-z0-9_\\.\[\]]+->[A-Za-z0-9_]+(?:\([^()]*\))?'
)
_PURE_HELPER_FORBIDDEN_RE = re.compile(
    r'^(?:draw(?:indexed|indexedinstanced|auto)?|ib|vb\d+|ps-t\S*|cs-\S*|vs-\S*|'
    r'o\d+|om\S*|blend\S*|cull|topology|handling|this|resource\S*\s*=)\b',
    re.IGNORECASE,
)


@dataclass(frozen=True)
class PassContext:
    """Concrete GPU render-pass environment for partial evaluation."""

    vs_pass: int = 202
    lod_level: int = 0
    draw_type: int = 4
    has_color_target: bool = True


MAIN_COLOR_PASS = PassContext(
    vs_pass=202, lod_level=0, draw_type=4, has_color_target=True
)


def _norm_var(name: str) -> str:
    s = str(name or '').strip()
    if not s:
        return ''
    return (s if s.startswith('$') else '$' + s).casefold()


def _leaf_var(name: str) -> str:
    s = str(name or '').strip()
    if not s:
        return ''
    if '\\' in s:
        s = '$' + s.rsplit('\\', 1)[-1].lstrip('$')
    elif not s.startswith('$'):
        s = '$' + s
    return s.casefold()


def _is_pass_classifier_var(name: str) -> bool:
    leaf = _leaf_var(name)
    return bool(_PASS_VAR_LEAF_RE.fullmatch(leaf))


def _join_val(a: AbstractVal, b: AbstractVal) -> AbstractVal:
    if a is None or b is None:
        return None
    merged = a | b
    return None if len(merged) > _MAX_ABSTRACT_SET else merged


def _strip_parens(text: str) -> str:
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


def _parse_expr_ast(expr: str, pass_ctx: PassContext) -> tuple[ast.AST | None, dict[str, str]]:
    """Rewrite a 3DMigoto boolean/numeric expression into a Python AST."""
    text = str(expr or '').strip()
    if not text:
        return None, {}

    var_table: dict[str, str] = {}

    def _tok(raw: str) -> str:
        t = f'__pe_v{len(var_table)}__'
        var_table[t] = raw
        return t

    # 1. Replace render-target / depth-format atoms before generic member stripping.
    def _rep_o0(m: re.Match[str]) -> str:
        is_eq = m.group(1) in ('===', '==')
        val = (not pass_ctx.has_color_target) if is_eq else pass_ctx.has_color_target
        return 'True' if val else 'False'

    def _rep_rt(m: re.Match[str]) -> str:
        is_eq = m.group(1) == '=='
        val = (not pass_ctx.has_color_target) if is_eq else pass_ctx.has_color_target
        return 'True' if val else 'False'

    def _rep_d16(m: re.Match[str]) -> str:
        is_eq = m.group(1) == '=='
        val = (not pass_ctx.has_color_target) if is_eq else pass_ctx.has_color_target
        return 'True' if val else 'False'

    src = _O0_NULL_RE.sub(_rep_o0, text)
    src = _RT_SQUARE_RE.sub(_rep_rt, src)
    src = _D16_GUARD_RE.sub(_rep_d16, src)
    src = _DRAW_TYPE_RE.sub(str(pass_ctx.draw_type), src)

    # 2. Replace opaque D3D runtime probes (`ps-t17->Format`, `ps->cb_size(5)`,
    #    `ResourceX->...`) with opaque symbolic tokens so surrounding `&&`/`||`
    #    short-circuit cleanly.
    src = _MEMBER_CALL_RE.sub(lambda m: _tok('__opaque__'), src)

    # 3. Replace `$var` (including namespaced `$\NS\var`) with safe identifiers.
    src = _VAR_TOKEN_RE.sub(lambda m: _tok(m.group(0)), src)

    # 4. Normalize 3DMigoto operators to Python syntax.
    src = _TRIPLE_EQ_RE.sub('==', src)
    src = _TRIPLE_NE_RE.sub('!=', src)
    src = src.replace('&&', ' and ').replace('||', ' or ')
    src = re.sub(r'(?<![=!<>])!(?!=)', ' not ', src)

    try:
        tree = ast.parse(src.strip(), mode='eval')
    except SyntaxError:
        return None, {}
    return tree, var_table


def _apply_cmp(op: ast.cmpop, left: int | float, right: int | float) -> bool | None:
    if isinstance(op, ast.Eq):
        return left == right
    if isinstance(op, ast.NotEq):
        return left != right
    if isinstance(op, ast.Lt):
        return left < right
    if isinstance(op, ast.LtE):
        return left <= right
    if isinstance(op, ast.Gt):
        return left > right
    if isinstance(op, ast.GtE):
        return left >= right
    return None


@dataclass
class _BranchFrame:
    parent_active: bool
    active: bool
    definitely_taken: bool
    saved_env: dict[str, AbstractVal]
    saved_proven: set[str]
    arm_envs: list[dict[str, AbstractVal]] = field(default_factory=list)
    taken_env: dict[str, AbstractVal] | None = None
    taken_proven: set[str] | None = None
    saw_else: bool = False
    has_symbolic_arm: bool = False


class PassPartialEvaluator:
    """Branch-aware finite-set partial evaluator for EFMI CommandLists."""

    def __init__(
        self,
        *,
        pass_ctx: PassContext = MAIN_COLOR_PASS,
        defaults: Mapping[str, int | float] | None = None,
        symbolic_vars: Iterable[str] | None = None,
        dynamic_vars: Iterable[str] | None = None,
        counter_vars: Iterable[str] | None = None,
        initial_vars: Mapping[str, int | float] | None = None,
        proven_vars: Iterable[str] | None = None,
    ) -> None:
        self.pass_ctx = pass_ctx
        self.symbolic_cf: set[str] = set()
        for v in symbolic_vars or ():
            nv = _norm_var(v)
            if nv:
                self.symbolic_cf.add(nv)
                self.symbolic_cf.add(_leaf_var(v))
        self.counter_cf: set[str] = set()
        for v in counter_vars or ():
            nv = _norm_var(v)
            if nv:
                self.counter_cf.add(nv)
                self.counter_cf.add(_leaf_var(v))
        self.dynamic_cf: set[str] = set()
        for v in dynamic_vars or ():
            nv = _norm_var(v)
            if nv:
                self.dynamic_cf.add(nv)
                self.dynamic_cf.add(_leaf_var(v))

        self.defaults_cf: dict[str, int | float] = {}
        for k, val in (defaults or {}).items():
            if not isinstance(val, (int, float)):
                continue
            nk = _norm_var(k)
            lk = _leaf_var(k)
            if is_runtime_scope_variable(nk) or is_runtime_scope_variable(lk):
                continue
            if nk in self.counter_cf or lk in self.counter_cf:
                continue
            is_dyn = nk in self.dynamic_cf or lk in self.dynamic_cf
            if not is_dyn and (nk in self.symbolic_cf or lk in self.symbolic_cf):
                continue
            self.defaults_cf[nk] = val
            self.defaults_cf.setdefault(lk, val)

        self.env: dict[str, AbstractVal] = {}
        self.proven: set[str] = set()
        for k, val in (initial_vars or {}).items():
            if not isinstance(val, (int, float)):
                continue
            nk = _norm_var(k)
            lk = _leaf_var(k)
            if is_runtime_scope_variable(nk) or is_runtime_scope_variable(lk):
                continue
            is_prov = k in (proven_vars or ()) or nk in (proven_vars or ())
            if not is_prov and (
                nk in self.symbolic_cf
                or lk in self.symbolic_cf
                or nk in self.dynamic_cf
                or lk in self.dynamic_cf
            ):
                # Assigned in a conditional/closed caller arm: value at entry
                # is unknown (Top), so do not fall back to the static default.
                self.env[nk] = None
                if lk != nk:
                    self.env[lk] = None
                continue
            self.env[nk] = frozenset({val})
            if is_prov:
                self.proven.add(nk)
                self.env[lk] = frozenset({val})
                self.proven.add(lk)
            else:
                self.env.setdefault(lk, frozenset({val}))

        self._frames: list[_BranchFrame] = []

    @property
    def is_active(self) -> bool:
        return all(fr.active for fr in self._frames)

    def _lookup_var(self, raw_var: str) -> tuple[AbstractVal, bool]:
        """Return ``(abstract_val, is_unassigned_pass_classifier)``."""
        nk = _norm_var(raw_var)
        lk = _leaf_var(raw_var)
        if nk in _LOD_VAR_NAMES or lk in _LOD_VAR_NAMES:
            return frozenset({self.pass_ctx.lod_level}), False
        if nk in self.env:
            val = self.env[nk]
            # A pass classifier explicitly set to 0 before ResolvePass hasn't
            # classified yet; once ResolvePass runs it holds `{202}`.
            if val == frozenset({0}) and _is_pass_classifier_var(raw_var):
                return None, True
            return val, False
        if lk in self.env:
            val = self.env[lk]
            if val == frozenset({0}) and _is_pass_classifier_var(raw_var):
                return None, True
            return val, False
        if _is_pass_classifier_var(raw_var):
            return None, True
        if is_runtime_scope_variable(nk) or is_runtime_scope_variable(lk):
            return None, False
        if nk in self.defaults_cf:
            return frozenset({self.defaults_cf[nk]}), False
        if lk in self.defaults_cf:
            return frozenset({self.defaults_cf[lk]}), False
        return None, False

    def _eval_node_value(
        self, node: ast.AST, var_table: dict[str, str]
    ) -> tuple[AbstractVal, bool]:
        """Evaluate AST node to ``(AbstractVal, is_pass_sentinel)``."""
        if isinstance(node, ast.Expression):
            return self._eval_node_value(node.body, var_table)
        if isinstance(node, ast.Constant):
            if isinstance(node.value, bool):
                return frozenset({1 if node.value else 0}), False
            if isinstance(node.value, (int, float)):
                return frozenset({node.value}), False
            return None, False
        if isinstance(node, ast.Name):
            raw = var_table.get(node.id)
            if raw is None:
                if node.id.lower() == 'vs':
                    return None, True
                return None, False
            if raw == '__opaque__':
                return None, False
            return self._lookup_var(raw)
        if isinstance(node, ast.UnaryOp):
            val, _ = self._eval_node_value(node.operand, var_table)
            if val is None:
                return None, False
            if isinstance(node.op, ast.USub):
                return frozenset({-x for x in val}), False
            if isinstance(node.op, ast.UAdd):
                return val, False
            if isinstance(node.op, ast.Not):
                return frozenset({0 if x else 1 for x in val}), False
            return None, False
        if isinstance(node, ast.BinOp):
            lv, _ = self._eval_node_value(node.left, var_table)
            rv, _ = self._eval_node_value(node.right, var_table)
            if lv is None or rv is None:
                return None, False
            out: set[int | float] = set()
            for a in lv:
                for b in rv:
                    try:
                        if isinstance(node.op, ast.Add):
                            out.add(a + b)
                        elif isinstance(node.op, ast.Sub):
                            out.add(a - b)
                        elif isinstance(node.op, ast.Mult):
                            out.add(a * b)
                        elif isinstance(node.op, ast.Div):
                            if b == 0:
                                return None, False
                            out.add(a / b)
                        elif isinstance(node.op, ast.FloorDiv):
                            if b == 0:
                                return None, False
                            out.add(a // b)
                        elif isinstance(node.op, ast.Mod):
                            if b == 0:
                                return None, False
                            out.add(a % b)
                        else:
                            return None, False
                    except ZeroDivisionError:
                        return None, False
                    if len(out) > _MAX_ABSTRACT_SET:
                        return None, False
            return frozenset(out), False
        return None, False

    def _eval_node_bool(
        self, node: ast.AST, var_table: dict[str, str]
    ) -> bool | None:
        if isinstance(node, ast.Expression):
            return self._eval_node_bool(node.body, var_table)
        if isinstance(node, ast.Constant):
            if isinstance(node.value, (bool, int, float)):
                return bool(node.value)
            return None
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            inner = self._eval_node_bool(node.operand, var_table)
            return None if inner is None else (not inner)
        if isinstance(node, ast.BoolOp):
            vals = [self._eval_node_bool(v, var_table) for v in node.values]
            if isinstance(node.op, ast.And):
                if any(v is False for v in vals):
                    return False
                return True if all(v is True for v in vals) else None
            if any(v is True for v in vals):
                return True
            return False if all(v is False for v in vals) else None
        if isinstance(node, ast.Compare):
            lv, l_pass = self._eval_node_value(node.left, var_table)
            verdicts: list[bool | None] = []
            for op, comp in zip(node.ops, node.comparators):
                rv, r_pass = self._eval_node_value(comp, var_table)
                # Resolve `vs == 202` / unassigned `$slot_pass == 203` ONLY
                # when compared against Endfield pass classifier codes 200..205.
                eff_l, eff_r = lv, rv
                if (
                    eff_l is None
                    and l_pass
                    and eff_r is not None
                    and all(v in _ENDFIELD_PASS_CODES for v in eff_r)
                ):
                    eff_l = frozenset({self.pass_ctx.vs_pass})
                if (
                    eff_r is None
                    and r_pass
                    and eff_l is not None
                    and all(v in _ENDFIELD_PASS_CODES for v in eff_l)
                ):
                    eff_r = frozenset({self.pass_ctx.vs_pass})
                if eff_l is None or eff_r is None:
                    verdicts.append(None)
                else:
                    results = [_apply_cmp(op, a, b) for a in eff_l for b in eff_r]
                    if any(r is None for r in results):
                        verdicts.append(None)
                    elif all(results):
                        verdicts.append(True)
                    elif not any(results):
                        verdicts.append(False)
                    else:
                        verdicts.append(None)
                lv, l_pass = rv, r_pass
            if any(v is False for v in verdicts):
                return False
            return True if all(v is True for v in verdicts) else None
        val, _ = self._eval_node_value(node, var_table)
        if val is None:
            return None
        truths = [bool(x) for x in val]
        if all(truths):
            return True
        if not any(truths):
            return False
        return None

    def eval_condition(self, expr: str) -> bool | None:
        """Three-valued evaluation of ``expr`` under the current pass & env."""
        tree, var_table = _parse_expr_ast(expr, self.pass_ctx)
        if tree is None:
            return None
        return self._eval_node_bool(tree, var_table)

    def eval_value(self, expr: str) -> AbstractVal:
        """Evaluate a numeric RHS expression into a finite abstract set or None."""
        tree, var_table = _parse_expr_ast(expr, self.pass_ctx)
        if tree is None:
            return None
        val, _ = self._eval_node_value(tree, var_table)
        return val

    def simplify_condition(self, expr: str) -> tuple[bool | None, str]:
        """Evaluate ``expr`` and strip always-true pass-constant conjuncts.

        Returns ``(verdict, residual_expr)``:
        - ``(True, '')``  -> always true in this pass (drop condition)
        - ``(False, '')`` -> dead branch in this pass
        - ``(None, residual)`` -> symbolic condition with concrete-true terms removed
        """
        verdict = self.eval_condition(expr)
        if verdict is True:
            return True, ''
        if verdict is False:
            return False, ''
        stripped = _strip_parens(expr)
        if stripped.startswith('!') and not stripped.startswith('!='):
            inner_raw = stripped[1:].strip()
            if inner_raw.startswith('(') and _strip_parens(inner_raw) != inner_raw:
                iv, ires = self.simplify_condition(_strip_parens(inner_raw))
                if iv is True:
                    return False, ''
                if iv is False:
                    return True, ''
                if ires:
                    return None, f'!({ires})'
        or_terms = _split_top_or(stripped)
        if len(or_terms) > 1:
            kept_or: list[str] = []
            for term in or_terms:
                tv, tres = self.simplify_condition(term)
                if tv is True:
                    return True, ''
                if tv is False:
                    continue
                if tres:
                    kept_or.append(tres)
            if not kept_or:
                return False, ''
            return None, ' || '.join(kept_or)
        terms = _split_top_and(stripped)
        if len(terms) <= 1:
            return None, str(expr).strip()
        # Preserve `vs == 202` when paired with a `ps == ...` shader-variant
        # probe so `drop_shader_variant_draws` sees the exact shader-pair guard.
        has_ps_probe = any(
            re.search(r'\bps\s*[!=]=', t, re.IGNORECASE) for t in terms
        )
        kept: list[str] = []
        for term in terms:
            if has_ps_probe and re.fullmatch(
                r'\bvs\s*==\s*202\b', _strip_parens(term), re.IGNORECASE
            ):
                kept.append(term)
                continue
            tv, tres = self.simplify_condition(term)
            if tv is False:
                return False, ''
            if tv is True:
                continue
            if tres:
                if len(_split_top_or(tres)) > 1:
                    tres = f'({tres})'
                kept.append(tres)
        if not kept:
            return True, ''
        return None, ' && '.join(kept)

    def assign_line(self, code: str) -> bool:
        """Process ``[local] $var = <expr>`` if active. Returns True if matched."""
        m = _ASSIGN_LINE_RE.match(code)
        if not m:
            return False
        if not self.is_active:
            return True
        raw_var = m.group(1)
        rhs = m.group(2).strip()
        nk = _norm_var(raw_var)
        lk = _leaf_var(raw_var)
        # Never fold user switches/persist vars from linear traces.
        if (
            not is_runtime_scope_variable(nk)
            and not is_runtime_scope_variable(lk)
            and (nk in self.symbolic_cf or lk in self.symbolic_cf)
        ):
            return True
        val = self.eval_value(rhs)
        self.env[nk] = val
        if lk != nk:
            self.env[lk] = val
        if val is not None and len(val) == 1:
            self.proven.add(nk)
            if lk != nk:
                self.proven.add(lk)
        else:
            self.proven.discard(nk)
            self.proven.discard(lk)
        return True

    def push_if(self, cond: str) -> tuple[bool | None, str]:
        parent_active = self.is_active
        if not parent_active:
            verdict, residual = False, ''
        else:
            verdict, residual = self.simplify_condition(cond)
        active = parent_active and (verdict is not False)
        frame = _BranchFrame(
            parent_active=parent_active,
            active=active,
            definitely_taken=(parent_active and verdict is True),
            saved_env=dict(self.env),
            saved_proven=set(self.proven),
            has_symbolic_arm=(parent_active and verdict is None),
        )
        self._frames.append(frame)
        return verdict, residual

    def _finish_current_arm(self, frame: _BranchFrame) -> None:
        if frame.active:
            if frame.definitely_taken and not frame.has_symbolic_arm:
                frame.taken_env = dict(self.env)
                frame.taken_proven = set(self.proven)
            else:
                frame.arm_envs.append(dict(self.env))
        self.env = dict(frame.saved_env)
        self.proven = set(frame.saved_proven)

    def next_elif(self, cond: str) -> tuple[bool | None, str]:
        if not self._frames:
            return None, cond
        frame = self._frames[-1]
        self._finish_current_arm(frame)
        if not frame.parent_active or frame.definitely_taken:
            frame.active = False
            return False, ''
        verdict, residual = self.simplify_condition(cond)
        frame.active = verdict is not False
        if verdict is True:
            frame.definitely_taken = True
        elif verdict is None:
            frame.has_symbolic_arm = True
        return verdict, residual

    def next_else(self) -> bool:
        if not self._frames:
            return True
        frame = self._frames[-1]
        self._finish_current_arm(frame)
        frame.saw_else = True
        frame.active = frame.parent_active and not frame.definitely_taken
        return frame.active

    def pop_endif(self) -> None:
        if not self._frames:
            return
        frame = self._frames[-1]
        self._finish_current_arm(frame)
        self._frames.pop()
        if not frame.parent_active:
            return
        if frame.taken_env is not None and not frame.has_symbolic_arm:
            self.env = frame.taken_env
            self.proven = frame.taken_proven or set()
            return
        # Merge reachable symbolic arms with finite-set union.
        candidates = list(frame.arm_envs)
        if not frame.saw_else and not frame.definitely_taken:
            candidates.append(frame.saved_env)
        if not candidates:
            self.env = frame.saved_env
            self.proven = frame.saved_proven
            return
        merged: dict[str, AbstractVal] = {}
        all_keys: set[str] = set()
        for env_map in candidates:
            all_keys.update(env_map.keys())
        for k in all_keys:
            vals = [env_map.get(k, frame.saved_env.get(k)) for env_map in candidates]
            acc = vals[0]
            for v in vals[1:]:
                acc = _join_val(acc, v)
            merged[k] = acc
        self.env = merged
        self.proven = {
            k
            for k in frame.saved_proven
            if merged.get(k) == frame.saved_env.get(k)
            and merged.get(k) is not None
            and len(merged[k]) == 1
        }

    def exec_pure_state_helper(
        self,
        section: Any,
        section_map: Mapping[str, Any] | None = None,
        *,
        _visited: set[int] | None = None,
        _depth: int = 0,
    ) -> bool:
        """Execute a pure variable/pass-resolution helper in-place.

        Returns True when ``section`` is pure (only variable assignments,
        ``if/elif/else/endif``, and nested pure ``run =`` calls) and was
        executed; returns False without modifying state if ``section`` touches
        draws, buffers, or texture slots.
        """
        if section is None or _depth > 6:
            return False
        visited = set() if _visited is None else _visited
        if id(section) in visited:
            return False
        if not self._is_pure_state_section(section, section_map):
            return False
        visited.add(id(section))
        for raw in getattr(section, 'lines', ()):
            code = str(raw).partition(';')[0].strip()
            if not code:
                continue
            low = code.lower()
            if low.startswith('if '):
                self.push_if(code[3:].strip())
            elif low.startswith('elif '):
                self.next_elif(code[5:].strip())
            elif low.startswith('else if '):
                self.next_elif(code[8:].strip())
            elif low == 'else':
                self.next_else()
            elif low.startswith('endif'):
                self.pop_endif()
            elif self.is_active:
                rm = re.fullmatch(r'run\s*=\s*(\S+)', code, re.IGNORECASE)
                if rm and section_map is not None:
                    sub = section_map.get(rm.group(1))
                    if sub is None:
                        target_cf = rm.group(1).casefold()
                        for k, v in section_map.items():
                            if k.casefold() == target_cf:
                                sub = v
                                break
                    if sub is not None:
                        self.exec_pure_state_helper(
                            sub, section_map, _visited=visited, _depth=_depth + 1
                        )
                else:
                    self.assign_line(code)
        return True

    @classmethod
    def _is_pure_state_section(
        cls,
        section: Any,
        section_map: Mapping[str, Any] | None = None,
        *,
        _seen: set[int] | None = None,
    ) -> bool:
        """True if ``section`` (and any nested ``run =`` targets) only modifies variables."""
        if section is None:
            return False
        sec_name = str(getattr(section, 'name', '') or '').lower()
        if sec_name.startswith('customshader'):
            return False
        seen = set() if _seen is None else _seen
        if id(section) in seen:
            return True
        seen.add(id(section))
        has_assign = False
        for raw in getattr(section, 'lines', ()):
            code = str(raw).partition(';')[0].strip()
            if not code:
                continue
            low = code.lower()
            if low.startswith(('if ', 'elif ', 'else if ', 'endif')) or low == 'else':
                continue
            if _PURE_HELPER_FORBIDDEN_RE.match(code):
                return False
            rm = re.fullmatch(r'run\s*=\s*(\S+)', code, re.IGNORECASE)
            if rm:
                if section_map is None:
                    return False
                sub = section_map.get(rm.group(1))
                if sub is None:
                    target_cf = rm.group(1).casefold()
                    for k, v in section_map.items():
                        if k.casefold() == target_cf:
                            sub = v
                            break
                if sub is None or not cls._is_pure_state_section(
                    sub, section_map, _seen=seen
                ):
                    return False
                has_assign = True
                continue
            if _ASSIGN_LINE_RE.match(code):
                has_assign = True
                continue
            return False
        return has_assign


_DEFAULT_MAIN_EVAL = PassPartialEvaluator(pass_ctx=MAIN_COLOR_PASS)


def simplify_main_pass_condition(
    cond: str, pass_ctx: PassContext = MAIN_COLOR_PASS
) -> tuple[bool | None, str]:
    """Simplify ``cond`` under ``pass_ctx`` (stripping concrete-true ``&&`` / concrete-false ``||`` terms)."""
    ev = (
        _DEFAULT_MAIN_EVAL
        if pass_ctx == MAIN_COLOR_PASS
        else PassPartialEvaluator(pass_ctx=pass_ctx)
    )
    return ev.simplify_condition(cond)


def is_non_main_pass_condition(
    cond: str, pass_ctx: PassContext = MAIN_COLOR_PASS
) -> bool:
    """Return True when ``cond`` is definitely False in ``pass_ctx``.

    Single source of truth replacing ``_is_shadow_only_guard``,
    ``_is_non_main_color_pass_guard``, ``is_non_lod0_branch``, and
    ``filter_non_color_pass_draws``: evaluates ``o0 === null``,
    ``rt_width == rt_height``, ``*->Format == DXGI_FORMAT_D16_UNORM``,
    ``$lod_level`` / ``$lod_detected`` / ``$mesh_lod``, and ``vs`` / ``$*pass``
    Endfield pass-classifier codes (200/201/203/204/205 vs 202) uniformly via
    three-valued partial evaluation.
    """
    ev = (
        _DEFAULT_MAIN_EVAL
        if pass_ctx == MAIN_COLOR_PASS
        else PassPartialEvaluator(pass_ctx=pass_ctx)
    )
    return ev.eval_condition(cond) is False
