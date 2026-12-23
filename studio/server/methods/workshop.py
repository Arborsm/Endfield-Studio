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

    registry['workshop.inspect'] = workshop_inspect
    registry['workshop.listPresets'] = workshop_list_presets
    registry['workshop.estimateGlow'] = workshop_estimate_glow
    registry['workshop.extractMask'] = workshop_extract_mask
    registry['workshop.previewDiff'] = workshop_preview_diff
    registry['workshop.apply'] = workshop_apply
    registry['workshop.listBackups'] = workshop_list_backups
    registry['workshop.restoreBackup'] = workshop_restore_backup
