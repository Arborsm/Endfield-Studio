"""eff.lod.* RPC methods: inspect, generate, and revert Format 3 auto-LODs."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from studio.ecosystems.eff.atlas_repacker import (
    clear_texture_backup,
    inspect_package_optimization,
    optimize_package_textures,
    revert_package_textures,
)

from studio.ecosystems.eff.lod_generator import (
    generate_package_lods,
    inspect_package_lods,
    revert_package_lods,
)
from studio.server.context import ServerContext
from studio.server.methods.library import _invalidate_texture_diagnostics_cache
from studio.server.rpc import invalid_params


def _require_pkg_dir(params: Any) -> Path:
    if not isinstance(params, dict) or not params.get('packageDir'):
        raise invalid_params('eff.lod.* requires "packageDir"')
    pkg = Path(str(params['packageDir'])).resolve()
    if not pkg.is_dir():
        raise invalid_params(f'package directory not found: {pkg}')
    return pkg


def register(registry: dict) -> None:
    def eff_lod_inspect(ctx: ServerContext, params: Any) -> dict[str, Any]:
        pkg = _require_pkg_dir(params)
        explicit_source = params.get('sourcePackage') or None
        return inspect_package_lods(
            pkg,
            explicit_source=explicit_source,
            data_root=ctx.data_root,
            resource_root=ctx.resource_root,
        )

    def eff_lod_generate(ctx: ServerContext, params: Any) -> dict[str, Any]:
        pkg = _require_pkg_dir(params)
        levels_raw = params.get('levels')
        levels = [int(x) for x in levels_raw] if isinstance(levels_raw, list) and levels_raw else [1, 2, 3]
        preset = str(params.get('preset') or 'quality')
        ratios = params.get('ratios') if isinstance(params.get('ratios'), dict) else None
        target_error = params.get('targetError')
        if target_error is not None:
            target_error = float(target_error)
        protect_face = params.get('protectFace', True) is not False
        protect_hair = params.get('protectHair', True) is not False
        lock_border = params.get('lockBorder', True) is not False
        min_triangles = int(params.get('minTriangles') or 400)
        backup = params.get('backup', True) is not False
        explicit_source = params.get('sourcePackage') or None

        def _notify(evt: dict[str, Any]) -> None:
            try:
                ctx.notify('eff.lod.progress', {'packageDir': str(pkg), **evt})
            except OSError:
                pass

        with ctx.lock_for(f'eff-lod:{pkg}'):
            res = generate_package_lods(
                pkg,
                levels=levels,
                preset=preset,
                ratios=ratios,
                target_error=target_error,
                protect_face=protect_face,
                protect_hair=protect_hair,
                lock_border=lock_border,
                min_triangles=min_triangles,
                backup=backup,
                source_package=explicit_source,
                data_root=ctx.data_root,
                resource_root=ctx.resource_root,
                progress_cb=_notify,
            )
        _invalidate_texture_diagnostics_cache()
        return res

    def eff_lod_revert(ctx: ServerContext, params: Any) -> dict[str, Any]:
        pkg = _require_pkg_dir(params)
        with ctx.lock_for(f'eff-lod:{pkg}'):
            res = revert_package_lods(pkg)
        _invalidate_texture_diagnostics_cache()
        return res

    def eff_optimize_inspect(ctx: ServerContext, params: Any) -> dict[str, Any]:
        pkg = _require_pkg_dir(params)
        explicit_source = params.get('sourcePackage') or None
        include_uv_analysis = params.get('includeUvAnalysis', True) is not False
        refresh_uv_analysis = params.get('refreshUvAnalysis') is True

        def _run() -> dict[str, Any]:
            return inspect_package_optimization(
                pkg,
                explicit_source=explicit_source,
                data_root=ctx.data_root,
                resource_root=ctx.resource_root,
                include_uv_analysis=include_uv_analysis,
                refresh_uv_analysis=refresh_uv_analysis,
            )

        if not include_uv_analysis:
            return _run()
        with ctx.lock_for(f'eff-opt-inspect:{pkg}'):
            return _run()

    def eff_optimize_textures(ctx: ServerContext, params: Any) -> dict[str, Any]:
        pkg = _require_pkg_dir(params)
        mode = str(params.get('mode') or 'lossless')
        max_dim = int(params.get('maxDim') or 4096)
        generate_mips = params.get('generateMips', True) is not False
        compress_rgba = params.get('compressRgba', True) is not False
        backup = params.get('backup', True) is not False
        group_ids = params.get('groupIds') if isinstance(params.get('groupIds'), list) else None
        explicit_source = params.get('sourcePackage') or None

        def _notify(evt: dict[str, Any]) -> None:
            try:
                ctx.notify('eff.optimize.progress', {'packageDir': str(pkg), **evt})
            except OSError:
                pass

        with ctx.lock_for(f'eff-opt:{pkg}'):
            res = optimize_package_textures(
                pkg,
                mode=mode,
                max_dim=max_dim,
                generate_mips=generate_mips,
                compress_rgba=compress_rgba,
                backup=backup,
                group_ids=group_ids,
                explicit_source=explicit_source,
                data_root=ctx.data_root,
                resource_root=ctx.resource_root,
                progress_cb=_notify,
            )
        _invalidate_texture_diagnostics_cache()
        return res

    def eff_optimize_revert_textures(ctx: ServerContext, params: Any) -> dict[str, Any]:
        pkg = _require_pkg_dir(params)
        with ctx.lock_for(f'eff-opt:{pkg}'):
            res = revert_package_textures(pkg)
        _invalidate_texture_diagnostics_cache()
        return res

    def eff_optimize_clear_backup(ctx: ServerContext, params: Any) -> dict[str, Any]:
        pkg = _require_pkg_dir(params)
        with ctx.lock_for(f'eff-opt:{pkg}'):
            res = clear_texture_backup(pkg)
        _invalidate_texture_diagnostics_cache()
        return res

    registry['eff.lod.inspect'] = eff_lod_inspect
    registry['eff.lod.generate'] = eff_lod_generate
    registry['eff.lod.revert'] = eff_lod_revert
    registry['eff.optimize.inspect'] = eff_optimize_inspect
    registry['eff.optimize.textures'] = eff_optimize_textures
    registry['eff.optimize.revertTextures'] = eff_optimize_revert_textures
    registry['eff.optimize.clearBackup'] = eff_optimize_clear_backup
