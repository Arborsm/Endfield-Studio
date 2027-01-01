"""Texture format and semantic classification heuristics for EFMI resources."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import ContextVar, copy_context
from dataclasses import dataclass, field
import hashlib
import os
from pathlib import Path
import re
import subprocess
import tempfile
from typing import Any

import numpy as np

from studio import platform_compat as pc
from studio.paths import Work, data_root
from studio.pipeline.efmi.dds_files import dds_dxgi_format
from studio.pipeline.efmi.dds_files import resolve_case_folded
from studio.pipeline.efmi.model import ResourceDef
from studio.pipeline.efmi.texture_pixels import DIFF_RAMP_MAX_DARK_ALPHA
from studio.pipeline.efmi.texture_pixels import DIFF_RAMP_MAX_HEIGHT
from studio.pipeline.efmi.texture_pixels import DIFF_RAMP_MIN_LIT_ALPHA
from studio.pipeline.efmi.texture_pixels import DIFF_RAMP_MIN_WIDTH
from studio.pipeline.efmi.texture_pixels import GRAY_CHANNEL_SPREAD
from studio.pipeline.efmi.texture_pixels import GRAY_FRACTION
from studio.pipeline.efmi.texture_pixels import NORMAL_DISK_FRACTION
from studio.pipeline.efmi.texture_pixels import NORMAL_MAX_RADIUS


@dataclass
class _ProbeSession:
    shared_dir: Path | None = None
    pixels: dict[tuple, bytes] = field(default_factory=dict)
    planned: set[Path] = field(default_factory=set)
    tools: dict[tuple, bytes] = field(default_factory=dict)


_probe_cache: ContextVar[_ProbeSession | None] = ContextVar('efmi_probe_cache', default=None)


@contextmanager
def texture_probe_session(shared_dir: Path | None = None):
    """Share decoded pixels, never classification decisions, within one conversion."""
    if shared_dir is None and _probe_cache.get() is not None:
        yield
        return
    token = _probe_cache.set(_ProbeSession(shared_dir))
    try:
        yield
    finally:
        _probe_cache.reset(token)


def shared_probe_dir(root: Path) -> Path | None:
    if not pc.NATIVE_WINDOWS:
        return None
    folder = root / Work.EFMI_PROBES
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError:
        return None
    return folder


def _file_digest(path: Path) -> bytes:
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').digest()


def _lookup_probe_cache(
    cache: _ProbeSession, texconv: Path, path: Path, size: int = 32
) -> tuple[bytes | None, tuple | None, Path | None, bytes | None, bytes | None]:
    """Check in-memory and shared disk probe caches without invoking texconv."""
    stat = path.stat()
    try:
        tool = texconv.stat()
        version = (tool.st_ino, tool.st_size, tool.st_mtime_ns)
    except OSError:
        version = ()
    key = (texconv.absolute(), *version, path.absolute(), stat.st_ino, stat.st_size, stat.st_mtime_ns, size)
    pixels = cache.pixels.get(key)
    shared = None
    source_digest = None
    identity = None
    if pixels is None and cache.shared_dir is not None and size == 32:
        # Only the fixed-size probe is persisted. A collision replaces one
        # slot, never a hit unless the full input, tool and pixels match.
        try:
            tool_key = (texconv.absolute(), *version)
            if tool_key not in cache.tools:
                cache.tools[tool_key] = _file_digest(texconv)
            source_digest = _file_digest(path)
            identity = hashlib.sha256(b'rgba32-v2\0' + cache.tools[tool_key] + source_digest).digest()
            shared = cache.shared_dir / (identity.hex()[:3] + '.rgba')
            with shared.open('rb') as stream:
                digest = stream.read(32)
                data = stream.read(size * size * 4 + 1)
            if len(data) == size * size * 4 and hashlib.sha256(identity + data).digest() == digest:
                cache.pixels[key] = pixels = data
        except OSError:
            pass
    return pixels, key, shared, source_digest, identity


def _probe_pixels(texconv: Path, path: Path, size: int = 32) -> np.ndarray:
    """Read a small RGBA8 probe. Failed or incomplete decodes are never cached."""
    cache = _probe_cache.get()
    shared = None
    key = None
    source_digest = None
    identity = None
    if cache is not None:
        pixels, key, shared, source_digest, identity = _lookup_probe_cache(cache, texconv, path, size)
        if pixels is not None:
            return np.frombuffer(pixels, dtype=np.uint8).reshape(size, size, 4)
    with tempfile.TemporaryDirectory() as td:
        pc.run_tool(texconv, [
            '-ft', 'dds', '-f', 'R8G8B8A8_UNORM', '-dx10', '-m', '1',
            '-w', str(size), '-h', str(size), '-y', '-nologo', '-o', td, str(path),
        ], timeout=15).check_returncode()
        raw = (Path(td) / (path.stem + '.dds')).read_bytes()
    offset = 148 if raw[84:88] == b'DX10' else 128
    pixels = raw[offset:offset + size * size * 4]
    if raw[:4] != b'DDS ' or len(pixels) != size * size * 4:
        raise ValueError('Invalid texconv probe')
    if cache is not None:
        cache.pixels[key] = pixels
        if shared is not None:
            temp = None
            try:
                # texconv opens the input independently, after the initial read.
                if _file_digest(path) != source_digest:
                    return np.frombuffer(pixels, dtype=np.uint8).reshape(size, size, 4)
                # Publish atomically; another conversion may read or repair this entry.
                with tempfile.NamedTemporaryFile(dir=shared.parent, delete=False) as stream:
                    temp = Path(stream.name)
                    stream.write(hashlib.sha256(identity + pixels).digest())
                    stream.write(pixels)
                os.replace(temp, shared)
            except OSError:
                if temp is not None:
                    try:
                        temp.unlink(missing_ok=True)
                    except OSError:
                        pass
    return np.frombuffer(pixels, dtype=np.uint8).reshape(size, size, 4)


# Official Endfield texture suffix taxonomy, mined from inputs/eff-character-sources .mat files.
_OFFICIAL_SUFFIX_RE = re.compile(r'_(RD|RS|HN|MRO|SDF|ST|D|N|P|E|M)(?:_\d+)?$')
_COMPOUND_MASK_RE = re.compile(r'_(cm|hl|sw)_M(?:_\d+)?$')
# EFMI-Tools v0.7.1 dHash texture collector filename pattern:
# ``<prefix>c=<comp_ids> f=<dxgi_format> t=<8-hex> d=<16-hex><suffix>``.
_EFMI_V07_TEXTURE_NAME_RE = re.compile(
    r'(?P<prefix>.*?)'
    r'(?<![a-z0-9_])c=(?P<component_ids>\d+(?:-\d+)*)'
    r'\s+f=(?P<format>[a-z0-9_]+)'
    r'\s+t=(?P<hash>[0-9a-f]{8})'
    r'\s+d=(?P<dhash>[0-9a-f]{16})'
    r'(?P<suffix>.*)',
    re.IGNORECASE,
)


def parse_efmi_v07_texture_name(name: str) -> dict[str, Any] | None:
    """Parse EFMI-Tools v0.7.1 ``c=<ids> f=<fmt> t=<8-hex> d=<16-hex>`` filename."""
    stem = Path(str(name or '').replace('\\', '/')).stem
    match = _EFMI_V07_TEXTURE_NAME_RE.fullmatch(stem)
    if match is None:
        return None
    return {
        'components': [int(v) for v in match.group('component_ids').split('-')],
        'format': match.group('format').upper(),
        'hash': match.group('hash').lower(),
        'dhash': match.group('dhash').lower(),
        'prefix': match.group('prefix').strip(),
        'suffix': match.group('suffix').strip(),
    }
_OFFICIAL_SUFFIX_ROLES = {
    'RD': 'DiffRamp',
    'RS': 'SpecRamp',
    'HN': 'NormalMap',
    'MRO': 'MRO',
    'SDF': 'SDFLightmap',
    'ST': 'OutlineMask',
    'D': 'Diffuse',
    'N': 'NormalMap',
    'P': 'LightMap',
    'E': 'Emissive',
}
_COMPOUND_MASK_ROLES = {
    'cm': 'SDFMask',
    'hl': 'Highlight',
    'sw': 'HairBrowMask',
}
_SOF_MARKERS = frozenset({
    0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
    0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF,
})


def official_suffix_role(name: str) -> str | None:
    """Classify a texture stem/resource name by the official Endfield suffix system."""
    stem = name.replace('\\', '/').rsplit('/', 1)[-1]
    for ext in ('.dds', '.png', '.jpg', '.jpeg', '.tga', '.tex'):
        if stem.lower().endswith(ext):
            stem = stem[:-len(ext)]
    if not stem:
        return None
    comp = _COMPOUND_MASK_RE.search(stem)
    if comp:
        return _COMPOUND_MASK_ROLES[comp.group(1)]
    m = _OFFICIAL_SUFFIX_RE.search(stem)
    if not m:
        return None
    suffix = m.group(1)
    if suffix == 'D' and '_lut' in stem.lower():
        return 'ShadowLut'
    return _OFFICIAL_SUFFIX_ROLES.get(suffix)


def _jpeg_dims(data: bytes) -> tuple[int, int]:
    """Extract ``(width, height)`` from JPEG header segments."""
    if len(data) < 4 or data[:2] != b'\xff\xd8':
        return 0, 0
    idx = 2
    n = len(data)
    while idx + 1 < n:
        if data[idx] != 0xFF:
            idx += 1
            continue
        while idx < n and data[idx] == 0xFF:
            idx += 1
        if idx >= n:
            break
        marker = data[idx]
        idx += 1
        if marker in (0x01, 0xD8) or 0xD0 <= marker <= 0xD7:
            continue
        if marker in (0xD9, 0xDA):
            break
        if idx + 2 > n:
            break
        seg_len = int.from_bytes(data[idx:idx + 2], 'big')
        if seg_len < 2 or idx + seg_len > n:
            break
        if marker in _SOF_MARKERS and seg_len >= 7:
            h = int.from_bytes(data[idx + 3:idx + 5], 'big')
            w = int.from_bytes(data[idx + 5:idx + 7], 'big')
            return w, h
        idx += seg_len
    return 0, 0


class TextureKindInference:
    """Stateful texture classifier with per-parse texconv/statistics caches."""

    def __init__(self, root: Path, resources: dict[str, ResourceDef]):
        self.root = Path(root)
        self.resources = resources
        self._texconv_bin: list[Path | None] = []
        self._srgb_stats_cache: dict[
            str, tuple[float, float, float, float] | None
        ] = {}
        self._pixels_cache: dict[str, tuple[int, int, np.ndarray] | None] = {}
        # Mod-wide dominant ``ps-tN`` DXGI format hints, filled by the parser
        # after construction; used as a fallback when a binding site carries
        # no explicit ``->Format`` guard of its own.
        self.slot_format_hints: dict[str, str] = {}
        # Variables that hold one slot's format (``$X = ps-tN->Format``), so a
        # guard testing the variable counts as a guard on that slot; filled
        # by the parser like ``slot_format_hints``.
        self.format_variables: dict[str, str] = {}
        # ``ps-tN`` slots the mod's ShaderRegex declarations add; a binding
        # there is never a material map.  Filled by the parser.
        self.injected_slots: frozenset[str] = frozenset()
        # Parsed ``[Filter*]`` sections (EFMI ALPHA-14 dHash texture overrides),
        # filled by the parser after construction.
        self.filters: dict[str, Any] = {}

    def dds_dims(self, path: Path) -> tuple[int, int]:
        """Read ``(width, height)`` from DDS, PNG, or JPEG headers without PIL."""
        try:
            with path.open('rb') as stream:
                hdr = stream.read(65536)
            if len(hdr) >= 20 and hdr[:4] == b'DDS ':
                h = int.from_bytes(hdr[12:16], 'little')
                w = int.from_bytes(hdr[16:20], 'little')
                return w, h
            if (
                len(hdr) >= 24
                and hdr[:8] == b'\x89PNG\r\n\x1a\n'
                and hdr[12:16] == b'IHDR'
            ):
                w = int.from_bytes(hdr[16:20], 'big')
                h = int.from_bytes(hdr[20:24], 'big')
                return w, h
            if len(hdr) >= 4 and hdr[:2] == b'\xff\xd8':
                return _jpeg_dims(hdr)
        except OSError:
            pass
        return 0, 0

    def _get_texconv(self) -> Path | None:
        if not self._texconv_bin:
            found: Path | None = None
            try:
                from studio.deps.resolver import DependencyResolver

                td = DependencyResolver(
                    data_root(),
                    interactive=False,
                    assume_yes=False,
                    allow_download=False,
                ).find_eff_native_tools()
                if td and (td / 'nativepack' / 'texconv.exe').is_file():
                    found = (td / 'nativepack' / 'texconv.exe').resolve()
            except (ImportError, OSError, RuntimeError, ValueError):
                found = None
            self._texconv_bin.append(found)
        return self._texconv_bin[0]

    def sample_dds_rgb_stats(
        self, path: Path
    ) -> tuple[float, float, float, float] | None:
        """Return ``(rgb_mean_max, nonzero_ratio, alpha_mean, trans_alpha_ratio)``.

        ``rgb_mean_max`` and ``nonzero_ratio`` are computed over opaque texels
        (``alpha > 16/255``) so unpadded Substance Painter / cutout UV sheets
        with transparent ``RGBA=(0,0,0,0)`` backgrounds are never misclassified
        as dark ``Emissive`` maps.
        """
        key = str(path)
        if key in self._srgb_stats_cache:
            return self._srgb_stats_cache[key]
        res_stats: tuple[float, float, float, float] | None = None
        im: np.ndarray | None = None
        cached_px = self._pixels_cache.get(key)
        if cached_px is not None:
            im = cached_px[2].astype(np.float32) / 255.0
        elif path.is_file():
            tc = self._get_texconv()
            if tc is not None:
                if path.suffix.lower() == '.dds' and key not in self._pixels_cache:
                    probe = self.sample_dds_pixels(path)
                    if probe is not None:
                        im = probe[2].astype(np.float32) / 255.0
                else:
                    try:
                        im = _probe_pixels(tc, path).astype(np.float32) / 255.0
                    except (OSError, subprocess.SubprocessError, ValueError, pc.WineUnavailableError):
                        im = None
        if im is None and path.is_file():
            try:
                from PIL import Image

                with Image.open(path) as img:
                    thumb = img.convert('RGBA').resize(
                        (32, 32), Image.Resampling.BILINEAR
                    )
                    im = np.asarray(thumb, dtype=np.float32) / 255.0
            except Exception:
                im = None
        if im is not None:
            rgb = im[..., :3]
            alpha = im[..., 3]
            opaque_mask = alpha > (16.0 / 255.0)
            if np.any(opaque_mask):
                opaque_rgb = rgb[opaque_mask]
                rgb_mean_max = float(opaque_rgb.mean(axis=0).max())
                nonzero_ratio = float(
                    (opaque_rgb.max(axis=-1) > 0.02).mean()
                )
            else:
                rgb_mean_max = float(rgb.mean(axis=(0, 1)).max())
                nonzero_ratio = float((rgb.max(axis=-1) > 0.02).mean())
            alpha_mean = float(alpha.mean())
            trans_alpha_ratio = float((alpha < 0.05).mean())
            res_stats = (
                rgb_mean_max,
                nonzero_ratio,
                alpha_mean,
                trans_alpha_ratio,
            )
        self._srgb_stats_cache[key] = res_stats
        return res_stats

    def sample_dds_pixels(
        self, path: Path
    ) -> tuple[int, int, np.ndarray] | None:
        """Decode a DDS to a 32x32 RGBA uint8 probe ``(orig_width, orig_height, pixels)``."""
        key = str(path)
        if key in self._pixels_cache:
            return self._pixels_cache[key]
        result: tuple[int, int, np.ndarray] | None = None
        tc = self._get_texconv()
        if tc is not None and path.is_file():
            try:
                with path.open('rb') as stream:
                    hdr = stream.read(148)
            except OSError:
                hdr = b''
            if len(hdr) >= 128 and hdr[:4] == b'DDS ':
                orig_w = int.from_bytes(hdr[16:20], 'little')
                orig_h = int.from_bytes(hdr[12:16], 'little')
                try:
                    result = (orig_w, orig_h, _probe_pixels(tc, path).copy())
                except (OSError, subprocess.SubprocessError, ValueError, pc.WineUnavailableError):
                    result = None
        self._pixels_cache[key] = result
        return result

    @staticmethod
    def _is_strip(probe) -> bool:
        """Whether the sampled DDS is a lookup strip (wide, at most a few rows)."""
        orig_w, orig_h, _px = probe
        return orig_w >= DIFF_RAMP_MIN_WIDTH and orig_h <= DIFF_RAMP_MAX_HEIGHT

    @staticmethod
    def _strip_is_diff_ramp(probe) -> bool:
        """A strip whose alpha runs from dark at the left to lit at the right."""
        _w, _h, px = probe
        row = px[px.shape[0] // 2]
        return (
            int(row[0, 3]) <= DIFF_RAMP_MAX_DARK_ALPHA
            and int(row[-1, 3]) >= DIFF_RAMP_MIN_LIT_ALPHA
        )

    def _classify_linear_dds(self, fpath: Path | None) -> str:
        """Arbitrate roles inside non-sRGB (linear) containers."""
        if fpath is None or not fpath.is_file() or fpath.suffix.lower() != '.dds':
            return 'LightMap'
        probe = self.sample_dds_pixels(fpath)
        if probe is None:
            return 'LightMap'
        if self._is_strip(probe) and self._strip_is_diff_ramp(probe):
            return 'DiffRamp'
        px = probe[2]
        red = px[:, :, 0].astype(np.int32).ravel()
        green = px[:, :, 1].astype(np.int32).ravel()
        blue = px[:, :, 2].astype(np.int32).ravel()
        samples = len(red)
        spread = np.maximum.reduce([red, green, blue]) - np.minimum.reduce(
            [red, green, blue]
        )
        gray = int(np.sum(spread <= GRAY_CHANNEL_SPREAD))
        filler = ((red <= 5) & (green <= 5)) | ((red >= 250) & (green >= 250))
        used = int(np.sum(~filler))
        if used:
            nx = red[~filler] / 127.5 - 1.0
            ny = green[~filler] / 127.5 - 1.0
            radius = np.hypot(nx, ny)
            in_disk = radius <= 1.02
            n_in = int(np.sum(in_disk))
            # Tangent-space normals cluster around encoded xy zero, so the
            # used texels' red/green means must sit near 0.5.  Packed
            # lightmaps in linear BC7 containers (Endfield object-system
            # mods) instead pin one or both channels near full intensity,
            # which otherwise fakes an in-disk normal distribution.
            red_mean = float(np.mean(red[~filler])) / 255.0
            green_mean = float(np.mean(green[~filler])) / 255.0
            means_plausible = (
                abs(red_mean - 0.5) <= 0.2 and abs(green_mean - 0.5) <= 0.2
            )
            if (
                means_plausible
                and n_in > 0
                and n_in >= NORMAL_DISK_FRACTION * used
                and float(radius[in_disk].mean()) <= NORMAL_MAX_RADIUS
                and gray < GRAY_FRACTION * samples
            ):
                return 'NormalMap'
        if gray >= GRAY_FRACTION * samples:
            return 'Mask'
        return 'LightMap'

    def _classify_srgb_dds(self, fpath: Path) -> str | None:
        """Separate Endfield BC7-sRGB ``_BaseMap`` from opaque dark ``_EmissionMap``."""
        low_fn = fpath.name.lower()
        if '9750205d' in low_fn:
            return None
        if fpath.is_file() and fpath.suffix.lower() == '.dds':
            probe = self.sample_dds_pixels(fpath)
            if probe is not None and self._is_strip(probe):
                # A 512x1 lookup strip is never a base or emission map (Kay
                # Champagne Tide binds RGBA8 ramps on ps-t14/ps-t15 in its
                # slot-shifted pass, and they became ``_BaseMap``).  Without
                # the diffuse-ramp alpha signature its ramp role is unknown,
                # so it takes no material slot and the donor's ramp stays.
                return 'DiffRamp' if self._strip_is_diff_ramp(probe) else None
            stats = self.sample_dds_rgb_stats(fpath)
            if stats is not None:
                rgb_mean_max, nonzero_ratio, alpha_mean, trans_ratio = stats
                if (
                    alpha_mean > 0.5
                    and rgb_mean_max < 0.03
                    and nonzero_ratio < 0.12
                ):
                    return 'Emissive'
                if trans_ratio > 0.5 and 't=' in low_fn:
                    if self._matches_emotion_atlas(fpath):
                        return 'EmotionMap'
                    # Multi-component hash-dump sRGB textures that are mostly
                    # transparent cannot be opaque character albedos or single-
                    # component iris diffuses; avoid polluting ``_BaseMap``.
                    comp_m = re.search(r'components-([\d-]+)', low_fn)
                    if comp_m and len(comp_m.group(1).split('-')) >= 2:
                        return 'DecalOverlay'
                if (
                    trans_ratio > 0.5
                    and rgb_mean_max < 0.03
                    and nonzero_ratio < 0.12
                ):
                    # Near-black and mostly transparent: nothing a base map
                    # could show (Kay Champagne Tide ``t027`` on ps-t22 of its
                    # slot-shifted pass, 93% transparent, RGB mean 0.0035).
                    return None
        return 'Diffuse'

    def _matches_emotion_atlas(self, fpath: Path) -> bool:
        """Return True when ``fpath`` structurally matches an official emotion atlas."""
        probes = _official_emotion_atlas_probes(texconv=self._get_texconv())
        if not probes:
            return False
        sample = self.sample_dds_pixels(fpath)
        if sample is None:
            return False
        _w, _h, px = sample
        arr = px.astype(np.float32) / 255.0
        lum, alpha = _probe_arrays(arr)
        lum_flip = lum[::-1, :]
        alpha_flip = alpha[::-1, :]
        for ref_lum, ref_alpha in probes:
            alp_score = max(_ncc(alpha, ref_alpha), _ncc(alpha_flip, ref_alpha))
            lum_score = max(_ncc(lum, ref_lum), _ncc(lum_flip, ref_lum))
            if alp_score >= 0.45 or (alp_score >= 0.25 and lum_score >= 0.45):
                return True
        return False

    def declared_dxgi_format(self, resource_name: str) -> int | None:
        """The DXGI format the DDS bound as ``resource_name`` declares."""
        res_obj = self.resources.get(resource_name)
        filename = res_obj.normalized_filename if res_obj else None
        if not filename or not filename.lower().endswith('.dds'):
            return None
        path = resolve_case_folded(self.root / filename)
        return dds_dxgi_format(path) if path is not None else None

    def infer_texture_kind(
        self, resource_name: str, format_hint: str | None = None
    ) -> str | None:
        """Infer the semantic texture kind for ``resource_name``."""
        low = resource_name.lower()
        if any(
            tok in low
            for tok in (
                'backup',
                'saved',
                'slotbackup',
                'togglepanel',
                'linogui',
                'slothover',
                'background',
                'button',
                '9750205d',
            )
        ):
            return None
        res_obj = self.resources.get(resource_name)
        fname0 = (res_obj.normalized_filename or '') if res_obj else ''
        for candidate in (resource_name, fname0):
            role = official_suffix_role(candidate)
            if role:
                return role

        fname = fname0.lower()
        stem_low = Path(fname).stem if fname else ''

        if (
            'dissolvemap' in low or 'dissolve' in low or 'dissolve' in stem_low
            or low.endswith(('_dissolvetex', '_dissolve'))
        ):
            return 'DissolveMap'
        if 'fxmap' in low or 'cutout' in low or 'fxmap' in stem_low:
            return 'FXMap'
        if 'highlight' in low or 'highlight' in stem_low:
            return 'HighLightMap'
        if 'rainmap' in low or 'rainmap' in stem_low:
            return 'Rainmap'
        if (
            any(
                tok in low
                for tok in (
                    'noemission',
                    'emissive',
                    'emission',
                    'glowmap',
                    'glow',
                )
            )
            or stem_low in ('glow', 'glowmap', 'emissive', 'emission')
            or stem_low.endswith(
                ('_glow', '-glow', '_emissive', '-emissive', '_emission', '-emission')
            )
            or bool(re.fullmatch(r'\d+g\d*', stem_low))
        ):
            return 'Emissive'
        fpath = (
            (self.root / res_obj.normalized_filename)
            if (res_obj and res_obj.normalized_filename)
            else None
        )
        if (
            'diffuse' in low
            or 'albedo' in low
            or low.endswith(('_d', '-d', '_d1', '_d2'))
        ):
            return 'Diffuse'
        if (
            low.endswith(('_hn', '-hn'))
            or stem_low.endswith(('_hn', '-hn'))
        ):
            return 'SplitNormalMap'
        if 'normal' in low or low.endswith(('_n', '-n', '_n1', '_n2')):
            return 'NormalMap'
        if stem_low == 'sn' or stem_low.endswith(('_sn', '-sn')):
            is_srgb_dds = False
            if fpath and fpath.is_file() and fpath.suffix.lower() == '.dds':
                try:
                    with fpath.open('rb') as stream:
                        hdr = stream.read(148)
                    if (
                        len(hdr) >= 148
                        and hdr[:4] == b'DDS '
                        and hdr[84:88] == b'DX10'
                        and int.from_bytes(hdr[128:132], 'little')
                        in (29, 72, 75, 78, 91, 99)
                    ):
                        is_srgb_dds = True
                except OSError:
                    pass
            if not is_srgb_dds:
                return 'SplitNormalMap'
        if (
            'lightmap' in low
            or low.endswith('property') or stem_low.endswith('property')
            or low.endswith(('_l', '_p', '_mor', '-mor', '_m1', '_m2'))
            or stem_low == 'tm'
            or stem_low.endswith(('_tm', '-tm'))
        ):
            return 'LightMap'
        if 'ramp' in low or 'ramp' in stem_low:
            return 'DiffRamp'
        if 'mask' in low:
            if (
                any(tok in fname for tok in ('bc7_linear', 'bc7-linear'))
                and 'hair_mask' not in low
            ):
                return 'LightMap'
            return 'Mask'
        if format_hint:
            fh = format_hint.upper()
            if 'SRGB' in fh:
                return self._classify_srgb_dds(fpath) if fpath else 'Diffuse'
            if 'BC5_' in fh:
                return 'NormalMap'
            if 'BC7_UNORM' in fh:
                return self._classify_linear_dds(fpath)
            if 'BC4_' in fh:
                return 'Mask'
        if fname:
            if any(
                bad in fname
                for bad in (
                    'togglepanel',
                    'slothover',
                    '/res/',
                    'background',
                    'button',
                    'logo',
                )
            ):
                return None
            v07 = parse_efmi_v07_texture_name(fname0)
            if v07 is not None:
                affix = f"{v07['prefix']} {v07['suffix']}".lower()
                if any(tok in affix for tok in ('emissive', 'emission', 'glow')):
                    return 'Emissive'
                if any(tok in affix for tok in ('albedo', 'diffuse')):
                    return 'Diffuse'
                if 'normal' in affix:
                    return 'NormalMap'
                if 'lightmap' in affix:
                    return 'LightMap'
            else:
                if any(
                    tok in fname
                    for tok in ('albedo', '_d.dds', '-d.dds', 'diffuse', 'skin.dds')
                ):
                    return 'Diffuse'
                if any(
                    tok in fname
                    for tok in (
                        'bc7-srgb',
                        'bc7_srgb',
                        'bc3-srgb',
                        'bc3_srgb',
                        'bc1-srgb',
                    )
                ):
                    return self._classify_srgb_dds(fpath) if fpath else 'Diffuse'
                if any(
                    tok in fname
                    for tok in (
                        'bc5-linear',
                        'bc5_linear',
                        'bc5-unorm',
                        'bc5_unorm',
                        'normal',
                        '_n.dds',
                        '-n.dds',
                        '_hn.dds',
                    )
                ):
                    return 'NormalMap'
                if any(
                    tok in fname
                    for tok in (
                        'bc7-linear',
                        'bc7_linear',
                        'lightmap',
                        '_mor.dds',
                        '_p.dds',
                        '_l.dds',
                    )
                ):
                    comp_m = re.search(r'components-([\d-]+)', fname)
                    if comp_m and len(comp_m.group(1).split('-')) >= 4:
                        return None
                    return self._classify_linear_dds(fpath)
            if fpath and fpath.is_file() and fpath.suffix.lower() == '.dds':
                try:
                    with fpath.open('rb') as stream:
                        hdr = stream.read(148)
                    if len(hdr) >= 128 and hdr[:4] == b'DDS ':
                        fourcc = hdr[84:88]
                        if fourcc in (b'ATI2', b'BC5U', b'BC5S'):
                            return 'NormalMap'
                        if fourcc in (b'DXT1', b'DXT3', b'DXT5'):
                            return self._classify_srgb_dds(fpath)
                        if fourcc == b'DX10' and len(hdr) >= 148:
                            dxgi_fmt = int.from_bytes(hdr[128:132], 'little')
                            if dxgi_fmt in (28, 29, 71, 72, 74, 75, 77, 78, 87, 91, 99):
                                return self._classify_srgb_dds(fpath)
                            if dxgi_fmt in (83, 84):
                                return 'NormalMap'
                            if dxgi_fmt == 98:
                                comp_m = re.search(
                                    r'components-([\d-]+)', fname
                                )
                                if not (
                                    comp_m
                                    and len(comp_m.group(1).split('-')) >= 4
                                ):
                                    return self._classify_linear_dds(fpath)
                except OSError:
                    pass
            # EFMI-Tools v0.7.1 filename pattern ``c=<ids> f=<fmt> t=<8-hex> d=<16-hex>``:
            # evaluated AFTER actual DDS header probing so filename clues never
            # override real on-disk DDS header truth.
            if v07 is not None:
                fmt = v07['format']
                if 'SRGB' in fmt:
                    return self._classify_srgb_dds(fpath) if fpath else 'Diffuse'
                if 'BC5_' in fmt or fmt in ('ATI2', 'BC5U', 'BC5S'):
                    return 'NormalMap'
                if 'BC7_UNORM' in fmt:
                    return self._classify_linear_dds(fpath)
                if 'BC4_' in fmt or fmt in ('ATI1', 'BC4U', 'BC4S'):
                    return 'Mask'
                if any(
                    tok in fmt
                    for tok in (
                        'BC1_UNORM',
                        'BC2_UNORM',
                        'BC3_UNORM',
                        'R8G8B8A8_UNORM',
                        'B8G8R8A8_UNORM',
                    )
                ):
                    return self._classify_srgb_dds(fpath) if fpath else 'Diffuse'
        return None


class TextureProbePlan(TextureKindInference):
    """Trace reachable bindings without decoding or publishing any material decisions."""

    @staticmethod
    def needed(source: TextureKindInference) -> bool:
        session = _probe_cache.get()
        if session is None or source.root in session.planned:
            return False
        session.planned.add(source.root)
        # Small sets rarely repay a second walk through the draw commands.
        return sum((r.normalized_filename or '').lower().endswith('.dds')
                   for r in source.resources.values()) >= 4

    def __init__(self, source: TextureKindInference):
        super().__init__(source.root, source.resources)
        self.filters = source.filters
        self.slot_format_hints = source.slot_format_hints
        self.format_variables = source.format_variables
        self.injected_slots = source.injected_slots
        self._texconv_bin = source._texconv_bin
        self.paths: set[Path] = set()
        self.uncached_paths: set[Path] = set()
        self._cached_paths: set[Path] = set()

    def _cached_pixels_for(self, path: Path) -> np.ndarray | None:
        cache = _probe_cache.get()
        if cache is None:
            return None
        tool = self._get_texconv()
        if tool is None or not path.is_file():
            return None
        try:
            pixels, *_ = _lookup_probe_cache(cache, tool, path, 32)
        except OSError:
            return None
        if pixels is None:
            return None
        return np.frombuffer(pixels, dtype=np.uint8).reshape(32, 32, 4)

    def sample_dds_pixels(self, path: Path) -> tuple[int, int, np.ndarray] | None:
        key = str(path)
        if key in self._pixels_cache:
            return self._pixels_cache[key]
        cached = self._cached_pixels_for(path)
        if cached is not None:
            try:
                with path.open('rb') as stream:
                    hdr = stream.read(148)
            except OSError:
                hdr = b''
            if len(hdr) >= 128 and hdr[:4] == b'DDS ':
                orig_w = int.from_bytes(hdr[16:20], 'little')
                orig_h = int.from_bytes(hdr[12:16], 'little')
                result = (orig_w, orig_h, cached.copy())
                self._pixels_cache[key] = result
                self._cached_paths.add(path)
                return result
        self.paths.add(path)
        self.uncached_paths.add(path)
        return None

    def sample_dds_rgb_stats(
        self, path: Path
    ) -> tuple[float, float, float, float] | None:
        key = str(path)
        if key in self._srgb_stats_cache:
            return self._srgb_stats_cache[key]
        if key in self._pixels_cache and self._pixels_cache[key] is not None:
            return super().sample_dds_rgb_stats(path)
        cached = self._cached_pixels_for(path)
        if cached is not None:
            im = cached.astype(np.float32) / 255.0
            rgb = im[..., :3]
            alpha = im[..., 3]
            opaque_mask = alpha > (16.0 / 255.0)
            if np.any(opaque_mask):
                opaque_rgb = rgb[opaque_mask]
                rgb_mean_max = float(opaque_rgb.mean(axis=0).max())
                nonzero_ratio = float((opaque_rgb.max(axis=-1) > 0.02).mean())
            else:
                rgb_mean_max = float(rgb.mean(axis=(0, 1)).max())
                nonzero_ratio = float((rgb.max(axis=-1) > 0.02).mean())
            stats = (
                rgb_mean_max,
                nonzero_ratio,
                float(alpha.mean()),
                float((alpha < 0.05).mean()),
            )
            self._srgb_stats_cache[key] = stats
            self._cached_paths.add(path)
            return stats
        self.paths.add(path)
        self.uncached_paths.add(path)
        return None

    def prefetch(self) -> None:
        targets = self.uncached_paths or (self.paths - self._cached_paths)
        if len(targets) < 2:
            return
        tool = self._get_texconv()
        if tool is None:
            return

        def decode(path: Path) -> None:
            try:
                _probe_pixels(tool, path)
            except (OSError, subprocess.SubprocessError, ValueError, pc.WineUnavailableError):
                # The real pass retries missing probes and owns fallback policy.
                pass

        # Limit simultaneous full-resolution decompressions. Each worker gets
        # its own context but shares this conversion's immutable pixel entries.
        with ThreadPoolExecutor(max_workers=3) as pool:
            jobs = [pool.submit(copy_context().run, decode, path) for path in sorted(targets)]
            for job in jobs:
                job.result()


# ---------------------------------------------------------------------------
# Lightweight official emotion-atlas probe for hash-unknown transparent sRGB
# replacements (e.g. edited emotion decal atlases whose runtime hash differs
# from the per-character source package).  Only unique ``*emotion_atlas*.png``
# templates are decoded (typically a single file across all official packages),
# and DDS probes are compared in both normal and vertically-flipped orientations
# because D3D11 DDS rows are top-down while Unity-extracted PNGs are bottom-up.
# ---------------------------------------------------------------------------

_EMOTION_PROBE_CACHE: tuple[
    tuple[tuple[str, int, int], ...], list[tuple[np.ndarray, np.ndarray]]
] | None = None


def _probe_arrays(arr: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    lum = arr[..., :3].astype(np.float64).mean(axis=-1)
    alpha = arr[..., 3].astype(np.float64)
    return lum, alpha


def _ncc(x: np.ndarray, y: np.ndarray) -> float:
    xf = x.ravel() - float(x.mean())
    yf = y.ravel() - float(y.mean())
    nx = float(np.linalg.norm(xf))
    ny = float(np.linalg.norm(yf))
    if nx < 1e-9 or ny < 1e-9:
        return 0.0
    return float(np.dot(xf, yf) / (nx * ny))


def _png_probe_arrays(
    path: Path, size: int = 32, texconv: Path | None = None
) -> tuple[np.ndarray, np.ndarray] | None:
    try:
        from PIL import Image

        with Image.open(path) as raw_im:
            im = raw_im.convert('RGBA').resize((size, size), Image.BILINEAR)
            arr = np.array(im, dtype=np.float32) / 255.0
        return _probe_arrays(arr)
    except ImportError:
        pass
    except (OSError, ValueError):
        return None
    if texconv is None or not path.is_file():
        return None
    try:
        return _probe_arrays(_probe_pixels(texconv, path, size).astype(np.float32) / 255.0)
    except (OSError, subprocess.SubprocessError, ValueError, pc.WineUnavailableError):
        return None


def _official_emotion_atlas_probes(
    sources_dir: Path | None = None,
    texconv: Path | None = None,
) -> list[tuple[np.ndarray, np.ndarray]]:
    """Return cached 32x32 ``(lum, alpha)`` probes for unique official emotion atlases."""
    global _EMOTION_PROBE_CACHE
    use_default = sources_dir is None
    base_dir = (
        (data_root() / 'inputs' / 'eff-character-sources')
        if use_default
        else Path(sources_dir)
    )
    if not base_dir.is_dir():
        return []
    unique_files: dict[str, Path] = {}
    snapshot: list[tuple[str, int, int]] = []
    for pkg in sorted(base_dir.iterdir()):
        tex_dir = pkg / 'textures'
        if not pkg.is_dir() or not tex_dir.is_dir():
            continue
        for png in sorted(tex_dir.glob('*emotion_atlas*.png')):
            key = png.name.casefold()
            if key in unique_files:
                continue
            try:
                st = png.stat()
            except OSError:
                continue
            unique_files[key] = png
            snapshot.append((key, st.st_mtime_ns, st.st_size))
    snap_tuple = tuple(snapshot)
    if (
        use_default
        and _EMOTION_PROBE_CACHE is not None
        and _EMOTION_PROBE_CACHE[0] == snap_tuple
    ):
        return _EMOTION_PROBE_CACHE[1]
    probes: list[tuple[np.ndarray, np.ndarray]] = []
    for png in unique_files.values():
        arrays = _png_probe_arrays(png, texconv=texconv)
        if arrays is not None:
            probes.append(arrays)
    if use_default:
        _EMOTION_PROBE_CACHE = (snap_tuple, probes)
    return probes
