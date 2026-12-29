"""High-level EFMI/XXMI -> EFF conversion pipeline orchestrator."""
from __future__ import annotations

import argparse
from collections.abc import Callable, Mapping
import json
import os
from pathlib import Path
from typing import Any

from studio import platform_compat as pc
from studio.core.characters import PIPELINE_DEFAULTS
from studio.core.characters import auto_detect_character
from studio.core.characters import load_mod_profile
from studio.core.characters import mod_stem
from studio.core.characters import resolve_character
from studio.core.export_manifest import (
    compute_efmi_fingerprint,
    read_export_manifest,
    write_export_manifest,
)
from studio.core.official_sources import canonical_package_path
from studio.core.official_sources import find_official_character_source
from studio.core.settings import apply_wine_environment
from studio.core.settings import load_settings
from studio.core.source_versions import source_stale_reason
from studio.deps import native_tools
from studio.deps.constants import ANIMESTUDIO_VERSION
from studio.deps.progress import emit_progress
from studio.deps.resolver import DependencyResolver
from studio.ecosystems.eff.blender_runner import _TeeTextStream
from studio.ecosystems.eff.blender_runner import blender_scripts_root
from studio.ecosystems.eff.blender_runner import default_addon_parent
from studio.ecosystems.eff.blender_runner import default_blender
from studio.ecosystems.eff.blender_runner import normalize_switch_variable
from studio.ecosystems.eff.blender_runner import parse_switch_assignments
from studio.ecosystems.eff.blender_runner import rel_or_abs
from studio.ecosystems.eff.post_export import bake_diffuse_variants
from studio.ecosystems.eff.post_export import check_install_target
from studio.ecosystems.eff.post_export import copy_mod_preview
from studio.ecosystems.eff.post_export import copy_official_skeletons
from studio.ecosystems.eff.post_export import install_exported_package
from studio.ecosystems.eff.post_export import summarize_export_health
from studio.ecosystems.eff.post_export import validate_export_audits
from studio.ecosystems.eff.source_gen import generate_eff_source
from studio.i18n import set_language
from studio.i18n import tr
from studio.paths import export_data_root_env, Work
from studio.pipeline.blender.export.entry import ttl_export_args
from studio.pipeline.blender.export.outguard import installed_roots_for
from studio.pipeline.blender.export.outguard import installed_roots_from_game
from studio.pipeline.efmi.parser import mod_parse_session
from studio.pipeline.efmi.texture_heuristics import shared_probe_dir, texture_probe_session


def resolve_adapter_settings(
    opts: dict[str, Any],
    *,
    no_body_base: bool = False,
    explicit: Mapping[str, bool] | None = None,
) -> dict[str, bool]:
    """Merge every source of adapter switches into ``{name: enabled}``.

    The more specific a source, the more it wins: an explicit
    ``--adapter NAME=...`` beats the legacy ``--no-body-base``, which beats the
    profile, which beats the default (on).  ``body_base`` may be spelled either
    as the profile's ``body_base`` key or in its ``adapters`` table; the table
    is the more specific spelling and wins when both are present.  Profile
    names that match no registered adapter are dropped.
    """
    from studio.pipeline.adapters import adapter_names, load_adapters

    load_adapters()
    adapters: dict[str, bool] = {name: True for name in adapter_names()}
    adapters['body_base'] = opts.get('body_base', True) is not False
    profiled = opts.get('adapters') or {}
    for name, enabled in profiled.items():
        if name in adapters:
            adapters[name] = bool(enabled)
    if no_body_base:
        adapters['body_base'] = False
    for name, enabled in (explicit or {}).items():
        if name in adapters:
            adapters[name] = bool(enabled)
    return adapters


def run_conversion(
    args: argparse.Namespace,
    *,
    root: Path,
    run_python_fn: Callable[..., None],
    run_blender_fn: Callable[..., None],
) -> int:
    """Execute the full EFMI -> EFF conversion pipeline for parsed CLI ``args``."""
    data_dir = export_data_root_env(args.data_root)
    probe_dir = None if args.dry_run else shared_probe_dir(data_dir)
    with texture_probe_session(probe_dir), mod_parse_session():
        return _run_conversion(args, root, run_python_fn, run_blender_fn, probe_dir, data_dir)


def _run_conversion(args: argparse.Namespace, root: Path, run_python_fn: Callable[..., None],
                    run_blender_fn: Callable[..., None], probe_dir: Path | None, data_dir: Path) -> int:
    offline_source = getattr(args, 'offline_source', False)
    if offline_source and (not args.eff or args.regenerate_source or args.install or args.game):
        raise SystemExit('--offline-source requires --eff and cannot access the game, regenerate or install')
    if args.lang and args.lang != 'system':
        os.environ['EFMI2EFF_LANG'] = args.lang
        set_language(args.lang)
    apply_wine_environment()

    mod = rel_or_abs(args.mod).resolve()
    if not mod.is_dir():
        raise SystemExit(f'mod directory not found: {mod}')

    profile, profile_path = load_mod_profile(None, mod, args.profile)
    if profile_path:
        print('[profile] loaded per-mod profile:', profile_path, flush=True)

    char_key = args.character or profile.get('character')
    if not char_key and not args.eff and not args.prefab:
        detected_id, reason = auto_detect_character(None, mod)
        if detected_id:
            char_key = detected_id
            print(f'[character] auto-detected {detected_id} ({reason})', flush=True)
    char_info = resolve_character(None, char_key) if char_key else {}

    opts: dict[str, Any] = dict(PIPELINE_DEFAULTS)
    for k in (
        'efmi_materials',
        'ttl_transparent',
        'switches',
        'color_switches',
        'lods',
        'physics',
        'ttl_material_token',
        'cloth_weight_transfer',
        'bake_shapes',
        'body_base',
        'shape_probe',
        'adapters',
    ):
        if k in char_info:
            opts[k] = char_info[k]
        if k in profile:
            opts[k] = profile[k]
    adapters = opts['adapters'] = resolve_adapter_settings(
        opts,
        no_body_base=getattr(args, 'no_body_base', False),
        explicit=getattr(args, 'adapter_switches', None) or {},
    )

    stem = mod_stem(mod)
    out = (
        rel_or_abs(args.out).resolve()
        if args.out
        else (data_dir / 'outputs' / 'exports' / (stem + '-eff')).resolve()
    )
    work = (
        rel_or_abs(args.work).resolve()
        if args.work
        else (data_dir / Work.CONVERT / stem).resolve()
    )
    reports = (
        rel_or_abs(args.reports).resolve()
        if args.reports
        else (data_dir / 'outputs' / 'reports').resolve()
    )
    logs = work / 'logs'
    if not args.dry_run:
        work.mkdir(parents=True, exist_ok=True)
        reports.mkdir(parents=True, exist_ok=True)

    force_out = bool(getattr(args, 'force_out', False))
    # Refuse an install target that must not be replaced before any export
    # work is done; the install repeats the check right before it deletes.
    installed_roots: tuple[Path, ...] = ()
    if args.install:
        install_root = rel_or_abs(args.install)
        check_install_target(out, install_root, force=force_out)
        installed_roots = installed_roots_for(install_root)

    slot_map = reports / f'{stem}-bone-slot-map.json'
    recon_blend = work / '01_reconstructed.blend'
    named_blend = work / '02_named_bones.blend'
    conversion_blend = work / '03_conversion.blend'
    physics_blend = work / '04_conversion_physics.blend'
    cloth_blend = work / '05_conversion_clothweights.blend'
    report = reports / f'{stem}-conversion-report.json'

    resolver = DependencyResolver(
        data_dir,
        interactive=not args.non_interactive,
        assume_yes=args.yes,
        allow_download=not args.no_download,
    )

    saved_settings = load_settings()

    # ``--install`` is not the only way to learn where the game keeps its
    # packages: the game directory is.  A conversion that writes into
    # ``plugin/mods`` or ``plugin/mod_library`` without ``--install`` would
    # otherwise delete an installed package like any other directory.  The
    # lookup never prompts, and an unknown game directory just protects less.
    try:
        game_dirs = resolver.resolve_game_dir(
            args.game,
            char_info.get('game') or saved_settings.get('game_dir'),
            prompt=False,
        )
    except (RuntimeError, OSError):
        game_dirs = None
    derived_roots = installed_roots_from_game(game_dirs)
    if derived_roots:
        print(
            '[outguard] installed mods folders: '
            + ', '.join(str(path) for path in derived_roots),
            flush=True,
        )
    installed_roots = tuple(dict.fromkeys((*installed_roots, *derived_roots)))

    prefab = args.prefab or char_info.get('prefab')
    if args.eff:
        eff = rel_or_abs(args.eff).resolve()
    else:
        existing_eff = (
            None
            if args.regenerate_source
            else find_official_character_source(
                data_dir,
                internal=str(char_info.get('internal') or ''),
                actor=str(char_info.get('id') or ''),
                resource_root=root,
                configured_dir=(
                    char_info.get('official_source_dir')
                    or char_info.get('official_package')
                ),
                prefab=str(prefab or ''),
            )
        )
        if existing_eff is not None:
            eff = existing_eff.resolve()
        elif char_info.get('official_package'):
            eff = Path(char_info['official_package']).resolve()
        else:
            eff = None
    if eff is None:
        if not prefab:
            raise SystemExit(
                'official .eff package is required (--eff, --character, or --prefab)'
            )
        eff = canonical_package_path(data_dir, prefab).resolve()

    needs_source = args.regenerate_source or not (eff / 'mod.ini').is_file()
    if offline_source and needs_source:
        raise SystemExit(f'Existing offline EFF source required: {eff}')
    if not needs_source:
        stale_reason = source_stale_reason(eff)
        if stale_reason:
            print(
                f'[source] WARNING official source is stale ({stale_reason}): {eff}',
                flush=True,
            )
            print(
                f'[source] current AnimeStudio is v{ANIMESTUDIO_VERSION}; '
                'rebuilding keeps the package in sync with the current toolchain',
                flush=True,
            )
            if offline_source:
                print('[source] using the supplied offline source without regeneration', flush=True)
            elif prefab:
                if args.yes or args.non_interactive:
                    regen = True
                else:
                    regen = resolver.confirm(
                        f'official source is stale ({stale_reason}); '
                        f'regenerate with AnimeStudio v{ANIMESTUDIO_VERSION}?',
                        default=True,
                    )
                if regen:
                    print('[source] auto-regenerating stale official source', flush=True)
                    args.regenerate_source = True
                    needs_source = True
                else:
                    print('[source] continuing with stale source at user request', flush=True)
            else:
                print(
                    '[source] no prefab known for this package; '
                    'cannot auto-regenerate, continuing with stale data',
                    flush=True,
                )
    if needs_source:
        if not prefab:
            raise SystemExit(
                f'official source missing at {eff}; '
                'provide --prefab or --character to generate it with AnimeStudio'
            )
        if args.dry_run:
            print('[dry-run] would generate official source:', eff, 'from', prefab)
        else:
            animestudio = resolver.resolve_animestudio(
                args.animestudio or saved_settings.get('animestudio_path')
            )
            game = resolver.resolve_game_dir(
                args.game,
                char_info.get('game') or saved_settings.get('game_dir'),
            )
            ws = (
                rel_or_abs(args.animestudio_workspace).resolve()
                if args.animestudio_workspace
                else None
            )
            generate_eff_source(
                animestudio,
                game,
                prefab,
                eff,
                work,
                logs / 'source-generation.log',
                args.dry_run,
                regenerate=args.regenerate_source,
                workspace=ws,
                resolver=resolver,
                root=root,
            )

    if args.dry_run:
        blender = (
            Path(args.blender).expanduser()
            if args.blender
            else default_blender(root)
        )
        addon_path = args.eff_addon or str(default_addon_parent())
    else:
        if args.backend == 'blender-exe':
            blender = resolver.resolve_blender(args.blender)
        else:
            blender = (
                Path(args.blender).expanduser()
                if args.blender
                else default_blender(root)
            )
        addon_path = str(resolver.resolve_eff_addon(args.eff_addon))
    if args.backend == 'blender-exe' and not blender.is_file() and not args.dry_run:
        raise SystemExit(f'Blender not found: {blender}')

    bridge = None
    if args.backend == 'blender-exe' and blender.is_file():
        bridge = pc.BlenderBridge(blender)
        if not bridge.export_capable:
            raise SystemExit(pc.export_backend_error(blender))
        if bridge.uses_wine:
            print('[deps] Blender:', bridge.describe(), flush=True)
    scripts_root = blender_scripts_root(addon_path)
    if addon_path:
        os.environ['EFF_ADDON_DIR'] = str(addon_path)
    if args.backend == 'blender-exe' and scripts_root is not None:
        os.environ['BLENDER_USER_SCRIPTS'] = str(scripts_root)

    eff_res_root = resolver.eff_resource_root()
    os.environ['EFF_RESOURCE_ROOT'] = str(eff_res_root)
    shared_tools = resolver.find_eff_native_tools()
    if shared_tools:
        print('[deps] EFF shared native tools:', shared_tools, flush=True)
        if resolver.native_tools_are_reused(shared_tools):
            os.environ.setdefault('EFF_NATIVE_TOOLS_DIR', str(shared_tools))
            print(
                '[deps] reusing shared tools from another Studio data root (EFF_NATIVE_TOOLS_DIR)',
                flush=True,
            )
    elif args.dry_run:
        print('[dry-run] would prepare EFF shared native tools in', eff_res_root)
    else:
        offline_archive = os.environ.get(native_tools.ARCHIVE_ENV, '').strip()
        if not offline_archive and not getattr(resolver, 'allow_download', True):
            raise SystemExit(
                'EFF shared native tools are required; downloads are disabled by --no-download'
            )
        if not resolver.confirm(tr('cli.prompt.shared_tools'), default=False):
            raise SystemExit('EFF shared native tools are required; download declined')
        emit_progress(
            stage='shared_tools',
            name=tr('cli.progress.prepare_shared_tools'),
            percent=-1,
        )
        installed = None
        try:
            installed = native_tools.install_native_tools(
                eff_res_root / 'tools',
                emit=emit_progress,
                name=tr('deps.progress.shared_tools_package'),
                log=lambda line: print(line, flush=True),
            )
        except native_tools.NativeToolsError as exc:
            print(
                '[deps] host-side shared-tools install failed; using the EFF_Blender installer:',
                exc,
                flush=True,
            )
        if installed is not None:
            os.environ['EFF_NATIVE_TOOLS_DIR'] = str(installed)
            print('[deps] EFF shared native tools installed:', installed, flush=True)
        else:
            run_blender_fn(
                root / 'studio' / 'pipeline' / 'blender' / 'prepare_shared_tools.py',
                [],
                logs / '00b_shared_tools.log',
                args.backend,
                blender,
                args.dry_run,
                factory=True,
                addon_path=addon_path,
            )

    resolved_profile_path: Path | None = None
    blender_profile_path: Path | None = None
    if profile and not args.dry_run:
        resolved_profile_path = work / 'resolved-profile.json'
        resolved_profile_path.write_text(
            json.dumps(profile, ensure_ascii=False, indent=2),
            encoding='utf-8',
        )
        blender_profile_path = resolved_profile_path
        if bridge is not None and bridge.uses_wine:
            blender_profile_path = bridge.copy_json_for_blender(
                resolved_profile_path,
                work / 'wine-resolved-profile.json',
            )

    emit_progress(
        stage='pipeline',
        step='slotmap',
        name=tr('cli.progress.build_bone_slot_map'),
        percent=12,
    )
    slot_map_args: list[Any] = [mod, eff, slot_map]
    if probe_dir:
        slot_map_args.extend(['--probe-dir', probe_dir])
    if resolved_profile_path is not None:
        slot_map_args.extend(['--profile', resolved_profile_path])
    if adapters:
        slot_map_args.extend(['--adapters', json.dumps(adapters)])
    slot_map_script = root / 'studio' / 'pipeline' / 'blender' / 'bone_slots.py'
    if args.dry_run:
        run_python_fn(
            slot_map_script,
            slot_map_args,
            logs / '00_slotmap.log',
            args.dry_run,
        )
    else:
        import contextlib
        import logging
        import sys as _sys
        from studio.pipeline.blender import bone_slots as _bone_slots

        slot_log = logs / '00_slotmap.log'
        slot_log.parent.mkdir(parents=True, exist_ok=True)
        print('+', slot_map_script, *slot_map_args, flush=True)
        old_argv = _sys.argv[:]
        root_logger = logging.getLogger()
        prev_handlers = list(root_logger.handlers)
        try:
            _sys.argv = [str(slot_map_script), *(str(x) for x in slot_map_args)]
            with slot_log.open('w', encoding='utf-8', errors='replace') as stream:
                tee = _TeeTextStream(stream, _sys.stdout)
                with contextlib.redirect_stdout(tee), contextlib.redirect_stderr(tee):
                    _bone_slots.build_bone_slot_map(
                        mod,
                        eff,
                        slot_map,
                        profile=profile or None,
                        adapter_switches=adapters or None,
                    )
        except SystemExit as exc:
            if int(exc.code or 0):
                raise RuntimeError(f'python stage failed ({exc.code}): {slot_log}') from exc
        finally:
            _sys.argv = old_argv
            root_logger.handlers[:] = prev_handlers

    blender_slot_map = slot_map
    if bridge is not None and bridge.uses_wine and not args.dry_run:
        blender_slot_map = bridge.copy_json_for_blender(
            slot_map,
            work / f'{stem}-bone-slot-map.windows.json',
        )

    physics_mode = args.physics or opts.get('physics', 'off')
    switch_overrides: dict[str, dict[str, Any]] = {}
    for src_map in (char_info.get('switch_overrides'), profile.get('switch_overrides')):
        if isinstance(src_map, dict):
            for variable, value in src_map.items():
                switch_overrides.setdefault(
                    normalize_switch_variable(variable), {}
                ).update(value or {})
    if args.switch_overrides:
        try:
            file_overrides = json.loads(
                rel_or_abs(args.switch_overrides).read_text(encoding='utf-8-sig')
            )
            for variable, value in file_overrides.items():
                switch_overrides.setdefault(
                    normalize_switch_variable(variable), {}
                ).update(value or {})
        except (OSError, ValueError, TypeError) as exc:
            raise SystemExit(f'failed to read --switch-overrides: {exc}') from exc
    for source in (
        parse_switch_assignments(args.switch_key, 'key'),
        parse_switch_assignments(args.switch_label, 'label'),
    ):
        for variable, value in source.items():
            switch_overrides.setdefault(variable, {}).update(value)
    switch_overrides_path = None
    if switch_overrides:
        switch_overrides_path = work / 'switch-overrides.json'
        if not args.dry_run:
            switch_overrides_path.write_text(
                json.dumps(switch_overrides, ensure_ascii=False, indent=2),
                encoding='utf-8',
            )

    bone_rep = reports / f'{stem}-audit-bone-sources.json'
    import_rep = reports / f'{stem}-audit-import.json'
    geom_rep = reports / f'{stem}-audit-geometry.json'

    use_fast_single_session = not args.legacy_multiprocess and physics_mode != 'inherit'
    from studio.core.texture_optimizer import TIER_MAX_DIM, normalize_tier

    run_tex_opt = bool(getattr(args, 'optimize_textures', False) or opts.get('optimize_textures'))
    tex_tier = normalize_tier(getattr(args, 'texture_tier', None) or opts.get('texture_tier') or opts.get('textureTier'))
    cutout_limit = int(getattr(args, 'cutout_max_dim', 0) or opts.get('cutout_max_dim') or 0)
    # The earlier Cutout bake must not silently defeat a fidelity preset.
    if run_tex_opt and not cutout_limit and not TIER_MAX_DIM[tex_tier]:
        cutout_limit = -1
    material_highlight_policy = str(
        getattr(args, 'material_highlight_policy', None)
        or opts.get('material_highlight_policy')
        or opts.get('materialHighlightPolicy')
        or 'auto'
    ).strip().lower()
    if material_highlight_policy not in ('auto', 'original', 'neutral', 'fabric'):
        material_highlight_policy = 'auto'

    fail_on_broken_draws = bool(
        getattr(args, 'fail_on_broken_draws', False)
        or opts.get('fail_on_broken_draws')
        or opts.get('skip_broken_draws') is False
    )

    diffuse_manifest = None
    if not args.dry_run:
        color_switches_enabled = (
            not args.no_colors
            and not args.no_switches
            and opts.get('switches', True)
            and opts.get('color_switches', True)
        )
        diffuse_manifest = bake_diffuse_variants(
            mod,
            work,
            unconditional_only=not color_switches_enabled,
            profile=profile or None,
            adapter_switches=adapters or None,
        )

    if use_fast_single_session:
        emit_progress(
            stage='pipeline',
            step='reconstruct',
            name=tr('cli.progress.fast_single_session'),
            percent=22,
        )
        fast_cfg = {
            'diffuse_manifest': str(diffuse_manifest) if diffuse_manifest else None,
            'mod': str(mod),
            'eff': str(eff),
            'slot_map': str(blender_slot_map),
            'out': str(out),
            'work': str(work),
            'reports': str(reports),
            'stem': stem,
            'export_report': str(report),
            'official_blend_cache': str(
                rel_or_abs(args.official_blend_cache).resolve()
                if args.official_blend_cache
                else (data_dir / Work.BLENDS).resolve()
            ),
            'lods': args.lods or opts.get('lods', '0,1,2,3'),
            'efmi_materials': bool(opts.get('efmi_materials', True)),
            'ttl_transparent': bool(
                not args.no_ttl
                and (opts.get('ttl_transparent', True) or args.ttl_material_token)
            ),
            'ttl_material_token': (
                args.ttl_material_token or opts.get('ttl_material_token') or ''
            ),
            'efmi_switches': bool(opts.get('switches', True) and not args.no_switches),
            'generate_studio_panel': not args.no_studio_panel,
            'cutout_mode': str(
                getattr(args, 'cutout_mode', None) or opts.get('cutout_mode') or 'auto'
            ),
            'cutout_max_dim': cutout_limit,
            'material_highlight_policy': material_highlight_policy,
            'color_switches': bool(
                not args.no_colors and opts.get('color_switches', True) is not False
            ),
            'switch_overrides_path': (
                str(switch_overrides_path) if switch_overrides_path is not None else ''
            ),
            'audit': bool(args.audit),
            'keep_blends': bool(args.keep_blends),
            'bake_shapes': bool(
                getattr(args, 'bake_shapes', False) or opts.get('bake_shapes')
            ),
            'body_base': bool(adapters['body_base']),
            'force_out': force_out,
            'installed_roots': [str(path) for path in installed_roots],
            'adapters': adapters,
            'profile': profile or {},
            'profile_path': str(blender_profile_path) if blender_profile_path is not None else '',
            'shape_probe': bool(
                getattr(args, 'shape_probe', False) or opts.get('shape_probe')
            ),
            'dissolve_transitions': bool(
                getattr(args, 'dissolve_transitions', False)
            ),
            'synthesize_rain_controls': bool(
                getattr(args, 'synthesize_rain_controls', False)
            ),
            'fail_on_broken_draws': fail_on_broken_draws,
            'bone_audit_report': str(bone_rep),
            'import_audit_report': str(import_rep),
            'geom_audit_report': str(geom_rep),
        }
        fast_cfg_path = work / 'fast-job.json'
        if not args.dry_run:
            if bridge is not None and bridge.uses_wine:
                bridge.write_job_file(fast_cfg_path, fast_cfg)
            else:
                fast_cfg_path.write_text(
                    json.dumps(fast_cfg, ensure_ascii=False, indent=2),
                    encoding='utf-8',
                )
        from studio.pipeline.efmi.shader_prefetch import prefetch_shaders

        fast_args = [fast_cfg_path, '--probe-dir', probe_dir] if probe_dir else [fast_cfg_path]
        analyze = bool(probe_dir and (adapters.get('effect_diagnostics') or adapters.get('zenkashiki_overlay')))
        with prefetch_shaders(mod, enabled=analyze) as analysis_file:
            if analysis_file:
                fast_args.extend(['--shader-analysis', analysis_file])
            run_blender_fn(
                root / 'studio' / 'pipeline' / 'blender' / 'fast_pipeline.py',
                fast_args,
                logs / '01_fast_pipeline.log',
                args.backend,
                blender,
                args.dry_run,
                addon_path=addon_path,
                bridge=bridge,
            )
    else:
        emit_progress(
            stage='pipeline',
            step='reconstruct',
            name=tr('cli.progress.reconstruct_geometry'),
            percent=28,
        )
        recon_args: list[Any] = [
            mod,
            recon_blend,
            work / 'texture-previews',
            reports / f'{stem}-reconstruct.json',
        ]
        if diffuse_manifest:
            recon_args.append(diffuse_manifest)
        recon_args.extend(['--adapters', json.dumps(adapters)])
        if fail_on_broken_draws:
            recon_args.append('--fail-on-broken-draws')
        run_blender_fn(
            root / 'studio' / 'pipeline' / 'blender' / 'reconstruct.py',
            recon_args,
            logs / '01_reconstruct.log',
            args.backend,
            blender,
            args.dry_run,
            factory=True,
            addon_path=addon_path,
        )

        emit_progress(
            stage='pipeline',
            step='bones',
            name=tr('cli.progress.write_bone_metadata'),
            percent=44,
        )
        run_blender_fn(
            root / 'studio' / 'pipeline' / 'blender' / 'bone_names.py',
            [blender_slot_map, named_blend],
            logs / '02_bones.log',
            args.backend,
            blender,
            args.dry_run,
            blend=recon_blend,
            addon_path=addon_path,
        )

        emit_progress(
            stage='pipeline',
            step='attach',
            name=tr('cli.progress.attach_official_skeleton'),
            percent=60,
        )
        run_blender_fn(
            root / 'studio' / 'pipeline' / 'blender' / 'official_attach.py',
            [eff, blender_slot_map, reports / f'{stem}-attach.json', conversion_blend],
            logs / '03_attach.log',
            args.backend,
            blender,
            args.dry_run,
            blend=named_blend,
            addon_path=addon_path,
        )

        export_blend = conversion_blend
        if physics_mode == 'inherit':
            emit_progress(
                stage='pipeline',
                step='physics',
                name=tr('cli.progress.inherit_physics'),
                percent=72,
            )
            components_json = eff / 'physics' / 'components.json'
            run_blender_fn(
                root / 'studio' / 'pipeline' / 'blender' / 'physics.py',
                [components_json, physics_blend],
                logs / '04_physics.log',
                args.backend,
                blender,
                args.dry_run,
                blend=conversion_blend,
                addon_path=addon_path,
            )
            export_blend = physics_blend
            cloth_rules = opts.get('cloth_weight_transfer') or []
            if cloth_rules:
                rules_json = work / 'cloth-weight-rules.json'
                if not args.dry_run:
                    rules_json.write_text(
                        json.dumps({'rules': cloth_rules}, ensure_ascii=False, indent=2),
                        encoding='utf-8',
                    )
                run_blender_fn(
                    root / 'studio' / 'pipeline' / 'blender' / 'cloth_weights.py',
                    [rules_json, cloth_blend, reports / f'{stem}-cloth-weights.json'],
                    logs / '04b_clothweights.log',
                    args.backend,
                    blender,
                    args.dry_run,
                    blend=physics_blend,
                    addon_path=addon_path,
                )
                export_blend = cloth_blend

        export_args: list[Any] = [
            blender_slot_map,
            out,
            '--report',
            report,
            '--lods',
            args.lods or opts.get('lods', '0,1,2,3'),
        ]
        if opts.get('efmi_materials', True):
            export_args.append('--efmi-materials')
        export_args.extend(ttl_export_args(
            not args.no_ttl
            and (opts.get('ttl_transparent', True) or args.ttl_material_token),
            args.ttl_material_token or opts.get('ttl_material_token') or '',
        ))
        if opts.get('switches', True) and not args.no_switches:
            export_args.append('--efmi-switches')
        if args.no_studio_panel:
            export_args.append('--no-studio-panel')
        eff_cutout_mode = str(
            getattr(args, 'cutout_mode', None) or opts.get('cutout_mode') or 'auto'
        )
        if eff_cutout_mode in ('pixel', 'geometry'):
            export_args.extend(['--cutout-mode', eff_cutout_mode])
        if cutout_limit:
            export_args.extend(['--cutout-max-dim', str(cutout_limit)])
        if material_highlight_policy != 'auto':
            export_args.extend(['--material-highlight-policy', material_highlight_policy])
        if args.no_colors or opts.get('color_switches', True) is False:
            export_args.append('--no-color-switches')
        if switch_overrides_path is not None:
            export_args.extend(['--switch-overrides', switch_overrides_path])
        if bool(getattr(args, 'bake_shapes', False) or opts.get('bake_shapes')):
            export_args.append('--bake-shapes')
        if not adapters['body_base']:
            export_args.append('--no-body-base')
        export_args.extend(['--adapters', json.dumps(adapters)])
        if force_out:
            export_args.append('--force-out')
        for installed_root in installed_roots:
            export_args.extend(['--installed-root', str(installed_root)])
        if getattr(args, 'shape_probe', False) or opts.get('shape_probe'):
            export_args.append('--shape-probe')
        if getattr(args, 'dissolve_transitions', False):
            export_args.append('--dissolve-transitions')
        if getattr(args, 'synthesize_rain_controls', False):
            export_args.append('--synthesize-rain-controls')

        emit_progress(
            stage='pipeline',
            step='export',
            name=tr('cli.progress.export_eff_package'),
            percent=84,
        )
        run_blender_fn(
            root / 'studio' / 'pipeline' / 'blender' / 'export' / 'entry.py',
            export_args,
            logs / '05_export.log',
            args.backend,
            blender,
            args.dry_run,
            blend=export_blend,
            addon_path=addon_path,
        )

        if args.audit and not args.dry_run:
            emit_progress(
                stage='pipeline',
                step='audit',
                name=tr('cli.progress.run_blender_audits'),
                percent=90,
            )
            run_blender_fn(
                root / 'studio' / 'pipeline' / 'blender' / 'audits' / 'exported_bone_sources.py',
                [blender_slot_map, out, bone_rep],
                logs / '06a_audit_bones.log',
                args.backend,
                blender,
                args.dry_run,
                blend=export_blend,
                addon_path=addon_path,
            )
            run_blender_fn(
                root / 'studio' / 'pipeline' / 'blender' / 'audits' / 'verify_import.py',
                [out, import_rep],
                logs / '06b_audit_import.log',
                args.backend,
                blender,
                args.dry_run,
                addon_path=addon_path,
            )
            run_blender_fn(
                root / 'studio' / 'pipeline' / 'blender' / 'audits' / 'import_geometry.py',
                [out, geom_rep],
                logs / '06c_audit_geometry.log',
                args.backend,
                blender,
                args.dry_run,
                addon_path=addon_path,
            )

    if not args.dry_run:
        collapse_specs: list[tuple[str, float]] = []

        def _add_collapse_spec(spec: object) -> None:
            if isinstance(spec, (tuple, list)) and len(spec) == 2:
                label, raw_value = str(spec[0]), spec[1]
            else:
                label, separator, raw_value = str(spec).rpartition('=')
                if not separator or not label.strip():
                    print(
                        f'[collapse] ignoring invalid switch spec: {spec}',
                        flush=True,
                    )
                    return
            try:
                collapse_specs.append((label.strip(), float(raw_value)))
            except (TypeError, ValueError):
                print(f'[collapse] ignoring invalid switch value: {spec}', flush=True)

        raw_collapse = opts.get('collapse_switches')
        if isinstance(raw_collapse, dict):
            for label, value in raw_collapse.items():
                _add_collapse_spec((label, value))
        elif isinstance(raw_collapse, (list, tuple)):
            for item in raw_collapse:
                _add_collapse_spec(item)
        for spec in getattr(args, 'collapse_switch', None) or []:
            _add_collapse_spec(spec)
        if collapse_specs:
            from studio.pipeline.efmi.switch_collapse import collapse_switch_variable
            for label, value in collapse_specs:
                frozen = int(value) if float(value).is_integer() else value
                raw_drops = opts.get('collapse_drop_parts') or ()
                if isinstance(raw_drops, str):
                    raw_drops = (raw_drops,)
                drop_parts = tuple(str(item) for item in raw_drops) + tuple(
                    getattr(args, 'drop_part', None) or ()
                )
                collapse_reports = collapse_switch_variable(
                    out, label, frozen, drop_parts=drop_parts
                )
                if not collapse_reports:
                    print(
                        f'[collapse] switch {label!r} not found; package unchanged',
                        flush=True,
                    )
                    continue
                collapse_report = collapse_reports[0]
                print(
                    f"[collapse] {collapse_report['switch']}={frozen}: removed "
                    f"{collapse_report['removed_parts']} parts, "
                    f"{collapse_report['removed_resources']} resources; "
                    f"{collapse_report['remaining_parts']} parts remain",
                    flush=True,
                )
        copy_mod_preview(mod, out, dry=False)
        if eff is not None:
            copied_skeletons = copy_official_skeletons(eff, out, dry=False)
            if copied_skeletons:
                print(f'[EXPORT] copied official skeletons: {copied_skeletons}', flush=True)
        tex_cap = int(getattr(args, 'max_texture_size', 0) or 0)
        texopt_result: dict[str, Any] | None = None
        texopt_label = ''
        texopt_policy = 'auto'
        texopt_compress = True
        if run_tex_opt:
            texopt_label = tex_tier
            explicit_policy = str(getattr(args, 'texture_mips', None) or '').strip().lower()
            if explicit_policy in ('auto', 'keep', 'full'):
                texopt_policy = explicit_policy
            elif getattr(args, 'no_texture_mips', False) or opts.get('texture_generate_mips') is False:
                texopt_policy = 'keep'
            elif opts.get('texture_generate_mips') is True:
                texopt_policy = 'full'
            compress_rgba = not bool(
                getattr(args, 'no_texture_compress', False)
                or opts.get('texture_compress_rgba') is False
            )
            texopt_compress = bool(compress_rgba)
            emit_progress(
                stage='pipeline',
                step='export',
                name=tr('cli.progress.optimize_textures', label=tex_tier),
                percent=90,
            )
            from studio.ecosystems.eff.atlas_repacker import optimize_package_textures

            try:
                texopt_result = optimize_package_textures(
                    out,
                    mode=tex_tier,
                    mip_policy=texopt_policy,
                    max_dim=TIER_MAX_DIM[tex_tier],
                    compress_rgba=compress_rgba,
                    backup=False,
                    explicit_source=eff,
                    data_root=data_dir,
                    resource_root=root,
                )
            except (OSError, ValueError, RuntimeError) as exc:
                # Never deploy a package with an unresolved installation journal.
                if (out / '.studio-tex-journal').exists():
                    raise
                texopt_result = {'validation': 'NOT_APPLIED', 'skipReasons': [str(exc)]}
                print(f'[texopt] texture optimization skipped ({exc})', flush=True)
            if isinstance(texopt_result, dict):
                print(
                    f"[texopt] tier={tex_tier} mips={texopt_policy} "
                    f"repacked={int(texopt_result.get('repackedTextures') or 0)} "
                    f"optimized={int(texopt_result.get('optimized') or 0)} "
                    f"saved={float(texopt_result.get('savedMb') or 0.0):.1f}MB "
                    f"skipReasons={len(texopt_result.get('skipReasons') or ())}",
                    flush=True,
                )
                for rejected in (texopt_result.get('audit') or {}).get('rejectedGroups', []):
                    print(f"[texopt] {rejected['groupId']} kept original: {rejected['reason']}", flush=True)
                validation = texopt_result.get('validation')
                if validation:
                    print(f'[texopt] validation: {validation}', flush=True)
        elif tex_cap != 0:
            half_step = tex_cap < 0
            label = (
                tr('cli.progress.smart_half_step')
                if half_step
                else f'≤{tex_cap}px BC7'
            )
            emit_progress(
                stage='pipeline',
                step='export',
                name=tr('cli.progress.optimize_textures', label=label),
                percent=91,
            )
            from studio.core.texture_optimizer import optimize_eff_packages
            opt_res = optimize_eff_packages(
                data_dir,
                [out],
                tier=None,
                max_dim=0 if half_step else tex_cap,
                mip_policy='keep',
                compress_rgba=True,
                half_step=half_step,
                backup=False,
            )
            print(
                f"[texopt] optimized={opt_res['optimized']} "
                f"saved={opt_res['saved_mb']}MB "
                f"({opt_res['before_mb']}MB -> {opt_res['after_mb']}MB)",
                flush=True,
            )
        if bool(getattr(args, 'auto_lod', False) or opts.get('auto_lod')):
            auto_lod_preset = str(
                getattr(args, 'auto_lod_preset', None)
                or opts.get('auto_lod_preset')
                or 'quality'
            )
            raw_lods = str(args.lods or opts.get('lods', '0,1,2,3'))
            lod_targets = [
                int(x.strip())
                for x in raw_lods.split(',')
                if x.strip().isdigit() and int(x.strip()) > 0
            ] or [1, 2, 3]
            emit_progress(
                stage='pipeline',
                step='export',
                name=f'Generating LOD {lod_targets} ({auto_lod_preset})...',
                percent=93,
            )
            from studio.ecosystems.eff.lod_generator import generate_package_lods
            lod_res = generate_package_lods(
                out,
                levels=lod_targets,
                preset=auto_lod_preset,
                protect_face=not bool(
                    getattr(args, 'auto_lod_no_protect_face', False)
                    or opts.get('auto_lod_protect_face') is False
                ),
                protect_hair=not bool(
                    getattr(args, 'auto_lod_no_protect_hair', False)
                    or opts.get('auto_lod_protect_hair') is False
                ),
                lock_border=not bool(
                    getattr(args, 'auto_lod_no_lock_border', False)
                    or opts.get('auto_lod_lock_border') is False
                ),
                backup=False,
                source_package=eff,
                data_root=data_dir,
                resource_root=root,
            )
            print(
                f"[autolod] generated={lod_res['generatedMeshes']} "
                f"preset={auto_lod_preset} elapsed={lod_res['elapsedMs']}ms "
                f"lod0={lod_res['lod0Triangles']} tris",
                flush=True,
            )

    if not args.dry_run:
        from studio.ecosystems.eff.package_budget import package_budget
        from studio.ecosystems.eff.texture_dedupe import dedupe_texture_files

        report_data = json.loads(report.read_text(encoding='utf-8'))
        recon_report_path = reports / f'{stem}-reconstruct.json'
        if recon_report_path.is_file():
            try:
                recon_data = json.loads(recon_report_path.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                recon_data = {}
            recon_failures = recon_data.get('reconstruction_failures')
            if isinstance(recon_failures, list) and recon_failures:
                report_data['reconstruction_failures'] = recon_failures
            recon_gaps = recon_data.get('actionable_gaps')
            if isinstance(recon_gaps, dict) and recon_gaps.get('has_gaps'):
                merged_gaps = dict(report_data.get('actionable_gaps') or {})
                merged_gaps['has_gaps'] = True
                if recon_gaps.get('reconstruction_failures'):
                    merged_gaps['reconstruction_failures'] = recon_gaps['reconstruction_failures']
                if recon_gaps.get('buffer_layouts'):
                    merged_gaps['buffer_layouts'] = recon_gaps['buffer_layouts']
                counts = dict(merged_gaps.get('summary_counts') or {})
                counts.update(recon_gaps.get('summary_counts') or {})
                merged_gaps['summary_counts'] = counts
                report_data['actionable_gaps'] = merged_gaps
        if isinstance(texopt_result, dict):
            report_data['texture_optimization'] = {
                'tier': str(texopt_result.get('mode') or texopt_label),
                'mipPolicy': str(texopt_result.get('mipPolicy') or texopt_policy),
                'maxDim': int(texopt_result.get('maxDim') or TIER_MAX_DIM.get(texopt_label, 0)),
                'compressRgba': bool(texopt_compress),
                'optimized': int(texopt_result.get('optimized') or 0),
                'repackedTextures': int(texopt_result.get('repackedTextures') or 0),
                'repackedMeshes': int(texopt_result.get('repackedMeshes') or 0),
                'savedMb': float(texopt_result.get('savedMb') or 0.0),
                'skipReasons': list(texopt_result.get('skipReasons') or ()),
                'skippedReasons': texopt_result.get('skippedReasons') or {},
                'changedPaths': list(texopt_result.get('changedPaths') or ()),
                'audit': texopt_result.get('audit'),
                'validation': texopt_result.get('validation'),
            }
        if texopt_label != 'original':
            dedupe = dedupe_texture_files(out, apply=True)
            report_data['texture_dedupe'] = dedupe

    if args.audit and not args.dry_run:
        validate_export_audits(
            mod, out, bone_rep, import_rep, geom_rep,
            materials_enabled=bool(opts.get('efmi_materials', True)),
        )

    if not args.dry_run:
        # Collect EFMI source provenance, optional raw archive retention, and
        # preserve existing imported_at / preview when reconverting over an installed mod.
        source_meta_in: dict[str, Any] = {}
        raw_smeta = str(getattr(args, 'source_meta', '') or '').strip()
        if raw_smeta:
            try:
                parsed_sm = json.loads(raw_smeta)
                if isinstance(parsed_sm, dict):
                    source_meta_in = parsed_sm
            except ValueError:
                source_meta_in = {}

        staged_origin = ''
        is_staged_mod = False
        for probe_dir in (mod, mod.parent, mod.parent.parent):
            marker = probe_dir / '.studio-staged'
            if marker.is_file():
                is_staged_mod = True
                try:
                    staged_origin = marker.read_text(encoding='utf-8', errors='ignore').strip()
                except OSError:
                    staged_origin = ''
                break

        fp = compute_efmi_fingerprint(mod)
        gb_mod_id = int(source_meta_in.get('gb_mod_id') or 0)
        gb_file_id = int(source_meta_in.get('gb_file_id') or 0)
        archive_id = str(source_meta_in.get('archive_id') or '').strip()
        origin_path = str(source_meta_in.get('origin_path') or staged_origin or '').strip()

        if not archive_id and origin_path:
            orig_p = Path(origin_path)
            if orig_p.is_file() and orig_p.suffix.lower() in ('.zip', '.7z', '.rar'):
                try:
                    from studio.core.mod_library.source_archive import archive_efmi_source_file
                    archived = archive_efmi_source_file(
                        data_dir,
                        orig_p,
                        mod_name=mod.name,
                        fingerprint=fp,
                        gb_mod_id=gb_mod_id,
                        gb_file_id=gb_file_id,
                        settings=saved_settings,
                    )
                    if archived and archived.get('id'):
                        archive_id = str(archived['id'])
                except OSError:
                    pass

        source_info: dict[str, Any] = {
            'efmi_name': mod.name,
            'efmi_fingerprint': fp,
            'origin': (
                'gamebanana'
                if gb_mod_id
                else ('dropped_archive' if is_staged_mod else 'local_dir')
            ),
        }
        if not is_staged_mod:
            source_info['efmi_path'] = str(mod.resolve())
        elif origin_path and not Path(origin_path).is_file():
            source_info['efmi_path'] = origin_path
        if archive_id:
            source_info['archive_id'] = archive_id
        if gb_mod_id:
            source_info['gb_mod_id'] = gb_mod_id
            source_info['gb_url'] = f'https://gamebanana.com/mods/{gb_mod_id}'
        if gb_file_id:
            source_info['gb_file_id'] = gb_file_id

        convert_options: dict[str, Any] = {
            'lods': str(args.lods or '0,1,2,3'),
            'switches': not bool(args.no_switches),
            'colors': not bool(args.no_colors),
            'ttl': not bool(args.no_ttl),
            'physics': str(args.physics or 'off'),
            'materialHighlightPolicy': str(getattr(args, 'material_highlight_policy', 'auto') or 'auto'),
            'generateStudioPanel': not bool(getattr(args, 'no_studio_panel', False)),
            'optimizeTextures': bool(getattr(args, 'optimize_textures', False)),
            'textureTier': texopt_label,
            'textureMipPolicy': texopt_policy,
            'textureCompressRgba': bool(texopt_compress),
            'autoLod': bool(getattr(args, 'auto_lod', False)),
            'autoLodPreset': str(getattr(args, 'auto_lod_preset', 'quality') or 'quality'),
        }
        if getattr(args, 'drop_part', None):
            convert_options['dropParts'] = list(args.drop_part)
        if getattr(args, 'cutout_mode', None):
            convert_options['cutoutMode'] = str(args.cutout_mode)

        features: list[str] = []
        if str(args.physics or 'off') == 'inherit':
            features.append('physics')
        if bool(getattr(args, 'auto_lod', False)):
            features.append('auto_lod')
        if bool(getattr(args, 'optimize_textures', False)):
            features.append('texopt')
        if report_data.get('switches') or report_data.get('switch_count'):
            features.append('switches')
        if report_data.get('modular_packages') or report_data.get('is_modular'):
            features.append('modular')

        preserved_imported_at = ''
        if args.install:
            existing_target = rel_or_abs(args.install).resolve() / out.name
            if existing_target.is_dir():
                prev_mf = read_export_manifest(existing_target)
                if isinstance(prev_mf, dict):
                    preserved_imported_at = str(prev_mf.get('imported_at') or prev_mf.get('exported_at') or '')
                # Preserve existing custom preview image if the fresh export lacks one.
                if not any((out / f'preview{ext}').is_file() for ext in ('.jpg', '.jpeg', '.png', '.webp')):
                    for ext in ('.jpg', '.jpeg', '.png', '.webp'):
                        old_prev = existing_target / f'preview{ext}'
                        if old_prev.is_file():
                            try:
                                shutil.copy2(old_prev, out / old_prev.name)
                            except OSError:
                                pass
                            break

        health_snap: dict[str, Any] | None = None
        try:
            health_snap = summarize_export_health(out, logs)
            if health_snap.get('switches'):
                features.append('switches')
            if health_snap.get('physics'):
                features.append('physics')
        except OSError:
            health_snap = None

        try:
            write_export_manifest(
                out,
                character=str(char_info.get('id') or char_key or ''),
                source_eff=eff,
                pipeline='fast' if use_fast_single_session else 'legacy',
                imported_at=preserved_imported_at,
                source_info=source_info,
                convert_options=convert_options,
                features=features,
                health=health_snap,
            )
        except OSError as exc:
            print('[export] WARNING failed to write export manifest:', exc, flush=True)
        report_data['package_budget'] = package_budget(out, detailed=True)
        from studio.pipeline.efmi.parser import parse_mod
        from studio.pipeline.texture_parity import check_texture_parity
        try:
            report_data['texture_parity'] = check_texture_parity(
                mod,
                out,
                parse_mod(
                    mod,
                    profile=profile or None,
                    adapter_switches=adapters or None,
                    copy=False,
                ),
                report_data,
            )
        except Exception as exc:  # A diagnostic cannot invalidate a completed export.
            report_data['texture_parity'] = {'status': 'skip', 'reason': str(exc)[:240]}
            print('[export] texture parity unavailable:', exc, flush=True)
        report.write_text(json.dumps(report_data, ensure_ascii=False, indent=2), encoding='utf-8')


    if getattr(args, 'emit_dissolve_logic_pack', False) and not args.dry_run:
        from studio.pipeline.efmi.ini_rules import build_logic_dissolve_ini
        pack_dir = out.parent / f'{out.name}-logic-dissolve'
        pack_dir.mkdir(parents=True, exist_ok=True)
        (pack_dir / 'mod.ini').write_text(
            build_logic_dissolve_ini(mod_id=f'{out.name}_dissolve'),
            encoding='utf-8',
        )
        print(f'[dissolve-logic-pack] {pack_dir}', flush=True)

    final_out = out
    if args.install:
        final_out = install_exported_package(
            out,
            rel_or_abs(args.install),
            keep_out_copy=bool(args.out),
            dry=args.dry_run,
            force=force_out,
        )
        if not args.dry_run and final_out.is_dir():
            try:
                from studio.core.mod_library.meta_store import record_mod_import
                record_mod_import(
                    data_dir,
                    'eff',
                    final_out,
                    origin='gamebanana' if gb_mod_id else 'converted',
                    gb_mod_id=gb_mod_id,
                    gb_file_id=gb_file_id,
                )
            except OSError:
                pass
    emit_progress(
        stage='pipeline',
        step='done',
        name=tr('cli.progress.conversion_complete'),
        percent=100,
    )
    if not args.dry_run and final_out.is_dir():
        try:
            health = summarize_export_health(final_out, logs)
            print(
                'HEALTH',
                json.dumps(health, ensure_ascii=False, separators=(',', ':')),
                flush=True,
            )
        except OSError:
            pass
    print('DONE', final_out)
    print('WORK', work)
    print('LOGS', logs)
    print('REPORTS', reports)
    return 0
