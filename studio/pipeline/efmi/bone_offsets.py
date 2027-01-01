"""Per-draw bone-palette resolution for non-merged-skeleton EFMI mods.

Raw XXMI/CrossIB mods reuse one vertex buffer from several renderers.  Each
draw's ``vb2`` blend buffer stores indices into the palette of the *provider*
component (the IB it was authored for), not into the palette of the component
whose TextureOverride section happens to execute the draw.  Exporting a
consumer draw (`vs == 202 || vs == 203` cross-IB blocks) with the consumer's
palette silently binds e.g. leg vertices to head/arm bones: geometry looks
correct at rest but deforms wrongly in game.

The helpers here are Blender-free so the mapping can be unit-tested.
"""
from __future__ import annotations

import re

_COMPONENT_VB2_RE = re.compile(r'Component(\d+)_VB2', re.IGNORECASE)
_LOD0_HASH_RE = re.compile(r'LOD0\.([0-9a-f]{8})_', re.IGNORECASE)
# EFMI resource names occur as ``Resource_<hash>_...``, ``Resource-<hash>-...``
# and, in CrossIB mods such as Perlica RavenbQOS, as ``Resource<hash>Blend``
# with no separator at all.  The lookahead keeps arbitrary 8-hex words from
# matching while accepting every separator style.
_RESOURCE_HASH_RE = re.compile(
    r'Resource(?:[_-])?([0-9a-f]{8})(?=[_-]|Blend|Position|Texcoord|$|\.)',
    re.IGNORECASE,
)


def _component_offset(component) -> int:
    try:
        return int(getattr(component, 'bone_index_offset', 0) or 0)
    except (TypeError, ValueError):
        return 0


def _find_by_hash(components, wanted: str):
    wanted = wanted.lower()
    for component in (components or {}).values():
        if str(getattr(component, 'hash', '') or '').lower() == wanted:
            return component
    return None


def _find_by_vb2(components, vb2_name: str, *, exclude=None):
    wanted = str(vb2_name or '').strip().casefold()
    if not wanted:
        return None
    matches = []
    for component in (components or {}).values():
        if component is exclude:
            continue
        comp_vb2 = str((getattr(component, 'resources', None) or {}).get('vb2') or '').strip().casefold()
        if comp_vb2 == wanted:
            matches.append(component)
    if not matches:
        return None
    return max(
        matches,
        key=lambda item: (
            bool(getattr(item, 'draws', None)),
            not bool(getattr(item, 'ib_skip_only', False)),
            -int(getattr(item, 'component_id', 0)),
        ),
    )


def draw_provider_hash(component, draw) -> str:
    """Return the eight-character hash of *draw*'s BLEND provider, if any.

    CrossIB sections in raw XXMI mods execute a draw whose ``vb2`` was authored
    for another renderer.  The provider hash is encoded in the resource name,
    e.g. ``Resource_0671628a_87120_0_Blend``.  A hash equal to the section's own
    component hash (or no parseable hash) means the draw is local.
    """
    resources = dict(getattr(draw, 'resources', None) or {})
    resources.update({key: value for key, value in (getattr(component, 'resources', None) or {}).items()
                      if not resources.get(key)})
    vb2_name = str(resources.get('vb2') or '')
    if not vb2_name:
        return ''
    match = _RESOURCE_HASH_RE.search(vb2_name)
    return match.group(1).lower() if match else ''


def _conditions_without_shader(conditions) -> tuple[str, ...]:
    """Return the non-vertex-shader conditions, preserving order."""
    kept = []
    for condition in conditions or ():
        text = str(condition).strip()
        if not text:
            continue
        if re.fullmatch(r'vs\s*==\s*\d+(?:\.\d+)?', text, re.IGNORECASE):
            continue
        kept.append(text)
    return tuple(kept)


def _draw_geometry_key(draw) -> tuple[int, int, str]:
    resources = dict(getattr(draw, 'resources', None) or {})
    return (
        int(getattr(draw, 'first', 0) or 0),
        int(getattr(draw, 'count', 0) or 0),
        str(resources.get('ib') or ''),
    )


def reassign_cross_component_draws(components) -> list[dict]:
    """Move draws to the component that owns their ``vb2`` blend palette.

    The consumer section's palette describes the renderer whose
    ``TextureOverride`` section executes the draw, while the blend buffer
    indexes the *provider* palette.  Grouping such a draw under the consumer
    component therefore renames its vertex groups with the wrong bones (or
    drops them entirely when the palette is shorter).  Move the draw to the
    provider component before reconstruction and slot-map generation.

    A moved draw is discarded when the provider already has an equivalent
    draw (same first/count/IB) and both carry only vertex-shader pass
    selectors; those are alternate shader passes of the same geometry, not
    independent visual states.  Toggle-conditioned draws are kept.
    """
    candidates_by_hash: dict[str, list] = {}
    for component in (components or {}).values():
        key = str(getattr(component, 'hash', '') or '').lower()
        if key:
            candidates_by_hash.setdefault(key, []).append(component)
    by_hash = {}
    for key, candidates in candidates_by_hash.items():
        # Prefer the section that actually owns draws over an auxiliary
        # skip-only LOD section with the same renderer hash.
        by_hash[key] = max(
            candidates,
            key=lambda item: (
                bool(getattr(item, 'draws', None)),
                not bool(getattr(item, 'ib_skip_only', False)),
                -int(getattr(item, 'component_id', 0)),
            ),
        )
    reports: list[dict] = []
    for component in list((components or {}).values()):
        if not getattr(component, 'draws', None):
            continue
        kept = []
        for draw in list(component.draws):
            provider_hash = draw_provider_hash(component, draw)
            comp_hash = str(getattr(component, 'hash', '') or '').lower()
            target = None
            if provider_hash and provider_hash != comp_hash:
                target = by_hash.get(provider_hash)
            if target is None and not (provider_hash and provider_hash == comp_hash):
                draw_vb2 = str((getattr(draw, 'resources', None) or {}).get('vb2') or '').strip()
                comp_vb2 = str((getattr(component, 'resources', None) or {}).get('vb2') or '').strip()
                if draw_vb2 and draw_vb2.casefold() != comp_vb2.casefold():
                    target = _find_by_vb2(components, draw_vb2, exclude=component)
            if target is None or target is component:
                kept.append(draw)
                continue
            duplicate = None
            key = _draw_geometry_key(draw)
            moved_toggles = _conditions_without_shader(
                getattr(draw, 'conditions', ())
            )
            for existing in getattr(target, 'draws', ()) or ():
                if _draw_geometry_key(existing) != key:
                    continue
                if _conditions_without_shader(
                    getattr(existing, 'conditions', ())
                ) == moved_toggles:
                    duplicate = existing
                    break
            if duplicate is not None:
                reports.append({
                    'draw': getattr(draw, 'mesh_name', ''),
                    'from': getattr(component, 'component_id', None),
                    'to': getattr(target, 'component_id', None),
                    'action': 'deduped',
                })
                continue
            draw.material_component_id = component.component_id
            target.draws.append(draw)
            kept.append(None)
            reports.append({
                'draw': getattr(draw, 'mesh_name', ''),
                'from': getattr(component, 'component_id', None),
                'to': getattr(target, 'component_id', None),
                'action': 'moved',
            })
        component.draws = [draw for draw in kept if draw is not None]
    return reports


def resolve_draw_bone_offset(component, draw, components) -> int:
    """Return the bone-palette offset that belongs to *draw*'s vertex buffer.

    ``component`` is the component whose section owns the draw (the consumer);
    ``components`` is the parsed mod's component map.  Unknown buffer names fall
    back to the consumer's own offset, matching the pre-existing behaviour.
    """
    fallback = _component_offset(component)
    resources = dict(getattr(draw, 'resources', None) or {})
    resources.update({key: value for key, value in (getattr(component, 'resources', None) or {}).items()
                      if not resources.get(key)})
    vb2_name = str(resources.get('vb2') or '')
    if not vb2_name:
        return fallback

    match = _COMPONENT_VB2_RE.search(vb2_name)
    if match:
        source = (components or {}).get(int(match.group(1)))
        return _component_offset(source) if source is not None else fallback

    match = _LOD0_HASH_RE.search(vb2_name)
    if match:
        source = _find_by_hash(components, match.group(1))
        return _component_offset(source) if source is not None else fallback

    match = _RESOURCE_HASH_RE.search(vb2_name)
    if match:
        source = _find_by_hash(components, match.group(1))
        if source is not None:
            return _component_offset(source)
    comp_vb2 = str((getattr(component, 'resources', None) or {}).get('vb2') or '').strip()
    if vb2_name.strip().casefold() != comp_vb2.casefold():
        source = _find_by_vb2(components, vb2_name, exclude=component)
        if source is not None:
            return _component_offset(source)
    return fallback


__all__ = ['draw_provider_hash', 'reassign_cross_component_draws', 'resolve_draw_bone_offset']
