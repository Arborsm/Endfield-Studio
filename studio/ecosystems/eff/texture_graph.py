"""Conservative resource-graph analysis for authored EFF Format 3 packages.

This module deliberately answers *what is safe to touch*, not *what looks
small*.  It is used before texture resizing, exact-axis compaction, UV atlas
repacking and mip regeneration, so every decision that cannot be proved from the
package metadata is rejected with a stable reason code.

The graph is built from the same sections the exporter writes: ``Texture*``
declarations, ``Material*`` texture slots, ``Mesh*`` paths, ``Part*`` bindings
and the ``Replace*``/``Rule*``/``Binding*`` sections that can change visibility.
A DDS file is identified by its lower-case, forward-slash relative path.

Returned mapping keys (all lower-case DDS paths):

``blocked``
    A direct resize / recompress / mip rewrite would be unsafe.
``atlasBlocked``
    A UV atlas rewrite would be unsafe.  This is a superset of ``blocked`` so a
    caller may safely use only this mapping for atlas work.
``constant``
    Proven-uniform textures (RGBA, including alpha, and every stored mip).
    Only populated when ``detailed=True``; never inferred from metadata alone.
``visibility``
    ``{mesh_rel: stable_visibility_key}``.  Equal keys mean coincident Part
    conditions (or one unconditional Part).  Unknown conditions never collapse
    into ``always``.
``family``
    ``{mesh_rel: family_key}`` where family is ``opaque``, ``cutout``,
    ``transparent``, ``cutout_transparent``, ``effect``, ``mixed`` or
    ``unknown``.
``budget``
    Offline *declared texture bytes*, not measured VRAM.  ``declaredBytes`` is
    every unique declared DDS that exists in the package; ``defaultBytes`` and
    ``currentBytes`` follow Part visibility at declared defaults and at
    ``state.ini`` values; ``worstBytes`` is the largest concurrent set over the
    finite switch domains.  ``conservative`` is True when any answer had to fall
    back to an upper bound.
``protected``
    High-detail face/eye/hair-ish textures that must not be resized or repacked.
``activeMeshes``
    Meshes with at least one Part that is visible at declared defaults or whose
    visibility is unknown.  Useful as an ROI weight for bin plans.
"""

from __future__ import annotations

import hashlib
import itertools
import math
import posixpath
import re
import stat
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable

from studio.core.effres import EffresError, read_material_resource
from studio.core.texture_optimizer import read_dds_info
from studio.ecosystems.eff.texture_symmetry import inspect_dds
from studio.pipeline.efmi.resource_dedupe import (
    _Binary,
    _Expr,
    _Lit,
    _Unary,
    _Var,
    _VisParseError,
    _eval_expr,
    _format_expr,
    _parse_visible,
)
from studio.pipeline.efmi.vanilla_base import _Section
from studio.viewer.package_descriptor import extract_material_props

__all__ = ['analyze_graph']

_MAX_STATES = 4096
_SMALL_MAX_DIM = 64

# Texture slots with ordinary normalized-UV sampling.  This intentionally
# matches the exact-texture pass: a LUT, ramp, mask, dissolve map, attachment or
# effect input can depend on the original dimensions even when the material
# calls it a texture.
_DIRECT_SLOTS = frozenset({
    'texture._basemap', 'texture._bumpmap', 'texture._metallicglossmap',
    'texture._linemap', 'texture._emissionmap',
})
_LUT_SLOT_RE = re.compile(
    r'(?:lut|ramp|lightmap|sdf|gradient|curve|lookup|matcap|rampmap)', re.I
)
_HIGH_DETAIL_RE = re.compile(
    r'(?:face|iris|eye(?:brow|lash|shadow|white|ball)?|brow|lash|mouth|'
    r'teeth|tongue|head_face|hair|hs_\d)',
    re.I,
)
_EFFECT_RE = re.compile(r'(?:vfx|effect|fx_|toppotential|_skill_)', re.I)
_PATH_TOKEN_RE = re.compile(r'[A-Za-z_][A-Za-z0-9_.\-]*')
_VAR_RE = re.compile(r'\$[A-Za-z_][A-Za-z0-9_\\]*')

_DIRECT_REASON_PRIORITY = (
    'unsafe_texture_path',
    'missing_texture',
    'invalid_dds',
    'native_texture_path',
    'format_not_3',
    'runtime_custom_consumer',
    'unknown_consumer',
    'unknown_texture_reference',
    'texture_transform',
    'lut_slot',
    'custom_slot',
    'custom_sampler',
    'mixed_sampler_contexts',
    'mixed_linear_contexts',
    'mixed_slot_contexts',
    'small_texture',
)
_ATLAS_REASON_PRIORITY = _DIRECT_REASON_PRIORITY + ('incomplete_uv_closure',)


# ---------------------------------------------------------------------------
# Small section/path helpers.  Sections belong to the caller and are never
# mutated; every returned container is freshly allocated so concurrent calls
# cannot observe shared state.


def _section_name(section: _Section) -> str:
    return str(getattr(section, 'name', '') or '')


def _lines(section: _Section) -> Iterable[str]:
    for raw in getattr(section, 'lines', ()) or ():
        yield str(raw)


def _strip_inline_comment(value: str) -> str:
    return value.split(';', 1)[0].strip()


class _SectionKvCache:
    """Per-call parsed KV cache for read-only ``_Section`` objects (never mutates callers)."""

    __slots__ = ('_pairs', '_exact', '_folded')

    def __init__(self) -> None:
        self._pairs: dict[int, tuple[tuple[str, str], ...]] = {}
        self._exact: dict[int, dict[str, str]] = {}
        self._folded: dict[int, dict[str, str]] = {}

    def _populate(self, section: _Section) -> tuple[tuple[str, str], ...]:
        sid = id(section)
        cached = self._pairs.get(sid)
        if cached is not None:
            return cached
        pairs_list: list[tuple[str, str]] = []
        exact: dict[str, str] = {}
        folded: dict[str, str] = {}
        for raw in getattr(section, 'lines', ()) or ():
            stripped = str(raw).strip()
            if not stripped or stripped[0] in ';#':
                continue
            if '=' not in stripped:
                continue
            key, value = stripped.split('=', 1)
            key = key.strip()
            if key:
                val = _strip_inline_comment(value)
                pairs_list.append((key, val))
                if key not in exact:
                    exact[key] = val
                fk = key.casefold()
                if fk not in folded:
                    folded[fk] = val
        pairs = tuple(pairs_list)
        self._pairs[sid] = pairs
        self._exact[sid] = exact
        self._folded[sid] = folded
        return pairs

    def iter_kv(self, section: _Section) -> tuple[tuple[str, str], ...]:
        return self._populate(section)

    def kv(self, section: _Section, key: str) -> str:
        sid = id(section)
        if sid not in self._exact:
            self._populate(section)
        exact = self._exact[sid]
        if key in exact:
            return exact[key]
        return self._folded[sid].get(key.casefold(), '')


def _iter_kv(section: _Section, kv_cache: _SectionKvCache | None = None) -> Iterable[tuple[str, str]]:
    if kv_cache is not None:
        return kv_cache.iter_kv(section)
    out: list[tuple[str, str]] = []
    for raw in _lines(section):
        stripped = raw.strip()
        if not stripped or stripped[0] in ';#':
            continue
        if '=' not in stripped:
            continue
        key, value = stripped.split('=', 1)
        key = key.strip()
        if key:
            out.append((key, _strip_inline_comment(value)))
    return out


def _kv(section: _Section, key: str, kv_cache: _SectionKvCache | None = None) -> str:
    """First matching key, exact case first, then a case-insensitive fallback."""
    if kv_cache is not None:
        return kv_cache.kv(section, key)
    folded = key.casefold()
    case_match = ''
    for raw_key, value in _iter_kv(section):
        if raw_key == key:
            return value
        if not case_match and raw_key.casefold() == folded:
            case_match = value
    return case_match


@lru_cache(maxsize=4096)
def _norm_rel(value: str) -> str:
    text = str(value or '').strip().replace('\\', '/')
    if not text:
        return ''
    text = posixpath.normpath(text)
    return '' if text == '.' else text


@lru_cache(maxsize=4096)
def _fold_rel(value: str) -> str:
    return _norm_rel(value).casefold()


def _unsafe_rel(rel: str) -> bool:
    if not rel or rel.startswith('/') or '\x00' in rel:
        return True
    if re.match(r'^[A-Za-z]:', rel):
        return True
    return any(part in ('..', '') for part in rel.split('/'))


def _safe_package_file(root: Path, rel: str) -> Path | None:
    """Return a regular non-link package file, never following a link.

    Analysis is read-only, but a linked texture path still makes later writes
    unsafe.  Treating it as missing is the conservative outcome.
    """
    if _unsafe_rel(rel):
        return None
    path = root
    try:
        for part in rel.split('/'):
            path = path / part
            info = path.lstat()
            if stat.S_ISLNK(info.st_mode):
                return None
    except OSError:
        return None
    try:
        if stat.S_ISREG(path.lstat().st_mode):
            return path
    except OSError:
        return None
    return None


def _file_size(path: Path | None) -> int:
    if path is None:
        return 0
    try:
        info = path.lstat()
        return int(info.st_size) if stat.S_ISREG(info.st_mode) else 0
    except OSError:
        return 0


def _number(raw: str) -> int | float | None:
    text = str(raw or '').strip()
    if not text:
        return None
    low = text.casefold()
    if low == 'true':
        return 1
    if low == 'false':
        return 0
    try:
        return int(text, 10)
    except ValueError:
        pass
    try:
        value = float(text)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def _sha(text: str) -> str:
    return hashlib.sha1(text.encode('utf-8')).hexdigest()[:16]


def _squash(text: str) -> str:
    return re.sub(r'\s+', ' ', str(text or '').strip())


# ---------------------------------------------------------------------------
# Visibility expressions.  The exporter's existing resource-dedupe parser is
# the canonical grammar; this module only supplies three-valued evaluation and
# domain observation on top of it.


def _parse_visibility(raw: str) -> _Expr | None:
    text = _strip_inline_comment(str(raw or ''))
    if not text:
        return _Lit(1)
    replacements = {
        'true': '1', 'false': '0', 'and': '&&', 'or': '||', 'not': '!',
    }
    text = re.sub(
        r'(?<![$\\\w])(?:true|false|and|or|not)\b',
        lambda match: replacements[match.group(0).casefold()],
        text,
        flags=re.I,
    )
    try:
        return _parse_visible(text)
    except (_VisParseError, ValueError):
        return None


def _visibility_text(expr: _Expr) -> str:
    return re.sub(
        r'\$[A-Za-z_][A-Za-z0-9_\\]*',
        lambda match: match.group(0).casefold(),
        _format_expr(expr),
    )


def _lookup(mapping: dict[str, Any], name: str) -> Any:
    folded = name.casefold()
    if folded in mapping:
        return mapping[folded]
    if '\\' in folded:
        leaf = '$' + folded.rsplit('\\', 1)[-1]
        if leaf in mapping:
            return mapping[leaf]
    else:
        suffix = '\\' + folded[1:]
        for key, value in mapping.items():
            if key.endswith(suffix):
                return value
    return None


def _eval(
    expr: _Expr,
    env: dict[str, Any],
    *,
    var_names: tuple[str, ...] | None = None,
) -> bool | None:
    """Evaluate with True/False/None (unknown) semantics."""
    names = var_names if var_names is not None else tuple(_expr_vars(expr))
    filled: dict[str, Any] = env
    for name in names:
        if name in filled:
            continue
        value = _lookup(env, name)
        if value is None:
            return None
        if filled is env:
            filled = dict(env)
        filled[name] = value
    try:
        value = _eval_expr(expr, filled)
    except (KeyError, TypeError, ZeroDivisionError):
        return None
    return bool(value)


def _expr_vars(expr: _Expr) -> set[str]:
    if isinstance(expr, _Var):
        return {expr.name}
    if isinstance(expr, _Unary):
        return _expr_vars(expr.operand)
    if isinstance(expr, _Binary):
        return _expr_vars(expr.left) | _expr_vars(expr.right)
    return set()


def _observed_values(expr: _Expr) -> tuple[set[str], dict[str, set[Any]], set[str]]:
    """Return variables, equality constants, and variables with unknown domains."""
    variables: set[str] = set()
    equalities: dict[str, set[Any]] = defaultdict(set)
    unsafe: set[str] = set()

    def walk(node: _Expr, *, in_compare: bool = False) -> None:
        if isinstance(node, _Var):
            var = node.name.casefold()
            variables.add(var)
            if not in_compare:
                unsafe.add(var)
        elif isinstance(node, _Unary):
            walk(node.operand, in_compare=in_compare)
        elif isinstance(node, _Binary):
            if node.op in ('==', '!=', '<', '>', '<=', '>='):
                left_var = node.left.name.casefold() if isinstance(node.left, _Var) else ''
                right_var = node.right.name.casefold() if isinstance(node.right, _Var) else ''
                if left_var and right_var:
                    # Two variables cannot be enumerated without a declared
                    # relation; both domains are unknown here.
                    variables.update((left_var, right_var))
                    unsafe.update((left_var, right_var))
                elif left_var or right_var:
                    var = left_var or right_var
                    other = node.right if left_var else node.left
                    variables.add(var)
                    const = other.value if isinstance(other, _Lit) else None
                    if (node.op == '==' and const is not None
                            and isinstance(const, (int, float)) and not isinstance(const, bool)):
                        equalities[var].add(const)
                    else:
                        unsafe.add(var)
                    if const is None:
                        walk(other)
                else:
                    # Composite operands (arithmetic, unary minus, calls) make
                    # the reachable set unprovable without a symbolic domain.
                    walk(node.left)
                    walk(node.right)
            else:
                walk(node.left)
                walk(node.right)

    walk(expr)
    return variables, equalities, unsafe


# ---------------------------------------------------------------------------
# INI model


@dataclass
class _Texture:
    rel: str
    folded: str
    sections: list[str]
    path: Path | None
    info: dict[str, Any] | None
    size: int
    unsafe: bool
    missing: bool
    invalid: bool
    sampler_signatures: list[tuple[tuple[str, str], ...]]
    linear_values: list[str]
    native_scaffold: bool


@dataclass
class _Material:
    name: str
    section: _Section
    path_rel: str
    textures: list[_Texture]
    slots: dict[str, _Texture]
    unknown_refs: list[str]
    transforms: bool


@dataclass
class _Mesh:
    rel: str
    exists: bool


@dataclass
class _Part:
    name: str
    mesh_rel: str
    material: str
    expr: _Expr | None
    key: str
    texture_rels: set[str]
    target_context: tuple[str, ...]
    mesh_exists: bool
    default_state: bool | None = None
    current_state: bool | None = None


@dataclass
class _Variables:
    defaults: dict[str, Any]
    domains: dict[str, tuple[Any, ...]]
    continuous: set[str]
    state: dict[str, Any]
    state_bad: bool


# ---------------------------------------------------------------------------
# Format-3 graph


def _sampler_signature(section: _Section, kv_cache: _SectionKvCache | None = None) -> tuple[tuple[str, str], ...]:
    fields: list[tuple[str, str]] = []
    for key, value in _iter_kv(section, kv_cache):
        low = key.casefold()
        # ``linear`` is tracked separately: two aliases of one file with
        # different colour spaces need a distinct reason from sampler contexts.
        if low in ('filter', 'aniso', 'wrap', 'mip_bias'):
            fields.append((low, value.casefold()))
    return tuple(sorted(fields))


def _sampler_reason(section: _Section, kv_cache: _SectionKvCache | None = None) -> str | None:
    for key, value in _iter_kv(section, kv_cache):
        low = key.casefold()
        text = value.strip().casefold()
        if low == 'linear':
            if text not in ('', '0', '1', 'true', 'false'):
                return 'custom_sampler'
        elif low == 'filter':
            if text not in ('', '0', '1'):
                return 'custom_sampler'
        elif low == 'aniso':
            if text not in ('', '0', '1'):
                return 'custom_sampler'
        elif low == 'wrap':
            if text not in ('', '0', '1', '2'):
                return 'custom_sampler'
        elif low == 'mip_bias':
            if text not in ('', '0', '0.0', '-0', '-0.0'):
                return 'custom_sampler'
    return None


def _linear_value(section: _Section, kv_cache: _SectionKvCache | None = None) -> str:
    return _kv(section, 'linear', kv_cache).strip().casefold()


def _read_state(root: Path) -> tuple[dict[str, Any], bool]:
    path = root / 'state.ini'
    if not path.is_file() or path.is_symlink():
        return {}, False
    try:
        text = path.read_text(encoding='utf-8-sig', errors='replace')
    except OSError:
        return {}, True
    values: dict[str, Any] = {}
    section = ''
    bad = False
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith((';', '#')):
            continue
        if line.startswith('['):
            section = line.casefold()
            continue
        if section not in ('', '[values]'):
            continue
        key, sep, value = line.partition('=')
        if not sep:
            continue
        key = key.strip()
        if not key.startswith('$'):
            continue
        number = _number(value)
        if number is None:
            bad = True
            continue
        values[key.casefold()] = number
    return values, bad


def _read_variables(root: Path, sections: list[_Section], kv_cache: _SectionKvCache | None = None) -> _Variables:
    defaults: dict[str, Any] = {}
    domains: dict[str, tuple[Any, ...]] = {}
    continuous: set[str] = set()

    # Constants are the outer default layer.  Parameter/Key declarations then
    # add domains without overwriting an explicit [Constants] value.
    for section in sections:
        if _section_name(section).casefold() != 'constants':
            continue
        for key, value in _iter_kv(section, kv_cache):
            words = key.split()
            var = next((word for word in words if word.startswith('$')), '')
            if not var:
                continue
            number = _number(value)
            if number is not None:
                defaults[var.casefold()] = number

    for section in sections:
        name = _section_name(section)
        low = name.casefold()
        if low.startswith('parameter') or low.startswith('spring'):
            var = _kv(section, 'variable', kv_cache).strip()
            if not var.startswith('$'):
                continue
            key = var.casefold()
            kind = _kv(section, 'type', kv_cache).strip().casefold()
            raw_default = _kv(section, 'default', kv_cache)
            number = _number(raw_default)
            if number is not None and key not in defaults:
                defaults[key] = number
            if low.startswith('spring') or kind in ('float', 'continuous'):
                continuous.add(key)
                continue
            if kind in ('bool', 'boolean'):
                domains[key] = (0, 1)
                defaults.setdefault(key, 0)
            elif kind in ('int', 'integer'):
                low_raw = _kv(section, 'min', kv_cache)
                high_raw = _kv(section, 'max', kv_cache)
                low_v, high_v = _number(low_raw), _number(high_raw)
                if (isinstance(low_v, (int, float)) and isinstance(high_v, (int, float))
                        and 0 <= high_v - low_v <= 256):
                    values = tuple(range(int(low_v), int(high_v) + 1))
                    domains[key] = values
                    defaults.setdefault(key, values[0])
                else:
                    continuous.add(key)
        elif low.startswith('key'):
            for key, value in _iter_kv(section, kv_cache):
                if not _VAR_RE.fullmatch(key):
                    continue
                pieces = [piece.strip() for piece in value.split(',') if piece.strip()]
                values = tuple(
                    item for item in (_number(piece) for piece in pieces) if item is not None
                )
                if len(values) >= 2:
                    domains[key.casefold()] = tuple(dict.fromkeys(values))
                    defaults.setdefault(key.casefold(), values[0])

    # The runtime snaps a persisted value outside a declared cycle domain to
    # the first state; mirror that for default-state visibility.
    for var, domain in domains.items():
        default = defaults.get(var)
        if default is not None and domain and default not in domain:
            defaults[var] = domain[0]

    state, state_bad = _read_state(root)
    return _Variables(defaults, domains, continuous, state, state_bad)


def _material_alpha_family(
    root: Path,
    material: _Section,
    material_name: str,
    target_context: tuple[str, ...],
    kv_cache: _SectionKvCache | None = None,
    props_cache: dict[tuple[str, str], tuple[str, dict[str, Any]]] | None = None,
) -> str:
    path_rel = _norm_rel(_kv(material, 'path', kv_cache))
    pkey = (material_name, path_rel)
    if props_cache is not None and pkey in props_cache:
        text, props = props_cache[pkey]
    else:
        text = ''
        path = _safe_package_file(root, path_rel) if path_rel else None
        if path is not None:
            try:
                text = read_material_resource(path).effmat_text
            except (EffresError, OSError, ValueError):
                text = ''
        props = {}
        if text:
            try:
                props = extract_material_props({material_name: text}).get(material_name, {})
            except (ValueError, TypeError, KeyError):
                props = {}
        if props_cache is not None:
            props_cache[pkey] = (text, props)

    floats: dict[str, float] = {}
    keywords: list[str] = []
    for key, value in _iter_kv(material, kv_cache):
        low = key.casefold()
        if low.startswith('float.'):
            number = _number(value)
            if number is not None:
                floats[key[6:]] = float(number)
        elif low.startswith('keyword.'):
            name = key[8:]
            if value.strip().casefold() not in ('', '0', 'false', 'off', 'no') and name:
                keywords.append(name)

    keyword_text = ' '.join(
        [str(item) for item in (props.get('keywords') or [])] + keywords
    ).upper()
    context = ' '.join((material_name, path_rel, *target_context))
    effect = bool(_EFFECT_RE.search(context))

    alpha_clip = bool(props.get('alphaClip'))
    alpha_clip = alpha_clip or 'ALPHATEST' in keyword_text
    alpha_clip = alpha_clip or floats.get('_EnableAlphaTest', 0.0) > 0.5
    alpha_clip = alpha_clip or floats.get('_AlphaClip', 0.0) > 0.5

    transparent = bool(props.get('transparent'))
    surface_explicit = '_Surface' in floats or '_SurfaceType' in floats
    surface_transparent = (
        floats.get('_Surface', 0.0) > 0.5 or floats.get('_SurfaceType', 0.0) > 0.5
    )
    dst_blend = floats.get('_DstBlend')
    blend_mode = floats.get('_BlendMode')
    src_blend = floats.get('_SrcBlend')
    transparent = transparent or surface_transparent
    if 'ALPHABLEND' in keyword_text or 'TRANSPARENT' in keyword_text:
        transparent = True
    if blend_mode is not None and blend_mode >= 3.5:
        if (dst_blend is not None and dst_blend > 0.5) or not surface_explicit:
            transparent = True
    if src_blend == 5 and dst_blend == 10:
        transparent = True

    if not text and not floats and not keywords:
        if effect:
            return 'effect'
        return 'opaque' if not path_rel else 'unknown'
    if effect and not alpha_clip and not transparent:
        return 'effect'
    if alpha_clip and transparent:
        return 'cutout_transparent'
    if transparent:
        return 'transparent'
    if alpha_clip:
        return 'cutout'
    return 'opaque'


def _combine_families(families: list[str]) -> str:
    if not families:
        return 'unknown'
    unique = set(families)
    if 'unknown' in unique:
        return 'unknown'
    if 'effect' in unique and len(unique) == 1:
        return 'effect'
    has_cutout = 'cutout' in unique or 'cutout_transparent' in unique
    has_transparent = 'transparent' in unique or 'cutout_transparent' in unique
    if has_cutout and has_transparent:
        return 'cutout_transparent'
    if has_transparent:
        return 'transparent'
    if has_cutout:
        return 'cutout'
    if 'effect' in unique:
        return 'effect'
    if unique == {'opaque'}:
        return 'opaque'
    return 'mixed'


_STATIC_VISIBILITY_TARGETS = ('part.visible',)


def _static_visibility_bindings(
    sections: list[_Section],
    part_names: set[str],
    kv_cache: _SectionKvCache | None = None,
) -> tuple[dict[str, list[str]], set[int]]:
    """Read ``[Binding*] target=part.visible part=PartX value=<expr>``.

    These are static conjunctions, not runtime mutation rules.  A binding with
    an unrecognized target or part is left for the conservative dynamic pass.
    """
    bindings: dict[str, list[str]] = defaultdict(list)
    recognized: set[int] = set()
    folded_parts = {name.casefold(): name for name in part_names}
    for section in sections:
        kind = section.name.casefold()
        target = _kv(section, 'target', kv_cache).strip()
        if kind.startswith('binding') and target.casefold() in _STATIC_VISIBILITY_TARGETS:
            part = folded_parts.get(_kv(section, 'part', kv_cache).casefold())
            value = _kv(section, 'value', kv_cache)
        elif kind.startswith('rule'):
            # A single unconditional target.visible assignment is an additional
            # author visibility gate. Events, guards and multi-write rules stay unknown.
            fields = list(_iter_kv(section, kv_cache))
            if len(fields) != 2 or {k for k, _ in fields} != {'target', 'do'}:
                continue
            match = re.fullmatch(r'target\.visible\s*=\s*(.+)', _kv(section, 'do', kv_cache))
            if not match:
                continue
            part = folded_parts.get(target.casefold())
            value = match[1]
        else:
            continue
        if not part or not value:
            continue
        bindings[part].append(value)
        recognized.add(id(section))
    return dict(bindings), recognized


def _and_expr(left: _Expr, right: _Expr) -> _Expr:
    if isinstance(left, _Lit):
        return right if bool(left.value) else _Lit(0)
    if isinstance(right, _Lit):
        return left if bool(right.value) else _Lit(0)
    return _Binary('&&', left, right)


def _dynamic_visibility_parts(
    sections: list[_Section],
    part_names: set[str],
    *,
    exclude: set[int] | None = None,
    kv_cache: _SectionKvCache | None = None,
) -> set[str]:
    dynamic: set[str] = set()
    folded_parts = {name.casefold(): name for name in part_names}
    skip = exclude or set()
    for section in sections:
        if id(section) in skip:
            continue
        name = _section_name(section)
        low = name.casefold()
        if not (low.startswith('rule') or low.startswith('binding')):
            continue
        text = '\n'.join(
            line for line in _lines(section)
            if not line.lstrip().startswith((';', '#'))
        )
        if 'visible' not in text.casefold():
            continue
        refs: set[str] = set()
        for key, value in _iter_kv(section, kv_cache):
            key_low = key.casefold()
            if key_low in ('target', 'part', 'material'):
                refs.add(value.strip())
            for token in _PATH_TOKEN_RE.findall(value):
                if token.casefold() in folded_parts:
                    refs.add(token)
        matched = {folded_parts[ref.casefold()] for ref in refs if ref.casefold() in folded_parts}
        if matched:
            dynamic.update(matched)
        elif any(ref.casefold().startswith('part') for ref in refs):
            dynamic.update(part_names)
        elif any('event.part' in ref.casefold() or 'part.visibility' in ref.casefold() for ref in refs):
            dynamic.update(part_names)
        else:
            # A rule changing ``part.visible`` without a statically resolvable
            # target can affect any Part.
            if any('part' in ref.casefold() or 'visible' in ref.casefold() for ref in refs):
                dynamic.update(part_names)
    return dynamic


def analyze_graph(
    root: Path,
    sections: list[_Section],
    *,
    detailed: bool = False,
    exact_rows: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Analyze one Format-3 package graph without mutating any input or file.

    Args:
        root: Package directory.
        sections: ``vanilla_base._read_ini`` sections, already whitespace
            normalized by the caller.
        detailed: Decode DDS pixels to prove uniform textures.  Without it,
            ``constant`` is empty.  Pixel decoding is read-only and thread-safe.
        exact_rows: Optional rows already produced by
            ``package_exact_textures``.  A row's ``path`` and ``constant`` are
            reused instead of decoding that DDS again.

    Returns:
        The mapping documented in the module docstring.  Every value is newly
        allocated for this call.
    """
    root = Path(root)
    kv_cache = _SectionKvCache()
    _skv = kv_cache.kv
    _siter = kv_cache.iter_kv
    sec_by_folded = {_section_name(section).casefold(): section for section in sections}
    exact_by_path: dict[str, dict[str, Any]] = {}
    for row in exact_rows or ():
        if not isinstance(row, dict):
            continue
        folded = _fold_rel(str(row.get('path') or ''))
        if folded:
            exact_by_path[folded] = row
    mod = sec_by_folded.get('mod')
    format_ok = mod is not None and _skv(mod, 'format').strip() == '3'

    # ---- Texture declarations ------------------------------------------------
    id_to_texture: dict[str, _Texture] = {}
    id_to_texture_cf: dict[str, _Texture] = {}
    folded_to_texture: dict[str, _Texture] = {}
    texture_sections: set[int] = set()

    for section in sections:
        name = _section_name(section)
        if not name.casefold().startswith('texture'):
            continue
        texture_sections.add(id(section))
        rel = _norm_rel(_skv(section, 'dds'))
        if not rel:
            continue
        folded = rel.casefold()
        original = folded_to_texture.get(folded)
        if original is None:
            path = _safe_package_file(root, rel)
            unsafe = False
            # Distinguish a link or traversal from a plain missing file.
            if path is None:
                unsafe = _unsafe_rel(rel) or any(
                    part.is_symlink()
                    for part in [root.joinpath(*rel.split('/')[:index + 1])
                                 for index in range(len(rel.split('/')))]
                )
            info = read_dds_info(path) if path is not None else None
            texture = _Texture(
                rel=rel,
                folded=folded,
                sections=[],
                path=path,
                info=info,
                size=_file_size(path),
                unsafe=unsafe,
                missing=path is None and not unsafe,
                invalid=path is not None and info is None,
                sampler_signatures=[],
                linear_values=[],
                native_scaffold=bool(_skv(section, 'path')),
            )
            original = texture
            folded_to_texture[folded] = texture
        original.sections.append(name)
        original.sampler_signatures.append(_sampler_signature(section, kv_cache))
        linear = _linear_value(section, kv_cache)
        if linear:
            original.linear_values.append(linear)
        original.native_scaffold = original.native_scaffold or bool(_skv(section, 'path'))
        id_to_texture[name] = original
        id_to_texture_cf.setdefault(name.casefold(), original)

    # ---- Materials -----------------------------------------------------------
    materials: dict[str, _Material] = {}
    for section in sections:
        name = _section_name(section)
        if not name.casefold().startswith('material'):
            continue
        textures: list[_Texture] = []
        slots: dict[str, _Texture] = {}
        unknown_refs: list[str] = []
        transforms = False
        for key, value in _siter(section):
            low = key.casefold()
            if low.startswith(('texture_scale.', 'texture_offset.')):
                transforms = True
                continue
            if not low.startswith('texture.'):
                continue
            slot = key
            ref = value.strip()
            texture = id_to_texture.get(ref) or id_to_texture_cf.get(ref.casefold())
            if texture is None:
                candidate = _fold_rel(ref)
                texture = folded_to_texture.get(candidate)
            if texture is None:
                unknown_refs.append(ref)
                continue
            if texture not in textures:
                textures.append(texture)
            slots[slot] = texture
        path_rel = _norm_rel(_skv(section, 'path'))
        materials[name] = _Material(
            name=name,
            section=section,
            path_rel=path_rel,
            textures=textures,
            slots=slots,
            unknown_refs=unknown_refs,
            transforms=transforms,
        )

    # ---- Meshes and Parts ----------------------------------------------------
    mesh_by_id: dict[str, _Mesh] = {}
    mesh_by_id_cf: dict[str, _Mesh] = {}
    mesh_by_rel: dict[str, _Mesh] = {}
    for section in sections:
        name = _section_name(section)
        if not name.casefold().startswith('mesh'):
            continue
        rel = _norm_rel(_skv(section, 'path'))
        if not rel:
            continue
        mesh = mesh_by_rel.get(rel)
        if mesh is None:
            mesh = _Mesh(rel=rel, exists=_safe_package_file(root, rel) is not None)
            mesh_by_rel[rel] = mesh
        mesh_by_id[name] = mesh
        mesh_by_id_cf.setdefault(name.casefold(), mesh)

    replace_targets: dict[str, list[str]] = defaultdict(list)
    for section in sections:
        if not _section_name(section).casefold().startswith('replace'):
            continue
        if _skv(section, 'handling').strip().casefold() == 'skip':
            continue
        target = ' '.join((_skv(section, 'target.asset'), _skv(section, 'target.path'))).strip()
        if not target:
            continue
        for part_name in _skv(section, 'parts').split(','):
            part_name = part_name.strip()
            if part_name:
                replace_targets[part_name].append(target)

    part_sections = [s for s in sections if _section_name(s).casefold().startswith('part')]
    part_names = {_section_name(section) for section in part_sections}
    static_bindings, static_binding_ids = _static_visibility_bindings(sections, part_names, kv_cache)
    dynamic_parts = _dynamic_visibility_parts(
        sections, part_names, exclude=static_binding_ids, kv_cache=kv_cache
    )

    parts: list[_Part] = []
    for section in part_sections:
        name = _section_name(section)
        mesh_id = _skv(section, 'mesh').strip()
        mesh = mesh_by_id.get(mesh_id) or mesh_by_id_cf.get(mesh_id.casefold())
        mesh_rel = mesh.rel if mesh is not None else _norm_rel(mesh_id)
        mesh_exists = mesh.exists if mesh is not None else (
            bool(mesh_rel) and _safe_package_file(root, mesh_rel) is not None
        )
        material = _skv(section, 'material').strip()
        visible_raw = _skv(section, 'visible').strip()
        if name in dynamic_parts:
            expr = None
            key = 'unknown:' + _sha('rule:' + name + ':' + _squash(visible_raw))
        else:
            expr = _parse_visibility(visible_raw)
            binding_values = static_bindings.get(name, ())
            binding_failed = False
            for raw_binding in binding_values:
                bound = _parse_visibility(raw_binding)
                if expr is None or bound is None:
                    binding_failed = True
                    break
                expr = _and_expr(expr, bound)
            if binding_failed:
                expr = None
                key = 'unknown:' + _sha('binding:' + name + ':' + '|'.join(binding_values))
            elif expr is None:
                key = 'unknown:' + _sha(_squash(visible_raw) or name)
            elif isinstance(expr, _Lit):
                key = 'always' if bool(expr.value) else 'never'
            else:
                key = 'cond:' + _visibility_text(expr)
        target_context = tuple(replace_targets.get(name, ()))
        parts.append(_Part(
            name=name,
            mesh_rel=mesh_rel,
            material=material,
            expr=expr,
            key=key,
            texture_rels=set(),
            target_context=target_context,
            mesh_exists=mesh_exists,
        ))

    # Resolve Part -> material -> textures.
    material_cf = {name.casefold(): material for name, material in materials.items()}
    for part in parts:
        material = materials.get(part.material) or material_cf.get(part.material.casefold())
        if material is not None:
            part.texture_rels.update(texture.folded for texture in material.textures)
    material_by_part: dict[str, _Material] = {}
    for part in parts:
        material = materials.get(part.material) or material_cf.get(part.material.casefold())
        if material is not None:
            material_by_part[part.name] = material

    # ---- Variable model and default/current visibility -----------------------
    variables = _read_variables(root, sections, kv_cache)
    default_env: dict[str, Any] = dict(variables.defaults)
    current_env: dict[str, Any] = dict(default_env)
    current_env.update(variables.state)

    for part in parts:
        part.default_state = (
            None if part.expr is None else _eval(part.expr, default_env)
        )
        part.current_state = (
            None if part.expr is None else _eval(part.expr, current_env)
        )

    # ---- Visibility grouping / family / active meshes ------------------------
    mesh_parts: dict[str, list[_Part]] = defaultdict(list)
    for part in parts:
        if part.mesh_rel:
            mesh_parts[part.mesh_rel].append(part)

    visibility: dict[str, str] = {}
    family: dict[str, str] = {}
    active_meshes: set[str] = set()
    family_cache: dict[tuple[str, tuple[str, ...]], str] = {}
    props_cache: dict[tuple[str, str], tuple[str, dict[str, Any]]] = {}
    for mesh_rel, mesh_parts_list in mesh_parts.items():
        keys = [part.key for part in mesh_parts_list]
        if 'always' in keys:
            visibility[mesh_rel] = 'always'
        elif len(set(keys)) == 1:
            visibility[mesh_rel] = keys[0]
        elif all(key == 'never' for key in keys):
            visibility[mesh_rel] = 'never'
        else:
            visibility[mesh_rel] = 'any:' + _sha('|'.join(sorted(set(keys))))

        material_families: list[str] = []
        for part in mesh_parts_list:
            material = material_by_part.get(part.name)
            if material is None:
                material_families.append('unknown')
                continue
            cache_key = (material.name, part.target_context)
            if cache_key not in family_cache:
                family_cache[cache_key] = _material_alpha_family(
                    root, material.section, material.name, part.target_context, kv_cache, props_cache
                )
            material_families.append(family_cache[cache_key])
        family[mesh_rel] = _combine_families(material_families)

        if any(part.default_state is not False for part in mesh_parts_list):
            active_meshes.add(mesh_rel)

    # ---- Consumer maps -------------------------------------------------------
    slots_by_texture: dict[str, set[str]] = defaultdict(set)
    parts_by_mesh: dict[str, list[_Part]] = defaultdict(list)
    for part in parts:
        if part.mesh_rel:
            parts_by_mesh[part.mesh_rel].append(part)
    for section in sections:
        name = _section_name(section)
        if not name.casefold().startswith('material'):
            continue
        material = materials.get(name)
        if material is None:
            continue
        for slot, texture in material.slots.items():
            slots_by_texture[texture.folded].add(slot)

    # ---- Reason assignment ---------------------------------------------------
    reasons: dict[str, set[str]] = defaultdict(set)
    atlas_reasons: dict[str, set[str]] = defaultdict(set)

    def add(folded: str, code: str, *, atlas_only: bool = False) -> None:
        if atlas_only:
            atlas_reasons[folded].add(code)
        else:
            reasons[folded].add(code)
            atlas_reasons[folded].add(code)

    # Global custom runtime features.  This mirrors the exact-texture pass:
    # scripts, logic packs, resource controls and effect attachments may sample
    # a texture by equations we cannot see.
    runtime_custom = False
    if mod is not None:
        runtime_custom = bool(
            _skv(mod, 'gui_script') or _skv(mod, 'lua_script')
            or _skv(mod, 'requires') or _skv(mod, 'type')
            or _skv(mod, 'controls').strip().casefold() == 'resource'
        )
    if not runtime_custom:
        for section in sections:
            name = _section_name(section)
            low = name.casefold()
            if low.startswith(('resourcecontrols', 'resourceeffect', 'attacheffect', 'replaceeffect')):
                runtime_custom = True
                break
            if _skv(section, 'type').strip().casefold() in ('effect-attachment', 'effect-author'):
                runtime_custom = True
                break

    # Consumers outside Material/Texture sections are unknown.
    unknown_consumers: set[str] = set()
    for section in sections:
        section_name = _section_name(section)
        low = section_name.casefold()
        if id(section) in texture_sections:
            continue
        is_material = low.startswith('material')
        for key, value in _siter(section):
            key_low = key.casefold()
            if is_material and key_low.startswith('texture.'):
                continue
            candidates = [value, *_PATH_TOKEN_RE.findall(value)]
            for candidate in candidates:
                texture = id_to_texture.get(candidate) or id_to_texture_cf.get(candidate.casefold())
                if texture is None:
                    texture = folded_to_texture.get(_fold_rel(candidate))
                if texture is not None:
                    unknown_consumers.add(texture.folded)

    sampler_reason_by_name = {
        _section_name(section): _sampler_reason(section, kv_cache)
        for section in sections
        if _section_name(section) in id_to_texture
    }

    for folded, texture in folded_to_texture.items():
        if texture.unsafe:
            add(folded, 'unsafe_texture_path')
        elif texture.missing:
            add(folded, 'missing_texture')
        elif texture.invalid:
            add(folded, 'invalid_dds')
        if texture.native_scaffold:
            add(folded, 'native_texture_path')
        if not format_ok:
            add(folded, 'format_not_3')
        if runtime_custom:
            add(folded, 'runtime_custom_consumer')
        if folded in unknown_consumers or folded not in slots_by_texture:
            add(folded, 'unknown_consumer')
        if folded in slots_by_texture:
            for slot in slots_by_texture[folded]:
                low_slot = slot.casefold()
                if _LUT_SLOT_RE.search(slot):
                    add(folded, 'lut_slot')
                elif low_slot not in _DIRECT_SLOTS:
                    add(folded, 'custom_slot')
            if len(slots_by_texture[folded]) > 1:
                add(folded, 'mixed_slot_contexts')
        if len(texture.sampler_signatures) > 1 and len(set(texture.sampler_signatures)) > 1:
            add(folded, 'mixed_sampler_contexts')
        if len(set(texture.linear_values)) > 1:
            add(folded, 'mixed_linear_contexts')
        info = texture.info
        if info is not None:
            width = int(info.get('width') or 0)
            height = int(info.get('height') or 0)
            if width and height and max(width, height) < _SMALL_MAX_DIM:
                add(folded, 'small_texture')
        # A bad sampler on any alias blocks the shared file.
        for name in texture.sections:
            sampler = sampler_reason_by_name.get(name)
            if sampler:
                add(folded, sampler)

    # Material-level guards.
    for material in materials.values():
        if material.transforms:
            for texture in material.textures:
                add(texture.folded, 'texture_transform')
        if material.unknown_refs:
            for texture in material.textures:
                add(texture.folded, 'unknown_texture_reference')
                add(texture.folded, 'incomplete_uv_closure', atlas_only=True)
        # Missing siblings or a missing mesh break the all-or-nothing UV closure.
        missing_sibling = any(
            texture.missing or texture.invalid or texture.unsafe
            for texture in material.textures
        )
        if missing_sibling:
            for texture in material.textures:
                add(texture.folded, 'incomplete_uv_closure', atlas_only=True)

    for mesh_rel, mesh_parts_list in parts_by_mesh.items():
        textures = {
            folded
            for part in mesh_parts_list
            for folded in part.texture_rels
        }
        if not mesh_parts_list or not textures:
            continue
        mesh = mesh_by_rel.get(mesh_rel)
        mesh_known = mesh.exists if mesh is not None else any(part.mesh_exists for part in mesh_parts_list)
        if not mesh_known:
            for folded in textures:
                add(folded, 'incomplete_uv_closure', atlas_only=True)
        if any(material_by_part.get(part.name) is None for part in mesh_parts_list):
            for folded in textures:
                add(folded, 'incomplete_uv_closure', atlas_only=True)

    # ---- Budget --------------------------------------------------------------
    declared_bytes = sum(texture.size for texture in folded_to_texture.values())
    unknown_refs_present = any(material.unknown_refs for material in materials.values())
    budget_conservative = bool(
        variables.state_bad
        or unknown_refs_present
        or any(
            texture.missing or texture.invalid or texture.unsafe
            for texture in folded_to_texture.values()
        )
    )
    if runtime_custom or unknown_consumers:
        budget_conservative = True

    all_declared = {
        texture.folded
        for texture in folded_to_texture.values()
        if texture.path is not None and not texture.unsafe
    }
    size_by_folded = {
        texture.folded: texture.size for texture in folded_to_texture.values()
    }

    def _part_bytes(part: _Part, state: bool | None) -> set[str]:
        if state is False:
            return set()
        if state is None:
            budget_conservative_local[0] = True
        return set(part.texture_rels)

    budget_conservative_local = [False]

    # Missing material references make reachability unknowable; keep the
    # declared bytes of every texture on that mesh.
    unknown_material_meshes: set[str] = set()
    for part in parts:
        if part.material and material_by_part.get(part.name) is None:
            unknown_material_meshes.add(part.mesh_rel)
    for mesh_rel in unknown_material_meshes:
        for part in parts_by_mesh.get(mesh_rel, ()):
            if part.material and material_by_part.get(part.name) is None:
                part.texture_rels.update(
                    folded
                    for other in parts_by_mesh.get(mesh_rel, ())
                    for folded in other.texture_rels
                )
    if unknown_material_meshes:
        budget_conservative = True

    unknown_consumer_textures = set(unknown_consumers)
    if runtime_custom or unknown_refs_present:
        unknown_consumer_textures = set(all_declared)

    default_set: set[str] = set()
    current_set: set[str] = set()
    for part in parts:
        default_set.update(_part_bytes(part, part.default_state))
        current_set.update(_part_bytes(part, part.current_state))
    default_set.update(unknown_consumer_textures)
    current_set.update(unknown_consumer_textures)
    budget_conservative = budget_conservative or budget_conservative_local[0]

    default_bytes = sum(size_by_folded.get(folded, 0) for folded in default_set)
    current_bytes = sum(size_by_folded.get(folded, 0) for folded in current_set)

    # Worst concurrent set over finite switch domains.  Independent graphs are
    # enumerated per mesh/part group; unknown/continuous variables fall back to
    # every reachable texture, which is an honest upper bound.
    used_vars: set[str] = set()
    observed_equalities: dict[str, set[Any]] = defaultdict(set)
    unsafe_domain_vars: set[str] = set()
    for part in parts:
        if part.expr is not None:
            expr_vars, equalities, unsafe = _observed_values(part.expr)
            used_vars.update(expr_vars)
            for key, values in equalities.items():
                observed_equalities[key].update(values)
            unsafe_domain_vars.update(unsafe)
        elif part.texture_rels:
            budget_conservative = True

    domains: dict[str, tuple[Any, ...]] = {}
    unknown_domains: set[str] = set()
    for var in used_vars:
        state_value = _lookup(variables.state, var)
        extras = set(observed_equalities.get(var, set()))
        if state_value is not None:
            extras.add(state_value)
        domain = variables.domains.get(var)
        if domain is not None:
            merged = list(domain)
            for value in sorted(extras):
                if value not in merged:
                    merged.append(value)
            domains[var] = tuple(merged)
            continue
        if var in variables.continuous or var in unsafe_domain_vars:
            unknown_domains.add(var)
            continue
        default = _lookup(variables.defaults, var)
        if default is None:
            unknown_domains.add(var)
            continue
        domains[var] = tuple(dict.fromkeys([default, *sorted(extras)]))

    if unknown_domains:
        budget_conservative = True

    worst_bytes = max(default_bytes, current_bytes)
    if unknown_domains or runtime_custom:
        worst_set = set(default_set) | set(current_set) | set(all_declared)
        worst_bytes = sum(size_by_folded.get(folded, 0) for folded in worst_set)
        # Any Part with an unparseable condition can be active in some state.
        for part in parts:
            if part.expr is None and part.texture_rels:
                worst_bytes = max(worst_bytes, declared_bytes)
        budget_conservative = True
    else:
        ordered_vars = sorted(domains)
        total_states = math.prod(len(domains[var]) for var in ordered_vars) if ordered_vars else 1
        if total_states > _MAX_STATES:
            worst_set = set(default_set) | set(current_set) | set(all_declared)
            worst_bytes = sum(size_by_folded.get(folded, 0) for folded in worst_set)
            budget_conservative = True
        else:
            ordered_vars = sorted(domains)
            # Pre-fold constant parts and deduplicate variable-dependent expressions.
            base_active: set[str] = set(unknown_consumer_textures)
            dynamic_groups: list[tuple[_Expr, tuple[str, ...], frozenset[str]]] = []
            expr_rels: dict[str, tuple[_Expr, tuple[str, ...], set[str]]] = {}
            for part in parts:
                if not part.texture_rels:
                    continue
                if part.expr is None:
                    base_active.update(part.texture_rels)
                    continue
                evars = tuple(_expr_vars(part.expr))
                if not evars:
                    val = _eval(part.expr, default_env, var_names=())
                    if val is not False:
                        base_active.update(part.texture_rels)
                        if val is None:
                            budget_conservative = True
                    continue
                ekey = _visibility_text(part.expr)
                entry = expr_rels.get(ekey)
                if entry is None:
                    expr_rels[ekey] = (part.expr, evars, set(part.texture_rels))
                else:
                    entry[2].update(part.texture_rels)
            for expr_node, evars, rels in expr_rels.values():
                dynamic_groups.append((expr_node, evars, frozenset(rels)))

            # Resolve namespace/leaf fallback mappings once against the known env keys.
            env = dict(default_env)
            resolved_vars_map: dict[str, str | None] = {}
            for _expr_node, evars, _rels in dynamic_groups:
                for name in evars:
                    if name in resolved_vars_map:
                        continue
                    if name in env or name in ordered_vars:
                        resolved_vars_map[name] = name
                    else:
                        folded = name.casefold()
                        target_key: str | None = None
                        if folded in env:
                            target_key = folded
                        elif '\\' in folded:
                            leaf = '$' + folded.rsplit('\\', 1)[-1]
                            if leaf in env:
                                target_key = leaf
                        else:
                            suffix = '\\' + folded[1:]
                            for key in env:
                                if key.endswith(suffix):
                                    target_key = key
                                    break
                        resolved_vars_map[name] = target_key

            base_bytes = sum(size_by_folded.get(folded, 0) for folded in base_active)
            # Strip base_active from dynamic groups so only delta textures are summed per state.
            delta_groups: list[tuple[_Expr, tuple[str, ...], frozenset[str], bool]] = []
            for expr_node, evars, rels in dynamic_groups:
                rem = rels - base_active
                # Only skip empty rem when expression cannot flip budget_conservative to True.
                needs_eval = bool(rem) or (not budget_conservative)
                if needs_eval:
                    delta_groups.append((expr_node, evars, rem, any(resolved_vars_map.get(v) is None for v in evars)))

            if not delta_groups:
                worst_bytes = max(worst_bytes, base_bytes)
            else:
                combos = itertools.product(*(domains[var] for var in ordered_vars)) if ordered_vars else [()]
                for combo in combos:
                    for var, val in zip(ordered_vars, combo):
                        env[var] = val
                    extra: set[str] = set()
                    for expr_node, evars, rem, has_missing in delta_groups:
                        if has_missing:
                            value = None
                        else:
                            eval_env = env
                            for name in evars:
                                if name not in eval_env:
                                    src_key = resolved_vars_map[name]
                                    if src_key is None:
                                        value = None
                                        break
                                    if eval_env is env:
                                        eval_env = dict(env)
                                    eval_env[name] = env[src_key]
                            else:
                                try:
                                    value = bool(_eval_expr(expr_node, eval_env))
                                except (KeyError, TypeError, ZeroDivisionError):
                                    value = None
                        if value is not False:
                            if rem:
                                extra.update(rem)
                            if value is None:
                                budget_conservative = True
                    total_state = base_bytes + sum(size_by_folded.get(folded, 0) for folded in extra)
                    if total_state > worst_bytes:
                        worst_bytes = total_state
            # Unknown Part conditions can always be visible in an unmodelled
            # state; the default/current sets already include them.
            if any(part.expr is None and part.texture_rels for part in parts):
                worst_bytes = max(worst_bytes, declared_bytes)
                budget_conservative = True

    # ---- Constant textures ---------------------------------------------------
    constant: set[str] = set()
    if detailed:
        for folded, texture in folded_to_texture.items():
            if texture.path is None or texture.unsafe:
                continue
            row = exact_by_path.get(folded)
            if row is not None and 'constant' in row:
                if bool(row.get('constant')):
                    constant.add(folded)
                continue
            try:
                info = inspect_dds(texture.path, mirror=False)
            except (OSError, ValueError):
                continue
            if bool(info.get('constant')):
                constant.add(folded)

    # ---- Protected (high-detail) textures ------------------------------------
    protected: set[str] = set()
    contexts: dict[str, list[str]] = defaultdict(list)
    for folded, texture in folded_to_texture.items():
        contexts[folded].extend([texture.rel, *texture.sections])
    for material in materials.values():
        for texture in material.textures:
            contexts[texture.folded].append(material.name)
            contexts[texture.folded].append(material.path_rel)
    for part in parts:
        values = [part.name, part.mesh_rel, *part.target_context]
        material = material_by_part.get(part.name)
        if material is not None:
            values.append(material.name)
        for folded in part.texture_rels:
            contexts[folded].extend(values)
    for folded, values in contexts.items():
        if any(_HIGH_DETAIL_RE.search(value) for value in values if value):
            protected.add(folded)

    # Merge a few reason variants into the final stable code.  Direct reasons
    # are a subset of atlas reasons, so an atlas caller never has to consult
    # both maps.
    def _pick(codes: set[str], priority: tuple[str, ...]) -> str:
        for code in priority:
            if code in codes:
                return code
        return sorted(codes)[0]

    blocked = {
        folded: _pick(codes, _DIRECT_REASON_PRIORITY)
        for folded, codes in sorted(reasons.items())
        if codes
    }
    atlas_blocked = {
        folded: _pick(codes, _ATLAS_REASON_PRIORITY)
        for folded, codes in sorted(atlas_reasons.items())
        if codes
    }

    return {
        'blocked': blocked,
        'atlasBlocked': atlas_blocked,
        'constant': constant,
        'visibility': dict(sorted(visibility.items())),
        'family': dict(sorted(family.items())),
        'budget': {
            'declaredBytes': int(declared_bytes),
            'defaultBytes': int(default_bytes),
            'currentBytes': int(current_bytes),
            'worstBytes': int(worst_bytes),
            'conservative': bool(budget_conservative),
        },
        'protected': protected,
        'activeMeshes': active_meshes,
    }
