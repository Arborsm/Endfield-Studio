"""Where a draw's textures go in the EFF material, as the effect-library adapters decide it.

The parser records *what* a draw binds (``DrawRange.texture_refs``) by guessing
from resource names and pixel formats.  An adapter records *why* a texture was
handed over: ``rabbitfx_textures`` reads ``Resource\\RabbitFx\\Diffuse = ref X``
and knows the library feeds ``X`` to its base-colour input.  A
:class:`MaterialDecision` carries that conclusion from the decision stage
(``reconstruct.py``) to the exporter (``export/entry.py``) beside the existing
``efmi_texture_overrides_json`` channel, keyed by ``(component_id,
source_index)``.

Three rules keep the channel honest:

* A decision covers only the semantic kinds it is certain of.  For those the
  decision wins over the parser's name/format guess; every other kind keeps
  the parser's binding untouched.
* Two adapters deciding the same draw disagree only when they name different
  resources for the same kind; the one registered earlier wins
  (:func:`merge_material_decisions`).  ``opacity`` is one adapter's to give
  (``efmittl_translucency``), so a draw keeps the first one it is handed and
  a second is recorded as a ``downgrade`` line.  The conflict rules are
  exercised by unit tests with synthetic decisions.
* A merged decision's ``source`` names the adapter whose decision came first,
  which is not necessarily the one that settled a given kind, so
  ``kind_sources`` records the adapter behind each kind (and the ``opacity``).
* A draw without a decision is exported exactly as before (the fallback path).
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
import math

from dataclasses import dataclass, field, replace
from typing import Any

__all__ = [
    'DECISION_PROP',
    'DECISION_VERSION',
    'EmissionDecision',
    'MaterialDecision',
    'MaterialParamRule',
    'OpacityDecision',
    'OpacityLevel',
    'apply_material_decision',
    'decode_material_decision',
    'merge_material_decisions',
    'serialize_material_decision',
    'decided_textures',
]

#: Object custom-property key the decision travels under, beside
#: ``efmi_texture_overrides_json``.  ``serialize_material_decision`` writes it,
#: ``decode_material_decision`` reads it back.
DECISION_PROP = 'efmi_material_decision_json'

#: Payload layout version.  Bump when a field changes meaning; a consumer that
#: meets a newer payload treats the decision as absent and takes the fallback.
#: Version 2 adds ``kind_sources``; version 3 adds ``emission`` and the
#: per-material ``param_rules`` plus the TTL slider fields.  Every older payload
#: is still read (``decode_material_decision``).
DECISION_VERSION = 3
#: Payload versions this module reads.
_READABLE_VERSIONS = frozenset({1, 2, DECISION_VERSION})


@dataclass(frozen=True)
class OpacityLevel:
    """One step of an opacity key: ``alpha`` when the key variable is ``value``."""

    value: float
    alpha: float | None


#: ``OpacityDecision.kind``
OPACITY_KINDS = ('static', 'cycle', 'runtime', 'unset')


@dataclass(frozen=True)
class OpacityDecision:
    """The opacity one TTL draw is baked at.

    ``kind`` is what ``$\\EFMITTL\\alpha`` was: ``static`` (``alpha`` is the
    number), ``cycle`` (``levels`` are the values of the one float key the
    alpha follows, in key order), ``runtime`` (a formula nothing enumerates,
    baked once at ``alpha``, the default) or ``unset`` (nothing was staged;
    the library default 1).  ``alpha`` is the bake value of every kind but
    ``cycle``.  ``mask_channel`` is the channel of ``mask`` the bake reads
    (0 R / 1 G / 2 B / 3 A); ``mask`` is the resource, when staged.
    ``variable`` is the key variable whose values ``levels`` are (``cycle``
    only): the exporter's switch table for that variable is what tells which
    steps are reachable.
    """

    kind: str
    alpha: float | None = None
    mask: str = ''
    variable: str = ''
    mask_channel: int = 0
    mask_invert: bool = False
    levels: tuple[OpacityLevel, ...] = ()
    #: A persistent value the author also drives with a continuous GUI slider
    #: (``$gauze_op``); the default bake keeps the material's automatic alpha
    #: while ``ini_rules`` binds the material's alpha to this variable.
    slider_var: str = ''
    slider_min: float | None = None
    slider_max: float | None = None
    slider_default: float | None = None


@dataclass(frozen=True)
class EmissionDecision:
    """RabbitFX's ``$\\RabbitFX\\brightness`` (and optional HSV) verdict."""

    kind: str
    brightness: float | None = None
    variable: str = ''
    on_value: float | None = None
    off_brightness: float | None = None
    min_value: float | None = None
    max_value: float | None = None
    glow_resource: str = ''
    key_binding: str = ''
    hue: float = 0.0
    saturation: float = 1.0
    value: float = 1.0
    has_hsv: bool = False


@dataclass(frozen=True)
class MaterialParamRule:
    """A material scalar/colour rule the author exposed through a variable."""

    target_prop: str
    prop_kind: str
    expr: str
    variable: str = ''
    component: str = ''
    default: float | None = None
    min_val: float | None = None
    max_val: float | None = None
    is_bool: bool = False
    ui_label: str = ''
    key_raw: str = ''


@dataclass(frozen=True)
class MaterialDecision:
    """One adapter's verdict on one draw's material, as far as textures go.

    ``textures`` maps the semantic kind onto the resource the adapter decided,
    in the vocabulary of ``DrawRange.texture_refs``.  ``downgrade`` holds one
    line per hand-off the adapter saw and could not map, plus what it could
    not hold of the opacity.  ``opacity`` is the TTL adapter's translucency
    verdict (``None`` from every other adapter); an emission verdict joins as
    a further field in a later batch.  Each adapter fills only the fields it
    owns.  ``kind_sources`` maps every kind in ``textures`` and the
    ``opacity`` onto the adapter that settled it; an adapter's own decision
    has its ``source`` for each of its kinds.
    """

    component_id: int
    source_index: int
    source: str
    textures: dict[str, str] = field(default_factory=dict)
    downgrade: list[str] = field(default_factory=list)
    #: ``efmittl_translucency`` only: the opacity the diffuse bake is to hold.
    #: ``None`` on every other decision, and the reason a version-1 consumer
    #: treats this payload as absent.
    opacity: OpacityDecision | None = None
    kind_sources: dict[str, str] = field(default_factory=dict)
    emission: EmissionDecision | None = None
    param_rules: tuple[MaterialParamRule, ...] = ()

    @property
    def with_kind_sources(self) -> MaterialDecision:
        """Return the decision with its own kinds attributed to its ``source``."""
        sources = dict(self.kind_sources)
        for kind in self.textures:
            sources.setdefault(kind, self.source)
        if self.opacity is not None:
            sources.setdefault('opacity', self.source)
        if self.emission is not None:
            sources.setdefault('emission', self.source)
        for rule in self.param_rules:
            sources.setdefault(f'param:{rule.target_prop}', self.source)
        return replace(self, kind_sources=sources)

    @property
    def key(self) -> tuple[int, int]:
        return (self.component_id, self.source_index)

    def to_json(self) -> dict[str, Any]:
        return {
            'version': DECISION_VERSION,
            'component_id': self.component_id,
            'source_index': self.source_index,
            'source': self.source,
            'textures': dict(self.textures),
            'downgrade': list(self.downgrade),
            'kind_sources': dict(self.with_kind_sources.kind_sources),
        } | ({'opacity': _opacity_to_json(self.opacity)} if self.opacity is not None else {}) \
          | ({'emission': _emission_to_json(self.emission)} if self.emission is not None else {}) \
          | ({'param_rules': [_param_rule_to_json(r) for r in self.param_rules]}
             if self.param_rules else {})


def _opacity_to_json(opacity: OpacityDecision) -> dict[str, Any]:
    return {
        'kind': opacity.kind,
        'alpha': opacity.alpha,
        'mask': opacity.mask,
        'variable': opacity.variable,
        'mask_channel': opacity.mask_channel,
        'mask_invert': opacity.mask_invert,
        'levels': [[level.value, level.alpha] for level in opacity.levels],
        'slider_var': opacity.slider_var,
        'slider_min': opacity.slider_min,
        'slider_max': opacity.slider_max,
        'slider_default': opacity.slider_default,
    }


def _emission_to_json(emission: EmissionDecision) -> dict[str, Any]:
    return {
        'kind': emission.kind,
        'brightness': emission.brightness,
        'variable': emission.variable,
        'on_value': emission.on_value,
        'off_brightness': emission.off_brightness,
        'min_value': emission.min_value,
        'max_value': emission.max_value,
        'glow_resource': emission.glow_resource,
        'key_binding': emission.key_binding,
        'hue': emission.hue,
        'saturation': emission.saturation,
        'value': emission.value,
        'has_hsv': emission.has_hsv,
    }


def _emission_from_json(raw: Any) -> EmissionDecision | None:
    if not isinstance(raw, dict):
        return None
    try:
        kind = str(raw['kind'])
        variable = str(raw.get('variable', ''))
        glow_resource = str(raw.get('glow_resource', ''))
        key_binding = str(raw.get('key_binding', ''))
        numbers = {
            key: raw.get(key)
            for key in ('brightness', 'on_value', 'off_brightness',
                        'min_value', 'max_value', 'hue', 'saturation', 'value')
        }
        has_hsv = bool(raw.get('has_hsv', False))
    except (KeyError, TypeError, ValueError):
        return None
    if kind not in ('static', 'toggle', 'slider', 'expr'):
        return None
    if any(value is not None and not _number(value) for value in numbers.values()):
        return None
    return EmissionDecision(
        kind=kind,
        brightness=None if numbers['brightness'] is None else float(numbers['brightness']),
        variable=variable,
        on_value=None if numbers['on_value'] is None else float(numbers['on_value']),
        off_brightness=None if numbers['off_brightness'] is None else float(numbers['off_brightness']),
        min_value=None if numbers['min_value'] is None else float(numbers['min_value']),
        max_value=None if numbers['max_value'] is None else float(numbers['max_value']),
        glow_resource=glow_resource,
        key_binding=key_binding,
        hue=float(numbers['hue']) if numbers['hue'] is not None else 0.0,
        saturation=float(numbers['saturation']) if numbers['saturation'] is not None else 1.0,
        value=float(numbers['value']) if numbers['value'] is not None else 1.0,
        has_hsv=has_hsv,
    )


def _param_rule_to_json(rule: MaterialParamRule) -> dict[str, Any]:
    return {
        'target_prop': rule.target_prop,
        'prop_kind': rule.prop_kind,
        'expr': rule.expr,
        'variable': rule.variable,
        'component': rule.component,
        'default': rule.default,
        'min_val': rule.min_val,
        'max_val': rule.max_val,
        'is_bool': rule.is_bool,
        'ui_label': rule.ui_label,
        'key_raw': rule.key_raw,
    }


def _param_rule_from_json(raw: Any) -> MaterialParamRule | None:
    if not isinstance(raw, dict):
        return None
    try:
        target_prop = str(raw['target_prop'])
        prop_kind = str(raw['prop_kind'])
        expr = str(raw['expr'])
        variable = str(raw.get('variable', ''))
        component = str(raw.get('component', ''))
        is_bool = bool(raw.get('is_bool', False))
        ui_label = str(raw.get('ui_label', ''))
        key_raw = str(raw.get('key_raw', ''))
        default = raw.get('default')
        min_val = raw.get('min_val')
        max_val = raw.get('max_val')
    except (KeyError, TypeError, ValueError):
        return None
    if prop_kind not in ('float', 'color', 'vector', 'keyword'):
        return None
    if any(v is not None and not _number(v) for v in (default, min_val, max_val)):
        return None
    return MaterialParamRule(
        target_prop=target_prop, prop_kind=prop_kind, expr=expr,
        variable=variable, component=component,
        default=None if default is None else float(default),
        min_val=None if min_val is None else float(min_val),
        max_val=None if max_val is None else float(max_val),
        is_bool=is_bool, ui_label=ui_label, key_raw=key_raw,
    )


def _opacity_from_json(raw: Any) -> OpacityDecision | None:
    """Read the ``opacity`` member; ``None`` unless every field has its type."""
    if not isinstance(raw, dict):
        return None
    try:
        kind = raw['kind']
        alpha = raw['alpha']
        mask = raw['mask']
        variable = raw['variable']
        channel = raw['mask_channel']
        invert = raw['mask_invert']
        if not _number(raw['alpha']) and raw['alpha'] is not None:
            raise TypeError('alpha')
        levels = [(float(value), alpha_of) for value, alpha_of in raw['levels']]
        if not all(
            _number(value) and (alpha_of is None or _number(alpha_of))
            for value, alpha_of in levels
        ):
            raise TypeError('levels')
    except (KeyError, TypeError, ValueError):
        return None
    if (
        kind not in OPACITY_KINDS
        or not isinstance(mask, str)
        or not isinstance(variable, str)
        or not isinstance(channel, int)
        or isinstance(channel, bool)
        or not isinstance(invert, bool)
    ):
        return None
    return OpacityDecision(
        kind=kind,
        alpha=float(alpha) if alpha is not None else None,
        mask=mask,
        variable=variable,
        mask_channel=channel,
        mask_invert=invert,
        levels=tuple(OpacityLevel(float(value), None if alpha_of is None else float(alpha_of))
                     for value, alpha_of in levels),
        slider_var=str(raw.get('slider_var', '') or ''),
        slider_min=(float(raw['slider_min']) if _number(raw.get('slider_min')) else None),
        slider_max=(float(raw['slider_max']) if _number(raw.get('slider_max')) else None),
        slider_default=(float(raw['slider_default']) if _number(raw.get('slider_default')) else None),
    )


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def merge_material_decisions(
    decisions: Iterable[MaterialDecision],
    adapter_order: Mapping[str, int] | None = None,
) -> dict[tuple[int, int], MaterialDecision]:
    """Fold one decision per adapter and draw into one decision per draw.

    ``adapter_order`` ranks adapters the way the registry runs them (name
    order); an adapter it does not name ranks last, in arrival order.  For
    each kind the earliest-ranked adapter to name it keeps it.  A later
    adapter naming the same kind with a different resource adds a
    ``downgrade`` line saying which resource it wanted and whose won, so a
    conflict is visible rather than silent.  ``downgrade`` lines are
    concatenated in that same adapter order.  ``kind_sources`` follows the
    kinds: it names the adapter whose resource was kept for each kind, and
    the one whose ``opacity`` was kept.
    """
    order = dict(adapter_order or {})
    ranked = sorted(
        enumerate(decisions),
        key=lambda item: (order.get(item[1].source, len(order)), item[0]),
    )
    merged: dict[tuple[int, int], MaterialDecision] = {}
    for _, decision in ranked:
        decision = decision.with_kind_sources
        current = merged.get(decision.key)
        if current is None:
            merged[decision.key] = decision
            continue
        textures = dict(current.textures)
        kind_sources = dict(current.kind_sources)
        downgrade = list(current.downgrade)
        for kind, resource in decision.textures.items():
            if kind not in textures:
                textures[kind] = resource
                kind_sources[kind] = decision.kind_sources.get(kind, decision.source)
            elif textures[kind] != resource:
                downgrade.append(
                    f'{decision.source}: {kind} = {resource} ignored; '
                    f'{current.source} already decided {kind} = {textures[kind]}'
                )
        downgrade.extend(decision.downgrade)
        emission = current.emission
        if decision.emission is not None and current.emission is not None:
            downgrade.append(
                f'{decision.source}: emission ignored; {current.source} already decided it'
            )
        elif decision.emission is not None:
            emission = decision.emission
            kind_sources['emission'] = decision.source
        param_rules = list(current.param_rules)
        known_rule = {(r.target_prop, r.prop_kind, r.component) for r in param_rules}
        for rule in decision.param_rules:
            key = (rule.target_prop, rule.prop_kind, rule.component)
            if key not in known_rule:
                param_rules.append(rule)
                known_rule.add(key)
                kind_sources[f'param:{rule.target_prop}'] = decision.source
        if decision.opacity is not None and current.opacity is not None:
            downgrade.append(
                f'{decision.source}: opacity ignored; {current.source} already decided it'
            )
            kept_opacity = current.opacity
        elif decision.opacity is not None:
            kept_opacity = decision.opacity
            kind_sources['opacity'] = decision.source
        else:
            kept_opacity = current.opacity
        merged[decision.key] = replace(
            current,
            textures=textures,
            downgrade=downgrade,
            opacity=kept_opacity,
            emission=emission,
            param_rules=tuple(param_rules),
            kind_sources=kind_sources,
        )
    return merged


def serialize_material_decision(decision: MaterialDecision) -> str:
    import json

    return json.dumps(decision.to_json(), ensure_ascii=False, separators=(',', ':'))


def decode_material_decision(raw: Any) -> MaterialDecision | None:
    """Read back what ``serialize_material_decision`` wrote.

    ``None`` for an absent, unreadable or newer payload: the consumer then
    takes the fallback path, exactly as if no adapter had decided anything.
    """
    import json

    if not raw:
        return None
    try:
        payload = json.loads(raw) if isinstance(raw, (str, bytes)) else raw
    except (TypeError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    version = payload.get('version')
    if version not in _READABLE_VERSIONS or isinstance(version, bool):
        return None
    try:
        component_id = int(payload['component_id'])
        source_index = int(payload['source_index'])
        source = str(payload['source'])
        textures = {
            str(kind): str(resource)
            for kind, resource in (payload.get('textures') or {}).items()
        }
        downgrade = [str(line) for line in (payload.get('downgrade') or ())]
    except (KeyError, TypeError, ValueError):
        return None
    opacity_raw = payload.get('opacity')
    opacity = _opacity_from_json(opacity_raw) if opacity_raw is not None else None
    if opacity_raw is not None and opacity is None:
        return None
    emission_raw = payload.get('emission')
    emission = _emission_from_json(emission_raw) if emission_raw is not None else None
    if emission_raw is not None and emission is None:
        return None
    param_rules: list[MaterialParamRule] = []
    if version >= 3:
        raw_rules = payload.get('param_rules') or []
        if not isinstance(raw_rules, list):
            return None
        for raw_rule in raw_rules:
            rule = _param_rule_from_json(raw_rule)
            if rule is None:
                return None
            param_rules.append(rule)
    if version == 1:
        # Version 1 named one adapter for the whole decision, so every kind
        # in ``textures`` and the ``opacity`` are that adapter's.
        kind_sources = {kind: source for kind in textures}
        if opacity is not None:
            kind_sources['opacity'] = source
        if emission is not None:
            kind_sources['emission'] = source
        for rule in param_rules:
            kind_sources[f'param:{rule.target_prop}'] = source
    else:
        raw = payload.get('kind_sources')
        if not isinstance(raw, dict):
            return None
        kind_sources = {str(kind): str(name) for kind, name in raw.items()}
    return MaterialDecision(
        component_id=component_id,
        source_index=source_index,
        source=source,
        textures=textures,
        downgrade=downgrade,
        opacity=opacity,
        emission=emission,
        param_rules=tuple(param_rules),
        kind_sources=kind_sources,
    )


def apply_material_decision(
    decision: MaterialDecision | None,
    fallback: Mapping[str, str],
) -> dict[str, str]:
    """Return the draw's ``kind -> resource`` table the exporter should use.

    The kinds the decision covers take the decided resource; every other kind
    keeps the parser's binding.  A ``None`` decision returns the fallback
    unchanged, which is what keeps the fallback path byte-for-byte what it was.
    """
    if decision is None:
        return dict(fallback)
    merged = dict(fallback)
    merged.update(decision.textures)
    return merged


def decided_textures(
    decision: MaterialDecision | None,
    fallback: Mapping[str, str],
) -> dict[str, str]:
    """Return only the kinds where the decision changes what the parser bound.

    Empty when the decision names nothing new, which is the common case: the
    adapters usually confirm what name inference already found.
    """
    if decision is None:
        return {}
    return {
        kind: resource
        for kind, resource in decision.textures.items()
        if fallback.get(kind) != resource
    }
