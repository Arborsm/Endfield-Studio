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
file) is not decided: the draw keeps what the parser inferred and the report
says why.

Recognised spellings, all taken from the sample library:

* ``Resource\\RabbitFx\\<Name> = ref <Resource>`` in a ``[CommandList*]`` or a
  ``[TextureOverride*]`` section; namespace and name are matched without case.
* A direct ``ps-t60/61/70..74 = <Resource>`` in the mod's own INI, which is the
  same hand-off written against the library's slots.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from studio.pipeline.adapters import Adapter, AdapterContext, register_adapter
from studio.pipeline.adapters.ini_lines import code, section_line_offsets, section_source
from studio.pipeline.efmi.material_decisions import (
    EmissionDecision,
    MaterialDecision,
    MaterialParamRule,
)
from studio.pipeline.efmi.postprocess import is_polluted_binding
from studio.pipeline.efmi.rabbitfx_slots import LIBRARY_SLOTS

__all__ = [
    'decide_rabbitfx_handoffs',
    'decide_rabbitfx_textures',
    'decide_rabbitfx_draws',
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
#: where the exporter has a slot for it (``tests/test_adapter_rabbitfx_textures.py``).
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
#: report line carries no resource name.  A kind bound once per switch arm is
#: one of them: the line names the arms, not a texture.
_PLAIN_REASONS = frozenset({
    'cleared (bound to null); nothing to map',
    'staging name or vanilla dump, not a material texture',
})
_PLAIN_REASON_PREFIX = 'bound '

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
_HSV_RE = re.compile(r'^\s*\$\\RabbitFX\\([hsv])\s*=\s*(-?[\d.]+)', re.IGNORECASE)
_IF_RE = re.compile(r'^if\s+(.+)$', re.IGNORECASE)
_ELIF_RE = re.compile(r'^elif\s+(.+)$', re.IGNORECASE)
_NUM_RE = re.compile(r'^-?\d+(?:\.\d+)?$')
_VAR_EQ_RE = re.compile(r'^(\$[\w\\]+)\s*==\s*(-?\d+(?:\.\d+)?)$')
_VAR_GT_RE = re.compile(r'^(\$[\w\\]+)\s*>\s*(-?\d+(?:\.\d+)?)$')
_DRAW_RE = re.compile(r'^\s*draw(?:indexed(?:instanced)?)?\s*=', re.IGNORECASE)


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
    emission_rules: dict[str, dict[str, Any]] = {}
    sections = context.parse().all_sections
    offsets = section_line_offsets(context.mod_root, sections)
    for section in sections:
        section_emission = _scan_section_emission(section, context.mod_root)
        if section_emission is not None:
            emission_rules[section_source(context.mod_root, section) + '::' + section.name] = section_emission
        draws = [index for index, raw in enumerate(section.lines, start=1)
                 if _DRAW_RE.match(code(raw))]
        offset = offsets.get(id(section), 0)
        for index, raw in enumerate(section.lines, start=1):
            line = code(raw)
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
                bindings.append({
                    'file': section_source(context.mod_root, section),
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
                runs.append({
                    'file': section_source(context.mod_root, section),
                    'section': section.name,
                    'section_kind': _section_kind(section.name),
                    'line': offset + index,
                    'draws_after_run': len([draw for draw in draws if draw > index]),
                })
            else:
                bright = _BRIGHTNESS_RE.match(line)
                if bright:
                    token = bright.group(1).strip()
                    if _NUM_RE.match(token):
                        brightness.append(float(token))
    return {
        'bindings': bindings,
        'runs': runs,
        'brightness_values': sorted(set(brightness)),
        'emission_rules': emission_rules,
    }


def _scan_section_emission(section: Any, mod_root: Path) -> dict[str, Any] | None:
    """Return the RabbitFX emission verdict a section's lines express.

    Handles the four corpus shapes: an if/else literally setting brightness
    (Arcane ``$glowkey``), a conditional GlowMap plus a static brightness
    (SERA ``$glowToggle``), a ``$var > 0`` guard whose brightness is that same
    variable (NoM ``$SiMD1_Val_A``), and a bare static brightness (Neurolink).
    """
    stack: list[list[str]] = []  # [if_cond, current_branch_cond]
    branches: list[tuple[str, ...]] = [()]
    brightness_arms: list[tuple[tuple[str, ...], str]] = []
    glow_arms: list[tuple[tuple[str, ...], str]] = []
    hsv: dict[str, float] = {}
    for raw in section.lines:
        line = code(raw).strip()
        if not line:
            continue
        low = line.lower()
        m_if = _IF_RE.match(low)
        if m_if:
            cond = line[3:].strip()
            stack.append([cond, cond])
            branches.append(tuple(stack[i][1] for i in range(len(stack))))
            continue
        m_elif = _ELIF_RE.match(low)
        if m_elif and stack:
            cond = line[5:].strip()
            base = stack[-1][0]
            stack[-1][1] = f'!({base}) && ({cond})'
            branches[-1] = tuple(stack[i][1] for i in range(len(stack)))
            continue
        if low == 'else' and stack:
            base = stack[-1][0]
            stack[-1][1] = f'!({base})'
            branches[-1] = tuple(stack[i][1] for i in range(len(stack)))
            continue
        if low == 'endif' and stack:
            stack.pop()
            branches.pop()
            continue
        cond = branches[-1]
        bright = _BRIGHTNESS_RE.match(line)
        if bright:
            brightness_arms.append((cond, bright.group(1).strip()))
            continue
        glow = re.match(
            r'^Resource\\RabbitF[Xx]\\Glowmap\s*=\s*(?:(?:ref|res|reference)\s+)?(\S+)',
            line, re.IGNORECASE,
        )
        if glow:
            glow_arms.append((cond, glow.group(1).strip()))
            continue
        hsv_m = _HSV_RE.match(line)
        if hsv_m and _NUM_RE.match(hsv_m.group(2)):
            hsv[hsv_m.group(1).lower()] = float(hsv_m.group(2))
    if not brightness_arms and not glow_arms and not hsv:
        return None
    # Drop cleanup arms: a bare ``brightness = 0`` or Glowmap = null after a
    # pass is not an authored setting when a positive arm exists.
    positives = [
        (cond, val) for cond, val in brightness_arms
        if _NUM_RE.match(val) and float(val) > 0
    ]
    slider = next(
        ((cond, val) for cond, val in brightness_arms
         if not _NUM_RE.match(val) and val.startswith('$')),
        None,
    )
    hsv_tuple = tuple(hsv.get(k) for k in ('h', 's', 'v'))
    has_hsv = any(v is not None for v in hsv_tuple)
    if not positives and slider is None and not has_hsv:
        return None

    variable = ''
    on_value = None
    brightness_value = None
    off_brightness = 0.0
    kind = 'static'
    if slider is not None:
        cond, expr = slider
        cond_text = ' && '.join(cond)
        m_gt = _VAR_GT_RE.match(cond_text)
        variable = m_gt.group(1) if m_gt else expr
        on_value = float(m_gt.group(2)) if m_gt else 0.0
        brightness_value = None
        kind = 'slider'
    else:
        # A toggle variable comes from the positive arm's condition or from
        # the conditional GlowMap arm (Serena).
        toggle = None
        for cond, _val in positives:
            for part in reversed(cond):
                m_eq = _VAR_EQ_RE.match(part)
                if m_eq:
                    toggle = (m_eq.group(1), float(m_eq.group(2)))
                    break
            if toggle:
                break
        if toggle is None:
            for cond, val in glow_arms:
                if val.casefold() == 'null':
                    continue
                for part in reversed(cond):
                    m_eq = _VAR_EQ_RE.match(part)
                    if m_eq:
                        toggle = (m_eq.group(1), float(m_eq.group(2)))
                        break
                if toggle:
                    break
        if toggle is not None:
            variable, on_value = toggle
            brightness_value = max(float(val) for _c, val in positives) if positives else 0.0
            kind = 'toggle'
        elif positives:
            brightness_value = max(float(val) for _c, val in positives)
            kind = 'static'
    glow_resource = ''
    for cond, val in glow_arms:
        if val.casefold() == 'null':
            continue
        if not cond:
            glow_resource = val
            break
        if variable and any(variable in part for part in cond):
            glow_resource = val
            break
        if not glow_resource:
            glow_resource = val
    return {
        'kind': kind,
        'brightness': brightness_value,
        'variable': variable,
        'on_value': on_value,
        'off_brightness': off_brightness,
        'min_value': 0.0 if kind == 'slider' else None,
        'max_value': 100.0 if kind == 'slider' else None,
        'glow_resource': glow_resource,
        'hue': hsv_tuple[0] if hsv_tuple[0] is not None else 0.0,
        'saturation': hsv_tuple[1] if hsv_tuple[1] is not None else 1.0,
        'value': hsv_tuple[2] if hsv_tuple[2] is not None else 1.0,
        'has_hsv': has_hsv,
    }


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
        files = sorted({str(resolve(binding['resource'])) for binding in group})
        resources = sorted({binding['resource'] for binding in group})
        bound = resources[0]
        material_kind = MATERIAL_KINDS.get(kind)

        def settle(**fields: Any) -> HandoffDecision:
            return HandoffDecision(
                label=label, kind=kind, bound=bound, material_kind=material_kind,
                source_file=file, section=section_name, **fields,
            )

        real = [b for b in group if b['resource'].casefold() != 'null']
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
        elif len(group) > 1:
            # A conditional real binding plus its ``null`` cleanup arm is one
            # hand-off: the texture survives, the branch is recorded by the
            # emission/param decision on the draw.
            decisions.append(settle(file=files[0]))
        elif is_polluted_binding(bound, {}):
            # The rule the parser's binding path lives by: a slot a mod parks
            # under a staging name, or a dumped vanilla texture, is
            # shader-private data.  Deciding it would put it on a material.
            # Only the bound name is judged here: the file it loads is not
            # handed to this function.
            decisions.append(settle(
                reason='staging name or vanilla dump, not a material texture',
            ))
        elif files == ['None']:
            decisions.append(settle(
                reason='texture file unknown',
                warning=(
                    f'{label}: {bound} is not defined by a [Resource] section '
                    f'or names one without a filename'
                ),
            ))
        else:
            decisions.append(settle(file=files[0]))
    return decisions


def decide_rabbitfx_textures(
    evidence: dict[str, Any],
    resolve: Any = lambda resource: None,
    verdicts: list[HandoffDecision] | None = None,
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

    runs = evidence['runs']
    if runs:
        drawn = sum(1 for run in runs if run['draws_after_run'])
        downgrade.append(
            f'CommandList\\RabbitFx\\Run: invoked by {len(runs)} sections, {drawn} of them '
            f'followed by a draw; this is the RabbitFX glow pass{_brightness_text(evidence)}; '
            f'EFF has no shader for it, so only the GlowMap texture survives'
        )
    return applied, downgrade, warnings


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

    decided: list[MaterialDecision] = []
    for component in getattr(parsed, 'components', {}).values():
        for index, draw in enumerate(getattr(component, 'draws', ()) or ()):
            handoffs = getattr(draw, 'handoffs', ()) or ()
            if not handoffs:
                continue
            textures: dict[str, str] = {}
            downgrade: list[str] = []
            # Track which kinds this draw itself bound to a real (non-null)
            # resource so a post-draw cleanup ``GlowMap = null`` from an earlier
            # draw in the same section never inherits that earlier draw's
            # section-level verdict or emission rule.
            real_kinds_on_draw: set[str] = set()
            draw_glow_resource = ''
            for _f, _s, _l, kind, resource in handoffs:
                if kind not in _DECIDABLE_KINDS:
                    continue
                if resource.casefold() != 'null':
                    real_kinds_on_draw.add(kind)
                    if kind in ('Emissive', 'GlowMap'):
                        draw_glow_resource = resource
            for source_file, section, line, kind, resource in handoffs:
                if kind not in _DECIDABLE_KINDS:
                    continue
                verdict = by_section_kind.get((source_file, section, kind))
                if resource.casefold() == 'null':
                    if kind in real_kinds_on_draw and verdict is not None and verdict.decided:
                        # Conditional real binding + null arm on this same draw:
                        # handled by the non-null handoff and the emission rule.
                        continue
                    where = f'{source_file}:{section}:{line}: {kind}'
                    downgrade.append(f'{where}: cleared (bound to null); nothing to map')
                    continue
                if verdict is not None and verdict.decided:
                    textures[verdict.material_kind] = verdict.bound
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
            emission = None
            has_glow = bool(textures.get('Emissive')) or bool(draw_glow_resource)
            if evidence is not None:
                rules = evidence.get('emission_rules') or {}
                for source_file, section, _line, _kind, _resource in handoffs:
                    rule = rules.get(f'{source_file}::{section}')
                    if rule is None:
                        continue
                    if not (has_glow or rule.get('has_hsv')):
                        continue
                    emission = EmissionDecision(
                        kind=rule['kind'],
                        brightness=rule.get('brightness'),
                        variable=rule.get('variable', ''),
                        on_value=rule.get('on_value'),
                        off_brightness=rule.get('off_brightness'),
                        min_value=rule.get('min_value'),
                        max_value=rule.get('max_value'),
                        glow_resource=draw_glow_resource or rule.get('glow_resource', ''),
                        key_binding=rule.get('key_binding', ''),
                        hue=rule.get('hue', 0.0),
                        saturation=rule.get('saturation', 1.0),
                        value=rule.get('value', 1.0),
                        has_hsv=bool(rule.get('has_hsv')),
                    )
                    break
            if not textures and not downgrade and emission is None:
                continue
            decided.append(MaterialDecision(
                component_id=component.component_id,
                source_index=index,
                source='rabbitfx_textures',
                textures=textures,
                downgrade=downgrade,
                emission=emission,
            ))
    return decided


def _brightness_text(evidence: dict[str, Any]) -> str:
    values = evidence['brightness_values']
    if not values:
        return ''
    return ' at brightness ' + '/'.join(f'{value:g}' for value in values)


def _evidence(context: AdapterContext) -> dict[str, Any]:
    found = scan_rabbitfx_bindings(context)
    bindings = found['bindings']
    return {
        'binding_count': len(bindings),
        'kinds': sorted({binding['kind'] for binding in bindings}),
        'section_kinds': sorted({binding['section_kind'] for binding in bindings}),
        'run_count': len(found['runs']),
        'brightness_values': found['brightness_values'],
        'emission_rules': found.get('emission_rules', {}),
        'bindings': bindings,
        'runs': found['runs'],
    }


def _preconditions(context: AdapterContext) -> dict[str, bool]:
    evidence = context.extras['evidence']
    return {'rabbitfx_texture_binding_present': evidence['binding_count'] > 0}


def _settle(context: AdapterContext) -> tuple[Any, list[HandoffDecision]]:
    parsed = context.parse()
    # The registry hands over the evidence it recorded, so the report shows
    # the bindings each decision rests on.
    verdicts = decide_rabbitfx_handoffs(
        context.extras['evidence'], lambda resource: _filename(parsed, resource)
    )
    return parsed, verdicts


def _apply(context: AdapterContext) -> tuple[list[str], list[str], list[str], list[str], list[str]]:
    _, verdicts = _settle(context)
    applied, downgrade, warnings = decide_rabbitfx_textures(
        context.extras['evidence'], verdicts=verdicts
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
