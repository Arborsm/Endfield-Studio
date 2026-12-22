"""Optional ``d3dcompiler_47.dll`` HLSL -> DXBC compiler backend.

Compiles HLSL source text into real SM5 DXBC bytecode (``b'DXBC...'``) so
:mod:`studio.pipeline.efmi.shader_ir.dxbc_frontend` and
:mod:`studio.pipeline.efmi.shader_ir.dataflow` see exact Microsoft HLSL
preprocessing, macro expansion, struct flattening, and dead-code elimination.

Availability is strictly optional.  Every failure mode (missing DLL/Wine/Python,
compile error, timeout, or bad output) returns a :class:`CompileResult` with
``dxbc=None`` and never raises, so callers can safely fall back to the
pure-Python :mod:`studio.pipeline.efmi.shader_ir.hlsl_frontend`.
"""
from __future__ import annotations

from collections.abc import Mapping
import ctypes
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from typing import Any

from studio import platform_compat
from studio.pipeline.efmi.shader_ir.hlsl_frontend import strip_comments

_INCLUDE_RE = re.compile(r'^\s*#\s*include\s+"([^"]+)"', re.M)
_STRUCT_RE = re.compile(r'\bstruct\s+([A-Za-z_]\w*)\s*\{([^}]*)\}', re.S)
_STRUCT_FIELD_RE = re.compile(
    r'(?:nointerpolation|linear|centroid|noperspective|sample)?\s*'
    r'[A-Za-z_]\w*\s+[A-Za-z_]\w*\s*:\s*([A-Za-z_]\w*)\s*;',
    re.I,
)
_FUNC_HEADER_RE = re.compile(
    r'(?P<attr>\[\s*numthreads\s*\([^)]*\)\s*\]\s*)?'
    r'(?P<ret>[A-Za-z_]\w*)\s+'
    r'(?P<name>[A-Za-z_]\w*)\s*'
    r'\((?P<params>[^)]*)\)\s*'
    r'(?::\s*(?P<ret_sem>[A-Za-z_]\w*))?\s*'
    r'\{',
    re.S | re.I,
)
_SKIP_RET_NAMES = frozenset({'if', 'for', 'while', 'switch', 'return', 'register', 'cbuffer', 'struct'})
_ENTRY_NAME_PRIORITY = {
    'psmain': 10,
    'vsmain': 10,
    'csmain': 10,
    'ps_main': 9,
    'vs_main': 9,
    'cs_main': 9,
    'main': 8,
    'ps': 7,
    'vs': 7,
    'cs': 7,
}
_STAGE_PRIORITY = {'ps_5_0': 3, 'cs_5_0': 2, 'vs_5_0': 1}
_TARGET_RE = re.compile(r'^(ps|vs|cs|gs|hs|ds)_\d+_\d+$', re.I)

_WINE_D3DCOMPILER_REL_PATHS = (
    'drive_c/windows/system32/d3dcompiler_47.dll',
    'drive_c/windows/syswow64/d3dcompiler_47.dll',
)
_WINE_BUILTIN_D3DCOMPILER_PATHS = (
    '/usr/lib/wine/x86_64-windows/d3dcompiler_47.dll',
    '/usr/lib64/wine/x86_64-windows/d3dcompiler_47.dll',
    '/usr/lib/x86_64-linux-gnu/wine/x86_64-windows/d3dcompiler_47.dll',
    '/usr/lib/wine/i386-windows/d3dcompiler_47.dll',
    '/usr/lib/i386-linux-gnu/wine/i386-windows/d3dcompiler_47.dll',
)

_WINE_COMPILE_SCRIPT = """\
import ctypes, json, sys

class D3DShaderMacro(ctypes.Structure):
    _fields_ = [("Name", ctypes.c_char_p), ("Definition", ctypes.c_char_p)]

def release_blob(ptr):
    if not ptr or not ptr.value:
        return
    vtbl = ctypes.cast(ptr.value, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    fn = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vtbl[2])
    fn(ptr.value)

def read_blob(ptr):
    if not ptr or not ptr.value:
        return b""
    vtbl = ctypes.cast(ptr.value, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    get_ptr = ctypes.WINFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p)(vtbl[3])
    get_size = ctypes.WINFUNCTYPE(ctypes.c_size_t, ctypes.c_void_p)(vtbl[4])
    data_ptr = get_ptr(ptr.value)
    size = get_size(ptr.value)
    if not data_ptr or not size:
        return b""
    return ctypes.string_at(data_ptr, size)

job = json.load(open(sys.argv[1], "r", encoding="utf-8"))
src = open(job["src_path"], "rb").read()
dll = ctypes.WinDLL("d3dcompiler_47.dll")
d3d_compile = dll.D3DCompile
d3d_compile.argtypes = [
    ctypes.c_void_p, ctypes.c_size_t, ctypes.c_char_p,
    ctypes.POINTER(D3DShaderMacro), ctypes.c_void_p,
    ctypes.c_char_p, ctypes.c_char_p,
    ctypes.c_uint, ctypes.c_uint,
    ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p),
]
d3d_compile.restype = ctypes.c_long

defines_items = job.get("defines") or []
macros = None
if defines_items:
    arr = (D3DShaderMacro * (len(defines_items) + 1))()
    for i, (k, v) in enumerate(defines_items):
        arr[i].Name = k.encode("utf-8")
        arr[i].Definition = v.encode("utf-8") if v != "" else b""
    arr[len(defines_items)].Name = None
    arr[len(defines_items)].Definition = None
    macros = arr

code_blob = ctypes.c_void_p()
err_blob = ctypes.c_void_p()
try:
    hr = d3d_compile(
        src, len(src), job.get("source_name", "shader.hlsl").encode("utf-8"),
        macros, None,
        job["entry"].encode("utf-8"), job["target"].encode("utf-8"),
        0, 0,
        ctypes.byref(code_blob), ctypes.byref(err_blob),
    )
    if hr != 0:
        msg = read_blob(err_blob).decode("utf-8", errors="replace").strip()
        sys.stderr.write(msg or f"D3DCompile failed with HRESULT 0x{hr & 0xFFFFFFFF:08X}\\n")
        sys.exit(2)
    dxbc = read_blob(code_blob)
    if dxbc[:4] != b"DXBC":
        sys.stderr.write("D3DCompile returned non-DXBC payload\\n")
        sys.exit(3)
    with open(job["out_path"], "wb") as fh:
        fh.write(dxbc)
finally:
    release_blob(code_blob)
    release_blob(err_blob)
"""


@dataclass(frozen=True)
class CompileResult:
    """Result of an optional HLSL -> DXBC compilation attempt."""

    dxbc: bytes | None
    backend: str
    entry: str
    target: str
    error: str = ''
    cached: bool = False


def inline_local_includes(path: Path, *, seen: set[Path] | None = None, depth: int = 0) -> str:
    """Read an HLSL file and inline sibling ``#include "..."`` headers safely."""
    resolved = path.resolve()
    if seen is None:
        seen = set()
    if resolved in seen or depth > 6:
        return ''
    seen.add(resolved)
    text = resolved.read_text(encoding='utf-8-sig', errors='replace')
    base_dir = resolved.parent
    return inline_includes_from_dir(text, base_dir, seen=seen, depth=depth)


def inline_includes_from_dir(
    text: str,
    include_dir: Path,
    *,
    seen: set[Path] | None = None,
    depth: int = 0,
) -> str:
    """Inline ``#include "..."`` directives found inside *include_dir*."""
    base_dir = include_dir.resolve()
    active_seen = set() if seen is None else seen

    def _replace(m: re.Match[str]) -> str:
        rel = m.group(1).replace('\\', '/')
        cand = (base_dir / rel).resolve()
        # Keep resolution within the shader directory tree.
        if base_dir not in cand.parents and cand != base_dir:
            return ''
        if cand.is_file():
            return inline_local_includes(cand, seen=active_seen, depth=depth + 1)
        return ''

    return _INCLUDE_RE.sub(_replace, text)


def _split_params(raw_params: str) -> list[tuple[str, str, str]]:
    """Return ``(direction, type_name, semantic)`` tuples for a parameter list."""
    out: list[tuple[str, str, str]] = []
    if not raw_params.strip():
        return out
    for chunk in raw_params.split(','):
        part = chunk.strip()
        if not part:
            continue
        sem = ''
        if ':' in part:
            part, sem_part = part.split(':', 1)
            sem = sem_part.strip().split()[0] if sem_part.strip() else ''
        tokens = part.split()
        direction = 'in'
        filtered: list[str] = []
        for tok in tokens:
            low = tok.lower()
            if low in ('in', 'out', 'inout'):
                direction = low
                continue
            if low in (
                'const', 'static', 'uniform', 'nointerpolation', 'linear',
                'centroid', 'noperspective', 'sample', 'row_major', 'column_major',
            ):
                continue
            filtered.append(tok)
        type_name = filtered[-2] if len(filtered) >= 2 else (filtered[0] if filtered else '')
        out.append((direction, type_name, sem))
    return out


def _infer_stage_from_signature(
    has_numthreads: bool,
    ret_type: str,
    ret_sem: str,
    params: list[tuple[str, str, str]],
    struct_sems: dict[str, list[str]],
    name: str,
) -> str:
    if has_numthreads:
        return 'cs_5_0'
    rs = ret_sem.upper()
    if rs.startswith('SV_TARGET'):
        return 'ps_5_0'
    if rs.startswith('SV_POSITION'):
        return 'vs_5_0'
    for direction, type_name, sem in params:
        su = sem.upper()
        if su.startswith(('SV_DISPATCHTHREADID', 'SV_GROUPTHREADID', 'SV_GROUPID', 'SV_GROUPINDEX')):
            return 'cs_5_0'
        if direction in ('out', 'inout') and su.startswith('SV_TARGET'):
            return 'ps_5_0'
        if direction in ('out', 'inout') and su.startswith('SV_POSITION'):
            return 'vs_5_0'
        if direction == 'in' and (su.startswith('POSITION') or su.startswith('SV_VERTEXID')):
            return 'vs_5_0'
        if type_name in struct_sems:
            for fsem in struct_sems[type_name]:
                fu = fsem.upper()
                if direction in ('out', 'inout') and fu.startswith('SV_TARGET'):
                    return 'ps_5_0'
                if direction in ('out', 'inout') and fu.startswith('SV_POSITION'):
                    return 'vs_5_0'
                if direction == 'in' and (fu.startswith('POSITION') or fu.startswith('SV_VERTEXID')):
                    return 'vs_5_0'
    if ret_type in struct_sems:
        for fsem in struct_sems[ret_type]:
            fu = fsem.upper()
            if fu.startswith('SV_TARGET'):
                return 'ps_5_0'
            if fu.startswith('SV_POSITION'):
                return 'vs_5_0'
    low = name.lower()
    if low in ('psmain', 'ps_main', 'ps'):
        return 'ps_5_0'
    if low in ('csmain', 'cs_main', 'cs'):
        return 'cs_5_0'
    if low in ('vsmain', 'vs_main', 'vs'):
        return 'vs_5_0'
    return ''


def detect_target_and_entry(text: str) -> tuple[str, str]:
    """Auto-detect ``(target, entry)`` SM5 profile and entry function from HLSL source."""
    cleaned = strip_comments(text)
    struct_sems: dict[str, list[str]] = {}
    for m in _STRUCT_RE.finditer(cleaned):
        sname = m.group(1)
        struct_sems[sname] = [fm.group(1) for fm in _STRUCT_FIELD_RE.finditer(m.group(2))]

    candidates: list[tuple[tuple[int, int, int], str, str]] = []
    for m in _FUNC_HEADER_RE.finditer(cleaned):
        ret_type = m.group('ret')
        name = m.group('name')
        if ret_type.lower() in _SKIP_RET_NAMES or name.lower() in _SKIP_RET_NAMES:
            continue
        params = _split_params(m.group('params'))
        stage = _infer_stage_from_signature(
            bool(m.group('attr')),
            ret_type,
            m.group('ret_sem') or '',
            params,
            struct_sems,
            name,
        )
        name_score = _ENTRY_NAME_PRIORITY.get(name.lower(), 0)
        if not stage and name_score == 0:
            continue
        stage_score = 1 if stage else 0
        pref_score = _STAGE_PRIORITY.get(stage, 0)
        candidates.append(((stage_score, name_score, pref_score), stage, name))

    if candidates:
        candidates.sort(key=lambda item: item[0], reverse=True)
        _score, best_stage, best_name = candidates[0]
        if best_stage:
            return best_stage, best_name
        # Entry found without semantic cue; fall back to body text heuristic.
        return _infer_stage_from_body(cleaned), best_name

    return _infer_stage_from_body(cleaned), 'main'


def _infer_stage_from_body(cleaned: str) -> str:
    if re.search(r'\bSV_Target\d*\b', cleaned, re.I):
        return 'ps_5_0'
    if re.search(r'\b(?:SV_DispatchThreadID|SV_GroupThreadID|SV_GroupID|SV_GroupIndex)\b', cleaned, re.I):
        return 'cs_5_0'
    if re.search(r'\b(?:SV_VertexID|POSITION\d*)\b', cleaned, re.I) and re.search(r'\bSV_Position\b', cleaned, re.I):
        return 'vs_5_0'
    return 'ps_5_0'


# ---------------------------------------------------------------------------
# Backend discovery
# ---------------------------------------------------------------------------

def _repo_root() -> Path:
    # studio/pipeline/efmi/shader_ir/hlsl_compiler.py -> repo root
    return Path(__file__).resolve().parents[4]


def _find_fxc() -> Path | None:
    override = (os.environ.get('EFMI_FXC_PATH') or '').strip()
    if override:
        cand = Path(override).expanduser()
        if cand.is_file():
            return cand.resolve()
        found = shutil.which(override)
        return Path(found).resolve() if found else None
    names = ('fxc.exe', 'fxc') if platform_compat.NATIVE_WINDOWS else ('fxc.exe',)
    for name in names:
        found = shutil.which(name)
        if found:
            return Path(found).resolve()
    return None


def _find_wine_python() -> Path | None:
    override = (os.environ.get('EFMI_WINE_PYTHON') or '').strip()
    if override:
        cand = Path(override).expanduser()
        if cand.is_file() and platform_compat.is_pe(cand):
            return cand.resolve()
        return None

    deps_roots: list[Path] = []
    deps_env = (os.environ.get('EFMI2EFF_DEPS_DIR') or '').strip()
    if deps_env:
        deps_roots.append(Path(deps_env).expanduser())
    deps_roots.append(_repo_root() / 'dependencies')

    seen: set[str] = set()
    for base in deps_roots:
        for sub in ('blender', 'blender-win'):
            bdir = base / sub
            if not bdir.is_dir():
                continue
            try:
                matches = sorted(bdir.glob('*/python/bin/python.exe'), reverse=True)
            except OSError:
                continue
            for match in matches:
                key = str(match)
                if key in seen:
                    continue
                seen.add(key)
                if match.is_file() and platform_compat.is_pe(match):
                    return match.resolve()
    for blender_exe in platform_compat.blender_candidates(
        deps_dir=deps_env or None,
        root=_repo_root(),
    ):
        bdir = blender_exe.parent
        if not bdir.is_dir():
            continue
        try:
            matches = sorted(bdir.glob('*/python/bin/python.exe'), reverse=True)
        except OSError:
            continue
        for match in matches:
            if match.is_file() and platform_compat.is_pe(match):
                return match.resolve()
    return None


def _wine_has_d3dcompiler() -> bool:
    prefix = platform_compat.wine_prefix()
    if not (prefix / 'drive_c').is_dir():
        return False
    for rel in _WINE_D3DCOMPILER_REL_PATHS:
        if (prefix / rel).is_file():
            return True
    wine = platform_compat.find_wine()
    extra_candidates: list[Path] = []
    if wine is not None:
        base = wine.parent.parent
        for lib_name in ('lib', 'lib64'):
            for arch in ('x86_64-windows', 'i386-windows'):
                extra_candidates.append(base / lib_name / 'wine' / arch / 'd3dcompiler_47.dll')
    for path_str in _WINE_BUILTIN_D3DCOMPILER_PATHS:
        extra_candidates.append(Path(path_str))
    return any(cand.is_file() for cand in extra_candidates)


def _native_d3dcompiler_available() -> bool:
    if not platform_compat.NATIVE_WINDOWS:
        return False
    try:
        dll = ctypes.WinDLL('d3dcompiler_47.dll')  # type: ignore[attr-defined]
        return hasattr(dll, 'D3DCompile')
    except Exception:
        return False


def d3dcompiler_available() -> bool:
    """Return ``True`` when at least one HLSL -> DXBC compiler backend is reachable."""
    if platform_compat.NATIVE_WINDOWS:
        if _native_d3dcompiler_available():
            return True
        return _find_fxc() is not None

    fxc = _find_fxc()
    if fxc is not None:
        if not platform_compat.requires_wine(fxc) or platform_compat.find_wine() is not None:
            return True
    return (
        platform_compat.find_wine() is not None
        and _find_wine_python() is not None
        and _wine_has_d3dcompiler()
    )


# ---------------------------------------------------------------------------
# Cache helpers
# ---------------------------------------------------------------------------

def _cache_key(
    source: str,
    entry: str,
    target: str,
    defines: Mapping[str, str] | None,
) -> str:
    payload = json.dumps(
        {
            'source': source,
            'entry': entry,
            'target': target,
            'defines': sorted((str(k), str(v)) for k, v in (defines or {}).items()),
        },
        ensure_ascii=False,
        separators=(',', ':'),
    ).encode('utf-8')
    return hashlib.sha256(payload).hexdigest()


def _read_cache(cache_dir: Path | None, digest: str) -> bytes | None:
    if cache_dir is None:
        return None
    try:
        path = Path(cache_dir) / f'{digest}.dxbc'
        if path.is_file():
            data = path.read_bytes()
            if data[:4] == b'DXBC':
                return data
    except OSError:
        return None
    return None


def _write_cache(cache_dir: Path | None, digest: str, dxbc: bytes) -> None:
    if cache_dir is None or dxbc[:4] != b'DXBC':
        return
    try:
        cdir = Path(cache_dir)
        cdir.mkdir(parents=True, exist_ok=True)
        dest = cdir / f'{digest}.dxbc'
        fd, tmp_name = tempfile.mkstemp(dir=str(cdir), prefix=f'.{digest[:12]}.', suffix='.tmp')
        try:
            with os.fdopen(fd, 'wb') as fh:
                fh.write(dxbc)
            os.replace(tmp_name, dest)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
    except OSError:
        pass


# ---------------------------------------------------------------------------
# Compiler backends
# ---------------------------------------------------------------------------

def _compile_native_d3dcompiler(
    source: str,
    entry: str,
    target: str,
    defines: Mapping[str, str] | None,
) -> CompileResult:
    try:
        class _D3DShaderMacro(ctypes.Structure):
            _fields_ = [('Name', ctypes.c_char_p), ('Definition', ctypes.c_char_p)]

        win_func = getattr(ctypes, 'WINFUNCTYPE')

        def _release_blob(ptr: Any) -> None:
            if not ptr or not ptr.value:
                return
            vtbl = ctypes.cast(ptr.value, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
            fn = win_func(ctypes.c_ulong, ctypes.c_void_p)(vtbl[2])
            fn(ptr.value)

        def _read_blob(ptr: Any) -> bytes:
            if not ptr or not ptr.value:
                return b''
            vtbl = ctypes.cast(ptr.value, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
            get_ptr = win_func(ctypes.c_void_p, ctypes.c_void_p)(vtbl[3])
            get_size = win_func(ctypes.c_size_t, ctypes.c_void_p)(vtbl[4])
            data_ptr = get_ptr(ptr.value)
            size = get_size(ptr.value)
            if not data_ptr or not size:
                return b''
            return ctypes.string_at(data_ptr, size)

        dll = ctypes.WinDLL('d3dcompiler_47.dll')  # type: ignore[attr-defined]
        d3d_compile = dll.D3DCompile
        d3d_compile.argtypes = [
            ctypes.c_void_p,
            ctypes.c_size_t,
            ctypes.c_char_p,
            ctypes.POINTER(_D3DShaderMacro),
            ctypes.c_void_p,
            ctypes.c_char_p,
            ctypes.c_char_p,
            ctypes.c_uint,
            ctypes.c_uint,
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(ctypes.c_void_p),
        ]
        d3d_compile.restype = ctypes.c_long

        src_bytes = source.encode('utf-8')
        macros = None
        if defines:
            items = [(str(k), str(v)) for k, v in defines.items()]
            arr = (_D3DShaderMacro * (len(items) + 1))()
            for idx, (k, v) in enumerate(items):
                arr[idx].Name = k.encode('utf-8')
                arr[idx].Definition = v.encode('utf-8')
            arr[len(items)].Name = None
            arr[len(items)].Definition = None
            macros = arr

        code_blob = ctypes.c_void_p()
        err_blob = ctypes.c_void_p()
        try:
            hr = d3d_compile(
                src_bytes,
                len(src_bytes),
                b'shader.hlsl',
                macros,
                None,
                entry.encode('utf-8'),
                target.encode('utf-8'),
                0,
                0,
                ctypes.byref(code_blob),
                ctypes.byref(err_blob),
            )
            if hr != 0:
                msg = _read_blob(err_blob).decode('utf-8', errors='replace').strip()
                return CompileResult(
                    dxbc=None,
                    backend='failed',
                    entry=entry,
                    target=target,
                    error=msg or f'D3DCompile failed with HRESULT 0x{hr & 0xFFFFFFFF:08X}',
                )
            dxbc = _read_blob(code_blob)
            if dxbc[:4] != b'DXBC':
                return CompileResult(
                    dxbc=None,
                    backend='failed',
                    entry=entry,
                    target=target,
                    error='D3DCompile returned non-DXBC payload',
                )
            return CompileResult(dxbc=dxbc, backend='d3dcompiler_native', entry=entry, target=target)
        finally:
            _release_blob(code_blob)
            _release_blob(err_blob)
    except Exception as exc:
        return CompileResult(dxbc=None, backend='failed', entry=entry, target=target, error=str(exc))


def _compile_fxc(
    fxc: Path,
    source: str,
    entry: str,
    target: str,
    defines: Mapping[str, str] | None,
    timeout_seconds: float,
) -> CompileResult:
    try:
        with tempfile.TemporaryDirectory(prefix='efmi_hlsl_fxc_') as tmpdir:
            tmp = Path(tmpdir)
            src_path = tmp / 'shader.hlsl'
            out_path = tmp / 'shader.dxbc'
            src_path.write_text(source, encoding='utf-8')
            args: list[str] = ['/nologo', '/T', target, '/E', entry, '/Fo', str(out_path)]
            for k, v in (defines or {}).items():
                args.extend(['/D', f'{k}={v}' if v != '' else str(k)])
            args.append(str(src_path))
            proc = platform_compat.run_tool(fxc, args, timeout=timeout_seconds, capture=True)
            if proc.returncode != 0:
                err = (proc.stdout or '').strip() or f'fxc exited with code {proc.returncode}'
                return CompileResult(dxbc=None, backend='failed', entry=entry, target=target, error=err)
            if not out_path.is_file():
                return CompileResult(
                    dxbc=None,
                    backend='failed',
                    entry=entry,
                    target=target,
                    error='fxc did not produce output file',
                )
            dxbc = out_path.read_bytes()
            if dxbc[:4] != b'DXBC':
                return CompileResult(
                    dxbc=None,
                    backend='failed',
                    entry=entry,
                    target=target,
                    error='fxc returned non-DXBC payload',
                )
            return CompileResult(dxbc=dxbc, backend='fxc', entry=entry, target=target)
    except subprocess.TimeoutExpired:
        return CompileResult(
            dxbc=None,
            backend='failed',
            entry=entry,
            target=target,
            error=f'fxc timed out after {timeout_seconds}s',
        )
    except Exception as exc:
        return CompileResult(dxbc=None, backend='failed', entry=entry, target=target, error=str(exc))


def _compile_wine_d3dcompiler(
    win_python: Path,
    source: str,
    entry: str,
    target: str,
    defines: Mapping[str, str] | None,
    timeout_seconds: float,
) -> CompileResult:
    try:
        with tempfile.TemporaryDirectory(prefix='efmi_hlsl_wine_') as tmpdir:
            tmp = Path(tmpdir)
            src_path = tmp / 'shader.hlsl'
            out_path = tmp / 'shader.dxbc'
            script_path = tmp / 'compile_hlsl.py'
            job_path = tmp / 'job.json'
            src_path.write_text(source, encoding='utf-8')
            script_path.write_text(_WINE_COMPILE_SCRIPT, encoding='utf-8')
            job = {
                'src_path': platform_compat.to_windows_path(src_path) or str(src_path),
                'out_path': platform_compat.to_windows_path(out_path) or str(out_path),
                'source_name': 'shader.hlsl',
                'entry': entry,
                'target': target,
                'defines': sorted((str(k), str(v)) for k, v in (defines or {}).items()),
            }
            job_path.write_text(json.dumps(job, ensure_ascii=False), encoding='utf-8')
            proc = platform_compat.run_tool(
                win_python,
                [script_path, job_path],
                timeout=timeout_seconds,
                capture=True,
            )
            if proc.returncode != 0:
                err = (proc.stdout or '').strip() or f'wine d3dcompiler exited with code {proc.returncode}'
                return CompileResult(dxbc=None, backend='failed', entry=entry, target=target, error=err)
            if not out_path.is_file():
                return CompileResult(
                    dxbc=None,
                    backend='failed',
                    entry=entry,
                    target=target,
                    error='wine d3dcompiler did not produce output file',
                )
            dxbc = out_path.read_bytes()
            if dxbc[:4] != b'DXBC':
                return CompileResult(
                    dxbc=None,
                    backend='failed',
                    entry=entry,
                    target=target,
                    error='wine d3dcompiler returned non-DXBC payload',
                )
            return CompileResult(dxbc=dxbc, backend='d3dcompiler_wine', entry=entry, target=target)
    except subprocess.TimeoutExpired:
        return CompileResult(
            dxbc=None,
            backend='failed',
            entry=entry,
            target=target,
            error=f'wine d3dcompiler timed out after {timeout_seconds}s',
        )
    except Exception as exc:
        return CompileResult(dxbc=None, backend='failed', entry=entry, target=target, error=str(exc))


def compile_hlsl_to_dxbc(
    source: str,
    *,
    entry: str | None = None,
    target: str | None = None,
    include_dir: Path | None = None,
    defines: Mapping[str, str] | None = None,
    cache_dir: Path | None = None,
    timeout_seconds: float = 15.0,
) -> CompileResult:
    """Compile HLSL source to DXBC bytes when a backend is available.

    Never raises on unavailability, timeout, or shader compile errors; callers
    inspect ``result.dxbc`` and fall back to ``hlsl_frontend`` when ``None``.
    """
    effective_source = source
    if include_dir is not None:
        try:
            effective_source = inline_includes_from_dir(source, Path(include_dir))
        except OSError:
            effective_source = source

    det_target, det_entry = detect_target_and_entry(effective_source)
    eff_target = target.strip() if target and target.strip() else det_target
    eff_entry = entry.strip() if entry and entry.strip() else det_entry
    if not _TARGET_RE.match(eff_target):
        eff_target = det_target

    digest = _cache_key(effective_source, eff_entry, eff_target, defines)
    cached_bytes = _read_cache(cache_dir, digest)
    if cached_bytes is not None:
        return CompileResult(
            dxbc=cached_bytes,
            backend='cache',
            entry=eff_entry,
            target=eff_target,
            cached=True,
        )

    errors: list[str] = []
    attempted = False

    if platform_compat.NATIVE_WINDOWS:
        if _native_d3dcompiler_available():
            attempted = True
            res = _compile_native_d3dcompiler(effective_source, eff_entry, eff_target, defines)
            if res.dxbc is not None:
                _write_cache(cache_dir, digest, res.dxbc)
                return res
            if res.error:
                errors.append(res.error)
        fxc = _find_fxc()
        if fxc is not None:
            attempted = True
            res = _compile_fxc(fxc, effective_source, eff_entry, eff_target, defines, timeout_seconds)
            if res.dxbc is not None:
                _write_cache(cache_dir, digest, res.dxbc)
                return res
            if res.error:
                errors.append(res.error)
    else:
        fxc = _find_fxc()
        if fxc is not None and (not platform_compat.requires_wine(fxc) or platform_compat.find_wine() is not None):
            attempted = True
            res = _compile_fxc(fxc, effective_source, eff_entry, eff_target, defines, timeout_seconds)
            if res.dxbc is not None:
                _write_cache(cache_dir, digest, res.dxbc)
                return res
            if res.error:
                errors.append(res.error)
        wine = platform_compat.find_wine()
        win_python = _find_wine_python() if wine is not None else None
        if wine is not None and win_python is not None and _wine_has_d3dcompiler():
            attempted = True
            res = _compile_wine_d3dcompiler(
                win_python,
                effective_source,
                eff_entry,
                eff_target,
                defines,
                timeout_seconds,
            )
            if res.dxbc is not None:
                _write_cache(cache_dir, digest, res.dxbc)
                return res
            if res.error:
                errors.append(res.error)

    if not attempted:
        return CompileResult(
            dxbc=None,
            backend='unavailable',
            entry=eff_entry,
            target=eff_target,
            error='no d3dcompiler_47.dll / fxc.exe backend available',
        )
    return CompileResult(
        dxbc=None,
        backend='failed',
        entry=eff_entry,
        target=eff_target,
        error='; '.join(errors) or 'HLSL compilation failed',
    )


__all__ = [
    'CompileResult',
    'compile_hlsl_to_dxbc',
    'd3dcompiler_available',
    'detect_target_and_entry',
    'inline_includes_from_dir',
    'inline_local_includes',
]
