"""Dependency-manager command line interface."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess

from studio import platform_compat as pc
from studio.deps import native_tools
from studio.deps.constants import (
    EFF_ADDON_INI_SCRIPT_VERSION,
    EFF_MIN_NATIVE_TOOLS_VERSION,
)
from studio.deps.index import run_index_update_streamed
from studio.deps.progress import emit_progress, ensure_utf8_stdio
from studio.deps.resolver import DependencyResolver
from studio.core.settings import apply_wine_environment, load_settings
from studio.i18n import tr
from studio.paths import app_root, export_data_root_env, resolve_deps_dir, Work


def cli_main(argv: list[str] | None = None) -> int:
    """Probe or install Studio toolchain dependencies from CLI flags."""
    ensure_utf8_stdio()
    ap = argparse.ArgumentParser(description='Probe or install converter dependencies with structured progress')
    ap.add_argument('--action', required=True, choices=[
        'probe', 'install-all', 'install-blender', 'install-addon', 'update-addon',
        'install-animestudio', 'update-animestudio',
        'install-shared-tools', 'download-index', 'update-index', 'import-index', 'generate-source',
        'install-eff-runtime', 'uninstall-eff-runtime',
        'install-switcher', 'uninstall-switcher',
        'install-bem-tools', 'update-bem-tools',
        'install-xxmi', 'uninstall-xxmi',
        'install-be-runtime',
        'install-wine-dotnet', 'install-host-dotnet',
    ])
    ap.add_argument('--components', help='Comma-separated sequential actions for --action install-all')
    ap.add_argument('--game', help='Arknights Endfield game directory')
    ap.add_argument('--blender', help='Explicit Blender 5.2 path')
    ap.add_argument('--eff-addon', help='Explicit EFF_Blender addon path')
    ap.add_argument('--animestudio', help='Explicit AnimeStudio path')
    ap.add_argument('--wine-prefix', help='Explicit Wine prefix path for install-wine-dotnet')
    ap.add_argument('--index-file', help='Local .effindex.gz archive path for import-index')
    ap.add_argument('--prefab', help=argparse.SUPPRESS)
    ap.add_argument('--target', help=argparse.SUPPRESS)
    ap.add_argument('--regenerate', action='store_true', help=argparse.SUPPRESS)
    ap.add_argument('--yes', action='store_true')
    ap.add_argument('--data-root', help=argparse.SUPPRESS)
    args = ap.parse_args(argv)

    root = export_data_root_env(getattr(args, 'data_root', None))
    apply_wine_environment()
    res_root = app_root()
    resolver = DependencyResolver(
        root,
        interactive=not args.yes,
        assume_yes=args.yes,
        allow_download=True,
        resource_root=app_root(),
    )
    saved_settings = load_settings()

    def saved_path(key: str) -> str | None:
        value = str(saved_settings.get(key) or '').strip()
        return value or None

    # Command-line arguments win; per-dependency custom paths persisted by the
    # Studio GUI are the fallback. This keeps frozen CLI probing/installation
    # consistent with the dependency page instead of reinstalling custom tools.
    game_arg = args.game or saved_path('game_dir')
    blender_arg = args.blender or saved_path('blender_path')
    eff_addon_arg = args.eff_addon or saved_path('eff_addon_path')
    animestudio_arg = args.animestudio or saved_path('animestudio_path')
    xxmi_arg = saved_path('xxmi_launcher_path')
    bem_dir_arg = saved_path('bem_dir')
    be_launcher_arg = saved_path('be_launcher_path')

    if args.action == 'probe':
        print(json.dumps(resolver.probe_all(
            explicit_game=game_arg,
            explicit_blender=blender_arg,
            explicit_addon=eff_addon_arg,
            explicit_animestudio=animestudio_arg,
            explicit_xxmi=xxmi_arg,
            explicit_bem_dir=bem_dir_arg,
            explicit_be_launcher=be_launcher_arg,
        ), ensure_ascii=False, indent=2))
        return 0
    if args.action == 'install-all':
        raw_steps = [s.strip() for s in str(args.components or '').split(',') if s.strip()]
        steps = raw_steps or ['install-blender', 'install-addon', 'install-animestudio', 'install-shared-tools']
        total_steps = len(steps)
        for idx, step_action in enumerate(steps, 1):
            if step_action in ('probe', 'install-all'):
                continue
            emit_progress(
                stage='install_all',
                name=f'[{idx}/{total_steps}] {step_action}',
                percent=int(((idx - 1) / max(1, total_steps)) * 100),
            )
            step_argv = ['--action', step_action]
            if args.yes:
                step_argv.append('--yes')
            if game_arg:
                step_argv += ['--game', game_arg]
            if blender_arg:
                step_argv += ['--blender', blender_arg]
            if eff_addon_arg:
                step_argv += ['--eff-addon', eff_addon_arg]
            if animestudio_arg:
                step_argv += ['--animestudio', animestudio_arg]
            if args.index_file:
                step_argv += ['--index-file', args.index_file]
            if getattr(args, 'data_root', None):
                step_argv += ['--data-root', args.data_root]
            rc = cli_main(step_argv)
            if rc:
                return rc
        emit_progress(stage='install_all', name='All requested dependencies ready', percent=100)
        return 0
    if args.action == 'install-blender':
        path = resolver.resolve_blender(blender_arg)
        print('READY blender', path, flush=True)
        return 0
    if args.action == 'install-addon':
        path = resolver.resolve_eff_addon(eff_addon_arg)
        print('READY eff_addon', path, flush=True)
        return 0
    if args.action == 'update-addon':
        path, tag = resolver.update_eff_addon()
        print('READY eff_addon', tag, path, flush=True)
        return 0
    if args.action == 'install-animestudio':
        path = resolver.resolve_animestudio(animestudio_arg)
        print('READY animestudio', path, flush=True)
        return 0
    if args.action == 'update-animestudio':
        path, tag = resolver.update_animestudio()
        print('READY animestudio', tag, path, flush=True)
        return 0
    if args.action == 'install-shared-tools':
        blender = resolver.resolve_blender(blender_arg)
        addon_parent = resolver.resolve_eff_addon(eff_addon_arg)
        os.environ['BLENDER_USER_SCRIPTS'] = str(addon_parent.parent if addon_parent.name.lower() == 'addons' else addon_parent)
        eff_root = resolver.eff_resource_root()
        os.environ['EFF_RESOURCE_ROOT'] = str(eff_root)
        # A nativepack that another Studio data root already downloaded is used
        # as-is when it already supports the INI script version and framework
        # release floor of the pinned addon; older packs are upgraded into our
        # active tools_root so exports succeed. A pack whose version cannot be
        # determined is used as-is: it is not known to be too old, and
        # re-downloading is not justified by it.
        existing = resolver.find_eff_native_tools()
        existing_version = native_tools.script_version(existing)
        existing_release = native_tools.installed_release(existing.parent) if existing else ''
        if (
            existing is not None
            and resolver.native_tools_are_reused(existing)
            and (existing_version is None or existing_version >= EFF_ADDON_INI_SCRIPT_VERSION)
            and not native_tools.release_is_older_than(existing_release, EFF_MIN_NATIVE_TOOLS_VERSION)
        ):
            if existing_version is None:
                print(f'[deps] shared native tools INI version unknown; using {existing}', flush=True)
            os.environ['EFF_NATIVE_TOOLS_DIR'] = str(existing)
            print(f'[deps] reusing shared native tools from {existing}', flush=True)
            emit_progress(
                stage='shared_tools',
                name=tr('deps.progress.shared_tools_reused'),
                name_key='deps.progress.shared_tools_reused',
                params={'path': str(existing)},
                percent=100,
            )
            print('READY shared_tools', existing, flush=True)
            return 0
        emit_progress(stage='shared_tools', name=tr('deps.progress.preparing_shared_tools'), percent=-1)
        tools_root = eff_root / 'tools'
        native_tools.cleanup_staging(tools_root)
        try:
            installed = native_tools.install_native_tools(
                tools_root,
                emit=emit_progress,
                name=tr('deps.progress.shared_tools_package'),
                log=lambda line: print(line, flush=True),
            )
        except native_tools.NativeToolsError as exc:
            installed = None
            print(f'[deps] host-side shared-tools install failed ({exc}); trying the EFF_Blender installer', flush=True)
        if installed is not None:
            emit_progress(stage='shared_tools', name=tr('deps.progress.shared_tools_ready'), percent=100)
            print('READY shared_tools', installed, flush=True)
            return 0
        # Fallback: the addon installs the package itself inside Blender. It has
        # no resume and no progress, so watch its staging archive for a percentage.
        bridge = pc.BlenderBridge(blender)
        if not bridge.export_capable:
            raise SystemExit(pc.export_backend_error(blender))
        cmd, child_env = bridge.command(
            res_root / 'studio' / 'pipeline' / 'blender' / 'prepare_shared_tools.py', [], factory=True, cwd=root,
        )
        with native_tools.DownloadProgress(
            tools_root,
            emit_progress,
            name=tr('deps.progress.shared_tools_package'),
            on_stall=lambda: print(
                f'[deps] {tr("deps.warnings.shared_tools_download_stalled")}', flush=True,
            ),
        ):
            cp = subprocess.run(cmd, cwd=root, env=child_env)
        if cp.returncode:
            raise SystemExit(cp.returncode)
        native_tools.cleanup_staging(tools_root)
        # Blender can exit zero even when the addon's Python script failed.
        installed = resolver.find_eff_native_tools()
        if installed is None:
            raise SystemExit('EFF Shared Native Tools: no nativepack found after Blender installation')
        emit_progress(stage='shared_tools', name=tr('deps.progress.shared_tools_ready'), percent=100)
        print('READY shared_tools', installed, flush=True)
        return 0
    if args.action == 'generate-source':
        if not args.prefab or not args.target:
            raise SystemExit('generate-source requires --prefab and --target')
        from studio.ecosystems.eff.source_gen import generate_eff_source

        work = root / Work.SOURCE_JOB
        log = root / Work.SOURCE_LOGS / 'official-source-generate.log'
        workspace = (resolve_deps_dir(root) / 'animestudio-workspace').resolve()
        generated = generate_eff_source(
            None,
            None,
            str(args.prefab),
            Path(args.target).expanduser(),
            work,
            log,
            regenerate=bool(args.regenerate),
            workspace=workspace,
            resolver=resolver,
            root=res_root,
        )
        print('READY official_source', generated, flush=True)
        return 0
    if args.action == 'download-index':
        animestudio = resolver.resolve_animestudio(animestudio_arg)
        game = resolver.resolve_game_dir(game_arg)
        ws = (resolve_deps_dir(root) / 'animestudio-workspace').resolve()
        ws.mkdir(parents=True, exist_ok=True)
        emit_progress(stage='index', name=tr('deps.progress.query_prebuilt_index'), percent=-1)
        dl = resolver.download_prebuilt_eff_index()
        if not dl:
            raise SystemExit(tr('deps.errors.no_prebuilt_index'))
        archive, version = dl
        emit_progress(stage='index', name=tr('deps.progress.importing_prebuilt_index', version=version), percent=-1)
        import_cmd, import_env = pc.tool_command(
            animestudio, ['--import-eff-index', game, ws, archive], cwd=root, needs_display=True,
        )
        cp = subprocess.run(
            import_cmd,
            cwd=root, env=import_env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace',
        )
        if cp.stdout:
            print(cp.stdout, end='', flush=True)
        if cp.returncode:
            if 'does not match the installed game content' in (cp.stdout or ''):
                print(tr('deps.warnings.prebuilt_index_mismatch'), flush=True)
                rc = run_index_update_streamed(animestudio, game, ws, root)
                if rc:
                    raise SystemExit(rc)
            else:
                raise SystemExit(cp.returncode)
        emit_progress(stage='index', name=tr('deps.progress.index_ready'), percent=100)
        print('READY eff_index', ws / 'index' / 'endfield_assets.eidx', flush=True)
        return 0
    if args.action == 'import-index':
        if not args.index_file or not Path(args.index_file).is_file():
            raise SystemExit(tr('deps.errors.invalid_index_package'))
        animestudio = resolver.resolve_animestudio(animestudio_arg)
        game = resolver.resolve_game_dir(game_arg)
        ws = (resolve_deps_dir(root) / 'animestudio-workspace').resolve()
        ws.mkdir(parents=True, exist_ok=True)
        emit_progress(stage='index', name=tr('deps.progress.importing_local_index', name=Path(args.index_file).name), percent=-1)
        import_cmd, import_env = pc.tool_command(
            animestudio, ['--import-eff-index', game, ws, Path(args.index_file).resolve()], cwd=root, needs_display=True,
        )
        cp = subprocess.run(
            import_cmd,
            cwd=root, env=import_env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace',
        )
        if cp.stdout:
            print(cp.stdout, end='', flush=True)
        if cp.returncode:
            raise SystemExit(cp.returncode)
        emit_progress(stage='index', name=tr('deps.progress.local_index_imported'), percent=100)
        print('READY eff_index', ws / 'index' / 'endfield_assets.eidx', flush=True)
        return 0
    if args.action == 'update-index':
        animestudio = resolver.resolve_animestudio(animestudio_arg)
        game = resolver.resolve_game_dir(game_arg)
        ws = (resolve_deps_dir(root) / 'animestudio-workspace').resolve()
        ws.mkdir(parents=True, exist_ok=True)
        idx_file = ws / 'index' / 'endfield_assets.eidx'
        rc = run_index_update_streamed(animestudio, game, ws, root)
        if rc:
            raise SystemExit(rc)
        emit_progress(stage='index', name=tr('deps.progress.index_updated'), percent=100)
        print('READY eff_index', idx_file, flush=True)
        return 0
    if args.action == 'install-eff-runtime':
        dst, tag = resolver.install_eff_runtime(game_arg)
        print('READY eff_runtime', tag, dst, flush=True)
        return 0
    if args.action == 'uninstall-eff-runtime':
        resolver.uninstall_eff_runtime(game_arg)
        print('UNINSTALLED eff_runtime', flush=True)
        return 0
    if args.action == 'install-switcher':
        dst = resolver.install_eff_switcher(game_arg)
        print('READY eff_switcher', dst, flush=True)
        return 0
    if args.action == 'uninstall-switcher':
        resolver.uninstall_eff_switcher(game_arg)
        print('UNINSTALLED eff_switcher', flush=True)
        return 0
    if args.action in ('install-bem-tools', 'update-bem-tools'):
        dst, tag = resolver.install_bem_tools()
        print('READY bem_tools', tag, dst, flush=True)
        return 0
    if args.action == 'install-xxmi':
        dst, tag = resolver.install_xxmi_launcher()
        print('READY xxmi_launcher', tag, dst, flush=True)
        return 0
    if args.action == 'uninstall-xxmi':
        resolver.uninstall_xxmi_launcher()
        print('UNINSTALLED xxmi_launcher', flush=True)
        return 0
    if args.action == 'install-be-runtime':
        dst, tag = resolver.install_be_runtime()
        print('READY be_runtime', tag, dst, flush=True)
        return 0
    if args.action == 'install-wine-dotnet':
        wine_prefix_arg = args.wine_prefix or saved_path('wine_prefix')
        dst, version = resolver.install_wine_dotnet10(wine_prefix_arg)
        print('READY wine_dotnet', version, dst, flush=True)
        return 0
    if args.action == 'install-host-dotnet':
        dst, version = resolver.install_host_dotnet10()
        print('READY host_dotnet', version, dst, flush=True)
        return 0
    return 0

_cli_main = cli_main
