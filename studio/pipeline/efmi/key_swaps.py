"""Key/switch section collection for EFMI mods."""
from __future__ import annotations

from pathlib import Path
import re
from typing import Any

from studio.pipeline.efmi.model import IniSection


def _is_constant_false_condition(condition: str) -> bool:
    """Return True when a ``[Key*]`` condition is statically disabled (``0``)."""
    cleaned = str(condition or '').partition(';')[0].strip()
    if not cleaned:
        return False
    return bool(re.fullmatch(r'0+(?:\.0+)?', cleaned)) or (
        cleaned.casefold() == 'false'
    )


def _is_mouse_only_key(key_spec: str) -> bool:
    """Return True when ``key`` is a mouse click trigger rather than keyboard."""
    low = str(key_spec or '').strip().lower()
    return any(
        tok in low
        for tok in ('vk_lbutton', 'vk_rbutton', 'vk_mbutton', 'lbutton', 'rbutton')
    )


_COMMENTED_ASSIGN_RE = re.compile(r'^(?:\$[\\\w]+|[A-Za-z_]\w*)\s*=')


def _section_comment_label(section: IniSection) -> str:
    """Extract a concise human-readable leading comment label from a ``[Key*]`` section."""
    for raw in section.lines:
        stripped = raw.strip()
        if not stripped:
            continue
        if not stripped.startswith(';'):
            # Stop at the first non-comment statement so trailing comments that
            # belong to the following `[Key*]` section header are never stolen.
            break
        text = stripped.lstrip(';').strip()
        if (
            text
            and not text.startswith(('-', '=', 'MARK:'))
            and '---' not in text
            and '===' not in text
            and not _COMMENTED_ASSIGN_RE.match(text)
        ):
            return text[:32]
    return ''


def _command_cycle(section: IniSection) -> tuple[str, list[int]] | None:
    """Recognize a closed if/elif/else cycle that writes one integer scalar."""
    lines = [line.partition(';')[0].strip() for line in section.lines]
    lines = [line for line in lines if line]
    if len(lines) < 5 or lines[-1].casefold() != 'endif':
        return None
    variable = ''
    transitions: dict[int, int] = {}
    for index in range(0, len(lines) - 2, 2):
        branch = lines[index]
        write = re.fullmatch(r'(\$[\\\w]+)\s*=\s*(-?\d+)', lines[index + 1])
        if not write:
            return None
        variable = variable or write[1]
        if write[1] != variable:
            return None
        if branch.casefold() == 'else' and index == len(lines) - 3:
            wrap = int(write[2])
            break
        keyword = 'if' if index == 0 else r'(?:elif|else\s+if)'
        match = re.fullmatch(
            keyword + r'\s+' + re.escape(variable) + r'\s*==\s*(-?\d+)',
            branch,
            re.IGNORECASE,
        )
        if not match or int(match[1]) in transitions:
            return None
        transitions[int(match[1])] = int(write[2])
    else:
        return None
    values: list[int] = []
    state = wrap
    while state in transitions and state not in values:
        values.append(state)
        state = transitions[state]
    if len(values) != len(transitions) or state in values or not values:
        return None
    return variable, [*values, state]


def _parse_cycle_numbers(raw_values: str) -> list[float]:
    """Parse comma-separated numeric values in a ``[Key*]`` cycle line."""
    parsed: list[float] = []
    for item in raw_values.split(','):
        token = item.partition(';')[0].strip()
        if not token:
            continue
        try:
            parsed.append(float(token))
        except ValueError:
            continue
    return parsed


def collect_key_swaps(sections: list[IniSection]) -> dict[str, dict[str, Any]]:
    """Collect discrete integer ``[Key*]`` switch definitions across sections."""
    key_swaps: dict[str, dict[str, Any]] = {}
    commands: dict[str, list[IniSection]] = {}
    for section in sections:
        if section.name.casefold().startswith('commandlist'):
            commands.setdefault(section.name.casefold(), []).append(section)
    for section in sections:
        if not section.name.casefold().startswith('key'):
            continue
        variables = [key for key in section.kv if key.startswith('$')]
        raw_cond = section.kv.get('condition', '')
        disabled_cond = _is_constant_false_condition(raw_cond)
        raw_key = '' if disabled_cond else section.kv.get('key', '')
        sec_type = section.kv.get('type', '')
        label = _section_comment_label(section)

        command = commands.get(section.kv.get('run', '').strip().casefold(), [])
        if not variables and len(command) == 1:
            cycle = _command_cycle(command[0])
            if cycle:
                variable, values = cycle
                entry: dict[str, Any] = {
                    'section': section.name,
                    'key': raw_key,
                    'type': 'cycle',
                    'condition': raw_cond,
                    'values': values,
                }
                if label:
                    entry['label'] = label
                key_swaps[variable] = entry

        for variable in variables:
            floats = _parse_cycle_numbers(section.kv.get(variable, ''))
            if not floats:
                continue
            if (
                sec_type.casefold() == 'hold'
                and len(floats) == 1
                and _is_mouse_only_key(raw_key)
            ):
                # Mouse-button hold states (`LBUTTON` drag/scroll sensors) are
                # transient GUI cursor state, not discrete user switches.
                continue
            if any(not val.is_integer() for val in floats):
                # Float cycle domain (e.g. `$stocking_opacity = 1,0.85,0.7,0.55,0.4`)
                # belongs in `float_key_swaps`, not integer `key_swaps`.
                continue
            values = [int(val) for val in floats]
            existing = key_swaps.get(variable)
            if (
                existing
                and str(existing.get('type', '')).casefold()
                == sec_type.casefold()
                == 'cycle'
            ):
                previous = existing['values']
                if len(values) <= 1 or (
                    len(previous) > 1 and set(values) <= set(previous)
                ):
                    existing['values'] = list(
                        dict.fromkeys([*previous, *values])
                    )
                    if (
                        not existing.get('key')
                        and raw_key
                        and not _is_mouse_only_key(raw_key)
                    ):
                        existing['key'] = raw_key
                    continue
                values = list(dict.fromkeys([*values, *previous]))
                if (
                    (not raw_key or _is_mouse_only_key(raw_key))
                    and existing.get('key')
                ):
                    raw_key = existing['key']

            entry = {
                'section': section.name,
                'key': raw_key,
                'type': sec_type,
                'condition': raw_cond,
                'values': values,
            }
            if label:
                entry['label'] = label
            elif existing and existing.get('label'):
                entry['label'] = existing['label']
            key_swaps[variable] = entry
    return key_swaps


def collect_float_key_swaps(
    sections: list[IniSection],
) -> dict[str, tuple[float, ...]]:
    """Collect float cycle domains from ``[Key*]`` sections and GUI sliders."""
    from studio.pipeline.efmi.panel_cycles import panel_float_domains

    float_swaps: dict[str, tuple[float, ...]] = {}
    for section in sections:
        if not section.name.casefold().startswith('key'):
            continue
        for variable in (key for key in section.kv if key.startswith('$')):
            floats = _parse_cycle_numbers(section.kv.get(variable, ''))
            if len(floats) >= 2 and any(not val.is_integer() for val in floats):
                deduped = tuple(dict.fromkeys(float(val) for val in floats))
                if len(deduped) >= 2:
                    float_swaps[variable] = deduped
    for variable, domain in panel_float_domains(sections).items():
        float_swaps.setdefault(variable, domain)
    return float_swaps


_COMMENTED_SECTION_RE = re.compile(r'^;\s*\[(Key[^\]]*)\]\s*$')
_COMMENTED_FIELD_RE = re.compile(
    r'^;\s*(condition|key|type|\$[\\\w]+)\s*=\s*(.*)$', re.IGNORECASE
)


def collect_commented_key_swaps(ini_path: Any) -> dict[str, dict[str, Any]]:
    """Collect ``[Key*]`` definitions that the author left commented out.

    Many EFMI mods ship their key bindings pre-commented (the RabbitFX panel owns
    the live controls) while the persisted ``$variable`` defaults in
    ``[Constants]`` still drive the mod.  EFF has no panel equivalent, so those
    switch domains and author keys are the only way to gate the variant draws;
    without them the whole variant set is dropped as unreachable.

    Returns:
        ``{variable: entry}`` for commented ``[Key*]`` sections.  Entries carry
        ``enabled=False`` so callers can report where the binding came from.
    """
    path = Path(ini_path)
    try:
        lines = path.read_text(encoding='utf-8-sig', errors='replace').splitlines()
    except OSError:
        return {}

    blocks: list[dict[str, str]] = []
    current: dict[str, str] | None = None
    for raw in lines:
        header = _COMMENTED_SECTION_RE.match(raw.strip())
        if header:
            current = {'__name__': header.group(1)}
            blocks.append(current)
            continue
        if current is None:
            continue
        if not raw.strip():
            continue
        if not raw.lstrip().startswith(';'):
            current = None
            continue
        field = _COMMENTED_FIELD_RE.match(raw.strip())
        if not field:
            continue
        current[field.group(1).strip().casefold()] = field.group(2).strip()

    collected: dict[str, dict[str, Any]] = {}
    for block in blocks:
        variables = [key for key in block if key.startswith('$')]
        if not variables:
            continue
        raw_cond = block.get('condition', '')
        if _is_constant_false_condition(raw_cond):
            continue
        raw_key = block.get('key', '')
        if not raw_key or _is_mouse_only_key(raw_key):
            continue
        sec_type = block.get('type', 'cycle')
        for variable in variables:
            floats = _parse_cycle_numbers(block[variable])
            if len(floats) < 2:
                continue
            if any(not val.is_integer() for val in floats):
                continue
            collected.setdefault(
                variable,
                {
                    'section': block['__name__'],
                    'key': raw_key,
                    'type': sec_type,
                    'condition': raw_cond,
                    'values': [int(val) for val in floats],
                    'enabled': False,
                },
            )
    return collected
