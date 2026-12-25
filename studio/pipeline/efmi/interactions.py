"""Detect EFMI mouse interaction / bone-motion INIs and map supported primitives.

EFF v2.0.32+ (``script_version=3``) supports mod-scoped 3D bone-drag handles
(``[Interact*]`` + ``target=game.character.bone_pose`` ``do=pull``) with built-in
second-order spring bounce-back.  When an EFMI 3D drag INI targets an anatomical
region that has dedicated left/right bones on the character's official skeleton
(e.g. ``xiong_L_0_skin_jnt`` / ``xiong_R_0_skin_jnt``, ``breast_L_01_jnt`` /
``breast_R_01_jnt``, ``L_breast_01_jnt`` / ``R_breast_01_jnt``), the exporter
can emit native EFF v3 ``[Interact*]`` + ``do=pull`` rules directly inside the
character replacement Mod.  Regions without dedicated bones (e.g. vertex-level
hip/buttock soft-body drags) and runtime bone-matrix gain shaders (``BustGain``,
which correspond to EFF's separate ``type=logic`` ``[ClothProfile*]`` packs)
are reported as structured downgrades.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Sequence

__all__ = ['scan_interactions', 'match_interaction_bones']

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

# Official skeleton bone patterns for dedicated interactive body regions.
# Deliberately never matches Pelvis/Spine/Thigh to avoid dragging the whole body.
_CHEST_LEFT_RE = re.compile(
    r'(?:^|/)(xiong_l_0_skin_jnt|l_breast_01_jnt|breast_l_01_jnt|l_chest_01_jnt|chest_l_01_jnt)$',
    re.IGNORECASE,
)
_CHEST_RIGHT_RE = re.compile(
    r'(?:^|/)(xiong_r_0_skin_jnt|r_breast_01_jnt|breast_r_01_jnt|r_chest_01_jnt|chest_r_01_jnt)$',
    re.IGNORECASE,
)
_HIP_LEFT_RE = re.compile(
    r'(?:^|/)(butt_l_0?1?_?(?:skin_)?jnt|l_butt_0?1?_?(?:skin_)?jnt|tun_l_0?1?_?(?:skin_)?jnt|l_hip_soft_01_jnt)$',
    re.IGNORECASE,
)
_HIP_RIGHT_RE = re.compile(
    r'(?:^|/)(butt_r_0?1?_?(?:skin_)?jnt|r_butt_0?1?_?(?:skin_)?jnt|tun_r_0?1?_?(?:skin_)?jnt|r_hip_soft_01_jnt)$',
    re.IGNORECASE,
)


def _infer_region(rel_path: str, scripts: Sequence[str], section_names: Sequence[str]) -> str:
    hay = ' '.join([rel_path, *scripts, *section_names]).casefold()
    if any(tok in hay for tok in ('chest', 'breast', 'bust', 'boob', 'xiong')):
        return 'chest'
    if any(tok in hay for tok in ('hip', 'butt', 'glute', 'tun')):
        return 'hip'
    return 'unknown'


def match_interaction_bones(
    region: str,
    official_bone_paths: Sequence[str],
) -> list[tuple[str, str]]:
    """Return ``[(side_tag, bone_path), ...]`` for dedicated interactive bones.

    Only returns dedicated soft-tissue bones (never ``Bip001_Pelvis`` /
    ``Bip001_Spine*`` / ``Bip001_*_Thigh``).
    """
    if region == 'chest':
        left_re, right_re = _CHEST_LEFT_RE, _CHEST_RIGHT_RE
    elif region == 'hip':
        left_re, right_re = _HIP_LEFT_RE, _HIP_RIGHT_RE
    else:
        return []
    found: list[tuple[str, str]] = []
    left = next((p for p in official_bone_paths if left_re.search(p.replace('\\', '/'))), None)
    right = next((p for p in official_bone_paths if right_re.search(p.replace('\\', '/'))), None)
    if left:
        found.append(('L', left.replace('\\', '/')))
    if right:
        found.append(('R', right.replace('\\', '/')))
    return found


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
    has_window = 'cursor_window_x' in low or 'cursor_window_y' in low
    has_2d_cursor = bool(re.search(r'\bcursor_[xy]\b', low))
    has_cs = any(_CS_RE.search(body) for body in sections.values())
    return has_2d_cursor and not has_window and not has_cs


_CURSOR_AXIS = re.compile(r'\bcursor_(?:(?:window|screen)_)?([xy])\b', re.I)


def _cursor_drives_compute(sections: dict[str, str]) -> bool:
    """Require both coordinates in shader parameters, not merely a mouse-driven slider.

    Drag systems write the coordinates either inside the CS section or in a
    caller before `run`. A UI storing a scalar choice is not a picking pass.
    """
    scripts = {name.casefold(): body for name, body in sections.items()}
    compute = {
        name for name, body in scripts.items()
        if any(m[1].strip().casefold() != 'null' for m in _CS_RE.finditer(body))
    }
    aliases = {}
    for body in scripts.values():
        for name, axis in re.findall(
            r'^\s*(?:local\s+)?(\$[\w\\]+)\s*=\s*cursor_(?:(?:window|screen)_)?([xy])\b', body, re.M | re.I,
        ):
            aliases[name.casefold()] = axis.lower()
    calls = {}
    starts = []
    for name, body in scripts.items():
        slots = {}
        for raw in body.splitlines():
            lhs, sep, rhs = raw.partition(';')[0].lower().partition('=')
            if not sep:
                continue
            lhs, rhs = lhs.strip(), rhs.strip()
            if re.fullmatch(r'[xyzw]\d+', lhs):
                axis = _CURSOR_AXIS.search(rhs)
                slots[lhs] = axis[1] if axis else aliases.get(rhs)
            elif lhs in ('run', 'post run', 'pre run'):
                calls.setdefault(name, []).append(rhs)
                if 'x' in slots.values() and 'y' in slots.values():
                    starts.append(rhs)
            elif lhs == 'dispatch' and name in compute and 'x' in slots.values() and 'y' in slots.values():
                return True
    seen = set()
    while starts:
        name = starts.pop()
        if name in compute:
            return True
        if name not in seen:
            seen.add(name)
            starts.extend(calls.get(name, ()))
    return False


def _detect_3d_file(rel: str, text: str, sections: dict[str, str]) -> dict[str, Any] | None:
    low = text.casefold()
    if not _CURSOR_AXIS.search(low):
        return None
    cs_lines = []
    for body in sections.values():
        for match in _CS_RE.finditer(body):
            script = match.group(1).strip()
            if script and script.casefold() != 'null' and 'draw_2d' not in script.casefold():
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
    # The deformation must rewrite a vertex buffer (RWBuffer / vb0 / deform / vertices).
    writes_vertices = (
        ('rwbuffer' in low or 'rwstructuredbuffer' in low)
        and (
            'vb0' in low
            or 'position' in low
            or 'deform' in low
            or any('vert' in s.casefold() for s in cs_lines)
        )
    )
    if not writes_vertices or not _cursor_drives_compute(sections):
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
        or bool(re.search(r'\bcursor_[xy]\b', body, re.IGNORECASE))
        or 'vb0' in body.casefold()
        or _CS_RE.search(body)
    )
    region = _infer_region(rel, cs_lines, interactive_sections)
    return {
        'kind': '3d_mouse_drag_compute',
        'region': region,
        'buttons': buttons,
        'keys': sorted(set(key_lines)),
        'scripts': sorted(set(cs_lines)),
        'buffers': buffers,
        'sections': interactive_sections,
        'spring_params': springs,
        'mappable': False,
        'bone_pull_candidate': region in ('chest', 'hip'),
        'mapped': False,
        'downgrade': (
            '3D mouse drag uses a custom HLSL compute shader rewriting vertex '
            'buffers; EFF v2.0.32+ [Interact*] + target=game.character.bone_pose '
            '(do=pull, scope=mod, script_version=3) approximates bone-driven drag '
            'when dedicated left/right bones exist on the official skeleton'
        ),
    }


def _detect_bone_motion_gain(rel: str, text: str, sections: dict[str, str]) -> dict[str, Any] | None:
    low = text.casefold()
    cs_lines = [
        match.group(1).strip()
        for body in sections.values()
        for match in _CS_RE.finditer(body)
        if match.group(1).strip()
    ]
    gain_scripts = [
        s for s in cs_lines
        if any(tok in s.casefold() for tok in ('bustgain', 'breastgain', 'jiggle', 'bounce'))
    ]
    if not gain_scripts:
        return None
    if 'vs-t0' not in low and 'rwstructuredbuffer' not in low:
        return None
    return {
        'kind': 'bone_motion_gain_compute',
        'region': _infer_region(rel, gain_scripts, list(sections.keys())),
        'buttons': [],
        'keys': [],
        'scripts': sorted(set(gain_scripts)),
        'buffers': [],
        'sections': sorted(
            name for name, body in sections.items()
            if any(g.casefold() in body.casefold() for g in gain_scripts)
        ),
        'spring_params': {},
        'mappable': False,
        'mapped': False,
        'downgrade': (
            'Runtime bone-matrix motion amplifier (e.g. BustGain.hlsl) cannot be '
            'embedded inside a character replacement Mod; EFF v2.0.37 provides '
            'native secondary breast physics via a separate type=logic '
            '[ClothProfile*] Mod (e.g. EFF-Functions/Secondary-Physics)'
        ),
    }


def scan_interactions(mod_root: Path) -> dict[str, Any]:
    """Return structured 3D interaction detections and 2D GUI evidence."""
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
        found = _detect_3d_file(rel, text, sections)
        if found is not None:
            found['file'] = rel
            interactions.append(found)
        else:
            gain = _detect_bone_motion_gain(rel, text, sections)
            if gain is not None:
                gain['file'] = rel
                interactions.append(gain)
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
