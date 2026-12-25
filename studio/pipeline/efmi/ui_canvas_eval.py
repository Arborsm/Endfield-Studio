"""One static, expanded frame of an EFMI menu. Never dispatch GPU or file commands."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
import re

from .model import IniSection
from .ui_canvas_math import evaluate
from .ui_canvas_shader import panel_inputs, shader_draw

Rect = tuple[float, float, float, float]
Slot = tuple[str, int]
_VAR = re.compile(r'\$[\\\w]+')
_SCALAR = re.compile(r'\$[\\\w]+|[xyzw](?:8[789]|90)')
_BRANCH = re.compile(r'(if|elif|else\s+if|else|endif)\b\s*(.*)')
_OPEN = re.compile(r'\$(?:(?:show|open)_?)?(?:menu|ui|gui|panel)(?:_?(?:open|show|visible|enabled|active))?$')
_FRAME = re.compile(r'frame|outlinebutton|(?:item)?slot(?:\.\d+)?$|^button$')
_HOVER = re.compile(r'hover|buttonselect|^selected$')
_OPEN_PROGRESS = r'\$[\\\w]*(?:open_t|open_time|_anim|fade)'
_OPEN_STOP = re.compile(rf'({_OPEN_PROGRESS})\s*(?:[<>]=?)\s*([\d.]+|\$[\\\w]+)')
_CLAMP_STOP = re.compile(r'(?:clamp\((\$[\\\w]+)\s*\+\s*([^,]+),\s*0(?:\.0+)?\s*,|'
                         r'min\((\$[\\\w]+)\s*\+\s*([^,]+),)\s*([\d.]+|\$[\\\w]+)\)')


@dataclass
class PanelEvidence:
    """Only source paths and inputs on reachable panel drawing paths."""

    paths: set[Path] = field(default_factory=set)
    timed_shaders: dict[Path, set[str]] = field(default_factory=lambda: defaultdict(set))
    transitions: set[str] = field(default_factory=set)
    open_stops: dict[str, float] = field(default_factory=dict)
    scroll: set[str] = field(default_factory=set)
    pages: set[str] = field(default_factory=set)


@dataclass(slots=True)
class DrawCall:
    kind: str
    rect: Rect
    path: Path | None
    uv: Rect | None
    slot: Slot | None
    variable: str = ''
    role: str = ''
    order: int = 0
    hover: Path | None = None


@dataclass
class Frame:
    draws: list[DrawCall] = field(default_factory=list)
    # Edges proven by the click dispatcher, not by matching filename numbers.
    slots: dict[Slot, set[str]] = field(default_factory=dict)
    visible: dict[str, set[int]] = field(default_factory=lambda: defaultdict(set))
    selectors: dict[str, float] = field(default_factory=dict)
    replay: Callable[[str, float], Frame | None] | None = None
    shaders: set[Path] = field(default_factory=set)
    pages: set[str] = field(default_factory=set)
    dispatch_targets: set[str] = field(default_factory=set)


class _Unsupported(Exception):
    """Partial frames are not safe to display."""


def _lines(section):
    for raw in section.lines:
        line = raw.partition(';')[0].strip().casefold()
        if not line or line.startswith('post '):
            continue
        if m := _BRANCH.fullmatch(line):
            yield ('elif' if m[1].startswith('else') and m[1] != 'else' else m[1], m[2])
        else:
            key, _, expr = line.partition('=')
            yield key.strip(), expr.strip()


def _constants(sections):
    env = {f'{kind}_{axis}': size for kind in ('res', 'rt', 'window')
           for axis, size in [('width', 1920), ('height', 1080)]}
    env['time'] = 0
    for section in sections:
        if section.name.lower() != 'constants':
            continue
        for key, expr in _lines(section):
            var = key.rsplit(' ', 1)[-1].strip()
            if _VAR.fullmatch(var):
                n = evaluate(expr or '0', env)
                if n is not None:
                    env[var] = n
    return env


def namespace_constants(namespaces):
    return {f'$\\{ns}\\{k[1:]}': v for ns, sections in namespaces.items() if isinstance(ns, str)
            for k, v in _constants(sections).items() if k.startswith('$')}


class _Program:
    def __init__(self, sections, external, shaders, textures, slot_key, evidence, dispatch):
        self.shaders = shaders
        self.textures = textures
        self.slot_key = slot_key
        self.initial = external | _constants(sections)
        self.commands = {}
        self.entries = []
        self.visibility = defaultdict(set)
        self.mouse = set()
        self.toggles = set()
        for sec in sections:
            name = sec.name.casefold()
            if name.startswith('key'):
                if 'lbutton' in sec.kv.get('key', '').casefold():
                    self.mouse.update(k.casefold() for k in sec.kv if k.startswith('$'))
                elif 'cycle' in sec.kv.get('type', '').casefold() or 'menu' in name:
                    self.toggles.update(k.casefold() for k in sec.kv if k.startswith('$'))
                continue
            if not name.startswith(('present', 'commandlist', 'customshader')):
                continue
            if name.startswith('present'):
                name = f'present:{len(self.entries)}'
                self.entries.append(name)
            elif name in self.commands:
                raise _Unsupported
            self.commands[name] = list(_lines(sec))
        # External namespaced panels may be ticked only from the main INI.
        calls = {expr for body in self.commands.values() for k, expr in body if k == 'run'}
        for name in self.commands:
            if name not in calls and name in ('commandlisttick', 'commandlistdrawmenu', 'commandlistoutfitmenu'):
                self.entries.append(name)
        relevant = set(shaders)
        for _ in range(16):
            callers = {name for name, body in self.commands.items() if name not in relevant and
                       any(k == 'run' and e in relevant for k, e in body)}
            if not callers:
                break
            relevant.update(callers)
        self.entries = [n for n in self.entries if n in relevant]
        # Only draw paths originating at an entry may classify a panel. A
        # disconnected helper, compute animation or click timer is not a UI loss.
        reachable = set(self.entries)
        for _ in range(16):
            callees = {e for name in reachable for k, e in self.commands[name]
                       if k == 'run' and e in relevant and e not in reachable}
            if not callees:
                break
            reachable.update(callees)
        self.selectors, self.pages = self._panel_inputs(reachable, evidence)
        self.dispatch = dispatch
        self.selectors.update(selector for selector, _ in dispatch.values())
        self.selectors.difference_update(self.mouse)
        # Visibility helpers may gate the entire menu without issuing a draw.
        # Include their guards as well, but not unrelated draw/compute passes.
        for _ in range(16):
            helpers = {e for n in relevant for k, e in self.commands.get(n, ())
                       if k == 'run' and e in self.commands and e not in relevant}
            if not helpers:
                break
            relevant.update(helpers)
        # A stop can be a named constant, but never a value subsequently
        # changed by a command list. Do not freeze clicks or hover timers.
        written = {k for section in relevant for k, _ in self.commands.get(section, ()) if k.startswith('$')}

        def settle(var, bound):
            if bound in written or re.search('click|hover|press', var):
                return
            stop = evaluate(bound, self.initial)
            if stop is not None and 0 < stop <= 60:
                self.initial[var] = max(stop, self.initial.get(var, 0))
                if var in evidence.transitions:
                    evidence.open_stops[var] = self.initial[var]

        for name, body in self.commands.items():
            for key, expr in body:
                if key.startswith('$draw_'):
                    if m := re.fullmatch(r'\(?\s*(\$\w+)\s*==\s*(-?\d+)\s*\)?', expr):
                        self.visibility[m[1]].add(int(m[2]))
                if name not in relevant:
                    continue
                if re.fullmatch(_OPEN_PROGRESS, key) and key in evidence.transitions:
                    clamp = _CLAMP_STOP.fullmatch(expr)
                    if clamp and (clamp[1] or clamp[3]) == key:
                        settle(key, clamp[5])
                if key not in ('if', 'elif'):
                    continue
                for var in _VAR.findall(expr):
                    if (_OPEN.fullmatch(var) or re.fullmatch(r'\$(?:[\\\w]+\\)?(?:active\d*|object_detected|mod_enabled|gui_lod0_seen)', var)
                            or (var in self.toggles and re.search(r'(?:menu|gui|panel|ui)_?(?:open|visible|enabled)|^\$help$', var))):
                        self.initial[var] = 1
                if m := re.search(r'(\$\w*slot_id)\s*==\s*(\$\\[\\\w]+\\active_slot)', expr):
                    if m[1] in self.initial:
                        self.initial[m[2]] = self.initial[m[1]]
                # Set opening interpolants to the authored upper stop, not an
                # arbitrary time (a 0.3 s ease and a unit ease are both common).
                if m := _OPEN_STOP.fullmatch(expr):
                    settle(m[1], m[2])
        for var in self.initial:
            if re.search(r'(?:hover|click|press)(?:ed)?(?:_t|_time|_anim|_active)?$', var):
                self.initial[var] = 0
        self.total = 0

    def _panel_inputs(self, reachable, evidence):
        """Trace layout inputs backwards; scope shader registers to each call.

        A clock used for unrelated character animation, or a stale register
        the panel shader never reads, is not evidence of animated UI.
        """
        deps = defaultdict(set)
        geometry = set()
        selectors = set()
        pages = set()
        feeds = []

        def terms_of(expr):
            terms = set(_VAR.findall(expr))
            if re.search(r'(?<![$\\\w])(?:time|frame_number)\b', expr):
                terms.add('time')
            return terms

        inputs = {}
        for name, (vs, ps) in self.shaders.items():
            if name not in reachable or not (binding := panel_inputs(vs, ps)):
                continue
            evidence.paths.update((vs, ps))
            overrides = {}
            for key, value in self.commands[name]:
                if key == 'draw':
                    break
                if _SCALAR.fullmatch(key) and not key.startswith('$'):
                    overrides[key] = terms_of(value)
            inputs[name] = (*binding, overrides)

        for name in reachable:
            body = self.commands[name]
            page_calls = {e for k, e in body if k == 'run' and e in reachable
                          and re.fullmatch(r'commandlistdrawpage\d+', e)}
            guards = []
            registers = {}
            local_pages = defaultdict(set)
            for key, expr in body:
                if key in ('if', 'elif', 'else', 'endif'):
                    if key == 'if':
                        guards.append(set())
                    if guards:
                        if key == 'endif':
                            guards.pop()
                        else:
                            guards[-1].update(_VAR.findall(expr))
                    continue
                key = key.removeprefix('local ').strip()
                scalar = _SCALAR.fullmatch(key)
                if scalar:
                    if key.startswith('$'):
                        deps[key].update(terms_of(expr))
                    else:
                        registers[key] = terms_of(expr)
                if ((key == 'run' and expr in reachable) or key == 'ps-t100'
                        or scalar and not key.startswith('$')):
                    for group in guards:
                        selectors.update(group)
                if key == 'run' and expr in reachable:
                    for group in guards:
                        for var in group:
                            if var.endswith('page'):
                                local_pages[var].add(expr)
                                if expr in page_calls and len(page_calls) > 1:
                                    pages.add(var)
                if key != 'run' or expr not in inputs:
                    continue
                row, lanes, launch, overrides = inputs[expr]
                vs, ps = self.shaders[expr]
                # A register set by the shader itself takes precedence over
                # the caller. Never join a lane from a different draw site.
                registers.update(overrides)
                for axis in 'xyzw':
                    geometry.update(registers.get(axis + row, ()))
                for lane in lanes:
                    if lane in registers:
                        feeds.append((ps, lane, registers[lane]))
                if launch:
                    feeds.append((vs, launch[0], registers.get(launch[0], set())))
                registers.clear()
            # A local subpage is still worth reporting even if the rest of
            # the dial is usable. Only full-page dispatch forces Flow.
            evidence.pages.update(var for var, calls in local_pages.items() if len(calls) > 1)

        def closure(roots, graph):
            found = set(roots)
            todo = list(found)
            while todo:
                for dep in graph.get(todo.pop(), ()):
                    if dep not in found:
                        found.add(dep)
                        todo.append(dep)
            return found

        layout = closure(geometry, deps)
        # Keep transitions (including their fades on otherwise static
        # controls) distinct from a free-running clock driving a shader.
        consumers = defaultdict(set)
        for var, terms in deps.items():
            for term in terms:
                consumers[term].add(var)
        timed = closure({'time'}, consumers)
        if 'time' in layout:
            changing = {v for v in layout & timed if v in deps.get(v, ()) and 'scroll' not in v}
            evidence.transitions.update(changing or {'time'})
        for var in timed:
            if re.fullmatch(_OPEN_PROGRESS, var) and var in deps.get(var, ()):
                for term in deps[var]:
                    consumers[term].discard(var)
        clock = closure({'time'}, consumers)
        for path, lane, terms in feeds:
            if terms & clock:
                evidence.timed_shaders[path].add(lane)
            elif terms & timed:
                evidence.transitions.update(terms & timed)
        for var in layout:
            if 'scroll' in var and var in deps.get(var, ()) and len(deps[var]) > 1:
                evidence.scroll.add(var)
        evidence.pages.update(pages)
        return closure(selectors, deps) | layout, pages

    def run(self, point=None, click=False):
        self.env = self.initial.copy()
        x, y = point or (-1., -1.)
        for axis, v, dim in [('x', x, 1920), ('y', y, 1080)]:
            self.env['cursor_' + axis] = v
            for prefix in ('cursor_screen_', 'cursor_window_'):
                self.env[prefix + axis] = v * dim
        self.env.update({key: float(click) for key in self.mouse})
        self.alias = {}
        self.resource = ''
        self.slot = None
        self.writes = set()
        self.draws = []
        self.draw_shaders = set()
        self.steps = 0
        for entry in self.entries:
            self._call(entry, 0)
        return self.draws, self.writes

    def _call(self, name, depth):
        if depth >= 16:
            raise _Unsupported
        local = {}
        active = True
        branches = []
        for key, expr in self.commands.get(name, ()):
            self.total += 1
            if self.total > 160000:
                raise _Unsupported
            if key == 'if':
                if len(branches) >= 64:
                    raise _Unsupported
                branches.append((active, False))
            if key in ('if', 'elif', 'else'):
                if not branches:
                    raise _Unsupported
                outer, taken = branches[-1]
                value = (1 if key == 'else' else evaluate(expr, self.env)) if outer and not taken else 0
                active = bool(value)
                # Unknown is not false: an unresolved branch cannot justify its else.
                branches[-1] = outer, taken or active or value is None
                continue
            if key == 'endif':
                if not branches:
                    raise _Unsupported
                active, _ = branches.pop()
                continue
            if not active:
                continue
            self.steps += 1
            if self.steps > 8000:
                raise _Unsupported
            if key == 'run':
                if expr in self.commands:
                    self._call(expr, depth + 1)
            elif key == 'draw' and name in self.shaders:
                self._draw(name)
            elif key == 'ps-t100':
                self.resource = expr.split()[-1] if expr else ''
            else:
                if key.startswith('local '):
                    key = key[6:].strip()
                    local.setdefault(key, (self.env.get(key), self.alias.get(key)))
                    expr = expr or '0'
                if not _SCALAR.fullmatch(key):
                    continue
                value = evaluate(expr, self.env)
                if value is None:
                    self.env.pop(key, None)
                else:
                    self.env[key] = value
                if _VAR.fullmatch(expr):
                    self.alias[key] = self.alias.get(expr, expr)
                else:
                    self.alias.pop(key, None)
                if key.startswith('$'):
                    self.writes.add(key)
                    if self.slot_key(key, 0) and not re.search(r'clicked|hover|hold|image_index', key):
                        self.slot = self.slot_key(key, int(value)) if value is not None and float(value).is_integer() else None
        if branches:
            raise _Unsupported
        for key, (value, source) in local.items():
            for table, old in ((self.env, value), (self.alias, source)):
                if old is None:
                    table.pop(key, None)
                else:
                    table[key] = old

    def _draw(self, name):
        result = shader_draw(*self.shaders[name], self.env)
        if not result:
            return
        kind, rect, uv = result
        x, y, w, h = rect
        if not (0 < w <= 4 and 0 < h <= 4 and abs(x) <= 4 and abs(y) <= 4):
            return
        path = None
        role = var = ''
        if kind == 'image':
            path = self.textures.get(self.resource)
            if not path:
                return
            stem = path.stem.casefold()
            if _HOVER.search(self.resource) or _HOVER.search(stem):
                role = 'hover'
            elif _FRAME.search(self.resource) or _FRAME.search(stem):
                role = 'frame'
            # Arc selectors schedule a fully faded edge cell for the next scroll step.
            if self.env.get('w88') == 0 and self.alias.get('w88', '').endswith('button_alpha'):
                return
            if w >= .98 and h >= .98 and re.search(r'overlay|mask|dim|black|fade', self.resource):
                return
        elif kind == 'slider':
            var = self.alias.get('z88', '')
        elif kind == 'color_picker':
            var = self.alias.get('x88', '')
        elif kind == 'shape':
            # A procedural rail followed by a variable-width fill and handle.
            candidates = {v for k, v in self.alias.items() if k.endswith('slider_value')}
            if len(candidates) != 1 or w * 1920 < 6 * h * 1080:
                return
            var = candidates.pop()
        if len(self.draws) >= 512:
            raise _Unsupported
        self.draws.append(DrawCall(kind, rect, path, uv, self.slot, var, role, len(self.draws)))
        self.draw_shaders.update(self.shaders[name])


def overlap(a: Rect, b: Rect) -> float:
    x, y, w, h = a
    u, v, r, s = b
    area = max(0, min(x+w, u+r)-max(x, u)) * max(0, min(y+h, v+s)-max(y, v))
    return area / (w*h+r*s-area) if area else 0


def evaluate_frame(sections: list[IniSection], external: dict, shaders: dict, textures: dict,
                   slots: dict, slot_key, evidence: PanelEvidence, dispatch: dict) -> Frame | None:
    if not shaders:
        return None
    try:
        program = _Program(sections, external, shaders, textures, slot_key, evidence, dispatch)
        frame = _capture(program, slots)
    except _Unsupported:
        return None
    if not frame:
        return None
    frame.selectors = {key: program.initial[key] for key in program.selectors if key in program.initial}
    frame.pages = program.pages
    frame.dispatch_targets = {target for _, branches in dispatch.values() for target, _ in branches}
    if frame.selectors:
        # Defer probes until the caller has joined the final writable EFF
        # domains. Reuse the parsed program and its cumulative step budget.
        def replay(key, value):
            old = program.initial[key]
            program.initial[key] = value
            try:
                return _capture(program, slots, key)
            finally:
                program.initial[key] = old

        frame.replay = replay
    return frame


def _capture(program, slots, selector=None):
    try:
        draws, writes = program.run()
        if selector in writes:
            return None
        if not draws:
            return None
        if program.dispatch:
            slots = dict(slots)
            for slot, (key, branches) in program.dispatch.items():
                if key not in program.initial or key in writes:
                    continue
                current = program.initial[key]
                slots[slot] = {target for target, guards in branches
                               if all((current == n) != neg for n, neg in guards)}
        frame = Frame(draws, slots, program.visibility, shaders=program.draw_shaders)
        # A single probe supplies a hover frame for every use of the same
        # authored slot template. Never join unrelated slots by image name.
        hover = {}
        framed = {d.slot for d in draws if d.role == 'frame'}
        bound_frames = {d.order for d in draws if d.role == 'frame' and d.slot in slots and slots[d.slot]}
        for draw in draws:
            if draw.kind != 'image' or draw.role == 'hover':
                continue
            x, y, w, h = draw.rect
            centre = x + w / 2, y + h / 2
            if draw.order in bound_frames or (draw.slot in slots and draw.slot not in framed):
                template = draw.path if draw.role == 'frame' else draw.slot[0]
                if template not in hover:
                    probe, _ = program.run(centre)
                    hover[template] = next((d.path for d in probe if d.role == 'hover'
                                            and overlap(d.rect, draw.rect) > .7), None)
                draw.hover = hover[template]
            elif not draw.slot and program.mouse and not draw.role and max(w, h) < .5 and not slots:
                # Some menus have no numeric dispatch: prove the target with
                # the difference between pointer-only and pressed-at-centre.
                _, rest = program.run(centre)
                _, pressed = program.run(centre, True)
                changed = pressed - rest - program.mouse
                if len(changed) == 1:
                    draw.variable = changed.pop()
        return frame
    except _Unsupported:
        return None
