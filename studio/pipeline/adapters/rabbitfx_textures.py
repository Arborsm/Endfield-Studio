"""``rabbitfx_textures`` adapter: where RabbitFX's textures go in an EFF material.

RabbitFX (Caverabbit's effect library) is an external mod the author does not
ship.  The author's mod only feeds it: ``Resource\\RabbitFx\\Diffuse = ref
Resource_X`` hands a texture to the library, and ``run =
CommandList\\RabbitFx\\SetTextures`` / ``CommandList\\RabbitFx\\Run`` make the
library bind them to its own pixel-shader slots and draw its passes.  RabbitFX
2.8 binds Diffuse/Lightmap/Normalmap/DiscardMap/Rainmap to ``ps-t70..74`` and
GlowMap/FXMap to ``ps-t60/61``; nothing in EFF reads those slots.

So every texture a mod hands to RabbitFX is a material texture (base colour,
normal, emission) or shader-private data.  This adapter reads the mod, names
the EFF destination of each hand-off and says which ones have none.

The decision reaches the export as data (:class:`MaterialDecision`, one per
draw), written at reconstruction time under ``efmi_material_decision_json``
and read by ``export/entry.py``; the report lines are rendered from the same
data.  A hand-off the adapter cannot settle for certain (several bindings of
one kind inside switch branches, a binding to ``null``, a resource with no
file) is not decided: the draw keeps what the parser inferred.  The exporter
reconciles provisional losses per draw and texture kind after Part export.

Recognised spellings, all taken from the sample library:

* ``Resource\\RabbitFx\\<Name> = ref <Resource>`` in a ``[CommandList*]`` or a
  ``[TextureOverride*]`` section; namespace and name are matched without case.
* A direct ``ps-t60/61/70..74 = <Resource>`` in the mod's own INI, which is the
  same hand-off written against the library's slots.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from studio.pipeline.adapters import Adapter, AdapterContext, register_adapter
from studio.pipeline.adapters.ini_lines import code, inactive_lod_sections, section_line_offsets, section_source
from studio.pipeline.efmi.command_parser import BranchTracker
from studio.pipeline.efmi.material_decisions import (
    EffectDiagnostic,
    EffectTier,
    EmissionDecision,
    MaterialDecision,
)
from studio.pipeline.efmi.postprocess import is_polluted_binding
from studio.pipeline.efmi.rabbitfx_slots import LIBRARY_SLOTS, handoff_kind, slot_restore_lines

__all__ = [
    'GLOW_MARKER',
    'FX_MASK_MARKER',
    'decide_rabbitfx_handoffs',
    'decide_rabbitfx_textures',
    'decide_rabbitfx_draws',
    'branch_texture',
    'scan_rabbitfx_bindings',
]

#: The texture names RabbitFX 2.8 accepts, and the pixel-shader slot each one
#: is bound to by its ``SetTextures`` / ``Run`` command lists.  The table
#: lives in ``efmi/rabbitfx_slots.py``; it is re-exported under the name the
#: adapter has always published.
LIBRARY_SLOTS = LIBRARY_SLOTS  # noqa: PLW0127 - re-export
_KIND_BY_NAME = {name.casefold(): name for name in LIBRARY_SLOTS}
_KIND_BY_SLOT = {slot: name for name, slot in LIBRARY_SLOTS.items()}

#: The source-material texture slot the exporter checks first for each
#: mappable texture, without the ``eiem_texture.`` prefix
#: (``export/textures.py``: ``_has_tex_slot`` / ``resolve_material_slot_for_kind``).
#: Keep in step with that function: a texture is only reported as applied
#: where the exporter has a slot for it (``tests/pipeline/adapters/test_adapter_rabbitfx_textures.py``).
MATERIAL_TARGET_SLOTS: dict[str, str] = {
    'Diffuse': '_BaseMap',
    'NormalMap': '_BumpMap',
    'LightMap': '_MetallicGlossMap',
    'GlowMap': '_EmissionMap',
    'DiscardMap': '_HairBrowMask',
    'DissolveMap': '_DissolveTex',
}
#: The EFF material key each mappable texture becomes.  A texture that is not
#: here has no EFF destination and is reported as a downgrade.
MATERIAL_TARGETS: dict[str, str] = {
    'Diffuse': 'texture._BaseMap',
    'NormalMap': 'texture._BumpMap',
    'LightMap': (
        'eiem_texture._MetallicGlossMap (only if the source material declares '
        'that slot; otherwise skipped)'
    ),
    'GlowMap': (
        'Emissive texture (eiem_texture._EmissionMap, falling back to '
        '_EmissiveTex/_EmissionTex)'
    ),
    'DiscardMap': (
        'texture._HairBrowMask (only if the source material declares that '
        'slot; otherwise skipped)'
    ),
    'DissolveMap': (
        'texture._DissolveTex (only if the source material declares that '
        'slot; otherwise skipped)'
    ),
}
_UNMAPPED_REASONS: dict[str, str] = {
    'FXMap': 'handled by the cutout pipeline (pixel clip mask on ps-t61)',
    'RainMap': (
        'no HGRP/CharacterNPR texture slot; character rain/wetness is a '
        'per_draw surface channel, not a material map'
    ),
}
#: Reasons that describe the binding itself rather than one texture, so the
#: report line carries no resource name: the line names the arms, not a
#: texture.
_PLAIN_REASONS = frozenset({
    'cleared (bound to null); nothing to map',
    'staging name or vanilla dump, not a material texture',
})
_PLAIN_REASON_PREFIX = 'bound '
_BRANCH_TEXTURE = 'rabbitfx_branch='

_NAMESPACE_RE = re.compile(
    r'^\s*Resource\\RabbitFX\\(\w+)\s*=\s*(?:(?:ref|reference|res)\s+)?(.*?)\s*$',
    re.IGNORECASE,
)
_SLOT_RE = re.compile(
    rf'^\s*((?:{"|".join(LIBRARY_SLOTS.values())}))\s*=\s*(?:(?:ref|reference|res)\s+)?(\S.*?)\s*$',
    re.IGNORECASE,
)
_RUN_RE = re.compile(r'^\s*run\s*=\s*CommandList\\RabbitFX\\Run\b', re.IGNORECASE)
_BRIGHTNESS_RE = re.compile(r'^\s*\$\\RabbitFX\\brightness\s*=\s*(\S.*?)\s*$', re.IGNORECASE)
_HSV_ANY_RE = re.compile(r'^\s*\$\\RabbitFX\\([hsv])\s*=\s*(\S.*?)\s*$', re.IGNORECASE)
_NUM_RE = re.compile(r'^-?\d+(?:\.\d+)?$')
_VAR_EQ_RE = re.compile(r'^(\$[\w\\]+)\s*==\s*(-?\d+(?:\.\d+)?)$')
_VAR_GT_RE = re.compile(r'^(\$[\w\\]+)\s*>\s*0(?:\.0+)?$')
_DRAW_RE = re.compile(r'^\s*(?:draw(?:indexed(?:instanced)?)?\s*=|run\s*=\s*CommandList\\EFMITTL\\Draw\b)', re.I)
GLOW_MARKER = 'rabbitfx_glow='
FX_MASK_MARKER = 'rabbitfx_cutout='


def _section_kind(name: str) -> str:
    low = name.casefold()
    if low.startswith('textureoverride'):
        return 'TextureOverride'
    if low.startswith('commandlist'):
        return 'CommandList'
    return 'other'


def scan_rabbitfx_bindings(context: AdapterContext) -> dict[str, Any]:
    """Return every RabbitFX hand-off in the mod: texture bindings, and where
    the library's ``Run`` pass is invoked.  ``line`` is the 1-based line in
    ``file``, not the index inside the section."""
    bindings: list[dict[str, Any]] = []
    runs: list[dict[str, Any]] = []
    brightness: list[float] = []
    parsed = context.parse()
    sections = parsed.all_sections
    controls = set(getattr(parsed, 'persist_variables', ())) | set(getattr(parsed, 'key_swaps', ()))
    controls = {key.casefold() for key in controls}
    runtime = {key.casefold() for key in getattr(parsed, 'dynamic_variables', ())}
    runtime.update(key.casefold() for key in getattr(parsed, 'time_variables', ()))
    offsets = section_line_offsets(context.mod_root, sections)
    for section in sections:
        file = section_source(context.mod_root, section)
        branches = BranchTracker()
        pending: list[tuple[int, tuple[str, ...], str, str]] = []
        draws = [index for index, raw in enumerate(section.lines, start=1)
                 if _DRAW_RE.match(code(raw))]
        offset = offsets.get(id(section), 0)
        restores = slot_restore_lines(section.lines)
        for index, raw in enumerate(section.lines, start=1):
            if index - 1 in restores:
                continue
            line = code(raw).strip()
            low = line.lower()
            if low.startswith('if '):
                branches.push_if(line[3:])
                continue
            if low.startswith(('elif ', 'else if ')):
                branches.next_elif(line[5:] if low.startswith('elif ') else line[8:])
                continue
            if low == 'else':
                branches.next_else()
                continue
            if low == 'endif':
                branches.pop_endif()
                continue
            slot_match = _SLOT_RE.match(line)
            namespace_match = _NAMESPACE_RE.match(line)
            if slot_match or namespace_match:
                match = slot_match or namespace_match
                assert match is not None
                if namespace_match:
                    kind = _KIND_BY_NAME.get(namespace_match.group(1).casefold(), namespace_match.group(1))
                    source = 'namespace'
                else:
                    kind = _KIND_BY_SLOT[slot_match.group(1).casefold()]
                    source = 'slot'
                if kind in ('GlowMap', 'Emissive'):
                    pending.append((offset + index, tuple(branches.conditions), 'map', match.group(2).strip()))
                bindings.append({
                    'file': file,
                    'section': section.name,
                    'section_kind': _section_kind(section.name),
                    'line': offset + index,
                    'text': raw.strip(),
                    'kind': kind,
                    'slot': LIBRARY_SLOTS.get(kind, ''),
                    'resource': match.group(2).strip(),
                    'spelling': source,
                })
            elif _RUN_RE.match(line):
                details = _run_emission(pending, tuple(branches.conditions))
                rule = details.get('emission')
                if rule and rule.get('variable'):
                    var = rule['variable'].casefold()
                    if var in runtime or (rule['kind'] == 'slider' and var not in controls):
                        details['brightness_exprs'] = [rule['variable']]
                        details['glow_state'] = 'expr'
                        rule.update(kind='expr', variable='', brightness=None)
                runs.append({
                    'file': file,
                    'section': section.name,
                    'section_kind': _section_kind(section.name),
                    'line': offset + index,
                    'draws_after_run': sum(draw > index for draw in draws),
                    **details,
                })
                # RabbitFX 2.8 Run consumes ResourceGlowMap and resets w217's
                # source to 1, and the three HSV offsets to 0, after each call.
                pending.clear()
            else:
                bright = _BRIGHTNESS_RE.match(line)
                hsv = _HSV_ANY_RE.match(line)
                if bright:
                    token = bright.group(1).strip()
                    pending.append((offset + index, tuple(branches.conditions), 'brightness', token))
                    if _NUM_RE.match(token):
                        brightness.append(float(token))
                elif hsv:
                    pending.append((offset + index, tuple(branches.conditions), hsv[1].lower(), hsv[2]))
    return {
        'bindings': bindings,
        'runs': runs,
        'brightness_values': sorted(set(brightness)),
    }


def _run_emission(
    pending: list[tuple[int, tuple[str, ...], str, str]], guard: tuple[str, ...],
) -> dict[str, Any]:
    """Resolve only the writes feeding this Run, relative to its draw guard.

    The shader reads brightness/HSV exclusively inside its t60 branch; t61
    instead tests coverage. Do not manufacture a brightness control for it.
    """
    writes: dict[str, dict[tuple[str, ...], tuple[int, str]]] = {}
    for line, conditions, name, value in pending:
        # An enclosing geometry guard that also gates Run is not a selector.
        common = 0
        for lhs, rhs in zip(conditions, guard):
            if lhs != rhs:
                break
            common += 1
        cond = conditions[common:]
        arms = writes.setdefault(name, {})
        if not cond:
            arms.clear()
        arms[cond] = (line, value)
    maps = writes.get('map', {})
    real = [(cond, line, val) for cond, (line, val) in maps.items() if val.casefold() != 'null']
    if not real:
        return {'glow_state': 'cleared' if maps else 'no_map'}
    result: dict[str, Any] = {'glow_lines': [line for _, line, _ in real]}
    bright = writes.get('brightness', {(): (0, '1')})
    exprs = [value for _, value in bright.values()]
    rule: dict[str, Any] = {'kind': 'static', 'brightness': None, 'saturation': 0.0, 'value': 0.0}
    hsv_exprs = []
    for channel, field in (('h', 'hue'), ('s', 'saturation'), ('v', 'value')):
        arms = writes.get(channel, {})
        if not arms:
            continue
        if len(arms) == 1 and () in arms and _NUM_RE.fullmatch(arms[()][1]):
            rule[field] = float(arms[()][1])
            rule['has_hsv'] = True
        else:
            hsv_exprs.extend(f'{channel} = {v}' for _, v in arms.values())
    if hsv_exprs:
        result['hsv_exprs'] = hsv_exprs
    # A real map with an explicit null arm (or an implicit null after
    # the previous Run) and a single matching selector is a binary gate.
    cond = real[0][0]
    selector = cond or next((c for c in bright if c), ())
    term = selector[0] if len(selector) == 1 else ''
    eq = _VAR_EQ_RE.fullmatch(term)
    gt = _VAR_GT_RE.fullmatch(term)
    complement = (f'!({term})',)
    on = bright.get(selector, bright.get((), (0, '1')))[1]
    off = bright.get(complement, bright.get((), (0, '1')))[1] if not cond else '0'
    if (len(real) != 1 or set(maps) - {cond, complement}
            or set(bright) - {(), selector, complement}):
        rule['kind'] = 'expr'
    elif not selector and _NUM_RE.fullmatch(on) and float(on) >= 0:
        rule['brightness'] = float(on)
    elif (eq and float(eq[2]) in (0, 1) and _NUM_RE.fullmatch(on)
          and _NUM_RE.fullmatch(off) and min(float(on), float(off)) >= 0):
        rule.update(kind='toggle', variable=eq[1], on_value=float(eq[2]),
                    brightness=float(on), off_brightness=float(off))
    elif (gt and gt[1] == on and cond == selector) or (
        not selector and re.fullmatch(r'\$[\w\\]+', on)
    ):
        rule.update(kind='slider', variable=on, min_value=0.0, max_value=100.0)
    else:
        rule['kind'] = 'expr'
    if rule['kind'] == 'expr':
        result['brightness_exprs'] = exprs
    return dict(result, glow_state=rule['kind'], emission=rule)


def _filename(parsed: Any, resource: str) -> str | None:
    definition = parsed.resources.get(resource)
    if definition is None:
        folded = {name.casefold(): value for name, value in parsed.resources.items()}
        definition = folded.get(resource.casefold())
    return getattr(definition, 'filename', None) or None


#: The semantic kind each RabbitFX texture becomes in an EFF material.  A kind
#: not listed here has no material destination (see ``_UNMAPPED_REASONS``).
#: ``GlowMap`` is the library's emission input and is decided as ``Emissive``,
#: the kind ``export/textures.py`` binds to the emission slot.
MATERIAL_KINDS: dict[str, str] = {
    'Diffuse': 'Diffuse',
    'NormalMap': 'NormalMap',
    'LightMap': 'LightMap',
    'GlowMap': 'Emissive',
    'DiscardMap': 'HairBrowMask',
    'DissolveMap': 'DissolveMap',
}

#: The kinds this adapter can rule on: the ones it maps onto a material kind
#: and the ones it names a reason for.  A hand-off of any other kind belongs
#: to another library (``Mask`` is ``EFMITTL``'s) or to none, and is not
#: reported here.
_DECIDABLE_KINDS = frozenset(MATERIAL_KINDS) | frozenset(_UNMAPPED_REASONS) | {'Emissive'}


@dataclass(frozen=True)
class HandoffDecision:
    """What one hand-off of one texture kind in one section amounts to.

    ``bound`` is the resource name the mod bound (``'null'`` when it cleared
    the kind).  ``resource`` is set only when the hand-off settles on one
    texture that has a material destination; ``reason`` says why it does not
    otherwise.
    """

    label: str
    kind: str
    bound: str
    #: The EFF semantic kind the texture becomes, ``None`` when it has none.
    material_kind: str | None
    #: The INI (relative to the mod root) and the section the binding is in.
    source_file: str
    section: str
    file: str | None = None
    reason: str | None = None
    warning: str | None = None

    @property
    def decided(self) -> bool:
        """True when the hand-off settles on one texture with a destination."""
        return self.reason is None


def decide_rabbitfx_handoffs(
    evidence: dict[str, Any], resolve: Any = lambda resource: None
) -> list[HandoffDecision]:
    """Settle every RabbitFX hand-off in the mod, one verdict per section and kind.

    ``resolve`` maps a resource name to the file it loads (``None`` when the
    mod defines no such resource).  The list is sorted by ``(file, section,
    kind)`` so the report built from it is stable.
    """
    per_section: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    for binding in evidence['bindings']:
        per_section.setdefault(
            (binding['file'], binding['section'], binding['kind']), []
        ).append(binding)

    decisions: list[HandoffDecision] = []
    for (file, section_name, kind), group in sorted(per_section.items()):
        where = f'{file}:{section_name}' if file else section_name
        lines = ','.join(str(binding['line']) for binding in group)
        label = f'{where}:{lines}: {kind}'
        real = [b for b in group if b['resource'].casefold() != 'null']
        bound = (real or group)[0]['resource']
        material_kind = MATERIAL_KINDS.get(kind)

        def settle(**fields: Any) -> HandoffDecision:
            return HandoffDecision(
                label=label, kind=kind, bound=bound, material_kind=material_kind,
                source_file=file, section=section_name, **fields,
            )

        if len(real) > 1:
            decisions.append(settle(reason=(
                f'bound {len(group)} times in one section (switch branches); '
                f'a Part holds one material, so each variant needs its own Part'
            )))
        elif not real:
            decisions.append(settle(reason='cleared (bound to null); nothing to map'))
        elif not material_kind:
            decisions.append(settle(
                reason=_UNMAPPED_REASONS.get(kind, 'not a texture RabbitFX 2.8 reads'),
            ))
        elif is_polluted_binding(bound, {}):
            # The rule the parser's binding path lives by: a slot a mod parks
            # under a staging name, or a dumped vanilla texture, is
            # shader-private data.  Deciding it would put it on a material.
            # Only the bound name is judged here: the file it loads is not
            # handed to this function.
            decisions.append(settle(
                reason='staging name or vanilla dump, not a material texture',
            ))
        elif not (filename := resolve(bound)):
            decisions.append(settle(
                reason='texture file unknown',
                warning=(
                    f'{label}: {bound} is not defined by a [Resource] section '
                    f'or names one without a filename'
                ),
            ))
        else:
            decisions.append(settle(file=filename))
    return decisions


def branch_texture(diagnostic: EffectDiagnostic) -> tuple[str, str] | None:
    """Return the material kind and original resource of a provisional loss."""
    if (diagnostic.capability == 'rabbitfx_effect'
            and diagnostic.tier == EffectTier.APPROXIMATE.value):
        for item in diagnostic.evidence:
            if item.startswith(_BRANCH_TEXTURE):
                kind, _, resource = item[len(_BRANCH_TEXTURE):].partition('=')
                if kind in ('Diffuse', 'NormalMap', 'LightMap', 'Emissive') and resource:
                    return kind, resource
    return None


def decide_rabbitfx_textures(
    evidence: dict[str, Any],
    resolve: Any = lambda resource: None,
    verdicts: list[HandoffDecision] | None = None,
    *, covered_branches: set[tuple[str, str, str]] | None = None,
) -> tuple[list[str], list[str], list[str]]:
    """Render the report lines of every RabbitFX hand-off.

    ``verdicts`` are the decisions to render; omitted, they are settled from
    ``evidence`` and ``resolve``.  Returns ``(applied, downgrade, warnings)``:
    one ``applied`` line per hand-off with a destination, one ``downgrade``
    line per hand-off or pass without one, one ``warnings`` line per
    hand-off whose resource has no file.
    """
    applied: list[str] = []
    downgrade: list[str] = []
    warnings: list[str] = []
    for decision in verdicts if verdicts is not None else decide_rabbitfx_handoffs(
        evidence, resolve
    ):
        if decision.decided:
            applied.append(
                f'{decision.label}: {decision.bound} -> '
                f'{MATERIAL_TARGETS[decision.kind]} ({decision.file})'
            )
        elif (covered_branches and decision.reason.startswith(_PLAIN_REASON_PREFIX)
              and (decision.source_file, decision.section, handoff_kind(decision.kind)) in covered_branches):
            applied.append(f'{decision.label}: {decision.kind} bindings covered by exported Parts')
        elif decision.reason in _PLAIN_REASONS or decision.reason.startswith(
            _PLAIN_REASON_PREFIX
        ):
            # Stands on its own: it names no texture to map.
            downgrade.append(f'{decision.label}: {decision.reason}')
        else:
            downgrade.append(
                f'{decision.label}: {decision.bound} not mapped ({decision.reason})'
            )
        if decision.warning:
            warnings.append(decision.warning)

    return applied, downgrade, warnings


def _rabbitfx_binding_diagnostic(
    *,
    draw_name: str,
    layer: str,
    kind: str,
    resource: str,
    source_file: str,
    section: str,
    line: int,
    verdict: HandoffDecision | None,
) -> EffectDiagnostic | None:
    """Build a structured diagnostic for a non-exact RabbitFX texture hand-off."""
    evidence_line = f'{source_file}:{section}:{line}: {kind} = {resource}'
    # Pure texture replacements that settled cleanly are exact mappings.
    if kind in ('Diffuse', 'NormalMap', 'LightMap', 'GlowMap', 'Emissive'):
        if verdict is not None and verdict.decided:
            return None
        reason = (verdict.reason or '') if verdict is not None else 'no matching verdict'
        if reason.startswith(_PLAIN_REASON_PREFIX):
            return EffectDiagnostic(
                draw_name=draw_name,
                layer=layer,
                capability='rabbitfx_effect',
                tier=EffectTier.APPROXIMATE.value,
                effect_summary=(
                    f'RabbitFX {kind} bound across multiple switch branches / '
                    f'RabbitFX {kind} 在同一段内存在多分支绑定'
                ),
                why_not_exact=(
                    f'{reason}; EFF Part holds a single material per Part / '
                    f'EFF 单个 Part 仅支持一套材质'
                ),
                what_is_lost=(
                    f'Per-branch {kind} texture switching inside one section / '
                    f'同段内按分支切换的 {kind} 贴图变体'
                ),
                applied_fallback=(
                    'Left to parser fallback; split variants into separate Parts / '
                    '保留解析器回退结果；需拆分为独立 Part 才能完整呈现'
                ),
                evidence=(evidence_line, f'{_BRANCH_TEXTURE}{handoff_kind(kind)}={resource}'),
            )
        return EffectDiagnostic(
            draw_name=draw_name,
            layer=layer,
            capability='rabbitfx_effect',
            tier=EffectTier.UNSUPPORTED.value,
            effect_summary=(
                f'RabbitFX {kind} hand-off could not be mapped / '
                f'RabbitFX {kind} 贴图交接无法映射'
            ),
            why_not_exact=reason or 'texture binding could not be resolved',
            what_is_lost=(
                f'RabbitFX {kind} texture ({resource}) / '
                f'RabbitFX {kind} 贴图（{resource}）'
            ),
            applied_fallback=(
                'Left to parser fallback / 保留解析器回退结果'
            ),
            evidence=(evidence_line,),
        )

    if kind == 'RainMap':
        return EffectDiagnostic(
            draw_name=draw_name,
            layer=layer,
            capability='rabbitfx_effect',
            tier=EffectTier.UNSUPPORTED.value,
            effect_summary=(
                'RabbitFX RainMap (ps-t74) dynamic rain/wetness / '
                'RabbitFX RainMap（ps-t74）动态雨滴/湿身效果'
            ),
            why_not_exact=(
                'EFF HGRP/CharacterNPR has no texture slot or shader channel for '
                'ps-t74 rain streaks / EFF 材质没有 ps-t74 雨痕贴图槽位或对应着色通道'
            ),
            what_is_lost=(
                'Dynamic rain streaks and wetness response driven by ps-t74 / '
                'ps-t74 驱动的动态雨痕与湿润反光效果'
            ),
            applied_fallback='Skipped (not mapped to any EFF slot) / 已跳过（未映射到任何 EFF 槽位）',
            evidence=(evidence_line,),
        )

    if kind == 'FXMap':
        return EffectDiagnostic(
            draw_name=draw_name,
            layer=layer,
            capability='rabbitfx_effect',
            tier=EffectTier.APPROXIMATE.value,
            effect_summary=(
                'RabbitFX FXMap (ps-t61) alpha cutout / RabbitFX FXMap（ps-t61）透明度裁切'
            ),
            why_not_exact=(
                'RabbitFX discards pixels below full opacity at t61; EFF uses native cutout / '
                'RabbitFX 对 t61 非全不透明像素执行丢弃，EFF 使用原生裁切'
            ),
            what_is_lost=(
                'Exact t61 alpha sampling and discard / 精确的 t61 透明度采样与像素丢弃'
            ),
            applied_fallback=(
                'Handled by the cutout pipeline when applicable; otherwise skipped / '
                '适用时交由裁切管线近似处理，否则跳过'
            ),
            evidence=(evidence_line, FX_MASK_MARKER + resource),
        )

    if kind in ('DiscardMap', 'HairBrowMask'):
        decided = verdict is not None and verdict.decided
        reason = (verdict.reason or '') if verdict is not None else ''
        return EffectDiagnostic(
            draw_name=draw_name,
            layer=layer,
            capability='rabbitfx_effect',
            tier=EffectTier.APPROXIMATE.value,
            effect_summary=(
                'RabbitFX DiscardMap (ps-t73) pixel discard mask / '
                'RabbitFX DiscardMap（ps-t73）像素丢弃遮罩'
            ),
            why_not_exact=(
                'EFF maps DiscardMap conditionally to texture._HairBrowMask only if '
                'the source material declares that slot, without RabbitFX pixel-discard '
                'shader logic / 仅当源材质声明 _HairBrowMask 时条件性映射，不含 RabbitFX 像素丢弃着色逻辑'
                if decided else
                f'DiscardMap could not be mapped directly ({reason or "unsettled"}) / '
                f'DiscardMap 无法直接映射（{reason or "未确定"}）'
            ),
            what_is_lost=(
                'Per-pixel RabbitFX discard modulation on ps-t73 / '
                'ps-t73 驱动的 RabbitFX 逐像素丢弃效果'
            ),
            applied_fallback=(
                f'Conditionally mapped {resource} -> texture._HairBrowMask / '
                f'条件性映射 {resource} -> texture._HairBrowMask'
                if decided else
                'Skipped / 已跳过'
            ),
            evidence=(evidence_line,),
        )

    if kind == 'DissolveMap':
        decided = verdict is not None and verdict.decided
        reason = (verdict.reason or '') if verdict is not None else ''
        return EffectDiagnostic(
            draw_name=draw_name,
            layer=layer,
            capability='rabbitfx_effect',
            tier=EffectTier.APPROXIMATE.value,
            effect_summary=(
                'RabbitFX DissolveMap dissolve effect / '
                'RabbitFX DissolveMap 溶解特效贴图'
            ),
            why_not_exact=(
                'EFF binds texture._DissolveTex only when the source material declares '
                'that slot and lacks RabbitFX dynamic dissolve control / '
                '仅当源材质声明 _DissolveTex 时绑定，且缺乏 RabbitFX 动态溶解控制'
                if decided else
                f'DissolveMap could not be mapped directly ({reason or "unsettled"}) / '
                f'DissolveMap 无法直接映射（{reason or "未确定"}）'
            ),
            what_is_lost=(
                'Dynamic dissolve threshold/progress transition / '
                '动态溶解阈值与进度过渡动画'
            ),
            applied_fallback=(
                f'Conditionally mapped {resource} -> texture._DissolveTex / '
                f'条件性映射 {resource} -> texture._DissolveTex'
                if decided else
                'Skipped / 已跳过'
            ),
            evidence=(evidence_line,),
        )

    return None


def decide_rabbitfx_draws(
    parsed: Any,
    decisions: list[HandoffDecision],
    evidence: dict[str, Any] | None = None,
) -> list[MaterialDecision]:
    """Return one :class:`MaterialDecision` per draw that carries a RabbitFX hand-off.

    A draw's hand-off is matched to its verdict by the section the binding was
    written in and the texture kind: the parser records both with every draw
    (``DrawRange.handoffs``), the scanner with every binding.  A verdict that
    settles on one texture decides that kind for the draw; one that does not
    leaves the kind to the parser and is reported as a downgrade on the draw.
    A hand-off of a kind RabbitFX does not read is another library's and is
    passed over.
    """
    by_section_kind: dict[tuple[str, str, str], HandoffDecision] = {}
    for decision in decisions:
        by_section_kind[(decision.source_file, decision.section, decision.kind)] = decision
        # The parser names a hand-off after the material kind it becomes
        # (``GlowMap`` is recorded as ``Emissive``), so a verdict is also
        # reachable under that name.
        if decision.material_kind and decision.material_kind != decision.kind:
            by_section_kind.setdefault(
                (decision.source_file, decision.section, decision.material_kind), decision
            )
    runs = {
        (run['file'], run['section'], line): run
        for run in (evidence or {}).get('runs', ()) for line in run.get('glow_lines', ())
    }
    decided: list[MaterialDecision] = []
    for component in getattr(parsed, 'components', {}).values():
        for index, draw in enumerate(getattr(component, 'draws', ()) or ()):
            handoffs = getattr(draw, 'handoffs', ()) or ()
            if not handoffs:
                continue
            draw_name = getattr(draw, 'mesh_name', '') or (
                f'component{component.component_id}_draw{index}'
            )
            textures: dict[str, str] = {}
            downgrade: list[str] = []
            diagnostics: list[EffectDiagnostic] = []
            seen_diags: set[EffectDiagnostic] = set()

            def _add_diag(diag: EffectDiagnostic | None) -> None:
                if diag is not None and diag not in seen_diags:
                    seen_diags.add(diag)
                    diagnostics.append(diag)

            for source_file, section, line, kind, resource in handoffs:
                if kind not in _DECIDABLE_KINDS:
                    continue
                layer = f'{source_file}:{section}' if source_file else section
                verdict = by_section_kind.get((source_file, section, kind))
                if resource.casefold() == 'null':
                    # A clear is state, not a failed material hand-off.
                    continue
                if verdict is not None and verdict.decided:
                    textures[verdict.material_kind] = verdict.bound
                    _add_diag(_rabbitfx_binding_diagnostic(
                        draw_name=draw_name,
                        layer=layer,
                        kind=kind,
                        resource=resource,
                        source_file=source_file,
                        section=section,
                        line=line,
                        verdict=verdict,
                    ))
                    continue
                where = f'{source_file}:{section}:{line}: {kind}'
                if verdict is None:
                    downgrade.append(f'{where}: {resource} not mapped')
                else:
                    reason = verdict.reason or ''
                    if reason.startswith(_PLAIN_REASON_PREFIX) or reason in _PLAIN_REASONS:
                        downgrade.append(f'{where}: {reason}')
                    else:
                        downgrade.append(f'{where}: {resource} not mapped ({reason})')
                _add_diag(_rabbitfx_binding_diagnostic(
                    draw_name=draw_name,
                    layer=layer,
                    kind=kind,
                    resource=resource,
                    source_file=source_file,
                    section=section,
                    line=line,
                    verdict=verdict,
                ))
            emission = None
            for file, section, line, kind, resource in handoffs:
                if kind not in ('GlowMap', 'Emissive') or resource.casefold() == 'null':
                    continue
                run = runs.get((file, section, line))
                if not run:
                    continue
                layer = f'{file}:{section}' if file else section
                emission = EmissionDecision(**run['emission'], glow_resource=resource)
                cite = f'{file}:{section}:{run["line"]}: run = CommandList\\RabbitFX\\Run'
                _add_diag(EffectDiagnostic(
                    draw_name=draw_name, layer=layer, capability='rabbitfx_effect',
                    tier=EffectTier.APPROXIMATE.value,
                    effect_summary='RabbitFX GlowMap and brightness / RabbitFX 发光贴图与亮度',
                    why_not_exact=(
                        'RabbitFX replaces pixel output; EFF requires a compatible emission material / '
                        'RabbitFX 替换像素输出，EFF 需要兼容的自发光材质'
                    ),
                    what_is_lost='Pixel replacement and unverified brightness / 像素替换和未经验证的发光亮度',
                    applied_fallback='Native emission coverage not verified / 尚未验证原生自发光覆盖',
                    evidence=(cite, f'GlowMap = {resource}', f'{GLOW_MARKER}{component.component_id}:{index}'),
                ))
                for key, label in (('brightness_exprs', 'brightness'), ('hsv_exprs', 'HSV')):
                    if not run.get(key):
                        continue
                    expr = '; '.join(run[key])
                    _add_diag(EffectDiagnostic(
                        draw_name=draw_name, layer=layer, capability='rabbitfx_effect',
                        tier=EffectTier.UNSUPPORTED.value,
                        effect_summary=f'Runtime RabbitFX {label} / RabbitFX 运行时 {label}',
                        why_not_exact='No verified EFF expression or switch mapping / 无已验证的 EFF 表达式或开关映射',
                        what_is_lost=f'{label}: {expr}',
                        applied_fallback='No live modulation / 不执行动态调制',
                        evidence=(cite, f'{label} = {expr}'),
                    ))
                break
            if emission is not None and emission.has_hsv:
                _add_diag(EffectDiagnostic(
                    draw_name=draw_name,
                    layer=layer,
                    capability='rabbitfx_effect',
                    tier=EffectTier.APPROXIMATE.value,
                    effect_summary=(
                        'RabbitFX static HSV adjustment / RabbitFX 静态 HSV 调色参数'
                    ),
                    why_not_exact=(
                        'EFF materials have no native RabbitFX HSV shader channel / '
                        'EFF 材质没有原生 RabbitFX HSV 着色通道'
                    ),
                    what_is_lost=(
                        f'Exact RabbitFX HSV transform (H={emission.hue:g}, '
                        f'S={emission.saturation:g}, V={emission.value:g}) / '
                        f'精确的 RabbitFX HSV 变换（H={emission.hue:g}, '
                        f'S={emission.saturation:g}, V={emission.value:g}）'
                    ),
                    applied_fallback=(
                        'Kept the unshifted glow colour; HSV offsets are not RGB multipliers / '
                        '保留未偏移的发光颜色，HSV 偏移不能直接作为 RGB 乘数'
                    ),
                    evidence=(
                        f'H={emission.hue:g}, S={emission.saturation:g}, V={emission.value:g}',
                    ),
                ))
            if not textures and not downgrade and emission is None and not diagnostics:
                continue
            decided.append(MaterialDecision(
                component_id=component.component_id,
                source_index=index,
                source='rabbitfx_textures',
                textures=textures,
                downgrade=downgrade,
                emission=emission,
                diagnostics=tuple(diagnostics),
            ))
    return decided


def _evidence(context: AdapterContext) -> dict[str, Any]:
    found = scan_rabbitfx_bindings(context)
    bindings = found['bindings']
    return {
        'binding_count': len(bindings),
        'kinds': sorted({binding['kind'] for binding in bindings}),
        'section_kinds': sorted({binding['section_kind'] for binding in bindings}),
        'run_count': len(found['runs']),
        'brightness_values': found['brightness_values'],
        'bindings': bindings,
        'runs': found['runs'],
    }


def _preconditions(context: AdapterContext) -> dict[str, bool]:
    evidence = context.extras['evidence']
    return {'rabbitfx_texture_binding_present': evidence['binding_count'] > 0}


def _settle(context: AdapterContext) -> tuple[Any, list[HandoffDecision]]:
    parsed = context.parse()
    verdicts = decide_rabbitfx_handoffs(
        context.extras['evidence'], lambda resource: _filename(parsed, resource)
    )
    return parsed, verdicts


def _snapshot_restores(parsed: Any, bindings: list[dict]) -> set[tuple[str, str, str]]:
    """A fileless resource written exclusively from one PS slot cannot be an authored map."""
    candidates = {b['resource'].casefold() for b in bindings if b['spelling'] == 'slot'
                  and b['resource'].casefold().startswith('resource')}
    if not candidates:
        return set()
    declarations = set()
    sources = {}
    for section in parsed.all_sections:
        name = section.name.casefold()
        if name in candidates:
            if section.kv or name in declarations:
                candidates.discard(name)
            else:
                declarations.add(name)
        for raw in section.lines:
            dst, _, rhs = code(raw).partition('=')
            dst = dst.strip().casefold()
            if dst in candidates:
                tokens = rhs.casefold().split()
                if len(tokens) == 2 and tokens[0] in ('ref', 'reference') and tokens[1] in _KIND_BY_SLOT:
                    sources.setdefault(dst, set()).add(tokens[1])
                else:
                    candidates.discard(dst)
    result = set()
    for b in bindings:
        src = b['resource'].casefold()
        if (src in candidates and src in declarations and b['spelling'] == 'slot'
                and sources.get(src) == {b['slot']}):
            result.add((b['file'], b['section'], b['kind']))
    return result


def _runtime_texture_pairs(context: AdapterContext) -> set[tuple[str, str, str]]:
    """A CS input and its fileless output are not two authored texture choices."""
    scan = context.extras.get('cs_material_scan')
    if not scan or not scan.bindings:
        return set()
    sections = context.parse().all_sections
    uavs = {s.name.casefold() for s in sections if s.kv.get('mode', '').casefold() == 'uav'
            and not s.kv.get('filename')}
    if not uavs:
        return set()
    by_name = {}
    for section in sections:
        by_name[section.name] = section if section.name not in by_name else None
    sources = {}
    for b in context.extras['evidence']['bindings']:
        sources.setdefault((b['file'], b['section'], b['kind']), []).append(b['resource'].casefold())
    pairs = set()
    for binding in scan.bindings:
        section = by_name.get(binding.section_name)
        out = binding.output_resource.casefold()
        src = binding.input_resource.casefold()
        if section is None or out not in uavs or not src or src == out:
            continue
        kind = {'uniform_tint': 'Diffuse', 'uniform_lightmap': 'LightMap'}.get(binding.kind)
        if not kind:
            continue
        key = section_source(context.mod_root, section), section.name, kind
        slots = sources.get(key, ())
        if len(slots) == 2 and set(slots) == {src, out}:
            pairs.add(key)
    return pairs


def _apply(context: AdapterContext) -> tuple[list[str], list[str], list[str], list[str], list[str]]:
    parsed, verdicts = _settle(context)
    evidence = context.extras['evidence']
    ignored = inactive_lod_sections(context)
    pairs = _runtime_texture_pairs(context)
    restores = _snapshot_restores(parsed, evidence['bindings'])
    if ignored or pairs or restores:
        # Keep the raw bindings for audit; neither skip constitutes Part coverage.
        evidence['filtered_lod_sections'] = sorted({v.section for v in verdicts
                                                    if (v.source_file, v.section) in ignored})
        evidence['computed_texture_pairs'] = sorted(pairs)
        evidence['slot_restores'] = sorted(restores)
        verdicts = [v for v in verdicts if (v.source_file, v.section) not in ignored
                    and (v.source_file, v.section, v.kind) not in pairs
                    and not ((v.source_file, v.section, v.kind) in restores
                             and not (v.reason or '').startswith(_PLAIN_REASON_PREFIX))]
    resolved = context.extras.get('resolved_texture_branches')
    covered: set[tuple[str, str, str]] = set()
    if resolved:
        # Do not clear a section-wide note on the strength of a sibling draw.
        pending = set()
        for component in parsed.components.values():
            for index, draw in enumerate(component.draws):
                for file, section, _, kind, resource in draw.handoffs:
                    if resource.casefold() != 'null':
                        slot = handoff_kind(kind)
                        target = covered if (component.component_id, index, slot) in resolved else pending
                        target.add((file, section, slot))
        covered.difference_update(pending)
    applied, downgrade, warnings = decide_rabbitfx_textures(
        context.extras['evidence'], verdicts=verdicts, covered_branches=covered
    )
    return applied, [], [], downgrade, warnings


def _decide(context: AdapterContext) -> list[MaterialDecision]:
    parsed, verdicts = _settle(context)
    return decide_rabbitfx_draws(
        parsed, verdicts, context.extras.get('evidence')
    )


register_adapter(Adapter(
    name='rabbitfx_textures',
    description=(
        'name the EFF material destination of every texture the mod hands to '
        'the RabbitFX effect library, and the ones that have none'
    ),
    evidence=_evidence,
    preconditions=_preconditions,
    apply=_apply,
    decide=_decide,
))
