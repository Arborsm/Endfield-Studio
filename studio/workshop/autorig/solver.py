"""High-level Auto-Rig & Auto-Weight solver orchestrating geometry/AI engines, postprocessing, and preview."""
from __future__ import annotations

import base64
import json
import os
import time
from pathlib import Path
from typing import Any, Callable

import numpy as np

from studio.deps.ai_rigging import resolve_preferred_skinning_engine
from studio.paths import Work, data_root as resolve_data_root
from studio.workshop.autorig.colliders import (
    PHYSICS_STYLE_PRESETS,
    fit_body_colliders,
    fit_sleeve_colliders,
    resolve_physics_preset,
)
from studio.workshop.autorig.detect import detect_cloth_candidates
from studio.workshop.autorig.evaluate import evaluate_autorig_solution, render_solution_preview_png
from studio.workshop.autorig.mesh_ops import (
    collect_package_bone_positions,
    find_lod_sibling_parts,
    horizontal_axes,
    load_part_mesh,
    weld_vertices,
)
from studio.workshop.autorig.postprocess import (
    combine_and_postprocess_weights,
    preserve_native_panel,
    transfer_weights_to_lod_mesh,
)
from studio.workshop.autorig.rig_gen import generate_cloth_chains, generate_sleeve_chains
from studio.workshop.autorig.outfit import resolve_outfit
from studio.workshop.autorig.quality import package_stamp
from studio.workshop.autorig.weights_ai import (
    AiRiggingUnavailableError,
    solve_ai_cloth_weights,
)
from studio.workshop.autorig.weights_geo import solve_geometric_cloth_weights
from studio.workshop.package_io import inspect_workshop_package


import re

_ANCHOR_BONE_RE = re.compile(r'(?:pelvis|hips?|waist|spine(?:0|1|2)?\b)', re.IGNORECASE)


def _resolve_parent_bone_path(
    garment_type: str,
    landmarks: dict[str, Any],
    bone_paths: list[str],
    explicit_parent: str = '',
    *,
    loaded: Any = None,
    welded: Any = None,
    selected_mask: np.ndarray | None = None,
    up_axis: int = 2,
    waist_height: float | None = None,
) -> str:
    if explicit_parent.strip():
        return explicit_parent.strip()
    if garment_type == 'hair':
        cand = landmarks.get('head') or landmarks.get('neck')
        if cand:
            return str(cand)

    # For skirts/coats/dresses, match the actual dominant torso/pelvis bone in the waistband
    # band (e.g. Bip001_Spine for high-waisted JK skirts vs Bip001_Pelvis for hip skirts)
    # so leaning forward in sprint/overview animations never shears the waist seam!
    if (
        garment_type in ('skirt', 'long_skirt', 'coat', 'ribbon')
        and loaded is not None
        and welded is not None
        and selected_mask is not None
        and len(loaded.skin_weights) > 0
        and len(loaded.bone_paths) > 0
    ):
        sel_orig = selected_mask[welded.orig_to_welded]
        if np.any(sel_orig):
            up_vals = loaded.vertices[:, up_axis]
            if waist_height is not None:
                band = sel_orig & (up_vals >= float(waist_height) - 0.03) & (up_vals <= float(waist_height) + 0.09)
            else:
                band = np.zeros(len(up_vals), dtype=bool)
            if int(np.sum(band)) < 12:
                hi_thresh = float(np.percentile(up_vals[sel_orig], 75))
                band = sel_orig & (up_vals >= hi_thresh)
            if np.any(band):
                leaves = [b.rsplit('/', 1)[-1] for b in loaded.bone_paths]
                anchor_cols = np.array([bool(_ANCHOR_BONE_RE.search(n)) for n in leaves], dtype=bool)
                if np.any(anchor_cols):
                    sums = np.zeros(len(loaded.bone_paths), dtype=np.float64)
                    b_idx = np.flatnonzero(band)
                    for k in range(4):
                        ci = loaded.skin_indices[b_idx, k]
                        cw = loaded.skin_weights[b_idx, k]
                        ok = (ci >= 0) & (ci < len(loaded.bone_paths)) & (cw > 0.0)
                        if np.any(ok):
                            np.add.at(sums, ci[ok], cw[ok])
                    sums[~anchor_cols] = 0.0
                    best_i = int(np.argmax(sums))
                    if sums[best_i] > 1e-4:
                        return loaded.bone_paths[best_i]

    cand = landmarks.get('pelvis') or landmarks.get('spine2')
    if cand:
        return str(cand)
    for bp in bone_paths:
        if 'pelvis' in bp.lower():
            return bp
    return bone_paths[0] if bone_paths else 'Bip001_Pelvis'


def solve_autorig(
    pkg_dir: str | Path,
    *,
    part_id: str = '',
    component_ids: list[int] | None = None,
    garment_type: str = 'skirt',
    engine: str = 'auto',
    ai_model_id: str = 'unirig-skin-v1',
    ai_device: str = 'auto',
    allow_geo_fallback: bool = True,
    chain_count: int = 8,
    segments: int = 3,
    connection_mode: str = 'auto',
    waist_height: float | None = None,
    free_height: float | None = None,
    smoothness: float = 0.55,
    repair_strength: float = 1.0,
    preserve_native: bool = False,
    strip_leg_weights: bool = True,
    sync_inner_lining: bool = True,
    physics_style: str = 'standard_skirt',
    physics_overrides: dict[str, Any] | None = None,
    collider_margin: float = 0.008,
    include_pelvis_collider: bool = True,
    include_calves: bool | None = None,
    parent_bone_path: str = '',
    fixed_vertex_indices: list[int] | None = None,
    exclude_vertex_indices: list[int] | None = None,
    include_vertex_indices: list[int] | None = None,
    data_root: Path | None = None,
    on_progress: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Solve procedural/AI cloth bones, smooth weights, colliders, and evaluation metrics.

    Persists the full per-vertex solution artifact (including LOD1..LOD3 transfers) under
    ``<data_root>/work/jobs/auto-rig/<solve_id>/`` so ``workshop.autorig.apply`` can
    write it directly into EFF Format 3 without recomputing.
    """
    started = time.perf_counter()

    def _emit_stage(stage: str, percent: int, message: str) -> None:
        if on_progress is not None:
            try:
                on_progress({'stage': stage, 'percent': int(percent), 'message': message})
            except Exception:
                pass

    _emit_stage('load', 5, '正在加载网格与原始骨架...')
    root = Path(pkg_dir).resolve()
    eff_data_root = Path(data_root).resolve() if data_root is not None else resolve_data_root()
    source_stamp = package_stamp(root)
    info = inspect_workshop_package(root)

    # 1. Detect candidates & bone positions
    detect_info = detect_cloth_candidates(
        root,
        part_id=part_id,
        garment_type=garment_type,
        render_contact_sheet=False,
    )
    resolved_part_id = detect_info['partId']
    up_axis = int(detect_info['upAxis'])
    h0, h1 = horizontal_axes(up_axis)

    parts = [p for p in (info.get('parts') or []) if p.get('meshPath')]
    part_entry = next((p for p in parts if p.get('id') == resolved_part_id), None)
    if part_entry is None:
        raise ValueError(f'Part not found: {resolved_part_id}')

    bone_positions, landmarks, _ = collect_package_bone_positions(root, info)
    loaded = load_part_mesh(root, part_entry)
    for bp_name, bp_pos in loaded.bone_positions.items():
        bone_positions.setdefault(bp_name, bp_pos)
    welded = weld_vertices(loaded.vertices, loaded.triangles, loaded.normals)
    n_welded = len(welded.positions)

    # 2. Build selected_mask & outer_mask on welded mesh
    chosen_comp_ids = (
        [int(c) for c in component_ids]
        if component_ids is not None and len(component_ids) > 0
        else list(detect_info['recommendedComponentIds'])
    )
    if not chosen_comp_ids and welded.component_count > 0:
        chosen_comp_ids = [0]

    selected_mask = np.isin(welded.component_ids, chosen_comp_ids)
    # Apply optional 3D brush vertex overrides (indexed in original mesh space)
    if include_vertex_indices:
        inc = np.asarray(include_vertex_indices, dtype=np.int32)
        inc = inc[(inc >= 0) & (inc < len(loaded.vertices))]
        if len(inc):
            selected_mask[welded.orig_to_welded[inc]] = True
    if exclude_vertex_indices:
        exc = np.asarray(exclude_vertex_indices, dtype=np.int32)
        exc = exc[(exc >= 0) & (exc < len(loaded.vertices))]
        if len(exc):
            selected_mask[welded.orig_to_welded[exc]] = False

    fixed_mask = np.zeros(n_welded, dtype=bool)
    if fixed_vertex_indices:
        fx = np.asarray(fixed_vertex_indices, dtype=np.int32)
        fx = fx[(fx >= 0) & (fx < len(loaded.vertices))]
        if len(fx):
            fixed_mask[welded.orig_to_welded[fx]] = True

    if not np.any(selected_mask):
        raise ValueError('No vertices selected for auto-rigging')

    inner_comp_ids = {
        int(c['id'])
        for c in detect_info['components']
        if c.get('isInnerLining')
    }
    outer_mask = ~np.isin(welded.component_ids, list(inner_comp_ids)) if inner_comp_ids else np.ones(n_welded, dtype=bool)
    if not np.any(selected_mask & outer_mask):
        outer_mask = np.ones(n_welded, dtype=bool)

    eff_waist = waist_height if waist_height is not None else float(detect_info['suggestedWaistHeight'])
    eff_free = free_height if free_height is not None else float(detect_info['suggestedFreeHeight'])

    resolved_parent = _resolve_parent_bone_path(
        garment_type,
        landmarks,
        loaded.bone_paths,
        explicit_parent=parent_bone_path,
        loaded=loaded,
        welded=welded,
        selected_mask=selected_mask,
        up_axis=up_axis,
        waist_height=eff_waist,
    )
    axis_center = bone_positions.get(resolved_parent)
    if axis_center is None:
        axis_center = bone_positions.get(landmarks.get('pelvis') or '')
    if axis_center is None:
        axis_center = np.mean(welded.positions[selected_mask], axis=0)

    # 3. Procedural bone chain generation (sleeves vs skirts/long_skirts/coats/ribbons)
    _emit_stage('rig', 14, '正在生成布料骨链...')
    custom_alpha_welded: np.ndarray | None = None
    active_sleeve_sides: tuple[str, ...] = ('L', 'R')
    eff_segments = int(segments)
    if garment_type == 'long_skirt' and eff_segments < 4:
        eff_segments = max(4, int(detect_info.get('recommendedSegments') or 5))
    elif garment_type == 'skirt' and detect_info.get('isLongSkirt') and eff_segments <= 3:
        eff_segments = max(4, int(detect_info.get('recommendedSegments') or 4))

    if garment_type == 'sleeve':
        rig, custom_alpha_welded, active_sleeve_sides = generate_sleeve_chains(
            welded.positions,
            selected_mask,
            outer_mask,
            bone_positions,
            landmarks,
            up_axis=up_axis,
            chain_count=chain_count,
            segments=eff_segments,
            connection_mode=connection_mode,
        )
        resolved_parent = rig.parent_bone_path
    else:
        rig = generate_cloth_chains(
            welded.positions,
            selected_mask,
            outer_mask,
            axis_center,
            resolved_parent,
            up_axis=up_axis,
            garment_type=garment_type,
            chain_count=chain_count,
            segments=eff_segments,
            connection_mode=connection_mode,
            waist_height=eff_waist,
            free_height=eff_free,
        )

    # 4. Solve weights via selected engine (Auto prefers installed local AI model over CPU geometry)
    requested_engine = str(engine or 'auto').strip().lower()
    effective_engine = requested_engine
    effective_model_id = str(ai_model_id or 'unirig-skin-v1').strip() or 'unirig-skin-v1'
    if requested_engine in ('', 'auto'):
        pref = resolve_preferred_skinning_engine(eff_data_root)
        effective_engine = pref['engine']
        if pref['ready']:
            effective_model_id = pref['modelId']

    active_outer = selected_mask & outer_mask if sync_inner_lining else selected_mask
    engine_used = 'geometry'
    engine_note = ''

    if effective_engine in ('ai', 'ai_skinning', 'ai_full', 'unirig'):
        ai_mode = 'full' if effective_engine == 'ai_full' else 'skinning'
        _emit_stage('ai_weights', 20, '正在启动本地 UniRig GPU 神经蒙皮...')

        def _forward_ai_progress(ev: dict[str, Any]) -> None:
            raw_pct = int(ev.get('percent') or 0)
            mapped = 20 + int(max(0, min(100, raw_pct)) * 0.62)
            _emit_stage(
                str(ev.get('stage') or 'ai_weights'),
                mapped,
                str(ev.get('message') or '正在运行神经网络蒙皮推理...'),
            )

        try:
            ai_res = solve_ai_cloth_weights(
                eff_data_root,
                welded.positions,
                welded.triangles,
                active_outer,
                rig.bones,
                normals=welded.normals,
                model_id=effective_model_id,
                mode=ai_mode,
                device=ai_device,
                on_progress=_forward_ai_progress,
            )
            raw_cloth_weights = ai_res['weights']
            engine_used = f"ai:{effective_model_id} ({ai_res['backend']})"
        except AiRiggingUnavailableError as exc:
            if not allow_geo_fallback:
                raise
            _emit_stage('geo_weights', 48, '本地 AI 不可用，已回退至内置几何扩散求解...')
            raw_cloth_weights = solve_geometric_cloth_weights(
                welded.positions,
                welded.triangles,
                active_outer,
                rig.bones,
                smoothness=smoothness,
            )
            engine_used = 'geometry (fallback)'
            engine_note = f'{exc}（已自动回退至内置几何引擎）'
    else:
        _emit_stage('geo_weights', 45, '正在使用内置几何扩散求解权重...')
        raw_cloth_weights = solve_geometric_cloth_weights(
            welded.positions,
            welded.triangles,
            active_outer,
            rig.bones,
            smoothness=smoothness,
        )

    # 5. Unified post-processing (dual-shell sync, waist/arm smoothstep, leg-strip, Top-4, unweld)
    _emit_stage('postprocess', 85, '正在同步内外壳并平滑过渡权重...')
    new_bone_paths = [b.path for b in rig.bones]
    post = combine_and_postprocess_weights(
        loaded,
        welded,
        selected_mask,
        outer_mask,
        new_bone_paths,
        raw_cloth_weights,
        up_axis=up_axis,
        waist_height=rig.waist_height,
        free_height=rig.free_height,
        anchor_bone_path=resolved_parent,
        strip_leg_weights=strip_leg_weights,
        sync_inner_lining=sync_inner_lining,
        fixed_mask=fixed_mask,
        repair_strength=repair_strength,
        garment_type=garment_type,
        custom_alpha_welded=custom_alpha_welded,
    )

    # 6. Multi-LOD weight transfer (LOD1..LOD3 siblings)
    _emit_stage('lod', 90, '正在向低精度 LOD 网格传递权重...')
    param_defaults = {str(v.get('variable') or ''): str(v.get('default') or '0') for v in (info.get('parameters') or [])}
    layers, lod_transfers, body_pts = resolve_outfit(
        root, parts, loaded, post, up_axis, rig.waist_height,
        sync_inner_lining and garment_type in ('skirt', 'long_skirt', 'coat'),
        defaults=param_defaults,
        garment_type=garment_type,
    )
    if preserve_native:
        if not any(layer['role'] == 'outer' and layer['affectedVertices'] for layer in layers):
            raise ValueError('Native-panel retry needs a linked outer layer')
        preserve_native_panel(loaded, welded, post, selected_mask, fixed_mask, up_axis, rig.free_height)
        engine_used += ' + native panel'
        engine_note = '保留原裙骨及部分腿骨权重，新骨链驱动外层下摆。'
    # Propagate each linked panel only to its own lower-resolution siblings.
    transferred = {t['partId'] for t in lod_transfers} | {resolved_part_id}
    panels = {resolved_part_id: post, **{t['partId']: t for t in lod_transfers}}
    for source_id, source_post in panels.items():
        source = loaded if source_id == resolved_part_id else load_part_mesh(
            root, next(p for p in parts if p['id'] == source_id))
        for sib in find_lod_sibling_parts(info, source_id):
            if sib['id'] in transferred or sib['lodLevel'] <= source.lod_level:
                continue
            sib_loaded = load_part_mesh(root, sib)
            tr = transfer_weights_to_lod_mesh(
                source.vertices,
                source_post['selectedOrigMask'],
                source_post['bonePaths'],
                source_post['skinWeights'],
                source_post['skinIndices'],
                sib_loaded,
            )
            if not tr['affectedVertices']:
                raise ValueError(f"LOD transfer missed the selected surface: {sib['id']}")
            lod_transfers.append(tr)
            transferred.add(sib['id'])

    # 7. Fit body/limb capsule colliders
    eff_include_calves = (
        bool(include_calves)
        if include_calves is not None
        else bool(garment_type == 'long_skirt' or detect_info.get('recommendedIncludeCalves'))
    )
    if garment_type == 'sleeve':
        colliders = fit_sleeve_colliders(
            bone_positions,
            landmarks,
            up_axis=up_axis,
            margin=collider_margin,
            sides=active_sleeve_sides,
        )
    else:
        colliders = fit_body_colliders(
            bone_positions,
            landmarks,
            body_pts,
            up_axis=up_axis,
            margin=collider_margin,
            include_pelvis=include_pelvis_collider,
            include_calves=eff_include_calves,
        )

    eff_style = physics_style
    if garment_type == 'sleeve' and eff_style == 'standard_skirt':
        eff_style = 'wide_sleeve'
    elif garment_type == 'long_skirt' and eff_style == 'standard_skirt':
        eff_style = 'long_gown'
    physics_params = resolve_physics_preset(eff_style, physics_overrides)
    physics_params['connectionMode'] = rig.connection_mode_int

    # 8. Deterministic quality & motion simulation evaluation
    _emit_stage('evaluate', 95, '正在拟合防穿模胶囊并执行跨步体检...')
    evaluation = evaluate_autorig_solution(
        welded,
        selected_mask,
        outer_mask,
        rig,
        post,
        colliders,
        physics_params,
        garment_type=garment_type,
    )

    # 9. Persist full solution artifact under Work.AUTO_RIG_JOBS/<solve_id>/
    solve_id = f'solve_{int(time.time() * 1000)}_{os.getpid()}'
    solve_dir = eff_data_root / Work.AUTO_RIG_JOBS / solve_id
    solve_dir.mkdir(parents=True, exist_ok=True)

    npz_payload: dict[str, Any] = {
        'lod0_weights': post['skinWeights'].astype(np.float32),
        'lod0_indices': post['skinIndices'].astype(np.int32),
        'lod0_selected': post['selectedOrigMask'].astype(np.uint8),
        'lod0_bone_paths': np.array(post['bonePaths'], dtype=object),
    }
    lod_manifest: list[dict[str, Any]] = [
        {
            'partId': resolved_part_id,
            'lodLevel': loaded.lod_level,
            'meshPath': loaded.mesh_rel_path,
            'vertexCount': len(loaded.vertices),
            'affectedVertices': int(np.sum(post['selectedOrigMask'])),
            'weightsKey': 'lod0_weights',
            'selectedKey': 'lod0_selected',
            'meshId': loaded.mesh_id,
            'indicesKey': 'lod0_indices',
            'bonePathsKey': 'lod0_bone_paths',
        }
    ]
    for idx, tr in enumerate(lod_transfers, start=1):
        wk = f'lod{idx}_weights'
        ik = f'lod{idx}_indices'
        bk = f'lod{idx}_bone_paths'
        npz_payload[wk] = tr['skinWeights'].astype(np.float32)
        npz_payload[ik] = tr['skinIndices'].astype(np.int32)
        npz_payload[bk] = np.array(tr['bonePaths'], dtype=object)
        sib_entry = next(s for s in parts if s.get('id') == tr['partId'])
        npz_payload[f'lod{idx}_selected'] = tr['selectedOrigMask'].astype(np.uint8)
        lod_manifest.append({
            'partId': tr['partId'],
            'lodLevel': tr['lodLevel'],
            'meshPath': str(sib_entry.get('meshPath') or ''),
            'vertexCount': len(tr['skinWeights']),
            'affectedVertices': tr['affectedVertices'],
            'weightsKey': wk,
            'selectedKey': f'lod{idx}_selected',
            'meshId': sib_entry['meshId'],
            'indicesKey': ik,
            'bonePathsKey': bk,
        })

    weights_npz_path = solve_dir / 'weights.npz'
    np.savez_compressed(weights_npz_path, **npz_payload)

    preview_png_path = solve_dir / 'preview.png'
    try:
        png_bytes = render_solution_preview_png(
            welded.positions,
            post['weldedAlpha'],
            rig,
            colliders,
            title=f'{resolved_part_id} ({garment_type}) · {len(rig.bones)} bones · {len(colliders)} colliders · {evaluation["grade"].upper()}',
        )
        if png_bytes:
            preview_png_path.write_bytes(png_bytes)
    except Exception:
        pass

    solution_spec = {
        'sourceStamp': source_stamp,
        'layers': layers,
        'solveId': solve_id,
        'packageDir': str(root),
        'partId': resolved_part_id,
        'meshId': loaded.mesh_id,
        'meshPath': loaded.mesh_rel_path,
        'garmentType': garment_type,
        'includeCalves': eff_include_calves,
        'componentIds': chosen_comp_ids,
        'engineRequested': requested_engine,
        'engineUsed': engine_used,
        'engineNote': engine_note,
        'upAxis': up_axis,
        'coordinate': loaded.coordinate,
        'rig': rig.to_dict(),
        'colliders': [c.to_dict() for c in colliders],
        'physicsParams': physics_params,
        'lods': lod_manifest,
        'weightsNpz': str(weights_npz_path),
        'previewPngPath': str(preview_png_path) if preview_png_path.is_file() else '',
        'evaluation': evaluation,
    }
    (solve_dir / 'solution.json').write_text(
        json.dumps(solution_spec, ensure_ascii=False, indent=2),
        encoding='utf-8',
    )

    # Compact per-vertex heatmap array for Three.js (quantized int8: -100..100 -> -1..1, tiny JSON!)
    # Positive = cloth weight share [0..1], Negative = residual leg weight warning inside selection
    cloth_s = post['clothShareOrig']
    leg_s = post['legShareOrig']
    sel_o = post['selectedOrigMask']
    heatmap_val = np.zeros(len(loaded.vertices), dtype=np.float32)
    heatmap_val[sel_o] = np.where(leg_s[sel_o] > 0.15, -leg_s[sel_o], cloth_s[sel_o])
    # Downsample heatmap indices if huge, or encode as quantized integers (fast to parse in JS)
    heatmap_q = np.rint(np.clip(heatmap_val, -1.0, 1.0) * 100.0).astype(np.int8)

    # Compact sparse skinning payload so the 3D Workshop can bind virtual cloth bones
    # and run live XPBD mesh deformation + interactive mouse pull BEFORE Blender packaging!
    aff_idx = np.flatnonzero(sel_o).astype('<u4')
    aff_si = np.clip(post['skinIndices'][aff_idx], 0, 65535).astype('<u2')
    aff_sw_q16 = np.rint(np.clip(post['skinWeights'][aff_idx], 0.0, 1.0) * 65535.0).astype('<u2')
    live_skin_preview = {
        'bonePaths': [str(p) for p in post['bonePaths']],
        'affectedCount': int(len(aff_idx)),
        'vertexIndicesB64': base64.b64encode(aff_idx.tobytes()).decode('ascii'),
        'skinIndicesB64': base64.b64encode(aff_si.tobytes()).decode('ascii'),
        'skinWeightsQ16B64': base64.b64encode(aff_sw_q16.tobytes()).decode('ascii'),
    }

    # Compute waist & free ring radius for 3D height-ring overlay
    sel_pts = welded.positions[selected_mask]
    ring_r = float(
        np.percentile(
            np.hypot(sel_pts[:, h0] - axis_center[h0], sel_pts[:, h1] - axis_center[h1]),
            85,
        )
    ) if len(sel_pts) else 0.18

    elapsed_ms = round((time.perf_counter() - started) * 1000.0, 1)

    return {
        'solveId': solve_id,
        'layers': layers,
        'solutionPath': str(solve_dir / 'solution.json'),
        'previewPngPath': str(preview_png_path) if preview_png_path.is_file() else '',
        'includeCalves': eff_include_calves,
        'retryParams': dict(
            packageDir=str(root), partId=resolved_part_id, componentIds=chosen_comp_ids, garmentType=garment_type,
            engine=engine, aiModelId=ai_model_id, aiDevice=ai_device, allowGeoFallback=allow_geo_fallback,
            chainCount=chain_count, segments=segments, connectionMode=connection_mode,
            waistHeight=eff_waist, freeHeight=eff_free, smoothness=max(.8, smoothness),
            repairStrength=.45, stripLegWeights=strip_leg_weights, syncInnerLining=sync_inner_lining,
            physicsStyle=physics_style, physicsOverrides=physics_overrides, colliderMargin=collider_margin,
            includePelvisCollider=include_pelvis_collider, parentBonePath=resolved_parent,
            fixedVertexIndices=fixed_vertex_indices, excludeVertexIndices=exclude_vertex_indices,
            includeVertexIndices=include_vertex_indices,
        ) if repair_strength > .45 else None,
        'packageDir': str(root),
        'partId': resolved_part_id,
        'garmentType': garment_type,
        'componentIds': chosen_comp_ids,
        'engineUsed': engine_used,
        'engineNote': engine_note,
        'elapsedMs': elapsed_ms,
        'upAxis': up_axis,
        'axisCenter': [round(float(x), 5) for x in axis_center],
        'ringRadius': round(ring_r + 0.02, 4),
        'rig': rig.to_dict(),
        'colliders': [c.to_dict() for c in colliders],
        'physicsParams': physics_params,
        'physicsPresets': list(PHYSICS_STYLE_PRESETS.values()),
        'lodSummary': [
            {
                'partId': m['partId'],
                'lodLevel': m['lodLevel'],
                'vertexCount': m['vertexCount'],
                'affectedVertices': m['affectedVertices'],
            }
            for m in lod_manifest
        ],
        'evaluation': evaluation,
        'preview': {
            'vertexCount': len(loaded.vertices),
            'heatmapQ100': heatmap_q.tolist(),
            'liveSkin': live_skin_preview,
        },
    }
