"""Unified shader IR and per-lane dataflow analysis for EFMI shaders."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from hashlib import sha256
import os
from pathlib import Path
import re

from studio.pipeline.efmi.shader_ir.dataflow import analyze_program
from studio.pipeline.efmi.shader_ir.dxbc_frontend import parse_dxbc_asm, parse_dxbc_bytes
from studio.pipeline.efmi.shader_ir.hlsl_compiler import (
    CompileResult,
    compile_hlsl_to_dxbc,
    d3dcompiler_available,
    detect_target_and_entry,
    inline_local_includes as _inline_local_includes,
)
from studio.pipeline.efmi.shader_ir.hlsl_frontend import parse_hlsl, strip_comments
from studio.pipeline.efmi.shader_ir.ir import (
    AlphaOrigin,
    CoordSpace,
    DiscardFact,
    INI_PARAMS_SLOT,
    OutputChannelFact,
    PANEL_RECT_ROW,
    PRIVATE_SLOT_MIN,
    RegexPatchAnalysis,
    ShaderAnalysis,
    ShaderStage,
    TextureSampleFact,
    VertexOutputFact,
    to_json_dict,
)
from studio.pipeline.efmi.shader_ir.shader_regex import analyze_shader_regex

_ASM_LOOKALIKE_RE = re.compile(r'^\s*(?:ps|vs|cs|gs|hs|ds)_\d+_\d+\b|^\s*dcl_\w+', re.M | re.I)
_VS_GUARD_RE = re.compile(r'^\s*#\s*(?:ifdef\s+VERTEX_SHADER|if\s+.*?\bVERTEX_SHADER\b)', re.M | re.I)
_PS_GUARD_RE = re.compile(r'^\s*#\s*(?:ifdef\s+PIXEL_SHADER|if\s+.*?\bPIXEL_SHADER\b)', re.M | re.I)


def _env_use_d3dcompiler() -> bool:
    return (os.environ.get('EFMI_USE_D3DCOMPILER') or '').strip().lower() in ('1', 'true', 'yes', 'on')


def analyze_hlsl(
    text: str,
    *,
    filename: str | None = None,
    use_d3dcompiler: bool = False,
    d3dcompiler_cache_dir: Path | None = None,
) -> ShaderAnalysis:
    """Analyze HLSL source text via unified IR and per-lane dataflow.

    When *use_d3dcompiler* is ``True`` (or ``EFMI_USE_D3DCOMPILER=1``),
    attempts to compile *text* with ``d3dcompiler_47.dll`` / ``fxc.exe`` and
    analyze the real DXBC bytecode; on any unavailability or failure, falls
    back cleanly to the pure-Python HLSL frontend with a note in ``notes``.
    """
    fallback_note = ''
    if use_d3dcompiler or _env_use_d3dcompiler():
        is_multistage = bool(_VS_GUARD_RE.search(text) and _PS_GUARD_RE.search(text))
        defines = {'PIXEL_SHADER': '1'} if is_multistage else None
        target = 'ps_5_0' if is_multistage else None
        comp = compile_hlsl_to_dxbc(
            text,
            target=target,
            defines=defines,
            cache_dir=d3dcompiler_cache_dir,
        )
        if comp.dxbc is not None:
            analysis = analyze_dxbc_bytes(comp.dxbc, filename=filename)
            note = f'compiled via {comp.backend} ({comp.target}:{comp.entry})'
            # DXBC erases the source struct and assignment names used to prove
            # lossless buffer copies. Keep that source fact on the same shader.
            transfer = None
            if not is_multistage and ('RWStructuredBuffer' in text or 'SV_VertexID' in text):
                source = parse_hlsl(text, filename=filename)
                if source.stage == analysis.stage:
                    transfer = source.transfer
            return replace(analysis, notes=analysis.notes + (note,), transfer=transfer)
        err_short = comp.error.splitlines()[0][:160] if comp.error else comp.backend
        fallback_note = f'd3dcompiler {comp.backend}, fell back to hlsl_frontend: {err_short}'

    prog = parse_hlsl(text, filename=filename)
    analysis = analyze_program(prog)
    if fallback_note:
        return replace(analysis, notes=analysis.notes + (fallback_note,))
    return analysis


def analyze_dxbc_bytes(data: bytes, *, filename: str | None = None) -> ShaderAnalysis:
    """Analyze compiled DXBC SM4/SM5 bytecode via unified IR and per-lane dataflow."""
    prog = parse_dxbc_bytes(data, filename=filename)
    return analyze_program(prog)


def analyze_dxbc_asm(text: str, *, filename: str | None = None) -> ShaderAnalysis:
    """Analyze DXBC disassembly text via unified IR and per-lane dataflow."""
    prog = parse_dxbc_asm(text, filename=filename)
    return analyze_program(prog)


ShaderAnalysisCache = dict[tuple[str, str, bytes], ShaderAnalysis]


def analyze_shader_file(
    path: Path,
    *,
    cache: ShaderAnalysisCache | None = None,
    filename: str | None = None,
    use_d3dcompiler: bool = False,
    d3dcompiler_cache_dir: Path | None = None,
) -> ShaderAnalysis:
    """Analyze a shader file (DXBC ``.bin``, DXBC asm ``.asm/.txt``, or HLSL ``.hlsl/.hlsli``)."""
    p = Path(path)
    label = filename if filename is not None else p.name
    raw = p.read_bytes()
    suffix = p.suffix.lower()
    if raw[:4] == b'DXBC':
        kind = 'dxbc'
    elif suffix in ('.hlsl', '.hlsli', '.fx', '.fxh'):
        text = _inline_local_includes(p)
        kind = 'hlsl'
    else:
        text = raw.decode('utf-8-sig', errors='replace')
        kind = 'asm' if suffix in ('.asm', '.dxbc') or _ASM_LOOKALIKE_RE.search(text[:2048]) else 'hlsl'

    # External compilation has its own cache and may change backend between calls.
    if kind == 'hlsl' and (use_d3dcompiler or _env_use_d3dcompiler()):
        return analyze_hlsl(text, filename=label, use_d3dcompiler=True, d3dcompiler_cache_dir=d3dcompiler_cache_dir)

    if cache is not None:
        # Hash the expanded source so editing a nested include invalidates the entry.
        key = (kind, label, sha256(raw if kind == 'dxbc' else text.encode('utf-8')).digest())
        if key in cache:
            return cache[key]
    if kind == 'dxbc':
        result = analyze_dxbc_bytes(raw, filename=label)
    elif kind == 'asm':
        result = analyze_dxbc_asm(text, filename=label)
    else:
        result = analyze_hlsl(text, filename=label)
    if cache is not None:
        cache[key] = result
    return result


__all__ = [
    # Enums
    'CoordSpace',
    'AlphaOrigin',
    'ShaderStage',
    # Constants
    'PRIVATE_SLOT_MIN',
    'INI_PARAMS_SLOT',
    'PANEL_RECT_ROW',
    # Dataclasses
    'TextureSampleFact',
    'DiscardFact',
    'OutputChannelFact',
    'VertexOutputFact',
    'ShaderAnalysis',
    'RegexPatchAnalysis',
    'CompileResult',
    # Helpers
    'to_json_dict',
    'strip_comments',
    'd3dcompiler_available',
    'detect_target_and_entry',
    'compile_hlsl_to_dxbc',
    # Entry points
    'analyze_hlsl',
    'analyze_dxbc_bytes',
    'analyze_dxbc_asm',
    'analyze_shader_file',
    'analyze_shader_regex',
]
