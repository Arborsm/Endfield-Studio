"""``zenkashiki_overlay`` adapter: an additive redraw becomes emission, not a Part.

Some mods draw a piece of the model a second time on top of itself with
``blend = ADD <src> ONE`` and a pixel shader of their own, to add a glow or
a pattern that moves.  The first case in the sample library is Liino Moonlit
Violet's ``[CustomShader_Zenkashiki_Tou]`` (``mod.ini:706–713``): it binds
``zenkashiki_overlay.hlsl``, feeds it ``x100 = time`` and two constants of
its own, and redraws ``drawindexed = 2841, 13608`` -- the same index range
component 15 draws just before (``mod.ini:687–688``).

That is a second shading of geometry that is already drawn, not new geometry,
so it must not become a Part of its own (roadmap 3.3).  EFF has no way to run
the shader, and nothing here can sample it, so no bake of it exists: the
overlay is not carried into the export.  This adapter reads the mod, names
the overlay, the base draws it sits on and the parameters it reads, and
says what an emission baked from one frame of it would lose.  It changes
nothing.

An overlay is recognised by its shape, not its name: a ``[CustomShader*]``
section whose blend adds to the frame (``ADD ... ONE``) and that draws an
index range some component also draws.  The shader, when the mod ships it, is
graded by ``effect_planner`` (``overlay_additive``) and the IniParams rows
it reads are reported with the values the section binds to them.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from studio.pipeline.adapters import Adapter, AdapterContext, register_adapter
from studio.pipeline.adapters.ini_lines import code, section_line_offsets, section_source
from studio.pipeline.efmi.expressions import eval_default_expression
from studio.pipeline.efmi.effect_planner import ShaderEffectPlan, analyze_mod_effects

__all__ = ['decide_zenkashiki_overlay', 'scan_additive_overlays']

#: ``blend = ADD <src> <dst>``: the frame keeps what it had and the shader's
#: colour is added to it, so the redraw brightens the draw beneath.
_ADDITIVE_RE = re.compile(r'^\s*blend\s*=\s*ADD\s+\S+\s+ONE\b', re.IGNORECASE)
_DRAW_RE = re.compile(r'^\s*drawindexed\s*=\s*(\d+)\s*,\s*(\d+)\s*,', re.IGNORECASE)
_RUN_RE = re.compile(r'^\s*run\s*=\s*(\S.*?)\s*$', re.IGNORECASE)
_STAGE_RE = re.compile(r'^\s*(ps|vs|cs)\s*=\s*(.*?)\s*$', re.IGNORECASE)
_PARAM_RE = re.compile(r'^\s*([xyzw])\s*(\d+)\s*=\s*(.*?)\s*$', re.IGNORECASE)
_TIME_RE = re.compile(r'^(?:time|FRAME_NUMBER)$', re.IGNORECASE)
_IF_RE = re.compile(r'^\s*if\s+(.*?\S)\s*$')
_ELIF_RE = re.compile(r'^\s*elif\s+(.*?\S)\s*$')
_ELSE_RE = re.compile(r'^\s*else\s*$')
_ENDIF_RE = re.compile(r'^\s*endif\s*$')
_VARIABLE_RE = re.compile(r'\$\w+')
_HLSL_RE = re.compile(r'\.hlsl$', re.IGNORECASE)


def _guards(lines: list[str], index: int) -> list[str]:
    """Return the ``if`` conditions open around ``lines[index]``.

    An ``if`` opens a branch, an ``elif`` / ``else`` swaps the condition of the
    innermost open one, an ``endif`` closes the innermost.
    """
    stack: list[str] = []
    for raw in lines[:index]:
        line = code(raw)
        opened = _IF_RE.match(line)
        if opened:
            stack.append(opened.group(1))
            continue
        elif _ELIF_RE.match(line):
            if stack:
                stack[-1] = _ELIF_RE.match(line).group(1)  # type: ignore[union-attr]
            continue
        elif _ELSE_RE.match(line):
            if stack:
                stack[-1] = 'else'
            continue
        elif _ENDIF_RE.match(line):
            if stack:
                stack.pop()
            continue
    return stack


def _param_kind(value: str, defaults: dict[str, Any]) -> tuple[str, Any]:
    """Return ``(kind, value)`` of an IniParams binding.

    ``time``: the game clock.  ``constant``: a number, ``value`` is it.
    ``variable``: the author's variable, ``value`` its default (``None`` when
    the mod gives none).
    """
    if _TIME_RE.match(value):
        return 'time', None
    if not _VARIABLE_RE.search(value):
        return 'constant', eval_default_expression(value, {})
    # An unknown variable evaluates to 0, which is not a default the mod gave.
    known = {str(key).casefold() for key in defaults}
    if any(v.casefold() not in known for v in _VARIABLE_RE.findall(value)):
        return 'variable', None
    return 'variable', eval_default_expression(value, defaults)


def _shader_category(shader_plan: ShaderEffectPlan) -> str:
    """Map capability plan onto the legacy overlay evidence label."""
    cap_kinds = {cap.kind for cap in shader_plan.capabilities}
    if 'additive_overlay' in cap_kinds:
        return 'overlay_additive'
    if 'ui_panel' in cap_kinds:
        return 'ui_panel'
    if 'screen_space_effect' in cap_kinds:
        return 'screen_space_postprocess'
    if 'vertex_displacement' in cap_kinds:
        return 'vertex_deform_compute'
    if 'dynamic_time_color' in cap_kinds:
        return 'time_param_anim'
    if 'static_color_tex_op' in cap_kinds or 'alpha_test' in cap_kinds:
        return 'static_texture'
    return shader_plan.capabilities[0].kind if shader_plan.capabilities else 'unknown'


def scan_additive_overlays(context: AdapterContext) -> dict[str, Any]:
    """Return every additive redraw in the mod.

    Each overlay carries its file, section and line, the blend line, the
    shader it binds and what ``effect_planner`` makes of it (``None`` when
    the mod does not ship the file), the index range it redraws, the
    components whose planned draws cover that range, the sections that run
    it and under which ``if`` guards, and the IniParams rows it feeds.
    """
    parsed = context.parse()
    mod_root = Path(context.mod_root)
    sections = parsed.all_sections
    offsets = section_line_offsets(mod_root, sections)
    by_name: dict[str, list[Any]] = {}
    for section in sections:
        by_name.setdefault(section.name.casefold(), []).append(section)

    effect_plan = analyze_mod_effects(
        mod_root, shader_cache=context.extras.setdefault('shader_analysis_cache', {}),
    )
    file_time_rows = set(effect_plan.pass_graph.file_time_rows)
    graded: dict[str, dict[str, Any]] = {}
    for shader_plan in effect_plan.shaders:
        analysis = shader_plan.analysis
        ini_reads = list(analysis.ini_params_reads)
        time_indices = sorted(
            (file_time_rows & set(ini_reads)) | set(analysis.text_time_indices)
        )
        graded[shader_plan.filename.casefold()] = {
            'filename': shader_plan.filename,
            'category': _shader_category(shader_plan),
            'downgrade': '; '.join(d.why_not_exact for d in shader_plan.diagnostics),
            'reasons': [d.effect_summary for d in shader_plan.diagnostics],
            'ini_params_reads': ini_reads,
            'time_indices': time_indices,
            'text_time_indices': list(analysis.text_time_indices),
            'render_targets': analysis.render_targets,
            'uav_writes': analysis.uav_writes,
            'ini_sections': list(shader_plan.ini_sections),
        }

    overlays: list[dict[str, Any]] = []
    for section in sections:
        offset = offsets.get(id(section), 0)
        blend: tuple[int, str] | None = None
        draws: list[tuple[int, int, int]] = []
        stages: dict[str, tuple[int, str]] = {}
        params: dict[int, dict[str, tuple[int, str]]] = {}
        for index, raw in enumerate(section.lines, start=1):
            line = code(raw)
            if _ADDITIVE_RE.match(line):
                blend = (offset + index, line.strip())
            draw = _DRAW_RE.match(line)
            if draw:
                draws.append((offset + index, int(draw.group(1)), int(draw.group(2))))
                continue
            stage = _STAGE_RE.match(line)
            if stage:
                stages[stage.group(1).lower()] = (offset + index, stage.group(2).strip())
                continue
            param = _PARAM_RE.match(line)
            if param:
                params.setdefault(int(param.group(2)), {})[param.group(1).lower()] = (
                    offset + index, param.group(3).strip(),
                )
        if blend is None or not draws:
            continue

        shader: dict[str, Any] = {'stage': '', 'value': '', 'line': 0, 'shipped': False}
        for stage in ('ps', 'cs', 'vs'):
            if stage in stages and _HLSL_RE.search(stages[stage][1].split(';')[0]):
                shader = {
                    'stage': stage, 'value': stages[stage][1],
                    'line': stages[stage][0], 'shipped': False,
                }
                break
        if shader['value']:
            # ``analyze_mod_effects`` records each user of a shader as ``<rel_ini>:<section>``,
            # which tells this section's binding from another section's.
            rel_ref = f"{section_source(mod_root, section)}:{section.name}"
            base_ref = f"{Path(section.source_ini).name}:{section.name}"
            for entry in graded.values():
                if rel_ref in entry['ini_sections'] or base_ref in entry['ini_sections']:
                    shader.update({
                        key: entry[key] for key in (
                            'filename', 'category', 'downgrade', 'reasons',
                            'ini_params_reads', 'time_indices', 'text_time_indices',
                            'render_targets', 'uav_writes',
                        )
                    })
                    shader['shipped'] = True
                    break

        defaults = {str(key): value for key, value in (parsed.defaults or {}).items()}
        rows: list[dict[str, Any]] = []
        read_rows = set(shader.get('ini_params_reads') or ()) if shader['shipped'] else set(params)
        for row in sorted(read_rows & set(params)):
            for component, (line, value) in sorted(params[row].items()):
                kind, resolved = _param_kind(value, defaults)
                rows.append({
                    'row': row, 'component': component, 'line': line, 'value': value,
                    'kind': kind, 'default': resolved,
                })

        callers: list[dict[str, Any]] = []
        for caller in sections:
            caller_offset = offsets.get(id(caller), 0)
            for index, raw in enumerate(caller.lines, start=1):
                run = _RUN_RE.match(code(raw))
                if run and run.group(1).casefold() == section.name.casefold():
                    callers.append({
                        'file': section_source(mod_root, caller),
                        'section': caller.name,
                        'line': caller_offset + index,
                        'guards': _guards(caller.lines, index - 1),
                    })

        ranges = {(count, first) for _line, count, first in draws}
        # The parser may plan the overlay itself as a draw of the component
        # (its mesh name is the overlay's section).  That draw is the overlay,
        # not something it sits on, so it is told apart from the base draws.
        own = section.name.casefold()
        planned = [
            draw for component in parsed.components.values() for draw in component.draws
            if draw.mesh_name.casefold() == own
        ]
        base: dict[tuple[int, int], list[str]] = {}
        for component_id, component in sorted(parsed.components.items()):
            for draw in component.draws:
                if (draw.count, draw.first) in ranges and draw.mesh_name.casefold() != own:
                    base.setdefault((draw.count, draw.first), []).append(f'C{component_id}')
        overlays.append({
            'file': section_source(mod_root, section),
            'section': section.name,
            'header_line': offset,
            'blend_line': blend[0],
            'blend': blend[1],
            'draws': [{'line': line, 'count': count, 'first': first} for line, count, first in draws],
            'shader': shader,
            'params': rows,
            'callers': callers,
            'base_components': sorted({name for names in base.values() for name in names}),
            'planned_as_draw': bool(planned),
        })
    return {'overlays': overlays}


def _number(value: Any) -> str:
    return f'{value:g}' if isinstance(value, (int, float)) else str(value)


def decide_zenkashiki_overlay(
    evidence: dict[str, Any],
) -> tuple[list[str], list[str], list[str]]:
    """Name each overlay and the emission it is not baked into, and what freezing it would lose.

    Returns ``(applied, downgrade, warnings)``.  ``applied`` holds one line
    per overlay that sits on a planned draw; ``downgrade`` one line per
    property of it that a static emission cannot hold, and per overlay that
    has no draw to sit on.
    """
    applied: list[str] = []
    downgrade: list[str] = []
    warnings: list[str] = []
    for overlay in evidence['overlays']:
        where = f"{overlay['file']}:{overlay['section']}:{overlay['header_line']}"
        ranges = ', '.join(f"{d['count']}@{d['first']}" for d in overlay['draws'])
        shader = overlay['shader']
        base = ','.join(overlay['base_components'])

        if overlay['planned_as_draw']:
            downgrade.append(
                f'{where}: the parser plans this additive redraw as a draw of its own; '
                f'it must not become a Part, it is {ranges} drawn again'
            )
        if not base:
            downgrade.append(
                f'{where}: additive redraw of {ranges} has no planned draw of that range to '
                f'sit on; there is no Part whose emission could hold it, so it is dropped '
                f'and no Part is added for it'
            )
            continue

        category = shader.get('category') if shader['shipped'] else None
        if not shader['value']:
            warnings.append(f'{where}: the additive section binds no .hlsl shader')
        elif not shader['shipped']:
            warnings.append(
                f"{where}: shader {shader['value']} is not in the mod; its colour "
                f'cannot be read, so the overlay is not baked'
            )
        applied.append(
            f'{where}: additive redraw of {ranges} ({blend_text(overlay)}) over the '
            f'{base} draw of the same range, classified '
            f'{category or "ungraded (shader not shipped)"}; not baked: the '
            f'overlay is left out of the emission of the Part that draws it, '
            f'no Part added'
        )

        clocks = [row for row in overlay['params'] if row['kind'] == 'time']
        frozen = [row for row in overlay['params'] if row['kind'] != 'time']
        if clocks:
            bound = ', '.join(f"{row['component']}{row['row']} = {row['value']}" for row in clocks)
            downgrade.append(
                f'{where}: {bound} drive the shader per frame; a static emission '
                f'would be one frame of it, so the motion would be lost'
            )
        for row in frozen:
            name = f"{row['component']}{row['row']} = {row['value']}"
            if row['kind'] == 'variable':
                if row['default'] is None:
                    warnings.append(f'{where}: {name} has no default in the mod')
                    downgrade.append(f'{where}: {name} would be frozen at an unknown value')
                else:
                    downgrade.append(
                        f'{where}: {name} would be frozen at its default {_number(row["default"])}'
                    )
            else:
                downgrade.append(f'{where}: {name} would be kept as a constant')
        for caller in overlay['callers']:
            gates = [guard for guard in caller['guards'] if guard != 'else']
            if not gates:
                continue
            downgrade.append(
                f"{caller['file']}:{caller['section']}:{caller['line']}: the overlay runs "
                f"under {' && '.join(gates)} while the {base} draw does not; an emission "
                f'baked into that draw would show in every state, so the states '
                f'without the overlay would lose it'
            )
    return applied, downgrade, warnings


def blend_text(overlay: dict[str, Any]) -> str:
    """Return the blend line's factors, without the key: ``ADD SRC_ALPHA ONE``."""
    return overlay['blend'].split('=', 1)[1].strip()


def _evidence(context: AdapterContext) -> dict[str, Any]:
    found = scan_additive_overlays(context)
    overlays = found['overlays']
    return {
        'overlay_count': len(overlays),
        'shaders': sorted({
            overlay['shader']['value'] for overlay in overlays if overlay['shader']['value']
        }),
        'categories': sorted({
            overlay['shader']['category'] for overlay in overlays
            if overlay['shader']['shipped'] and overlay['shader'].get('category')
        }),
        'overlays': overlays,
    }


def _preconditions(context: AdapterContext) -> dict[str, bool]:
    evidence = context.extras['evidence']
    return {'additive_overlay_present': evidence['overlay_count'] > 0}


def _apply(context: AdapterContext) -> tuple[list[str], list[str], list[str], list[str], list[str]]:
    applied, downgrade, warnings = decide_zenkashiki_overlay(context.extras['evidence'])
    return applied, [], [], downgrade, warnings


register_adapter(Adapter(
    name='zenkashiki_overlay',
    description=(
        'name every additive redraw of already-drawn geometry, and what an '
        'emission baked from one frame of it would lose instead of a Part'
    ),
    evidence=_evidence,
    preconditions=_preconditions,
    apply=_apply,
))
