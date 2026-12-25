"""Narrow HLSL proofs for point-rasterized cbuffer captures and palette transfers."""
from __future__ import annotations

import re

from studio.pipeline.efmi.shader_ir.ir import BufferTransfer


def _varyings(fields, index, payload):
    semantics = {name: (kind, sem.upper()) for kind, name, sem in fields}
    if not (index in semantics and payload in semantics
            and semantics[index][0] == 'uint' and semantics[payload][0] == 'uint4'):
        return None
    return semantics[index][1], semantics[payload][1]


def buffer_transfer(code, fn, structs, stage: str) -> BufferTransfer | None:
    """Match the whole store path. Unproved arithmetic or extra outputs fail closed."""
    if len(fn.params) != 1 or fn.name != 'main':
        return None
    arg = fn.params[0]
    if stage == 'vs':
        if arg.semantic.upper() != 'SV_VERTEXID' or 'cbuffer' not in code:
            return None
        fields = structs.get(fn.ret_type, ())
        cb = re.search(r'cbuffer\s+\w+\s*:\s*register\(\s*b(\d+)\s*\)\s*\{\s*'
                       r'float4\s+(\w+)\s*\[\s*\d+\s*\]\s*;\s*\}', code)
        if not cb or len(fields) != 3:
            return None
        body = ''.join(t.val for t in fn.body)
        # VertexID only places points; the two integer varyings carry index and bits.
        match = re.fullmatch(
            rf'{fn.ret_type}(\w+);(?:float\w+=[\w.()+*/% -]+;)*'
            rf'\1\.(\w+)=float4\([\w.,()+*/% -]+\);\1\.(\w+)={arg.name};'
            rf'\1\.(\w+)=asuint\({cb[2]}\[{arg.name}\]\);return\1;', body,
        )
        if not match or not any(f == match[2] and s.upper() == 'SV_POSITION' for _, f, s in fields):
            return None
        pair = _varyings(fields, match[3], match[4])
        if pair and all(pair):
            return BufferTransfer('cbuffer_points', source=f'b{cb[1]}', varyings=pair)
        return None

    if 'RWStructuredBuffer' not in code:
        return None
    stores = re.findall(r'\bRWStructuredBuffer\s*<\s*uint4\s*>\s*(\w+)\s*:\s*register\(\s*(u\d+)\s*\)', code)
    if len(stores) != 1:
        return None
    dst, out_slot = stores[0]
    body = ''.join(t.val for t in fn.body)
    if stage == 'ps' and fn.ret_semantic.upper() in ('SV_TARGET', 'SV_TARGET0'):
        zero = r'0(?:\.0*)?f?'
        match = re.fullmatch(
            rf'{dst}\[{arg.name}\.(\w+)\]={arg.name}\.(\w+);returnfloat4\({zero}(?:,{zero}){{3}}\);', body,
        )
        if match:
            pair = _varyings(structs.get(arg.type_name, ()), match[1], match[2])
            if pair and all(pair):
                return BufferTransfer('cbuffer_capture', output=out_slot, varyings=pair)
        return None

    if stage != 'cs' or arg.semantic.upper() != 'SV_DISPATCHTHREADID':
        return None
    inputs = dict(re.findall(r'\bStructuredBuffer\s*<\s*uint4\s*>\s*(\w+)\s*:\s*register\(\s*(t\d+)\s*\)', code))
    offset = re.search(r'\bBuffer\s*<\s*float\s*>\s*(\w+)\s*:\s*register\(\s*(t\d+)\s*\)', code)
    if not offset:
        return None
    prefix = rf'uint(?P<i>\w+)={arg.name}\.x;if\((?P=i)>=\d+u?\)return;'
    base = rf'uint(?P<base>\w+)=\(uint\){offset[1]}\[0\];'
    # Values must be copied untouched, not transformed. Only row addresses change.
    copy = re.fullmatch(
        prefix + base + r'uint(?P<a>\w+)=(?P<cb>\w+)\[(?P<row>\d+)\]\.x;'
        r'uint(?P<b>\w+)=(?P=cb)\[(?P=row)\]\.y;'
        r'uint(?P<cur>\w+)=\((?P=a)\+(?P=i)\)%(?P<size>\d+);'
        r'uint(?P<prev>\w+)=\((?P=b)\+(?P=i)\)%(?P=size);'
        rf'{dst}\[(?P=base)\+(?P=i)\]=(?P<src>\w+)\[(?P=cur)\];'
        rf'{dst}\[(?P=base)\+(?P<stride>\d+)\+(?P=i)\]=(?P=src)\[(?P=prev)\];', body,
    )
    if copy and copy['src'] in inputs and copy['cb'] in inputs and inputs[copy['src']] != inputs[copy['cb']]:
        return BufferTransfer('palette_copy', source=inputs[copy['src']], capture=inputs[copy['cb']],
                              output=out_slot, row=int(copy['row']), stride=int(copy['stride']), offset=offset[2])
    redirect = re.fullmatch(
        prefix + r'uint4(?P<v>\w+)=(?P<cb>\w+)\[(?P=i)\];if\((?P=i)==(?P<row>\d+)\)\{' + base
        + r'(?P=v)\.x=(?P=base);(?P=v)\.y=(?P=base)\+(?P<stride>\d+);\}'
        rf'{dst}\[(?P=i)\]=(?P=v);', body,
    )
    if redirect and redirect['cb'] in inputs:
        return BufferTransfer('palette_redirect', capture=inputs[redirect['cb']], output=out_slot,
                              row=int(redirect['row']), stride=int(redirect['stride']), offset=offset[2])
    return None
