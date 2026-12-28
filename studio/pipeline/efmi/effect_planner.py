"""Unified shader effect capability planner for Endfield Studio.

Replaces the legacy 9-bucket regex classifier with a policy-driven planner
built on top of :mod:`studio.pipeline.efmi.shader_ir`,
:mod:`studio.pipeline.efmi.pass_graph`, and
:mod:`studio.pipeline.efmi.official_mat_caps`.

HLSL source files (``.hlsl``) are the primary input; DXBC ``.bin`` files are
analyzed only when no sibling ``.hlsl`` exists for that shader stem (or when
explicitly referenced by an INI section).  No offscreen/WARP shader probing is
performed here; only pure-Python :class:`MaskHistogramResult` statistics are
consumed when supplied.

Every shader, ``[ShaderRegex*]`` patch, and multi-layer composite group is
mapped onto explicit :data:`CAPABILITY_KINDS` with one of four fidelity tiers
(``exact`` / ``bake`` / ``approximate`` / ``unsupported``), whitelist-validated
EFFMAT edits, declarative bake / geometry steps, and structured
:class:`EffectDiagnostic` explanations.  No non-``exact`` capability is ever
left silent, UV dither is never used as an automatic fallback, and unverified
material-property approximations remain opt-in
(``allow_experimental_approximations=False`` by default).
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Collection, Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
import re
from typing import Any

from studio.pipeline.efmi.material_decisions import (
    BakeRecipe,
    EffectDiagnostic,
    EffectTier,
    GeometryOp,
    MaterialDecision,
    TransparencyDecision,
    TransparencyMode,
)
from studio.pipeline.efmi.official_mat_caps import (
    OfficialMaterialCaps,
    find_transparent_donor,
    load_official_material_caps,
    validate_effmat_edits,
)
from studio.pipeline.efmi.pass_graph import (
    BlendSpec,
    MultiLayerGroup,
    PassGraph,
    PassNode,
    ShaderRegexEntry,
    build_pass_graph,
)
from studio.pipeline.efmi.shader_ir import (
    AlphaOrigin,
    CoordSpace,
    DiscardFact,
    PANEL_RECT_ROW,
    PRIVATE_SLOT_MIN,
    ShaderAnalysis,
    ShaderAnalysisCache,
    ShaderStage,
    analyze_shader_file,
    analyze_shader_regex,
    to_json_dict,
)
from studio.pipeline.efmi.shader_probe import MaskHistogramResult

__all__ = [
    'CAPABILITY_KINDS',
    'EffectCapability',
    'ShaderEffectPlan',
    'ModEffectPlan',
    'plan_shader_effects',
    'plan_regex_effect',
    'analyze_mod_effects',
    'build_effect_material_decision',
    'mod_effect_plan_to_json',
]

CAPABILITY_KINDS: tuple[str, ...] = (
    'alpha_test',
    'per_pixel_alpha',
    'blend_state',
    'multi_layer_composite',
    'screen_space_effect',
    'depth_or_camera_dependent',
    'shadow_depth_mask',
    'auxiliary_pass',
    'static_color_tex_op',
    'detail_normal_specular',
    'custom_emission',
    'view_angle_effect',
    'light_angle_toon',
    'outline_custom',
    'vertex_displacement',
    'weather_wet_rain',
    'dynamic_time_color',
    'additive_overlay',
    'ui_panel',
    'shader_regex_patch',
    'crossib_rig',
    'rabbitfx_effect',
)

_TIER_RANK: dict[str, int] = {
    EffectTier.EXACT.value: 0,
    EffectTier.BAKE.value: 1,
    EffectTier.APPROXIMATE.value: 2,
    EffectTier.UNSUPPORTED.value: 3,
}

_MASK_HARD_BLOCK_RATIO = 0.01
_EXTREME_ALPHA_THRESHOLD = 0.9
_UNVERIFIED_TRANSPARENT_NOTE = (
    'transparent float overrides (_SurfaceType=1, _SrcBlend, _DstBlend, _ZWrite=0, render_queue) '
    'and keyword._ALPHABLEND_ON are pending in-game verification (待实机验证) when no official transparent donor matches'
)
_REGEX_HARD_LIGHT_OR_BLEND_RE = re.compile(
    r'\b(?:tonemap|gamma|aces|exposure|fog|bloom|outline|blend)\b',
    re.IGNORECASE,
)
_TEX_SOURCE_RE = re.compile(r'^t\d+(?:\.[xyzwrgba])?$', re.IGNORECASE)
_ALPHA_SOURCE_RE = re.compile(r'(?:^|[:_\W])(?:alpha|mask|opacity|cutout)(?:$|[:_\W])', re.IGNORECASE)
_SHADER_BIN_SUFFIX_RE = re.compile(r'\.(?:vs|ps|cs|gs|hs|ds)_\d+_\d+(?:\.[0-9a-fA-F]+)?$', re.IGNORECASE)
_SHADER_SUFFIX_PRIORITY: dict[str, int] = {'.hlsl': 0, '.bin': 1, '.asm': 2}
_AUXILIARY_PASS_RE = re.compile(r'outline|shadow|depth|g_?buffer|z_?prepass', re.IGNORECASE)


@dataclass(frozen=True)
class EffectCapability:
    """One recognized shader effect capability and its EFF lowering decision."""

    kind: str
    tier: str
    eff_lowering: str | None
    evidence: tuple[str, ...]
    params: dict[str, Any] = field(default_factory=dict)
    user_reason: str = ''
    what_is_lost: str = ''


@dataclass(frozen=True)
class ShaderEffectPlan:
    """Complete capability plan for one shader file or IR analysis."""

    filename: str
    stage: str
    analysis: ShaderAnalysis
    referenced: bool
    ini_sections: tuple[str, ...]
    capabilities: tuple[EffectCapability, ...]
    overall_tier: str
    transparency: TransparencyDecision | None
    material_props: dict[str, str]
    bake_recipes: tuple[BakeRecipe, ...]
    geometry_ops: tuple[GeometryOp, ...]
    diagnostics: tuple[EffectDiagnostic, ...]


@dataclass(frozen=True)
class ModEffectPlan:
    """Whole-mod capability plan spanning shaders, pass graph, and regex patches."""

    root: str
    pass_graph: PassGraph
    shaders: tuple[ShaderEffectPlan, ...]
    regex_plans: tuple[dict[str, Any], ...]
    multi_layer_plans: tuple[dict[str, Any], ...]
    diagnostics: tuple[EffectDiagnostic, ...]
    summary: dict[str, Any]


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _worst_tier(tiers: Sequence[str], default: str = EffectTier.EXACT.value) -> str:
    if not tiers:
        return default
    return max(tiers, key=lambda t: _TIER_RANK.get(t, 3))


def _is_disabled_rel(root: Path, path: Path) -> bool:
    try:
        parts = path.relative_to(root).parts
    except ValueError:
        parts = path.parts
    return any(part.lower().startswith('disabled') for part in parts)


def _select_transparent_donor(
    official_caps: Mapping[str, OfficialMaterialCaps] | None,
    target_mat_caps: OfficialMaterialCaps | None,
) -> tuple[OfficialMaterialCaps | None, bool]:
    """Return ``(donor_caps, viable)`` for transparent blend lowering.

    When ``official_caps`` is explicitly provided (even empty) and no
    transparent donor exists anywhere, returns ``(None, False)`` so callers
    fail closed instead of emitting unbacked transparent material edits.
    When ``official_caps`` is ``None`` and no ``target_mat_caps`` is given,
    whitelist-only transparent float overrides remain eligible (``viable=True``)
    and are flagged as pending in-game verification.
    """
    if target_mat_caps is not None and target_mat_caps.is_transparent:
        return target_mat_caps, True
    if official_caps is not None:
        donor = find_transparent_donor(official_caps)
        if donor is not None:
            return donor, True
        return None, False
    return None, True


def _build_transparent_props(
    blend_spec: BlendSpec | None,
    layer_index: int,
    *,
    official_caps: Mapping[str, OfficialMaterialCaps] | None = None,
    target_mat_caps: OfficialMaterialCaps | None = None,
    allow_experimental_approximations: bool = False,
) -> tuple[dict[str, str], list[str], str, bool, bool]:
    """Build and validate EFFMAT edits for ``alpha_blend`` / ``layered_blend``.

    Returns ``(safe_props, rejected_reasons, donor_name, viable, needs_verification)``.
    Never emits ``tag.RenderType=Transparent`` (zero official ``.mat`` files
    carry that tag).  ``keyword._ALPHABLEND_ON`` is emitted only when the
    selected official donor already declares it or when
    ``allow_experimental_approximations`` is explicitly enabled.
    """
    donor, viable = _select_transparent_donor(official_caps, target_mat_caps)
    if not viable:
        return {}, ['no official transparent donor material available'], '', False, True

    src_blend, dst_blend = (5, 10)
    if blend_spec is not None:
        mapped = blend_spec.to_unity_blend_ints()
        if mapped is not None:
            src_blend, dst_blend = mapped

    queue = min(5000, max(0, 3000 + layer_index))
    candidate: dict[str, str] = {
        'float._SurfaceType': '1',
        'float._BlendMode': '0',
        'float._SrcBlend': str(src_blend),
        'float._DstBlend': str(dst_blend),
        'float._AlphaSrcBlend': '1',
        'float._AlphaDstBlend': '10',
        'float._AlphaPremultiply': '0',
        'float._ZWrite': '0',
        'float._TransparentDepthWrite': '0',
        'float._EnableAlphaTest': '0',
        'float._AlphaClip': '0',
        'float._EnableOutline': '0',
        'render_queue': str(queue),
    }

    donor_has_alphablend = donor is not None and '_ALPHABLEND_ON' in donor.keywords
    if donor_has_alphablend or allow_experimental_approximations:
        candidate['keyword._ALPHABLEND_ON'] = '1'
        candidate['keyword._ALPHATEST_ON'] = '0'
        candidate['keyword._ALPHAPREMULTIPLY_ON'] = '0'

    validation_caps = (
        target_mat_caps
        if (target_mat_caps is not None and target_mat_caps.is_transparent)
        else donor
    )
    safe, rejected = validate_effmat_edits(candidate, validation_caps)
    donor_name = donor.name if donor is not None else ''
    needs_verification = donor is None or not donor_has_alphablend
    return safe, rejected, donor_name, True, needs_verification


def _build_alpha_test_props(
    threshold: float,
    *,
    target_mat_caps: OfficialMaterialCaps | None = None,
) -> tuple[dict[str, str], list[str]]:
    """Build and validate EFFMAT edits for ``alpha_test``.

    Official materials enable alpha testing with ``float._EnableAlphaTest=1``
    (with ``float._AlphaClip=0``) and ``float._AlphaClipThreshold``.
    """
    thresh_str = f'{threshold:g}'
    candidate: dict[str, str] = {
        'float._SurfaceType': '0',
        'float._EnableAlphaTest': '1',
        'float._AlphaClip': '0',
        'render_queue': '2450',
    }
    if target_mat_caps is None or '_AlphaClipThreshold' in target_mat_caps.floats:
        candidate['float._AlphaClipThreshold'] = thresh_str
    elif '_AlphaCutoff' in target_mat_caps.floats:
        candidate['float._AlphaCutoff'] = thresh_str
    elif '_Cutoff' in target_mat_caps.floats:
        candidate['float._Cutoff'] = thresh_str
    return validate_effmat_edits(candidate, target_mat_caps)


def _pick_caps_for_feature(
    official_caps: Mapping[str, OfficialMaterialCaps] | None,
    target_mat_caps: OfficialMaterialCaps | None,
    predicate: Any,
) -> OfficialMaterialCaps | None:
    if target_mat_caps is not None and predicate(target_mat_caps):
        return target_mat_caps
    if official_caps:
        for caps in official_caps.values():
            if predicate(caps):
                return caps
    return None


def _propose_view_angle_candidate(
    official_caps: Mapping[str, OfficialMaterialCaps] | None,
    target_mat_caps: OfficialMaterialCaps | None,
) -> tuple[dict[str, str], list[str], str]:
    """Identify a candidate official view-angle override (does not apply unless opted in)."""
    feature_table: tuple[tuple[str, str, str], ...] = (
        ('supports_silk_stockings', '_SilkStockings', 'silk_stockings'),
        ('supports_fresnel', '_EnableStylizedFresnel', 'stylized_fresnel'),
        ('supports_matcap', '_UseMatcap', 'matcap'),
        ('supports_iridescent', '_SpecRampIridescentMode', 'iridescent'),
    )
    for attr, prop_name, label in feature_table:
        caps = _pick_caps_for_feature(
            official_caps,
            target_mat_caps,
            lambda c, a=attr: getattr(c, a),
        )
        if caps is None:
            continue
        candidate: dict[str, str] = {}
        if prop_name in caps.floats:
            candidate[f'float.{prop_name}'] = '1'
        elif attr == 'supports_silk_stockings' and '_Pantyhose' in caps.floats:
            candidate['float._Pantyhose'] = '1'
        elif attr == 'supports_fresnel' and '_StylizedFresnelAmount' in caps.floats:
            candidate['float._StylizedFresnelAmount'] = '1'
        if not candidate:
            continue
        safe, rejected = validate_effmat_edits(candidate, caps)
        if safe:
            return safe, rejected, label
    return {}, [], ''


def _make_diagnostic(
    draw_name: str,
    layer: str,
    capability: str,
    tier: str,
    effect_summary: str,
    why_not_exact: str,
    what_is_lost: str,
    applied_fallback: str,
    evidence: Sequence[str] = (),
) -> EffectDiagnostic:
    return EffectDiagnostic(
        draw_name=draw_name,
        layer=layer,
        capability=capability,
        tier=tier,
        effect_summary=effect_summary,
        why_not_exact=why_not_exact,
        what_is_lost=what_is_lost,
        applied_fallback=applied_fallback,
        evidence=tuple(evidence),
    )


def _matching_multi_layer_groups(
    filename: str,
    pass_nodes: Sequence[PassNode],
    multi_layer_groups: Sequence[MultiLayerGroup],
) -> list[MultiLayerGroup]:
    """Only the consumer merges layers. A shared VS or a layer producer does not."""
    if pass_nodes:
        node_ids = {n.id for n in pass_nodes}
        return [group for group in multi_layer_groups if group.composite_pass_id in node_ids]
    return [
        group for group in multi_layer_groups
        if (group.composite_shader or '').replace('\\', '/').casefold() == filename
    ]


def _resolve_mask_resource(analysis: ShaderAnalysis) -> tuple[str, int]:
    target_slot = next((s for o in analysis.outputs if o.target == 0 for s in o.alpha_slots), None)
    if target_slot is not None:
        for samp in analysis.samples:
            if samp.slot == target_slot:
                return samp.resource_name or f't{target_slot}', 3
        return f't{target_slot}', 3
    if analysis.discard is not None and analysis.discard.condition_sources:
        return analysis.discard.condition_sources[0], 3
    return '', 3


def _merge_props(dst: dict[str, str], incoming: Mapping[str, str]) -> None:
    for key, val in incoming.items():
        dst.setdefault(key, val)


def _has_alpha_discard_source(discard: DiscardFact | None) -> bool:
    """Return True when discard depends on a texture sample or alpha/mask source.

    Filters out non-alpha guards such as ``resinfo:*`` / ``dims`` null-texture
    checks, ``SV_Position`` scissor guards, depth checks, and pure constants.
    """
    if discard is None or not discard.present or not discard.condition_sources:
        return False
    for src in discard.condition_sources:
        s = src.strip()
        if not s:
            continue
        sl = s.lower()
        if (
            sl.startswith('resinfo')
            or sl in ('dims', 'sv_position', 'position', 'depth', 'const')
            or sl.startswith('dims.')
            or sl.startswith('sv_position.')
            or sl.startswith('position.')
        ):
            continue
        if _TEX_SOURCE_RE.match(s) or _ALPHA_SOURCE_RE.search(s):
            return True
    return False


def _has_mode_split(analysis: ShaderAnalysis, *, discard_present: bool = True) -> bool:
    """True when a shader mixes a binary cutout threshold with a translucent mode."""
    discard = analysis.discard
    if discard_present and discard is not None and discard.present and discard.mode_gate_var:
        return True
    for out in analysis.outputs:
        if out.target == 0 and out.is_binary_clamped and out.clamp_threshold is not None:
            has_smooth_origin = any(
                ao in (AlphaOrigin.TEXTURE_UV, AlphaOrigin.VERTEX_COLOR, AlphaOrigin.MIXED)
                for ao in out.alpha_origins
            )
            if out.clamp_threshold >= _EXTREME_ALPHA_THRESHOLD and has_smooth_origin:
                return True
            if (
                discard_present
                and discard is not None
                and discard.present
                and out.clamp_threshold != discard.threshold
            ):
                return True
    return False


def _extract_thresholds(
    analysis: ShaderAnalysis,
    *,
    discard_present: bool = True,
) -> tuple[float | None, float | None]:
    """Return ``(exact_threshold, clamp_threshold)`` from discard / clamp facts."""
    discard_thresh = (
        analysis.discard.threshold
        if discard_present and analysis.discard is not None and analysis.discard.present
        else None
    )
    clamp_thresh = next(
        (o.clamp_threshold for o in analysis.outputs if o.target == 0 and o.is_binary_clamped and o.clamp_threshold is not None),
        None,
    )
    if (
        clamp_thresh is not None
        and 0.0 < clamp_thresh < 1.0
        and (discard_thresh is None or discard_thresh >= 1.0)
    ):
        exact = clamp_thresh
    else:
        exact = discard_thresh if discard_thresh is not None else clamp_thresh
    return exact, clamp_thresh


def _transparent_unverified_suffix(needs_verification: bool) -> str:
    return f' [{_UNVERIFIED_TRANSPARENT_NOTE}]' if needs_verification else ''


# ---------------------------------------------------------------------------
# Public planning API
# ---------------------------------------------------------------------------

def plan_shader_effects(
    analysis: ShaderAnalysis,
    *,
    pass_nodes: Sequence[PassNode] = (),
    multi_layer_groups: Sequence[MultiLayerGroup] = (),
    file_time_rows: Collection[int] = (),
    mask_histogram: MaskHistogramResult | None = None,
    official_caps: Mapping[str, OfficialMaterialCaps] | None = None,
    target_mat_caps: OfficialMaterialCaps | None = None,
    allow_approximate_layered_alpha: bool = True,
    allow_experimental_approximations: bool = False,
) -> ShaderEffectPlan:
    """Build a unified :class:`ShaderEffectPlan` from one :class:`ShaderAnalysis`."""
    filename = analysis.filename or '<anonymous>'
    stage_str = analysis.stage.value
    ini_sections = tuple(n.id for n in pass_nodes)
    referenced = bool(pass_nodes)

    capabilities: list[EffectCapability] = []
    diagnostics: list[EffectDiagnostic] = []
    bake_recipes: list[BakeRecipe] = []
    geometry_ops: list[GeometryOp] = []
    material_props: dict[str, str] = {}
    transparency: TransparencyDecision | None = None

    outputs = analysis.outputs
    samples = analysis.samples
    discard = analysis.discard
    vertex = analysis.vertex

    ini_time_rows = sorted(set(file_time_rows) & set(analysis.ini_params_reads))
    depends_on_time = (
        any(o.depends_on_time for o in outputs)
        or bool(ini_time_rows)
        or bool(analysis.text_time_indices)
        or (vertex is not None and vertex.depends_on_time)
    )
    file_cf = filename.replace('\\', '/').casefold()
    ps_nodes = [
        n for n in pass_nodes if 'ps' in n.shader_files and (
            not analysis.filename or n.shader_files['ps'].replace('\\', '/').casefold() == file_cf
        )
    ]
    has_ps_stage = 'ps' in analysis.stages and (not referenced or bool(ps_nodes))
    primary_output = next((o for o in outputs if o.target == 0), None) if has_ps_stage else None
    # A shader may be reused for both a scene draw and an offscreen capture.
    aux_match = _AUXILIARY_PASS_RE.search(file_cf.rsplit('/', 1)[-1])
    scene_nodes = [
        n for n in ps_nodes if n.main_color_reachable and n.phase != 2
        and n.write_masks.get(0, 15) & 7 and not n.rt_writes and not n.uav_writes
        and not _AUXILIARY_PASS_RE.search(n.section)
    ]
    if ps_nodes and not scene_nodes and not aux_match:
        aux_match = _AUXILIARY_PASS_RE.search(ps_nodes[0].section)
    is_auxiliary = bool(aux_match or (ps_nodes and not scene_nodes))
    depends_on_view = any(o.depends_on_view for o in outputs)
    depends_on_light = any(o.depends_on_light for o in outputs)
    depends_on_depth = any(o.depends_on_depth for o in outputs)

    is_panel_row = PANEL_RECT_ROW in analysis.ini_params_reads
    _ui_tokens = ('/menu', 'menu.', '/ui/', 'ui/', '_ui.', 'slider_ui', 'panel', 'draw_2d', 'hud')
    _non_ui_tokens = ('composite', 'peel', 'shadow', 'post')
    is_named_ui_panel = (
        bool(analysis.ini_params_reads)
        and any(tok in file_cf for tok in _ui_tokens)
        and not any(tok in file_cf for tok in _non_ui_tokens)
    )
    paired_with_ui_vs = any(
        (vs_path := (n.shader_files.get('vs') or ''))
        and any(tok in vs_path.replace('\\', '/').lower() for tok in ('draw_2d', 'menu', '/ui/', 'panel'))
        for n in pass_nodes
    )
    is_ui_panel = (
        (
            vertex is not None
            and vertex.position_source == 'full_screen'
            and (is_panel_row or is_named_ui_panel)
        )
        or (
            vertex is None
            and has_ps_stage
            and (paired_with_ui_vs or (is_named_ui_panel and not samples))
        )
    )
    point_capture = bool(
        analysis.transfer and analysis.transfer.role == 'cbuffer_points' and pass_nodes
        and all(n.draw_bindings.get('topology') == 'point_list' for n in pass_nodes)
    )
    is_fullscreen_post = (
        vertex is not None
        and vertex.position_source == 'full_screen'
        and not is_ui_panel and not point_capture
    )

    active_blends = [n.blend for n in (scene_nodes or ps_nodes) if n.blend is not None and n.blend.enabled]
    additive_blends = [b for b in active_blends if b.is_additive]
    non_add_blends = [b for b in active_blends if not b.is_standard_add_op]
    alpha_blends = [b for b in active_blends if b.is_straight_alpha or b.is_premultiplied_alpha]
    preferred_blend = (
        alpha_blends[0]
        if alpha_blends
        else (additive_blends[0] if additive_blends else (active_blends[0] if active_blends else None))
    )

    matched_ml_groups = (
        _matching_multi_layer_groups(file_cf, ps_nodes, multi_layer_groups)
        if multi_layer_groups and has_ps_stage and not analysis.uav_writes else []
    )
    is_multi_layer = bool(matched_ml_groups)

    has_uv_samples = any(s.coord_space == CoordSpace.UV for s in samples)
    screen_samples = [s for s in samples if s.coord_space == CoordSpace.SCREEN]
    has_mod_screen_sample = any(s.slot >= PRIVATE_SLOT_MIN or s.slot < 0 for s in screen_samples)
    has_output_screen_dep = any(o.depends_on_screen for o in outputs)
    depends_on_screen = (
        (
            bool(screen_samples)
            and (has_mod_screen_sample or is_multi_layer or not has_uv_samples)
        )
        or (
            has_output_screen_dep
            and (has_mod_screen_sample or is_multi_layer or not has_uv_samples)
        )
    )

    # Auxiliary targets can store material IDs, depth, or probe data in .w.
    # Neither that nor an INI blend state proves a surface opacity source.
    all_alpha_origins = primary_output.alpha_origins if primary_output else ()
    has_continuous_alpha = any(
        ao in (AlphaOrigin.TEXTURE_UV, AlphaOrigin.VERTEX_COLOR, AlphaOrigin.MIXED)
        for ao in all_alpha_origins
    )
    is_primary_color_ps = (
        primary_output is not None and not is_auxiliary and not is_multi_layer
        and not is_fullscreen_post and not is_ui_panel and not analysis.uav_writes
    )
    discard_present = is_primary_color_ps and _has_alpha_discard_source(discard)
    discard_mode_gate = discard.mode_gate_var if discard_present and discard is not None else None
    extracted_threshold, _clamp_thresh = _extract_thresholds(analysis, discard_present=discard_present)
    mode_split = is_primary_color_ps and _has_mode_split(analysis, discard_present=discard_present)
    mask_resource, mask_channel = _resolve_mask_resource(analysis)

    def _add_cap(
        kind: str,
        tier: str,
        eff_lowering: str | None,
        evidence: Sequence[str],
        *,
        params: dict[str, Any] | None = None,
        user_reason: str = '',
        what_is_lost: str = '',
        why_not_exact: str = '',
        applied_fallback: str = '',
        layer: str = 'shader',
    ) -> None:
        ev_tuple = tuple(evidence)
        cap = EffectCapability(
            kind=kind,
            tier=tier,
            eff_lowering=eff_lowering,
            evidence=ev_tuple,
            params=dict(params or {}),
            user_reason=user_reason,
            what_is_lost=what_is_lost,
        )
        capabilities.append(cap)
        if tier != EffectTier.EXACT.value:
            diagnostics.append(
                _make_diagnostic(
                    draw_name=filename,
                    layer=layer,
                    capability=kind,
                    tier=tier,
                    effect_summary=user_reason or kind,
                    why_not_exact=why_not_exact or user_reason or f'{kind} cannot be lowered losslessly',
                    what_is_lost=what_is_lost or 'dynamic shader behavior omitted or approximated',
                    applied_fallback=applied_fallback or (eff_lowering or 'none'),
                    evidence=ev_tuple,
                )
            )

    def _flag_extreme_threshold(thresh: float, ev_list: Sequence[str]) -> None:
        if thresh > _EXTREME_ALPHA_THRESHOLD:
            diagnostics.append(
                _make_diagnostic(
                    draw_name=filename,
                    layer='material',
                    capability='alpha_test',
                    tier=EffectTier.APPROXIMATE.value,
                    effect_summary=f'Extreme _AlphaClipThreshold={thresh:g} pending in-game verification',
                    why_not_exact=(
                        f'_AlphaClipThreshold={thresh:g} (> {_EXTREME_ALPHA_THRESHOLD:g}) is sensitive to '
                        f'BC7 alpha block compression and is pending in-game verification (待实机验证).'
                    ),
                    what_is_lost='Compressed BC7 edge texels near 1.0 may erode or flicker under extreme cutout thresholds.',
                    applied_fallback=f'alpha_test(_EnableAlphaTest=1,_AlphaClip=0,_AlphaClipThreshold={thresh:g}) [unverified]',
                    evidence=ev_list,
                )
            )

    # 1. Hard unsupported interception: UI panel / full-screen postprocess / screen-space / non-ADD blend / depth.
    if is_ui_panel:
        _add_cap(
            'ui_panel',
            EffectTier.UNSUPPORTED.value,
            None,
            ('position_source=full_screen', f'IniParams[{PANEL_RECT_ROW}]'),
            user_reason='游戏内 UI 菜单/面板 (draw_2d 约定)：不转换为角色网格或材质',
            why_not_exact='Full-screen SV_VertexID panel reading IniParams[87] window rect is a UI overlay, not character geometry.',
            what_is_lost='In-game mod menu / 2D UI panel is omitted from the EFF package.',
            applied_fallback='omit',
        )

    if point_capture:
        _add_cap(
            'auxiliary_pass', EffectTier.UNSUPPORTED.value, None,
            ('topology=point_list', 'payload=cbuffer[SV_VertexID]'),
            user_reason='常量缓冲区点阵采集：无法验证后续用途',
            why_not_exact='The point draw exports constant buffer rows but its consumers are not proven.',
            what_is_lost='The custom capture pass is not reproduced.',
            applied_fallback='manual_review', layer='pass',
        )

    if is_fullscreen_post:
        _add_cap(
            'screen_space_effect',
            EffectTier.UNSUPPORTED.value,
            None,
            ('position_source=full_screen', f'stage={stage_str}'),
            user_reason='全屏 SV_VertexID 后处理着色器：EFF 材质无法执行全屏合成 pass',
            why_not_exact='Synthesized full-screen quad / point grid postprocess requires a custom render pass unavailable in EFF.',
            what_is_lost='Entire full-screen postprocess visual effect is lost.',
            applied_fallback='omit',
        )

    if depends_on_screen and not is_ui_panel and not is_fullscreen_post:
        screen_ev = [
            f't{s.slot}:coord_space={s.coord_space.value}'
            for s in samples if s.coord_space == CoordSpace.SCREEN
        ]
        if any(o.depends_on_screen for o in outputs):
            screen_ev.append('output.depends_on_screen=True')
        _add_cap(
            'screen_space_effect',
            EffectTier.UNSUPPORTED.value,
            None,
            screen_ev,
            user_reason='屏幕空间采样（SV_Position / ScreenPos）：EFF 角色材质无法读取后台帧缓冲',
            why_not_exact='Pixel shader samples textures in screen space, which depends on the active render target/background.',
            what_is_lost='Screen-space refraction, blur, or composite effect is lost.',
            applied_fallback='omit',
        )

    if non_add_blends and has_ps_stage:
        blend_ev = [f'blend={b.raw}' for b in non_add_blends]
        _add_cap(
            'blend_state',
            EffectTier.UNSUPPORTED.value,
            None,
            blend_ev,
            params={'blend_ops': sorted({b.op for b in non_add_blends})},
            user_reason='不支持的混合运算（非 ADD，例如 MIN/MAX/REV_SUBTRACT）',
            why_not_exact=f'Blend op(s) {", ".join(sorted({b.op for b in non_add_blends}))} cannot be expressed with EFF alpha blending.',
            what_is_lost='Custom blend equation is lost.',
            applied_fallback='omit',
        )

    if depends_on_depth:
        _add_cap(
            'depth_or_camera_dependent',
            EffectTier.UNSUPPORTED.value,
            None,
            ('output.depends_on_depth=True',),
            user_reason='依赖深度缓冲/相机深度：EFF 材质无法读取场景深度',
            why_not_exact='Shader reads depth/camera-Z values unavailable to standard EFF character materials.',
            what_is_lost='Depth-dependent fading, intersections, or parallax occlusion are lost.',
            applied_fallback='omit',
        )

    # 2. Additive overlay redraw (unverified candidate unless explicitly opted in).
    if additive_blends:
        add_ev = [f'blend={b.raw}' for b in additive_blends]
        if allow_experimental_approximations and not depends_on_time:
            add_tier = EffectTier.APPROXIMATE.value
            add_lowering: str | None = 'static_emission'
            add_fallback = 'static_emission_candidate [experimental / 待实机验证]'
            add_reason = '加法叠画（实验性候选）：近似折算为静态 emission，待实机验证'
        else:
            add_tier = EffectTier.UNSUPPORTED.value
            add_lowering = None
            add_fallback = (
                'omit (待实机验证的候选方案: additive blend 1/1 or static emission)'
                if not depends_on_time
                else 'omit'
            )
            add_reason = (
                '动态加法叠画：含时间驱动，无法等价折算为静态材质'
                if depends_on_time
                else '加法叠画：默认不自动写入未验证的 1/1 或静态 emission 覆盖'
            )
        _add_cap(
            'additive_overlay',
            add_tier,
            add_lowering,
            add_ev,
            params={'blend': additive_blends[0].raw, 'time_driven': depends_on_time},
            user_reason=add_reason,
            why_not_exact='Additive redraw executes a second shader pass (ADD ... ONE) on already-drawn geometry; additive 1/1 or emission mapping is unverified.',
            what_is_lost=(
                'Animated additive glow / pattern motion and per-state gating are lost.'
                if depends_on_time
                else 'Multi-pass additive blending energy and dynamic pass gating are lost.'
            ),
            applied_fallback=add_fallback,
            layer='pass',
        )

    # 3. Mode split & transparency resolution (with mask histogram gate).
    layer_index = 0
    if matched_ml_groups:
        layer_index = max(0, matched_ml_groups[0].layer_count - 1)

    if is_multi_layer:
        ml = matched_ml_groups[0]
        ml_ev = [
            f'composite_pass={ml.composite_pass_id}',
            f'layer_count={ml.layer_count}',
            *(f'merge={a}+{b}' for a, b in ml.same_layer_alpha_merges),
        ]
        if ml.composite_blend is not None and ml.composite_blend.enabled and not ml.composite_blend.is_standard_add_op:
            ml_tier = EffectTier.UNSUPPORTED.value
            ml_lowering = None
            ml_lost = f'Composite pass uses unsupported blend op {ml.composite_blend.op}.'
            ml_fallback = 'omit'
        elif allow_approximate_layered_alpha:
            safe_t, rej_t, donor_t, viable_t, verify_t = _build_transparent_props(
                ml.composite_blend or preferred_blend,
                layer_index,
                official_caps=official_caps,
                target_mat_caps=target_mat_caps,
                allow_experimental_approximations=allow_experimental_approximations,
            )
            if viable_t and safe_t:
                ml_tier = EffectTier.APPROXIMATE.value
                ml_lowering = TransparencyMode.LAYERED_BLEND.value
                ml_lost = (
                    'Offscreen multi-layer composite order/depth peeling is approximated by sorted render_queue alpha blending.'
                    + _transparent_unverified_suffix(verify_t)
                )
                ml_fallback = f'layered_blend (donor={donor_t or "whitelist"}, queue={3000 + layer_index})'
                if rej_t:
                    ml_lost += f' Rejected edits: {"; ".join(rej_t)}.'
            else:
                ml_tier = EffectTier.UNSUPPORTED.value
                ml_lowering = None
                ml_lost = 'No valid transparent donor material available for multi-layer composite lowering.'
                ml_fallback = 'omit'
        else:
            ml_tier = EffectTier.UNSUPPORTED.value
            ml_lowering = None
            ml_lost = 'Approximate layered alpha blending is disabled by policy.'
            ml_fallback = 'omit'
        _add_cap(
            'multi_layer_composite',
            ml_tier,
            ml_lowering,
            ml_ev,
            params={
                'composite_pass_id': ml.composite_pass_id,
                'layer_count': ml.layer_count,
                'shared_resources': list(ml.shared_resources),
                'same_layer_alpha_merges': [list(pair) for pair in ml.same_layer_alpha_merges],
            },
            user_reason='多层透明合成（N-to-1 fan-in）：按 render_queue 近似排序或标记不支持',
            why_not_exact='EFF cannot execute custom N-to-1 offscreen composite shaders.',
            what_is_lost=ml_lost,
            applied_fallback=ml_fallback,
            layer='pass',
        )

    is_pure_unconditional_binary_discard = discard_present and not discard_mode_gate
    hist_blocks_alpha_test = (
        mask_histogram is not None
        and mask_histogram.intermediate_ratio >= _MASK_HARD_BLOCK_RATIO
        and not mask_histogram.is_edge_antialiased
        and not is_pure_unconditional_binary_discard
    )
    hist_allows_binary = mask_histogram is not None and (
        mask_histogram.is_binary or mask_histogram.is_edge_antialiased
    )

    if not is_primary_color_ps:
        pass
    elif mode_split:
        bin_thresh = extracted_threshold if extracted_threshold is not None else 0.5
        binary_variant: dict[str, Any] = {
            'mode': TransparencyMode.ALPHA_TEST.value,
            'threshold': bin_thresh,
            'gate_var': discard_mode_gate,
            'tier': EffectTier.EXACT.value,
        }
        target_blend_mode = TransparencyMode.ALPHA_BLEND.value
        safe_props, rej_reasons, donor_name, viable, needs_verify = _build_transparent_props(
            preferred_blend,
            layer_index,
            official_caps=official_caps,
            target_mat_caps=target_mat_caps,
            allow_experimental_approximations=allow_experimental_approximations,
        )
        if allow_approximate_layered_alpha and viable and safe_props:
            smooth_variant: dict[str, Any] = {
                'mode': target_blend_mode,
                'tier': EffectTier.APPROXIMATE.value,
                'gate_var': discard_mode_gate,
                'render_queue': int(safe_props.get('render_queue', str(3000 + layer_index))),
                'donor_material': donor_name,
            }
            _merge_props(material_props, safe_props)
            t_mode = target_blend_mode
            t_tier = EffectTier.APPROXIMATE.value
            t_lost = (
                f'Mode split preserves binary cutout (threshold={bin_thresh:g}) exactly; '
                f'smooth translucent variant is lowered to {target_blend_mode} (may show sorting artifacts).'
                + _transparent_unverified_suffix(needs_verify)
            )
            if rej_reasons:
                t_lost += f' Rejected edits: {"; ".join(rej_reasons)}.'
            t_fallback = f'split: alpha_test({bin_thresh:g}) + {target_blend_mode}'
            src_i = int(safe_props['float._SrcBlend']) if 'float._SrcBlend' in safe_props else None
            dst_i = int(safe_props['float._DstBlend']) if 'float._DstBlend' in safe_props else None
            asrc_i = int(safe_props['float._AlphaSrcBlend']) if 'float._AlphaSrcBlend' in safe_props else None
            adst_i = int(safe_props['float._AlphaDstBlend']) if 'float._AlphaDstBlend' in safe_props else None
            zwrite_i = int(safe_props['float._ZWrite']) if 'float._ZWrite' in safe_props else None
            rqueue_i = int(safe_props['render_queue']) if 'render_queue' in safe_props else None
        else:
            smooth_variant = {
                'mode': TransparencyMode.UNSUPPORTED.value,
                'tier': EffectTier.UNSUPPORTED.value,
                'gate_var': discard_mode_gate,
            }
            t_mode = TransparencyMode.UNSUPPORTED.value
            t_tier = EffectTier.UNSUPPORTED.value
            t_lost = (
                'Smooth translucent variant cannot be lowered without degrading gradients; '
                'never silently falls back to alpha_test(0.5).'
            )
            if rej_reasons:
                t_lost += f' Reason: {"; ".join(rej_reasons)}.'
            t_fallback = f'split: alpha_test({bin_thresh:g}) + unsupported'
            src_i = dst_i = asrc_i = adst_i = zwrite_i = rqueue_i = None

        transparency = TransparencyDecision(
            mode=t_mode,
            threshold=bin_thresh,
            src_blend=src_i,
            dst_blend=dst_i,
            alpha_src_blend=asrc_i,
            alpha_dst_blend=adst_i,
            zwrite=zwrite_i,
            render_queue=rqueue_i,
            donor_material=donor_name,
            mask_resource=mask_resource,
            mask_channel=mask_channel,
            intermediate_ratio=mask_histogram.intermediate_ratio if mask_histogram is not None else None,
            mode_variants=(binary_variant, smooth_variant),
        )
        split_ev = [
            f'binary_threshold={bin_thresh:g}',
            f'gate_var={discard_mode_gate or "none"}',
            f'smooth_mode={smooth_variant["mode"]}',
        ]
        if mask_histogram is not None:
            split_ev.append(f'mask_intermediate_ratio={mask_histogram.intermediate_ratio:.4f}')
        _add_cap(
            'alpha_test',
            EffectTier.EXACT.value,
            TransparencyMode.ALPHA_TEST.value,
            (f'threshold={bin_thresh:g}', f'gate_var={discard_mode_gate or "none"}'),
            params=binary_variant,
            user_reason=f'双模切换的二值裁剪分支（精确阈值 {bin_thresh:g}）',
        )
        _flag_extreme_threshold(bin_thresh, split_ev)
        _add_cap(
            'per_pixel_alpha',
            t_tier,
            None if t_mode == TransparencyMode.UNSUPPORTED.value else t_mode,
            split_ev,
            params=smooth_variant,
            user_reason='双模切换的平滑半透明分支（禁止静默退化为 alpha_test(0.5)）',
            why_not_exact='Shader supports both binary cutout and smooth translucent modes via threshold/gate switch.',
            what_is_lost=t_lost,
            applied_fallback=t_fallback,
        )

    elif hist_blocks_alpha_test:
        assert mask_histogram is not None
        target_blend_mode = TransparencyMode.ALPHA_BLEND.value
        safe_props, rej_reasons, donor_name, viable, needs_verify = _build_transparent_props(
            preferred_blend,
            layer_index,
            official_caps=official_caps,
            target_mat_caps=target_mat_caps,
            allow_experimental_approximations=allow_experimental_approximations,
        )
        ratio_pct = mask_histogram.intermediate_ratio * 100.0
        if allow_approximate_layered_alpha and viable and safe_props:
            _merge_props(material_props, safe_props)
            t_mode = target_blend_mode
            t_tier = EffectTier.APPROXIMATE.value
            t_lost = (
                f'Mask has {ratio_pct:.2f}% intermediate gradient pixels; alpha_test fallback is hard-blocked '
                f'and replaced with {target_blend_mode}.'
                + _transparent_unverified_suffix(needs_verify)
            )
            if rej_reasons:
                t_lost += f' Rejected edits: {"; ".join(rej_reasons)}.'
            t_fallback = f'{target_blend_mode} (donor={donor_name or "whitelist"})'
            src_i = int(safe_props['float._SrcBlend']) if 'float._SrcBlend' in safe_props else None
            dst_i = int(safe_props['float._DstBlend']) if 'float._DstBlend' in safe_props else None
            asrc_i = int(safe_props['float._AlphaSrcBlend']) if 'float._AlphaSrcBlend' in safe_props else None
            adst_i = int(safe_props['float._AlphaDstBlend']) if 'float._AlphaDstBlend' in safe_props else None
            zwrite_i = int(safe_props['float._ZWrite']) if 'float._ZWrite' in safe_props else None
            rqueue_i = int(safe_props['render_queue']) if 'render_queue' in safe_props else None
        else:
            t_mode = TransparencyMode.UNSUPPORTED.value
            t_tier = EffectTier.UNSUPPORTED.value
            t_lost = (
                f'Mask has {ratio_pct:.2f}% intermediate gradient pixels; alpha_test fallback is hard-blocked '
                f'and transparent blend lowering is unavailable or disabled.'
            )
            if rej_reasons:
                t_lost += f' Reason: {"; ".join(rej_reasons)}.'
            t_fallback = 'hard_block_no_alpha_test'
            src_i = dst_i = asrc_i = adst_i = zwrite_i = rqueue_i = None

        transparency = TransparencyDecision(
            mode=t_mode,
            threshold=None,
            src_blend=src_i,
            dst_blend=dst_i,
            alpha_src_blend=asrc_i,
            alpha_dst_blend=adst_i,
            zwrite=zwrite_i,
            render_queue=rqueue_i,
            donor_material=donor_name,
            mask_resource=mask_resource,
            mask_channel=mask_channel,
            intermediate_ratio=mask_histogram.intermediate_ratio,
        )
        _add_cap(
            'per_pixel_alpha',
            t_tier,
            None if t_mode == TransparencyMode.UNSUPPORTED.value else t_mode,
            (
                f'mask_intermediate_ratio={mask_histogram.intermediate_ratio:.4f}',
                f'is_binary={mask_histogram.is_binary}',
                'hard_block_alpha_test=True',
            ),
            params={
                'intermediate_ratio': mask_histogram.intermediate_ratio,
                'hard_blocked_alpha_test': True,
            },
            user_reason=f'遮罩含 {ratio_pct:.2f}% 半透明渐变像素，硬拦截退化为 alpha_test',
            why_not_exact='Continuous gradient alpha cannot be represented by binary alpha_test without clipping gradients.',
            what_is_lost=t_lost,
            applied_fallback=t_fallback,
        )

    elif discard_present or (hist_allows_binary and (has_continuous_alpha or extracted_threshold is not None)):
        bin_thresh = extracted_threshold if extracted_threshold is not None else 0.5
        ev_list: list[str] = []
        if discard_present:
            ev_list.append(f'discard.threshold={bin_thresh:g}')
            if discard and discard.comparator:
                ev_list.append(f'comparator={discard.comparator}')
        if mask_histogram is not None:
            ev_list.append(f'mask_intermediate_ratio={mask_histogram.intermediate_ratio:.4f}')
            ev_list.append(f'is_binary={mask_histogram.is_binary}')

        at_props, at_rej = _build_alpha_test_props(bin_thresh, target_mat_caps=target_mat_caps)
        _merge_props(material_props, at_props)
        transparency = TransparencyDecision(
            mode=TransparencyMode.ALPHA_TEST.value,
            threshold=bin_thresh,
            zwrite=1,
            render_queue=2450,
            mask_resource=mask_resource,
            mask_channel=mask_channel,
            intermediate_ratio=mask_histogram.intermediate_ratio if mask_histogram is not None else None,
        )
        if mask_histogram is not None and not mask_histogram.is_binary and not is_pure_unconditional_binary_discard:
            _add_cap(
                'alpha_test',
                EffectTier.APPROXIMATE.value,
                TransparencyMode.ALPHA_TEST.value,
                ev_list,
                params={'threshold': bin_thresh},
                user_reason=f'二值裁剪遮罩（含少量边缘过渡像素，阈值 {bin_thresh:g}）',
                why_not_exact=f'Mask contains {mask_histogram.intermediate_ratio:.2%} intermediate pixels.',
                what_is_lost='Minor soft anti-aliased edge pixels snap to binary cutout.',
                applied_fallback=f'alpha_test({bin_thresh:g})',
            )
        else:
            _add_cap(
                'alpha_test',
                EffectTier.EXACT.value,
                TransparencyMode.ALPHA_TEST.value,
                ev_list,
                params={'threshold': bin_thresh},
                user_reason=f'无损二值裁剪（精确阈值 {bin_thresh:g}）',
            )
        _flag_extreme_threshold(bin_thresh, ev_list)
        if at_rej:
            diagnostics.append(
                _make_diagnostic(
                    draw_name=filename,
                    layer='material',
                    capability='alpha_test',
                    tier=EffectTier.APPROXIMATE.value,
                    effect_summary='EFFMAT alpha_test property validation filtered unsupported keys',
                    why_not_exact='Target material does not declare one or more alpha_test properties.',
                    what_is_lost=f'Rejected edits: {"; ".join(at_rej)}.',
                    applied_fallback='keep_validated_edits',
                    evidence=ev_list,
                )
            )

    elif (
        has_continuous_alpha
        and not non_add_blends
        and not additive_blends
    ):
        target_blend_mode = TransparencyMode.ALPHA_BLEND.value
        safe_props, rej_reasons, donor_name, viable, needs_verify = _build_transparent_props(
            preferred_blend,
            layer_index,
            official_caps=official_caps,
            target_mat_caps=target_mat_caps,
            allow_experimental_approximations=allow_experimental_approximations,
        )
        ev_list = [f'alpha_origins={",".join(sorted(ao.value for ao in all_alpha_origins))}']
        if alpha_blends:
            ev_list.append(f'blend={alpha_blends[0].raw}')
        if mask_histogram is not None:
            ev_list.append(f'mask_intermediate_ratio={mask_histogram.intermediate_ratio:.4f}')

        if allow_approximate_layered_alpha and viable and safe_props:
            _merge_props(material_props, safe_props)
            t_mode = target_blend_mode
            t_tier = EffectTier.APPROXIMATE.value
            t_lost = (
                f'Continuous per-pixel alpha lowered to {target_blend_mode}; depth sorting across overlapping layers may differ.'
                + _transparent_unverified_suffix(needs_verify)
            )
            if rej_reasons:
                t_lost += f' Rejected edits: {"; ".join(rej_reasons)}.'
            t_fallback = f'{target_blend_mode} (donor={donor_name or "whitelist"})'
            src_i = int(safe_props['float._SrcBlend']) if 'float._SrcBlend' in safe_props else None
            dst_i = int(safe_props['float._DstBlend']) if 'float._DstBlend' in safe_props else None
            asrc_i = int(safe_props['float._AlphaSrcBlend']) if 'float._AlphaSrcBlend' in safe_props else None
            adst_i = int(safe_props['float._AlphaDstBlend']) if 'float._AlphaDstBlend' in safe_props else None
            zwrite_i = int(safe_props['float._ZWrite']) if 'float._ZWrite' in safe_props else None
            rqueue_i = int(safe_props['render_queue']) if 'render_queue' in safe_props else None
        else:
            t_mode = TransparencyMode.UNSUPPORTED.value
            t_tier = EffectTier.UNSUPPORTED.value
            t_lost = 'Continuous per-pixel alpha cannot be lowered without a valid transparent donor or enabled layered alpha policy.'
            if rej_reasons:
                t_lost += f' Reason: {"; ".join(rej_reasons)}.'
            t_fallback = 'omit'
            src_i = dst_i = asrc_i = adst_i = zwrite_i = rqueue_i = None

        transparency = TransparencyDecision(
            mode=t_mode,
            threshold=None,
            src_blend=src_i,
            dst_blend=dst_i,
            alpha_src_blend=asrc_i,
            alpha_dst_blend=adst_i,
            zwrite=zwrite_i,
            render_queue=rqueue_i,
            donor_material=donor_name,
            mask_resource=mask_resource,
            mask_channel=mask_channel,
            intermediate_ratio=mask_histogram.intermediate_ratio if mask_histogram is not None else None,
        )
        _add_cap(
            'per_pixel_alpha',
            t_tier,
            None if t_mode == TransparencyMode.UNSUPPORTED.value else t_mode,
            ev_list,
            params={'donor_material': donor_name},
            user_reason='连续逐像素透明（UV 遮罩/顶点色/混合 alpha）',
            why_not_exact='EFF transparent materials approximate arbitrary per-pixel alpha shading via standard Unity BlendMode.',
            what_is_lost=t_lost,
            applied_fallback=t_fallback,
        )

    # A clip-only shader changes coverage on a separate pass, not the base map.
    if has_ps_stage and not (analysis.uav_writes or is_multi_layer or is_ui_panel or is_fullscreen_post) and (
        is_auxiliary or (not outputs and discard and discard.present)
    ):
        role = aux_match.group().casefold().replace('_', '') if aux_match else ('depth' if not outputs else 'auxiliary')
        kind = 'auxiliary_pass'
        if role == 'outline':
            kind = 'outline_custom'
        elif role in ('depth', 'shadow', 'zprepass'):
            kind = 'shadow_depth_mask'
        _add_cap(
            kind,
            EffectTier.UNSUPPORTED.value,
            None,
            (f'pass={role}', f'render_targets={analysis.render_targets}'),
            user_reason='辅助绘制 pass：无法通过主材质贴图重现',
            why_not_exact='Auxiliary pass output or coverage does not describe the surface colour.',
            what_is_lost='Custom pass shading or coverage is not reproduced.',
            applied_fallback='omit',
            layer='pass',
        )

    # 4. Vertex displacement & compute UAV passes.
    if vertex is not None and vertex.position_source == 'model':
        v_ev = [
            'position_source=model',
            *(f'dep={d}' for d in vertex.displacement_deps),
        ]
        if vertex.depends_on_bones:
            v_ev.append('depends_on_bones=True')
        if vertex.depends_on_time:
            v_ev.append('depends_on_time=True')
        if vertex.is_static_displacement and not vertex.depends_on_bones and not vertex.depends_on_time:
            geometry_ops.append(
                GeometryOp(
                    op='static_displacement',
                    params={'deps': list(vertex.displacement_deps)},
                )
            )
            _add_cap(
                'vertex_displacement',
                EffectTier.UNSUPPORTED.value,
                None,
                v_ev,
                user_reason='静态顶点位移候选：未执行网格烘焙',
                why_not_exact='The converter does not execute the planned vertex shader displacement.',
                what_is_lost='Custom vertex shader position adjustments are not reproduced.',
                applied_fallback='planned:static_displacement [not executed]',
                layer='geometry',
            )
        elif (
            vertex.depends_on_time
            and not vertex.depends_on_bones
            and target_mat_caps is not None
            and target_mat_caps.supports_vertex_anim
        ):
            if allow_experimental_approximations:
                safe_va, _rej_va = validate_effmat_edits(
                    {'float._VertexAnimationEnable': '1'},
                    target_mat_caps,
                )
                _merge_props(material_props, safe_va)
                va_tier = EffectTier.APPROXIMATE.value
                va_lowering: str | None = 'official_vertex_anim'
                va_fallback = 'official_vertex_anim (_VertexAnimationEnable=1) [experimental / 待实机验证]'
            else:
                va_tier = EffectTier.UNSUPPORTED.value
                va_lowering = None
                va_fallback = 'omit (待实机验证的候选方案: float._VertexAnimationEnable=1)'
            _add_cap(
                'vertex_displacement',
                va_tier,
                va_lowering,
                v_ev,
                user_reason='时间驱动顶点位移：官方材质顶点动画映射为待实机验证的候选方案',
                why_not_exact='Custom VS wave displacement cannot run directly in EFF; _VertexAnimationEnable mapping is unverified.',
                what_is_lost='Exact displacement waveform and phase parameters are lost or approximated.',
                applied_fallback=va_fallback,
                layer='geometry',
            )
        else:
            _add_cap(
                'vertex_displacement',
                EffectTier.UNSUPPORTED.value,
                None,
                v_ev,
                user_reason='动态顶点变形（骨骼/时间驱动）：EFF 无法运行自定义 VS 变形',
                why_not_exact='Runtime bone/time-driven vertex displacement requires a custom vertex shader.',
                what_is_lost='Dynamic vertex animation/deformation is lost.',
                applied_fallback='omit',
                layer='geometry',
            )
    elif analysis.stage == ShaderStage.CS or 'cs' in analysis.stages or analysis.uav_writes:
        cs_ev = [f'stage={stage_str}', *(f'uav={u}' for u in analysis.uav_registers)]
        uav_tex_writes = bool(getattr(analysis, 'uav_texture_writes', False))
        uav_buf_writes = bool(getattr(analysis, 'uav_buffer_writes', False))
        if (
            (analysis.stage == ShaderStage.CS or 'cs' in analysis.stages)
            and uav_tex_writes
            and not uav_buf_writes
            and not depends_on_time
        ):
            cs_ev.extend(('uav_texture_writes=True', 'uav_buffer_writes=False'))
            tex_inputs = tuple(s.resource_name or f't{s.slot}' for s in samples)
            bake_recipes.append(
                BakeRecipe(
                    target_slot='_BaseMap',
                    op='bake_uv_cs',
                    inputs=tex_inputs,
                    params={'uav_registers': list(analysis.uav_registers)},
                )
            )
            # Planned only: no pipeline stage dispatches a planner bake_uv_cs
            # recipe, so this is reported as unsupported, not as a done bake.
            _add_cap(
                'static_color_tex_op',
                EffectTier.UNSUPPORTED.value,
                None,
                cs_ev,
                params={
                    'uav_registers': list(analysis.uav_registers),
                    'planned_bake_op': 'bake_uv_cs',
                },
                user_reason='2D 贴图处理计算着色器（仅写 RWTexture，无时间依赖）：仅规划离线执行配方（未执行）',
                why_not_exact=(
                    '2D texture-processing compute shader would be evaluated offline into a static '
                    'texture; the converter plans the bake_uv_cs recipe but does not execute it.'
                ),
                what_is_lost='The compute shader colour result is not reproduced; textures stay unmodified.',
                applied_fallback='planned:bake_uv_cs(_BaseMap) [not executed]',
                layer='pass',
            )
        else:
            if uav_tex_writes:
                cs_ev.append('uav_texture_writes=True')
            if uav_buf_writes:
                cs_ev.append('uav_buffer_writes=True')
            # A pixel UAV or a raw copy with an unproven destination is not
            # evidence of vertex displacement. Keep its unsupported pass visible.
            if has_ps_stage or analysis.transfer:
                _add_cap(
                    'auxiliary_pass', EffectTier.UNSUPPORTED.value, None, cs_ev,
                    user_reason='辅助缓冲区写入：未能证明此 pass 只用于数据传递',
                    why_not_exact='The shader writes a buffer outside a verified transfer chain.',
                    what_is_lost='The custom buffer pass is not reproduced.',
                    applied_fallback='manual_review', layer='pass',
                )
            else:
                _add_cap(
                    'vertex_displacement',
                    EffectTier.UNSUPPORTED.value,
                    None,
                    cs_ev,
                    params={'uav_registers': list(analysis.uav_registers)},
                    user_reason='计算着色器 / UAV 写入：EFF 材质管线不支持运行时 compute pass',
                    why_not_exact='Compute shader UAV buffer writes or time-driven compute passes cannot be executed by EFF prefab materials.',
                    what_is_lost='Compute-driven deformation or procedural buffer generation is lost.',
                    applied_fallback='omit',
                    layer='pass',
                )

    # A timing row can also contain viewport dimensions used by pick/handle
    # passes. Their timing is not evidence of animated material colour.
    if is_primary_color_ps and depends_on_time:
        t_ev = [
            *(f'time_name={n}' for n in analysis.time_names),
            *(f'text_time_row={r}' for r in analysis.text_time_indices),
            *(f'ini_time_row={r}' for r in ini_time_rows),
        ]
        breath_caps = _pick_caps_for_feature(
            official_caps,
            target_mat_caps,
            lambda c: c.supports_emission_breath,
        )
        if breath_caps is not None and allow_experimental_approximations:
            safe_b, _rej_b = validate_effmat_edits(
                {'float._EmissionAlphaBrightBreath': '1'},
                breath_caps,
            )
            _merge_props(material_props, safe_b)
            _add_cap(
                'dynamic_time_color',
                EffectTier.APPROXIMATE.value,
                'float._EmissionAlphaBrightBreath',
                t_ev,
                user_reason='时间驱动颜色/自发光（实验性候选）：近似映射至呼吸自发光参数，待实机验证',
                why_not_exact='Arbitrary per-frame time expressions cannot execute inside EFF materials; breath mapping is unverified.',
                what_is_lost='Exact time curve, speed, hue cycling, and spatial wave animation are lost.',
                applied_fallback='emission_breath_approx [experimental / 待实机验证]',
            )
        else:
            candidate_note = (
                'omit (待实机验证的候选方案: float._EmissionAlphaBrightBreath=1)'
                if breath_caps is not None
                else 'omit'
            )
            _add_cap(
                'dynamic_time_color',
                EffectTier.UNSUPPORTED.value,
                None,
                t_ev,
                user_reason='时间驱动颜色/动画：EFF 无法逐帧执行着色器，默认不启用未验证的近似覆盖',
                why_not_exact='Shader reads clock/time rows; speculative time-slicing or breath overrides are unverified.',
                what_is_lost='Per-frame animated color/emission/pattern motion is lost.',
                applied_fallback=candidate_note,
            )

    # 6. View-angle effects (pure view angle only; speculative override opt-in only).
    if depends_on_view and not depends_on_depth and not is_ui_panel:
        view_props, view_rej, view_feature = _propose_view_angle_candidate(official_caps, target_mat_caps)
        if view_props and allow_experimental_approximations:
            _merge_props(material_props, view_props)
            v_lost = (
                f'Custom view-angle math is approximated via official material feature {view_feature} '
                f'(待实机验证).'
            )
            if view_rej:
                v_lost += f' Rejected edits: {"; ".join(view_rej)}.'
            _add_cap(
                'view_angle_effect',
                EffectTier.APPROXIMATE.value,
                view_feature,
                ('output.depends_on_view=True', f'official_feature={view_feature}'),
                params={'material_props': dict(view_props)},
                user_reason=f'视角相关效果（实验性候选）：近似映射至官方材质 {view_feature}，待实机验证',
                why_not_exact='Custom Fresnel/view-angle expression cannot run directly in EFF; official override is unverified.',
                what_is_lost=v_lost,
                applied_fallback=f'{view_feature} [experimental / 待实机验证]',
            )
        elif view_props:
            candidate_keys = ', '.join(f'{k}={v}' for k, v in view_props.items())
            _add_cap(
                'view_angle_effect',
                EffectTier.UNSUPPORTED.value,
                None,
                ('output.depends_on_view=True', f'candidate_feature={view_feature}'),
                user_reason=f'视角相关效果：检测到候选特性 {view_feature}，但默认不自动写入未验证的材质覆盖',
                why_not_exact='Custom Fresnel/view-angle override mapping is unverified and disabled by default.',
                what_is_lost='View-angle rim, sheen, iridescence, or reflection response is lost.',
                applied_fallback=f'omit (待实机验证的候选方案: {view_feature} [{candidate_keys}])',
            )
        else:
            _add_cap(
                'view_angle_effect',
                EffectTier.UNSUPPORTED.value,
                None,
                ('output.depends_on_view=True',),
                user_reason='视角相关效果：官方材质缺少匹配的 Fresnel/Matcap/丝袜着色能力',
                why_not_exact='No official .mat capability matched view-angle effect.',
                what_is_lost='View-angle rim, sheen, iridescence, or reflection response is lost.',
                applied_fallback='omit',
            )

    # 7. Light-angle / toon shading effects (speculative ramp bake opt-in only).
    if depends_on_light and not is_ui_panel:
        ramp_caps = _pick_caps_for_feature(
            official_caps,
            target_mat_caps,
            lambda c: '_DiffRampMap' in c.textures or '_SpecRampMap' in c.textures,
        )
        if ramp_caps is not None and allow_experimental_approximations:
            ramp_slot = '_SpecRampMap' if '_SpecRampMap' in ramp_caps.textures else '_DiffRampMap'
            bake_recipes.append(
                BakeRecipe(
                    target_slot=ramp_slot,
                    op='bake_ramp_1d',
                    inputs=(),
                    params={'width': 256, 'source_shader': filename},
                )
            )
            _add_cap(
                'light_angle_toon',
                EffectTier.UNSUPPORTED.value,
                None,
                ('output.depends_on_light=True', f'ramp_slot={ramp_slot}'),
                params={'ramp_slot': ramp_slot},
                user_reason=f'光照角度/卡通着色（实验性候选）：规划 1D ramp 烘焙配方（{ramp_slot}），未执行，待实机验证',
                why_not_exact=(
                    'Full custom BRDF / lighting equation cannot replace the game shader; the ramp '
                    'bake is only planned (not executed) and the override is unverified.'
                ),
                what_is_lost='Custom lighting, shadow lobes and anisotropic terms are not reproduced.',
                applied_fallback=f'planned:bake_ramp_1d({ramp_slot}) [not executed / experimental / 待实机验证]',
            )
        elif ramp_caps is not None:
            ramp_slot = '_SpecRampMap' if '_SpecRampMap' in ramp_caps.textures else '_DiffRampMap'
            _add_cap(
                'light_angle_toon',
                EffectTier.UNSUPPORTED.value,
                None,
                ('output.depends_on_light=True', f'candidate_ramp_slot={ramp_slot}'),
                user_reason='光照角度/自定义 BRDF：默认不自动覆盖官方 ramp 贴图槽',
                why_not_exact='Custom lighting ramp replacement is unverified and disabled by default.',
                what_is_lost='Custom toon / BRDF lighting response is lost.',
                applied_fallback=f'omit (待实机验证的候选方案: bake_ramp_1d({ramp_slot}))',
            )
        else:
            _add_cap(
                'light_angle_toon',
                EffectTier.UNSUPPORTED.value,
                None,
                ('output.depends_on_light=True',),
                user_reason='光照角度/自定义 BRDF：官方材质无可用 ramp 贴图槽',
                why_not_exact='Custom lighting model cannot be lowered without a compatible ramp slot.',
                what_is_lost='Custom toon / BRDF lighting response is lost.',
                applied_fallback='omit',
            )

    # 8. Only UV reads flowing to target 0 RGB describe a base-colour recipe.
    # Mixed-stage analyses share a sample inventory, so cannot prove PS origin.
    if (
        is_primary_color_ps and analysis.stage == ShaderStage.PS and primary_output is not None
        and not (depends_on_screen or has_output_screen_dep or depends_on_depth or depends_on_time
                 or depends_on_view or depends_on_light or additive_blends or non_add_blends)
    ):
        rgb_slots = {
            int(src[1:].partition('.')[0]) for src in primary_output.rgb_sources
            if _TEX_SOURCE_RE.fullmatch(src)
        }
        uv_samples = [s for s in samples if s.slot in rgb_slots and s.coord_space == CoordSpace.UV]
        has_only_simple_cutout = (
            discard_present
            and not mode_split
            and not analysis.private_slots
            and len(uv_samples) <= 1
        )
        if uv_samples and not has_only_simple_cutout and rgb_slots == {s.slot for s in uv_samples}:
            sample_inputs = tuple(
                s.resource_name or f't{s.slot}' for s in uv_samples
            )
            bake_recipes.append(
                BakeRecipe(
                    target_slot='_BaseMap',
                    op='static_eval',
                    inputs=sample_inputs,
                    params={'slots': [s.slot for s in uv_samples]},
                )
            )
            # The recipe is only *planned*: nothing in the converter evaluates a
            # ``static_eval`` recipe, so the capability is reported as
            # unsupported rather than as a bake that never ran.
            _add_cap(
                'static_color_tex_op',
                EffectTier.UNSUPPORTED.value,
                None,
                tuple(f't{s.slot}:{s.coord_space.value}' for s in uv_samples),
                params={'slots': [s.slot for s in uv_samples], 'planned_bake_op': 'static_eval'},
                user_reason='静态颜色/贴图运算：仅规划离线烘焙配方（未执行，转换器不烘焙）',
                why_not_exact=(
                    'Custom shader arithmetic would need an offline bake into _BaseMap; '
                    'the converter plans the static_eval recipe but does not execute it.'
                ),
                what_is_lost=(
                    'The custom colour arithmetic is not reproduced; the slot keeps the '
                    'unmodified texture.'
                ),
                applied_fallback='planned:static_eval(_BaseMap) [not executed]',
            )

    # 9. Empty fallback: unknown shaders must still emit an explicit capability + diagnostic.
    if not capabilities:
        _add_cap(
            'static_color_tex_op' if is_primary_color_ps else 'auxiliary_pass',
            EffectTier.UNSUPPORTED.value,
            None,
            (f'stage={stage_str}', f'confidence={analysis.confidence}'),
            user_reason='未能识别可安全降级的着色器语义，需人工核对',
            why_not_exact='Shader did not expose recognizable static texture, cutout, or transform patterns.',
            what_is_lost='Custom shader behavior is not automatically converted.',
            applied_fallback='manual_review',
        )

    overall_tier = _worst_tier([c.tier for c in capabilities])

    return ShaderEffectPlan(
        filename=filename,
        stage=stage_str,
        analysis=analysis,
        referenced=referenced,
        ini_sections=ini_sections,
        capabilities=tuple(capabilities),
        overall_tier=overall_tier,
        transparency=transparency,
        material_props=material_props,
        bake_recipes=tuple(bake_recipes),
        geometry_ops=tuple(geometry_ops),
        diagnostics=tuple(diagnostics),
    )


def plan_regex_effect(
    entry: ShaderRegexEntry,
    *,
    official_caps: Mapping[str, OfficialMaterialCaps] | None = None,
    base_dxbc_asm: str | None = None,
    allow_experimental_approximations: bool = False,
) -> dict[str, Any]:
    """Plan one ``[ShaderRegex*]`` patch via net-diff IR analysis and policy."""
    ra = analyze_shader_regex(
        entry.section,
        entry.pattern_lines,
        entry.replace_lines,
        entry.decl_lines,
        base_dxbc_asm=base_dxbc_asm,
    )
    if ra.hook_stage == 'match_only':
        return {
            'ini_file': entry.ini_file,
            'section': entry.section,
            'target_hashes': list(entry.target_hashes),
            'hook_stage': ra.hook_stage,
            'capability': 'shader_regex_patch',
            'tier': EffectTier.EXACT.value,
            'eff_lowering': None,
            'material_props': {},
            'bake_recipes': [],
            'analysis': to_json_dict(ra),
            'diagnostics': [],
            'diagnostic_objects': (),
        }

    has_screen = any(c in (CoordSpace.SCREEN, CoordSpace.MIXED) for c in ra.coord_spaces)
    net_text = '\n'.join((*entry.replace_lines, *entry.decl_lines))
    explicit_light_or_blend = (
        ra.hook_stage == 'post_lighting'
        or ra.depends_on_light
        or ra.depends_on_depth
        or ra.depends_on_time
        or bool(_REGEX_HARD_LIGHT_OR_BLEND_RE.search(net_text))
    )

    material_props: dict[str, str] = {}
    bake_recipes: list[dict[str, Any]] = []
    diagnostics: list[dict[str, Any]] = []
    eff_lowering: str | None = None
    applied_fallback = 'omit'
    what_is_lost = ''
    why_not_exact = ''

    if has_screen or ra.depends_on_depth or ra.hook_stage == 'vertex':
        tier = EffectTier.UNSUPPORTED.value
        why_not_exact = 'ShaderRegex patch depends on screen-space sampling, depth, or vertex rewriting.'
        what_is_lost = 'Injected screen/depth/vertex shader patch cannot be reproduced by EFF material edits.'
    elif ra.is_static_bakeable:
        # Planned only: no pipeline stage evaluates a static_regex_patch
        # recipe, so the patch is reported as unsupported, not as a done bake.
        tier = EffectTier.UNSUPPORTED.value
        eff_lowering = None
        applied_fallback = 'planned:static_regex_patch(_BaseMap) [not executed]'
        bake_recipes.append({
            'target_slot': '_BaseMap',
            'op': 'static_regex_patch',
            'inputs': [f't{s}' for s in ra.added_slots],
            'params': {'section': entry.section, 'hook_stage': ra.hook_stage},
        })
        why_not_exact = (
            'Static ShaderRegex texture/color adjustment would need an offline bake into _BaseMap; '
            'the converter plans the static_regex_patch recipe but does not execute it.'
        )
        what_is_lost = (
            'The regex patch is not reproduced; the slot keeps the unmodified texture.'
        )
    elif ra.depends_on_view and not explicit_light_or_blend:
        view_props, view_rej, view_feature = _propose_view_angle_candidate(official_caps, None)
        if allow_experimental_approximations and (view_props or official_caps is None):
            tier = EffectTier.APPROXIMATE.value
            if view_props:
                material_props = view_props
                eff_lowering = view_feature
            else:
                eff_lowering = 'view_angle_approx'
            applied_fallback = f'{eff_lowering} [experimental / 待实机验证]'
            why_not_exact = 'View-angle ShaderRegex patch cannot inject DXBC instructions into EFF; official override is unverified.'
            what_is_lost = (
                f'Custom view-angle patch is approximated via {eff_lowering} (待实机验证).'
                + (f' Rejected edits: {"; ".join(view_rej)}.' if view_rej else '')
            )
        else:
            tier = EffectTier.UNSUPPORTED.value
            candidate = view_feature or 'view_angle_approx'
            applied_fallback = f'omit (待实机验证的候选方案: {candidate})'
            why_not_exact = 'View-angle ShaderRegex override mapping is unverified and disabled by default.'
            what_is_lost = 'View-angle shader patch effect is lost.'
    elif ra.modifies_lighting_or_blend or explicit_light_or_blend:
        tier = EffectTier.UNSUPPORTED.value
        why_not_exact = 'ShaderRegex modifies lighting model, post-lighting output, time animation, or blending.'
        what_is_lost = 'Injected lighting/blend/tonemap shader patch is omitted.'
    else:
        tier = EffectTier.UNSUPPORTED.value
        why_not_exact = 'ShaderRegex patch could not be proven static or mapped to an official material feature.'
        what_is_lost = 'Injected shader patch is omitted.'

    diag = _make_diagnostic(
        draw_name=f'{entry.ini_file}:{entry.section}',
        layer='regex',
        capability='shader_regex_patch',
        tier=tier,
        effect_summary=f'ShaderRegex patch {entry.section} (hook={ra.hook_stage})',
        why_not_exact=why_not_exact,
        what_is_lost=what_is_lost,
        applied_fallback=applied_fallback,
        evidence=ra.evidence,
    )
    diagnostics.append(asdict(diag))

    return {
        'ini_file': entry.ini_file,
        'section': entry.section,
        'target_hashes': list(entry.target_hashes),
        'hook_stage': ra.hook_stage,
        'capability': 'shader_regex_patch',
        'tier': tier,
        'eff_lowering': eff_lowering,
        'material_props': material_props,
        'bake_recipes': bake_recipes,
        'analysis': to_json_dict(ra),
        'diagnostics': diagnostics,
        'diagnostic_objects': (diag,),
    }


def _canonical_shader_stem(path: Path) -> str:
    """Normalize shader stem by stripping stage/hash suffixes (e.g. ``.vs_5_0.8000``)."""
    stem = path.stem
    if path.suffix.lower() in ('.bin', '.asm'):
        stem = _SHADER_BIN_SUFFIX_RE.sub('', stem)
    return stem.casefold()


def _discover_shader_files(root: Path, pass_graph: PassGraph) -> list[Path]:
    """Discover shaders with priority ``.hlsl`` > ``.bin`` > ``.asm`` per canonical stem."""
    root_resolved = root.resolve()
    candidates: dict[Path, Path] = {}

    for path in sorted(root_resolved.rglob('*')):
        if not path.is_file() or _is_disabled_rel(root_resolved, path):
            continue
        if path.suffix.lower() in _SHADER_SUFFIX_PRIORITY:
            resolved = path.resolve()
            candidates[resolved] = resolved

    for rel_shader in sorted(pass_graph.shader_users):
        candidate = (root_resolved / rel_shader).resolve()
        if not candidate.is_file() or root_resolved not in candidate.parents:
            continue
        if candidate.suffix.lower() in _SHADER_SUFFIX_PRIORITY:
            candidates.setdefault(candidate, candidate)

    # Group by (directory, canonical stem) and keep only the highest-priority suffix tier.
    # Multiple .bin files sharing a stem (e.g. composite.vs_5_0 + composite.ps_5_0) are kept.
    by_bucket: dict[tuple[Path, str], list[Path]] = {}
    for resolved in candidates.values():
        key = (resolved.parent, _canonical_shader_stem(resolved))
        by_bucket.setdefault(key, []).append(resolved)

    selected: list[Path] = []
    for files in by_bucket.values():
        best_prio = min(_SHADER_SUFFIX_PRIORITY[f.suffix.lower()] for f in files)
        selected.extend(
            f for f in files
            if _SHADER_SUFFIX_PRIORITY[f.suffix.lower()] == best_prio
        )

    return sorted(
        selected,
        key=lambda p: p.relative_to(root_resolved).as_posix().lower(),
    )


def _lookup_mask_histogram(
    rel: str,
    mask_histograms: Mapping[str, MaskHistogramResult] | None,
) -> MaskHistogramResult | None:
    if not mask_histograms:
        return None
    if rel in mask_histograms:
        return mask_histograms[rel]
    name = Path(rel).name
    if name in mask_histograms:
        return mask_histograms[name]
    rel_cf = rel.casefold()
    for key, val in mask_histograms.items():
        if key.casefold() == rel_cf:
            return val
    return None


def _rig_helper_evidence(graph: PassGraph, analyses: Mapping[str, ShaderAnalysis]) -> dict[str, tuple[str, ...]]:
    """Prove a point capture -> palette transfer -> VS pair, not merely a UAV write.

    A mod may declare unused copies for other index buffers. They must follow
    the same protocol, and NO use of a candidate may feed a different effect.
    """
    facts = {}
    for key, analysis in analyses.items():
        if analysis.transfer:
            facts[key.casefold()] = analysis.transfer
    if not facts:
        return {}
    # On case-sensitive filesystems two different shaders can have the same
    # INI spelling. Never settle their diagnostics using the other file's IR.
    for key, count in Counter(key.casefold() for key in analyses).items():
        if count > 1:
            facts.pop(key, None)
    consumers: dict[str, list[tuple[str, str]]] = {}
    for edge in graph.edges:
        consumers.setdefault(edge.producer_id, []).append((edge.consumer_id, edge.consumer_slot))
    captures: dict[str, list[PassNode]] = {}
    transfer_groups: dict[tuple[str, int, int, str], list[PassNode]] = {}
    for node in graph.nodes:
        files, bindings = node.shader_files, node.draw_bindings
        if not bindings or node.guards or node.rt_writes or node.depth_write or len(node.uav_writes) != 1:
            continue
        if files.keys() == {'vs', 'ps'}:
            vs = facts.get(files['vs'].casefold())
            ps = facts.get(files['ps'].casefold())
            if not (vs and vs.role == 'cbuffer_points' and ps and ps.role == 'cbuffer_capture'
                    and vs.varyings == ps.varyings and bindings.get('topology') == 'point_list'
                    and bindings.get('depth_enable') in ('false', 'off')
                    and node.blend and (node.blend.is_straight_alpha or node.blend.is_premultiplied_alpha)):
                continue
            slot = ps.output
            output = bindings.get('ps-' + slot) or bindings.get(slot)
        elif files.keys() == {'cs'}:
            cs = facts.get(files['cs'].casefold())
            if not cs or cs.role not in ('palette_copy', 'palette_redirect'):
                continue
            if cs.source and not re.fullmatch(r'vs-t\d+', bindings.get('cs-' + cs.source, '')):
                continue
            slot = cs.output
            output = bindings.get('cs-' + slot) or bindings.get(slot)
        else:
            continue
        if not output or not node.uav_writes.get(int(slot[1:])):
            continue
        published = [dst.casefold() for dst, src in node.copies if src.casefold() == output]
        if len(published) != 1:
            continue
        if 'ps' in files:
            captures.setdefault(published[0], []).append(node)
        else:
            source = bindings.get('cs-' + cs.capture)
            if source:
                transfer_groups.setdefault((source, cs.row, cs.stride, cs.offset), []).append(node)

    evidence: dict[str, tuple[str, ...]] = {}
    for (source, row, stride, offset), nodes in transfer_groups.items():
        points = captures.get(source)
        if not points:
            continue
        slots = {'vs-c' + facts[n.shader_files['vs'].casefold()].source for n in points}
        reads: dict[str, str] = {}
        writes: dict[str, set[str]] = {}
        accepted = []
        for node in nodes:
            fact = facts[node.shader_files['cs'].casefold()]
            users = consumers.get(node.id, ())
            expected = {node.draw_bindings['cs-' + fact.source]} if fact.source else slots
            if any(binding not in expected for _, binding in users):
                continue
            reads[node.id] = 'cs-' + fact.capture
            writes.setdefault(fact.role, set()).update(uid for uid, _ in users)
            accepted.append(node)
        # The same draw must actually consume the copied palette AND its
        # redirected constant buffer. Other consumers invalidate the capture.
        if not writes.get('palette_copy', set()).intersection(writes.get('palette_redirect', ())):
            continue
        if any(slot != reads.get(uid) for n in points for uid, slot in consumers.get(n.id, ())):
            continue
        for node in (*points, *accepted):
            evidence[node.id] = (
                f'capture={source}', 'topology=point_list', 'SV_Target=0 (alpha blend)',
                f'palette_offsets=row[{row}].xy', f'previous_stride={stride}', f'offset={offset}',
                'consumers=vs-t + vs-cb',
            )
    return evidence


def analyze_mod_effects(
    root: Path,
    *,
    shader_cache: ShaderAnalysisCache | None = None,
    official_package: Path | None = None,
    mask_histograms: Mapping[str, MaskHistogramResult] | None = None,
    allow_approximate_layered_alpha: bool = True,
    allow_experimental_approximations: bool = False,
) -> ModEffectPlan:
    """Analyze every shader, multi-layer group, and ``[ShaderRegex*]`` in a mod."""
    root_path = Path(root)
    if not root_path.exists():
        empty_graph = build_pass_graph(root_path)
        return ModEffectPlan(
            root=str(root_path),
            pass_graph=empty_graph,
            shaders=(),
            regex_plans=(),
            multi_layer_plans=(),
            diagnostics=(),
            summary={
                'root': str(root_path),
                'shader_count': 0,
                'referenced_count': 0,
                'capability_counts': {k: 0 for k in CAPABILITY_KINDS},
                'tier_counts': {t.value: 0 for t in EffectTier},
                'multi_layer_count': 0,
                'regex_count': 0,
                'diagnostic_count': 0,
                'rig_helpers': [],
            },
        )

    root_resolved = root_path.resolve()
    pass_graph = build_pass_graph(root_resolved)
    official_caps = load_official_material_caps(official_package) if official_package is not None else None

    node_by_id: dict[str, PassNode] = {n.id: n for n in pass_graph.nodes}
    shader_users_cf: dict[str, tuple[str, ...]] = {
        k.casefold(): v for k, v in pass_graph.shader_users.items()
    }

    shader_plans: list[ShaderEffectPlan] = []
    all_diagnostics: list[EffectDiagnostic] = []

    analyses: dict[str, ShaderAnalysis] = {}
    for shader_path in _discover_shader_files(root_resolved, pass_graph):
        rel = shader_path.relative_to(root_resolved).as_posix()
        try:
            analysis = analyze_shader_file(shader_path, filename=rel, cache=shader_cache)
        except Exception as exc:
            diag = _make_diagnostic(
                draw_name=rel,
                layer='shader',
                capability='static_color_tex_op',
                tier=EffectTier.UNSUPPORTED.value,
                effect_summary=f'Failed to parse shader {rel}',
                why_not_exact=f'Shader frontend/dataflow error: {exc}',
                what_is_lost='Shader could not be analyzed automatically.',
                applied_fallback='manual_review',
            )
            all_diagnostics.append(diag)
            continue

        analyses[rel] = analysis

    helper_evidence = _rig_helper_evidence(pass_graph, analyses)
    rig_helpers = []
    for rel, analysis in analyses.items():
        user_ids = shader_users_cf.get(rel.casefold(), ())
        user_nodes = [node_by_id[uid] for uid in user_ids if uid in node_by_id]
        if analysis.transfer and user_ids and all(uid in helper_evidence for uid in user_ids):
            role = analysis.transfer.role
            evidence = (f'role={role}', *helper_evidence[user_ids[0]])
            # This describes transport, not a fidelity claim about the skeleton.
            cap = EffectCapability('crossib_rig', EffectTier.EXACT.value, None, evidence, {'role': role})
            shader_plans.append(ShaderEffectPlan(
                filename=rel, stage=analysis.stage.value, analysis=analysis, referenced=True,
                ini_sections=user_ids, capabilities=(cap,), overall_tier=cap.tier,
                transparency=None, material_props={}, bake_recipes=(), geometry_ops=(), diagnostics=(),
            ))
            rig_helpers.append({'shader': rel, 'role': role, 'evidence': list(evidence)})
            continue
        hist = _lookup_mask_histogram(rel, mask_histograms)

        plan = plan_shader_effects(
            analysis,
            pass_nodes=user_nodes,
            multi_layer_groups=pass_graph.multi_layer_groups,
            file_time_rows=pass_graph.file_time_rows,
            mask_histogram=hist,
            official_caps=official_caps,
            allow_approximate_layered_alpha=allow_approximate_layered_alpha,
            allow_experimental_approximations=allow_experimental_approximations,
        )
        shader_plans.append(plan)
        all_diagnostics.extend(plan.diagnostics)

    # Plan [ShaderRegex*] patches.
    regex_plans: list[dict[str, Any]] = []
    for entry in pass_graph.shader_regexes:
        rplan = plan_regex_effect(
            entry,
            official_caps=official_caps,
            allow_experimental_approximations=allow_experimental_approximations,
        )
        diag_objs = rplan.pop('diagnostic_objects', ())
        all_diagnostics.extend(diag_objs)
        regex_plans.append(rplan)

    # Plan multi-layer composite groups.
    multi_layer_plans: list[dict[str, Any]] = []
    for idx, group in enumerate(pass_graph.multi_layer_groups):
        needs_verification = False
        if (
            group.composite_blend is not None
            and group.composite_blend.enabled
            and not group.composite_blend.is_standard_add_op
        ):
            tier = EffectTier.UNSUPPORTED.value
            eff_lowering: str | None = None
            safe_props: dict[str, str] = {}
            donor_name = ''
        elif allow_approximate_layered_alpha:
            safe_props, _rej, donor_name, viable, needs_verification = _build_transparent_props(
                group.composite_blend,
                idx,
                official_caps=official_caps,
                allow_experimental_approximations=allow_experimental_approximations,
            )
            if viable and safe_props:
                tier = EffectTier.APPROXIMATE.value
                eff_lowering = TransparencyMode.LAYERED_BLEND.value
            else:
                tier = EffectTier.UNSUPPORTED.value
                eff_lowering = None
        else:
            tier = EffectTier.UNSUPPORTED.value
            eff_lowering = None
            safe_props = {}
            donor_name = ''

        multi_layer_plans.append({
            'composite_pass_id': group.composite_pass_id,
            'composite_shader': group.composite_shader,
            'layer_pass_ids': list(group.layer_pass_ids),
            'layer_count': group.layer_count,
            'shared_resources': list(group.shared_resources),
            'depth_resources': list(group.depth_resources),
            'same_layer_alpha_merges': [list(pair) for pair in group.same_layer_alpha_merges],
            'composite_blend': (
                {
                    'enabled': group.composite_blend.enabled,
                    'op': group.composite_blend.op,
                    'src': group.composite_blend.src,
                    'dst': group.composite_blend.dst,
                    'raw': group.composite_blend.raw,
                }
                if group.composite_blend is not None
                else None
            ),
            'tier': tier,
            'eff_lowering': eff_lowering,
            'donor_material': donor_name,
            'needs_in_game_verification': needs_verification,
            'material_props': safe_props,
        })

    cap_counts: Counter[str] = Counter()
    tier_counts: Counter[str] = Counter()
    for sp in shader_plans:
        tier_counts[sp.overall_tier] += 1
        for cap in sp.capabilities:
            cap_counts[cap.kind] += 1
    for rp in regex_plans:
        cap_counts['shader_regex_patch'] += 1
        tier_counts[rp['tier']] += 1
    for mp in multi_layer_plans:
        cap_counts['multi_layer_composite'] += 1
        tier_counts[mp['tier']] += 1

    summary: dict[str, Any] = {
        'root': str(root_path),
        'shader_count': len(shader_plans),
        'referenced_count': sum(1 for sp in shader_plans if sp.referenced),
        'capability_counts': {k: cap_counts.get(k, 0) for k in CAPABILITY_KINDS},
        'tier_counts': {t.value: tier_counts.get(t.value, 0) for t in EffectTier},
        'multi_layer_count': len(multi_layer_plans),
        'regex_count': len(regex_plans),
        'diagnostic_count': len(all_diagnostics),
        'rig_helpers': rig_helpers,
    }

    return ModEffectPlan(
        root=str(root_path),
        pass_graph=pass_graph,
        shaders=tuple(shader_plans),
        regex_plans=tuple(regex_plans),
        multi_layer_plans=tuple(multi_layer_plans),
        diagnostics=tuple(all_diagnostics),
        summary=summary,
    )


def build_effect_material_decision(
    component_id: int,
    source_index: int,
    draw_name: str,
    plan: ShaderEffectPlan,
) -> MaterialDecision:
    """Map one identified shader to its draw, leaving unexecuted recipes on the plan."""
    diags = tuple(
        replace(d, draw_name=draw_name) if draw_name else d
        for d in plan.diagnostics
    )
    downgrade = [
        f'{d.capability} ({d.tier}): {d.why_not_exact}'
        for d in diags
        if d.tier != EffectTier.EXACT.value
    ]
    return MaterialDecision(
        component_id=component_id,
        source_index=source_index,
        source='effect_planner',
        textures={},
        downgrade=downgrade,
        transparency=plan.transparency,
        material_props=dict(plan.material_props),
        diagnostics=diags,
    ).with_kind_sources


def mod_effect_plan_to_json(plan: ModEffectPlan) -> dict[str, Any]:
    """Serialize a :class:`ModEffectPlan` into plain JSON-compatible structures."""
    return {
        'root': plan.root,
        'summary': dict(plan.summary),
        'pass_graph': {
            'node_count': len(plan.pass_graph.nodes),
            'edge_count': len(plan.pass_graph.edges),
            'alias_count': len(plan.pass_graph.alias_map),
            'multi_layer_group_count': len(plan.pass_graph.multi_layer_groups),
            'shader_regex_count': len(plan.pass_graph.shader_regexes),
            'file_time_rows': list(plan.pass_graph.file_time_rows),
        },
        'shaders': [
            {
                'filename': sp.filename,
                'stage': sp.stage,
                'referenced': sp.referenced,
                'ini_sections': list(sp.ini_sections),
                'overall_tier': sp.overall_tier,
                'capabilities': [to_json_dict(c) for c in sp.capabilities],
                'transparency': to_json_dict(sp.transparency) if sp.transparency is not None else None,
                'material_props': dict(sp.material_props),
                'bake_recipes': [to_json_dict(r) for r in sp.bake_recipes],
                'geometry_ops': [to_json_dict(g) for g in sp.geometry_ops],
                'diagnostics': [to_json_dict(d) for d in sp.diagnostics],
                'analysis': to_json_dict(sp.analysis),
            }
            for sp in plan.shaders
        ],
        'regex_plans': list(plan.regex_plans),
        'multi_layer_plans': list(plan.multi_layer_plans),
        'diagnostics': [to_json_dict(d) for d in plan.diagnostics],
    }
