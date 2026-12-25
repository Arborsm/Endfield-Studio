"""``efmittl_translucency`` adapter: what an EFMI TTL call keeps in an EFF material.

EFMI TTL (Caverabbit's translucency library, 0.5.7 archived under
``reference/upstream/EFMITTL``) is an external mod the author does not ship.
The author's mod only stages a draw for it: ``$\\EFMITTL\\alpha`` (a
pre-saturation multiplier, default 1), ``Resource\\EFMITTL\\Mask`` with
``$\\EFMITTL\\mask_channel`` (0 R / 1 G / 2 B / 3 A), the required
``$\\EFMITTL\\count`` / ``first``, then ``run = CommandList\\EFMITTL\\Draw``.
The library captures the lit pass of that index range into a depth-sorted
layer and composites it over the scene, each pixel at
``saturate(alpha * mask[channel])``.

So the opacity of a TTL draw is ``alpha`` scaled by a mask channel, and
``alpha`` is either a number or the author's own opacity variable.  EFF has
one transparent material per Part and no per-pixel runtime opacity, so the
export bakes ``saturate(alpha * mask)`` into the diffuse texture
(``entry.py``, ``bake_ttl_diffuse``).  This adapter reads the mod and says
what that bake keeps: a static opacity, or the discrete steps of the author's
opacity key; and what it loses: a slider's values between the steps, a mask
channel chosen per branch, the author's own pixel shader wrapped around the
call, and the library's depth-sorted compositing.  It changes nothing.

Recognised spellings, all taken from the sample library (Arcane,
Typhoeus: Nya Tech):

* ``$\\EFMITTL\\<name> = <value>`` and ``Resource\\EFMITTL\\<Name> = ref
  <Resource>``, in a draw command list or in a ``[CustomShader*]`` section
  that wraps the call in the author's own pixel shader.
* ``run = CommandList\\EFMITTL\\Draw``, direct or through that wrapper.
"""
from __future__ import annotations

import math
import re
from typing import Any

from studio.pipeline.adapters import Adapter, AdapterContext, register_adapter
from studio.pipeline.adapters.ini_lines import code, inactive_lod_sections, section_line_offsets, section_source
from studio.pipeline.efmi.expressions import eval_default_expression
from studio.pipeline.efmi.material_decisions import (
    MaterialDecision,
    MaterialParamRule,
    OpacityDecision,
    OpacityLevel,
)

__all__ = [
    'analyse_alpha',
    'decide_efmittl_opacity',
    'decide_efmittl_translucency',
    'scan_efmittl_calls',
]

#: Parameters the library reads before ``CommandList\\EFMITTL\\Draw``
#: (``translucency.ini:6–11``); every other name is not part of its interface.
LIBRARY_PARAMS = ('alpha', 'mask_channel', 'mask_invert', 'count', 'first')
MASK_CHANNELS = {0: 'R', 1: 'G', 2: 'B', 3: 'A'}
_LIBRARY_PARAMS = {name.casefold() for name in LIBRARY_PARAMS}

_SETTING_RE = re.compile(r'^\s*\$\\EFMITTL\\(\w+)\s*=\s*(.*?)\s*$', re.IGNORECASE)
_MASK_RE = re.compile(
    r'^\s*(Resource\\EFMITTL\\Mask)\s*=\s*(?:(?:ref|res|reference)\s+)?(.*?)\s*$',
    re.IGNORECASE,
)
_CALL_RE = re.compile(r'^\s*run\s*=\s*CommandList\\EFMITTL\\Draw\b', re.IGNORECASE)
_STAGE_RE = re.compile(r'^\s*(ps|vs)\s*=\s*(?!null\b)(\S.*?)\s*$', re.IGNORECASE)
_VARIABLE_RE = re.compile(r'\$\w+')
# ``$var = 0.8`` or ``$var = 1,0.85,0.7``: a value, not a formula.
_LITERAL_RE = re.compile(r'^[-+.\dEe\s,]+$')
_ASSIGNMENT_RE = re.compile(r'^\s*(\$\w+)\s*=\s*(.*?)\s*$')


def scan_efmittl_calls(context: AdapterContext) -> dict[str, Any]:
    """Return every EFMITTL hand-off in the mod and the draws it plans.

    ``settings`` are the ``$\\EFMITTL\\*`` / ``Resource\\EFMITTL\\Mask`` lines,
    ``calls`` the ``run = CommandList\\EFMITTL\\Draw`` lines (with the mod's
    own shader stages bound in that section, when it wraps the call), and
    ``draws`` the TTL draws the parser planned for a library call, each
    with the alpha it resolves to by default.  ``borrowed`` are planned TTL
    draws that no ``CommandList\\EFMITTL\\Draw`` call produced: the parser
    lends its TTL-opacity path to a mask on a high pixel-shader slot
    (``ps-t1xx``), which is not the library.  ``unknown`` are planned TTL
    draws whose origin the parser could not determine (reported as
    "undetermined origin"); the legacy commented ``;EFMI TTL:`` form is one.
    The parser marks each draw with which of the three it is
    (``DrawRange.ttl_source``).
    ``line`` is the 1-based line in ``file``.
    """
    parsed = context.parse()
    sections = parsed.all_sections
    offsets = section_line_offsets(context.mod_root, sections)
    settings: list[dict[str, Any]] = []
    calls: list[dict[str, Any]] = []
    for section in sections:
        offset = offsets.get(id(section), 0)
        stages: dict[str, str] = {}
        for index, raw in enumerate(section.lines, start=1):
            line = code(raw)
            setting = _SETTING_RE.match(line)
            mask = None if setting else _MASK_RE.match(line)
            if setting or mask:
                assert setting or mask
                if setting and setting.group(1).casefold() not in _LIBRARY_PARAMS:
                    continue
                match = setting or mask
                assert match is not None
                settings.append({
                    'file': section_source(context.mod_root, section),
                    'section': section.name,
                    'line': offset + index,
                    'name': 'Mask' if mask else setting.group(1),
                    'value': match.group(2).strip(),
                })
            elif _CALL_RE.match(line):
                calls.append({
                    'file': section_source(context.mod_root, section),
                    'section': section.name,
                    'line': offset + index,
                    'shader_stages': dict(stages),
                })
            else:
                stage = _STAGE_RE.match(line)
                if stage:
                    stages[stage.group(1).lower()] = stage.group(2)

    draws: list[dict[str, Any]] = []
    borrowed: list[dict[str, Any]] = []
    unknown: list[dict[str, Any]] = []
    for component_id, component in sorted(parsed.components.items()):
        for draw in component.draws:
            if not draw.ttl:
                continue
            # Only a draw the parser saw a ``CommandList\EFMITTL\Draw`` call
            # behind is the library's.  A mask the parser lent its
            # TTL-opacity path to, and a TTL draw of undetermined origin,
            # are not, whatever else the mod calls.
            target = (
                draws if draw.ttl_source == 'library'
                else borrowed if draw.ttl_source == 'borrowed'
                else unknown
            )
            # The parser keeps a mask only when its resource resolves to a file,
            # so the name is read from the INI line that staged it instead.
            mask_resource = next(
                (s['value'] for s in settings if s['name'] == 'Mask'
                 and s['value'].casefold() != 'null'),
                (draw.texture_refs or {}).get('Mask') or '',
            )
            target.append({
                'component_id': component_id,
                'count': draw.count,
                'first': draw.first,
                'mesh_name': draw.mesh_name,
                'conditions': list(draw.conditions),
                'alpha': draw.ttl_alpha,
                'alpha_expr': draw.ttl_alpha_expr,
                'mask_channel': draw.ttl_mask_channel,
                'mask_resource': mask_resource,
                'mask_file': _filename(parsed, mask_resource) if mask_resource.casefold() != 'null' else None,
                'alpha_analysis': analyse_alpha(draw.ttl_alpha_expr, draw.ttl_alpha, parsed),
            })
    return {
        'settings': settings, 'calls': calls, 'draws': draws,
        'borrowed': borrowed, 'unknown': unknown,
    }


def decide_efmittl_opacity(parsed: Any, evidence: dict[str, Any]) -> list[MaterialDecision]:
    """Return one :class:`MaterialDecision` per library TTL draw: its opacity.

    The verdict is the one the report names: a static alpha, the steps of the
    author's opacity key, a runtime formula's default, or nothing staged.  The
    exporter bakes the diffuse at exactly these values, so a draw decided here
    exports as it did before the decision channel.  Masked draws the parser
    lent the TTL path to (``evidence['borrowed']``) are not decided, nor is a
    TTL draw whose origin the parser could not determine
    (``evidence['unknown']``): their bake stays on the fallback path.
    """
    decided: list[MaterialDecision] = []
    for component in sorted(parsed.components.values(), key=lambda c: c.component_id):
        for source_index, draw in enumerate(component.draws):
            if not draw.ttl or draw.ttl_source != 'library':
                continue
            analysis = analyse_alpha(draw.ttl_alpha_expr, draw.ttl_alpha, parsed)
            kind = analysis['kind']
            channel = draw.ttl_mask_channel
            slider_var = str(analysis.get('slider_variable') or '')
            slider_default = analysis.get('slider_default')
            param_rules: list[MaterialParamRule] = []
            if slider_var and isinstance(slider_default, (int, float)):
                norm = float(slider_default)
                if norm > 0:
                    expr = f'clamp({slider_var} / {norm:g}, 0, 1)'
                    param_rules.append(MaterialParamRule(
                        target_prop='_BaseColor',
                        prop_kind='color',
                        component='a',
                        expr=expr,
                        variable=slider_var,
                        default=norm,
                        min_val=analysis.get('slider_min'),
                        max_val=analysis.get('slider_max'),
                        ui_label='Opacity',
                    ))
            decided.append(MaterialDecision(
                component_id=draw.component_id,
                source_index=source_index,
                source='efmittl_translucency',
                opacity=OpacityDecision(
                    kind='static' if kind == 'literal' else kind,
                    # The alpha at the mod's defaults: for a key, the one
                    # bake when no switch state is written.  ``ttl_alpha`` is
                    # the parser's own reading of the staged expression, the
                    # value the exporter's fallback path bakes.
                    alpha=_bake_alpha(draw.ttl_alpha if kind != 'unset' else None),
                    mask=(draw.texture_refs or {}).get('Mask') or '',
                    variable=analysis['variables'][0] if kind == 'cycle' else '',
                    mask_channel=channel if channel in MASK_CHANNELS else 0,
                    levels=tuple(
                        OpacityLevel(float(level['value']), _bake_alpha(level['alpha']))
                        for level in analysis.get('levels') or ()
                    ) if kind == 'cycle' else (),
                    slider_var=slider_var,
                    slider_min=analysis.get('slider_min'),
                    slider_max=analysis.get('slider_max'),
                    slider_default=slider_default if isinstance(slider_default, (int, float)) else None,
                ),
                param_rules=tuple(param_rules),
            ))
    return decided


def _bake_alpha(value: Any) -> float | None:
    """The alpha the bake uses for ``value``: non-negative, or nothing."""
    return max(0.0, float(value)) if isinstance(value, (int, float)) else None


def _filename(parsed: Any, resource: str) -> str | None:
    definition = (parsed.resources or {}).get(resource)
    if definition is None:
        folded = {name.casefold(): value for name, value in (parsed.resources or {}).items()}
        definition = folded.get(resource.casefold())
    return getattr(definition, 'filename', None) or None


def analyse_alpha(expr: str | None, literal: float | None, parsed: Any) -> dict[str, Any]:
    """Say what kind of value ``$\\EFMITTL\\alpha`` is.

    ``literal``: a number, ``value`` is it (the parser has already evaluated
    it into ``literal``).  ``cycle``: a formula in exactly
    one variable the mod cycles with a key, ``levels`` are the variable's
    values and the alpha each gives.  ``runtime``: anything else, which only
    its default value can stand for.  A cycle variable that another line
    sets by a formula (a menu slider) also lists those ``continuous_writers``.
    """
    if not expr:
        if literal is None:
            return {'kind': 'unset', 'value': None, 'variables': []}
        return {'kind': 'literal', 'value': literal, 'variables': []}
    variables = sorted(set(_VARIABLE_RE.findall(expr)))
    if not variables:
        return {'kind': 'literal', 'value': eval_default_expression(expr, {}), 'variables': []}
    defaults = {str(key): value for key, value in (parsed.defaults or {}).items()}
    folded = {str(key).casefold(): key for key in (parsed.float_key_swaps or {})}
    if len(variables) == 1 and variables[0].casefold() in folded:
        variable = folded[variables[0].casefold()]
        levels = []
        for value in parsed.float_key_swaps[variable]:
            alpha = eval_default_expression(expr, {**defaults, variable: value})
            levels.append({'value': value, 'alpha': alpha})
        result = {
            'kind': 'cycle',
            'variables': [variable],
            'default': defaults.get(variable),
            'levels': levels,
            'continuous_writers': _continuous_writers(parsed, variable),
        }
        has_key = _variable_has_key_cycle(parsed, variable)
        slider_default = defaults.get(variable)
        if (
            not has_key
            and isinstance(slider_default, (int, float))
            and math.isfinite(float(slider_default))
            and levels
        ):
            values = [float(level['value']) for level in levels]
            result.update({
                'slider_variable': variable,
                'slider_default': float(slider_default),
                'slider_min': min(values),
                'slider_max': max(values),
            })
        return result
    # An unknown variable evaluates to 0, which would read as "invisible";
    # the default is only real when every variable in the formula has one.
    known = {str(key).casefold() for key in defaults}
    default = (
        eval_default_expression(expr, defaults)
        if all(variable.casefold() in known for variable in variables) else None
    )
    return {
        'kind': 'runtime',
        'variables': variables,
        'value': max(0.0, float(default)) if isinstance(default, (int, float)) else None,
    }


def _variable_has_key_cycle(parsed: Any, variable: str) -> bool:
    """True when a ``[Key*]`` section declares a cycle for ``variable``."""
    target = variable.casefold()
    sections = getattr(parsed, 'all_sections', None) or getattr(parsed, 'sections', [])
    for section in sections or ():
        if not str(section.name).casefold().startswith('key'):
            continue
        for key in (section.kv or {}):
            if str(key).casefold() == target:
                return True
        for raw in getattr(section, 'lines', ()) or ():
            line = code(raw)
            if line.casefold().startswith(target + ' ') or line.casefold().startswith(target + '='):
                return True
    return False


def _continuous_writers(parsed: Any, variable: str) -> list[dict[str, Any]]:
    """Lines that set ``variable`` by a formula rather than a plain value."""
    target = variable.casefold()
    writers: list[dict[str, Any]] = []
    sections = parsed.all_sections or parsed.sections or []
    offsets = section_line_offsets(parsed.root, sections)
    for section in sections:
        offset = offsets.get(id(section), 0)
        for index, raw in enumerate(section.lines, start=1):
            assignment = _ASSIGNMENT_RE.match(code(raw))
            if not assignment or assignment.group(1).casefold() != target:
                continue
            if _LITERAL_RE.fullmatch(assignment.group(2)):
                continue
            writers.append({
                'file': section_source(parsed.root, section),
                'section': section.name,
                'line': offset + index,
                'value': assignment.group(2),
            })
    return writers


def _levels_text(levels: list[dict[str, Any]]) -> str:
    alphas = [level['alpha'] for level in levels]
    known = [alpha for alpha in alphas if alpha is not None]
    if not known:
        return f'{len(levels)} steps'
    low, high = min(known), max(known)
    return f'{len(levels)} steps, alpha {low:g}–{high:g}'


def decide_efmittl_translucency(
    evidence: dict[str, Any],
    stepped_allowed: bool = True,
) -> tuple[list[str], list[str], list[str]]:
    """Name what the EFF side keeps of every TTL draw, and what it loses.

    Returns ``(applied, downgrade, warnings)``.  ``applied`` holds one line
    per TTL index range with the opacity the diffuse bake keeps;
    ``downgrade`` one line per property of the draw that bake cannot hold.
    ``stepped_allowed`` is whether the exporter may write one diffuse per
    switch state (colour switches on); without it every opacity key is one
    bake, and the line says so.
    """
    applied: list[str] = []
    downgrade: list[str] = []
    warnings: list[str] = []
    draws = evidence['draws']
    settings = evidence['settings']
    calls = evidence['calls']

    ranges: dict[tuple[int, int, str, int | None], list[dict[str, Any]]] = {}
    for draw in draws:
        key = (draw['count'], draw['first'], draw['alpha_expr'] or '', draw['mask_channel'])
        ranges.setdefault(key, []).append(draw)
    # Two draws of one range can differ only in ``mask_channel``, once set
    # (an inherited mask always plans 0) and once not (``None``); ``int`` and
    # ``None`` do not order, so unset sorts first.
    def order(item: tuple[tuple[Any, ...], list[dict[str, Any]]]) -> tuple[Any, ...]:
        count, first, expr, channel = item[0]
        return (count, first, expr, channel is not None, channel or 0)

    for (count, first, expr, channel), group in sorted(ranges.items(), key=order):
        components = ','.join(f"C{draw['component_id']}" for draw in group)
        label = f'{components} {count}@{first}'
        analysis = group[0]['alpha_analysis']
        # The INI line that staged this draw's alpha: its expression, or for a
        # literal the one line whose value evaluates to the parser's number.
        alphas = [s for s in settings if s['name'].casefold() == 'alpha']
        source = next((s for s in alphas if s['value'] == expr), None)
        if source is None and analysis['kind'] == 'literal' and analysis['value'] is not None:
            source = next(
                (s for s in alphas
                 if (v := eval_default_expression(s['value'], {})) is not None
                 and isinstance(v, (int, float)) and math.isclose(v, analysis['value'])),
                None,
            )
        where = f"{source['file']}:{source['section']}:{source['line']}: " if source else ''
        mask = group[0]['mask_resource']
        if channel is not None and channel in MASK_CHANNELS:
            surface = f'mask {MASK_CHANNELS[channel]}'
        else:
            surface = 'the whole part'
        if mask and group[0]['mask_file'] is None:
            warnings.append(
                f'{label}: mask {mask} is not defined by a [Resource] section '
                f'or names one without a filename'
            )
        if analysis['kind'] == 'literal':
            value = analysis['value']
            applied.append(
                f'{where}{label}: static alpha {value:g} over {surface} kept, '
                f'baked into the diffuse'
                if value is not None else
                f'{where}{label}: alpha left at the library default 1 over {surface}; '
                f'the mask alone decides, baked into the diffuse'
            )
        elif analysis['kind'] == 'cycle':
            variable = analysis['variables'][0]
            applied.append(
                f'{where}{label}: alpha = {expr} over {surface} follows the {variable} cycle '
                f'({_levels_text(analysis["levels"])}); '
                + (
                    'kept as one baked diffuse per switch state'
                    if stepped_allowed else
                    'one baked diffuse at the default alpha, the other steps are lost'
                )
            )
            for writer in analysis['continuous_writers']:
                downgrade.append(
                    f"{writer['file']}:{writer['section']}:{writer['line']}: {variable} is also set "
                    f"by a formula ({writer['value']}); its values between the "
                    f"{len(analysis['levels'])} key steps degrade to the nearest step"
                )
        elif analysis['kind'] == 'runtime':
            names = ', '.join(analysis['variables'])
            if analysis['value'] is not None:
                downgrade.append(
                    f'{where}{label}: alpha = {expr} depends on {names}, which have no enumerated '
                    f'values; one bake at the default alpha {analysis["value"]:g}, '
                    f'every other value is lost'
                )
            else:
                downgrade.append(
                    f'{where}{label}: alpha = {expr} depends on {names}, which have no enumerated '
                    f'values and no default; baked at the library default 1'
                )
        else:
            downgrade.append(f'{label}: no alpha staged; baked at the library default 1')

    # One mask channel per bake; a mod that picks the channel per branch loses
    # all but the one the parser planned.
    per_section: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for setting in settings:
        if setting['name'].casefold() == 'mask_channel':
            per_section.setdefault((setting['file'], setting['section']), []).append(setting)
    for (file, section_name), group in sorted(per_section.items()):
        values = sorted({s['value'] for s in group}, key=lambda v: (len(v), v))
        if len(values) > 1:
            group.sort(key=lambda s: s['line'])
            lines = ','.join(str(s['line']) for s in group)
            values = [s['value'] for s in group]
            kept = next((str(d['mask_channel']) for d in draws if d['mask_channel'] is not None), '0')
            downgrade.append(
                f'{file}:{section_name}:{lines}: mask_channel set to {" and ".join(values)} in '
                f'switch branches; one channel is baked (the parser plans {kept}), '
                f'the other branches are lost'
            )

    for call in calls:
        if not call['shader_stages']:
            continue
        stages = ', '.join(f'{stage} = {value}' for stage, value in sorted(call['shader_stages'].items()))
        downgrade.append(
            f"{call['file']}:{call['section']}:{call['line']}: CommandList\\EFMITTL\\Draw runs under "
            f"the mod's own shader ({stages}); EFF has no such shader, so the draw keeps "
            f"the official material's shading"
        )
    if draws:
        downgrade.append(
            'CommandList\\EFMITTL\\Draw: the library captures each call into a depth-sorted layer '
            'and composites up to four layers over the scene (translucency.ini:42–56); EFF has '
            'one transparent material per Part, ordered by render queue, so the order of '
            'overlapping translucent parts is approximated'
        )
    elif calls:
        first = calls[0]
        downgrade.append(
            f"{first['file']}:{first['section']}:{first['line']}: CommandList\\EFMITTL\\Draw is "
            f'invoked by {len(calls)} sections but the parser planned no TTL draw '
            f'($\\EFMITTL\\count / first are not set before the call); nothing is drawn'
        )
    for draw in evidence['borrowed']:
        downgrade.append(
            f"C{draw['component_id']} {draw['count']}@{draw['first']}: a planned TTL draw with no "
            f"CommandList\\EFMITTL\\Draw call; the parser lent its TTL-opacity path to a mask "
            f"binding on a high pixel-shader slot (ps-t1xx), which is not the library "
            f'and is reported by the cutout path instead'
        )
    return applied, downgrade, warnings


def _evidence(context: AdapterContext) -> dict[str, Any]:
    found = scan_efmittl_calls(context)
    return {
        'call_count': len(found['calls']),
        'draw_count': len(found['draws']),
        'components': sorted({draw['component_id'] for draw in found['draws']}),
        'alpha_kinds': sorted({draw['alpha_analysis']['kind'] for draw in found['draws']}),
        'borrowed_draw_count': len(found['borrowed']),
        'unknown_draw_count': len(found['unknown']),
        'calls': found['calls'],
        'settings': found['settings'],
        'draws': found['draws'],
        'borrowed': found['borrowed'],
        'unknown': found['unknown'],
    }


def _preconditions(context: AdapterContext) -> dict[str, bool]:
    evidence = context.extras['evidence']
    return {'efmittl_draw_present': evidence['call_count'] > 0}


def _apply(context: AdapterContext) -> tuple[list[str], list[str], list[str], list[str], list[str]]:
    # ``stepped_allowed`` is handed over by the exporter (``entry.py``); the
    # report is written for the export it describes.
    evidence = context.extras['evidence']
    ignored = inactive_lod_sections(context)
    if ignored:
        evidence = dict(evidence)
        for key in ('settings', 'calls'):
            evidence[key] = [row for row in evidence[key] if (row['file'], row['section']) not in ignored]
    applied, downgrade, warnings = decide_efmittl_translucency(
        evidence,
        stepped_allowed=bool(context.extras.get('stepped_allowed', True)),
    )
    return applied, [], [], downgrade, warnings


register_adapter(Adapter(
    name='efmittl_translucency',
    description=(
        'name the opacity each EFMI TTL draw keeps as a baked diffuse (static '
        'or the steps of the author\'s opacity key) and what that bake loses'
    ),
    evidence=_evidence,
    preconditions=_preconditions,
    apply=_apply,
    decide=lambda context: decide_efmittl_opacity(context.parse(), context.extras['evidence']),
))
