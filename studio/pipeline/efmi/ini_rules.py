"""EFF INI rule emission for EFMI material values, weather and dissolve.

A3 material-value rules are ``script_version=2`` bindings (``[Parameter*]`` +
``[Rule*]`` targeting ``Material*``); surface rules and mod-local spring
dissolve use ``script_version=3`` and upgrade ``[Mod] script_version`` only when
they are actually written.  ``type=logic`` global packs are emitted by separate
helpers and are never mixed into a character replacement Mod.
"""
from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from studio.core.effkeys import (
    allocate_switch_key,
    switch_control_id,
    validate_eff_key,
)
from studio.pipeline.efmi.material_decisions import MaterialParamRule, decode_material_decision
from studio.pipeline.efmi.material_values import MaterialValues

if TYPE_CHECKING:
    from studio.pipeline.adapters.cs_rules import CsControl, EmittedCsRule

__all__ = [
    'SurfaceRuleSpec',
    'apply_ini_rules',
    'build_logic_dissolve_ini',
    'emit_dissolve_spring_rules',
    'emit_interaction_pull_rules',
    'emit_logic_character_surface_sections',
    'emit_surface_rules',
    'detect_surface_rules',
    'upgrade_script_version',
]

_SECTION_RE = re.compile(r'^\[([^\]]+)\]\s*$')
_IDENT_RE = re.compile(r'[^A-Za-z0-9_]')
_VAR_RE = re.compile(r'\$[A-Za-z_][A-Za-z0-9_\\]*')


@dataclass(frozen=True)
class SurfaceRuleSpec:
    channel: str
    variable: str
    default: float = 0.0
    min_val: float = 0.0
    max_val: float = 1.0
    key: str = ''
    enabled_expr: str = 'true'
    target_parts: tuple[str, ...] = ()


def _parse_ini_sections(path: Path) -> tuple[list[str], dict[str, list[str]]]:
    lines = path.read_text(encoding='utf-8-sig').splitlines()
    order: list[str] = []
    sections: dict[str, list[str]] = {}
    current = ''
    preamble: list[str] = []
    for line in lines:
        match = _SECTION_RE.match(line)
        if match:
            current = match.group(1)
            if current not in sections:
                order.append(current)
                sections[current] = [line]
            else:
                sections[current].append(line)
            continue
        if current:
            sections[current].append(line)
        else:
            preamble.append(line)
    if preamble and '__preamble__' not in sections:
        order.insert(0, '__preamble__')
        sections['__preamble__'] = preamble
    return order, sections


def _write_ini_sections(path: Path, order: list[str], sections: dict[str, list[str]]) -> None:
    chunks: list[str] = []
    for name in order:
        body = [line for line in sections.get(name, [])]
        if not body:
            continue
        while body and not body[-1].strip():
            body.pop()
        chunks.append('\n'.join(body))
    path.write_text('\n\n'.join(chunks) + '\n', encoding='utf-8')


def _section_kv(lines: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in lines:
        if line.lstrip().startswith(('[', ';', '#')) or '=' not in line:
            continue
        key, value = line.split('=', 1)
        out.setdefault(key.strip(), value.strip())
    return out


def _existing_variables(sections: dict[str, list[str]]) -> set[str]:
    variables: set[str] = set()
    for name, lines in sections.items():
        kv = _section_kv(lines)
        if name == 'Constants':
            for key in kv:
                raw = key.split()[-1] if key.startswith('persist ') else key
                if raw.startswith('$'):
                    variables.add(raw.casefold())
        if name.startswith('Parameter') or name.startswith('Spring'):
            value = kv.get('variable', '')
            if value.startswith('$'):
                variables.add(value.casefold())
    return variables


def _existing_keys(sections: dict[str, list[str]]) -> set[str]:
    keys: set[str] = set()
    for name, lines in sections.items():
        if not name.startswith('Key'):
            continue
        key = _section_kv(lines).get('key', '')
        if key:
            keys.add(key.upper())
    return keys


def _safe_token(text: str) -> str:
    return _IDENT_RE.sub('_', text.lstrip('$').replace('\\', '_')).strip('_') or 'value'


def _section_for_variable(sections: dict[str, list[str]], variable: str) -> list[str] | None:
    target = variable.casefold()
    for name, lines in sections.items():
        if not name.startswith(('Parameter', 'Constant')):
            continue
        kv = _section_kv(lines)
        if name == 'Constants':
            for key in kv:
                raw = key.split()[-1] if key.startswith('persist ') else key
                if raw.casefold() == target:
                    return lines
        elif (kv.get('variable') or '').casefold() == target:
            return lines
    return None


def _source_to_eff_variable(
    source_variable: str,
    mod_root: Path,
    sections: dict[str, list[str]],
    parsed: Any = None,
) -> str:
    """Reuse a value-preserving exported switch, else make ``$efmi_*``."""
    # The Blender exporter publishes ``$switch_<sha256(namespace\\0variable)[:16]>``.
    # A float cycle is exported as an integer switch index (0..N-1), so it is
    # only reused when its default still equals the source variable's default.
    aliases = getattr(parsed, 'switch_aliases', None)
    if isinstance(aliases, dict):
        source_variable = aliases.get(source_variable.casefold(), source_variable)
    digest = switch_control_id(mod_root.name, source_variable)
    candidate = f'$switch_{digest}'
    existing = _existing_variables(sections)
    if candidate.casefold() in existing:
        reusable = True
        if parsed is not None:
            source_default = (getattr(parsed, 'defaults', {}) or {}).get(source_variable)
            param_lines = _section_for_variable(sections, candidate)
            param_kv = _section_kv(param_lines) if param_lines else {}
            if isinstance(source_default, (int, float)) and 'default' in param_kv:
                try:
                    param_default = float(param_kv['default'])
                except ValueError:
                    param_default = None
                if param_default is not None and not math.isclose(
                    float(source_default), param_default, rel_tol=1e-6, abs_tol=1e-6
                ):
                    reusable = False
        if reusable:
            return candidate
    base = '$efmi_' + _safe_token(source_variable).lower()
    if base.casefold() not in existing:
        return base
    index = 2
    while f'{base}_{index}'.casefold() in existing:
        index += 1
    return f'{base}_{index}'


def _append_section(order: list[str], sections: dict[str, list[str]], name: str, body: list[str]) -> None:
    order.append(name)
    sections[name] = [f'[{name}]', *body]


def _section_name_taken(sections: dict[str, list[str]], name: str) -> bool:
    return any(existing.casefold() == name.casefold() for existing in sections)


def _unique_name(sections: dict[str, list[str]], base: str) -> str:
    if not _section_name_taken(sections, base):
        return base
    index = 2
    while _section_name_taken(sections, f'{base}_{index}'):
        index += 1
    return f'{base}_{index}'


def upgrade_script_version(package_dir: Path, required: int) -> None:
    """Raise ``[Mod] script_version`` to at least ``required``."""
    path = Path(package_dir) / 'mod.ini'
    if not path.is_file():
        return
    order, sections = _parse_ini_sections(path)
    mod_lines = sections.get('Mod')
    if not mod_lines:
        return
    current = int(_section_kv(mod_lines).get('script_version', '0') or 0)
    if current >= required:
        return
    replaced = False
    for index, line in enumerate(mod_lines):
        if line.strip().startswith('script_version='):
            mod_lines[index] = f'script_version={required}'
            replaced = True
            break
    if not replaced:
        mod_lines.append(f'script_version={required}')
    _write_ini_sections(path, order, sections)


def upgrade_script_version_text(text: str, required: int) -> str:
    lines = text.splitlines()
    current = 0
    in_mod = False
    for index, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith('['):
            in_mod = stripped.casefold() == '[mod]'
            continue
        if in_mod and stripped.startswith('script_version='):
            try:
                current = int(stripped.split('=', 1)[1].strip())
            except ValueError:
                current = 0
            if current < required:
                lines[index] = f'script_version={required}'
            return '\n'.join(lines) + ('\n' if text.endswith('\n') else '')
    return text


_HEX_RE = re.compile(r'^[0-9a-fA-F]{40}$')


def _key_chord(raw: str, used: set[str]) -> str:
    if not raw:
        return ''
    if _HEX_RE.fullmatch(raw.strip()):
        raw = raw.strip()
    try:
        normalized = validate_eff_key(raw)
    except Exception:
        normalized = None
    if normalized and normalized.upper() not in used:
        used.add(normalized.upper())
        return normalized
    try:
        return allocate_switch_key(raw, used, validate_eff_key)
    except Exception:
        return ''


def _parameter_body(
    variable: str,
    *,
    default: float,
    min_val: float,
    max_val: float,
    label: str,
    is_bool: bool = False,
    is_int: bool = False,
    ui_type: str = 'slider',
    persist: bool = True,
) -> list[str]:
    if is_bool:
        body = [
            f'variable={variable}',
            'type=bool',
            f"default={'true' if default else 'false'}",
            f'persist={"true" if persist else "false"}',
            'public=true',
            f'label={label}',
        ]
        return body
    body = [
        f'variable={variable}',
        f'type={"int" if is_int else "float"}',
        f'default={default:g}',
        f'min={min_val:g}',
        f'max={max_val:g}',
        f'persist={"true" if persist else "false"}',
        'public=true',
        f'label={label}',
    ]
    if ui_type:
        body.append(f'ui.type={ui_type}')
    return body


def _ensure_material_controls_group(
    order: list[str],
    sections: dict[str, list[str]],
) -> str:
    for existing in sections:
        if existing.casefold() == 'uiefmimaterialcontrols':
            return existing
    name = _unique_name(sections, 'UIEfmiMaterialControls')
    _append_section(order, sections, name, [
        'type=group',
        'label=Material Controls',
        'expanded=true',
    ])
    return name


def _ui_child(
    order: list[str],
    sections: dict[str, list[str]],
    parent: str,
    name_base: str,
    variable: str,
    label: str,
    *,
    is_bool: bool = False,
    order_index: int = 0,
) -> None:
    name = _unique_name(sections, name_base)
    _append_section(order, sections, name, [
        'type=checkbox' if is_bool else 'type=slider',
        f'parent={parent}',
        f'variable={variable}',
        f'order={order_index}',
        f'label={label}',
    ])


def detect_surface_rules(parsed: Any) -> list[SurfaceRuleSpec]:
    """Find persistent EFMI weather controls (wetness / snow / rain)."""
    defaults = dict(getattr(parsed, 'defaults', {}) or {})
    key_swaps = dict(getattr(parsed, 'key_swaps', {}) or {})
    rules: list[SurfaceRuleSpec] = []
    for variable, raw_default in sorted(defaults.items()):
        tail = str(variable).lstrip('$').rsplit('\\', 1)[-1].casefold()
        channel = ''
        for name in ('wetness', 'snow', 'rain'):
            if tail == name or tail.startswith((f'{name}_', f'character_{name}')):
                channel = name
                break
        if not channel and tail in ('wet', 'wet_intensity'):
            channel = 'wetness'
        if not channel:
            continue
        if not isinstance(raw_default, (int, float)) or not math.isfinite(float(raw_default)):
            continue
        info = key_swaps.get(variable) or {}
        values = [
            float(v) for v in (info.get('values') or ())
            if isinstance(v, (int, float)) and math.isfinite(float(v))
        ]
        low_v = min([0.0, *values, float(raw_default)])
        high_v = max([1.0, *values, float(raw_default)])
        rules.append(SurfaceRuleSpec(
            channel=channel,
            variable=str(variable),
            default=float(raw_default),
            min_val=low_v,
            max_val=high_v,
            key=str(info.get('key') or ''),
        ))
    return rules


def emit_logic_character_surface_sections(
    channel: str,
    variable: str = '$efmi_wetness',
    *,
    enabled_variable: str = '$efmi_weather_override',
) -> str:
    """Return a valid standalone ``type=logic`` surface pack (never a character Mod)."""
    if channel not in ('wetness', 'snow', 'rain'):
        raise ValueError(f'unsupported surface channel: {channel}')
    token = channel.capitalize()
    sections = [
        '[Mod]',
        'format=3',
        f'id=EfmiSurface{token}',
        'type=logic',
        'controls=ini',
        'script_version=2',
        '',
        f'[Parameter{token}]',
        f'variable={variable}',
        'type=float',
        'default=0',
        'min=0',
        'max=1',
        'persist=true',
        'public=true',
        f'label={token}',
        'ui.type=slider',
        '',
        '[ParameterWeatherOverride]',
        f'variable={enabled_variable}',
        'type=bool',
        'default=false',
        'persist=true',
        'public=true',
        'label=Weather override',
    ]
    if channel in ('wetness', 'snow'):
        sections += [
            '',
            f'[CharacterSurface{token}]',
            f'channel={channel}',
            f'enabled={enabled_variable}',
            f'value={variable}',
            'priority=0',
        ]
    sections += [
        '',
        f'[RuleCharacter{token}]',
        'scope=global',
        'target=game.character.renderers',
        f'when={enabled_variable} && {variable} > 0',
        f'do=target.per_draw.character_{channel} = {variable}',
    ]
    return '\n'.join(sections) + '\n'


def emit_surface_rules(
    package_dir: Path,
    rules: list[SurfaceRuleSpec],
    *,
    parsed: Any = None,
    mod_root: Path | None = None,
) -> dict[str, Any]:
    """Append mod-local ``per_draw.character_*`` rules (``script_version=3``)."""
    path = Path(package_dir) / 'mod.ini'
    if not path.is_file() or not rules:
        return {'parameters': [], 'rules': []}
    order, sections = _parse_ini_sections(path)
    used_vars = _existing_variables(sections)
    initial_vars = set(used_vars)
    used_keys = _existing_keys(sections)
    part_ids = [name for name in order if name.startswith('Part')]
    if not part_ids:
        return {'parameters': [], 'rules': []}
    source_root = Path(mod_root) if mod_root is not None else Path(package_dir)
    emitted_vars: list[str] = []
    emitted_rules: list[str] = []
    ui_group: str | None = None
    ui_order = 0
    for spec in rules:
        eff_var = _source_to_eff_variable(spec.variable, source_root, sections, parsed)
        used_vars.add(eff_var.casefold())
        label = spec.channel.capitalize()
        param_name = _unique_name(sections, f'ParameterEfmi{label}')
        _append_section(order, sections, param_name, _parameter_body(
            eff_var,
            default=spec.default,
            min_val=spec.min_val,
            max_val=spec.max_val,
            label=label,
        ))
        emitted_vars.append(eff_var)
        if ui_group is None:
            ui_group = _ensure_material_controls_group(order, sections)
        _ui_child(
            order, sections, ui_group,
            f'UIEfmiParam_{_safe_token(spec.variable)}', eff_var, label,
            order_index=ui_order,
        )
        ui_order += 1
        if spec.key:
            chord = _key_chord(spec.key, used_keys)
            if chord:
                key_name = _unique_name(sections, f'KeyEfmi{label}')
                other = (
                    spec.min_val if spec.default >= spec.max_val else spec.max_val
                )
                if math.isclose(other, spec.default):
                    other = spec.default + 1.0
                _append_section(order, sections, key_name, [
                    f'key={chord}',
                    'type=cycle',
                    f'label={label}',
                    f'{eff_var}={spec.default:g},{other:g}',
                ])
        condition = eff_var if spec.channel in ('wetness', 'snow', 'rain') else eff_var
        when = f'{condition} > 0'
        if spec.enabled_expr and spec.enabled_expr not in ('true', '1'):
            when = f'({spec.enabled_expr}) && {when}'
        targets = spec.target_parts or tuple(part_ids)
        for part_id in targets:
            if part_id not in sections:
                continue
            rule_name = _unique_name(
                sections, f'RuleEfmiSurface{label}_{part_id}'
            )
            _append_section(order, sections, rule_name, [
                f'target={part_id}',
                f'when={when}',
                f'do=target.per_draw.character_{spec.channel} = {eff_var}',
            ])
            emitted_rules.append(rule_name)
    _write_ini_sections(path, order, sections)
    if emitted_rules:
        upgrade_script_version(package_dir, 3)
    return {'parameters': emitted_vars, 'rules': emitted_rules}


def emit_dissolve_spring_rules(
    package_dir: Path,
    *,
    parts: list[str] | None = None,
    stiffness: float = 45.0,
    damping: float = 13.5,
) -> dict[str, Any]:
    """Append mod-local ``script_version=3`` spring + dissolve rules.

    ``parts`` defaults to every Part; a caller may pass only controlled
    ``HGRP/CharacterNPR*`` parts.  The Part's ``visible=`` becomes the spring's
    start condition so the Part shows at transition begin and hides at its end.
    """
    path = Path(package_dir) / 'mod.ini'
    if not path.is_file():
        return {'springs': [], 'rules': []}
    order, sections = _parse_ini_sections(path)
    targets = list(parts) if parts is not None else [n for n in order if n.startswith('Part')]
    emitted_springs: list[str] = []
    emitted_rules: list[str] = []
    for part_id in targets:
        if part_id not in sections:
            continue
        kv = _section_kv(sections[part_id])
        old_visible = kv.get('visible', '1') or '1'
        # A slider endpoint swaps independently skinned meshes. A delayed
        # dissolve would leave both Parts active across that exact boundary.
        if '$efmi_shape_' in old_visible:
            continue
        token = _safe_token(part_id)
        spring_var = f'$efmi_dissolve_{token.lower()}'
        spring_name = _unique_name(sections, f'SpringEfmiDissolve_{token}')
        _append_section(order, sections, spring_name, [
            f'variable={spring_var}',
            f'input=({old_visible})',
            f'stiffness={stiffness:g}',
            f'damping={damping:g}',
            'default=1',
            'min=0',
            'max=1',
            'public=false',
        ])
        rule_name = _unique_name(sections, f'RuleEfmiDissolve_{token}')
        _append_section(order, sections, rule_name, [
            f'target={part_id}',
            f'when={spring_var} > 0.001 && {spring_var} < 0.999',
            'do=',
            '    target.material.keyword.VFX_CHARACTER_DISSOLVE = true',
            '    target.material.float._UseDissolve = 1',
            f'    target.material.float._DissolveScheduleOffset = 1 - {spring_var}',
            '    target.material.float._DissolveEdgeSharp = 1',
            '    target.material.float._DissolveEmissiveEdge = 0.08',
        ])
        # Part shows immediately at transition start and stays visible while
        # the spring decays to 0 so the hide dissolve transition actually plays.
        body = sections[part_id]
        new_visible = f'({old_visible}) || {spring_var} > 0.001'
        updated = False
        for index, line in enumerate(body):
            if line.strip().startswith('visible='):
                body[index] = f'visible={new_visible}'
                updated = True
                break
        if not updated:
            body.append(f'visible={new_visible}')
        emitted_springs.append(spring_name)
        emitted_rules.append(rule_name)
    _write_ini_sections(path, order, sections)
    if emitted_springs:
        upgrade_script_version(package_dir, 3)
    return {'springs': emitted_springs, 'rules': emitted_rules}


def build_logic_dissolve_ini(
    *,
    mod_id: str = 'EfmiOutfitDissolve',
    dissolve_texture: str = (
        'game:assets/beyond/arts/effects/commonassets/arts/'
        't_texture/mask/science/t_fx_flow_144_m.png'
    ),
    seconds: float = 0.88,
) -> str:
    """Return a standalone ``type=logic`` dissolve pack (``script_version=2``)."""
    seconds = max(0.05, min(2.0, float(seconds)))
    if not dissolve_texture.startswith('game:assets/'):
        dissolve_texture = 'game:assets/' + dissolve_texture.lstrip('/')
    return '\n'.join([
        '[Mod]',
        'format=3',
        f'id={mod_id}',
        'type=logic',
        'controls=ini',
        'script_version=2',
        '',
        '[ParameterDissolveEnabled]',
        'variable=$dissolve_enabled',
        'type=bool',
        'default=true',
        'persist=true',
        'public=true',
        'label=Outfit dissolve',
        '',
        '[RuleOutfitDissolve]',
        'scope=global',
        'on=part.visibility.changed',
        'target=event.part.material_slots',
        'enabled=$dissolve_enabled',
        'when=',
        '    event.source == "keyboard" && (',
        '        target.shader == "HGRP/CharacterNPR" ||',
        '        target.shader == "HGRP/CharacterNPR_Skin" ||',
        '        target.shader == "HGRP/CharacterNPR_VFX" ||',
        '        target.shader == "HGRP/CharacterNPR_Hair"',
        '    )',
        'do=transition TransitionOutfit',
        '',
        '[TransitionOutfit]',
        f'seconds={seconds:g}',
        'show=begin',
        'hide=end',
        'keyword.VFX_CHARACTER_DISSOLVE=true',
        f'texture._DissolveTex={dissolve_texture}',
        'progress=_DissolveScheduleOffset',
        'visible=0.75',
        'hidden=0.75',
        'float._UseCutOff=1',
        'float._UseDissolve=0.02',
        'float._DissolveEdgeSharp=1',
        'float._DissolveEmissiveEdge=0.08',
        'color._DissolveEmissiveColor=0, 35, 115, 1',
        'sweep.position=_CutOffPosY',
        'sweep.direction=_CutOffDirection',
        'sweep.space=world',
        'sweep.axis=0, -1, 0',
        'sweep.padding=0.05',
    ]) + '\n'


def _resolve_material_id(
    exported_name: str,
    material_ids: dict[str, str],
    remap: dict[str, str],
    sections: dict[str, list[str]],
) -> str | None:
    mid = material_ids.get(exported_name) or material_ids.get(exported_name.casefold())
    if not mid:
        return None
    seen: set[str] = set()
    while mid not in sections and mid in remap and mid not in seen:
        seen.add(mid)
        mid = remap[mid]
    return mid if mid in sections else None


def _existing_material_properties(
    sections: dict[str, list[str]],
) -> dict[str, set[str]]:
    claimed: dict[str, set[str]] = {}
    for name, lines in sections.items():
        if not name.startswith('Rule'):
            continue
        target = (_section_kv(lines).get('target') or '').strip()
        if not target:
            continue
        text = '\n'.join(lines)
        for match in re.finditer(
            r'target\.(?:material\.)?(float|color|vector|keyword)\.'
            r'([A-Za-z0-9_]+)(?:\.([rgbaxyzw]))?',
            text,
        ):
            component = match.group(3) or ''
            prop = f'{match.group(1)}.{match.group(2)}'
            if component:
                prop += f'.{component}'
            claimed.setdefault(target, set()).add(prop)
    return claimed


def emit_interaction_pull_rules(
    package_dir: Path,
    interaction_report: dict[str, Any] | None,
    official_bone_paths: list[str] | tuple[str, ...] | None = None,
) -> dict[str, Any]:
    """Emit EFF v2.0.32+ ``script_version=3`` ``[Interact*]`` + ``do=pull`` rules.

    Maps detected EFMI 3D mouse drag INIs (e.g. ``ChestDrag.ini``) onto native
    ``scope=mod`` ``[Interact*]`` handles and ``target=game.character.bone_pose``
    ``do=pull`` rules when dedicated left/right bones exist on the character's
    official skeleton.  Regions without dedicated bones (e.g. ``HipDrag.ini`` on
    characters without buttock bones) remain unmapped and are explicitly noted.
    """
    from studio.pipeline.efmi.interactions import match_interaction_bones

    path = Path(package_dir) / 'mod.ini'
    if not path.is_file() or not interaction_report:
        return {'interacts': [], 'rules': [], 'parameters': []}
    bones = list(official_bone_paths or ())
    if not bones:
        return {'interacts': [], 'rules': [], 'parameters': []}

    order, sections = _parse_ini_sections(path)
    used_vars = _existing_variables(sections)
    emitted_interacts: list[str] = []
    emitted_rules: list[str] = []
    emitted_params: list[str] = []
    emitted_regions: set[str] = set()
    ui_group = 'UIEfmiInteractionControls'
    ui_order = 0
    modified = False

    for item in interaction_report.get('interactions') or ():
        if not isinstance(item, dict) or item.get('kind') != '3d_mouse_drag_compute':
            continue
        region = str(item.get('region') or 'unknown')
        matched = match_interaction_bones(region, bones)
        if not matched:
            item['mapped'] = False
            item['mapped_note'] = (
                f'no dedicated {region} bones found in official skeleton; '
                f'per-vertex soft-body drag omitted'
            )
            continue
        if region in emitted_regions:
            item['mapped'] = True
            continue
        emitted_regions.add(region)
        region_title = region.capitalize()

        en_var = f'$efmi_{region}_drag_enabled'
        w_var = f'$efmi_{region}_drag_weight'
        if en_var.casefold() not in used_vars:
            used_vars.add(en_var.casefold())
            p_en = _unique_name(sections, f'ParameterEfmi_{region}_drag_enabled')
            _append_section(order, sections, p_en, [
                f'variable={en_var}',
                'type=bool',
                'default=true',
                'persist=true',
                'public=true',
                f'label={region_title} Drag',
            ])
            emitted_params.append(p_en)
        if w_var.casefold() not in used_vars:
            used_vars.add(w_var.casefold())
            p_w = _unique_name(sections, f'ParameterEfmi_{region}_drag_weight')
            _append_section(order, sections, p_w, [
                f'variable={w_var}',
                'type=float',
                'default=1',
                'min=0',
                'max=1',
                'persist=true',
                'public=true',
                f'label={region_title} Drag Strength',
            ])
            emitted_params.append(p_w)

        if ui_group not in sections:
            _append_section(order, sections, ui_group, [
                'type=group',
                'label=3D Interactions',
                'expanded=true',
            ])
        ui_en = _unique_name(sections, f'UIEfmiParam_{region}_drag_enabled')
        _append_section(order, sections, ui_en, [
            'type=checkbox',
            f'parent={ui_group}',
            f'variable={en_var}',
            f'order={ui_order}',
            f'label={region_title} Drag',
        ])
        ui_order += 1
        ui_w = _unique_name(sections, f'UIEfmiParam_{region}_drag_weight')
        _append_section(order, sections, ui_w, [
            'type=slider',
            f'parent={ui_group}',
            f'variable={w_var}',
            f'order={ui_order}',
            f'label={region_title} Drag Strength',
        ])
        ui_order += 1

        stiffness = float((item.get('spring_params') or {}).get('stiffness') or 140.0)
        damping = float((item.get('spring_params') or {}).get('damping') or 16.0)
        stiffness = max(20.0, min(500.0, stiffness))
        damping = max(4.0, min(80.0, damping))

        item_interacts: list[str] = []
        item_rules: list[str] = []
        for side, bone_path in matched:
            leaf = bone_path.rsplit('/', 1)[-1]
            parent_leaf = bone_path.rsplit('/', 2)[-2] if '/' in bone_path else ''
            match_sel = f'**/{parent_leaf}/{leaf}' if parent_leaf else leaf
            interact_sec = _unique_name(sections, f'InteractEfmi{region_title}{side}')
            interact_short = interact_sec[len('Interact'):]
            _append_section(order, sections, interact_sec, [
                'scope=mod',
                f'bone={leaf}',
                'radius=0.075',
                'button=left',
                'cursor_mode=cursor',
                'allow_in=world, ui',
                'block_over_ui=false',
                'max_hit_distance=8.0',
                'capture=drag',
                'drag_space=actor',
                'max_distance=0.10',
                f'spring_stiffness={stiffness:g}',
                f'spring_damping={damping:g}',
                f'enabled={en_var}',
                'when=!game.in_combat',
            ])
            emitted_interacts.append(interact_sec)
            item_interacts.append(interact_sec)

            rule_sec = _unique_name(sections, f'RuleEfmiPull{region_title}{side}')
            _append_section(order, sections, rule_sec, [
                'scope=mod',
                'target=game.character.bone_pose',
                f'match.target={match_sel}',
                'phase=post_cloth',
                'pull.mode=both',
                'pull.max_angle=25',
                'pull.max_translate=0.04',
                f'when={en_var}',
                f'do=pull interact.{interact_short} weight=clamp({w_var}, 0, 1)',
            ])
            emitted_rules.append(rule_sec)
            item_rules.append(rule_sec)
            modified = True

        item['mapped'] = True
        item['mappable'] = True
        item['mapped_bones'] = [b for _s, b in matched]
        item['emitted_interacts'] = item_interacts
        item['emitted_rules'] = item_rules

    if modified:
        _write_ini_sections(path, order, sections)
    return {
        'interacts': emitted_interacts,
        'rules': emitted_rules,
        'parameters': emitted_params,
    }


def apply_ini_rules(
    package_dir: Path,
    *,
    mod_root: Path | None,
    material_reports: list[dict[str, Any]],
    material_ids: dict[str, str],
    dedupe_reports: dict[str, Any] | None = None,
    parsed: Any = None,
    switch_info: list[dict[str, Any]] | None = None,
    surface_rules: list[SurfaceRuleSpec] | None = None,
    synthesize_rain_controls: bool = False,
    dissolve_transitions: bool = False,
    interaction_report: dict[str, Any] | None = None,
    official_bone_paths: list[str] | tuple[str, ...] | None = None,
    emitted_cs_sliders: dict[tuple[tuple[int, int], MaterialParamRule], EmittedCsRule] | None = None,
    cs_slider_candidates: dict[tuple[tuple[int, int], MaterialParamRule], CsControl] | None = None,
    official_package: Path | None = None,
    source_controls: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Write all generated INI rules into an exported package.

    Runs after ``resource_dedupe`` so every target Material/Part id is final.
    Pure A3 material-value rules keep ``script_version=2``; only v3 syntax
    raises the package to 3.
    """
    path = Path(package_dir) / 'mod.ini'
    if not path.is_file():
        return {'rules': [], 'parameters': [], 'variables': {}, 'script_version': 0}
    order, sections = _parse_ini_sections(path)
    remap: dict[str, str] = {}
    if dedupe_reports:
        for key in ('material', 'materials'):
            value = dedupe_reports.get(key)
            if isinstance(value, dict):
                remap.update(value.get('remapped') or {})
            elif isinstance(value, list):
                for item in value:
                    if isinstance(item, dict):
                        remap.update(item.get('remapped') or {})
        remap.update(dedupe_reports.get('material_remapped') or {})
    used_vars = _existing_variables(sections)
    initial_vars = set(used_vars)
    used_keys = _existing_keys(sections)
    source_root = Path(mod_root) if mod_root is not None else Path(package_dir)
    var_map: dict[str, str] = dict(source_controls or {})
    param_variables: set[str] = set(var_map.values())
    slider_variables: set[str] = set(var_map.values())
    emitted_rules: list[str] = []
    emitted_params: list[str] = []
    modified = False
    ui_group: str | None = None
    ui_order = 0
    claimed_props = _existing_material_properties(sections)
    material_values = MaterialValues(Path(package_dir), official_package)
    if emitted_cs_sliders is not None:
        from studio.pipeline.adapters.cs_rules import EmittedCsRule

    # EFF queues ExternalValue before testing Parameter.exposed. Publish only
    # generated, surviving Key cycles, not author-private or derived parameters.
    if switch_info:
        generated = {'$switch_' + switch_control_id(source_root.name, sw['variable']) for sw in switch_info}
        live = set()
        for name, lines in sections.items():
            if name.startswith('Key'):
                binding = _section_kv(lines)
                if binding.get('type', 'cycle') == 'cycle':
                    live.update(generated.intersection(binding))
        for name, lines in sections.items():
            if name.startswith('Parameter_switch_'):
                param = _section_kv(lines)
                if param.get('variable') in live and 'public' not in param and 'value' not in param:
                    lines.append('public=true')
                    modified = True

    def map_variable(source_var: str) -> str:
        folded = source_var.casefold()
        if folded in var_map:
            return var_map[folded]
        # A local native shape control can also be named by the mod's namespace.
        tail = '$' + folded.rsplit('\\', 1)[-1] if '\\' in folded else folded
        if source_controls and tail in source_controls:
            var_map[folded] = source_controls[tail]
            return var_map[folded]
        eff = _source_to_eff_variable(source_var, source_root, sections, parsed)
        used_vars.add(eff.casefold())
        var_map[folded] = eff
        var_map[eff.casefold()] = eff
        return eff

    def ensure_parameter(
        source_var: str,
        *,
        default: float,
        min_val: float,
        max_val: float,
        label: str,
        is_bool: bool = False,
        is_int: bool = False,
        key_raw: str = '',
        ui_type: str = 'slider',
        cycle_values: tuple[int, ...] = (),
    ) -> str:
        nonlocal modified, ui_group, ui_order
        eff = map_variable(source_var)
        if eff.casefold() in param_variables:
            return eff
        param_variables.add(eff.casefold())
        if eff.casefold() in initial_vars:
            # The exporter already declared this variable (for example the
            # source switch became ``$switch_<hash>``).  EFF's C++ UI validator
            # (``eiem_control_program.h:3787``) requires any Parameter bound to
            # a slider/number/checkbox/dropdown widget to be ``public=true``,
            # and ``EFF_Blender`` omits ``public=true`` on ``[Parameter_switch_*]``.
            param_sec_name = None
            for sec_name, sec_lines in sections.items():
                if not sec_name.startswith(('Parameter', 'Spring')):
                    continue
                if _section_kv(sec_lines).get('variable', '').casefold() == eff.casefold():
                    param_sec_name = sec_name
                    break
            if param_sec_name is not None:
                sec_lines = sections[param_sec_name]
                sec_kv = _section_kv(sec_lines)
                if sec_kv.get('public', '').strip().lower() not in ('true', '1'):
                    replaced_pub = False
                    for idx, raw_ln in enumerate(sec_lines):
                        if raw_ln.strip().startswith('public='):
                            sec_lines[idx] = 'public=true'
                            replaced_pub = True
                            break
                    if not replaced_pub:
                        sec_lines.append('public=true')
                    modified = True
                actual_type = sec_kv.get('type', 'float').strip().lower()
                if param_sec_name.startswith('Parameter') and actual_type == 'float':
                    slider_variables.add(eff)
                if ui_group is None:
                    ui_group = _ensure_material_controls_group(order, sections)
                _ui_child(
                    order, sections, ui_group,
                    f'UIEfmiParam_{_safe_token(source_var)}', eff, label,
                    is_bool=is_bool and actual_type == 'bool', order_index=ui_order,
                )
                ui_order += 1
            return eff
        modified = True
        param_name = _unique_name(sections, f'ParameterEfmi_{_safe_token(source_var)}')
        _append_section(order, sections, param_name, _parameter_body(
            eff,
            default=default,
            min_val=min_val,
            max_val=max_val,
            label=label,
            is_bool=is_bool,
            is_int=is_int,
            ui_type=ui_type,
        ))
        emitted_params.append(param_name)
        if not is_bool and not is_int and ui_type == 'slider':
            slider_variables.add(eff)
        key = key_raw
        if not key and parsed is not None:
            info = (getattr(parsed, 'key_swaps', {}) or {}).get(source_var)
            if isinstance(info, dict):
                key = str(info.get('key') or '')
        if key:
            chord = _key_chord(key, used_keys)
            if chord:
                key_name = _unique_name(sections, f'KeyEfmi_{_safe_token(source_var)}')
                if cycle_values:
                    vals = ','.join(map(str, cycle_values))
                elif is_bool:
                    # EFF ``[Key*]`` cycle parser (``eiem_author_controls_ini.h:145``)
                    # parses every cycle value with ``Number()``, never ``true/false``.
                    vals = '0,1'
                elif is_int or (isinstance(default, float) and default.is_integer() and min_val == 0 and max_val == 1):
                    vals = f'{default:g},{1 - default:g}' if max_val <= 1 else f'{default:g},{max_val:g}'
                else:
                    vals = f'{default:g},{max_val:g}'
                _append_section(order, sections, key_name, [
                    f'key={chord}',
                    'type=cycle',
                    f'label={label}',
                    f'{eff}={vals}',
                ])
        if ui_group is None:
            ui_group = _ensure_material_controls_group(order, sections)
        _ui_child(
            order, sections, ui_group,
            f'UIEfmiParam_{_safe_token(source_var)}', eff, label,
            is_bool=is_bool, order_index=ui_order,
        )
        ui_order += 1
        return eff

    def claim(target: str, prop: str) -> bool:
        claimed = claimed_props.setdefault(target, set())
        if prop in claimed:
            return False
        claimed.add(prop)
        return True

    # Material decisions travel from the exporter with each material report.
    # The assignment table predates colour splits. When final links are
    # present, only a verified polygon material may receive a glow writer.
    # A remap can merge equivalent clones; differing controllers are not
    # interchangeable, even when their baked default brightness matches.
    glow_rules: dict[str, str] = {}
    glow_links: dict[str, Any] = {}
    final_links = any('glow_target' in row or 'object' in row for row in material_reports or ())
    if final_links and any(row.get('glow_target') for row in material_reports):
        used = {_section_kv(body).get('material') for name, body in sections.items() if name.startswith('Part')}
        texture_hashes: dict[Path, bytes] = {}

        def texture_digest(filename: Path) -> bytes | None:
            if filename not in texture_hashes:
                if not filename.is_file():
                    return None
                with filename.open('rb') as stream:
                    texture_hashes[filename] = hashlib.file_digest(stream, 'sha256').digest()
            return texture_hashes[filename]

        for row in material_reports:
            link = row.get('glow_target')
            if not link:
                continue
            mid = _resolve_material_id(row['exported_material'], material_ids, remap, sections)
            if not mid or mid not in used or link['state'] == 'missing':
                continue
            active = link['state'] == 'active'
            if material_values.scalar(mid, sections[mid], '_UseEmission') != int(active):
                continue
            if active:
                tex = _section_kv(sections[mid]).get('texture._EmissionMap')
                rel = _section_kv(sections.get(tex, [])).get('dds')
                if not rel:
                    continue
                dds = (path.parent / rel.replace('\\', '/')).resolve()
                if not dds.is_relative_to(path.parent.resolve()) or not (digest := texture_digest(dds)):
                    continue
                if texture_digest(Path(link['path'])) != digest:
                    continue
                if any(material_values.scalar(mid, sections[mid], '_EmissionColor', component) != 1
                       for component in 'rgb'):
                    continue
                controller = decode_material_decision(row['material_decision']).emission
                brightness = material_values.scalar(mid, sections[mid], '_EmissionBrightness')
                if brightness is None or (controller.brightness is not None and not math.isclose(
                    brightness, controller.brightness, rel_tol=1e-5, abs_tol=1e-7,
                )):
                    continue
                if controller.variable in link['box']:
                    # A brightness rule and its colour Parts must listen to
                    # the same switch, never two unrelated copies of it.
                    switch = '$switch_' + switch_control_id(source_root.name, controller.variable)
                    if _source_to_eff_variable(controller.variable, source_root, sections, parsed) != switch:
                        continue
                if glow_links.setdefault(mid, controller) != controller:
                    glow_links[mid] = None
            link['target'] = mid
    param_seen: set[tuple[str, str, str]] = set()
    for report in material_reports or ():
        raw_decision = report.get('material_decision')
        if not raw_decision:
            continue
        decision = decode_material_decision(raw_decision)
        if decision is None:
            continue
        exported_name = str(report.get('exported_material') or '')
        target_id = _resolve_material_id(exported_name, material_ids, remap, sections)
        if not target_id:
            continue
        emission = decision.emission
        link = report.get('glow_target')
        if emission and not final_links and not _section_kv(sections[target_id]).get('texture._EmissionMap'):
            emission = None
        if emission and final_links and not (
            link and link.get('target') == target_id and link['state'] == 'active'
            and glow_links.get(target_id) == emission
        ):
            emission = None
        if emission and emission.variable and emission.kind in ('toggle', 'slider'):
            prop = 'float._EmissionBrightness'
            if target_id not in glow_rules and claim(target_id, prop):
                toggle = emission.kind == 'toggle'
                defaults = getattr(parsed, 'defaults', {}) or {}
                default = float(defaults.get(emission.variable, emission.on_value or 0))
                eff = ensure_parameter(
                    emission.variable, default=default,
                    min_val=0 if toggle else float(emission.min_value or 0),
                    max_val=1 if toggle else float(emission.max_value if emission.max_value is not None else 100),
                    label='Glow' if toggle else 'Emission Brightness', is_int=toggle,
                )
                if toggle:
                    body = [
                        'do=',
                        f'    if {eff} == {float(emission.on_value or 0):g}',
                        f'        target.float._EmissionBrightness = {float(emission.brightness or 0):g}',
                        '    else',
                        f'        target.float._EmissionBrightness = {float(emission.off_brightness or 0):g}',
                        '    endif',
                    ]
                else:
                    body = [f'do=target.float._EmissionBrightness = max(0, {eff})']
                rule_name = _unique_name(sections, f'RuleEfmiEmission_{target_id}')
                _append_section(order, sections, rule_name, [f'target={target_id}', *body])
                emitted_rules.append(rule_name)
                glow_rules[target_id] = rule_name
                modified = True
            if link and target_id in glow_rules:
                link['rule'] = glow_rules[target_id]
        for rule in decision.param_rules:
            prop_key = f'{rule.prop_kind}.{rule.target_prop}' + (
                f'.{rule.component}' if rule.component else ''
            )
            owner = f'param:{rule.target_prop}'
            writer = decision.kind_sources.get(f'{owner}.{rule.component}', decision.kind_sources.get(owner))
            is_cs = writer == 'cs_material_controls'
            cs = None
            if is_cs and cs_slider_candidates is not None:
                cs = cs_slider_candidates.get((decision.key, rule))
                if cs is None:
                    continue  # disabled or changed since reconstruction
            native = cs if cs and cs.binding.profile else None
            if not native and not rule.expr:
                continue  # a preset needs its complete verified branch table
            if cs and prop_key in claimed_props.get(target_id, ()):
                continue
            if native:
                base_value = material_values.scalar(target_id, sections[target_id], rule.target_prop, rule.component)
                if base_value is None:
                    continue  # no evidence for this specific donor property
            preset = bool(native and native.binding.presets)
            eff = map_variable(rule.variable) if rule.variable else ''
            if rule.variable:
                eff = ensure_parameter(
                    rule.variable,
                    default=float(rule.default if rule.default is not None else 0),
                    min_val=float(rule.min_val if rule.min_val is not None else 0),
                    max_val=float(rule.max_val if rule.max_val is not None else 1),
                    label=rule.ui_label or rule.target_prop.lstrip('_'),
                    is_bool=rule.is_bool,
                    key_raw=rule.key_raw,
                    is_int=preset,
                    cycle_values=tuple(range(int(rule.min_val), int(rule.max_val) + 1)) if preset else (),
                )
            expr = rule.expr
            if rule.variable and eff and not native:
                # Replace the source variable token (word boundary) with the
                # exported variable name.
                expr = re.sub(
                    re.escape(rule.variable) + r'(?![\w\\])',
                    lambda _m: eff,
                    expr,
                )
            key = (target_id, eff, prop_key)
            if key in param_seen or not claim(target_id, prop_key):
                continue
            param_seen.add(key)
            modified = True
            target_path = f'target.{rule.prop_kind}.{rule.target_prop}'
            if rule.component:
                target_path += f'.{rule.component}'
            rule_name = _unique_name(sections, f'RuleEfmiParam_{target_id}')
            if native:
                body, description = native.render(target_path, base_value, eff, ensure_parameter)
            else:
                body, description = [f'do={target_path} = {expr}'], ''
            _append_section(order, sections, rule_name, [f'target={target_id}', *body])
            emitted_rules.append(rule_name)
            # A parameter alone is not proof: an earlier writer may own this
            # target after material deduplication. Record only the winning rule.
            if (emitted_cs_sliders is not None and is_cs and (eff in slider_variables or preset)
                    and any(eff in _VAR_RE.findall(line) for line in body)):
                emitted_cs_sliders[decision.key, rule] = EmittedCsRule(eff, description)

    if modified:
        _write_ini_sections(path, order, sections)
    surface_report = {'parameters': [], 'rules': []}
    if surface_rules:
        # Surface rules need the current file state; emit after writing A3.
        surface_report = emit_surface_rules(
            package_dir, surface_rules, parsed=parsed, mod_root=source_root,
        )
    dissolve_report = {'springs': [], 'rules': []}
    if dissolve_transitions:
        dissolve_report = emit_dissolve_spring_rules(package_dir)
    interact_report = {'interacts': [], 'rules': [], 'parameters': []}
    if interaction_report and official_bone_paths:
        interact_report = emit_interaction_pull_rules(
            package_dir, interaction_report, official_bone_paths
        )
    # Upgrade only when actually required by emitted v3 syntax.
    required = (
        3
        if (
            surface_report.get('rules')
            or dissolve_report.get('springs')
            or interact_report.get('interacts')
        )
        else 0
    )
    if required:
        upgrade_script_version(package_dir, required)
    order, sections = _parse_ini_sections(path)
    current_sv = int(_section_kv(sections.get('Mod') or []).get('script_version', '0') or 0)
    return {
        'parameters': emitted_params,
        'rules': emitted_rules,
        'variables': var_map,
        'surface': surface_report,
        'dissolve': dissolve_report,
        'interactions': interact_report,
        'script_version': current_sv,
    }
