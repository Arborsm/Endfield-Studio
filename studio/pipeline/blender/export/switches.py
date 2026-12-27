"""EFF switch collection construction for reconstructed EFMI exports."""
from __future__ import annotations

from collections.abc import Iterable, Mapping
import json
import re
from typing import Any

try:
    import bpy
except ImportError:  # pragma: no cover - imported outside Blender
    bpy = None  # type: ignore[assignment]

from studio.core.effkeys import allocate_switch_key
from studio.core.effkeys import allocate_switch_label
from studio.core.effkeys import declared_switch_keys
from studio.core.effkeys import switch_control_id
from studio.core.effkeys import switch_order
from studio.pipeline.efmi.switch_names import unique_switch_names
from studio.pipeline.efmi.switch_names import variable_tail
from studio.pipeline.efmi.switch_states import intersect_switch_conditions
from studio.pipeline.efmi.switch_states import switch_states

_GENERIC_VAR_RE = re.compile(
    r'^\$?(?:toggle|swapkey|switch|key|part|opt|option)_?\d+$',
    re.IGNORECASE,
)
_GENERIC_MESH_RE = re.compile(
    r'^(?:component\d*|[0-9a-f]{6,10}(?:-\d+)*|draw\d*|mesh\d*|part\d*)$',
    re.IGNORECASE,
)


def _switch_lookup(names: Iterable[str]):
    """Resolve a referenced switch name to its declared identity.

    Exact names win, then a short name resolves to its unique fully-qualified
    declaration.  A fully-qualified reference never falls back to a different
    scope's declaration: only a literal short declaration may be reached by
    tail, so ``$\\A\\style`` and ``$\\B\\style`` cannot borrow from each other.
    """
    lookup = unique_switch_names(names)
    qualified = {variable_tail(name) for name in lookup if '\\' in name}

    def resolve(name: str) -> str:
        folded = name.casefold()
        if folded in lookup:
            return lookup[folded]
        tail = variable_tail(folded)
        return lookup.get(tail, '') if tail not in qualified else ''

    return resolve


def _infer_mesh_switch_label(states_by_value: dict[int, list[Any]]) -> str:
    """Infer a concise human label from controlled draw mesh names when generic."""
    seen: list[str] = []
    for value in sorted(states_by_value):
        for obj in states_by_value[value]:
            raw = str(obj.get('efmi_mesh_name', '') or '').strip()
            raw = re.sub(r'^[0-9a-f]{6,10}(?:-\d+)*[._-]?', '', raw, flags=re.I)
            raw = re.sub(r'^CommandList(?:_Draw_)?', '', raw, flags=re.I)
            raw = raw.strip(' _.-')
            if not raw or _GENERIC_MESH_RE.fullmatch(raw):
                continue
            if raw.casefold() not in {s.casefold() for s in seen}:
                seen.append(raw)
    if not seen:
        return ''
    if len(seen) == 1:
        return seen[0][:28]
    return '/'.join(seen[:2])[:28]


def object_switch_membership(
    obj: Any,
    switchable: dict[str, Any],
    use_colors: bool,
) -> dict[str, tuple[int, ...]] | None:
    """Intersect draw and colour switch conditions for ``obj``."""
    conditions: list[tuple[str, Any]] = list(switchable.get(obj.name, ()))
    if use_colors:
        if obj.get('efmi_colour_conditions_json'):
            for var, vals in json.loads(
                obj['efmi_colour_conditions_json']
            ).items():
                conditions.append((str(var), vals))
        elif obj.get('efmi_colour_variable'):
            conditions.append((
                str(obj['efmi_colour_variable']),
                int(obj.get('efmi_colour_option', 0)),
            ))
    return intersect_switch_conditions(conditions)


def create_efmi_switch_collections(
    objects: list[Any],
    switchable: dict[str, Any],
    use_efmi_color_switches: bool,
    key_swaps: dict[str, Any],
    efmi_defaults: dict[str, int],
    switch_overrides: Any,
    validate_key: Any,
    identity_namespace: str,
) -> list[dict[str, Any]]:
    """Create ``EFF Switches`` collections for all switchable EFMI objects.

    Each group carries ``eiem_control_id`` = ``sha256(namespace, variable)[:16]``,
    the identity EFF Blender publishes as ``$switch_<id>``
    (``eiem_blender_controls.author_identity``, which otherwise draws a random
    one per export): the same source switch gets the same INI variable on
    every export.  ``identity_namespace`` names the source mod, so two mods'
    ``$swapkey1`` stay apart.
    """
    by_variable: dict[str, dict[int, list[Any]]] = {}
    for obj in sorted(objects, key=lambda item: item.name):
        membership = object_switch_membership(
            obj, switchable, use_efmi_color_switches
        )
        if membership is None:
            raise ValueError(
                'unreachable object in switch collection: ' + obj.name
            )
        for variable, values in membership.items():
            for state_value in values:
                by_variable.setdefault(variable, {}).setdefault(
                    state_value, []
                ).append(obj)
    if not by_variable:
        return []

    root = next(
        (
            collection
            for collection in bpy.context.scene.collection.children
            if collection.get('eiem_switch_root')
        ),
        None,
    )
    if root is None:
        root = bpy.data.collections.new('EFF Switches')
        root['eiem_switch_root'] = True
        bpy.context.scene.collection.children.link(root)

    used_keys: set[str] = set()
    switch_info: list[dict[str, Any]] = []
    resolve_name = _switch_lookup(key_swaps)
    overrides_cf: dict[str, dict[str, Any]] = {}
    override_by_name: dict[str, dict[str, Any]] = {}
    if isinstance(switch_overrides, dict):
        for raw_name in sorted(
            switch_overrides,
            key=lambda name: (str(name).casefold(), str(name)),
        ):
            value = switch_overrides[raw_name]
            if not isinstance(value, dict):
                continue
            overrides_cf.setdefault(str(raw_name).casefold(), value)
            target = resolve_name(str(raw_name))
            if not target:
                continue
            target_cf = target.casefold()
            is_exact = str(raw_name).casefold() == target_cf
            if target_cf in override_by_name and not is_exact:
                continue
            override_by_name[target_cf] = value

    entries: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}
    for variable in by_variable:
        resolved = resolve_name(variable) or variable
        info = key_swaps.get(resolved)
        override = overrides_cf.get(variable.casefold(), override_by_name.get(resolved.casefold(), {}))
        entries[variable] = (info if isinstance(info, dict) else {}, override)

    reserved_keys = declared_switch_keys(
        (
            str(override.get('key') or info.get('key', '') or '')
            for info, override in entries.values()
        ),
        validate_key,
    )

    for variable in sorted(by_variable, key=switch_order):
        states_by_value = by_variable[variable]
        info, override = entries[variable]
        values, default = switch_states(
            variable, info.get('values', []), states_by_value, efmi_defaults
        )
        if 'default' in override and override['default'] is not None:
            try:
                override_default = int(override['default'])
            except (TypeError, ValueError):
                override_default = None
            if override_default is not None and override_default in values:
                default = override_default
        key = allocate_switch_key(
            override.get('key') or info.get('key', ''),
            used_keys,
            validate_key,
            reserved_keys,
        )
        raw_label = str(
            override.get('label')
            or override.get('name')
            or info.get('label')
            or ''
        ).strip()
        if not raw_label and _GENERIC_VAR_RE.fullmatch(variable):
            raw_label = _infer_mesh_switch_label(states_by_value)
        raw_label = re.sub(r'[\r\n=]+', ' ', raw_label).strip()
        label = col_name = allocate_switch_label(
            variable, bpy.data.collections, raw_label
        )
        group = bpy.data.collections.new(col_name)
        group['eiem_control_id'] = switch_control_id(identity_namespace, variable)
        group['eiem_control_owner'] = group.name
        group['eiem_switch_group'] = True
        group['eiem_key'] = key
        group['eiem_label'] = label
        root.children.link(group)
        states = {}
        for value in values:
            state = bpy.data.collections.new(f'value{value}')
            state['eiem_switch_state'] = True
            state['eiem_state_value'] = value
            state['eiem_default'] = value == default
            group.children.link(state)
            states[value] = state
        group['eiem_next_state'] = max(values) + 1
        for value, objs in states_by_value.items():
            if value not in states:
                continue
            for obj in objs:
                if obj.name not in group.objects:
                    group.objects.link(obj)
                if obj.name not in states[value].objects:
                    states[value].objects.link(obj)
        switch_info.append({
            'variable': variable,
            'group': group.name,
            'key': key,
            'label': label,
            'source_key': info.get('key', ''),
            'values': values,
            **({'float_values': info['float_values']} if info.get('float_values') else {}),
            'default': default,
            'states': {
                str(value): [o.name for o in states[value].objects]
                for value in values
            },
        })
    return switch_info


def collect_unmapped_switches(
    key_swaps: Mapping[str, Any],
    switch_variables: Iterable[str],
    used_switch_variables: Iterable[str] = (),
    *,
    consumed_variables: Iterable[str] = (),
    use_efmi_switches: bool = True,
) -> list[str]:
    """Return declared switch variables that failed to map to any EFF KeySwitch.

    Catches both:
    1. Variables referenced directly by component draws that never reached
       ``switch_info``.
    2. Authored multi-state ``[Key*]`` toggles (enabled section starting with
       ``Key`` and at least 2 cycle values) that produced no EFF switch at all
       (for instance when an intermediate variable chain was not resolved),
       excluding runtime/GUI helpers, variables consumed by shape/endpoint
       controls, and unique-tail aliases of already-mapped switches.
    """
    from studio.pipeline.blender.export.conditions import _is_runtime_guard_var

    resolve_name = _switch_lookup(key_swaps)

    def _identity(name: str) -> str:
        text = str(name or '').strip()
        return (resolve_name(text) or text).casefold()

    mapped_cf = {_identity(str(v)) for v in switch_variables if v}
    consumed_cf = {_identity(str(v)) for v in consumed_variables if v}
    used_cf = {_identity(str(v)) for v in used_switch_variables if v}

    unmapped: list[str] = []
    for variable, meta in key_swaps.items():
        var_str = str(variable)
        vcf = var_str.casefold()
        # Each declaration is its own switch identity: a same-tailed switch in
        # another scope (even with an identical section name) never suppresses
        # or borrows this diagnostic.
        if vcf in mapped_cf or vcf in consumed_cf:
            continue

        if vcf in used_cf:
            unmapped.append(var_str)
            continue

        if use_efmi_switches and isinstance(meta, dict):
            sec = str(meta.get('section') or '').strip()
            vals = meta.get('values') or ()
            enabled = meta.get('enabled', True)
            if (
                enabled
                and sec.casefold().startswith('key')
                and len(vals) >= 2
                and not _is_runtime_guard_var(var_str)
            ):
                unmapped.append(var_str)

    return sorted(set(unmapped))
