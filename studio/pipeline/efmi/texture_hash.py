"""3DMigoto resource hashes for streamed, block-compressed Texture2D assets."""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
from pathlib import Path
import re
import struct
from typing import Any
from typing import NamedTuple

from studio.pipeline.efmi.command_parser import BranchTracker
from studio.pipeline.efmi.visibility import is_runtime_scope_variable

_CRC32C_POLY = 0x82F63B78


def _table_entry(byte: int) -> int:
    for _ in range(8):
        byte = (byte >> 1) ^ (_CRC32C_POLY if byte & 1 else 0)
    return byte


_CRC32C_TABLE = tuple(map(_table_entry, range(256)))

_NP_TABLE = None
_COMBINE_CACHE: dict[int, tuple] = {}
_NP_LANES = 4096


def _gf2_mul_vec(mat: list[int], vec: int) -> int:
    res = 0
    for i in range(32):
        if vec & 1:
            res ^= mat[i]
        vec >>= 1
    return res


def _gf2_square(mat: list[int]) -> list[int]:
    return [_gf2_mul_vec(mat, row) for row in mat]


def _combine_tables_for(stripe_len: int):
    cached = _COMBINE_CACHE.get(stripe_len)
    if cached is not None:
        return cached
    import numpy as np

    odd = [_CRC32C_POLY] + [1 << i for i in range(31)]
    mat = _gf2_square(_gf2_square(_gf2_square(odd)))
    op = [1 << i for i in range(32)]
    cur = mat
    n = stripe_len
    while n > 0:
        if n & 1:
            op = [_gf2_mul_vec(cur, row) for row in op]
        cur = _gf2_square(cur)
        n >>= 1
    tabs = tuple(
        np.array(
            [_gf2_mul_vec(op, b << shift) for b in range(256)], dtype=np.uint32
        )
        for shift in (0, 8, 16, 24)
    )
    _COMBINE_CACHE[stripe_len] = tabs
    return tabs


def _crc32c_scalar(previous: int, data: bytes) -> int:
    crc = previous ^ 0xFFFFFFFF
    table = _CRC32C_TABLE
    for byte in data:
        crc = table[(crc ^ byte) & 255] ^ (crc >> 8)
    return crc ^ 0xFFFFFFFF


_NATIVE_CRC32C_SEARCHED = False
_NATIVE_CRC32C_FN = None


def _get_native_crc32c():
    """Lazy-load hardware-accelerated ``eff_crc32c_append`` from ``eff_meshopt``."""
    global _NATIVE_CRC32C_SEARCHED, _NATIVE_CRC32C_FN
    if _NATIVE_CRC32C_SEARCHED:
        return _NATIVE_CRC32C_FN
    _NATIVE_CRC32C_SEARCHED = True
    filename = 'eff_meshopt.dll' if os.name == 'nt' else 'libeff_meshopt.so'
    candidates: list[Path] = []
    env_override = os.environ.get('EFF_MESHOPT_LIB', '').strip()
    if env_override:
        candidates.append(Path(env_override))
    repo_root = Path(__file__).resolve().parents[3]
    candidates.append(repo_root / 'studio' / 'native' / filename)
    for cand in candidates:
        if not cand.is_file():
            continue
        try:
            lib = ctypes.CDLL(str(cand))
            fn = getattr(lib, 'eff_crc32c_append', None)
            if fn is None:
                continue
            fn.argtypes = [ctypes.c_uint32, ctypes.c_void_p, ctypes.c_size_t]
            fn.restype = ctypes.c_uint32
            _NATIVE_CRC32C_FN = fn
            return fn
        except OSError:
            continue
    return None


def crc32c_append(previous: int, data: bytes) -> int:
    """Compute Castagnoli CRC32C; prefers native SSE4.2 with NumPy/scalar fallback."""
    n = len(data)
    if n == 0:
        return previous & 0xFFFFFFFF
    native_fn = _get_native_crc32c()
    if native_fn is not None:
        if isinstance(data, bytes):
            return int(native_fn(previous & 0xFFFFFFFF, ctypes.c_char_p(data), n))
        mv = memoryview(data)
        if mv.c_contiguous:
            if mv.readonly:
                buf = bytes(mv)
                return int(native_fn(previous & 0xFFFFFFFF, ctypes.c_char_p(buf), n))
            raw_bytes = (ctypes.c_ubyte * n).from_buffer(mv)
            return int(native_fn(previous & 0xFFFFFFFF, ctypes.byref(raw_bytes), n))
        buf = mv.tobytes()
        return int(native_fn(previous & 0xFFFFFFFF, ctypes.c_char_p(buf), n))
    if n < 16384:
        return _crc32c_scalar(previous, data)
    try:
        import numpy as np
    except ImportError:
        return _crc32c_scalar(previous, data)
    global _NP_TABLE
    if _NP_TABLE is None:
        _NP_TABLE = np.array(_CRC32C_TABLE, dtype=np.uint32)
    lanes = _NP_LANES
    stripe_len = n // lanes
    used = stripe_len * lanes
    # Transpose to C-contiguous (stripe_len, lanes) so each column step reads
    # sequentially in L1 cache instead of striding across thousands of bytes.
    arr_t = np.ascontiguousarray(
        np.frombuffer(data, dtype=np.uint8, count=used).reshape(lanes, stripe_len).T
    )
    crcs = np.zeros(lanes, dtype=np.uint32)
    crcs[0] = np.uint32(previous ^ 0xFFFFFFFF)
    mask = np.uint32(0xFF)
    shift = np.uint32(8)
    table = _NP_TABLE
    for col in range(stripe_len):
        crcs = table[(crcs ^ arr_t[col]) & mask] ^ (crcs >> shift)
    c0, c1, c2, c3 = _combine_tables_for(stripe_len)
    acc = int(crcs[0])
    for i in range(1, lanes):
        acc = (
            int(
                c0[acc & 0xFF]
                ^ c1[(acc >> 8) & 0xFF]
                ^ c2[(acc >> 16) & 0xFF]
                ^ c3[(acc >> 24) & 0xFF]
            )
            ^ int(crcs[i])
        )
    crc = acc ^ 0xFFFFFFFF
    if used < n:
        crc = _crc32c_scalar(crc, data[used:])
    return crc


class _GlobalTexture(NamedTuple):
    name: str
    property: str
    mip0_sha256: str


# Windows CustomModel catalog/*: preserved_globals (not character textures).
# Keep these native identities independent of the optional BEM tools install.
# The override hash identifies the target, never the replacement's contents.
_GLOBAL_TEXTURES = {
    '7d330dbd': _GlobalTexture(
        'T_actor_common_rain_01_M', '_CharacterRainEffectTex',
        '6943a7c667cb53f778edf0179764cc72f23973a7dce8b04780adb6d107069865',
    ),
    '908140d5': _GlobalTexture(
        'T_actor_common_snow_01_M', '_CharacterSnowEffectTex',
        'a0e3242e512cce6f4ee5fff3fd326cf0d870c6124f3cae3d596d48e71d12996d',
    ),
}


class _DumpEvidence(NamedTuple):
    verified_size: tuple[int, int] | None = None
    mip0_sha256: str = ''


_NO_DUMP = _DumpEvidence()
_UNMODIFIED_DUMP_CACHE: dict[tuple[str, int, int, str], _DumpEvidence] = {}

_OFFICIAL_STREAM_FORMATS: dict[tuple[str, int], tuple[int, int]] = {
    ('BC7', 1): (99, 16),
    ('BC7', 0): (98, 16),
    ('BC5', 0): (83, 16),
    ('BC3', 1): (78, 16),
    ('BC3', 0): (77, 16),
    ('DXT5', 1): (78, 16),
    ('DXT5', 0): (77, 16),
}
_DXGI_BLOCK_BYTES: dict[int, int] = {
    70: 8, 71: 8, 72: 8, 79: 8, 80: 8, 81: 8,
    73: 16, 74: 16, 75: 16, 76: 16, 77: 16, 78: 16,
    82: 16, 83: 16, 84: 16,
    94: 16, 95: 16, 96: 16, 97: 16, 98: 16, 99: 16,
}
_DXGI_RGBA8_FORMATS = frozenset({28, 29, 87, 91})


def is_unmodified_texture_dump(path: Path, digest: str) -> bool:
    """Verify ``digest`` and, for shader globals, the catalogued mip-0 payload.

    EFMI-Tools dumps every texture bound during Frame Analysis and emits
    ``[TextureOverride_Texture*]`` sections even for untouched vanilla textures
    (often at reduced mip levels when dumped under Medium/Low texture quality).
    If the DDS mip-0 payload still computes back to ``digest`` under a valid
    D3D11 mip count (``1``, header mip count, or full mip chain), the file is a
    bit-for-bit unmodified vanilla dump and applying it is a no-op (or a
    resolution downgrade in EFF).
    """
    return _dump_evidence(path, digest).verified_size is not None


def _check_mip0(
    digest: str, mip0: bytes, width: int, height: int, dds_mips: int, fmts: tuple[int, ...],
) -> _DumpEvidence:
    native = _GLOBAL_TEXTURES.get(digest)
    payload_sha256 = ''
    if native:
        payload_sha256 = hashlib.sha256(mip0).hexdigest()
        if payload_sha256 != native.mip0_sha256:
            return _DumpEvidence(None, payload_sha256)
    mip_crc = crc32c_append(0, mip0)
    full_mc = max(width, height).bit_length()
    cand_mips = {1, full_mc}
    if 1 <= dds_mips <= full_mc:
        cand_mips.add(dds_mips)
    for fmt in fmts:
        for mc in cand_mips:
            desc = struct.pack('<11I', width, height, mc, 1, fmt, 1, 0, 0, 8, 0, 0)
            if f'{crc32c_append(mip_crc, desc):08x}' == digest:
                return _DumpEvidence((width, height), payload_sha256)
    return _DumpEvidence(None, payload_sha256) if native else _NO_DUMP


def _dump_evidence(path: Path, digest: str) -> _DumpEvidence:
    """Check the DDS once, retaining payload evidence for catalogued globals."""
    digest_low = str(digest or '').strip().lower()
    if not re.fullmatch(r'[0-9a-f]{8}', digest_low):
        return _NO_DUMP
    if path.suffix.lower() != '.dds' or not path.is_file():
        return _NO_DUMP
    try:
        st = path.stat()
    except OSError:
        return _NO_DUMP
    cache_key = (str(path), st.st_mtime_ns, st.st_size, digest_low)
    if cache_key in _UNMODIFIED_DUMP_CACHE:
        return _UNMODIFIED_DUMP_CACHE[cache_key]

    evidence = _NO_DUMP
    try:
        with path.open('rb') as handle:
            hdr = handle.read(148)
            if len(hdr) >= 128 and hdr[:4] == b'DDS ':
                height = int.from_bytes(hdr[12:16], 'little')
                width = int.from_bytes(hdr[16:20], 'little')
                dds_mips = int.from_bytes(hdr[28:32], 'little')
                fourcc = hdr[84:88]
                hdr_len = 128
                fmts: tuple[int, ...] = ()
                size = 0
                if fourcc == b'DX10' and len(hdr) >= 148:
                    hdr_len = 148
                    dxgi = int.from_bytes(hdr[128:132], 'little')
                    if dxgi in _DXGI_BLOCK_BYTES:
                        bpb = _DXGI_BLOCK_BYTES[dxgi]
                        size = ((width + 3) // 4) * ((height + 3) // 4) * bpb
                        fmts = (dxgi,)
                    elif dxgi in _DXGI_RGBA8_FORMATS:
                        size = width * height * 4
                        fmts = (dxgi,)
                elif fourcc in (b'ATI2', b'BC5U'):
                    size = ((width + 3) // 4) * ((height + 3) // 4) * 16
                    fmts = (83,)
                elif fourcc == b'BC5S':
                    size = ((width + 3) // 4) * ((height + 3) // 4) * 16
                    fmts = (84,)
                elif fourcc in (b'ATI1', b'BC4U'):
                    size = ((width + 3) // 4) * ((height + 3) // 4) * 8
                    fmts = (80,)
                elif fourcc == b'DXT1':
                    size = ((width + 3) // 4) * ((height + 3) // 4) * 8
                    fmts = (71, 72)
                elif fourcc == b'DXT3':
                    size = ((width + 3) // 4) * ((height + 3) // 4) * 16
                    fmts = (74, 75)
                elif fourcc == b'DXT5':
                    size = ((width + 3) // 4) * ((height + 3) // 4) * 16
                    fmts = (77, 78)

                if fmts and width > 0 and height > 0 and size > 0:
                    handle.seek(hdr_len)
                    mip0 = handle.read(size)
                    if len(mip0) == size:
                        evidence = _check_mip0(digest_low, mip0, width, height, dds_mips, fmts)
    except OSError:
        return _NO_DUMP

    if len(_UNMODIFIED_DUMP_CACHE) > 2048:
        _UNMODIFIED_DUMP_CACHE.clear()
    _UNMODIFIED_DUMP_CACHE[cache_key] = evidence
    return evidence


def _load_or_compute_official_texture_hashes(package: Path) -> dict[str, str]:
    """Return ``{digest: authorSection}`` for streamed official Texture2Ds.

    Indexes mip levels 0, 1, and 2 (when ``min(w, h) >= 64``) so mods dumped
    under Unity Medium/Low texture quality (``globalTextureMipmapLimit`` 1 or 2)
    still resolve to their authoritative official texture section.
    """
    root = package / 'source'
    manifest = root / 'manifest.json'
    if not manifest.is_file():
        return {}
    st = manifest.stat()
    cache_file = root / '.texture-hashes.json'
    if cache_file.is_file():
        try:
            doc = json.loads(cache_file.read_text(encoding='utf-8'))
            if (
                isinstance(doc, dict)
                and doc.get('version') == 2
                and doc.get('mtime_ns') == st.st_mtime_ns
                and doc.get('size') == st.st_size
                and isinstance(doc.get('hashes'), dict)
            ):
                return {str(k): str(v) for k, v in doc['hashes'].items()}
        except (OSError, UnicodeError, ValueError):
            pass

    by_digest: dict[str, str] = {}
    reduced_digests: dict[str, str] = {}
    for item in json.loads(manifest.read_text(encoding='utf-8-sig')).get(
        'resources', []
    ):
        if item.get('type') != 'Texture2D' or not item.get('authorSection'):
            continue
        details = item['details']
        fmt_info = _OFFICIAL_STREAM_FORMATS.get(
            (details.get('format'), details.get('colorSpace'))
        )
        stream = details.get('stream')
        if fmt_info is None or not stream:
            continue
        fmt, bpb = fmt_info
        width, height = details['width'], details['height']
        mip_count = details['mipCount']
        path = root / 'streams' / (Path(stream['path']).name + '.bytes')
        if not path.is_file() or stream['offset'] < 0:
            continue
        section_name = str(item['authorSection'])
        stream_end = stream['offset'] + stream['size']
        offset = stream['offset']
        with path.open('rb') as handle:
            for level in range(min(3, mip_count)):
                lw = max(1, width >> level)
                lh = max(1, height >> level)
                if level > 0 and (lw < 64 or lh < 64):
                    break
                size = ((lw + 3) // 4) * ((lh + 3) // 4) * bpb
                if size <= 0 or offset + size > stream_end:
                    break
                handle.seek(offset)
                mip = handle.read(size)
                if len(mip) != size:
                    break
                digest = texture2d_hash(mip, lw, lh, mip_count - level, fmt)
                if level == 0:
                    by_digest[digest] = section_name
                else:
                    reduced_digests.setdefault(digest, section_name)
                offset += size

    for digest, section_name in reduced_digests.items():
        by_digest.setdefault(digest, section_name)

    try:
        tmp = cache_file.with_suffix('.tmp')
        tmp.write_text(
            json.dumps({
                'version': 2,
                'mtime_ns': st.st_mtime_ns,
                'size': st.st_size,
                'hashes': by_digest,
            }),
            encoding='utf-8',
        )
        tmp.replace(cache_file)
    except OSError:
        pass
    return by_digest


def official_texture_hashes(package: Path) -> dict[str, str]:
    """Return ``{digest: authorSection}`` for streamed official Texture2Ds in ``package``."""
    return _load_or_compute_official_texture_hashes(package)


def texture2d_hash(
    mip0: bytes,
    width: int,
    height: int,
    mip_count: int,
    dxgi_format: int,
) -> str:
    """Hash the first mip and the D3D11 shader-resource texture descriptor."""
    descriptor = struct.pack(
        '<11I', width, height, mip_count, 1, dxgi_format, 1, 0, 0, 8, 0, 0
    )
    return f'{crc32c_append(crc32c_append(0, mip0), descriptor):08x}'


_THIS_BIND_RE = re.compile(
    r'^this\s*=\s*(?:(?:ref|res|reference)\s+)?(Resource[\\\w.-]+)$',
    re.IGNORECASE,
)
_META_KV_RE = re.compile(
    r'^(?:hash|match_priority|filter_index|allow_duplicate_hash)\s*=',
    re.IGNORECASE,
)


_MANAGED_SLOT_GUARD_RE = re.compile(
    r'^\$managed_slot_id\s*==\s*\$\\modmanageragl\\[\w\\]+$',
    re.IGNORECASE,
)


def _is_pure_runtime_guard(cond: str, switch_vars_cf: set[str]) -> bool:
    """Return True when ``cond`` only checks non-switch runtime detection/scope state."""
    if not cond or not cond.strip():
        return False
    if _MANAGED_SLOT_GUARD_RE.fullmatch(cond.strip()):
        return True
    vars_in = re.findall(r'\$[\\\w]+', cond)
    if not vars_in:
        return False
    for var in vars_in:
        low = var.casefold()
        if low in switch_vars_cf:
            return False
        if '\\' in low and ('$' + low.rsplit('\\', 1)[-1]) in switch_vars_cf:
            return False
        if not is_runtime_scope_variable(var):
            return False
    return True


def _is_index_buffer_override(section: Any, resources_cf: dict[str, Any]) -> bool:
    """3DMigoto also calls native index-buffer replacements TextureOverrides."""
    count = str((getattr(section, 'kv', None) or {}).get('match_index_count', '')).strip()
    if not count.isdecimal() or int(count) <= 0:
        return False
    found = False
    for raw in section.lines:
        binding = _THIS_BIND_RE.match(raw.partition(';')[0].strip())
        if not binding:
            continue
        resource = resources_cf.get(binding[1].casefold())
        if (
            str(getattr(resource, 'type', '')).casefold() != 'buffer'
            or str(getattr(resource, 'format', '')).upper() not in ('R16_UINT', 'R32_UINT')
            or not resource.normalized_filename
        ):
            return False
        found = True
    return found


def _parse_texture_override_bindings(
    section: Any,
    resources_cf: dict[str, Any],
    switch_vars_cf: set[str],
) -> tuple[str | None, list[tuple[tuple[str, ...], str, Any]], bool]:
    """Parse ``this = Resource*`` bindings and their non-runtime condition stacks."""
    if not section.name.casefold().startswith('textureoverride'):
        return None, [], False
    kv = getattr(section, 'kv', None) or {}
    digest = str(kv.get('hash', '')).strip().lower()
    if not re.fullmatch(r'[0-9a-f]{8}', digest):
        return None, [], False
    if _is_index_buffer_override(section, resources_cf):
        return None, [], False

    tracker = BranchTracker()
    bindings: list[tuple[tuple[str, ...], str, Any]] = []
    malformed = False
    saw_this = False
    for raw in section.lines:
        line = raw.partition(';')[0].strip()
        if not line or _META_KV_RE.match(line):
            continue
        low = line.lower()
        if low.startswith('if '):
            tracker.push_if(line[3:].strip())
            continue
        if low.startswith('elif '):
            tracker.next_elif(line[5:].strip())
            continue
        if low.startswith('else if '):
            tracker.next_elif(line[8:].strip())
            continue
        if low == 'else':
            tracker.next_else()
            continue
        if low == 'endif':
            tracker.pop_endif()
            continue
        m = _THIS_BIND_RE.match(line)
        if m:
            saw_this = True
            res_name = m.group(1)
            res_obj = resources_cf.get(res_name.casefold())
            non_runtime_conds: list[str] = []
            for cond in tracker.conditions:
                if not _is_pure_runtime_guard(cond, switch_vars_cf):
                    non_runtime_conds.append(cond)
            bindings.append((tuple(non_runtime_conds), res_name, res_obj))
            continue
        if re.match(r'^checktextureoverride\s*=', line, re.I):
            continue
        malformed = True

    if not saw_this:
        return None, [], False
    if tracker.frames:
        malformed = True
    return digest, bindings, malformed


def extract_conditional_texture_overrides(
    sections: list[Any],
    resources: dict[str, Any],
    key_swaps: dict[str, Any] | None = None,
    dynamic_variables: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Extract switch-conditioned ``[TextureOverride_*]`` hash replacements."""
    resources_cf = {
        name.casefold(): (name, res) for name, res in (resources or {}).items()
    }
    switch_vars_cf = {k.casefold() for k in (key_swaps or {})}
    dyn_cf = {k.casefold() for k in (dynamic_variables or set())}
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, tuple[str, ...], str]] = set()

    for section in sections:
        digest, bindings, _malformed = _parse_texture_override_bindings(
            section,
            {k: v[1] for k, v in resources_cf.items()},
            switch_vars_cf,
        )
        if not digest or not bindings:
            continue
        for cond_tuple, raw_res_name, res_obj in bindings:
            if not cond_tuple or res_obj is None or not res_obj.normalized_filename:
                continue
            cond_vars = [
                v.casefold()
                for c in cond_tuple
                for v in re.findall(r'\$[\\\w]+', c)
            ]
            if not cond_vars:
                continue
            if switch_vars_cf and not any(
                v in switch_vars_cf
                or ('\\' in v and ('$' + v.rsplit('\\', 1)[-1]) in switch_vars_cf)
                for v in cond_vars
            ):
                if all(v in dyn_cf for v in cond_vars):
                    continue
            canon_res_name = resources_cf[raw_res_name.casefold()][0]
            key = (digest, cond_tuple, canon_res_name)
            if key in seen:
                continue
            seen.add(key)
            out.append({
                'hash': digest,
                'section': section.name,
                'conditions': cond_tuple,
                'resource': canon_res_name,
                'path': res_obj.normalized_filename,
            })
    return out


def material_inference_sections(sections: list[Any]) -> list[Any]:
    """Never infer local material slots from a shader-global ``this`` target.

    Leave original sections available for explicit bindings, official stream
    matches, and diagnostics. Most mods have no such targets; reuse their list.
    """
    filtered = None
    for i, section in enumerate(sections):
        if (
            section.kv.get('hash', '').strip().lower() in _GLOBAL_TEXTURES
            and section.name.casefold().startswith('textureoverride')
            and any(_THIS_BIND_RE.match(line.partition(';')[0].strip()) for line in section.lines)
        ):
            if filtered is None:
                filtered = sections[:i]
        elif filtered is not None:
            filtered.append(section)
    return sections if filtered is None else filtered


def report_global_texture(
    digest: str, rel: str, mod_root: Path | None, warnings: list[str],
    skipped: list[dict[str, str]] | None,
) -> bool:
    """Handle a target with no package binding, never a verified material slot."""
    native = _GLOBAL_TEXTURES.get(digest)
    if not native or not rel:
        return False
    evidence = _dump_evidence(Path(mod_root) / rel, digest) if mod_root is not None else _NO_DUMP
    if evidence.verified_size:
        return True
    state = (
        'mip 0 differs from native'
        if evidence.mip0_sha256 and evidence.mip0_sha256 != native.mip0_sha256
        else 'native dump not verified'
    )
    warning = (
        f'TextureOverride {digest}: global {native.property} ({native.name}) not applied; '
        f'{state}, no EFF material slot. Game texture retained ({rel})'
    )
    if warning not in warnings:
        warnings.append(warning)
    if skipped is not None and not any(row['warning'] == warning for row in skipped):
        skipped.append({
            'hash': digest, 'name': native.name, 'property': native.property, 'path': rel,
            'reason': 'global_shader_texture', 'warning': warning,
            'mip0_sha256': evidence.mip0_sha256, 'native_mip0_sha256': native.mip0_sha256,
        })
    return True


def _report_global_bindings(
    digest: str, bindings: list[tuple[tuple[str, ...], str, Any]], mod_root: Path | None,
    warnings: list[str], skipped: list[dict[str, str]] | None = None,
) -> bool:
    if not bindings or not all(res and res.normalized_filename for _, _, res in bindings):
        return False
    for _, _, res in bindings:
        report_global_texture(digest, res.normalized_filename, mod_root, warnings, skipped)
    return True


def resolve_texture_sections(
    parsed: Any, package: Path, *, skipped_globals: list[dict[str, str]] | None = None,
) -> tuple[dict[str, str], list[str]]:
    """Resolve static primary-INI replacements against streamed official textures."""
    resources_cf = {
        name.casefold(): resource for name, resource in parsed.resources.items()
    }
    key_swaps = getattr(parsed, 'key_swaps', None) or {}
    switch_vars_cf = {k.casefold() for k in key_swaps}
    targets: dict[str, set[str | None]] = {}
    warnings: list[str] = []
    mod_root_raw = getattr(parsed, 'root', None)
    mod_root = Path(mod_root_raw) if mod_root_raw is not None else None
    official_hashes = None
    scan_sections = getattr(parsed, 'all_sections', None) or parsed.sections
    for section in scan_sections:
        digest, bindings, malformed = _parse_texture_override_bindings(
            section, resources_cf, switch_vars_cf
        )
        if not digest:
            continue
        if digest in _GLOBAL_TEXTURES and bindings and not malformed:
            if official_hashes is None:
                official_hashes = _load_or_compute_official_texture_hashes(package)
            if digest not in official_hashes and _report_global_bindings(
                digest, bindings, mod_root, warnings, skipped_globals,
            ):
                continue
        if len(bindings) != 1 or malformed:
            targets.setdefault(digest, set()).add(None)
            continue
        cond_tuple, _res_name, resource = bindings[0]
        if cond_tuple or not resource or not resource.normalized_filename:
            targets.setdefault(digest, set()).add(None)
        elif mod_root is not None and is_unmodified_texture_dump(
            mod_root / resource.normalized_filename, digest
        ):
            # Bit-for-bit unmodified vanilla dump (no-op at runtime; skipping
            # avoids packing redundant files or downgrading high-res official
            # mip-0 textures to low-quality mip-1/2 dumps).
            continue
        else:
            targets.setdefault(digest, set()).add(resource.normalized_filename)

    sections: dict[str, str] = {}
    if not targets:
        return sections, warnings
    root = package / 'source'
    manifest = root / 'manifest.json'
    if not manifest.is_file():
        return {}, [*warnings, 'TextureOverride hashes require source/manifest.json']
    if official_hashes is None:
        official_hashes = _load_or_compute_official_texture_hashes(package)
    matched: set[str] = set()
    for digest, author_section in official_hashes.items():
        if digest not in targets:
            continue
        matched.add(digest)
        candidates = targets[digest]
        if len(candidates) == 1 and None not in candidates:
            only = next(iter(candidates))
            if only is not None:
                sections[author_section] = only
    for digest, candidates in sorted(targets.items()):
        if None in candidates or len(candidates) != 1:
            warnings.append(
                f'TextureOverride {digest}: conditional or conflicting replacements'
            )
        elif digest not in matched:
            warnings.append(
                f'TextureOverride {digest}: no verified official texture ({next(iter(candidates))})'
            )
    return sections, warnings


_BINDING_RE = re.compile(r'this\s*=\s*(?:ref\s+)?(resource\w+)')
_INLINE_COMMENT_RE = re.compile(r';.*$')


def _override_lines(section):
    lines = [_INLINE_COMMENT_RE.sub('', line).strip().lower() for line in section.lines]
    lines = [line for line in lines if line and not re.match(r'(hash|match_priority)\s*=', line)]
    # EFMI sections carry a bare `$active = 1` state marker before the hash.
    return [line for line in lines if not re.fullmatch(r'\$[\\\w]+\s*=\s*-?\d+', line)]


def _strip_runtime_wrappers(lines: list[str]) -> list[str]:
    """Drop whole-block ``if <runtime flag> … endif`` wrappers.

    EFMI wraps every texture override in ``if $slot_active`` (plus optional
    detection guards).  Those flags describe the render pass, not a user choice,
    so they must not make an otherwise resolvable static/variant selector look
    like a conflicting conditional replacement.
    """
    while len(lines) >= 3 and lines[-1] == 'endif' and lines[0].startswith(('if ', 'if\t')):
        condition = lines[0][3:].strip()
        if not _is_pure_runtime_guard(condition, set()):
            break
        inner = lines[1:-1]
        depth = 0
        balanced = True
        for line in inner:
            if line.startswith(('if ', 'if\t')):
                depth += 1
            elif line == 'endif':
                depth -= 1
                if depth < 0:
                    balanced = False
                    break
        if not balanced or depth != 0:
            break
        lines = inner
    return lines


def _classify_override(section, resources):
    """Return ``('static', filename)``, ``('variant', variable, choices, else_resource)`` or None."""
    lines = _strip_runtime_wrappers(_override_lines(section))
    bindings = [_BINDING_RE.fullmatch(line) for line in lines]
    if not any(bindings):
        return None
    if len([b for b in bindings if b]) == 1:
        binding = next(b for b in bindings if b)
        guarded = len(lines) == 3 and lines[0] == 'if $object_detected' and lines[-1] == 'endif'
        if guarded or len(lines) == 1:
            resource = resources.get(binding[1])
            if not resource or not resource.normalized_filename:
                return None
            return ('static', resource.normalized_filename)
    # Flat if/elif/else chain of `$variable == integer` branches, each binding one resource.
    if not lines or lines[-1] != 'endif' or not lines[0].startswith(('if ', 'if\t')):
        return None
    body = lines[:-1]
    variable = None
    choices = {}
    else_resource = None
    index = 0
    while index < len(body):
        line = body[index]
        if line.startswith('else') and not line.startswith('else if'):
            branch = None
            if else_resource is not None:
                return None
        else:
            normalized = 'if ' + line[len('else if '):] if line.startswith('else if ') else line
            match = re.fullmatch(r'(?:if|elif)\s+(\$[\\\w]+)\s*==\s*(-?\d+)', normalized)
            if not match:
                return None
            if else_resource is not None:
                return None
            branch = int(match.group(2))
            if variable is None:
                variable = match.group(1)
            elif variable != match.group(1):
                return None
        index += 1
        if index >= len(body):
            return None
        binding = _BINDING_RE.fullmatch(body[index])
        if not binding or not resources.get(binding[1]) or not resources[binding[1]].normalized_filename:
            return None
        index += 1
        if branch is None:
            else_resource = binding[1]
        else:
            if branch in choices and choices[branch] != binding[1]:
                return None
            choices[branch] = binding[1]
        if index < len(body) and not body[index].startswith(('elif ', 'else')):
            return None
    if variable is None or not choices:
        return None
    if len(choices) < 2 and else_resource is None:
        return None
    return ('variant', variable, choices, else_resource)


def resolve_texture_variants(parsed, package: Path):
    """Resolve primary-INI texture overrides against streamed official textures.

    Returns ``(sections, variants, warnings)``: ``sections`` maps an official
    texture author-section to an unconditional mod texture; ``variants`` lists
    flat ``if/elif`` texture selectors keyed by the same author-section.
    """
    resources = {name.casefold(): resource for name, resource in parsed.resources.items()}
    targets = {}
    warnings = []
    official = None
    mod_root = getattr(parsed, 'root', None)
    for section in parsed.sections:
        if not section.name.casefold().startswith('textureoverride'):
            continue
        digest = section.kv.get('hash', '').strip().lower()
        if not re.fullmatch(r'[0-9a-f]{8}', digest):
            continue
        if _is_index_buffer_override(section, resources):
            continue
        if digest in _GLOBAL_TEXTURES:
            if official is None:
                official = _load_or_compute_official_texture_hashes(package)
            if digest not in official:
                _, bindings, malformed = _parse_texture_override_bindings(section, resources, set())
                if not malformed and _report_global_bindings(digest, bindings, mod_root, warnings):
                    continue
        plan = _classify_override(section, resources)
        if plan is None and not any(_BINDING_RE.fullmatch(line) for line in _override_lines(section)):
            continue
        bucket = targets.setdefault(digest, [])
        if plan not in bucket:
            bucket.append(plan)
    sections = {}
    variants = []
    if not targets:
        return sections, variants, warnings
    root = package / 'source'
    manifest = root / 'manifest.json'
    if not manifest.is_file():
        return {}, [], [*warnings, 'TextureOverride hashes require source/manifest.json']
    key_swaps = getattr(parsed, 'key_swaps', {}) or {}
    defaults = getattr(parsed, 'defaults', {}) or {}
    if official is None:
        official = _load_or_compute_official_texture_hashes(package)
    full_sizes = None
    for digest, candidates in sorted(targets.items()):
        if len(candidates) != 1 or candidates[0] is None:
            warnings.append(f'TextureOverride {digest}: conditional or conflicting replacements')
            continue
        plan = candidates[0]
        section_name = official.get(digest)
        if plan[0] == 'static' and mod_root is not None:
            size = _dump_evidence(Path(mod_root) / plan[1], digest).verified_size
            if size is not None:
                # A shared dump has no character binding. Reduced dumps must not
                # replace a higher-resolution source. Keep explicit full-size
                # bindings: the exporter needs them on replacement materials.
                if not section_name:
                    continue
                if full_sizes is None:
                    full_sizes = {
                        item['authorSection']: (item['details']['width'], item['details']['height'])
                        for item in json.loads(manifest.read_text(encoding='utf-8-sig')).get('resources', [])
                        if item.get('type') == 'Texture2D' and item.get('authorSection')
                    }
                if full_sizes.get(section_name) != size:
                    continue
        if not section_name:
            detail = f' ({plan[1]})' if plan[0] == 'static' else ''
            warnings.append(f'TextureOverride {digest}: no verified official texture{detail}')
            continue
        if plan[0] == 'static':
            sections[section_name] = plan[1]
        else:
            _, variable, choice_resources, else_resource = plan
            choices = {}
            for value, resource_name in sorted(choice_resources.items()):
                resource = resources.get(resource_name)
                if resource and resource.normalized_filename:
                    choices[value] = resource.normalized_filename
            key_info = key_swaps.get(variable) or next(
                (value for name, value in key_swaps.items() if name.casefold() == variable.casefold()), {})
            domain = [int(value) for value in (key_info.get('values') or []) if isinstance(value, (int, float))]
            values = sorted({*domain, *choices})
            try:
                default = int(defaults.get(variable, values[0] if values else 0))
            except (TypeError, ValueError):
                default = values[0] if values else 0
            if default not in values and values:
                default = values[0]
            variant = {
                'section': section_name, 'variable': variable,
                'key': str(key_info.get('key') or ''), 'values': values,
                'choices': choices, 'default': default,
                'fallback': (resources.get(else_resource).normalized_filename
                             if else_resource and resources.get(else_resource) else None),
            }
            if variant not in variants:
                variants.append(variant)
    return sections, variants, warnings
