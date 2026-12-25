"""Recover EFMI panel artwork from authored draw bindings and input dispatches.

The join key is a button/slot identifier, never a texture number or a variable
suffix. A static icon describes a control; a conditional draw or a choice of
separate buttons setting different literals can describe individual values.
"""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath

from studio.pipeline.efmi.ini_parser import parse_ini
from studio.pipeline.efmi.model import IniSection
from studio.pipeline.efmi.panel_cycles import panel_row_labels_and_couplings
from studio.pipeline.efmi.ui_canvas_eval import Frame, PanelEvidence, evaluate_frame, namespace_constants
from studio.pipeline.efmi.ui_canvas_shader import panel_inputs

_Key = tuple[str, int | None]
_Rect = tuple[float, float, float, float]
_Slot = tuple[str, int]
_Art = tuple[Path, _Rect | None]


@dataclass
class PanelAssets:
    """Case-folded ``$variables`` to absolute source images, before transcoding.

    ``evidence`` is for the conversion report, not the strict v1 sidecar.
    """

    detected: bool = False
    background: Path | None = None
    icons: dict[_Key, Path] = field(default_factory=dict)
    uv: dict[_Key, _Rect] = field(default_factory=dict)
    frames: list[Frame] = field(default_factory=list)
    evidence: PanelEvidence = field(default_factory=PanelEvidence)


_VAR = r'\$[\\\w]+'
_INT = r'-?\d{1,10}'
_EQUAL = re.compile(rf'\(?\s*({_VAR})\s*==\s*({_INT})\s*\)?')
_RESOURCE = re.compile(r'(?:(?:ref|res|reference)\s+)?(resource[^\s;]+)')
_IMAGE = frozenset({'.dds', '.png', '.jpg', '.jpeg', '.bmp', '.tga'})
_BG = re.compile(
    r'(?:menu|panel|ui|watch|gui)_?(?:bg|background)$|^resource(?:bg|background)$|gui_?dial$'
)
_CANVAS = re.compile(r'^resource(?:imageto(?:render|draw)|imageoutfit\d+|\w*panel)$')
_ICON = re.compile(r'icon|(?:menu|button)_?item|^resource(?:item|slot|button[_\.])')
_FRAME = re.compile(r'hover|pressed|outline|frame|button(?:select|push)$|^resourceitemslot(?:[.\d]+)?$')
_PANEL_SHADER = re.compile(
    r'(?:^|[\\/])(?:draw_2d\w*|color_picker|color_hue|\w*slider_ui|ui_shapes)\.hlsl$'
)


def _link(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


def _source(root: Path, ini: Path, filename: str, suffixes: set[str] | frozenset[str]) -> Path | None:
    """Walk Windows paths from their declaring INI, allowing in-root ../res/.

    Never descend through a symlink/junction, including for case correction.
    On a case-sensitive host Background.png can mean background.png, but two
    matches are ambiguous and neither should be picked.
    """
    path = PureWindowsPath(filename.strip().strip('"'))
    if path.anchor or path.suffix.casefold() not in suffixes:
        return None
    current = ini.parent
    try:
        for part in path.parts:
            if part == '..':
                if current == root:
                    return None
                current = current.parent
                continue
            if ':' in part or '\0' in part or part.endswith((' ', '.')):
                return None
            child = current / part
            if not child.exists():
                matches = [p for p in current.iterdir() if p.name.casefold() == part.casefold()]
                if len(matches) != 1:
                    return None
                child = matches[0]
            if _link(child):
                return None
            current = child
        if current.is_file() and current.resolve(strict=True).is_relative_to(root):
            return current
    except OSError:
        return None
    return None


@dataclass(frozen=True)
class _Command:
    key: str
    value: str
    # An else arm negates a single equality only for a two-arm if/else.
    guards: tuple[tuple[str, int, bool], ...]


def _commands(section: IniSection) -> list[_Command]:
    """Keep literal tests scoped to their own arm, even across nested elifs."""
    stack: list[list[tuple[str, int, bool]]] = []
    simple: list[bool] = []
    literal_slot: tuple[str, int, bool] | None = None
    result = []
    for raw in section.lines:
        line = raw.partition(';')[0].strip().casefold()
        if not line:
            continue
        if line.startswith(('if ', 'elif ', 'else', 'endif')):
            literal_slot = None
        if line == 'endif':
            if stack:
                stack.pop()
                simple.pop()
            continue
        if line == 'else':
            if stack:
                arm = stack[-1]
                stack[-1] = [(arm[0][0], arm[0][1], True)] if simple[-1] else []
            continue
        branch = re.fullmatch(r'(if|elif|else\s+if)\s+(.+)', line)
        if branch:
            if branch[1] != 'if' and stack:
                stack.pop()
                simple.pop()
            arm = []
            if '||' not in branch[2]:
                for term in branch[2].split('&&'):
                    if m := _EQUAL.fullmatch(term.strip()):
                        arm.append((m[1], int(m[2]), False))
            stack.append(arm)
            simple.append(branch[1] == 'if' and len(arm) == 1 and '&&' not in branch[2])
            continue
        key, sep, value = line.partition('=')
        if sep and key.startswith(('$', 'run', 'ps-t100', 'x', 'y', 'z', 'w')):
            key, value = key.strip(), value.strip()
            guards = tuple(g for arm in stack for g in arm)
            if key == '$slot':
                literal_slot = ('$slot', int(value), False) if re.fullmatch(_INT, value) else None
            elif key == 'ps-t100' and literal_slot:
                guards += (literal_slot,)
                literal_slot = None
            result.append(_Command(key, value, guards))
    return result


def _slot(var: str, n: int) -> _Slot | None:
    name = var.replace('_', '')
    if name in ('$slot', '$clickedslot', '$hoveredslot', '$holdshape', '$holdslider'):
        return 'slot', n
    if name in ('$buttonnumber', '$buttonid', '$clickedbutton'):
        return 'button', n
    if name.endswith(('imageindex', 'buttonindex')):
        return name, n
    if name == '$hover':
        return 'hover', n
    return None


def _atlas(section: IniSection, root: Path, commands: list[_Command]):
    """Match a row-major HLSL icon atlas with a literal indirection table.

    Require the bound register, cell dimensions, row/column arithmetic and
    the same item index compared to the INI hover register. Hit rectangles,
    screen offsets and clip coordinates are *not* texture coordinates.
    """
    if not section.source_ini or not (shader := _source(
        root, section.source_ini, section.kv.get('ps', ''), {'.hlsl'}
    )):
        return {}
    try:
        text = shader.read_text(encoding='utf-8-sig', errors='replace')
    except OSError:
        return {}
    code = re.sub(r'//[^\n]*|/\*.*?\*/', '', text, flags=re.S)
    code = re.sub(r'\s+', '', code)
    texture = re.search(r'Texture2D(?:<float4>)?(\w+):register\(t100\);', code)
    if not texture:
        return {}
    tex = re.escape(texture[1])
    layout = re.search(
        rf'{tex}\.GetDimensions\((\w+),(\w+)\);float2(\w+)=float2\('
        r'\1\*([.\d]+),\2\*([.\d]+)\);float2\w+=float2\((\w+)%(\d+),\6/\7\)\*\3\+',
        code,
    )
    if not layout or f'{tex}.Load(' not in code or len(layout[7]) > 4:
        return {}
    cols = int(layout[7])
    if not cols or not all(re.fullmatch(r'0?\.\d{1,10}|1(?:\.0+)?', layout[i]) for i in (4, 5)):
        return {}
    w, h = float(layout[4]), float(layout[5])
    if w * cols != 1 or h <= 0 or not (1 / h).is_integer():
        return {}
    link = re.search(r'round\(IniParams\[(\d+)\]\.([xyzw])\)==(\w+);', code)
    if not link or not any(c.key == link[2] + link[1] and c.value == '$hover' for c in commands):
        return {}
    table = re.search(r'constint(\w+)\[(\d{1,3})\]=\{(\d{1,5}(?:,\d{1,5})*)\};', code)
    if not table:
        return {}
    # Follow draw(..., indices[hover], ...) -> sample(index, uv). Do not
    # apply the first constant table found in a shader to unrelated artwork.
    call = re.search(rf'(\w+)\(\w+,{table[1]}\[{link[3]}\],', code)
    sample = re.search(rf'float4(\w+)\(int{layout[6]},float2\w+\)\{{[^}}]*{tex}\.GetDimensions', code)
    if not call or not sample or not re.search(
        rf'void{call[1]}\(\w+,int(\w+),[^)]*\)\{{[^}}]*{sample[1]}\(\1,', code
    ):
        return {}
    indices = [int(v) for v in table[3].split(',')]
    if len(indices) != int(table[2]) or any(i // cols >= 1 / h for i in indices):
        return {}
    return {
        ('hover', slot): (i % cols * w, i // cols * h, (i % cols + 1) * w, (i // cols + 1) * h)
        for slot, i in enumerate(indices)
    }


def _scan(root: Path, sections: list[IniSection], assets: PanelAssets,
          backgrounds: dict[int, set[Path]], artwork: dict[_Key, set[_Art]], external: dict) -> None:
    """Join artwork and actions inside one INI namespace only."""
    resources: dict[str, list[IniSection]] = defaultdict(list)
    handlers: dict[str, list[_Command]] = {}
    pages = None
    for section in sections:
        name = section.name.casefold()
        if name.startswith('resource'):
            resources[name].append(section)
        elif name == 'constants':
            for raw in section.lines:
                m = re.fullmatch(r'global\s+\$button_page_count\s*=\s*(\d{1,5})',
                                 raw.partition(';')[0].strip(), re.I)
                if m:
                    pages = int(m[1])
        elif name.startswith('customshader'):
            if _PANEL_SHADER.search(section.kv.get('ps', '').casefold()):
                assets.detected = True
    if not any('ps-t100' in section.kv for section in sections):
        return
    for section in sections:
        name = section.name.casefold()
        if name.startswith(('present', 'commandlist', 'customshader')):
            handlers.setdefault(name, []).extend(_commands(section))

    # The same template can carry obsolete button page tables. Only accept
    # calls reachable within the explicitly declared button page count.
    inactive = set()
    if pages is not None:
        for cmds in handlers.values():
            for c in cmds:
                if c.key == 'run' and any(
                    v == '$menu_page' and i >= pages and not neg for v, i, neg in c.guards
                ):
                    inactive.add(c.value)

    slot_images: dict[_Slot, set[_Art]] = defaultdict(set)
    writes: dict[_Slot, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    guarded: dict[_Slot, list[_Command]] = defaultdict(list)
    tested: dict[_Slot, set[str]] = defaultdict(set)
    states: dict[_Slot, set[str]] = defaultdict(set)
    aliases: dict[str, set[str]] = defaultdict(set)
    conditional: list[tuple[_Slot | None, str, int, bool, Path]] = []
    paths: dict[str, Path | None] = {}
    by_name = {s.name.casefold(): s for s in sections}
    for name, commands in handlers.items():
        if name in inactive:
            continue
        section = by_name[name]
        slider_icons = set()
        slider_vars = set()
        for c in commands:
            guard = next(((v, i) for v, i, neg in reversed(c.guards)
                          if not neg and _slot(v, i)), None)
            slot = _slot(*guard) if guard else None
            if c.key.startswith('$') and re.fullmatch(_VAR, c.value):
                src, dst = _slot(c.value, 0), _slot(c.key, 0)
                if src and dst and dst[0].endswith('imageindex') and src[0].endswith('buttonindex'):
                    aliases[dst[0]].add(src[0])
                if slot and c.key.replace('_', '').endswith('buttonstate'):
                    states[slot].add(c.value)
            if slot and guard and (guard[0].replace('_', '') in {
                '$clickedslot', '$clickedbutton', '$buttonnumber', '$buttonid', '$holdshape', '$holdslider'
            } or 'click' in name):
                if c.key == 'run' and c.value in by_name:
                    # A coupled click can intentionally drive multiple switches.
                    _, groups = panel_row_labels_and_couplings([by_name[c.value]])
                    for group in groups:
                        states[slot].update(v.casefold() for v in group)
                elif re.fullmatch(_VAR, c.key) and not _slot(c.key, 0):
                    if guard[0] in ('$holdshape', '$holdslider'):
                        if guard[1] == 0:  # Idle cursor-hit test, not a drag update.
                            continue
                        if 'slider' in name:
                            slider_vars.add(c.key)
                        else:
                            states[slot].add(c.key)
                    elif re.fullmatch(_INT, c.value) or c.key in re.findall(_VAR, c.value):
                        writes[slot][c.key].add(c.value)
                        guarded[slot].append(c)
                        if any(v == c.key for v, _, _ in c.guards):
                            tested[slot].add(c.key)
            if c.key != 'ps-t100' or not (m := _RESOURCE.fullmatch(c.value)):
                continue
            resource = m[1]
            if resource not in paths:
                decls = resources.get(resource, [])
                decl = decls[0] if len(decls) == 1 else None
                paths[resource] = (_source(root, decl.source_ini, decl.kv.get('filename', ''), _IMAGE)
                                   if decl and decl.source_ini else None)
            path = paths[resource]
            if _BG.search(resource) or (name == 'present' and _CANVAS.fullmatch(resource)):
                assets.detected = True
                if path:
                    backgrounds[1 if _BG.search(resource) else 0].add(path)
                continue
            if not path or _FRAME.search(resource):
                continue
            if name.startswith('customshader') and 'thumbnail' in resource:
                for key, rect in _atlas(section, root, commands).items():
                    slot_images[key].add((path, rect))
                continue
            if not (_ICON.search(resource) or slot or 'icon' in name):
                continue
            assets.detected = True
            if 'slider' in name and not slot and _ICON.search(resource):
                slider_icons.add(path)
                continue
            # Only the innermost value test chooses art; outer tests describe
            # the page, menu visibility or dispatch context.
            state = c.guards[-1] if c.guards else None
            if state and not _slot(state[0], 0) and state[0] not in {
                '$menu', '$page', '$menu_page', '$hovering', '$help', '$active', '$open'
            }:
                conditional.append((slot, *state, path))
            elif slot:
                slot_images[slot].add((path, None))
        if len(slider_icons) == 1:
            locals_ = {m[1].casefold() for line in section.lines
                       if (m := re.match(rf'\s*local\s+({_VAR})', line, re.I))}
            slider_vars.difference_update(locals_)
            if len(slider_vars) == 1:
                artwork[slider_vars.pop(), None].add((slider_icons.pop(), None))

    dispatch = {}
    for slot, variables in writes.items():
        if len(variables) == 1:
            states[slot].update(variables)
            continue
        # A reused slot can write a distinct switch on each page. Only split
        # when one and the same non-target selector guards *every* write.
        # Coupled writes to multiple targets on the same page stay ambiguous.
        selectors = None
        for c in guarded[slot]:
            names = {v for v, n, _ in c.guards if v not in variables and not _slot(v, n)}
            selectors = names if selectors is None else selectors & names
        if selectors and len(selectors) == 1 and not states.get(slot):
            selector = selectors.pop()
            branches = [(c.key, [(n, neg) for v, n, neg in c.guards if v == selector]) for c in guarded[slot]]
            if len({tuple(guards) for _, guards in branches}) > 1:
                dispatch[slot] = selector, branches
                continue
        if len(tested[slot]) == 1:
            # An animation click also resets timers, counters and directions.
            states[slot].update(tested[slot])
    for slot, var, n, neg, path in conditional:
        if slot and var not in states[slot]:
            continue
        if neg:
            if not slot or writes[slot][var] != {'0', '1'} or n not in (0, 1):
                continue
            n = 1 - n
        artwork[var, n].add((path, None))

    choices: dict[str, dict[int, set[_Art]]] = defaultdict(lambda: defaultdict(set))
    for slot, images in slot_images.items():
        if len(aliases[slot[0]]) == 1:
            slot = (next(iter(aliases[slot[0]])), slot[1])
        for var in sorted(states[slot]):
            values = writes[slot][var]
            if len(values) == 1 and re.fullmatch(_INT, value := next(iter(values))):
                choices[var][int(value)].update(images)
            else:
                artwork[var, None].update(images)
    for var, options in choices.items():
        distinct = set().union(*options.values())
        if len(options) > 1 and len(distinct) == 1:
            artwork[var, None].update(distinct)
        else:
            for n, images in options.items():
                artwork[var, n].update(images)

    shaders = {}
    for name, sec in by_name.items():
        if not name.startswith('customshader') or not sec.source_ini or 'draw' not in sec.kv:
            continue
        vs, ps = (_source(root, sec.source_ini, sec.kv.get(stage, ''), {'.hlsl'}) for stage in ('vs', 'ps'))
        # Include unnamed procedural passes only for verified panel quads.
        # Their register reads are evidence, not permission to run the PS.
        if vs and ps and panel_inputs(vs, ps):
            shaders[name] = vs, ps
    frame = evaluate_frame(sections, external, shaders, paths, states, _slot, assets.evidence, dispatch)
    if frame:
        assets.frames.append(frame)


def extract_ui_panel(mod_root: Path) -> PanelAssets:
    """Scan enabled INIs under the mod root, without executing any mod code."""
    root = mod_root.resolve()
    assets = PanelAssets()
    namespaces: dict[str | Path, list[IniSection]] = defaultdict(list)
    for directory, dirs, files in root.walk():
        dirs[:] = sorted(d for d in dirs if not d.casefold().startswith('disabled')
                         and not _link(directory / d))
        for filename in sorted(files):
            path = directory / filename
            if (path.suffix.casefold() != '.ini' or filename.casefold().startswith('disabled')
                    or _link(path) or not path.is_file()):
                continue
            try:
                header, sections = parse_ini(path)
            except OSError:
                continue
            namespaces[header.get('namespace', '').casefold() or path].extend(sections)
    backgrounds: dict[int, set[Path]] = defaultdict(set)
    artwork: dict[_Key, set[_Art]] = defaultdict(set)
    external = namespace_constants(namespaces) if len(namespaces) > 1 else {}
    for sections in namespaces.values():
        _scan(root, sections, assets, backgrounds, artwork, external)
    if backgrounds and len(best := backgrounds[max(backgrounds)]) == 1:
        assets.background = best.pop()
    for key, candidates in artwork.items():
        if len(candidates) == 1:
            path, rect = candidates.pop()
            assets.icons[key] = path
            if rect:
                assets.uv[key] = rect
    assets.detected |= bool(assets.icons)
    return assets
