"""Resolve inherited clothing highlights on reachable, individually bound draws."""
from __future__ import annotations

import mmap
from pathlib import Path
import re
from typing import Any

import numpy as np

from studio.pipeline.blender.export.bones import json_prop
from studio.pipeline.blender.export.textures import _safe_float_prop, _texture_dimensions
from studio.pipeline.efmi.material_decisions import MaterialDecision, decode_material_decision
from studio.pipeline.efmi.texture_pixels import GRAY_CHANNEL_SPREAD, GRAY_FRACTION, load_rgba

_CLOTH = re.compile(r'(?:^|_)cloth(?:_|\d|$)', re.I)
# A shared clothing renderer also draws hard-surface accessories. Use author
# labels (including namespaced visibility switches), never Blender's truncated ID.
_ACCESSORY = re.compile(
    r'(?<![a-z])(?:glasses|goggles|eyewear|lens(?:es)?|earrings?|jewel(?:ry)?|horns?|wings?|tail|'
    r'visor|crystals?|gems?|hair|eyes?|weapon|armor|armour|眼镜|镜片|耳环|角饰|翅膀|尾巴)(?![a-z])', re.I,
)
_SPECIAL = ('_SpecRampMap', '_ClearCoatMask', '_MatcapTex', '_SilkStockingsMask')
_SWITCHES = ('_UseSpecRampMap', '_ClearCoat')
_AUTHORED = ('_SpecRamp', '_UseSpecRamp', '_ClearCoat', '_Metallic', '_UseMetallicGlossMap',
             '_Specular', '_Smoothness', '_UseMatcap', '_Matcap', '_SilkStockings', '_Pantyhose',
             '_SPEC_RAMP_ON', '_CLEARCOAT', '_METALLICSPECGLOSSMAP')


def _declares_highlights(decision: MaterialDecision | None) -> bool:
    if decision is None:
        return False
    keys = [*decision.material_props, *(rule.target_prop for rule in decision.param_rules),
            *(recipe.target_slot for recipe in decision.bake_recipes)]
    return (any(key.split('.')[-1].startswith(_AUTHORED) for key in keys)
            or 'SpecRamp' in decision.textures
            or any(d.capability == 'view_angle_effect' for d in decision.diagnostics))


def _neutral_samples(path: Path, mesh: Any) -> bool | None:
    """Sample only blocks touched by this draw, never the whole shared 8K atlas."""
    from studio.ecosystems.eff.texture_symmetry import _InvalidDDS, _decode, _parse

    layer = mesh.uv_layers.get('UV0')
    if layer is None or len(mesh.loops) != 3 * len(mesh.polygons) or not mesh.polygons:
        return None
    uv = np.empty((len(mesh.loops), 2), dtype=np.float32)
    layer.data.foreach_get('uv', uv.ravel())
    if not np.isfinite(uv).all() or uv.min() < 0 or uv.max() > 1:
        return None
    stride = (len(mesh.polygons) + 511) // 512
    points = uv.reshape(-1, 3, 2)[::stride].mean(axis=1)
    try:
        with path.open('rb') as stream:
            dds = _parse(stream, path.stat().st_size)
            if not dds.eff_supported or abs(dds.codec) in (4, 5):
                return None
            mip = dds.mips[0]
            unit = dds.unit
            x, y = np.minimum((points * (mip.width, mip.height)).astype(np.intp),
                              (mip.width - 1, mip.height - 1)).T
            indices = y // unit * ((mip.width + unit - 1) // unit) + x // unit
            blocks, offsets = np.unique(indices, return_inverse=True)
            with mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
                raw = np.frombuffer(data, dtype=f'V{dds.unit_bytes}', offset=mip.offset)[blocks].tobytes()
            decoded = _decode(raw, dds, len(blocks) * unit)
    except (OSError, _InvalidDDS):
        return None
    if dds.codec in (0, 7):
        rgba = decoded.view(np.uint8).reshape(unit, -1, 4)
    else:
        from studio.ecosystems.eff.atlas_pixels import _native_rgba8
        rgba = _native_rgba8(decoded, dds.codec)
    pixels = rgba[y % unit, offsets * unit + x % unit]
    rgb = pixels[pixels[:, 3] > 16, :3]
    if len(rgb) < 16:
        return None
    return bool(np.mean(np.ptp(rgb, axis=1) <= GRAY_CHANNEL_SPREAD) >= GRAY_FRACTION)


def _colored_ramp(path: Path) -> bool | None:
    width, height = _texture_dimensions(path)
    if not (0 < width <= 4096 and 0 < height <= 1024):
        return None
    pixels = load_rgba(path)
    if pixels is None:
        return None
    # Slight warm/cool grading alone isn't evidence of rainbow reflections.
    return bool(np.mean(np.ptp(pixels[..., :3], axis=2) > 32) >= 0.1)


def _highlight_plan(material: Any, mesh: Any, policy: str, matched: bool,
                    decision: MaterialDecision | None, ramps: dict[Path, bool | None]) -> dict | None:
    source = Path(str(material.get('eiem_source', ''))).stem
    if not _CLOTH.search(source) or not _CLOTH.search(str(mesh.get('eiem_target_asset', ''))):
        return None
    if material.get('eiem_shader') not in (None, '', 'HGRP/CharacterNPR'):
        return None
    donor = json_prop(material, 'efmi_donor_snapshot_json', {})
    if not donor:
        return None

    def replaced(slot: str) -> bool:
        key = 'eiem_texture.' + slot
        return bool(material.get(key)) and material[key] != donor.get(key)

    def enabled(key: str) -> bool:
        return _safe_float_prop(material, 'eiem_float.' + key) > 0.5

    if not replaced('_BaseMap'):
        return None
    effects = [key for key in (*_SWITCHES, '_SpecRampIridescentMode') if enabled(key)]
    if not effects and policy != 'fabric':
        return None
    record = {'inherited': effects, 'edits': {}}
    if policy == 'original':
        return dict(record, reason='original')
    if (any(replaced(slot) for slot in _SPECIAL) or _declares_highlights(decision)
            or any(enabled(key) for key in ('_SilkStockings', '_Pantyhose', '_UseMatcap',
                                            '_EnableCharacterVFX', '_EnableStylizedFresnel'))):
        return dict(record, reason='authored-or-special')
    if policy == 'auto':
        if matched or not (replaced('_BumpMap') and replaced('_MetallicGlossMap')):
            return dict(record, reason='original-uv-or-partial')
        if not enabled('_UseSpecRampMap'):
            return dict(record, reason='no-active-ramp')
        ramp = Path(str(material.get('eiem_texture._SpecRampMap', '')))
        if ramp not in ramps:
            ramps[ramp] = _colored_ramp(ramp)
        if not ramps[ramp]:
            return dict(record, reason='unknown-ramp' if ramps[ramp] is None else 'neutral-ramp')
        for prop, expected in (('scale', (1., 1.)), ('offset', (0., 0.))):
            raw = material.get(f'eiem_texture_{prop}._BaseMap')
            if raw is not None:
                try:
                    values = tuple(map(float, str(raw).split(',')))
                except ValueError:
                    return dict(record, reason='unverified-transform')
                if values != expected:
                    return dict(record, reason='transformed-uv')
        neutral = _neutral_samples(Path(material['eiem_texture._BaseMap']), mesh)
        if not neutral:
            return dict(record, reason='unverified-samples' if neutral is None else 'colored-base')
    # Let the installed add-on synchronize the switch floats AND shader keywords.
    disable = list(effects)
    if policy == 'fabric':
        disable.extend(('_UseMetallicGlossMap', '_Metallic', '_Specular'))
        if _safe_float_prop(material, 'eiem_float._Smoothness') > 0.3:
            record['edits']['_Smoothness'] = '0.3'
    for key in disable:
        if _safe_float_prop(material, 'eiem_float.' + key) != 0:
            record['edits'][key] = '0'
    return dict(record, reason='neutral-base-colored-ramp' if policy == 'auto' else policy)


def resolve_clothing_highlights(objects: list[Any], bindings: list[dict], matched_names: set[str],
                                copies: list[dict], policy: str, features: Any) -> dict:
    """Run after colour variants, before cutout and LOD clones inherit these values."""
    for row in copies:
        if row['kind'] in ('cvar', 'diffuse') and row['source'] in matched_names:
            matched_names.add(row['object'])
    by_name = {row['efmi_object']: row for row in bindings}
    ramps: dict[Path, bool | None] = {}
    draws = []
    changed = 0
    for obj in objects:
        binding = by_name[obj.name]
        slot = binding['material_slot']
        material = obj.data.materials[slot]
        if material is None or 'efmi_donor_snapshot_json' not in material:
            continue
        if policy == 'auto' and any(_ACCESSORY.search(str(obj.get(key, '')))
                                    for key in ('efmi_mesh_name', 'efmi_conditions')):
            continue
        plan = _highlight_plan(material, obj.data, policy, obj.name in matched_names,
                               decode_material_decision(obj.get('efmi_material_decision_json')), ramps)
        if not plan:
            continue
        if plan['edits']:
            # Colour cells without overrides can share the base variant with another part.
            if material.users > 1:
                material = material.copy()
                obj.data.materials[slot] = material
            for key, value in plan['edits'].items():
                if key in (*_SWITCHES, '_UseMetallicGlossMap'):
                    features.set_switch(material, key, False)
                else:
                    material['eiem_float.' + key] = value
            binding['materials'] = [mat.name if mat else None for mat in obj.data.materials]
            changed += 1
        draws.append(dict(plan, object=obj.name, material=material.name, component=binding['component']))
    return {'policy': policy, 'changed': changed, 'draws': draws}
