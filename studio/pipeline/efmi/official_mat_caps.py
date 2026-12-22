"""Official EFF material capability inspection and EFFMAT edit validation.

The EFF runtime parser (``reference/upstream/EFF/src/eiem_author_material_edits.h``)
accepts only a fixed whitelist of edit keys and rejects an entire dependency
group on the first unknown property or out-of-range ``render_queue``.  This
module parses official unpacked ``materials/*.mat`` files into
:class:`OfficialMaterialCaps` records, validates candidate edits against the
runtime whitelist (and optionally against a donor material's declared
properties), and selects the best transparent donor material for blend draws.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import math
from pathlib import Path

__all__ = [
    'EFFMAT_ALLOWED_PREFIXES',
    'EFFMAT_ALLOWED_TOP_KEYS',
    'OfficialMaterialCaps',
    'find_transparent_donor',
    'load_official_material_caps',
    'parse_official_mat_file',
    'validate_effmat_edits',
]

EFFMAT_ALLOWED_PREFIXES = frozenset({
    'float',
    'int',
    'value4',
    'color',
    'texture',
    'texture_scale',
    'texture_offset',
    'keyword',
    'tag',
    'remove',
})

EFFMAT_ALLOWED_TOP_KEYS = frozenset({'render_queue'})

_EFFMAT_ALLOWED_REMOVAL_KINDS = frozenset({
    'float',
    'int',
    'color',
    'value4',
    'texture',
    'tag',
})


@dataclass(frozen=True)
class OfficialMaterialCaps:
    """Declared properties and shader capability flags of one official ``.mat``."""

    name: str
    path: str
    floats: dict[str, float]
    textures: frozenset[str]
    value4s: frozenset[str]
    keywords: frozenset[str]
    is_transparent: bool
    supports_alpha_test: bool
    supports_silk_stockings: bool
    supports_fresnel: bool
    supports_matcap: bool
    supports_parallax: bool
    supports_anisotropy: bool
    supports_clearcoat: bool
    supports_wet_rain: bool
    supports_vertex_anim: bool
    supports_emission_breath: bool
    supports_outline: bool
    supports_iridescent: bool
    supports_vfx_fresnel_opacity: bool


def _parse_finite_float(text: str) -> float | None:
    try:
        value = float(text)
    except ValueError:
        return None
    if not math.isfinite(value):
        return None
    return value


def _parse_int(text: str) -> int | None:
    try:
        return int(text, 10)
    except ValueError:
        return None


def _parse_components(text: str, count: int) -> bool:
    parts = [part.strip() for part in text.split(',')]
    if len(parts) != count:
        return False
    return all(_parse_finite_float(part) is not None for part in parts)


def parse_official_mat_file(path: Path) -> OfficialMaterialCaps:
    """Parse one plain-text EFFMAT ``.mat`` file into its capability summary."""
    mat_path = Path(path)
    text = mat_path.read_text(encoding='utf-8', errors='replace')
    name = mat_path.stem
    floats: dict[str, float] = {}
    textures: set[str] = set()
    value4s: set[str] = set()
    keywords: set[str] = set()

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith('#') or line.startswith(';'):
            continue
        if '=' not in line:
            continue
        key, value = line.split('=', 1)
        key = key.strip()
        value = value.strip()
        if not key:
            continue
        if key == 'name' and value:
            name = value
        elif key.startswith('float.'):
            prop = key[6:]
            parsed = _parse_finite_float(value)
            if prop and parsed is not None:
                floats[prop] = parsed
        elif key.startswith('texture.'):
            prop = key[8:]
            if prop:
                textures.add(prop)
        elif key.startswith('texture_scale.'):
            prop = key[14:]
            if prop:
                textures.add(prop)
        elif key.startswith('texture_offset.'):
            prop = key[15:]
            if prop:
                textures.add(prop)
        elif key.startswith('value4.'):
            prop = key[7:]
            if prop:
                value4s.add(prop)
        elif key.startswith('color.'):
            prop = key[6:]
            if prop:
                value4s.add(prop)
        elif key.startswith('keyword.'):
            prop = key[8:]
            if prop and value.lower() in ('1', 'true'):
                keywords.add(prop)

    frozen_textures = frozenset(textures)
    frozen_value4s = frozenset(value4s)
    frozen_keywords = frozenset(keywords)

    return OfficialMaterialCaps(
        name=name,
        path=str(mat_path),
        floats=floats,
        textures=frozen_textures,
        value4s=frozen_value4s,
        keywords=frozen_keywords,
        is_transparent=floats.get('_SurfaceType', 0.0) > 0.5,
        supports_alpha_test=(
            '_EnableAlphaTest' in floats
            or '_AlphaClip' in floats
        ),
        supports_silk_stockings=(
            '_SilkStockings' in floats
            or '_SilkStockingsMask' in frozen_textures
            or '_Pantyhose' in floats
        ),
        supports_fresnel=(
            '_EnableStylizedFresnel' in floats
            or '_StylizedFresnelAmount' in floats
            or '_VFXFresnelPower' in floats
        ),
        supports_matcap=(
            '_UseMatcap' in floats
            or '_MatcapTex' in frozen_textures
        ),
        supports_parallax=(
            '_UseParallax' in floats
            or '_ParallaxTex' in frozen_textures
        ),
        supports_anisotropy=(
            '_UseAnisotropy' in floats
            or '_Anisotropy' in floats
        ),
        supports_clearcoat=(
            '_ClearCoat' in floats
            or '_ClearCoatMask' in frozen_textures
        ),
        supports_wet_rain=(
            '_WetEffectIntensity' in floats
            or '_RainEffectIntensity' in floats
        ),
        supports_vertex_anim=(
            '_VertexAnimationEnable' in floats
            or '_UseVATMap' in floats
            or '_AnimationTexture' in frozen_textures
        ),
        supports_emission_breath='_EmissionAlphaBrightBreath' in floats,
        supports_outline=(
            '_EnableOutline' in floats
            or '_Outline' in floats
            or '_OutlineWidth' in floats
        ),
        supports_iridescent='_SpecRampIridescentMode' in floats,
        supports_vfx_fresnel_opacity='_VFXFresnelAffectOpacity' in floats,
    )


def load_official_material_caps(
    official_package: Path | None,
) -> dict[str, OfficialMaterialCaps]:
    """Scan ``official_package / 'materials'`` for ``*.mat`` files.

    Returns a dictionary keyed by both file stem and declared ``name=`` field.
    """
    if official_package is None:
        return {}
    mat_dir = Path(official_package) / 'materials'
    if not mat_dir.is_dir():
        return {}
    caps_by_name: dict[str, OfficialMaterialCaps] = {}
    for mat_path in sorted(mat_dir.glob('*.mat')):
        try:
            caps = parse_official_mat_file(mat_path)
        except OSError:
            continue
        caps_by_name[mat_path.stem] = caps
        if caps.name:
            caps_by_name[caps.name] = caps
    return caps_by_name


def validate_effmat_edits(
    edits: Mapping[str, str],
    caps: OfficialMaterialCaps | None = None,
) -> tuple[dict[str, str], list[str]]:
    """Validate candidate EFFMAT edits against the runtime whitelist and donor caps.

    Returns ``(safe_edits, rejected_reasons)``.
    """
    safe: dict[str, str] = {}
    rejected: list[str] = []

    for raw_key, raw_value in edits.items():
        key = str(raw_key).strip()
        value = str(raw_value).strip()
        if not key:
            rejected.append('empty EFFMAT edit key')
            continue

        if key in EFFMAT_ALLOWED_TOP_KEYS:
            queue = _parse_int(value)
            if queue is None or not (queue == -1 or 0 <= queue <= 5000):
                rejected.append(
                    f'{key}={value!r}: render_queue must be -1 or an integer in 0..5000'
                )
                continue
            safe[key] = str(queue)
            continue

        dot = key.find('.')
        if dot <= 0 or dot + 1 >= len(key):
            rejected.append(f'{key}: invalid EFFMAT edit key')
            continue

        prefix = key[:dot]
        prop = key[dot + 1:]
        if any(ch in prop for ch in ('\r', '\n', '\t')):
            rejected.append(f'{key}: invalid control character in property name')
            continue
        if prefix not in EFFMAT_ALLOWED_PREFIXES:
            rejected.append(
                f'{key}: prefix {prefix!r} is not in the EFFMAT runtime whitelist'
            )
            continue

        if prefix == 'keyword':
            if value not in ('0', '1'):
                rejected.append(
                    f'{key}={value!r}: keyword value must be "0" or "1"'
                )
                continue
        elif prefix == 'float':
            if _parse_finite_float(value) is None:
                rejected.append(
                    f'{key}={value!r}: float value must be finite numeric'
                )
                continue
        elif prefix == 'int':
            if _parse_int(value) is None:
                rejected.append(
                    f'{key}={value!r}: int value must be an integer'
                )
                continue
        elif prefix in ('value4', 'color'):
            if not _parse_components(value, 4):
                rejected.append(
                    f'{key}={value!r}: {prefix} value must be 4 finite numbers'
                )
                continue
        elif prefix in ('texture_scale', 'texture_offset'):
            if not _parse_components(value, 2):
                rejected.append(
                    f'{key}={value!r}: {prefix} value must be 2 finite numbers'
                )
                continue
        elif prefix == 'texture':
            if not value:
                rejected.append(f'{key}: texture binding must be non-empty')
                continue
        elif prefix == 'remove':
            sep = prop.find('.')
            if sep <= 0 or sep + 1 >= len(prop):
                rejected.append(f'{key}: invalid EFFMAT removal target')
                continue
            rem_kind = prop[:sep]
            if rem_kind not in _EFFMAT_ALLOWED_REMOVAL_KINDS:
                rejected.append(
                    f'{key}: unsupported EFFMAT removal kind {rem_kind!r}'
                )
                continue
            if value not in ('1', 'true'):
                rejected.append(
                    f'{key}={value!r}: removal value must be "1" or "true"'
                )
                continue
        elif prefix == 'tag':
            if '\r' in value or '\n' in value:
                rejected.append(f'{key}: tag value cannot contain newlines')
                continue

        if caps is not None:
            if prefix == 'float' and prop not in caps.floats:
                rejected.append(
                    f'{key}: float property {prop!r} not present on {caps.name!r}'
                )
                continue
            if prefix == 'texture' and prop not in caps.textures:
                rejected.append(
                    f'{key}: texture property {prop!r} not present on {caps.name!r}'
                )
                continue
            if prefix == 'value4' and prop not in caps.value4s:
                rejected.append(
                    f'{key}: value4 property {prop!r} not present on {caps.name!r}'
                )
                continue

        safe[key] = value

    return safe, rejected


def find_transparent_donor(
    caps_by_name: Mapping[str, OfficialMaterialCaps],
    *,
    prefer_zwrite_off: bool = True,
) -> OfficialMaterialCaps | None:
    """Pick the best official transparent donor material from ``caps_by_name``.

    Prefers non-``hairt`` transparent materials (and ``_ZWrite=0`` when
    ``prefer_zwrite_off`` is enabled, such as ``M_actor_*_body_03`` or
    translucent cloth), falling back to ``hairt`` when nothing else exists.
    """
    seen: set[tuple[str, str]] = set()
    candidates: list[OfficialMaterialCaps] = []
    for caps in caps_by_name.values():
        key = (caps.path, caps.name)
        if key in seen or not caps.is_transparent:
            continue
        seen.add(key)
        candidates.append(caps)
    if not candidates:
        return None

    def _rank(caps: OfficialMaterialCaps) -> tuple[int, int, int, int, str]:
        name_cf = caps.name.casefold()
        is_hairt = 1 if 'hairt' in name_cf else 0
        zwrite_on = 1 if caps.floats.get('_ZWrite', 0.0) >= 0.5 else 0
        zwrite_penalty = zwrite_on if prefer_zwrite_off else 0
        is_lod = 1 if '_lod_' in name_cf else 0
        is_body_or_cloth = 0 if ('body' in name_cf or 'cloth' in name_cf) else 1
        return (is_hairt, zwrite_penalty, is_lod, is_body_or_cloth, name_cf)

    return min(candidates, key=_rank)
