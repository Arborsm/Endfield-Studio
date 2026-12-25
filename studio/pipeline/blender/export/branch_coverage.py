"""Reconcile provisional RabbitFX losses against the final material of each Part."""
from __future__ import annotations

from collections.abc import Iterable, Mapping
import json
from pathlib import Path
from typing import Any

from studio.pipeline.adapters.rabbitfx_textures import branch_texture
from studio.pipeline.blender.export.conditions import (
    Box, _collect_ast_vars, _parse_boolean_ast, and_condition_boxes, subtract_condition_boxes,
)
from studio.pipeline.blender.export.textures import resolve_material_slot_for_kind
from studio.pipeline.efmi.material_decisions import MaterialDecision, decode_material_decision

# None is an *explicitly verified* reset. An empty string means missing evidence.
Cells = list[tuple[Box, str | None]]
PartTextures = dict[str, dict[str, Cells]]


def part_origins(
    sources: Iterable[str], copies: list[dict[str, Any]], switches: list[dict[str, Any]],
) -> dict[str, tuple[str, Box]]:
    """Collect actual switch memberships. A descendant can itself be subdivided."""
    parts: dict[str, tuple[str, Box]] = {name: (name, {}) for name in sources}
    if not parts:
        return parts
    for copy in copies:
        if copy['kind'] in ('cvar', 'diffuse', 'cut') and copy['source'] in parts:
            parts[copy['object']] = (parts[copy['source']][0], {})
    for switch in switches:
        var = switch['variable']
        for state, names in switch['states'].items():
            for name in names:
                if name in parts:
                    box = parts[name][1]
                    box[var] = (*box.get(var, ()), int(state))
    return parts


def _conjuncts(node: tuple[Any, ...]):
    if node[0] == 'and':
        yield from _conjuncts(node[1])
        yield from _conjuncts(node[2])
    else:
        yield node


def selectors_known(conditions: Iterable[str], draw_guard: str, domains: Mapping[str, Any]) -> bool:
    """A repeated draw guard is not a texture selector. Never subtract part of an OR."""
    guard = _parse_boolean_ast(draw_guard.casefold())
    common = set(_conjuncts(guard)) if guard else set()
    known = {var.casefold() for var in domains}
    found = False
    for condition in conditions:
        expression = _parse_boolean_ast(condition.casefold())
        if not expression:
            return False
        for term in _conjuncts(expression):
            variables: list[str] = []
            _collect_ast_vars(term, variables)
            if variables and known.issuperset(variables):
                found = True
            elif term not in common and (variables or term[0] == 'or'):
                return False
    return found


def bound_texture(material: Any, kind: str, inputs: Mapping[str, str]) -> str | None:
    """Follow a slot's transcodes/bakes back to its file, or verify a donor reset."""
    if material is None:
        return ''
    prop, _ = resolve_material_slot_for_kind(kind, material, Path())
    if not prop:
        return ''
    key = 'eiem_texture.' + prop
    path = str(material.get(key) or '')
    if kind == 'Emissive' and str(material.get('eiem_float._UseEmission', '')).casefold() in (
        '0', '0.0', 'false',
    ):
        snapshot = material.get('efmi_donor_snapshot_json')
        if snapshot and path == json.loads(snapshot).get(key, ''):
            return None
        return ''
    seen = set()
    while path in inputs and inputs[path] != path:
        if path in seen:
            return ''
        seen.add(path)
        path = inputs[path]
    return path


def parts_cover(expected: Cells, exported: Cells, domains: Mapping[str, list[int]]) -> bool:
    """All reachable cells need a correct binding and no overlapping wrong Part."""
    if not expected or not exported:
        return False
    for cells in (expected, exported):
        for box, _ in cells:
            if any(not states or not set(states).issubset(domains.get(var, ()))
                   for var, states in box.items()):
                return False
    for box, texture in expected:
        if texture == '':
            return False
        covers = []
        for actual, bound in exported:
            if bound == texture:
                covers.append(actual)
            elif and_condition_boxes([box], [actual], domains):
                return False
        if subtract_condition_boxes([box], covers, domains):
            return False
    return True


def reconcile_texture_parts(
    reports: list[dict[str, Any]], expected: PartTextures, exported: PartTextures,
    domains: Mapping[str, list[int]], diagnostics: list[dict[str, Any]],
) -> set[tuple[int, int, str]]:
    """Require all pass and disjunction copies of a draw, independently per kind."""
    if not expected:
        return set()
    pending: dict[tuple[int, int], list[dict[str, Any]]] = {}
    decisions: dict[tuple[int, int], MaterialDecision] = {}
    for row in reports:
        if row['object'] not in expected or not row.get('material_decision'):
            continue
        decision = decode_material_decision(row['material_decision'])
        if decision is not None:
            pending.setdefault(decision.key, []).append(row)
            decisions[decision.key] = decision
    resolved = set()
    for key, rows in pending.items():
        names = [row['object'] for row in rows]
        decision = decisions[key]
        payload = decision.to_json()
        kept = []
        for diag, item in zip(decision.diagnostics, payload['diagnostics']):
            branch = branch_texture(diag)
            if branch is None:
                kept.append(item)
                continue
            kind, _ = branch
            if not all(parts_cover(expected[name].get(kind, []), exported.get(name, {}).get(kind, []), domains)
                       for name in names):
                diagnostics.append(dict(item, component=key[0], source_index=key[1]))
                kept.append(item)
                continue
            resolved.add((*key, kind))
            prefix = diag.evidence[0].rsplit(' = ', 1)[0] + ': '
            payload['downgrade'] = [note for note in payload['downgrade'] if not note.startswith(prefix)]
        if len(kept) != len(decision.diagnostics):
            if kept:
                payload['diagnostics'] = kept
            else:
                del payload['diagnostics']
            cleaned = json.dumps(payload, ensure_ascii=False, separators=(',', ':'))
            for row in rows:
                row['material_decision'] = cleaned
    return resolved
