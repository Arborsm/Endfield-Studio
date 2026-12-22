"""DXBC binary (SM4/SM5) and disassembly text frontends producing unified IR."""
from __future__ import annotations

import re
import struct

from studio.pipeline.efmi.shader_ir.ir import (
    INI_PARAMS_SLOT,
    IRInstr,
    IRProgram,
    LANES,
    Operand,
    PRIVATE_SLOT_MIN,
    ResourceDecl,
    ShaderStage,
    SigElement,
)

# ---------------------------------------------------------------------------
# D3D10/11 SM4/SM5 bytecode constants (d3d10TokenizedProgramFormat.hpp)
# ---------------------------------------------------------------------------

_OP_NAMES: dict[int, str] = {
    0: 'add',
    1: 'and',
    2: 'break',
    3: 'breakc',
    4: 'call',
    5: 'callc',
    6: 'case',
    7: 'continue',
    8: 'continuec',
    9: 'cut',
    10: 'default',
    11: 'deriv_rtx',
    12: 'deriv_rty',
    13: 'discard',
    14: 'div',
    15: 'dp2',
    16: 'dp3',
    17: 'dp4',
    18: 'else',
    19: 'emit',
    20: 'emitthencut',
    21: 'endif',
    22: 'endloop',
    23: 'endswitch',
    24: 'eq',
    25: 'exp',
    26: 'frc',
    27: 'ftoi',
    28: 'ftou',
    29: 'ge',
    30: 'iadd',
    31: 'if',
    32: 'ieq',
    33: 'ige',
    34: 'ilt',
    35: 'imad',
    36: 'imax',
    37: 'imin',
    38: 'imul',
    39: 'ine',
    40: 'ineg',
    41: 'ishl',
    42: 'ishr',
    43: 'itof',
    44: 'label',
    45: 'ld',
    46: 'ld_ms',
    47: 'log',
    48: 'loop',
    49: 'lt',
    50: 'mad',
    51: 'max',
    52: 'min',
    53: 'customdata',
    54: 'mov',
    55: 'movc',
    56: 'mul',
    57: 'ne',
    58: 'nop',
    59: 'not',
    60: 'or',
    61: 'resinfo',
    62: 'ret',
    63: 'retc',
    64: 'round_ne',
    65: 'round_ni',
    66: 'round_pi',
    67: 'round_z',
    68: 'rsq',
    69: 'sample',
    70: 'sample_c',
    71: 'sample_c_lz',
    72: 'sample_l',
    73: 'sample_d',
    74: 'sample_b',
    75: 'sqrt',
    76: 'switch',
    77: 'sincos',
    78: 'udiv',
    79: 'ult',
    80: 'uge',
    81: 'umul',
    82: 'umad',
    83: 'umax',
    84: 'umin',
    85: 'ushr',
    86: 'utof',
    87: 'xor',
    88: 'dcl_resource',
    89: 'dcl_constantbuffer',
    90: 'dcl_sampler',
    91: 'dcl_indexrange',
    92: 'dcl_gs_output_primitive_topology',
    93: 'dcl_gs_input_primitive',
    94: 'dcl_max_output_vertex_count',
    95: 'dcl_input',
    96: 'dcl_input_sgv',
    97: 'dcl_input_siv',
    98: 'dcl_input_ps',
    99: 'dcl_input_ps_sgv',
    100: 'dcl_input_ps_siv',
    101: 'dcl_output',
    102: 'dcl_output_sgv',
    103: 'dcl_output_siv',
    104: 'dcl_temps',
    105: 'dcl_indexable_temp',
    106: 'dcl_globalflags',
    131: 'deriv_rtx_coarse',
    132: 'deriv_rtx_fine',
    133: 'deriv_rty_coarse',
    134: 'deriv_rty_fine',
    139: 'rcp',
    140: 'f32tof16',
    141: 'f16tof32',
    142: 'swapc',
    143: 'gather4',
    144: 'dcl_stream',
    145: 'emit_stream',
    146: 'cut_stream',
    155: 'dcl_thread_group',
    156: 'dcl_uav_typed',
    157: 'dcl_uav_raw',
    158: 'dcl_uav_structured',
    159: 'dcl_tgsm_raw',
    160: 'dcl_tgsm_structured',
    161: 'dcl_resource_raw',
    162: 'dcl_resource_structured',
    163: 'ld_uav_typed',
    164: 'store_uav_typed',
    165: 'ld_raw',
    166: 'store_raw',
    167: 'ld_structured',
    168: 'store_structured',
    169: 'atomic_and',
    170: 'atomic_or',
    171: 'atomic_xor',
    172: 'atomic_cmp_store',
    173: 'atomic_iadd',
    174: 'atomic_imax',
    175: 'atomic_imin',
    176: 'atomic_umax',
    177: 'atomic_umin',
    178: 'imm_atomic_alloc',
    179: 'imm_atomic_consume',
    180: 'imm_atomic_iadd',
    181: 'imm_atomic_and',
    182: 'imm_atomic_or',
    183: 'imm_atomic_xor',
    184: 'imm_atomic_exch',
    185: 'imm_atomic_cmp_exch',
    186: 'imm_atomic_imax',
    187: 'imm_atomic_imin',
    188: 'imm_atomic_umax',
    189: 'imm_atomic_umin',
    190: 'sync',
    193: 'ld_ms',
    194: 'gather4_c',
    195: 'gather4_po',
    196: 'gather4_po_c',
}

_SYS_VALUE_NAMES: dict[int, str] = {
    0: '',
    1: 'SV_Position',
    2: 'SV_ClipDistance',
    3: 'SV_CullDistance',
    4: 'SV_RenderTargetArrayIndex',
    5: 'SV_ViewportArrayIndex',
    6: 'SV_VertexID',
    7: 'SV_PrimitiveID',
    8: 'SV_InstanceID',
    9: 'SV_IsFrontFace',
    10: 'SV_SampleIndex',
}

_RES_DIM_NAMES: dict[int, str] = {
    1: 'buffer',
    2: 'texture1d',
    3: 'texture2d',
    4: 'texture2dms',
    5: 'texture3d',
    6: 'texturecube',
    7: 'texture1darray',
    8: 'texture2darray',
    9: 'texture2dmsarray',
    10: 'texturecubearray',
    11: 'raw_buffer',
    12: 'structured_buffer',
}

# Program type encoded in upper 16 bits of SHEX/SHDR version token.
_PROG_TYPE_TO_STAGE: dict[int, tuple[ShaderStage, str]] = {
    0: (ShaderStage.PS, 'ps'),
    1: (ShaderStage.VS, 'vs'),
    2: (ShaderStage.UNKNOWN, 'gs'),
    3: (ShaderStage.UNKNOWN, 'hs'),
    4: (ShaderStage.UNKNOWN, 'ds'),
    5: (ShaderStage.CS, 'cs'),
}

# D3D operand type -> short prefix
_OPERAND_TYPE_PREFIX: dict[int, str] = {
    0: 'r',
    1: 'v',
    2: 'o',
    3: 'x',
    6: 's',
    7: 't',
    8: 'cb',
    11: 'vPrim',
    12: 'oDepth',
    13: 'null',
    15: 'oMask',
    30: 'u',
    31: 'g',
    32: 'vThreadID',
    33: 'vThreadGroupID',
    34: 'vThreadIDInGroup',
    35: 'vCoverage',
    36: 'vThreadIDInGroupFlattened',
}

# D3D10_SHADER_INPUT_TYPE in RDEF
_RDEF_CBUFFER = 0
_RDEF_TBUFFER = 1
_RDEF_TEXTURE = 2
_RDEF_SAMPLER = 3
_RDEF_UAV_TYPES = {4, 5, 6, 7, 8, 9, 10, 11}
_RDEF_SRV_BUFFER_TYPES = {5, 7, 9}


def _read_cstr(buf: bytes, offset: int) -> str:
    if offset < 0 or offset >= len(buf):
        return ''
    end = buf.find(b'\x00', offset)
    if end < 0:
        end = len(buf)
    return buf[offset:end].decode('ascii', errors='replace')


def _mask_bits_to_str(mask: int) -> str:
    out = ''.join(LANES[i] for i in range(4) if mask & (1 << i))
    return out or 'xyzw'


def _parse_sig_chunk(body: bytes, tag: str, direction: str) -> list[SigElement]:
    if len(body) < 8:
        return []
    count, _unk = struct.unpack_from('<II', body, 0)
    is_v1 = tag == 'ISG1' or tag == 'OSG1'
    stride = 32 if is_v1 else 24
    elems: list[SigElement] = []
    for i in range(count):
        off = 8 + i * stride
        if off + stride > len(body):
            break
        if is_v1:
            _stream, name_off, sem_idx, sys_val, _comp, reg, mask, _rw, _pad, _minp = struct.unpack_from(
                '<IIIIIIBBHI', body, off
            )
        else:
            name_off, sem_idx, sys_val, _comp, reg, mask, _rw, _pad = struct.unpack_from(
                '<IIIIIBBH', body, off
            )
        sem = _read_cstr(body, name_off)
        elems.append(SigElement(
            semantic=sem,
            index=sem_idx,
            register=reg,
            mask=_mask_bits_to_str(mask),
            sys_value=sys_val,
            direction=direction,
        ))
    return elems


def _parse_rdef_chunk(body: bytes, prog: IRProgram) -> None:
    if len(body) < 28:
        return
    cb_cnt, cb_off, res_cnt, res_off = struct.unpack_from('<IIII', body, 0)
    _ = cb_cnt, cb_off
    for i in range(res_cnt):
        off = res_off + i * 32
        if off + 32 > len(body):
            break
        name_off, rtype, _ret, dim, _num_samp, bind_pt, bind_cnt, _flags = struct.unpack_from('<IIIIIIII', body, off)
        name = _read_cstr(body, name_off)
        if rtype == _RDEF_SAMPLER:
            continue
        if rtype == _RDEF_CBUFFER:
            prog.cbuffers.append(ResourceDecl(slot=bind_pt, name=name, kind='cbuffer', array_size=max(1, bind_cnt)))
        elif rtype == _RDEF_TBUFFER:
            prog.resources.append(ResourceDecl(slot=bind_pt, name=name, kind='buffer', array_size=max(1, bind_cnt)))
            prog.slot_names.setdefault(bind_pt, name)
        elif rtype == _RDEF_TEXTURE:
            dim_str = _RES_DIM_NAMES.get(dim, '')
            for k in range(max(1, bind_cnt)):
                slot = bind_pt + k
                rname = f'{name}[{k}]' if bind_cnt > 1 else name
                prog.resources.append(ResourceDecl(slot=slot, name=rname, kind='texture', dim=dim_str))
                prog.slot_names.setdefault(slot, rname)
        elif rtype in _RDEF_UAV_TYPES:
            if rtype == 4:
                dim_str = _RES_DIM_NAMES.get(dim, '')
            elif rtype == 8:
                dim_str = 'raw_buffer'
            else:
                dim_str = 'structured_buffer'
            prog.uavs.append(ResourceDecl(slot=bind_pt, name=name, kind='uav', dim=dim_str, is_uav=True, array_size=max(1, bind_cnt)))
            prog.slot_names.setdefault(bind_pt, name)
        else:
            prog.resources.append(ResourceDecl(slot=bind_pt, name=name, kind='buffer', array_size=max(1, bind_cnt)))
            prog.slot_names.setdefault(bind_pt, name)


def _decode_operand(toks: tuple[int, ...], pos: int, end: int, *, is_int_imm: bool = False) -> tuple[Operand, int]:
    """Decode one SM4/SM5 operand starting at ``pos`` and return ``(Operand, next_pos)``."""
    if pos >= end:
        return Operand(kind='reg', name='null'), end
    tok = toks[pos]
    pos += 1
    num_comp = tok & 0x3
    sel_mode = (tok >> 2) & 0x3
    op_type = (tok >> 12) & 0xFF
    index_dim = (tok >> 20) & 0x3
    extended = bool(tok & 0x80000000)

    neg = False
    abs_ = False
    while extended and pos < end:
        ext = toks[pos]
        pos += 1
        ext_type = ext & 0x3F
        if ext_type == 1:  # OPERAND_EXTENDED_MODIFIER
            mod = (ext >> 6) & 0xFF
            if mod & 1:
                neg = True
            if mod & 2:
                abs_ = True
        extended = bool(ext & 0x80000000)

    # Mask / swizzle
    mask = 'xyzw'
    swizzle = 'xyzw'
    if num_comp == 1:
        mask = 'x'
        swizzle = 'xxxx'
    elif num_comp == 2:
        if sel_mode == 0:  # mask
            mask = _mask_bits_to_str((tok >> 4) & 0xF)
            swizzle = mask
        elif sel_mode == 1:  # swizzle
            s0 = (tok >> 4) & 0x3
            s1 = (tok >> 6) & 0x3
            s2 = (tok >> 8) & 0x3
            s3 = (tok >> 10) & 0x3
            swizzle = f'{LANES[s0]}{LANES[s1]}{LANES[s2]}{LANES[s3]}'
            mask = swizzle
        elif sel_mode == 2:  # scalar select
            sc = (tok >> 4) & 0x3
            ch = LANES[sc]
            swizzle = ch * 4
            mask = ch

    # Immediates
    if op_type == 4:  # IMMEDIATE32
        count = 1 if num_comp == 1 else (4 if num_comp == 2 else 0)
        vals: list[float] = []
        for _ in range(count):
            if pos >= end:
                break
            raw = toks[pos]
            pos += 1
            if is_int_imm:
                # Store signed 32-bit int as float for threshold/row math.
                ival = raw - 0x100000000 if raw >= 0x80000000 else raw
                vals.append(float(ival))
            else:
                fval = struct.unpack('<f', struct.pack('<I', raw))[0]
                # Some instructions (ld coord, ieq, ult) encode small integers as bit-pattern ints
                # even when opcode isn't flagged integer; keep float if normal finite float else int.
                if raw != 0 and (0 < (raw & 0x7FFFFFFF) < 0x00800000):
                    ival = raw - 0x100000000 if raw >= 0x80000000 else raw
                    vals.append(float(ival))
                else:
                    vals.append(float(fval))
        return Operand(kind='imm', imm=tuple(vals), mask=mask, swizzle=swizzle, neg=neg, abs_=abs_, is_int=is_int_imm), pos

    if op_type == 5:  # IMMEDIATE64
        count = 1 if num_comp == 1 else 2
        vals = []
        for _ in range(count):
            if pos + 2 > end:
                break
            lo, hi = toks[pos], toks[pos + 1]
            pos += 2
            vals.append(struct.unpack('<d', struct.pack('<II', lo, hi))[0])
        return Operand(kind='imm', imm=tuple(vals), mask=mask, swizzle=swizzle, neg=neg, abs_=abs_), pos

    # Indices
    indices: list[tuple[int | None, Operand | None]] = []
    for dim_i in range(index_dim):
        rep = (tok >> (22 + dim_i * 3)) & 0x7
        if rep == 0:  # IMM32
            if pos < end:
                indices.append((toks[pos], None))
                pos += 1
        elif rep == 1:  # IMM64
            if pos + 2 <= end:
                val = toks[pos] | (toks[pos + 1] << 32)
                pos += 2
                indices.append((val, None))
        elif rep == 2:  # RELATIVE
            sub, pos = _decode_operand(toks, pos, end)
            indices.append((None, sub))
        elif rep == 3:  # IMM32_PLUS_RELATIVE
            if pos < end:
                imm_v = toks[pos]
                pos += 1
                sub, pos = _decode_operand(toks, pos, end)
                indices.append((imm_v, sub))
        elif rep == 4:  # IMM64_PLUS_RELATIVE
            if pos + 2 <= end:
                imm_v = toks[pos] | (toks[pos + 1] << 32)
                pos += 2
                sub, pos = _decode_operand(toks, pos, end)
                indices.append((imm_v, sub))

    prefix = _OPERAND_TYPE_PREFIX.get(op_type, f'op{op_type}_')
    if op_type == 13:  # NULL
        return Operand(kind='reg', name='null', mask=mask, swizzle=swizzle), pos
    if op_type == 8:  # CONSTANT_BUFFER
        cb_slot = indices[0][0] if indices else None
        row_idx = indices[1][0] if len(indices) > 1 else None
        row_op = indices[1][1] if len(indices) > 1 else None
        return Operand(
            kind='cb',
            name=f'cb{cb_slot}' if cb_slot is not None else 'cb',
            slot=cb_slot,
            index=row_idx,
            index_operand=row_op,
            mask=mask,
            swizzle=swizzle,
            neg=neg,
            abs_=abs_,
        ), pos
    if op_type == 7:  # RESOURCE
        slot = indices[0][0] if indices else None
        return Operand(
            kind='res',
            name=f't{slot}' if slot is not None else 't',
            slot=slot,
            mask=mask,
            swizzle=swizzle,
        ), pos
    if op_type == 30:  # UAV
        slot = indices[0][0] if indices else None
        return Operand(
            kind='uav',
            name=f'u{slot}' if slot is not None else 'u',
            slot=slot,
            mask=mask,
            swizzle=swizzle,
        ), pos
    if op_type in (32, 33, 34, 35, 36):
        return Operand(kind='reg', name=prefix, mask=mask, swizzle=swizzle, neg=neg, abs_=abs_), pos
    if op_type in (12, 15, 11):
        return Operand(kind='reg', name=prefix, mask=mask, swizzle=swizzle), pos

    # General register: rN, vN, oN, xN, sN, gN
    reg_idx = indices[0][0] if indices else None
    reg_op = indices[0][1] if indices else None
    name = f'{prefix}{reg_idx}' if reg_idx is not None else prefix
    return Operand(
        kind='reg',
        name=name,
        mask=mask,
        swizzle=swizzle,
        index=indices[1][0] if len(indices) > 1 else None,
        index_operand=reg_op or (indices[1][1] if len(indices) > 1 else None),
        neg=neg,
        abs_=abs_,
    ), pos


_INT_IMM_OPS = frozenset({
    'ld', 'ld_ms', 'ld_raw', 'ld_structured', 'ld_uav_typed',
    'store_raw', 'store_structured', 'store_uav_typed',
    'iadd', 'ieq', 'ige', 'ilt', 'imad', 'imax', 'imin', 'imul', 'ine', 'ineg',
    'ishl', 'ishr', 'itof', 'udiv', 'ult', 'uge', 'umul', 'umad', 'umax', 'umin',
    'ushr', 'utof', 'resinfo',
})


def parse_dxbc_bytes(data: bytes, *, filename: str | None = None) -> IRProgram:
    """Parse a compiled DXBC SM4/SM5 container into a unified :class:`IRProgram`."""
    prog = IRProgram(filename=filename, confidence='high')
    if len(data) < 32 or data[:4] != b'DXBC':
        prog.confidence = 'low'
        prog.notes.append('not a valid DXBC container')
        return prog

    total_size, chunk_count = struct.unpack_from('<II', data, 24)
    if chunk_count > 64 or 32 + chunk_count * 4 > len(data):
        prog.confidence = 'low'
        prog.notes.append('truncated DXBC chunk table')
        return prog
    if total_size > len(data):
        prog.confidence = 'medium'
        prog.notes.append('DXBC header total_size exceeds buffer length')

    offsets = struct.unpack_from(f'<{chunk_count}I', data, 32)
    shex_body: bytes | None = None

    for off in offsets:
        if off + 8 > len(data):
            prog.confidence = 'medium'
            continue
        tag = data[off:off + 4].decode('ascii', errors='replace')
        size = struct.unpack_from('<I', data, off + 4)[0]
        if off + 8 + size > len(data):
            prog.confidence = 'medium'
            continue
        body = data[off + 8:off + 8 + size]
        if tag == 'RDEF':
            _parse_rdef_chunk(body, prog)
        elif tag in ('ISGN', 'ISG1'):
            prog.inputs.extend(_parse_sig_chunk(body, tag, 'in'))
        elif tag in ('OSGN', 'OSG1'):
            prog.outputs.extend(_parse_sig_chunk(body, tag, 'out'))
        elif tag in ('SHDR', 'SHEX'):
            shex_body = body

    # Populate stage/signature flags
    for sig in prog.inputs:
        sem_u = sig.full_semantic.upper()
        if sem_u.startswith('POSITION'):
            prog.has_position_input = True
        elif sem_u.startswith('SV_VERTEXID'):
            prog.has_vertex_id_input = True
        elif sem_u.startswith('SV_DISPATCHTHREADID') or sem_u.startswith('SV_GROUPTHREADID'):
            prog.has_compute_semantic = True
    rt_ids: set[int] = set()
    for sig in prog.outputs:
        sem_u = sig.full_semantic.upper()
        if sem_u.startswith('SV_TARGET'):
            rt_ids.add(sig.index)
        elif sem_u.startswith('SV_POSITION'):
            prog.writes_sv_position = True
    prog.render_targets = len(rt_ids)

    if shex_body is None or len(shex_body) < 8:
        prog.confidence = 'medium'
        prog.notes.append('missing SHDR/SHEX bytecode chunk')
        return prog

    ver, dword_len = struct.unpack_from('<II', shex_body, 0)
    prog_type = (ver >> 16) & 0xFFFF
    stage_enum, stage_str = _PROG_TYPE_TO_STAGE.get(prog_type, (ShaderStage.UNKNOWN, ''))
    prog.stage = stage_enum
    if stage_str:
        prog.stages = (stage_str,)

    max_dwords = min(dword_len, len(shex_body) // 4)
    if max_dwords < 2:
        prog.confidence = 'low'
        prog.notes.append('empty SHDR/SHEX token stream')
        return prog

    toks = struct.unpack_from(f'<{max_dwords - 2}I', shex_body, 8)
    _decode_shex_tokens(toks, prog)
    return prog


def _decode_shex_tokens(toks: tuple[int, ...], prog: IRProgram) -> None:
    i = 0
    n = len(toks)
    declared_tex: dict[int, ResourceDecl] = {r.slot: r for r in prog.resources}
    declared_uav: dict[int, ResourceDecl] = {r.slot: r for r in prog.uavs}

    while i < n:
        t0 = toks[i]
        op_id = t0 & 0x7FF
        op_name = _OP_NAMES.get(op_id, f'op_{op_id}')
        saturate = bool(t0 & 0x2000)
        cond_nz = bool(t0 & 0x40000) if op_name in ('if', 'discard', 'breakc', 'continuec', 'retc', 'callc') else None

        if op_name == 'customdata':
            if i + 1 >= n:
                break
            length = toks[i + 1]
            i += max(2, length)
            continue
        if op_name == 'dcl_globalflags':
            i += 1
            continue

        length = (t0 >> 24) & 0x7F
        if length == 0:
            prog.notes.append(f'zero-length token at dword {i} (op={op_id})')
            break
        end = min(i + length, n)

        pos = i + 1
        extended = bool(t0 & 0x80000000)
        res_dim_str = ''
        while extended and pos < end:
            ext = toks[pos]
            pos += 1
            ext_type = ext & 0x3F
            if ext_type == 2:  # RESOURCE_DIM
                dim_val = (ext >> 6) & 0x1F
                res_dim_str = _RES_DIM_NAMES.get(dim_val, '')
            extended = bool(ext & 0x80000000)

        is_int = op_name in _INT_IMM_OPS
        operands: list[Operand] = []
        if op_name in ('dcl_temps', 'dcl_indexable_temp', 'dcl_thread_group',
                       'dcl_gs_output_primitive_topology', 'dcl_gs_input_primitive',
                       'dcl_max_output_vertex_count', 'dcl_stream', 'dcl_indexrange'):
            i = end
            continue
        if op_name in ('dcl_input_ps_siv', 'dcl_input_ps_sgv', 'dcl_input_siv', 'dcl_input_sgv',
                       'dcl_output_siv', 'dcl_output_sgv'):
            reg_op, pos = _decode_operand(toks, pos, end, is_int_imm=True)
            sys_val = toks[pos] if pos < end else 0
            sem = _SYS_VALUE_NAMES.get(sys_val, f'SV_{sys_val}')
            if op_name.startswith('dcl_input'):
                prog.reg_input_semantics.setdefault(reg_op.name, sem)
                if sem == 'SV_VertexID':
                    prog.has_vertex_id_input = True
            else:
                prog.reg_output_semantics.setdefault(reg_op.name, sem)
                if sem == 'SV_Position':
                    prog.writes_sv_position = True
            i = end
            continue
        if op_name in ('dcl_resource', 'dcl_resource_raw', 'dcl_resource_structured'):
            res_op, _ = _decode_operand(toks, pos, end, is_int_imm=True)
            if res_op.slot is not None and res_op.slot not in declared_tex:
                decl = ResourceDecl(slot=res_op.slot, name=f't{res_op.slot}', kind='texture', dim=res_dim_str)
                prog.resources.append(decl)
                declared_tex[res_op.slot] = decl
                prog.slot_names.setdefault(res_op.slot, decl.name)
            i = end
            continue
        if op_name in ('dcl_uav_typed', 'dcl_uav_raw', 'dcl_uav_structured'):
            uav_op, _ = _decode_operand(toks, pos, end, is_int_imm=True)
            if op_name == 'dcl_uav_raw':
                uav_dim = 'raw_buffer'
            elif op_name == 'dcl_uav_structured':
                uav_dim = 'structured_buffer'
            else:
                uav_dim = res_dim_str or 'texture'
            if uav_op.slot is not None and uav_op.slot not in declared_uav:
                decl = ResourceDecl(slot=uav_op.slot, name=f'u{uav_op.slot}', kind='uav', dim=uav_dim, is_uav=True)
                prog.uavs.append(decl)
                declared_uav[uav_op.slot] = decl
                prog.slot_names.setdefault(uav_op.slot, decl.name)
            elif uav_op.slot is not None and not declared_uav[uav_op.slot].dim:
                idx = next((idx for idx, d in enumerate(prog.uavs) if d.slot == uav_op.slot), None)
                if idx is not None:
                    old = prog.uavs[idx]
                    prog.uavs[idx] = ResourceDecl(slot=old.slot, name=old.name, kind=old.kind, dim=uav_dim, is_uav=True, array_size=old.array_size)
                    declared_uav[uav_op.slot] = prog.uavs[idx]
            i = end
            continue
        if op_name == 'dcl_input' and prog.stage == ShaderStage.VS:
            prog.has_vertex_stream_input = True
            i = end
            continue
        if op_name in ('dcl_constantbuffer', 'dcl_sampler', 'dcl_input', 'dcl_input_ps', 'dcl_output',
                       'dcl_tgsm_raw', 'dcl_tgsm_structured'):
            i = end
            continue

        while pos < end:
            opnd, pos = _decode_operand(toks, pos, end, is_int_imm=is_int)
            operands.append(opnd)

        _emit_dxbc_instr(prog, op_name, operands, saturate=saturate, cond_nz=cond_nz)
        i = end


def _emit_dxbc_instr(
    prog: IRProgram,
    op_name: str,
    operands: list[Operand],
    *,
    saturate: bool = False,
    cond_nz: bool | None = None,
    raw: str = '',
) -> None:
    if op_name in ('nop', 'ret', 'label', 'loop', 'endloop', 'switch', 'endswitch', 'case', 'default'):
        return
    if op_name in ('if', 'discard', 'breakc', 'continuec', 'retc'):
        prog.instructions.append(IRInstr(
            op=op_name,
            srcs=(operands[0],) if operands else (),
            cond_nz=cond_nz,
            raw=raw,
        ))
        return
    if op_name in ('else', 'endif'):
        prog.instructions.append(IRInstr(op=op_name, raw=raw))
        return
    if op_name in ('store_uav_typed', 'store_raw', 'store_structured'):
        slot = operands[0].slot if operands and operands[0].slot is not None else None
        prog.uav_writes = True
        if op_name in ('store_raw', 'store_structured'):
            prog.uav_buffer_writes = True
        else:
            uav_decl = next((d for d in prog.uavs if d.slot == slot), None) if slot is not None else None
            dim_low = (uav_decl.dim if uav_decl else '').lower()
            if 'texture' in dim_low:
                prog.uav_texture_writes = True
            elif 'buffer' in dim_low:
                prog.uav_buffer_writes = True
            else:
                prog.uav_texture_writes = True
        prog.instructions.append(IRInstr(
            op=op_name,
            dst=operands[0] if operands else None,
            srcs=tuple(operands[1:]),
            resource_slot=slot,
            resource_name=f'u{slot}' if slot is not None else '',
            raw=raw,
        ))
        return
    if op_name in ('resinfo',):
        # resinfo dst, mip, resource
        prog.uses_resinfo = True
        res_op = next((o for o in operands if o.kind == 'res'), None)
        slot = res_op.slot if res_op is not None else None
        prog.instructions.append(IRInstr(
            op='resinfo',
            dst=operands[0] if operands else None,
            srcs=tuple(o for o in operands[1:] if o.kind != 'res'),
            resource_slot=slot,
            resource_name=prog.slot_names.get(slot, f't{slot}') if slot is not None else '',
            raw=raw,
        ))
        return
    if op_name in ('sample', 'sample_l', 'sample_d', 'sample_b', 'sample_c', 'sample_c_lz',
                   'gather4', 'gather4_c', 'gather4_po', 'gather4_po_c',
                   'ld', 'ld_ms', 'ld_raw', 'ld_structured', 'ld_uav_typed'):
        # dst, coord, resource [, sampler [, lod/bias/dx/dy]]
        dst = operands[0] if operands else None
        res_op = next((o for o in operands[1:] if o.kind in ('res', 'uav')), None)
        slot = res_op.slot if res_op is not None else None
        srcs = tuple(o for o in operands[1:] if o.kind not in ('res', 'uav') and not (o.kind == 'reg' and o.name.startswith('s') and o.name[1:].isdigit()))
        prog.instructions.append(IRInstr(
            op=op_name,
            dst=dst,
            srcs=srcs,
            resource_slot=slot,
            resource_name=prog.slot_names.get(slot, f't{slot}') if slot is not None else '',
            raw=raw,
        ))
        return
    if op_name == 'swapc' and len(operands) >= 5:
        prog.instructions.append(IRInstr(
            op='swapc',
            dst=operands[0],
            secondary_dst=operands[1],
            srcs=tuple(operands[2:5]),
            raw=raw,
        ))
        return
    if op_name in ('imul', 'udiv') and len(operands) >= 4:
        prog.instructions.append(IRInstr(
            op=op_name,
            dst=operands[0] if operands[0].name != 'null' else operands[1],
            srcs=tuple(operands[2:]),
            saturate=saturate,
            raw=raw,
        ))
        return
    if operands:
        prog.instructions.append(IRInstr(
            op=op_name,
            dst=operands[0],
            srcs=tuple(operands[1:]),
            saturate=saturate,
            raw=raw,
        ))


# ---------------------------------------------------------------------------
# DXBC assembly text frontend (fxc / 3DMigoto disassembly)
# ---------------------------------------------------------------------------

_STAGE_HEADER_RE = re.compile(r'^\s*(ps|vs|cs|gs|hs|ds)_(\d+_\d+)\s*$', re.I)
_DCL_RES_RE = re.compile(r'^\s*dcl_resource_(\w+)(?:\s*\([^)]*\))?\s+t(\d+)\b', re.I)
_DCL_UAV_RE = re.compile(r'^\s*dcl_uav_(\w+)(?:\s*\([^)]*\))?\s+u(\d+)\b', re.I)
_DCL_CB_RE = re.compile(r'^\s*dcl_constantbuffer\s+cb(\d+)\s*\[\s*(\d+)\s*\]', re.I)
_DCL_IN_PS_SIV_RE = re.compile(r'^\s*dcl_input_ps_s[ig]v\s+(?:\w+\s+)*(v\d+)(?:\.[xyzw]+)?\s*,\s*(\w+)', re.I)
_DCL_IN_SIV_RE = re.compile(r'^\s*dcl_input_s[ig]v\s+(v\d+)(?:\.[xyzw]+)?\s*,\s*(\w+)', re.I)
_DCL_IN_STREAM_RE = re.compile(r'^\s*dcl_input\s+(v\d+)\b', re.I)
_DCL_OUT_SIV_RE = re.compile(r'^\s*dcl_output_s[ig]v\s+(o\d+)(?:\.[xyzw]+)?\s*,\s*(\w+)', re.I)
_SIG_TABLE_LINE_RE = re.compile(
    r'^\s*//\s*(SV_\w+|TEXCOORD|POSITION|NORMAL|TANGENT|BINORMAL|COLOR|BLENDWEIGHTS?|BLENDINDICES)\s+(\d+)\s+([xyzw]+)\s+(\d+)\s+',
    re.I,
)
_ASM_IMM_RE = re.compile(r'^l\(([^)]*)\)$', re.I)
_ASM_CB_RE = re.compile(r'^cb(\d+)\[\s*(.+?)\s*\](?:\.([xyzwrgba]+))?$', re.I)
_ASM_REG_RE = re.compile(r'^([rvoxstug]\d+|vThreadID\w*|vPrim|oDepth|oMask|null)(?:\.([xyzwrgba]+))?$', re.I)


def _split_top_level_commas(text: str) -> list[str]:
    parts: list[str] = []
    cur: list[str] = []
    depth = 0
    for ch in text:
        if ch in '([':
            depth += 1
        elif ch in ')]':
            depth = max(0, depth - 1)
        elif ch == ',' and depth == 0:
            item = ''.join(cur).strip()
            if item:
                parts.append(item)
            cur = []
            continue
        cur.append(ch)
    tail = ''.join(cur).strip()
    if tail:
        parts.append(tail)
    return parts


def _parse_asm_operand(token: str) -> Operand:
    raw = token.strip()
    neg = False
    abs_ = False
    if raw.startswith('-'):
        neg = True
        raw = raw[1:].strip()
    if raw.startswith('|') and raw.endswith('|'):
        abs_ = True
        raw = raw[1:-1].strip()

    m_imm = _ASM_IMM_RE.match(raw)
    if m_imm:
        vals: list[float] = []
        for part in m_imm.group(1).split(','):
            p = part.strip()
            if not p:
                continue
            try:
                vals.append(float(int(p, 16)) if p.lower().startswith('0x') else float(p))
            except ValueError:
                vals.append(0.0)
        return Operand(kind='imm', imm=tuple(vals), neg=neg, abs_=abs_)

    m_cb = _ASM_CB_RE.match(raw)
    if m_cb:
        slot = int(m_cb.group(1))
        idx_expr = m_cb.group(2).strip()
        swz = (m_cb.group(3) or 'xyzw').lower()
        idx_int: int | None = None
        idx_op: Operand | None = None
        if idx_expr.isdigit():
            idx_int = int(idx_expr)
        else:
            m_add = re.match(r'^(.+?)\s*\+\s*(\d+)$', idx_expr)
            if m_add:
                idx_op = _parse_asm_operand(m_add.group(1))
                idx_int = int(m_add.group(2))
            else:
                idx_op = _parse_asm_operand(idx_expr)
        return Operand(
            kind='cb',
            name=f'cb{slot}',
            slot=slot,
            index=idx_int,
            index_operand=idx_op,
            mask=swz,
            swizzle=swz,
            neg=neg,
            abs_=abs_,
        )

    m_reg = _ASM_REG_RE.match(raw)
    if m_reg:
        name = m_reg.group(1)
        swz = (m_reg.group(2) or 'xyzw').lower()
        if re.match(r'^t\d+$', name, re.I):
            return Operand(kind='res', name=name.lower(), slot=int(name[1:]), mask=swz, swizzle=swz)
        if re.match(r'^u\d+$', name, re.I):
            return Operand(kind='uav', name=name.lower(), slot=int(name[1:]), mask=swz, swizzle=swz)
        return Operand(kind='reg', name=name, mask=swz, swizzle=swz, neg=neg, abs_=abs_)

    return Operand(kind='sym', name=raw, neg=neg, abs_=abs_)


def _normalize_sv_name(raw_name: str) -> str:
    low = raw_name.lower()
    if low == 'position':
        return 'SV_Position'
    if low == 'vertexid':
        return 'SV_VertexID'
    if low == 'isfrontface':
        return 'SV_IsFrontFace'
    if low == 'primitiveid':
        return 'SV_PrimitiveID'
    if low == 'instanceid':
        return 'SV_InstanceID'
    return raw_name


def parse_dxbc_asm(text: str, *, filename: str | None = None) -> IRProgram:
    """Parse DXBC disassembly text into a unified :class:`IRProgram`."""
    prog = IRProgram(filename=filename, confidence='high')
    declared_tex: set[int] = set()
    declared_uav: set[int] = set()
    declared_cb: set[int] = set()
    sig_section = ''

    for raw_line in text.splitlines():
        # Parse fxc comment signature tables before stripping comments.
        stripped = raw_line.strip()
        if stripped.startswith('//'):
            low_c = stripped.lower()
            if 'input signature' in low_c:
                sig_section = 'in'
            elif 'output signature' in low_c:
                sig_section = 'out'
            elif 'resource bindings' in low_c:
                sig_section = ''
            elif sig_section in ('in', 'out'):
                m_sig = _SIG_TABLE_LINE_RE.match(raw_line)
                if m_sig:
                    sem, idx, mask, reg = m_sig.group(1), int(m_sig.group(2)), m_sig.group(3).lower(), int(m_sig.group(4))
                    elem = SigElement(semantic=sem, index=idx, register=reg, mask=mask, direction=sig_section)
                    if sig_section == 'in':
                        prog.inputs.append(elem)
                        prog.reg_input_semantics.setdefault(f'v{reg}', elem.full_semantic)
                        if sem.upper() == 'POSITION':
                            prog.has_position_input = True
                        elif sem.upper() == 'SV_VERTEXID':
                            prog.has_vertex_id_input = True
                    else:
                        prog.outputs.append(elem)
                        prog.reg_output_semantics.setdefault(f'o{reg}', elem.full_semantic)
                        if sem.upper() == 'SV_POSITION':
                            prog.writes_sv_position = True
            continue

        code = raw_line.split('//', 1)[0].strip()
        if not code:
            continue

        m_hdr = _STAGE_HEADER_RE.match(code)
        if m_hdr:
            st = m_hdr.group(1).lower()
            prog.stages = (st,)
            prog.stage = {'ps': ShaderStage.PS, 'vs': ShaderStage.VS, 'cs': ShaderStage.CS}.get(st, ShaderStage.UNKNOWN)
            continue

        m_res = _DCL_RES_RE.match(code)
        if m_res:
            dim, slot = m_res.group(1).lower(), int(m_res.group(2))
            if slot not in declared_tex:
                declared_tex.add(slot)
                prog.resources.append(ResourceDecl(slot=slot, name=f't{slot}', kind='texture', dim=dim))
                prog.slot_names.setdefault(slot, f't{slot}')
            continue

        m_uav = _DCL_UAV_RE.match(code)
        if m_uav:
            raw_dim, slot = m_uav.group(1).lower(), int(m_uav.group(2))
            if raw_dim == 'raw':
                uav_dim = 'raw_buffer'
            elif raw_dim == 'structured':
                uav_dim = 'structured_buffer'
            elif raw_dim.startswith('typed_'):
                uav_dim = raw_dim[len('typed_'):]
            else:
                uav_dim = raw_dim
            if slot not in declared_uav:
                declared_uav.add(slot)
                prog.uavs.append(ResourceDecl(slot=slot, name=f'u{slot}', kind='uav', dim=uav_dim, is_uav=True))
                prog.slot_names.setdefault(slot, f'u{slot}')
            continue

        m_cb = _DCL_CB_RE.match(code)
        if m_cb:
            slot = int(m_cb.group(1))
            if slot not in declared_cb:
                declared_cb.add(slot)
                prog.cbuffers.append(ResourceDecl(slot=slot, name=f'cb{slot}', kind='cbuffer'))
            continue

        m_in_ps = _DCL_IN_PS_SIV_RE.match(code)
        if m_in_ps:
            reg, sem = m_in_ps.group(1), _normalize_sv_name(m_in_ps.group(2))
            prog.reg_input_semantics.setdefault(reg, sem)
            if sem == 'SV_VertexID':
                prog.has_vertex_id_input = True
            continue

        m_in_siv = _DCL_IN_SIV_RE.match(code)
        if m_in_siv:
            reg, sem = m_in_siv.group(1), _normalize_sv_name(m_in_siv.group(2))
            prog.reg_input_semantics.setdefault(reg, sem)
            if sem == 'SV_VertexID':
                prog.has_vertex_id_input = True
            continue

        m_in_stream = _DCL_IN_STREAM_RE.match(code)
        if m_in_stream:
            if prog.stage in (ShaderStage.VS, ShaderStage.UNKNOWN):
                prog.has_vertex_stream_input = True
            continue

        m_out_siv = _DCL_OUT_SIV_RE.match(code)
        if m_out_siv:
            reg, sem = m_out_siv.group(1), _normalize_sv_name(m_out_siv.group(2))
            prog.reg_output_semantics.setdefault(reg, sem)
            if sem == 'SV_Position':
                prog.writes_sv_position = True
            continue

        if code.lower().startswith('dcl_'):
            if 'dcl_thread_group' in code.lower():
                prog.has_compute_semantic = True
                if prog.stage == ShaderStage.UNKNOWN:
                    prog.stage = ShaderStage.CS
                    prog.stages = ('cs',)
            continue

        # Instruction line: mnemonic[(_sat|_nz|_z|_indexable(...)|(...))] op1, op2, ...
        parts = code.split(None, 1)
        head = parts[0].lower()
        rest = parts[1] if len(parts) > 1 else ''
        # Strip trailing/embedded resource modifiers like sample_indexable(texture2d)(float,float,float,float)
        base_head = head.split('(', 1)[0]
        saturate = '_sat' in base_head
        cond_nz: bool | None = None
        if base_head.endswith('_nz'):
            cond_nz = True
            base_head = base_head[:-3]
        elif base_head.endswith('_z'):
            cond_nz = False
            base_head = base_head[:-2]
        base_head = base_head.replace('_sat', '').replace('_indexable', '').replace('_uint', '').replace('_float', '')
        # Handle sample_l_indexable etc.
        if base_head.endswith('_aoffimmi'):
            base_head = base_head[:-len('_aoffimmi')]

        operands = [_parse_asm_operand(tok) for tok in _split_top_level_commas(rest)] if rest else []
        # Ensure any referenced tN/uN not declared gets registered
        for opnd in operands:
            if opnd.kind == 'res' and opnd.slot is not None and opnd.slot not in declared_tex and opnd.slot != INI_PARAMS_SLOT:
                declared_tex.add(opnd.slot)
                prog.resources.append(ResourceDecl(slot=opnd.slot, name=f't{opnd.slot}', kind='texture'))
                prog.slot_names.setdefault(opnd.slot, f't{opnd.slot}')
            elif opnd.kind == 'uav' and opnd.slot is not None and opnd.slot not in declared_uav:
                declared_uav.add(opnd.slot)
                prog.uavs.append(ResourceDecl(slot=opnd.slot, name=f'u{opnd.slot}', kind='uav', is_uav=True))
                prog.slot_names.setdefault(opnd.slot, f'u{opnd.slot}')

        _emit_dxbc_instr(prog, base_head, operands, saturate=saturate, cond_nz=cond_nz, raw=code)

    rt_ids = {s.index for s in prog.outputs if s.full_semantic.upper().startswith('SV_TARGET')}
    if rt_ids:
        prog.render_targets = len(rt_ids)
    elif prog.stage == ShaderStage.PS:
        out_regs = {int(ins.dst.name[1:]) for ins in prog.instructions if ins.dst and re.match(r'^o\d+$', ins.dst.name)}
        prog.render_targets = len(out_regs)
    return prog


__all__ = ['parse_dxbc_bytes', 'parse_dxbc_asm', 'PRIVATE_SLOT_MIN']
