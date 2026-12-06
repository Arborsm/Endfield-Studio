"""Freeze one switch variable at a chosen value and prune its unused variants.

Some mods expose a texture selector with dozens of states ($T on Rossi_Bunny).
When the user only needs one look, keeping every variant costs thousands of
Parts, materials and textures and makes the first load slow.  This pass fixes
the variable in every Part visibility expression, removes the now unreachable
Parts, drops the switch itself and prunes every Mesh/Material/Texture resource
that no remaining Part references.
"""
from __future__ import annotations

import fnmatch
import math
import re
from pathlib import Path
from typing import Any

from studio.pipeline.blender.export.conditions import _parse_boolean_ast
from studio.pipeline.efmi.resource_dedupe import dedupe_resource_package
from studio.pipeline.efmi.vanilla_base import _kv, _read_ini, _Section, _set_kv, _write_ini

__all__ = ['collapse_switch_variable']

_TRUE = ('num', 1.0)
_FALSE = ('num', 0.0)
_CMP = {
    '==': lambda a, b: a == b,
    '!=': lambda a, b: a != b,
    '<': lambda a, b: a < b,
    '<=': lambda a, b: a <= b,
    '>': lambda a, b: a > b,
    '>=': lambda a, b: a >= b,
}


def _is_const(node: tuple[Any, ...]) -> bool:
    return node[0] == 'num'


def _const(value: float) -> tuple[Any, ...]:
    return _TRUE if value else _FALSE


def _eval_arith(node: tuple[Any, ...], fixed: dict[str, float]) -> float | None:
    kind = node[0]
    if kind == 'num':
        return float(node[1])
    if kind == 'var':
        return fixed.get(node[1])
    if kind == 'ident':
        return None
    if kind == 'neg':
        value = _eval_arith(node[1], fixed)
        return None if value is None else -value
    if kind == 'binop':
        left = _eval_arith(node[2], fixed)
        right = _eval_arith(node[3], fixed)
        if left is None or right is None:
            return None
        op = node[1]
        if op == '+':
            return left + right
        if op == '-':
            return left - right
        if op == '*':
            return left * right
        if op == '/':
            return None if abs(right) < 1e-12 else left / right
        if op == '%':
            return None if abs(right) < 1e-12 else math.fmod(left, right)
    return None


def _simplify(node: tuple[Any, ...], fixed: dict[str, float]) -> tuple[Any, ...]:
    kind = node[0]
    if kind == 'and':
        left = _simplify(node[1], fixed)
        right = _simplify(node[2], fixed)
        if _is_const(left) and not left[1]:
            return _FALSE
        if _is_const(right) and not right[1]:
            return _FALSE
        if _is_const(left):
            return right
        if _is_const(right):
            return left
        return ('and', left, right)
    if kind == 'or':
        left = _simplify(node[1], fixed)
        right = _simplify(node[2], fixed)
        if _is_const(left) and left[1]:
            return _TRUE
        if _is_const(right) and right[1]:
            return _TRUE
        if _is_const(left):
            return right
        if _is_const(right):
            return left
        return ('or', left, right)
    if kind == 'not':
        inner = _simplify(node[1], fixed)
        if _is_const(inner):
            return _const(not inner[1])
        return ('not', inner)
    if kind == 'cmp':
        left = _eval_arith(node[2], fixed)
        right = _eval_arith(node[3], fixed)
        if left is not None and right is not None:
            compare = _CMP.get(node[1])
            if compare is not None:
                return _const(compare(left, right))
        return node
    if kind == 'truthy':
        value = _eval_arith(node[1], fixed)
        if value is not None:
            return _const(value != 0)
        return node
    return node


def _number(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else repr(float(value))


def _render_arith(node: tuple[Any, ...]) -> str:
    kind = node[0]
    if kind == 'num':
        return _number(node[1])
    if kind == 'var':
        return str(node[1])
    if kind == 'ident':
        return str(node[1])
    if kind == 'neg':
        return '-(' + _render_arith(node[1]) + ')'
    if kind == 'binop':
        return f'({_render_arith(node[2])} {node[1]} {_render_arith(node[3])})'
    return '0'


def _render(node: tuple[Any, ...]) -> str:
    kind = node[0]
    if kind == 'and':
        return f'({_render(node[1])} && {_render(node[2])})'
    if kind == 'or':
        return f'({_render(node[1])} || {_render(node[2])})'
    if kind == 'not':
        return f'!({_render(node[1])})'
    if kind == 'cmp':
        return f'({_render_arith(node[2])} {node[1]} {_render_arith(node[3])})'
    if kind == 'truthy':
        return f'({_render_arith(node[1])})'
    return _render_arith(node)


def _switch_domain(section: _Section) -> list[float]:
    for line in section.lines:
        key, _, value = line.partition('=')
        if key.strip().startswith('$'):
            try:
                return [float(item) for item in value.split(',') if item.strip()]
            except ValueError:
                return []
    return []


def _mentions_variable(text: str, variable: str) -> bool:
    if not text:
        return False
    return re.search(rf'(?<![\w$]){re.escape(variable)}(?![\w])', text) is not None


def _switch_kind(sections: list[_Section], label_or_var: str) -> tuple[str, str] | None:
    wanted = label_or_var.strip()
    variable_match = wanted if wanted.startswith('$') else '$' + wanted
    for section in sections:
        if not section.name.startswith('KeySwitch'):
            continue
        variable = next(
            (line.partition('=')[0].strip() for line in section.lines
             if line.partition('=')[0].strip().startswith('$')),
            '',
        )
        if not variable:
            continue
        if variable.casefold() == variable_match.casefold() or (
            _kv(section, 'label').casefold() == wanted.casefold()
        ):
            return section.name, variable
    return None


def collapse_switch_variable(
    package: Path | str,
    label_or_var: str,
    value: int | float,
    drop_parts: tuple[str, ...] = (),
) -> list[dict[str, Any]]:
    """Fix ``label_or_var`` at ``value`` and delete its unreachable resources.

    ``drop_parts`` accepts glob patterns for extra parts to remove, such as an
    auto-generated ``PartBodyBase_*`` fallback that still points at a different
    body texture.
    """
    root = Path(package)
    ini_path = next(
        (
            candidate
            for candidate in (root / 'mod.ini', root / 'mod.ini.off')
            if candidate.is_file()
        ),
        None,
    )
    if ini_path is None:
        return []
    header, sections, crlf = _read_ini(ini_path)
    found = _switch_kind(sections, label_or_var)
    if found is None:
        return []
    switch_section, variable = found
    switch = next(section for section in sections if section.name == switch_section)
    domain = _switch_domain(switch)
    if domain and float(value) not in domain:
        raise ValueError(
            f'switch {variable} accepts {domain}, not {value}'
        )
    fixed = {variable: float(value)}
    removed_parts: set[str] = set()
    for section in sections:
        if not section.name.startswith('Part'):
            continue
        if any(fnmatch.fnmatchcase(section.name, pattern) for pattern in drop_parts):
            removed_parts.add(section.name)
            continue
        visible = _kv(section, 'visible') or '1'
        ast = _parse_boolean_ast(visible)
        if ast is None:
            continue
        simplified = _simplify(ast, fixed)
        if _is_const(simplified):
            if simplified[1]:
                _set_kv(section, 'visible', '1')
            else:
                removed_parts.add(section.name)
        else:
            _set_kv(section, 'visible', _render(simplified))
    for section in sections:
        if not section.name.startswith('Replace'):
            continue
        parts = [
            part.strip()
            for part in (_kv(section, 'parts') or '').split(',')
            if part.strip()
        ]
        kept = [part for part in parts if part not in removed_parts]
        if kept != parts:
            _set_kv(section, 'parts', ','.join(kept))
    remaining = [
        section
        for section in sections
        if section.name not in removed_parts and section.name != switch_section
    ]
    leaked = [
        section.name
        for section in remaining
        if section.name.startswith('Part')
        and _mentions_variable(_kv(section, 'visible'), variable)
    ]
    if leaked:
        raise ValueError(
            f'cannot collapse {variable}: visibility still references it in '
            + ', '.join(leaked[:5])
        )
    # Drop the now constant declaration from Constants and state.ini.
    for section in remaining:
        if section.name == 'Constants':
            kept_lines = [
                line for line in section.lines
                if not re.fullmatch(
                    rf'(?:persist\s+)?{re.escape(variable)}\s*=.*',
                    line.strip(),
                    re.IGNORECASE,
                )
            ]
            section.lines = kept_lines
    state_path = root / 'state.ini'
    if state_path.is_file():
        try:
            state_lines = state_path.read_text(encoding='utf-8').splitlines()
            state_lines = [
                line for line in state_lines
                if not re.fullmatch(
                    rf'{re.escape(variable)}\s*=.*', line.strip(), re.IGNORECASE
                )
            ]
            state_path.write_text('\n'.join(state_lines) + '\n', encoding='utf-8')
        except OSError:
            pass
    # Renumber the surviving KeySwitch sections so the panel has no gap.
    index = 0
    for section in remaining:
        if section.name.startswith('KeySwitch'):
            index += 1
            section.name = f'KeySwitch{index}'
    # Resource reachability walk.
    used_meshes = {
        _kv(section, 'mesh') for section in remaining
        if section.name.startswith('Part') and _kv(section, 'mesh')
    }
    used_materials = {
        _kv(section, 'material') for section in remaining
        if section.name.startswith('Part') and _kv(section, 'material')
    }
    used_textures: set[str] = set()
    for section in remaining:
        if section.name not in used_materials:
            continue
        for line in section.lines:
            key, _, texture = line.partition('=')
            if key.strip().startswith('texture.'):
                used_textures.add(texture.strip())
    removed_sections = {
        section.name
        for section in remaining
        if (
            (section.name.startswith('Mesh') and section.name not in used_meshes)
            or (section.name.startswith('Material') and section.name not in used_materials)
            or (section.name.startswith('Texture') and section.name not in used_textures)
        )
    }
    removed_files: set[str] = set()
    for section in remaining:
        if section.name not in removed_sections:
            continue
        relative = _kv(section, 'path') or _kv(section, 'dds')
        if relative:
            removed_files.add(relative)
    remaining = [
        section for section in remaining if section.name not in removed_sections
    ]
    _write_ini(ini_path, header, remaining, crlf)
    # Delete files that no surviving section points at.
    referenced_paths = {
        _kv(section, 'path') or _kv(section, 'dds')
        for section in remaining
    }
    for relative in removed_files:
        if not relative or relative in referenced_paths:
            continue
        try:
            (root / relative).unlink(missing_ok=True)
        except OSError:
            pass
    dedupe = dedupe_resource_package(root)
    return [{
        'switch': variable,
        'value': value,
        'removed_parts': len(removed_parts),
        'remaining_parts': sum(1 for s in remaining if s.name.startswith('Part')),
        'removed_resources': len(removed_sections),
        'dedupe': dedupe,
    }]
