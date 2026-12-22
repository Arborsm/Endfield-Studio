"""Standalone offscreen D3D11 UV-shader evaluator and probe worker.

Pure stdlib + ``ctypes`` script intended to run on native Windows Python OR
inside Wine on Linux (for example ``dependencies/blender/*/python/bin/python.exe``).

Usage::

    python _d3d11_eval_worker.py <job.json>

Device creation policy:
1. ``D3D_DRIVER_TYPE_HARDWARE`` (1) first — works on Windows GPUs AND Linux
   Wine via WineD3D / DXVK (never blocked by missing ``d3d10warp.dll``).
2. ``D3D_DRIVER_TYPE_WARP`` (5) second — headless Windows software fallback.
3. If both fail, writes ``{"ok": false, "error": ..., "driver_type": "none"}``
   to ``result_path`` and exits 0.

Supported non-circular job modes:
- ``bake_uv_ps``: renders a full-screen triangle through the target PS into an
  ``R32G32B32A32_FLOAT`` render target and writes raw float32 RGBA bytes.
- ``bake_uv_cs``: dispatches the target CS into an ``R32G32B32A32_FLOAT`` UAV
  texture and writes raw float32 RGBA bytes.
- ``probe_uv_and_alpha``: runs a 32x32 constant-UV vs linear-UV coord-space
  probe and a 256x1 alpha ramp discard/continuity probe.
"""
from __future__ import annotations

from array import array
from collections.abc import Sequence
import ctypes
import json
import math
from pathlib import Path
import sys
from typing import Any

# ---------------------------------------------------------------------------
# D3D11 / DXGI constants (verified against Windows SDK d3d11.h / dxgiformat.h)
# ---------------------------------------------------------------------------

D3D_DRIVER_TYPE_HARDWARE = 1
D3D_DRIVER_TYPE_WARP = 5

D3D_FEATURE_LEVEL_11_0 = 0xB000
D3D_FEATURE_LEVEL_10_1 = 0xA100
D3D_FEATURE_LEVEL_10_0 = 0xA000

D3D11_SDK_VERSION = 7

DXGI_FORMAT_R32G32B32A32_FLOAT = 2

D3D11_USAGE_DEFAULT = 0
D3D11_USAGE_IMMUTABLE = 1
D3D11_USAGE_STAGING = 3

D3D11_BIND_SHADER_RESOURCE = 0x8
D3D11_BIND_RENDER_TARGET = 0x20
D3D11_BIND_UNORDERED_ACCESS = 0x80

D3D11_CPU_ACCESS_READ = 0x20000

D3D11_MAP_READ = 1

D3D11_PRIMITIVE_TOPOLOGY_TRIANGLELIST = 4

D3D11_FILTER_MIN_MAG_MIP_LINEAR = 0x15
D3D11_TEXTURE_ADDRESS_CLAMP = 3
D3D11_COMPARISON_NEVER = 1
D3D11_FLOAT32_MAX = 3.402823466e+38

D3D11_FILL_SOLID = 3
D3D11_CULL_NONE = 1

_INI_PARAMS_SLOT = 120
_MIN_INI_PARAMS_WIDTH = 256

_FULLSCREEN_VS_LINEAR = """\
struct VSOut {
    float4 pos : SV_Position;
    float2 uv  : TEXCOORD0;
};
VSOut main(uint vid : SV_VertexID) {
    VSOut o;
    float2 uv = float2((vid << 1) & 2, vid & 2);
    o.pos = float4(uv * float2(2.0, -2.0) + float2(-1.0, 1.0), 0.0, 1.0);
    o.uv = uv;
    return o;
}
"""

_FULLSCREEN_VS_CONST_TMPL = """\
struct VSOut {{
    float4 pos : SV_Position;
    float2 uv  : TEXCOORD0;
}};
VSOut main(uint vid : SV_VertexID) {{
    VSOut o;
    float2 uv = float2((vid << 1) & 2, vid & 2);
    o.pos = float4(uv * float2(2.0, -2.0) + float2(-1.0, 1.0), 0.0, 1.0);
    o.uv = float2({u:.8f}, {v:.8f});
    return o;
}}
"""


# ---------------------------------------------------------------------------
# Pure-Python analysis helpers (importable on any platform without WinDLL)
# ---------------------------------------------------------------------------

def _unpack_rgba_floats(data: bytes | Sequence[float]) -> list[float]:
    if isinstance(data, (bytes, bytearray, memoryview)):
        raw = bytes(data)
        if len(raw) % 4 != 0:
            raise ValueError(f'Raw float32 buffer length must be a multiple of 4, got {len(raw)}')
        arr = array('f')
        arr.frombytes(raw)
        if sys.byteorder != 'little':
            arr.byteswap()
        return list(arr)
    return [float(x) for x in data]


def _is_sentinel_pixel(r: float, g: float, b: float, a: float, tol: float = 1e-3) -> bool:
    if not (math.isfinite(r) and math.isfinite(g) and math.isfinite(b) and math.isfinite(a)):
        return True
    return (
        abs(r + 1.0) <= tol
        and abs(g + 1.0) <= tol
        and abs(b + 1.0) <= tol
        and abs(a + 1.0) <= tol
    )


def analyze_alpha_ramp_readback(
    rgba_row: bytes | Sequence[float],
    width: int = 256,
    *,
    sentinel_tol: float = 1e-3,
    low_band: float = 0.02,
    high_band: float = 0.98,
    min_intermediate_pixels: int = 3,
    min_intermediate_span: float = 0.05,
) -> tuple[float | None, bool | None]:
    """Analyze a ``width x 1`` RGBA32F alpha-ramp probe readback.

    The render target must be cleared to sentinel ``(-1, -1, -1, -1)`` before
    rendering a linear ramp ``t = i / (width - 1)`` bound to the mask slot.

    Returns ``(discard_threshold, alpha_is_continuous)``:
    - ``discard_threshold``: estimated cutoff in ``[0.0, 1.0]`` when pixels are
      discarded, else ``None``.
    - ``alpha_is_continuous``: ``True`` when surviving pixels exhibit multiple
      distinct intermediate alpha values in ``(low_band, high_band)``,
      ``False`` for binary/clamped outputs or fully discarded ramps.
    """
    if width <= 0:
        raise ValueError(f'width must be positive, got {width}')
    floats = _unpack_rgba_floats(rgba_row)
    expected = width * 4
    if len(floats) < expected:
        raise ValueError(f'Expected at least {expected} floats for {width}x1 RGBA readback, got {len(floats)}')

    denom = float(max(width - 1, 1))
    discarded: list[int] = []
    surviving: list[int] = []
    surviving_alphas: list[float] = []

    for i in range(width):
        base = i * 4
        r, g, b, a = floats[base], floats[base + 1], floats[base + 2], floats[base + 3]
        if _is_sentinel_pixel(r, g, b, a, tol=sentinel_tol):
            discarded.append(i)
        else:
            surviving.append(i)
            clamped_a = max(0.0, min(1.0, a)) if math.isfinite(a) else 0.0
            surviving_alphas.append(clamped_a)

    if not surviving:
        return 1.0, False

    discard_threshold: float | None = None
    if discarded:
        mean_surv = sum(surviving) / len(surviving)
        mean_disc = sum(discarded) / len(discarded)
        if mean_surv >= mean_disc:
            # Standard discard: low ramp values discarded, high values survive.
            first_surv = surviving[0]
            disc_below = [idx for idx in discarded if idx < first_surv]
            if disc_below:
                lo_idx = disc_below[-1]
                discard_threshold = ((lo_idx + first_surv) * 0.5) / denom
            else:
                discard_threshold = first_surv / denom
        else:
            # Inverted discard: low ramp values survive, high values discarded.
            last_surv = surviving[-1]
            disc_above = [idx for idx in discarded if idx > last_surv]
            if disc_above:
                hi_idx = disc_above[0]
                discard_threshold = ((last_surv + hi_idx) * 0.5) / denom
            else:
                discard_threshold = last_surv / denom

    intermediate = [a for a in surviving_alphas if low_band < a < high_band]
    if len(intermediate) >= min_intermediate_pixels and (max(intermediate) - min(intermediate)) >= min_intermediate_span:
        alpha_is_continuous = True
    else:
        alpha_is_continuous = False

    return discard_threshold, alpha_is_continuous


def _frame_max_channel_variance(rgba: bytes | Sequence[float], pixel_count: int) -> float:
    floats = _unpack_rgba_floats(rgba)
    expected = pixel_count * 4
    if len(floats) < expected:
        raise ValueError(f'Expected at least {expected} floats for {pixel_count} RGBA pixels, got {len(floats)}')
    max_var = 0.0
    for ch in range(4):
        vals: list[float] = []
        non_finite = 0
        for i in range(pixel_count):
            v = floats[i * 4 + ch]
            if math.isfinite(v):
                vals.append(v)
            else:
                non_finite += 1
        if non_finite and vals:
            return float('inf')
        if len(vals) < 2:
            continue
        mean = sum(vals) / len(vals)
        var = sum((v - mean) ** 2 for v in vals) / len(vals)
        if var > max_var:
            max_var = var
    return max_var


def classify_coord_space_from_frames(
    frame_const_uv: bytes | Sequence[float],
    frame_linear_uv: bytes | Sequence[float],
    width: int = 32,
    height: int = 32,
    *,
    variance_threshold: float = 1e-4,
) -> str:
    """Classify shader coordinate dependence from Frame A (const UV) and Frame B (linear UV).

    - If Frame A (constant ``TEXCOORD0 = (0.25, 0.75)``) varies spatially
      (variance > ``variance_threshold``): ``'screen'``.
    - Else if Frame B (linear ``TEXCOORD0 = [0, 1]^2``) varies spatially:
      ``'uv'``.
    - Else: ``'constant'``.
    """
    pixels = width * height
    if pixels <= 0:
        raise ValueError(f'Invalid frame dimensions: {width}x{height}')
    var_const = _frame_max_channel_variance(frame_const_uv, pixels)
    if var_const > variance_threshold:
        return 'screen'
    var_linear = _frame_max_channel_variance(frame_linear_uv, pixels)
    if var_linear > variance_threshold:
        return 'uv'
    return 'constant'


def build_identity_uv_rgba(width: int, height: int) -> bytes:
    """Build ``width x height`` RGBA32F bytes storing ``(u, v, 0.0, 1.0)``."""
    arr = array('f')
    for y in range(height):
        v = (y + 0.5) / float(height)
        for x in range(width):
            u = (x + 0.5) / float(width)
            arr.extend((u, v, 0.0, 1.0))
    if sys.byteorder != 'little':
        arr.byteswap()
    return arr.tobytes()


def build_alpha_ramp_rgba(width: int = 256) -> bytes:
    """Build ``width x 1`` RGBA32F bytes storing ``(t, t, t, t)`` for ``t`` in ``[0, 1]``."""
    denom = float(max(width - 1, 1))
    arr = array('f')
    for i in range(width):
        t = float(i) / denom
        arr.extend((t, t, t, t))
    if sys.byteorder != 'little':
        arr.byteswap()
    return arr.tobytes()


def build_solid_rgba(width: int, height: int, rgba: tuple[float, float, float, float]) -> bytes:
    """Build ``width x height`` RGBA32F bytes filled with *rgba*."""
    arr = array('f', rgba) * (width * height)
    if sys.byteorder != 'little':
        arr.byteswap()
    return arr.tobytes()


def build_ini_params_rgba(
    ini_params: Sequence[Sequence[float]] | dict[str, Sequence[float]] | None,
    min_width: int = _MIN_INI_PARAMS_WIDTH,
) -> tuple[int, bytes]:
    """Pack ``IniParams`` slots into a 1D RGBA32F byte buffer."""
    slots: dict[int, tuple[float, float, float, float]] = {}
    max_slot = -1
    if isinstance(ini_params, dict):
        for k, v in ini_params.items():
            idx = int(k)
            if idx < 0:
                continue
            vals = list(v)
            vals.extend([0.0] * (4 - len(vals)))
            slots[idx] = (float(vals[0]), float(vals[1]), float(vals[2]), float(vals[3]))
            if idx > max_slot:
                max_slot = idx
    width = max(min_width, max_slot + 1)
    arr = array('f', [0.0]) * (width * 4)
    for idx, vec in slots.items():
        base = idx * 4
        arr[base] = vec[0]
        arr[base + 1] = vec[1]
        arr[base + 2] = vec[2]
        arr[base + 3] = vec[3]
    if sys.byteorder != 'little':
        arr.byteswap()
    return width, arr.tobytes()


# ---------------------------------------------------------------------------
# D3D11 / D3DCompiler ctypes runtime (only invoked on Windows or inside Wine)
# ---------------------------------------------------------------------------

def _define_d3d_structs() -> dict[str, type[ctypes.Structure]]:
    class D3DShaderMacro(ctypes.Structure):
        _fields_ = [('Name', ctypes.c_char_p), ('Definition', ctypes.c_char_p)]

    class DXGISampleDesc(ctypes.Structure):
        _fields_ = [('Count', ctypes.c_uint), ('Quality', ctypes.c_uint)]

    class D3D11Texture1DDesc(ctypes.Structure):
        _fields_ = [
            ('Width', ctypes.c_uint),
            ('MipLevels', ctypes.c_uint),
            ('ArraySize', ctypes.c_uint),
            ('Format', ctypes.c_uint),
            ('Usage', ctypes.c_uint),
            ('BindFlags', ctypes.c_uint),
            ('CPUAccessFlags', ctypes.c_uint),
            ('MiscFlags', ctypes.c_uint),
        ]

    class D3D11Texture2DDesc(ctypes.Structure):
        _fields_ = [
            ('Width', ctypes.c_uint),
            ('Height', ctypes.c_uint),
            ('MipLevels', ctypes.c_uint),
            ('ArraySize', ctypes.c_uint),
            ('Format', ctypes.c_uint),
            ('SampleDesc', DXGISampleDesc),
            ('Usage', ctypes.c_uint),
            ('BindFlags', ctypes.c_uint),
            ('CPUAccessFlags', ctypes.c_uint),
            ('MiscFlags', ctypes.c_uint),
        ]

    class D3D11SubresourceData(ctypes.Structure):
        _fields_ = [
            ('pSysMem', ctypes.c_void_p),
            ('SysMemPitch', ctypes.c_uint),
            ('SysMemSlicePitch', ctypes.c_uint),
        ]

    class D3D11MappedSubresource(ctypes.Structure):
        _fields_ = [
            ('pData', ctypes.c_void_p),
            ('RowPitch', ctypes.c_uint),
            ('DepthPitch', ctypes.c_uint),
        ]

    class D3D11SamplerDesc(ctypes.Structure):
        _fields_ = [
            ('Filter', ctypes.c_uint),
            ('AddressU', ctypes.c_uint),
            ('AddressV', ctypes.c_uint),
            ('AddressW', ctypes.c_uint),
            ('MipLODBias', ctypes.c_float),
            ('MaxAnisotropy', ctypes.c_uint),
            ('ComparisonFunc', ctypes.c_uint),
            ('BorderColor', ctypes.c_float * 4),
            ('MinLOD', ctypes.c_float),
            ('MaxLOD', ctypes.c_float),
        ]

    class D3D11RasterizerDesc(ctypes.Structure):
        _fields_ = [
            ('FillMode', ctypes.c_uint),
            ('CullMode', ctypes.c_uint),
            ('FrontCounterClockwise', ctypes.c_int),
            ('DepthBias', ctypes.c_int),
            ('DepthBiasClamp', ctypes.c_float),
            ('SlopeScaledDepthBias', ctypes.c_float),
            ('DepthClipEnable', ctypes.c_int),
            ('ScissorEnable', ctypes.c_int),
            ('MultisampleEnable', ctypes.c_int),
            ('AntialiasedLineEnable', ctypes.c_int),
        ]

    class D3D11Viewport(ctypes.Structure):
        _fields_ = [
            ('TopLeftX', ctypes.c_float),
            ('TopLeftY', ctypes.c_float),
            ('Width', ctypes.c_float),
            ('Height', ctypes.c_float),
            ('MinDepth', ctypes.c_float),
            ('MaxDepth', ctypes.c_float),
        ]

    return {
        'D3DShaderMacro': D3DShaderMacro,
        'DXGISampleDesc': DXGISampleDesc,
        'D3D11Texture1DDesc': D3D11Texture1DDesc,
        'D3D11Texture2DDesc': D3D11Texture2DDesc,
        'D3D11SubresourceData': D3D11SubresourceData,
        'D3D11MappedSubresource': D3D11MappedSubresource,
        'D3D11SamplerDesc': D3D11SamplerDesc,
        'D3D11RasterizerDesc': D3D11RasterizerDesc,
        'D3D11Viewport': D3D11Viewport,
    }


def _com_vtbl(ptr_value: int) -> Any:
    return ctypes.cast(ptr_value, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents


def _com_call(ptr: Any, index: int, restype: Any, argtypes: list[Any], *args: Any) -> Any:
    win_func = getattr(ctypes, 'WINFUNCTYPE')
    vtbl = _com_vtbl(ptr.value)
    fn = win_func(restype, ctypes.c_void_p, *argtypes)(vtbl[index])
    return fn(ptr.value, *args)


def _com_release(ptr: Any) -> None:
    if ptr is None or not getattr(ptr, 'value', None):
        return
    try:
        _com_call(ptr, 2, ctypes.c_ulong, [])
    except Exception:
        pass
    ptr.value = None


def _read_blob(ptr: Any) -> bytes:
    if ptr is None or not getattr(ptr, 'value', None):
        return b''
    data_ptr = _com_call(ptr, 3, ctypes.c_void_p, [])
    size = _com_call(ptr, 4, ctypes.c_size_t, [])
    if not data_ptr or not size:
        return b''
    return ctypes.string_at(data_ptr, size)


def _compile_hlsl(source_bytes: bytes, entry: str, target: str, source_name: str = 'shader.hlsl') -> bytes:
    dll = ctypes.WinDLL('d3dcompiler_47.dll')  # type: ignore[attr-defined]
    d3d_compile = dll.D3DCompile
    d3d_compile.argtypes = [
        ctypes.c_void_p,
        ctypes.c_size_t,
        ctypes.c_char_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_char_p,
        ctypes.c_char_p,
        ctypes.c_uint,
        ctypes.c_uint,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
    ]
    d3d_compile.restype = ctypes.c_long

    code_blob = ctypes.c_void_p()
    err_blob = ctypes.c_void_p()
    try:
        hr = d3d_compile(
            source_bytes,
            len(source_bytes),
            source_name.encode('utf-8'),
            None,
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
            raise RuntimeError(msg or f'D3DCompile failed with HRESULT 0x{hr & 0xFFFFFFFF:08X}')
        dxbc = _read_blob(code_blob)
        if dxbc[:4] != b'DXBC':
            raise RuntimeError('D3DCompile returned non-DXBC payload')
        return dxbc
    finally:
        _com_release(code_blob)
        _com_release(err_blob)


def _load_shader_dxbc(job: dict[str, Any], default_target: str) -> bytes:
    dxbc_path = job.get('shader_dxbc_path')
    if dxbc_path:
        data = Path(dxbc_path).read_bytes()
        if data[:4] != b'DXBC':
            raise RuntimeError('Provided shader_dxbc_path is not a valid DXBC binary')
        return data
    hlsl_path = job.get('shader_hlsl_path')
    if hlsl_path:
        src = Path(hlsl_path).read_bytes()
        entry = str(job.get('entry') or 'main')
        target = str(job.get('target') or default_target)
        return _compile_hlsl(src, entry, target, source_name=Path(hlsl_path).name)
    raise RuntimeError('Job missing both shader_dxbc_path and shader_hlsl_path')


def _check_hr(hr: int, action: str) -> None:
    if hr != 0:
        raise RuntimeError(f'{action} failed with HRESULT 0x{hr & 0xFFFFFFFF:08X}')


class _D3D11Session:
    """Thin COM wrapper around an ``ID3D11Device`` and immediate context."""

    def __init__(self) -> None:
        self.structs = _define_d3d_structs()
        self.device = ctypes.c_void_p()
        self.context = ctypes.c_void_p()
        self.driver_type_name = 'none'
        self._owned: list[ctypes.c_void_p] = []

    def create(self) -> tuple[bool, str]:
        dll = ctypes.WinDLL('d3d11.dll')  # type: ignore[attr-defined]
        create_device = dll.D3D11CreateDevice
        create_device.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_void_p,
            ctypes.c_uint,
            ctypes.POINTER(ctypes.c_uint),
            ctypes.c_uint,
            ctypes.c_uint,
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(ctypes.c_uint),
            ctypes.POINTER(ctypes.c_void_p),
        ]
        create_device.restype = ctypes.c_long

        levels = (ctypes.c_uint * 3)(
            D3D_FEATURE_LEVEL_11_0,
            D3D_FEATURE_LEVEL_10_1,
            D3D_FEATURE_LEVEL_10_0,
        )
        errors: list[str] = []
        # HARDWARE first (Windows GPUs + Linux Wine via WineD3D/DXVK), WARP second (headless Windows).
        for drv_type, drv_name in (
            (D3D_DRIVER_TYPE_HARDWARE, 'hardware'),
            (D3D_DRIVER_TYPE_WARP, 'warp'),
        ):
            dev = ctypes.c_void_p()
            ctx = ctypes.c_void_p()
            chosen_level = ctypes.c_uint(0)
            hr = create_device(
                None,
                drv_type,
                None,
                0,
                levels,
                len(levels),
                D3D11_SDK_VERSION,
                ctypes.byref(dev),
                ctypes.byref(chosen_level),
                ctypes.byref(ctx),
            )
            if hr == 0 and dev.value and ctx.value:
                self.device = dev
                self.context = ctx
                self.driver_type_name = drv_name
                return True, ''
            _com_release(ctx)
            _com_release(dev)
            errors.append(f'{drv_name}: HRESULT 0x{hr & 0xFFFFFFFF:08X}')
        return False, '; '.join(errors) or 'D3D11CreateDevice failed'

    def _track(self, ptr: ctypes.c_void_p) -> ctypes.c_void_p:
        self._owned.append(ptr)
        return ptr

    def close(self) -> None:
        for ptr in reversed(self._owned):
            _com_release(ptr)
        self._owned.clear()
        _com_release(self.context)
        _com_release(self.device)

    # -- Device creation helpers (verified ID3D11Device vtable indices) --

    def create_texture_1d_rgba32f(self, width: int, raw_bytes: bytes) -> tuple[ctypes.c_void_p, ctypes.c_void_p]:
        desc = self.structs['D3D11Texture1DDesc']()
        desc.Width = width
        desc.MipLevels = 1
        desc.ArraySize = 1
        desc.Format = DXGI_FORMAT_R32G32B32A32_FLOAT
        desc.Usage = D3D11_USAGE_IMMUTABLE
        desc.BindFlags = D3D11_BIND_SHADER_RESOURCE
        desc.CPUAccessFlags = 0
        desc.MiscFlags = 0

        buf = ctypes.create_string_buffer(raw_bytes, len(raw_bytes))
        init = self.structs['D3D11SubresourceData']()
        init.pSysMem = ctypes.cast(buf, ctypes.c_void_p)
        init.SysMemPitch = width * 16
        init.SysMemSlicePitch = 0

        tex = ctypes.c_void_p()
        hr = _com_call(
            self.device, 4, ctypes.c_long,
            [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)],
            ctypes.byref(desc), ctypes.byref(init), ctypes.byref(tex),
        )
        _check_hr(hr, 'CreateTexture1D')
        self._track(tex)

        srv = ctypes.c_void_p()
        hr = _com_call(
            self.device, 7, ctypes.c_long,
            [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)],
            tex.value, None, ctypes.byref(srv),
        )
        _check_hr(hr, 'CreateShaderResourceView(1D)')
        self._track(srv)
        return tex, srv

    def create_texture_2d_srv_rgba32f(
        self, width: int, height: int, raw_bytes: bytes
    ) -> tuple[ctypes.c_void_p, ctypes.c_void_p]:
        desc = self.structs['D3D11Texture2DDesc']()
        desc.Width = width
        desc.Height = height
        desc.MipLevels = 1
        desc.ArraySize = 1
        desc.Format = DXGI_FORMAT_R32G32B32A32_FLOAT
        desc.SampleDesc.Count = 1
        desc.SampleDesc.Quality = 0
        desc.Usage = D3D11_USAGE_IMMUTABLE
        desc.BindFlags = D3D11_BIND_SHADER_RESOURCE
        desc.CPUAccessFlags = 0
        desc.MiscFlags = 0

        buf = ctypes.create_string_buffer(raw_bytes, len(raw_bytes))
        init = self.structs['D3D11SubresourceData']()
        init.pSysMem = ctypes.cast(buf, ctypes.c_void_p)
        init.SysMemPitch = width * 16
        init.SysMemSlicePitch = 0

        tex = ctypes.c_void_p()
        hr = _com_call(
            self.device, 5, ctypes.c_long,
            [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)],
            ctypes.byref(desc), ctypes.byref(init), ctypes.byref(tex),
        )
        _check_hr(hr, 'CreateTexture2D(SRV)')
        self._track(tex)

        srv = ctypes.c_void_p()
        hr = _com_call(
            self.device, 7, ctypes.c_long,
            [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)],
            tex.value, None, ctypes.byref(srv),
        )
        _check_hr(hr, 'CreateShaderResourceView(2D)')
        self._track(srv)
        return tex, srv

    def create_render_target_rgba32f(
        self, width: int, height: int
    ) -> tuple[ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]:
        desc = self.structs['D3D11Texture2DDesc']()
        desc.Width = width
        desc.Height = height
        desc.MipLevels = 1
        desc.ArraySize = 1
        desc.Format = DXGI_FORMAT_R32G32B32A32_FLOAT
        desc.SampleDesc.Count = 1
        desc.SampleDesc.Quality = 0
        desc.Usage = D3D11_USAGE_DEFAULT
        desc.BindFlags = D3D11_BIND_RENDER_TARGET
        desc.CPUAccessFlags = 0
        desc.MiscFlags = 0

        rt_tex = ctypes.c_void_p()
        hr = _com_call(
            self.device, 5, ctypes.c_long,
            [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)],
            ctypes.byref(desc), None, ctypes.byref(rt_tex),
        )
        _check_hr(hr, 'CreateTexture2D(RT)')
        self._track(rt_tex)

        rtv = ctypes.c_void_p()
        hr = _com_call(
            self.device, 9, ctypes.c_long,
            [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)],
            rt_tex.value, None, ctypes.byref(rtv),
        )
        _check_hr(hr, 'CreateRenderTargetView')
        self._track(rtv)

        staging = self.create_staging_rgba32f(width, height)
        return rt_tex, rtv, staging

    def create_uav_target_rgba32f(
        self, width: int, height: int
    ) -> tuple[ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]:
        desc = self.structs['D3D11Texture2DDesc']()
        desc.Width = width
        desc.Height = height
        desc.MipLevels = 1
        desc.ArraySize = 1
        desc.Format = DXGI_FORMAT_R32G32B32A32_FLOAT
        desc.SampleDesc.Count = 1
        desc.SampleDesc.Quality = 0
        desc.Usage = D3D11_USAGE_DEFAULT
        desc.BindFlags = D3D11_BIND_UNORDERED_ACCESS
        desc.CPUAccessFlags = 0
        desc.MiscFlags = 0

        uav_tex = ctypes.c_void_p()
        hr = _com_call(
            self.device, 5, ctypes.c_long,
            [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)],
            ctypes.byref(desc), None, ctypes.byref(uav_tex),
        )
        _check_hr(hr, 'CreateTexture2D(UAV)')
        self._track(uav_tex)

        uav = ctypes.c_void_p()
        hr = _com_call(
            self.device, 8, ctypes.c_long,
            [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)],
            uav_tex.value, None, ctypes.byref(uav),
        )
        _check_hr(hr, 'CreateUnorderedAccessView')
        self._track(uav)

        staging = self.create_staging_rgba32f(width, height)
        return uav_tex, uav, staging

    def create_staging_rgba32f(self, width: int, height: int) -> ctypes.c_void_p:
        desc = self.structs['D3D11Texture2DDesc']()
        desc.Width = width
        desc.Height = height
        desc.MipLevels = 1
        desc.ArraySize = 1
        desc.Format = DXGI_FORMAT_R32G32B32A32_FLOAT
        desc.SampleDesc.Count = 1
        desc.SampleDesc.Quality = 0
        desc.Usage = D3D11_USAGE_STAGING
        desc.BindFlags = 0
        desc.CPUAccessFlags = D3D11_CPU_ACCESS_READ
        desc.MiscFlags = 0

        tex = ctypes.c_void_p()
        hr = _com_call(
            self.device, 5, ctypes.c_long,
            [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)],
            ctypes.byref(desc), None, ctypes.byref(tex),
        )
        _check_hr(hr, 'CreateTexture2D(Staging)')
        self._track(tex)
        return tex

    def create_vertex_shader(self, dxbc: bytes) -> ctypes.c_void_p:
        buf = ctypes.create_string_buffer(dxbc, len(dxbc))
        vs = ctypes.c_void_p()
        hr = _com_call(
            self.device, 12, ctypes.c_long,
            [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)],
            ctypes.cast(buf, ctypes.c_void_p), len(dxbc), None, ctypes.byref(vs),
        )
        _check_hr(hr, 'CreateVertexShader')
        self._track(vs)
        return vs

    def create_pixel_shader(self, dxbc: bytes) -> ctypes.c_void_p:
        buf = ctypes.create_string_buffer(dxbc, len(dxbc))
        ps = ctypes.c_void_p()
        hr = _com_call(
            self.device, 15, ctypes.c_long,
            [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)],
            ctypes.cast(buf, ctypes.c_void_p), len(dxbc), None, ctypes.byref(ps),
        )
        _check_hr(hr, 'CreatePixelShader')
        self._track(ps)
        return ps

    def create_compute_shader(self, dxbc: bytes) -> ctypes.c_void_p:
        buf = ctypes.create_string_buffer(dxbc, len(dxbc))
        cs = ctypes.c_void_p()
        hr = _com_call(
            self.device, 18, ctypes.c_long,
            [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)],
            ctypes.cast(buf, ctypes.c_void_p), len(dxbc), None, ctypes.byref(cs),
        )
        _check_hr(hr, 'CreateComputeShader')
        self._track(cs)
        return cs

    def create_linear_sampler(self) -> ctypes.c_void_p:
        desc = self.structs['D3D11SamplerDesc']()
        desc.Filter = D3D11_FILTER_MIN_MAG_MIP_LINEAR
        desc.AddressU = D3D11_TEXTURE_ADDRESS_CLAMP
        desc.AddressV = D3D11_TEXTURE_ADDRESS_CLAMP
        desc.AddressW = D3D11_TEXTURE_ADDRESS_CLAMP
        desc.MipLODBias = 0.0
        desc.MaxAnisotropy = 1
        desc.ComparisonFunc = D3D11_COMPARISON_NEVER
        desc.MinLOD = 0.0
        desc.MaxLOD = D3D11_FLOAT32_MAX

        samp = ctypes.c_void_p()
        hr = _com_call(
            self.device, 23, ctypes.c_long,
            [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)],
            ctypes.byref(desc), ctypes.byref(samp),
        )
        _check_hr(hr, 'CreateSamplerState')
        self._track(samp)
        return samp

    def create_cull_none_rasterizer(self) -> ctypes.c_void_p:
        desc = self.structs['D3D11RasterizerDesc']()
        desc.FillMode = D3D11_FILL_SOLID
        desc.CullMode = D3D11_CULL_NONE
        desc.FrontCounterClockwise = 0
        desc.DepthBias = 0
        desc.DepthBiasClamp = 0.0
        desc.SlopeScaledDepthBias = 0.0
        desc.DepthClipEnable = 1
        desc.ScissorEnable = 0
        desc.MultisampleEnable = 0
        desc.AntialiasedLineEnable = 0

        rs = ctypes.c_void_p()
        hr = _com_call(
            self.device, 22, ctypes.c_long,
            [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)],
            ctypes.byref(desc), ctypes.byref(rs),
        )
        _check_hr(hr, 'CreateRasterizerState')
        self._track(rs)
        return rs

    # -- DeviceContext helpers (verified ID3D11DeviceContext vtable indices) --

    def ps_set_srv(self, slot: int, srv: ctypes.c_void_p) -> None:
        arr = (ctypes.c_void_p * 1)(srv.value)
        _com_call(
            self.context, 8, None,
            [ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p],
            slot, 1, arr,
        )

    def ps_set_shader(self, ps: ctypes.c_void_p) -> None:
        _com_call(
            self.context, 9, None,
            [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint],
            ps.value, None, 0,
        )

    def ps_set_samplers(self, start_slot: int, samplers: Sequence[ctypes.c_void_p]) -> None:
        arr = (ctypes.c_void_p * len(samplers))(*[s.value for s in samplers])
        _com_call(
            self.context, 10, None,
            [ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p],
            start_slot, len(samplers), arr,
        )

    def vs_set_shader(self, vs: ctypes.c_void_p) -> None:
        _com_call(
            self.context, 11, None,
            [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint],
            vs.value, None, 0,
        )

    def draw(self, vertex_count: int, start_vertex: int = 0) -> None:
        _com_call(self.context, 13, None, [ctypes.c_uint, ctypes.c_uint], vertex_count, start_vertex)

    def ia_set_primitive_topology(self, topology: int) -> None:
        _com_call(self.context, 24, None, [ctypes.c_uint], topology)

    def om_set_render_target(self, rtv: ctypes.c_void_p) -> None:
        arr = (ctypes.c_void_p * 1)(rtv.value)
        _com_call(
            self.context, 33, None,
            [ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p],
            1, arr, None,
        )

    def dispatch(self, x: int, y: int, z: int = 1) -> None:
        _com_call(
            self.context, 41, None,
            [ctypes.c_uint, ctypes.c_uint, ctypes.c_uint],
            x, y, z,
        )

    def rs_set_state(self, rs: ctypes.c_void_p) -> None:
        _com_call(self.context, 43, None, [ctypes.c_void_p], rs.value)

    def rs_set_viewport(self, width: int, height: int) -> None:
        vp = self.structs['D3D11Viewport']()
        vp.TopLeftX = 0.0
        vp.TopLeftY = 0.0
        vp.Width = float(width)
        vp.Height = float(height)
        vp.MinDepth = 0.0
        vp.MaxDepth = 1.0
        _com_call(
            self.context, 44, None,
            [ctypes.c_uint, ctypes.c_void_p],
            1, ctypes.byref(vp),
        )

    def copy_resource(self, dst: ctypes.c_void_p, src: ctypes.c_void_p) -> None:
        _com_call(
            self.context, 47, None,
            [ctypes.c_void_p, ctypes.c_void_p],
            dst.value, src.value,
        )

    def clear_rtv(self, rtv: ctypes.c_void_p, rgba: tuple[float, float, float, float]) -> None:
        color = (ctypes.c_float * 4)(*rgba)
        _com_call(
            self.context, 50, None,
            [ctypes.c_void_p, ctypes.c_void_p],
            rtv.value, color,
        )

    def cs_set_srv(self, slot: int, srv: ctypes.c_void_p) -> None:
        arr = (ctypes.c_void_p * 1)(srv.value)
        _com_call(
            self.context, 67, None,
            [ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p],
            slot, 1, arr,
        )

    def cs_set_uav(self, slot: int, uav: ctypes.c_void_p) -> None:
        arr = (ctypes.c_void_p * 1)(uav.value)
        _com_call(
            self.context, 68, None,
            [ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p],
            slot, 1, arr, None,
        )

    def cs_set_shader(self, cs: ctypes.c_void_p) -> None:
        _com_call(
            self.context, 69, None,
            [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint],
            cs.value, None, 0,
        )

    def cs_set_samplers(self, start_slot: int, samplers: Sequence[ctypes.c_void_p]) -> None:
        arr = (ctypes.c_void_p * len(samplers))(*[s.value for s in samplers])
        _com_call(
            self.context, 70, None,
            [ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p],
            start_slot, len(samplers), arr,
        )

    def flush(self) -> None:
        _com_call(self.context, 111, None, [])

    def readback_rgba32f(self, src: ctypes.c_void_p, staging: ctypes.c_void_p, width: int, height: int) -> bytes:
        self.copy_resource(staging, src)
        self.flush()
        mapped = self.structs['D3D11MappedSubresource']()
        hr = _com_call(
            self.context, 14, ctypes.c_long,
            [ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p],
            staging.value, 0, D3D11_MAP_READ, 0, ctypes.byref(mapped),
        )
        _check_hr(hr, 'Map(Staging)')
        try:
            if not mapped.pData:
                raise RuntimeError('Map(Staging) returned null pData')
            row_bytes = width * 16
            pitch = mapped.RowPitch or row_bytes
            out = bytearray(row_bytes * height)
            for y in range(height):
                row_ptr = mapped.pData + y * pitch
                chunk = ctypes.string_at(row_ptr, row_bytes)
                out[y * row_bytes : (y + 1) * row_bytes] = chunk
            return bytes(out)
        finally:
            _com_call(self.context, 15, None, [ctypes.c_void_p, ctypes.c_uint], staging.value, 0)


def _bind_job_textures_and_ini_params(
    sess: _D3D11Session,
    job: dict[str, Any],
    *,
    compute: bool,
) -> None:
    set_srv = sess.cs_set_srv if compute else sess.ps_set_srv
    for tex_spec in job.get('textures') or []:
        slot = int(tex_spec['slot'])
        tw = int(tex_spec['width'])
        th = int(tex_spec['height'])
        raw = Path(tex_spec['raw_path']).read_bytes()
        expected = tw * th * 16
        if len(raw) != expected:
            raise RuntimeError(
                f'Texture slot t{slot} expected {expected} bytes ({tw}x{th} RGBA32F), got {len(raw)}'
            )
        _tex, srv = sess.create_texture_2d_srv_rgba32f(tw, th, raw)
        set_srv(slot, srv)

    ini_w, ini_bytes = build_ini_params_rgba(job.get('ini_params'))
    _ini_tex, ini_srv = sess.create_texture_1d_rgba32f(ini_w, ini_bytes)
    set_srv(_INI_PARAMS_SLOT, ini_srv)


def _run_bake_uv_ps(sess: _D3D11Session, job: dict[str, Any]) -> dict[str, Any]:
    width = int(job['width'])
    height = int(job['height'])
    output_raw_path = Path(job['output_raw_path'])

    const_uv = job.get('const_uv')
    if const_uv is not None:
        vs_src = _FULLSCREEN_VS_CONST_TMPL.format(u=float(const_uv[0]), v=float(const_uv[1]))
    else:
        vs_src = _FULLSCREEN_VS_LINEAR
    vs_dxbc = _compile_hlsl(vs_src.encode('utf-8'), 'main', 'vs_5_0', source_name='fullscreen_vs.hlsl')
    ps_dxbc = _load_shader_dxbc(job, 'ps_5_0')

    vs = sess.create_vertex_shader(vs_dxbc)
    ps = sess.create_pixel_shader(ps_dxbc)
    samp = sess.create_linear_sampler()
    rs = sess.create_cull_none_rasterizer()
    rt_tex, rtv, staging = sess.create_render_target_rgba32f(width, height)

    sess.om_set_render_target(rtv)
    sess.clear_rtv(rtv, (0.0, 0.0, 0.0, 0.0))
    sess.rs_set_state(rs)
    sess.rs_set_viewport(width, height)
    sess.ia_set_primitive_topology(D3D11_PRIMITIVE_TOPOLOGY_TRIANGLELIST)
    sess.vs_set_shader(vs)
    sess.ps_set_shader(ps)
    sess.ps_set_samplers(0, [samp, samp, samp, samp])
    _bind_job_textures_and_ini_params(sess, job, compute=False)

    sess.draw(3, 0)
    raw = sess.readback_rgba32f(rt_tex, staging, width, height)
    output_raw_path.parent.mkdir(parents=True, exist_ok=True)
    output_raw_path.write_bytes(raw)
    return {
        'ok': True,
        'driver_type': sess.driver_type_name,
        'width': width,
        'height': height,
        'bytes_written': len(raw),
    }


def _run_bake_uv_cs(sess: _D3D11Session, job: dict[str, Any]) -> dict[str, Any]:
    width = int(job['width'])
    height = int(job['height'])
    tgx = max(1, int(job.get('thread_group_x', 8)))
    tgy = max(1, int(job.get('thread_group_y', 8)))
    output_raw_path = Path(job['output_raw_path'])

    cs_dxbc = _load_shader_dxbc(job, 'cs_5_0')
    cs = sess.create_compute_shader(cs_dxbc)
    samp = sess.create_linear_sampler()
    uav_tex, uav, staging = sess.create_uav_target_rgba32f(width, height)

    sess.cs_set_shader(cs)
    sess.cs_set_samplers(0, [samp, samp, samp, samp])
    _bind_job_textures_and_ini_params(sess, job, compute=True)
    sess.cs_set_uav(0, uav)

    groups_x = (width + tgx - 1) // tgx
    groups_y = (height + tgy - 1) // tgy
    sess.dispatch(groups_x, groups_y, 1)
    raw = sess.readback_rgba32f(uav_tex, staging, width, height)
    output_raw_path.parent.mkdir(parents=True, exist_ok=True)
    output_raw_path.write_bytes(raw)
    return {
        'ok': True,
        'driver_type': sess.driver_type_name,
        'width': width,
        'height': height,
        'bytes_written': len(raw),
    }


def _run_probe_uv_and_alpha(sess: _D3D11Session, job: dict[str, Any]) -> dict[str, Any]:
    mask_slot = int(job.get('mask_slot', 0))
    raw_slots = job.get('active_slots') or [0, mask_slot]
    active_slots = sorted({int(s) for s in raw_slots if int(s) >= 0 and int(s) != _INI_PARAMS_SLOT})
    if mask_slot not in active_slots and mask_slot != _INI_PARAMS_SLOT:
        active_slots.append(mask_slot)

    ps_dxbc = _load_shader_dxbc(job, 'ps_5_0')
    vs_const_dxbc = _compile_hlsl(
        _FULLSCREEN_VS_CONST_TMPL.format(u=0.25, v=0.75).encode('utf-8'),
        'main', 'vs_5_0', source_name='probe_vs_const.hlsl',
    )
    vs_lin_dxbc = _compile_hlsl(
        _FULLSCREEN_VS_LINEAR.encode('utf-8'),
        'main', 'vs_5_0', source_name='probe_vs_linear.hlsl',
    )

    ps = sess.create_pixel_shader(ps_dxbc)
    vs_const = sess.create_vertex_shader(vs_const_dxbc)
    vs_lin = sess.create_vertex_shader(vs_lin_dxbc)
    samp = sess.create_linear_sampler()
    rs = sess.create_cull_none_rasterizer()

    # Common pipeline state
    sess.rs_set_state(rs)
    sess.ia_set_primitive_topology(D3D11_PRIMITIVE_TOPOLOGY_TRIANGLELIST)
    sess.ps_set_shader(ps)
    sess.ps_set_samplers(0, [samp, samp, samp, samp])

    ini_w, ini_bytes = build_ini_params_rgba(job.get('ini_params'))
    _ini_tex, ini_srv = sess.create_texture_1d_rgba32f(ini_w, ini_bytes)
    sess.ps_set_srv(_INI_PARAMS_SLOT, ini_srv)

    # 1. Coord-space probe: 32x32 identity (u, v, 0, 1) texture on active slots.
    pw, ph = 32, 32
    id_bytes = build_identity_uv_rgba(pw, ph)
    _id_tex, id_srv = sess.create_texture_2d_srv_rgba32f(pw, ph, id_bytes)
    for slot in active_slots:
        sess.ps_set_srv(slot, id_srv)

    probe_rt, probe_rtv, probe_staging = sess.create_render_target_rgba32f(pw, ph)
    sess.om_set_render_target(probe_rtv)
    sess.rs_set_viewport(pw, ph)

    sess.clear_rtv(probe_rtv, (-1.0, -1.0, -1.0, -1.0))
    sess.vs_set_shader(vs_const)
    sess.draw(3, 0)
    frame_const = sess.readback_rgba32f(probe_rt, probe_staging, pw, ph)

    sess.clear_rtv(probe_rtv, (-1.0, -1.0, -1.0, -1.0))
    sess.vs_set_shader(vs_lin)
    sess.draw(3, 0)
    frame_lin = sess.readback_rgba32f(probe_rt, probe_staging, pw, ph)

    coord_space = classify_coord_space_from_frames(frame_const, frame_lin, pw, ph)

    # 2. 256-step alpha probe: 256x1 linear ramp on mask_slot, white on other active slots.
    rw = 256
    ramp_bytes = build_alpha_ramp_rgba(rw)
    _ramp_tex, ramp_srv = sess.create_texture_2d_srv_rgba32f(rw, 1, ramp_bytes)
    white_bytes = build_solid_rgba(1, 1, (1.0, 1.0, 1.0, 1.0))
    _white_tex, white_srv = sess.create_texture_2d_srv_rgba32f(1, 1, white_bytes)
    for slot in active_slots:
        sess.ps_set_srv(slot, ramp_srv if slot == mask_slot else white_srv)

    ramp_rt, ramp_rtv, ramp_staging = sess.create_render_target_rgba32f(rw, 1)
    sess.om_set_render_target(ramp_rtv)
    sess.rs_set_viewport(rw, 1)
    sess.clear_rtv(ramp_rtv, (-1.0, -1.0, -1.0, -1.0))
    sess.vs_set_shader(vs_lin)
    sess.draw(3, 0)
    ramp_raw = sess.readback_rgba32f(ramp_rt, ramp_staging, rw, 1)

    discard_threshold, alpha_is_continuous = analyze_alpha_ramp_readback(ramp_raw, rw)

    return {
        'ok': True,
        'driver_type': sess.driver_type_name,
        'coord_space': coord_space,
        'discard_threshold': discard_threshold,
        'alpha_is_continuous': alpha_is_continuous,
    }


def _write_result(result_path: Path | None, payload: dict[str, Any]) -> None:
    if result_path is None:
        return
    try:
        result_path.parent.mkdir(parents=True, exist_ok=True)
        result_path.write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')
    except OSError:
        pass


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else list(argv)
    if len(args) != 1:
        sys.stderr.write('Usage: python _d3d11_eval_worker.py <job.json>\n')
        return 2

    job_path = Path(args[0])
    result_path: Path | None = None
    try:
        job = json.loads(job_path.read_text(encoding='utf-8'))
        raw_res_path = job.get('result_path')
        if raw_res_path:
            result_path = Path(raw_res_path)
    except Exception as exc:
        sys.stderr.write(f'Failed to read job JSON: {exc}\n')
        return 2

    sess = _D3D11Session()
    try:
        ok, err = sess.create()
        if not ok:
            _write_result(result_path, {
                'ok': False,
                'driver_type': 'none',
                'error': err,
            })
            return 0

        mode = str(job.get('mode') or '').strip()
        if mode == 'bake_uv_ps':
            payload = _run_bake_uv_ps(sess, job)
        elif mode == 'bake_uv_cs':
            payload = _run_bake_uv_cs(sess, job)
        elif mode == 'probe_uv_and_alpha':
            payload = _run_probe_uv_and_alpha(sess, job)
        else:
            payload = {
                'ok': False,
                'driver_type': sess.driver_type_name,
                'error': f'Unsupported job mode: {mode!r}',
            }
        _write_result(result_path, payload)
        return 0
    except Exception as exc:
        _write_result(result_path, {
            'ok': False,
            'driver_type': sess.driver_type_name,
            'error': str(exc),
        })
        return 0
    finally:
        sess.close()


if __name__ == '__main__':
    raise SystemExit(main())
