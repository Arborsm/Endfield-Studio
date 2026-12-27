"""``profile_supplement`` multi-stage adapter: declarative per-mod overrides.

Bridges the per-mod ``efmi2eff.json`` v2 ``supplement`` section (written by
users, external agents, or the in-app AI diagnostic assistant) into all four
pipeline stages with highest priority (``priority=0``):

* ``on_parse`` -- variable defaults, switch domains, toggle aliases, runtime
  guards, section ignores, CommandList entry replays, draw patches/inserts.
* ``on_slot_map`` -- explicit component -> official mesh mappings and drifted
  texture hash aliases.
* ``decide`` -- high-priority :class:`MaterialDecision` records.
* ``on_export_policy`` -- ``keep_unmodified_targets`` and component filtering.
* ``apply`` -- summarizes every supplement item into ``conversion-report.json``.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from studio.pipeline.adapters import Adapter, AdapterContext, register_adapter
from studio.pipeline.supplement import (
    apply_parse_supplement,
    apply_slot_map_supplement,
    build_material_decisions_from_supplement,
    extract_export_policy,
    extract_supplement,
    has_supplement,
    summarize_supplement_items,
)


def _evidence(context: AdapterContext) -> dict[str, Any]:
    profile = context.load_profile()
    sup = extract_supplement(profile)
    items = summarize_supplement_items(sup)
    return {
        'has_supplement': has_supplement(profile),
        'item_count': len(items),
        'stages': sorted({item['stage'] for item in items}),
        'items': [item['title'] for item in items[:32]],
    }


def _preconditions(context: AdapterContext) -> dict[str, bool]:
    ev = context.extras.get('evidence')
    if not isinstance(ev, dict):
        ev = _evidence(context)
    return {'supplement_present': bool(ev.get('has_supplement'))}


def _on_parse(context: AdapterContext, parsed: Any) -> list[str]:
    profile = context.load_profile()
    sup = extract_supplement(profile)
    if not sup['parse']:
        return []
    return apply_parse_supplement(parsed, sup['parse'])


def _on_slot_map(
    context: AdapterContext,
    slot_map: dict[str, Any],
    meshes: list[dict[str, Any]],
) -> list[str]:
    profile = context.load_profile()
    sup = extract_supplement(profile)
    if not sup['slot_map']:
        return []
    pkg_dir = Path(context.official_package) if context.official_package else None
    return apply_slot_map_supplement(
        slot_map,
        meshes,
        context.parsed,
        sup['slot_map'],
        pkg_dir=pkg_dir,
    )


def _decide(context: AdapterContext) -> list[Any]:
    profile = context.load_profile()
    sup = extract_supplement(profile)
    if not sup['material_decisions'] and not (sup['slot_map'] or {}).get('texture_hash_aliases'):
        return []
    return build_material_decisions_from_supplement(context.parse(), sup)


def _on_export_policy(context: AdapterContext) -> dict[str, Any]:
    profile = context.load_profile()
    sup = extract_supplement(profile)
    return extract_export_policy(sup)


def _apply(
    context: AdapterContext,
) -> tuple[list[str], list[str], list[str], list[str], list[str]]:
    profile = context.load_profile()
    sup = extract_supplement(profile)
    items = summarize_supplement_items(sup)
    applied = [f'[{item["stage"]}] {item["title"]}' for item in items]
    return applied, [], [], [], []


register_adapter(
    Adapter(
        name='profile_supplement',
        priority=0,
        description='Apply declarative per-mod supplement overrides across parse, slot-map, material, and export stages.',
        evidence=_evidence,
        preconditions=_preconditions,
        apply=_apply,
        decide=_decide,
        on_parse=_on_parse,
        on_slot_map=_on_slot_map,
        on_export_policy=_on_export_policy,
    )
)
