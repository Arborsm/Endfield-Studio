"""``effect_diagnostics`` adapter: report shader, regex, and multi-layer effects.

Bridges :func:`studio.pipeline.efmi.effect_planner.analyze_mod_effects` into the
adapter registry and ``conversion-report.json``.  Every ``ShaderOverride``,
``ShaderRegex``, ``MultiLayerGroup``, and postprocess effect decision produces
structured diagnostics so no downgraded or unsupported effect is dropped
silently.

Imports of ``studio.pipeline.efmi.effect_planner`` are deferred into hook
bodies to keep adapter registration free of circular-import fragility.
"""
from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any

from studio.pipeline.adapters import Adapter, AdapterContext, register_adapter
from studio.pipeline.efmi.material_decisions import EffectDiagnostic, EffectTier

__all__ = ['format_effect_diagnostic']


def _serialize_diagnostic(diag: EffectDiagnostic) -> dict[str, Any]:
    return {
        'draw_name': diag.draw_name,
        'layer': diag.layer,
        'capability': diag.capability,
        'tier': diag.tier,
        'effect_summary': diag.effect_summary,
        'why_not_exact': diag.why_not_exact,
        'what_is_lost': diag.what_is_lost,
        'applied_fallback': diag.applied_fallback,
        'evidence': list(diag.evidence),
    }


def format_effect_diagnostic(diag: EffectDiagnostic | dict[str, Any]) -> str:
    """Format one :class:`EffectDiagnostic` as a single non-silent report line."""
    if isinstance(diag, dict):
        tier = str(diag.get('tier', ''))
        draw_name = str(diag.get('draw_name', ''))
        layer = str(diag.get('layer', ''))
        capability = str(diag.get('capability', ''))
        effect_summary = str(diag.get('effect_summary', ''))
        why_not_exact = str(diag.get('why_not_exact', ''))
        what_is_lost = str(diag.get('what_is_lost', ''))
        applied_fallback = str(diag.get('applied_fallback', ''))
    else:
        tier = diag.tier
        draw_name = diag.draw_name
        layer = diag.layer
        capability = diag.capability
        effect_summary = diag.effect_summary
        why_not_exact = diag.why_not_exact
        what_is_lost = diag.what_is_lost
        applied_fallback = diag.applied_fallback

    if draw_name and layer:
        target = f'{draw_name}/{layer}'
    else:
        target = draw_name or layer or '<unknown>'
    return (
        f'[{tier}] {target} ({capability}): {effect_summary} — '
        f'{why_not_exact} | lost: {what_is_lost} | fallback: {applied_fallback}'
    )


def _compute_plan(context: AdapterContext) -> Any:
    from studio.pipeline.efmi.effect_planner import analyze_mod_effects

    official = Path(context.official_package) if context.official_package else None
    plan = analyze_mod_effects(Path(context.mod_root), official_package=official)
    context.extras['effect_plan'] = plan
    return plan


def _get_or_compute_plan(context: AdapterContext) -> Any:
    plan = context.extras.get('effect_plan')
    if plan is not None:
        return plan
    return _compute_plan(context)


def _evidence(context: AdapterContext) -> dict[str, Any]:
    plan = _compute_plan(context)
    shader_count = len(getattr(plan, 'shaders', ()) or ())
    regex_count = len(getattr(plan, 'regex_plans', ()) or ())
    multi_layer_count = len(getattr(plan, 'multi_layer_plans', ()) or ())
    raw_diagnostics = tuple(getattr(plan, 'diagnostics', ()) or ())
    serialized = [_serialize_diagnostic(diag) for diag in raw_diagnostics]
    tier_counts = dict(sorted(Counter(diag['tier'] for diag in serialized).items()))
    return {
        'shader_count': shader_count,
        'regex_count': regex_count,
        'multi_layer_count': multi_layer_count,
        'diagnostic_count': len(serialized),
        'tier_counts': tier_counts,
        'diagnostics': serialized,
    }


def _preconditions(context: AdapterContext) -> dict[str, bool]:
    evidence = context.extras.get('evidence') or {}
    total = (
        int(evidence.get('shader_count', 0))
        + int(evidence.get('regex_count', 0))
        + int(evidence.get('multi_layer_count', 0))
    )
    return {'has_shader_or_regex_effects': total > 0}


def _apply(
    context: AdapterContext,
) -> tuple[list[str], list[str], list[str], list[str], list[str]]:
    plan = _get_or_compute_plan(context)
    raw_diagnostics = tuple(getattr(plan, 'diagnostics', ()) or ())
    applied: list[str] = []
    downgrade: list[str] = []
    warnings: list[str] = []
    serialized: list[dict[str, Any]] = []

    for diag in raw_diagnostics:
        serialized.append(_serialize_diagnostic(diag))
        line = format_effect_diagnostic(diag)
        if diag.tier in (EffectTier.EXACT.value, EffectTier.BAKE.value):
            applied.append(line)
        elif diag.tier == EffectTier.APPROXIMATE.value:
            downgrade.append(line)
        else:
            downgrade.append(line)
            warnings.append(line)

    if serialized:
        context.extras['adapter_diagnostics'] = serialized
    return applied, [], [], downgrade, warnings


def _decide(context: AdapterContext) -> list[Any]:
    from studio.pipeline.efmi.effect_planner import build_effect_material_decision

    plan = _get_or_compute_plan(context)
    parsed = context.parse()
    decisions: list[Any] = []
    for component in getattr(parsed, 'components', {}).values():
        for index, draw in enumerate(getattr(component, 'draws', ()) or ()):
            draw_name = getattr(draw, 'mesh_name', '') or (
                f'component{component.component_id}_draw{index}'
            )
            decision = build_effect_material_decision(
                component.component_id,
                index,
                draw_name,
                plan,
            )
            if decision is None:
                continue
            has_payload = any((
                decision.textures,
                decision.downgrade,
                decision.opacity is not None,
                decision.emission is not None,
                decision.param_rules,
                decision.transparency is not None,
                decision.material_props,
                decision.bake_recipes,
                decision.geometry_ops,
                decision.diagnostics,
            ))
            if has_payload:
                decisions.append(decision)
    return decisions


register_adapter(Adapter(
    name='effect_diagnostics',
    description=(
        'analyze ShaderOverride, ShaderRegex, MultiLayerGroup, and postprocess '
        'effects and emit structured diagnostics explaining every downgrade or loss'
    ),
    evidence=_evidence,
    preconditions=_preconditions,
    apply=_apply,
    decide=_decide,
))
