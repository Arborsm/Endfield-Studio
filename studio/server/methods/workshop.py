"""workshop.* RPC methods for the visual EFF Format 3 Workshop editor."""
from __future__ import annotations

from pathlib import Path

from studio.server.context import ServerContext
from studio.server.rpc import invalid_params
from studio.workshop import (
    apply_workshop_spec,
    detect_character_bones,
    estimate_glow_vram,
    extract_mask_preview,
    inspect_workshop_package,
    list_backup_snapshots,
    list_workshop_presets,
    preview_workshop_diff,
    restore_backup_snapshot,
)


def _require_package_dir(params: dict) -> Path:
    raw = str((params or {}).get('packageDir') or '').strip()
    if not raw:
        raise invalid_params('packageDir is required')
    p = Path(raw).resolve()
    if not p.is_dir():
        raise invalid_params(f'package directory not found: {raw}')
    return p


def register(registry: dict) -> None:
    def workshop_inspect(ctx: ServerContext, params):
        pkg_dir = _require_package_dir(params)
        info = inspect_workshop_package(pkg_dir)
        info['boneLandmarks'] = detect_character_bones(info.get('bones') or [])
        return info

    def workshop_list_presets(ctx: ServerContext, params):
        p = params if isinstance(params, dict) else {}
        bones = p.get('bones') if isinstance(p.get('bones'), list) else []
        selected_part = str(p.get('selectedPart') or '')
        return {'presets': list_workshop_presets(bones, selected_part=selected_part)}

    def workshop_estimate_glow(ctx: ServerContext, params):
        p = params if isinstance(params, dict) else {}
        return estimate_glow_vram(
            mode=str(p.get('mode') or 'v3_track'),
            steps=int(p.get('steps') or 24),
            resolution=int(p.get('resolution') or 1024),
            mipmaps=bool(p.get('mipmaps', False)),
        )

    def workshop_extract_mask(ctx: ServerContext, params):
        pkg_dir = _require_package_dir(params)
        tex_rel = str((params or {}).get('texturePath') or '').strip()
        if not tex_rel:
            raise invalid_params('texturePath is required')
        key_raw = (params or {}).get('keyRgb') or [255, 255, 255]
        key_rgb = (int(key_raw[0]), int(key_raw[1]), int(key_raw[2]))
        return extract_mask_preview(
            pkg_dir,
            tex_rel,
            mode=str((params or {}).get('mode') or 'luma'),
            threshold=float((params or {}).get('threshold') if (params or {}).get('threshold') is not None else 0.5),
            invert=bool((params or {}).get('invert', False)),
            key_rgb=key_rgb,
            tolerance=float((params or {}).get('tolerance') if (params or {}).get('tolerance') is not None else 0.2),
            softness=float((params or {}).get('softness') if (params or {}).get('softness') is not None else 0.08),
            preview_size=int((params or {}).get('previewSize') or 512),
            data_root=ctx.data_root,
        )

    def workshop_preview_diff(ctx: ServerContext, params):
        pkg_dir = _require_package_dir(params)
        spec = (params or {}).get('spec')
        if not isinstance(spec, dict):
            raise invalid_params('spec object is required')
        mode = str((params or {}).get('mode') or 'inplace')
        return preview_workshop_diff(pkg_dir, spec, mode=mode, data_root=ctx.data_root)

    def workshop_apply(ctx: ServerContext, params):
        pkg_dir = _require_package_dir(params)
        spec = (params or {}).get('spec')
        if not isinstance(spec, dict):
            raise invalid_params('spec object is required')
        mode = str((params or {}).get('mode') or 'inplace')
        target_dir = str((params or {}).get('targetDir') or '').strip() or None
        backup_label = str((params or {}).get('backupLabel') or '').strip()
        return apply_workshop_spec(
            pkg_dir,
            spec,
            mode=mode,
            target_dir=target_dir,
            backup_label=backup_label,
            data_root=ctx.data_root,
        )

    def workshop_list_backups(ctx: ServerContext, params):
        pkg_dir = _require_package_dir(params)
        return {'backups': list_backup_snapshots(pkg_dir)}

    def workshop_restore_backup(ctx: ServerContext, params):
        pkg_dir = _require_package_dir(params)
        snap_id = str((params or {}).get('snapshotId') or '').strip()
        if not snap_id:
            raise invalid_params('snapshotId is required')
        return restore_backup_snapshot(pkg_dir, snap_id)

    def workshop_autorig_detect(ctx: ServerContext, params):
        from studio.workshop.autorig import detect_cloth_candidates

        pkg_dir = _require_package_dir(params)
        p = params if isinstance(params, dict) else {}
        return detect_cloth_candidates(
            pkg_dir,
            part_id=str(p.get('partId') or ''),
            garment_type=str(p.get('garmentType') or 'skirt'),
            render_contact_sheet=bool(p.get('renderContactSheet', False)),
        )

    def workshop_autorig_solve(ctx: ServerContext, params):
        from studio.workshop.autorig import solve_autorig

        pkg_dir = _require_package_dir(params)
        p = params if isinstance(params, dict) else {}
        raw_comps = p.get('componentIds')
        comp_ids = [int(x) for x in raw_comps] if isinstance(raw_comps, list) and raw_comps else None
        return solve_autorig(
            pkg_dir,
            part_id=str(p.get('partId') or ''),
            component_ids=comp_ids,
            garment_type=str(p.get('garmentType') or 'skirt'),
            engine=str(p.get('engine') or 'auto'),
            ai_model_id=str(p.get('aiModelId') or 'unirig-skin-v1'),
            ai_device=str(p.get('aiDevice') or 'auto'),
            allow_geo_fallback=bool(p.get('allowGeoFallback', True)),
            chain_count=int(p.get('chainCount') or 8),
            segments=int(p.get('segments') or 3),
            connection_mode=str(p.get('connectionMode') or 'auto'),
            waist_height=float(p['waistHeight']) if p.get('waistHeight') is not None else None,
            free_height=float(p['freeHeight']) if p.get('freeHeight') is not None else None,
            smoothness=float(p['smoothness']) if p.get('smoothness') is not None else 0.62,
            repair_strength=float(p.get('repairStrength', 1)),
            preserve_native=bool(p.get('preserveNative')),
            strip_leg_weights=bool(p.get('stripLegWeights', True)),
            sync_inner_lining=bool(p.get('syncInnerLining', True)),
            physics_style=str(p.get('physicsStyle') or 'standard_skirt'),
            physics_overrides=p.get('physicsOverrides') if isinstance(p.get('physicsOverrides'), dict) else None,
            collider_margin=float(p['colliderMargin']) if p.get('colliderMargin') is not None else 0.008,
            include_pelvis_collider=bool(p.get('includePelvisCollider', True)),
            include_calves=bool(p['includeCalves']) if p.get('includeCalves') is not None else None,
            parent_bone_path=str(p.get('parentBonePath') or ''),
            fixed_vertex_indices=p.get('fixedVertexIndices') if isinstance(p.get('fixedVertexIndices'), list) else None,
            exclude_vertex_indices=p.get('excludeVertexIndices') if isinstance(p.get('excludeVertexIndices'), list) else None,
            include_vertex_indices=p.get('includeVertexIndices') if isinstance(p.get('includeVertexIndices'), list) else None,
            data_root=ctx.data_root,
            on_progress=lambda ev: ctx.notify(
                'workshop.autorig.progress',
                {'packageDir': str(pkg_dir), **(ev if isinstance(ev, dict) else {})},
            ),
        )

    def workshop_autorig_apply(ctx: ServerContext, params):
        from studio.workshop.autorig.exporter import apply_autorig_solution, stage_autorig_solution

        p = params if isinstance(params, dict) else {}
        sol_path = str(p.get('solutionPath') or '').strip()
        if not sol_path:
            raise invalid_params('solutionPath is required')
        out_dir = str(p.get('outputDir') or '').strip() or None
        if p.get('stageOnly'):
            return stage_autorig_solution(sol_path, data_root=ctx.data_root, settings=ctx.settings())
        return apply_autorig_solution(
            sol_path,
            candidate_id=str(p.get('candidateId') or ''),
            motion=p.get('motion'),
            data_root=ctx.data_root,
            settings=ctx.settings(),
            output_dir=out_dir,
            backup_label=str(p.get('backupLabel') or '自动裙摆加骨与物理'),
            verify_import=bool(p.get('verifyImport', True)),
        )

    def workshop_ai_run(ctx: ServerContext, params):
        from studio.workshop.ai_agent import run_workshop_ai_turn

        pkg_dir = _require_package_dir(params)
        p = params if isinstance(params, dict) else {}
        raw_history = p.get('history')
        history = [m for m in raw_history if isinstance(m, dict)] if isinstance(raw_history, list) else None
        return run_workshop_ai_turn(
            pkg_dir,
            str(p.get('prompt') or ''),
            current_spec=p.get('spec') if isinstance(p.get('spec'), dict) else None,
            selected_part=str(p.get('selectedPart') or ''),
            auto_apply=bool(p.get('autoApply', False)),
            prefer_llm=bool(p.get('preferLlm', True)),
            history=history,
            data_root=ctx.data_root,
            settings=ctx.settings(),
            on_progress=lambda ev: ctx.notify(
                'workshop.ai.progress',
                {'packageDir': str(pkg_dir), **(ev if isinstance(ev, dict) else {})},
            ),
        )

    registry['workshop.inspect'] = workshop_inspect
    registry['workshop.listPresets'] = workshop_list_presets
    registry['workshop.estimateGlow'] = workshop_estimate_glow
    registry['workshop.extractMask'] = workshop_extract_mask
    registry['workshop.previewDiff'] = workshop_preview_diff
    registry['workshop.apply'] = workshop_apply
    registry['workshop.listBackups'] = workshop_list_backups
    registry['workshop.restoreBackup'] = workshop_restore_backup
    registry['workshop.autorig.detect'] = workshop_autorig_detect
    registry['workshop.autorig.solve'] = workshop_autorig_solve
    registry['workshop.autorig.apply'] = workshop_autorig_apply
    registry['workshop.ai.run'] = workshop_ai_run
