"""HLSL text frontend lowering EFMI/3DMigoto shaders into unified IR."""
from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any

from studio.pipeline.efmi.shader_ir.buffer_transfer import buffer_transfer
from studio.pipeline.efmi.shader_ir.ir import (
    INI_PARAMS_SLOT,
    IRInstr,
    IRProgram,
    LANES,
    Operand,
    ResourceDecl,
    ShaderStage,
    SigElement,
)

_COMMENT_RE = re.compile(r'/\*.*?\*/|//[^\n]*', re.S)
_DEFINE_RE = re.compile(r'^\s*#\s*define\s+([A-Za-z_]\w*)[ \t]+([^\n]+?)\s*$', re.M)
_ALNUM_RE = re.compile(r'[A-Za-z0-9_]')
_REGISTER_DECL_RE = re.compile(
    r'\b(Texture\w*|RWTexture\w*|StructuredBuffer|RWStructuredBuffer|'
    r'ByteAddressBuffer|RWByteAddressBuffer|AppendStructuredBuffer|ConsumeStructuredBuffer|'
    r'Buffer|RWBuffer)'
    r'(?:\s*<[^;=]*?>)?\s*([A-Za-z_]\w*)(?:\s*\[\s*([^\]]+)\s*\])?\s*:\s*register\(\s*([tdu])\s*(\d+)\s*\)',
    re.I,
)
_CBUFFER_RE = re.compile(r'\bcbuffer\s+([A-Za-z_]\w*)\s*(?::\s*register\(\s*b(\d+)\s*\))?\s*\{([^}]*)\}', re.S | re.I)
_STRUCT_RE = re.compile(r'\bstruct\s+([A-Za-z_]\w*)\s*\{([^}]*)\}', re.S)
_FIELD_RE = re.compile(
    r'(?:nointerpolation|linear|centroid|noperspective|sample)?\s*'
    r'([A-Za-z_]\w*)\s+([A-Za-z_]\w*)(?:\s*:\s*([A-Za-z_]\w*))?\s*;',
    re.I,
)
_TIME_NAME_RE = re.compile(r'\b\w*time\w*\b|\b\w*frame\w*\b|\b\w*elapsed\w*\b', re.I)
_TIME_ROW_RE = re.compile(r'\b\w*(?:time|frame|elapsed)\w*\s*=\s*\w+\s*\[\s*(\d+)\s*\]', re.I)
_INI_INDEX_RE = re.compile(r'\bIniParams\s*\[\s*(\d+)\s*\]')
_INI_LOAD_HEX_RE = re.compile(
    r'\.Load\s*\(\s*(?:asint\s*\(\s*)?uint4\s*\(\s*(0x[0-9a-fA-F]+|\d+)u?',
    re.I,
)
_INI_LOAD_INT2_RE = re.compile(rf'\bt{INI_PARAMS_SLOT}\s*\.\s*Load\s*\(\s*int2\s*\(\s*(\d+)\s*,', re.I)
_SWIZZLE_RE = re.compile(r'^[xyzwrgba]{1,4}$', re.I)
_VEC_TYPES = frozenset({
    'float', 'float2', 'float3', 'float4',
    'half', 'half2', 'half3', 'half4',
    'int', 'int2', 'int3', 'int4',
    'uint', 'uint2', 'uint3', 'uint4',
    'bool', 'bool2', 'bool3', 'bool4',
    'min16float', 'min16float2', 'min16float3', 'min16float4',
    'double', 'double2', 'double3', 'double4',
})
_QUALIFIERS = frozenset({
    'const', 'static', 'uniform', 'extern', 'volatile', 'inline',
    'in', 'out', 'inout', 'nointerpolation', 'linear', 'centroid',
    'noperspective', 'sample', 'row_major', 'column_major', 'precise',
})
_TYPE_NAMES = _VEC_TYPES | frozenset({'void', 'float3x3', 'float4x4', 'float3x4', 'float4x3'})

_TOKEN_RE = re.compile(
    r"""
    (?P<NUM>0[xX][0-9a-fA-F]+u?|\d+\.\d*(?:[eE][+-]?\d+)?[fFhH]?|\.\d+(?:[eE][+-]?\d+)?[fFhH]?|\d+[uUlLfFhH]?)
    |(?P<ID>[A-Za-z_]\w*)
    |(?P<OP><<=|>>=|<<|>>|<=|>=|==|!=|&&|\|\||\+=|-=|\*=|/=|%=|&=|\|=|\^=|\+\+|--|[+\-*/%<>=!&|^~?:;,.(){}\[\]])
    """,
    re.X,
)


def strip_comments(text: str) -> str:
    def _blank(m: re.Match[str]) -> str:
        return '\n' * m.group(0).count('\n')

    return _COMMENT_RE.sub(_blank, text)


@dataclass(frozen=True)
class _Tok:
    kind: str  # 'NUM' | 'ID' | 'OP'
    val: str


def _tokenize(src: str) -> list[_Tok]:
    return [_Tok(m.lastgroup or 'OP', m.group(0)) for m in _TOKEN_RE.finditer(src)]


@dataclass
class _Param:
    direction: str  # 'in' | 'out' | 'inout'
    type_name: str
    name: str
    semantic: str = ''


@dataclass
class _FuncDef:
    ret_type: str
    name: str
    params: list[_Param]
    ret_semantic: str
    body: list[_Tok]
    stage_guard: str = ''  # 'vs' | 'ps' | 'cs' | ''


def _expand_object_macros(body: str, defines: dict[str, str], *, max_passes: int = 3) -> str:
    """Expand object-like ``#define IDENT EXPR`` macros across ``body`` with bounded passes."""
    if not defines:
        return body
    expandable: dict[str, str] = {}
    for name, val in defines.items():
        if name == 'main' or not val:
            continue
        # Skip bare punctuation/operator aliases such as 3DMigoto's `#define cmp -`.
        if not _ALNUM_RE.search(val):
            continue
        # Skip directly self-referential macros to avoid blowup.
        if re.search(rf'\b{re.escape(name)}\b', val):
            continue
        expandable[name] = val
    if not expandable:
        return body
    pattern = re.compile(
        r'\b(?:' + '|'.join(re.escape(k) for k in sorted(expandable, key=len, reverse=True)) + r')\b'
    )
    max_len = max(len(body) * 4, 1_000_000)
    cur = body
    for _ in range(max_passes):
        nxt = pattern.sub(lambda m: expandable[m.group(0)], cur)
        if nxt == cur or len(nxt) > max_len:
            break
        cur = nxt
    return cur


def _preprocess_hlsl(text: str) -> tuple[str, dict[str, str]]:
    """Strip comments, drop preprocessor directives, and expand object-like ``#define`` macros."""
    cleaned = strip_comments(text)
    defines: dict[str, str] = {}
    for m in _DEFINE_RE.finditer(cleaned):
        name, val = m.group(1), m.group(2).strip()
        defines[name] = val
    # Remove directive lines while keeping track of #ifdef VERTEX_SHADER / PIXEL_SHADER markers
    # using synthetic sentinel tokens so multi-entry files keep both stages.
    out_lines: list[str] = []
    stack: list[str] = []
    for line in cleaned.splitlines():
        s = line.strip()
        if s.startswith('#'):
            m_if = re.match(r'^#\s*ifdef\s+(\w+)', s)
            m_elif = re.match(r'^#\s*elif\s+(.+)', s)
            if m_if:
                sym = m_if.group(1).upper()
                tag = 'vs' if 'VERTEX' in sym else ('ps' if 'PIXEL' in sym else ('cs' if 'COMPUTE' in sym else ''))
                stack.append(tag)
                if tag:
                    out_lines.append(f'__STAGE_GUARD_{tag.upper()}__;')
            elif re.match(r'^#\s*if\b', s):
                stack.append('')
            elif re.match(r'^#\s*else\b', s):
                if stack and stack[-1] in ('vs', 'ps'):
                    out_lines.append('__STAGE_GUARD_END__;')
                    flipped = 'ps' if stack[-1] == 'vs' else 'vs'
                    stack[-1] = flipped
                    out_lines.append(f'__STAGE_GUARD_{flipped.upper()}__;')
            elif m_elif:
                pass
            elif re.match(r'^#\s*endif\b', s):
                if stack:
                    popped = stack.pop()
                    if popped:
                        out_lines.append('__STAGE_GUARD_END__;')
            continue
        out_lines.append(line)
    body = _expand_object_macros('\n'.join(out_lines), defines)
    return body, defines


def _eval_int_define(expr: str, defines: dict[str, str]) -> int:
    s = expr.strip()
    if s in defines:
        s = defines[s]
    try:
        return int(s, 0)
    except ValueError:
        return 1


def _find_matching(toks: list[_Tok], start: int, open_ch: str, close_ch: str) -> int:
    depth = 0
    for i in range(start, len(toks)):
        v = toks[i].val
        if v == open_ch:
            depth += 1
        elif v == close_ch:
            depth -= 1
            if depth == 0:
                return i
    return len(toks) - 1


def _parse_params(toks: list[_Tok]) -> list[_Param]:
    params: list[_Param] = []
    if not toks:
        return params
    cur: list[_Tok] = []
    depth = 0
    chunks: list[list[_Tok]] = []
    for t in toks:
        if t.val in '(<[':
            depth += 1
        elif t.val in ')>]':
            depth = max(0, depth - 1)
        elif t.val == ',' and depth == 0:
            if cur:
                chunks.append(cur)
                cur = []
            continue
        cur.append(t)
    if cur:
        chunks.append(cur)

    for ch in chunks:
        direction = 'in'
        semantic = ''
        # Split on ':' for semantic
        if any(t.val == ':' for t in ch):
            ci = next(i for i, t in enumerate(ch) if t.val == ':')
            if ci + 1 < len(ch):
                semantic = ch[ci + 1].val
            ch = ch[:ci]
        # Strip qualifiers
        filtered: list[str] = []
        for t in ch:
            if t.kind == 'ID' and t.val in ('in', 'out', 'inout'):
                direction = t.val
                continue
            if t.kind == 'ID' and t.val in _QUALIFIERS:
                continue
            if t.kind == 'ID':
                filtered.append(t.val)
        if len(filtered) >= 2:
            params.append(_Param(direction=direction, type_name=filtered[-2], name=filtered[-1], semantic=semantic))
        elif len(filtered) == 1:
            params.append(_Param(direction=direction, type_name='float4', name=filtered[0], semantic=semantic))
    return params


def _extract_functions(toks: list[_Tok]) -> list[_FuncDef]:
    funcs: list[_FuncDef] = []
    i = 0
    n = len(toks)
    guard_stack: list[str] = []
    while i < n:
        t = toks[i]
        if t.kind == 'ID' and t.val.startswith('__STAGE_GUARD_'):
            if t.val == '__STAGE_GUARD_END__':
                if guard_stack:
                    guard_stack.pop()
            else:
                g = t.val[len('__STAGE_GUARD_'):-2].lower()
                guard_stack.append(g)
            i += 1
            if i < n and toks[i].val == ';':
                i += 1
            continue
        # Skip struct / cbuffer blocks at top level
        if t.kind == 'ID' and t.val in ('struct', 'cbuffer'):
            j = i + 1
            while j < n and toks[j].val not in ('{', ';'):
                j += 1
            if j < n and toks[j].val == '{':
                end_b = _find_matching(toks, j, '{', '}')
                i = end_b + 1
                if i < n and toks[i].val == ';':
                    i += 1
                continue
            i = j + 1
            continue
        # Look for: <ret_type> <name> ( <params> ) [: <ret_sem>] { <body> }
        if t.kind == 'ID' and i + 2 < n and toks[i + 1].kind == 'ID' and toks[i + 2].val == '(':
            # Skip attribute brackets or qualifiers handled by starting at ret_type
            ret_type = t.val
            name = toks[i + 1].val
            if ret_type in ('if', 'for', 'while', 'switch', 'return', 'register'):
                i += 1
                continue
            p_end = _find_matching(toks, i + 2, '(', ')')
            k = p_end + 1
            ret_sem = ''
            if k + 1 < n and toks[k].val == ':':
                ret_sem = toks[k + 1].val
                k += 2
            if k < n and toks[k].val == '{':
                b_end = _find_matching(toks, k, '{', '}')
                params = _parse_params(toks[i + 3:p_end])
                funcs.append(_FuncDef(
                    ret_type=ret_type,
                    name=name,
                    params=params,
                    ret_semantic=ret_sem,
                    body=toks[k + 1:b_end],
                    stage_guard=guard_stack[-1] if guard_stack else '',
                ))
                i = b_end + 1
                continue
        i += 1
    return funcs


def _to_swizzle(s: str) -> str:
    low = s.lower()
    return ''.join({'r': 'x', 'g': 'y', 'b': 'z', 'a': 'w'}.get(c, c) for c in low)


def _swiz_op(op: Operand, swz: str) -> Operand:
    ns = _to_swizzle(swz)
    if op.kind == 'imm':
        return Operand(kind='imm', imm=op.imm, mask=ns, swizzle=ns, neg=op.neg, abs_=op.abs_, is_int=op.is_int)
    return Operand(
        kind=op.kind,
        name=op.name,
        mask=ns,
        swizzle=ns,
        imm=op.imm,
        index=op.index,
        index_operand=op.index_operand,
        slot=op.slot,
        neg=op.neg,
        abs_=op.abs_,
        is_int=op.is_int,
        extra_tags=op.extra_tags,
    )


def _parse_num(s: str) -> float:
    low = s.lower().rstrip('uflh')
    if not low:
        return 0.0
    try:
        if low.startswith('0x'):
            return float(int(low, 16))
        return float(low)
    except ValueError:
        return 0.0


def _infer_entry_stage(fn: _FuncDef, structs: dict[str, list[tuple[str, str, str]]]) -> str:
    if fn.stage_guard:
        return fn.stage_guard
    ret_sem = fn.ret_semantic.upper()
    if ret_sem.startswith('SV_TARGET'):
        return 'ps'
    if ret_sem.startswith('SV_POSITION'):
        return 'vs'
    for p in fn.params:
        ps = p.semantic.upper()
        if ps.startswith('SV_DISPATCHTHREADID') or ps.startswith('SV_GROUPTHREADID'):
            return 'cs'
        if ps.startswith('SV_TARGET') and p.direction in ('out', 'inout'):
            return 'ps'
        if ps.startswith('SV_POSITION') and p.direction in ('out', 'inout'):
            return 'vs'
        if ps.startswith('POSITION') or ps.startswith('SV_VERTEXID'):
            return 'vs'
        if p.type_name in structs:
            for _ft, _fn, fsem in structs[p.type_name]:
                fu = fsem.upper()
                if fu.startswith('SV_TARGET') and p.direction in ('out', 'inout'):
                    return 'ps'
                if fu.startswith('SV_POSITION') and p.direction in ('out', 'inout'):
                    return 'vs'
                if fu.startswith('POSITION') or fu.startswith('SV_VERTEXID'):
                    return 'vs'
    return ''


class _HLSLBuilder:
    def __init__(
        self,
        prog: IRProgram,
        structs: dict[str, list[tuple[str, str, str]]],
        funcs: dict[str, _FuncDef],
        res_by_name: dict[str, ResourceDecl],
        ini_names: set[str],
        uav_names: set[str],
        cb_vars: dict[str, ResourceDecl],
        defines: dict[str, str],
    ) -> None:
        self.prog = prog
        self.structs = structs
        self.funcs = funcs
        self.res_by_name = res_by_name
        self.ini_names = ini_names
        self.uav_names = uav_names
        self.cb_vars = cb_vars
        self.defines = defines
        self._tmp_id = 0
        self._scope_id = 0
        self._call_depth = 0
        self._active_calls: set[str] = set()
        # Local var bindings: name -> Operand (maps HLSL local / param / struct field to IR reg/op)
        self.env: dict[str, Operand] = {}
        # Active return destination (for inlined helper functions or entry point)
        self.ret_target: Operand | None = None
        self.cur_stage: str = ''

    def _new_tmp(self) -> Operand:
        self._tmp_id += 1
        return Operand(kind='reg', name=f't_tmp{self._tmp_id}', mask='xyzw', swizzle='xyzw')

    def _new_var(self, name: str) -> Operand:
        self._scope_id += 1
        reg_name = f'hlsl_{name}_{self._scope_id}'
        if _TIME_NAME_RE.search(name):
            self.prog.time_names.add(name)
            self.prog.var_tags[reg_name] = frozenset({'time'})
        return Operand(kind='reg', name=reg_name, mask='xyzw', swizzle='xyzw')

    def _emit(self, ins: IRInstr) -> None:
        self.prog.instructions.append(ins)

    def _resolve_resource(self, name: str) -> ResourceDecl | None:
        return self.res_by_name.get(name)

    def _bind_entry_params(self, fn: _FuncDef, *, is_helper: bool = False) -> None:
        v_idx = 0
        o_idx = 0
        for p in fn.params:
            sem = p.semantic
            if p.type_name in self.structs:
                fields = self.structs[p.type_name]
                for _ft, fname, fsem in fields:
                    key = f'{p.name}.{fname}'
                    if p.direction in ('out', 'inout'):
                        if is_helper and not fsem:
                            self.env[key] = self._new_var(key)
                            continue
                        reg = f'o_rt{o_idx}' if fsem.upper().startswith('SV_TARGET') else (
                            'o_svpos' if fsem.upper().startswith('SV_POSITION') else f'o{o_idx}'
                        )
                        o_idx += 1
                        if fsem:
                            self.prog.reg_output_semantics[reg] = fsem
                            if fsem.upper().startswith('SV_POSITION'):
                                self.prog.writes_sv_position = True
                        self.env[key] = Operand(kind='reg', name=reg)
                    else:
                        reg = f'v_{self.cur_stage}_{v_idx}' if self.cur_stage else f'v{v_idx}'
                        v_idx += 1
                        if fsem:
                            self.prog.reg_input_semantics[reg] = fsem
                            fu = fsem.upper()
                            if fu.startswith('POSITION'):
                                self.prog.has_position_input = True
                            elif fu.startswith('SV_VERTEXID'):
                                self.prog.has_vertex_id_input = True
                            elif fu.startswith('SV_DISPATCHTHREADID') or fu.startswith('SV_GROUPTHREADID'):
                                self.prog.has_compute_semantic = True
                        self.env[key] = Operand(kind='reg', name=reg)
                continue

            if p.direction in ('out', 'inout'):
                if is_helper and not sem:
                    self.env[p.name] = self._new_var(p.name)
                    continue
                reg = f'o_rt{o_idx}' if sem.upper().startswith('SV_TARGET') else (
                    'o_svpos' if sem.upper().startswith('SV_POSITION') else f'o{o_idx}'
                )
                o_idx += 1
                if sem:
                    self.prog.reg_output_semantics[reg] = sem
                    if sem.upper().startswith('SV_POSITION'):
                        self.prog.writes_sv_position = True
                self.env[p.name] = Operand(kind='reg', name=reg)
            else:
                reg = f'v_{self.cur_stage}_{v_idx}' if self.cur_stage else f'v{v_idx}'
                v_idx += 1
                if sem:
                    self.prog.reg_input_semantics[reg] = sem
                    su = sem.upper()
                    if su.startswith('POSITION'):
                        self.prog.has_position_input = True
                    elif su.startswith('SV_VERTEXID'):
                        self.prog.has_vertex_id_input = True
                    elif su.startswith('SV_DISPATCHTHREADID') or su.startswith('SV_GROUPTHREADID'):
                        self.prog.has_compute_semantic = True
                self.env[p.name] = Operand(kind='reg', name=reg)

        if fn.ret_semantic:
            rs = fn.ret_semantic.upper()
            if rs.startswith('SV_TARGET'):
                suffix = rs[len('SV_TARGET'):]
                reg = f'o_rt{suffix}' if suffix.isdigit() else 'o_rt0'
                self.prog.reg_output_semantics[reg] = fn.ret_semantic
                self.ret_target = Operand(kind='reg', name=reg)
            elif rs.startswith('SV_POSITION'):
                reg = 'o_svpos'
                self.prog.reg_output_semantics[reg] = 'SV_Position'
                self.prog.writes_sv_position = True
                self.ret_target = Operand(kind='reg', name=reg)
        elif fn.ret_type in self.structs:
            for _ft, fname, fsem in self.structs[fn.ret_type]:
                if fsem.upper().startswith('SV_TARGET'):
                    self.prog.reg_output_semantics['o_rt0'] = fsem
                elif fsem.upper().startswith('SV_POSITION'):
                    self.prog.writes_sv_position = True

    def lower_entry(self, fn: _FuncDef, stage: str, *, is_helper: bool = False) -> None:
        self.env = {}
        self.ret_target = None
        self.cur_stage = stage
        self._bind_entry_params(fn, is_helper=is_helper)
        self._lower_block(fn.body)

    def _lower_block(self, toks: list[_Tok]) -> None:
        i = 0
        n = len(toks)
        while i < n:
            i = self._lower_stmt(toks, i)

    def _lower_stmt(self, toks: list[_Tok], i: int) -> int:
        n = len(toks)
        if i >= n:
            return n
        t = toks[i]
        # Skip empty ';' or attributes like [unroll] / [branch] / [flatten]
        if t.val == ';':
            return i + 1
        if t.val == '[':
            return _find_matching(toks, i, '[', ']') + 1
        if t.val == '{':
            end = _find_matching(toks, i, '{', '}')
            self._lower_block(toks[i + 1:end])
            return end + 1
        if t.kind == 'ID' and t.val.startswith('__STAGE_GUARD_'):
            return i + 1

        # if (cond) stmt [else stmt]
        if t.kind == 'ID' and t.val == 'if' and i + 1 < n and toks[i + 1].val == '(':
            c_end = _find_matching(toks, i + 1, '(', ')')
            cond_op = self._eval_expr(toks[i + 2:c_end])
            self._emit(IRInstr(op='if', srcs=(cond_op,), cond_nz=True))
            next_i = self._lower_stmt(toks, c_end + 1)
            if next_i < n and toks[next_i].kind == 'ID' and toks[next_i].val == 'else':
                self._emit(IRInstr(op='else'))
                next_i = self._lower_stmt(toks, next_i + 1)
            self._emit(IRInstr(op='endif'))
            return next_i

        # for (...) stmt  (lower body once for static dataflow)
        if t.kind == 'ID' and t.val == 'for' and i + 1 < n and toks[i + 1].val == '(':
            h_end = _find_matching(toks, i + 1, '(', ')')
            header = toks[i + 2:h_end]
            # Bind loop var init if simple
            semi = next((k for k, tk in enumerate(header) if tk.val == ';'), -1)
            if semi > 0:
                self._lower_simple_stmt(header[:semi])
            return self._lower_stmt(toks, h_end + 1)

        # while (...) stmt
        if t.kind == 'ID' and t.val == 'while' and i + 1 < n and toks[i + 1].val == '(':
            h_end = _find_matching(toks, i + 1, '(', ')')
            return self._lower_stmt(toks, h_end + 1)

        # switch (...) { ... }
        if t.kind == 'ID' and t.val == 'switch' and i + 1 < n and toks[i + 1].val == '(':
            h_end = _find_matching(toks, i + 1, '(', ')')
            return self._lower_stmt(toks, h_end + 1)

        if t.kind == 'ID' and t.val in ('case', 'default'):
            j = i + 1
            while j < n and toks[j].val != ':':
                j += 1
            return j + 1

        if t.kind == 'ID' and t.val in ('break', 'continue'):
            j = i + 1
            while j < n and toks[j].val != ';':
                j += 1
            return j + 1

        # Collect up to top-level ';'
        j = i
        depth = 0
        while j < n:
            v = toks[j].val
            if v in '([{':
                depth += 1
            elif v in ')]}':
                depth = max(0, depth - 1)
            elif v == ';' and depth == 0:
                break
            j += 1
        self._lower_simple_stmt(toks[i:j])
        return j + 1

    def _lower_simple_stmt(self, toks: list[_Tok]) -> None:
        if not toks:
            return
        # discard
        if toks[0].kind == 'ID' and toks[0].val == 'discard':
            self._emit(IRInstr(op='discard'))
            return
        # return expr
        if toks[0].kind == 'ID' and toks[0].val == 'return':
            if len(toks) > 1:
                val = self._eval_expr(toks[1:])
                if self.ret_target is not None:
                    self._emit(IRInstr(op='mov', dst=self.ret_target, srcs=(val,)))
            return
        # Skip leading qualifiers
        idx = 0
        while idx < len(toks) and toks[idx].kind == 'ID' and toks[idx].val in _QUALIFIERS:
            idx += 1
        if idx >= len(toks):
            return
        # Variable declaration: <type> a [= expr], b [= expr] ...
        if toks[idx].kind == 'ID' and (toks[idx].val in _TYPE_NAMES or toks[idx].val in self.structs) and idx + 1 < len(toks) and toks[idx + 1].kind == 'ID':
            decls = self._split_top_level(toks[idx + 1:], ',')
            for d in decls:
                if not d:
                    continue
                vname = d[0].val
                # Handle array decl like float depth[SURFACES];
                k = 1
                if k < len(d) and d[k].val == '[':
                    k = _find_matching(d, k, '[', ']') + 1
                vop = self._new_var(vname)
                self.env[vname] = vop
                if k < len(d) and d[k].val == '=':
                    rhs = self._eval_expr(d[k + 1:])
                    self._emit(IRInstr(op='mov', dst=vop, srcs=(rhs,)))
            return
        # Assignment: lhs (=|+=|-=|*=|/=) rhs
        assign_pos = -1
        depth = 0
        for k, tk in enumerate(toks):
            if tk.val in '([{':
                depth += 1
            elif tk.val in ')]}':
                depth = max(0, depth - 1)
            elif depth == 0 and tk.val in ('=', '+=', '-=', '*=', '/='):
                assign_pos = k
                break
        if assign_pos > 0:
            lhs_toks = toks[:assign_pos]
            aop = toks[assign_pos].val
            rhs = self._eval_expr(toks[assign_pos + 1:])
            self._emit_assign(lhs_toks, aop, rhs)
            return
        # Expression statement (e.g. clip(...), tex.GetDimensions(...), helper(...))
        self._eval_expr(toks)

    def _emit_assign(self, lhs_toks: list[_Tok], aop: str, rhs: Operand) -> None:
        # Check UAV write: rw[idx] = ...
        if lhs_toks and lhs_toks[0].kind == 'ID' and lhs_toks[0].val in self.uav_names:
            decl = self.res_by_name.get(lhs_toks[0].val)
            self.prog.uav_writes = True
            dim_low = (decl.dim if decl else '').lower()
            if 'texture' in dim_low:
                self.prog.uav_texture_writes = True
                ir_op = 'store_uav_typed'
            elif dim_low == 'raw_buffer':
                self.prog.uav_buffer_writes = True
                ir_op = 'store_raw'
            elif 'buffer' in dim_low:
                self.prog.uav_buffer_writes = True
                ir_op = 'store_structured'
            else:
                self.prog.uav_texture_writes = True
                ir_op = 'store_uav_typed'
            self._emit(IRInstr(
                op=ir_op,
                dst=Operand(kind='uav', name=f'u{decl.slot}' if decl else lhs_toks[0].val, slot=decl.slot if decl else None),
                srcs=(rhs,),
                resource_slot=decl.slot if decl else None,
            ))
            return

        dst = self._eval_lvalue(lhs_toks)
        if dst is None:
            return
        if aop == '=':
            self._emit(IRInstr(op='mov', dst=dst, srcs=(rhs,)))
        elif aop == '+=':
            self._emit(IRInstr(op='add', dst=dst, srcs=(dst, rhs)))
        elif aop == '-=':
            self._emit(IRInstr(op='sub', dst=dst, srcs=(dst, rhs)))
        elif aop == '*=':
            self._emit(IRInstr(op='mul', dst=dst, srcs=(dst, rhs)))
        elif aop == '/=':
            self._emit(IRInstr(op='div', dst=dst, srcs=(dst, rhs)))

    def _eval_lvalue(self, toks: list[_Tok]) -> Operand | None:
        if not toks:
            return None
        # Handle struct.field[.swizzle] or var[.swizzle] or arr[i][.swizzle]
        base = toks[0].val
        if len(toks) >= 3 and toks[1].val == '.':
            key = f'{base}.{toks[2].val}'
            if key in self.env:
                op = self.env[key]
                if len(toks) >= 5 and toks[3].val == '.' and _SWIZZLE_RE.match(toks[4].val):
                    return _swiz_op(op, toks[4].val)
                return op
            if base in self.env and _SWIZZLE_RE.match(toks[2].val):
                return _swiz_op(self.env[base], toks[2].val)
        if base in self.env:
            op = self.env[base]
            # Find trailing .swizzle if any
            if len(toks) >= 3 and toks[-2].val == '.' and _SWIZZLE_RE.match(toks[-1].val):
                return _swiz_op(op, toks[-1].val)
            return op
        # Create implicit var if unknown (e.g. o0.xyzw)
        if re.match(r'^o\d+$', base):
            op = Operand(kind='reg', name=base)
            if len(toks) >= 3 and toks[-2].val == '.' and _SWIZZLE_RE.match(toks[-1].val):
                return _swiz_op(op, toks[-1].val)
            return op
        return self._new_var(base)

    @staticmethod
    def _split_top_level(toks: list[_Tok], sep: str) -> list[list[_Tok]]:
        parts: list[list[_Tok]] = []
        cur: list[_Tok] = []
        depth = 0
        for t in toks:
            if t.val in '([{':
                depth += 1
            elif t.val in ')]}':
                depth = max(0, depth - 1)
            elif depth == 0 and t.val == sep:
                parts.append(cur)
                cur = []
                continue
            cur.append(t)
        if cur:
            parts.append(cur)
        return parts

    # -----------------------------------------------------------------------
    # Recursive-descent expression parser -> IR instructions
    # -----------------------------------------------------------------------

    def _eval_expr(self, toks: list[_Tok]) -> Operand:
        if not toks:
            return Operand(kind='imm', imm=(0.0,))
        p = _ExprParser(toks, self)
        return p.parse_ternary()


class _ExprParser:
    def __init__(self, toks: list[_Tok], b: _HLSLBuilder) -> None:
        self.toks = toks
        self.i = 0
        self.b = b

    def _peek(self) -> _Tok | None:
        return self.toks[self.i] if self.i < len(self.toks) else None

    def _eat(self, val: str | None = None) -> _Tok:
        t = self.toks[self.i]
        if val is not None and t.val != val:
            return t
        self.i += 1
        return t

    def _bin(self, next_fn, ops: dict[str, str]) -> Operand:
        lhs = next_fn()
        while (t := self._peek()) is not None and t.val in ops:
            op_tok = self._eat().val
            rhs = next_fn()
            ir_op = ops[op_tok]
            dst = self.b._new_tmp()
            self.b._emit(IRInstr(op=ir_op, dst=dst, srcs=(lhs, rhs)))
            lhs = dst
        return lhs

    def parse_ternary(self) -> Operand:
        cond = self.parse_or()
        if (t := self._peek()) is not None and t.val == '?':
            self._eat('?')
            tv = self.parse_ternary()
            if (c := self._peek()) is not None and c.val == ':':
                self._eat(':')
            fv = self.parse_ternary()
            dst = self.b._new_tmp()
            self.b._emit(IRInstr(op='movc', dst=dst, srcs=(cond, tv, fv)))
            return dst
        return cond

    def parse_or(self) -> Operand:
        return self._bin(self.parse_and, {'||': 'or', '|': 'or'})

    def parse_and(self) -> Operand:
        return self._bin(self.parse_eq, {'&&': 'and', '&': 'and'})

    def parse_eq(self) -> Operand:
        return self._bin(self.parse_rel, {'==': 'eq', '!=': 'ne'})

    def parse_rel(self) -> Operand:
        return self._bin(self.parse_shift, {'<': 'lt', '<=': 'le', '>': 'gt', '>=': 'ge'})

    def parse_shift(self) -> Operand:
        return self._bin(self.parse_add, {'<<': 'ishl', '>>': 'ishr'})

    def parse_add(self) -> Operand:
        return self._bin(self.parse_mul, {'+': 'add', '-': 'sub'})

    def parse_mul(self) -> Operand:
        return self._bin(self.parse_unary, {'*': 'mul', '/': 'div', '%': 'mul'})

    def parse_unary(self) -> Operand:
        t = self._peek()
        if t is None:
            return Operand(kind='imm', imm=(0.0,))
        if t.val == '-':
            self._eat()
            v = self.parse_unary()
            dst = self.b._new_tmp()
            self.b._emit(IRInstr(op='neg', dst=dst, srcs=(v,)))
            return dst
        if t.val == '+':
            self._eat()
            return self.parse_unary()
        if t.val == '!':
            self._eat()
            v = self.parse_unary()
            dst = self.b._new_tmp()
            self.b._emit(IRInstr(op='not', dst=dst, srcs=(v,)))
            return dst
        # C-style cast: (uint)expr or (float2)expr
        if t.val == '(' and self.i + 2 < len(self.toks) and self.toks[self.i + 1].kind == 'ID' and self.toks[self.i + 1].val in _TYPE_NAMES and self.toks[self.i + 2].val == ')':
            self._eat('(')
            self._eat()
            self._eat(')')
            return self.parse_unary()
        return self.parse_postfix()

    def parse_postfix(self) -> Operand:
        val = self.parse_primary()
        while (t := self._peek()) is not None:
            if t.val == '.':
                self._eat('.')
                member = self._eat().val
                # Method call: obj.Method(args...)
                if (nxt := self._peek()) is not None and nxt.val == '(':
                    args = self._parse_arg_list()
                    val = self._handle_method_call(val, member, args)
                elif _SWIZZLE_RE.match(member):
                    val = _swiz_op(val, member)
                else:
                    # Struct field lookup fallback
                    if val.kind == 'sym' and f'{val.name}.{member}' in self.b.env:
                        val = self.b.env[f'{val.name}.{member}']
            elif t.val == '[':
                idx_end = _find_matching(self.toks, self.i, '[', ']')
                idx_toks = self.toks[self.i + 1:idx_end]
                self.i = idx_end + 1
                idx_op = self.b._eval_expr(idx_toks)
                if val.kind == 'ini':
                    idx_int = int(idx_op.imm[0]) if idx_op.kind == 'imm' and idx_op.imm else None
                    if idx_int is not None:
                        self.b.prog.ini_params_reads.add(idx_int)
                    val = Operand(kind='ini', name=val.name, slot=INI_PARAMS_SLOT, index=idx_int, index_operand=None if idx_int is not None else idx_op)
                elif val.kind == 'cb':
                    idx_int = int(idx_op.imm[0]) if idx_op.kind == 'imm' and idx_op.imm else None
                    val = Operand(kind='cb', name=val.name, slot=val.slot, index=idx_int, index_operand=None if idx_int is not None else idx_op)
                elif val.kind == 'res':
                    # Array of textures like SurfaceColor[i] — preserve base resource declaration.
                    pass
                # For regular array locals, leave val as-is (preserves merged tags across array slots).
            else:
                break
        return val

    def _parse_arg_list(self) -> list[Operand]:
        end = _find_matching(self.toks, self.i, '(', ')')
        inner = self.toks[self.i + 1:end]
        self.i = end + 1
        if not inner:
            return []
        arg_chunks = self.b._split_top_level(inner, ',')
        args: list[Operand] = []
        for ch in arg_chunks:
            if not ch:
                continue
            args.append(self.b._eval_expr(ch))
        return args

    def _parse_arg_toks(self) -> list[list[_Tok]]:
        end = _find_matching(self.toks, self.i, '(', ')')
        inner = self.toks[self.i + 1:end]
        self.i = end + 1
        return [ch for ch in self.b._split_top_level(inner, ',') if ch]

    def _handle_method_call(self, obj: Operand, method: str, args: list[Operand]) -> Operand:
        ml = method.lower()
        if obj.kind == 'res' or obj.name in self.b.res_by_name:
            decl = self.b.res_by_name.get(obj.name)
            slot = obj.slot if obj.slot is not None else (decl.slot if decl else None)
            rname = decl.name if decl else obj.name
            if ml == 'getdimensions':
                self.b.prog.uses_resinfo = True
                dst = self.b._new_tmp()
                self.b._emit(IRInstr(op='resinfo', dst=dst, resource_slot=slot, resource_name=rname))
                # Tag all output variable arguments with resinfo:tN
                for a in args:
                    if a.kind == 'reg' and not a.name.startswith('t_tmp'):
                        self.b._emit(IRInstr(op='resinfo', dst=a, resource_slot=slot, resource_name=rname))
                return dst
            if ml == 'load':
                dst = self.b._new_tmp()
                coord = args[0] if args else Operand(kind='imm', imm=(0.0, 0.0))
                if slot == INI_PARAMS_SLOT:
                    idx_int = int(coord.imm[0]) if coord.kind == 'imm' and coord.imm else None
                    if idx_int is not None:
                        self.b.prog.ini_params_reads.add(idx_int)
                self.b._emit(IRInstr(op='ld', dst=dst, srcs=(coord,), resource_slot=slot, resource_name=rname))
                return dst
            if ml.startswith('sample'):
                dst = self.b._new_tmp()
                coord = args[1] if len(args) >= 2 else (args[0] if args else Operand(kind='imm', imm=(0.0, 0.0)))
                op_map = {
                    'sample': 'sample',
                    'samplelevel': 'sample_l',
                    'samplebias': 'sample_b',
                    'samplegrad': 'sample_d',
                    'samplecmp': 'sample_c',
                    'samplecmplevelzero': 'sample_c_lz',
                }
                self.b._emit(IRInstr(op=op_map.get(ml, 'sample'), dst=dst, srcs=(coord,), resource_slot=slot, resource_name=rname))
                return dst
        if obj.kind == 'uav' and ml.startswith(('store', 'interlocked', 'append')):
            decl = self.b.res_by_name.get(obj.name)
            slot = obj.slot if obj.slot is not None else (decl.slot if decl else None)
            self.b.prog.uav_writes = True
            self.b.prog.uav_buffer_writes = True
            dst = self.b._new_tmp()
            self.b._emit(IRInstr(
                op='store_raw',
                dst=Operand(kind='uav', name=f'u{slot}' if slot is not None else obj.name, slot=slot),
                srcs=tuple(args),
                resource_slot=slot,
            ))
            return dst
        if obj.kind == 'ini' and ml == 'load':
            coord = args[0] if args else Operand(kind='imm', imm=(0.0,))
            idx_int = int(coord.imm[0]) if coord.kind == 'imm' and coord.imm else None
            if idx_int is not None:
                self.b.prog.ini_params_reads.add(idx_int)
            return Operand(kind='ini', name=obj.name, slot=INI_PARAMS_SLOT, index=idx_int, index_operand=None if idx_int is not None else coord)
        dst = self.b._new_tmp()
        if args:
            self.b._emit(IRInstr(op='mov', dst=dst, srcs=(args[0],)))
        return dst

    def parse_primary(self) -> Operand:
        t = self._peek()
        if t is None:
            return Operand(kind='imm', imm=(0.0,))
        if t.val == '(':
            end = _find_matching(self.toks, self.i, '(', ')')
            inner = self.toks[self.i + 1:end]
            self.i = end + 1
            return self.b._eval_expr(inner)
        if t.kind == 'NUM':
            self._eat()
            return Operand(kind='imm', imm=(_parse_num(t.val),))
        if t.kind == 'ID':
            ident = self._eat().val
            # Define constant substitution (e.g. SURFACES -> 8)
            if ident in self.b.defines and (self._peek() is None or self._peek().val != '('):
                try:
                    return Operand(kind='imm', imm=(float(int(self.b.defines[ident], 0)),))
                except ValueError:
                    pass
            # Function call / constructor
            if (nxt := self._peek()) is not None and nxt.val == '(':
                return self._handle_call(ident)
            # Struct member access directly in env (e.g. i.uv)
            if (nxt := self._peek()) is not None and nxt.val == '.' and self.i + 1 < len(self.toks):
                fname = self.toks[self.i + 1].val
                key = f'{ident}.{fname}'
                if key in self.b.env:
                    self._eat('.')
                    self._eat()
                    return self.b.env[key]
            if ident in self.b.env:
                return self.b.env[ident]
            if ident in self.b.ini_names:
                return Operand(kind='ini', name=ident, slot=INI_PARAMS_SLOT)
            if ident in self.b.res_by_name:
                r = self.b.res_by_name[ident]
                return Operand(kind='res', name=r.name, slot=r.slot)
            if ident in self.b.cb_vars:
                cb = self.b.cb_vars[ident]
                extra = (ident,)
                if _TIME_NAME_RE.search(ident):
                    self.b.prog.time_names.add(ident)
                    extra = (ident, 'time')
                return Operand(kind='cb', name=ident, slot=cb.slot, extra_tags=extra)
            if ident in self.b.uav_names:
                r = self.b.res_by_name.get(ident)
                return Operand(kind='uav', name=f'u{r.slot}' if r else ident, slot=r.slot if r else None)
            if _TIME_NAME_RE.search(ident):
                self.b.prog.time_names.add(ident)
                return Operand(kind='sym', name=ident, extra_tags=('time',))
            return Operand(kind='sym', name=ident)
        self._eat()
        return Operand(kind='imm', imm=(0.0,))

    def _handle_call(self, name: str) -> Operand:
        low = name.lower()
        # User-defined helper function inlining (handles out/inout params like ttl_bilinear_coordinates!)
        if name in self.b.funcs and self.b._call_depth < 4 and name not in self.b._active_calls:
            raw_arg_toks = self._parse_arg_toks()
            return self._inline_call(self.b.funcs[name], raw_arg_toks)

        args = self._parse_arg_list()
        if low == 'clip':
            if args:
                self.b._emit(IRInstr(op='clip', srcs=(args[0],)))
            return Operand(kind='imm', imm=(0.0,))
        if low in ('dot',):
            dst = self.b._new_tmp()
            if len(args) >= 2:
                self.b._emit(IRInstr(op='dp3', dst=dst, srcs=(args[0], args[1])))
            return dst
        if low in ('lerp', 'mad', 'clamp', 'smoothstep'):
            dst = self.b._new_tmp()
            self.b._emit(IRInstr(op=low if low != 'lerp' else 'mad', dst=dst, srcs=tuple(args)))
            return dst
        if low in ('max', 'min', 'cross', 'step', 'pow'):
            dst = self.b._new_tmp()
            self.b._emit(IRInstr(op=low, dst=dst, srcs=tuple(args)))
            return dst
        if low in ('saturate', 'abs', 'frac', 'floor', 'ceil', 'round', 'sqrt', 'rsqrt',
                   'exp', 'log', 'log2', 'sin', 'cos', 'ddx', 'ddy', 'normalize', 'length',
                   'any', 'all', 'asint', 'asuint', 'asfloat'):
            op_map = {
                'frac': 'frc', 'floor': 'round_ni', 'ceil': 'round_pi', 'round': 'round_ne',
                'rsqrt': 'rsq', 'ddx': 'deriv_rtx', 'ddy': 'deriv_rty',
            }
            dst = self.b._new_tmp()
            if args:
                self.b._emit(IRInstr(op=op_map.get(low, low), dst=dst, srcs=(args[0],)))
            return dst
        # Vector constructors: float2(x, y), float4(rgb, a), int3(p.xy, 0), uint4(0x1e, 0, 0, 0)
        if low in _VEC_TYPES:
            if not args:
                return Operand(kind='imm', imm=(0.0,))
            if len(args) == 1:
                return args[0]
            # Constant-fold all-immediate constructor (crucial for uint4(0x1e, 0, 0, 0) & float2(0.5, 0.5))
            if all(a.kind == 'imm' and a.imm for a in args):
                vals: list[float] = []
                for a in args:
                    vals.append(a.imm[0])
                return Operand(kind='imm', imm=tuple(vals[:4]))
            dst = self.b._new_tmp()
            # Keep lane-level precision for constructors like float4(rgb, alpha) and int3(pos.xy, 0)!
            if len(args) == 2 and low in ('float4', 'half4', 'int4', 'uint4'):
                # Could be float4(float3, scalar) or float4(float2, float2)
                self.b._emit(IRInstr(op='mov', dst=_swiz_op(dst, 'xyz'), srcs=(args[0],)))
                self.b._emit(IRInstr(op='mov', dst=_swiz_op(dst, 'w'), srcs=(args[1],)))
                return dst
            if len(args) == 2 and low in ('float3', 'half3', 'int3', 'uint3'):
                self.b._emit(IRInstr(op='mov', dst=_swiz_op(dst, 'xy'), srcs=(args[0],)))
                self.b._emit(IRInstr(op='mov', dst=_swiz_op(dst, 'z'), srcs=(args[1],)))
                return dst
            lanes = LANES
            for li, a in enumerate(args[:4]):
                self.b._emit(IRInstr(op='mov', dst=_swiz_op(dst, lanes[li]), srcs=(a,)))
            return dst
        # Unknown call fallback: merge argument tags
        dst = self.b._new_tmp()
        if args:
            self.b._emit(IRInstr(op='add', dst=dst, srcs=tuple(args[:2])) if len(args) >= 2 else IRInstr(op='mov', dst=dst, srcs=(args[0],)))
        return dst

    def _inline_call(self, fn: _FuncDef, raw_arg_toks: list[list[_Tok]]) -> Operand:
        saved_env = self.b.env
        saved_ret = self.b.ret_target
        ret_op = self.b._new_tmp()
        new_env: dict[str, Operand] = {}
        out_bindings: list[tuple[list[_Tok], Operand]] = []

        for idx, p in enumerate(fn.params):
            if idx >= len(raw_arg_toks):
                new_env[p.name] = self.b._new_var(p.name)
                continue
            if p.direction in ('out', 'inout'):
                lval = self.b._eval_lvalue(raw_arg_toks[idx])
                if lval is None:
                    lval = self.b._new_var(p.name)
                new_env[p.name] = lval
                out_bindings.append((raw_arg_toks[idx], lval))
            else:
                arg_op = self.b._eval_expr(raw_arg_toks[idx])
                new_env[p.name] = arg_op

        self.b.env = new_env
        self.b.ret_target = ret_op
        self.b._call_depth += 1
        self.b._active_calls.add(fn.name)
        try:
            self.b._lower_block(fn.body)
        finally:
            self.b._active_calls.discard(fn.name)
            self.b._call_depth -= 1
            self.b.env = saved_env
            self.b.ret_target = saved_ret
        return ret_op


def parse_hlsl(text: str, *, filename: str | None = None) -> IRProgram:
    """Parse HLSL shader text into a unified :class:`IRProgram`."""
    prog = IRProgram(filename=filename, confidence='high')
    cleaned, defines = _preprocess_hlsl(text)
    if not cleaned.strip():
        prog.confidence = 'low'
        prog.notes.append('empty HLSL source')
        return prog

    res_by_name: dict[str, ResourceDecl] = {}
    ini_names: set[str] = {'IniParams'}
    uav_names: set[str] = set()
    cb_vars: dict[str, ResourceDecl] = {}

    for m in _REGISTER_DECL_RE.finditer(cleaned):
        kind_kw, name, arr_expr, reg_cls, slot_s = m.groups()
        slot = int(slot_s)
        arr_sz = _eval_int_define(arr_expr, defines) if arr_expr else 1
        if reg_cls.lower() == 't' and not kind_kw.lower().startswith('rw'):
            if slot == INI_PARAMS_SLOT:
                ini_names.add(name)
            decl = ResourceDecl(slot=slot, name=name, kind='texture', array_size=arr_sz)
            res_by_name[name] = decl
            for k in range(max(1, arr_sz)):
                s_k = slot + k
                rname = f'{name}[{k}]' if arr_sz > 1 else name
                prog.resources.append(ResourceDecl(slot=s_k, name=rname, kind='texture'))
                prog.slot_names.setdefault(s_k, rname)
            if arr_sz > 1:
                prog.resource_arrays[name] = (slot, arr_sz)
        elif reg_cls.lower() == 'u' or kind_kw.lower().startswith(('rw', 'append', 'consume')):
            kw_low = kind_kw.lower()
            if 'texture' in kw_low:
                uav_dim = kw_low[2:] if kw_low.startswith('rw') else kw_low
            elif 'byteaddress' in kw_low:
                uav_dim = 'raw_buffer'
            elif 'structured' in kw_low:
                uav_dim = 'structured_buffer'
            else:
                uav_dim = 'buffer'
            decl = ResourceDecl(slot=slot, name=name, kind='uav', dim=uav_dim, is_uav=True, array_size=arr_sz)
            res_by_name[name] = decl
            uav_names.add(name)
            prog.uavs.append(decl)
            prog.slot_names.setdefault(slot, name)

    for m in _CBUFFER_RE.finditer(cleaned):
        cb_name, slot_s, body = m.groups()
        slot = int(slot_s) if slot_s is not None else 0
        decl = ResourceDecl(slot=slot, name=cb_name, kind='cbuffer')
        prog.cbuffers.append(decl)
        for fm in _FIELD_RE.finditer(body):
            cb_vars[fm.group(2)] = decl

    # Collect structs and field semantics
    structs: dict[str, list[tuple[str, str, str]]] = {}
    for m in _STRUCT_RE.finditer(cleaned):
        sname, body = m.groups()
        fields: list[tuple[str, str, str]] = []
        for fm in _FIELD_RE.finditer(body):
            fields.append((fm.group(1), fm.group(2), fm.group(3) or ''))
        structs[sname] = fields

    # IniParams rows & time variable hints from text
    for m in _INI_INDEX_RE.finditer(cleaned):
        prog.ini_params_reads.add(int(m.group(1)))
    for m in _INI_LOAD_INT2_RE.finditer(cleaned):
        prog.ini_params_reads.add(int(m.group(1)))
    for name in ini_names:
        for m in re.finditer(rf'\b{re.escape(name)}\s*{_INI_LOAD_HEX_RE.pattern}', cleaned, re.I):
            raw = m.group(1)
            prog.ini_params_reads.add(int(raw, 16) if raw.lower().startswith('0x') else int(raw))
    for m in _TIME_NAME_RE.finditer(cleaned):
        prog.time_names.add(m.group(0))
    for m in _TIME_ROW_RE.finditer(cleaned):
        row = int(m.group(1))
        if row in prog.ini_params_reads:
            prog.text_time_indices.add(row)

    # Extract functions
    toks = _tokenize(cleaned)
    all_funcs = _extract_functions(toks)
    funcs_by_name: dict[str, _FuncDef] = {}
    entry_funcs: list[tuple[str, _FuncDef]] = []

    for fn in all_funcs:
        st = _infer_entry_stage(fn, structs)
        if fn.name == 'main' or st in ('vs', 'ps', 'cs'):
            if fn.name == 'main' or (st and fn.ret_semantic):
                entry_funcs.append((st or 'ps', fn))
                continue
        funcs_by_name[fn.name] = fn

    # Check if there is a clip/discard-only PS entry (e.g. shadow_a.hlsl void main(ShadowA i))
    stage_order: list[str] = []
    builder = _HLSLBuilder(prog, structs, funcs_by_name, res_by_name, ini_names, uav_names, cb_vars, defines)

    if entry_funcs:
        for st, fn in entry_funcs:
            if not st:
                st = 'ps'
            if st not in stage_order:
                stage_order.append(st)
            builder.lower_entry(fn, st)
    elif all_funcs:
        # Helper library file (e.g. opacity.hlsli): lower all functions so facts are visible.
        prog.confidence = 'medium'
        prog.notes.append('no entry point found; analyzed helper functions')
        for fn in all_funcs:
            builder.lower_entry(fn, 'ps', is_helper=True)
        if prog.instructions:
            stage_order.append('ps')
    else:
        prog.confidence = 'low'
        prog.notes.append('no HLSL functions parsed')

    # Render targets from SV_TargetN semantics
    rt_set: set[str] = set()
    for _reg, sem in prog.reg_output_semantics.items():
        if sem.upper().startswith('SV_TARGET'):
            rt_set.add(sem.upper())
    prog.render_targets = len(rt_set)

    # Finalize stages
    if not stage_order:
        if prog.has_compute_semantic:
            stage_order.append('cs')
        if prog.render_targets > 0:
            stage_order.append('ps')
        if prog.has_position_input or prog.has_vertex_id_input:
            stage_order.append('vs')
    prog.stages = tuple(stage_order)
    if len(stage_order) > 1:
        prog.stage = ShaderStage.MULTI
    elif stage_order:
        prog.stage = {'vs': ShaderStage.VS, 'ps': ShaderStage.PS, 'cs': ShaderStage.CS}.get(stage_order[0], ShaderStage.UNKNOWN)
    else:
        prog.stage = ShaderStage.UNKNOWN

    if len(all_funcs) == len(entry_funcs) == 1 and not (prog.uav_texture_writes or prog.ini_params_reads):
        prog.transfer = buffer_transfer(cleaned, entry_funcs[0][1], structs, prog.stage.value)
    return prog


__all__ = ['parse_hlsl', 'strip_comments']
