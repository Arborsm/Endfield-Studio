"""Detect EFMI mouse interaction INIs and classify them for the report.

EFF has 2D Ins panels (2D GUI overlays never map) and 3D pointer interaction
primitives (``[Interact*]`` / ``do=pull``).  EFMI mods instead implement 3D
soft-body drags with custom HLSL compute shaders that rewrite vertex buffers;
those cannot be translated into a character replacement Mod directly, so this
module reports them as structured downgrades.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

__all__ = ['scan_interactions']

_SECTION_RE = re.compile(r'^\[([^\]]+)\][ \t]*$', re.MULTILINE)
_CS_RE = re.compile(r'^\s*cs\s*=\s*(.+?)\s*$', re.MULTILINE | re.IGNORECASE)
_KEY_RE = re.compile(r'^\s*key\s*=\s*(.+?)\s*$', re.MULTILINE | re.IGNORECASE)
_BUTTON_RE = re.compile(r'\b(VK_LBUTTON|VK_RBUTTON|VK_MBUTTON|X|VK_MENU)\b', re.IGNORECASE)
_RESOURCE_RE = re.compile(
    r'^\s*(?:filename\s*=\s*(\S+)|(?:type\s*=\s*(?:RW)?Buffer)[^\n]*\n)',
    re.MULTILINE | re.IGNORECASE,
)
_SPRING_RE = re.compile(
    r'\b(spring[_-]?(?:stiffness|damping|strength)|stiffness|damping)\b\s*=\s*([-+0-9.eE]+)',
    re.IGNORECASE,
)


def _sections(text: str) -> dict[str, str]:
    matches = list(_SECTION_RE.finditer(text))
    out: dict[str, str] = {}
    for index, match in enumerate(matches):
        start = match.end()
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        out[match.group(1)] = text[start:end]
    return out


def _is_2d_gui(text: str, sections: dict[str, str]) -> bool:
    low = text.casefold()
    if 'draw_2d.hlsl' in low:
        return True
    # Pure ``cursor_x``/``cursor_y`` panel buttons are 2D GUI even when no
    # draw_2d shader string survives in the trimmed package.
    has_window = 'cursor_window_x' in low or 'cursor_window_y' in low
    has_2d_cursor = bool(re.search(r'\bcursor_[xy]\b', low))
    has_cs = any(_CS_RE.search(body) for body in sections.values())
    return has_2d_cursor and not has_window and not has_cs


def _detect_3d_file(text: str, sections: dict[str, str]) -> dict[str, Any] | None:
    low = text.casefold()
    if 'cursor_window_x' not in low and 'cursor_window_y' not in low:
        return None
    cs_lines = []
    for body in sections.values():
        for match in _CS_RE.finditer(body):
            script = match.group(1).strip()
            if script and 'draw_2d' not in script.casefold():
                cs_lines.append(script)
    if not cs_lines:
        return None
    key_lines = []
    for body in sections.values():
        for match in _KEY_RE.finditer(body):
            key_lines.append(match.group(1).strip())
    buttons = sorted({
        'MOUSE1' if token.casefold() == 'vk_lbutton' else
        'MOUSE2' if token.casefold() == 'vk_rbutton' else
        'MOUSE3' if token.casefold() == 'vk_mbutton' else
        token.upper()
        for line in key_lines
        for token in _BUTTON_RE.findall(line)
    })
    if not buttons and 'vk_lbutton' not in low and 'vk_rbutton' not in low:
        return None
    # The deformation must rewrite a vertex buffer (RWBuffer / vb0 / deform).
    writes_vertices = (
        'rwbuffer' in low and ('vb0' in low or 'position' in low or 'deform' in low)
    )
    if not writes_vertices:
        return None
    buffers = sorted({
        match.group(1).replace('\\', '/')
        for body in sections.values()
        for match in _RESOURCE_RE.finditer(body)
        if match.group(1) and (
            match.group(1).lower().endswith(('.ib', '.buf'))
        )
    })
    springs: dict[str, float] = {}
    for match in _SPRING_RE.finditer(text):
        try:
            springs[match.group(1).lower()] = float(match.group(2))
        except ValueError:
            pass
    interactive_sections = sorted(
        name for name, body in sections.items()
        if 'cursor_window_' in body.casefold()
        or 'vb0' in body.casefold()
        or _CS_RE.search(body)
    )
    return {
        'kind': '3d_mouse_drag_compute',
        'buttons': buttons,
        'keys': sorted(set(key_lines)),
        'scripts': sorted(set(cs_lines)),
        'buffers': buffers,
        'sections': interactive_sections,
        'spring_params': springs,
        'mappable': False,
        'downgrade': (
            '3D mouse drag uses a custom HLSL compute shader rewriting vertex '
            'buffers; EFF [Interact*] (scope=mod, script_version=3) drives '
            'blend shapes/material uniforms and do=pull is type=logic+skeleton, '
            'so the per-vertex soft-body deformation is reported, not mapped'
        ),
    }


def scan_interactions(mod_root: Path) -> dict[str, Any]:
    """Return structured 3D interaction downgrades and 2D GUI evidence."""
    root = Path(mod_root)
    interactions: list[dict[str, Any]] = []
    two_d: list[str] = []
    if not root.is_dir():
        return {'interactions': [], 'two_d_gui': [], 'downgrade': []}
    for path in sorted(root.rglob('*.ini')):
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding='utf-8-sig', errors='replace')
        except OSError:
            continue
        sections = _sections(text)
        rel = path.relative_to(root).as_posix()
        found = _detect_3d_file(text, sections)
        if found is not None:
            found['file'] = rel
            interactions.append(found)
        elif _is_2d_gui(text, sections):
            two_d.append(rel)
    downgrades = [
        f"{item['file']}: {item['kind']} ({item['downgrade']})"
        for item in interactions
    ]
    return {
        'interactions': interactions,
        'two_d_gui': two_d,
        'downgrade': downgrades,
    }
