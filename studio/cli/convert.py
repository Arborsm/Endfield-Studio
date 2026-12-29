"""One-command EFMI/XXMI -> EFF conversion CLI entry point.

Delegates conversion orchestration, official source generation, Blender stage
execution, and post-export verification/health checks to ``studio.ecosystems.eff``
while keeping historical CLI symbols exported for compatibility.
"""
from __future__ import annotations

import argparse
import importlib
import importlib.machinery
import os
from pathlib import Path
import sys
from typing import Any

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from studio.core.characters import mod_stem  # noqa: E402
from studio.deps.progress import ensure_utf8_stdio  # noqa: E402
from studio.deps.resolver import cli_main as deps_cli_main  # noqa: E402
from studio.ecosystems.eff.blender_runner import DEFAULT_BLENDER  # noqa: E402
from studio.ecosystems.eff.blender_runner import blender_scripts_root  # noqa: E402
from studio.ecosystems.eff.blender_runner import default_addon_parent  # noqa: E402
from studio.ecosystems.eff.blender_runner import default_blender as _default_blender_impl  # noqa: E402
from studio.ecosystems.eff.blender_runner import load_bpy_with_eff  # noqa: E402
from studio.ecosystems.eff.blender_runner import normalize_switch_variable  # noqa: E402
from studio.ecosystems.eff.blender_runner import parse_switch_assignments  # noqa: E402
from studio.ecosystems.eff.blender_runner import rel_or_abs  # noqa: E402
from studio.ecosystems.eff.blender_runner import run_blender_stage  # noqa: E402
from studio.ecosystems.eff.blender_runner import run_python_stage  # noqa: E402
from studio.ecosystems.eff.orchestrator import run_conversion  # noqa: E402
from studio.ecosystems.eff.post_export import copy_mod_preview  # noqa: E402
from studio.ecosystems.eff.post_export import find_mod_preview_image  # noqa: E402
from studio.ecosystems.eff.post_export import summarize_export_health  # noqa: E402
from studio.ecosystems.eff.source_gen import INDEX_VERIFY_TTL_SECONDS  # noqa: E402
from studio.ecosystems.eff.source_gen import game_exe_fingerprint  # noqa: E402
from studio.ecosystems.eff.source_gen import generate_eff_source as _generate_eff_source_impl  # noqa: E402
from studio.ecosystems.eff.source_gen import index_recently_verified  # noqa: E402
from studio.ecosystems.eff.source_gen import record_index_verified  # noqa: E402
from studio.ecosystems.eff.source_gen import run_subprocess  # noqa: E402
from studio.ecosystems.eff.source_gen import run_windows_tool as _run_windows_tool_impl  # noqa: E402
from studio.ecosystems.eff.source_gen import run_with_index_progress as _run_with_index_progress_impl  # noqa: E402
from studio.i18n import tr  # noqa: E402
from studio.paths import app_root  # noqa: E402
from studio.version import APP_NAME  # noqa: E402
from studio.version import APP_VERSION  # noqa: E402

ROOT = app_root()
_INDEX_VERIFY_TTL_SECONDS = INDEX_VERIFY_TTL_SECONDS
_game_exe_fingerprint = game_exe_fingerprint
_index_recently_verified = index_recently_verified
_record_index_verified = record_index_verified


class _StudioDiskFirstFinder:
    """Prefer the on-disk ``studio/`` tree over PyInstaller's partial module set."""

    def find_spec(self, fullname: str, path: Any = None, target: Any = None):
        if not fullname.startswith('studio.') or path is None:
            return None
        spec = importlib.machinery.PathFinder.find_spec(fullname, path, target)
        if spec is None or not spec.origin:
            return None
        try:
            origin = Path(spec.origin).resolve()
            disk_root = (ROOT / 'studio').resolve()
        except (OSError, RuntimeError, ValueError):
            return None
        if origin.is_relative_to(disk_root):
            return spec
        return None


def _prepend_package_path(pkg: Any, disk_dir: Path) -> None:
    pkg_path = getattr(pkg, '__path__', None)
    if pkg_path is None:
        return
    disk = str(disk_dir)
    disk_key = os.path.normcase(os.path.abspath(disk))
    paths = list(pkg_path)
    if not any(os.path.normcase(os.path.abspath(str(p))) == disk_key for p in paths):
        pkg.__path__ = [disk, *paths]


def _expose_disk_studio_package() -> None:
    root_value = str(ROOT)
    if root_value not in sys.path:
        sys.path.insert(0, root_value)
    pkg = sys.modules.get('studio')
    if pkg is None:
        import studio as pkg
    disk_root = ROOT / 'studio'
    _prepend_package_path(pkg, disk_root)
    if disk_root.is_dir():
        for module_name, module in list(sys.modules.items()):
            if not module_name.startswith('studio.') or module is None:
                continue
            package_dir = disk_root.joinpath(*module_name.split('.')[1:])
            if (package_dir / '__init__.py').is_file():
                _prepend_package_path(module, package_dir)
        finder = next(
            (item for item in sys.meta_path if isinstance(item, _StudioDiskFirstFinder)),
            None,
        )
        if finder is not None:
            sys.meta_path.remove(finder)
        sys.meta_path.insert(0, finder or _StudioDiskFirstFinder())
    importlib.invalidate_caches()


def default_blender() -> Path:
    return _default_blender_impl(ROOT)


def run(cmd: list[Any], log: Path, dry: bool = False, env: dict[str, str] | None = None) -> None:
    run_subprocess(cmd, log, dry=dry, env=env, cwd=ROOT)


def run_with_index_progress(
    cmd: list[Any],
    log: Path,
    progress_file: Path,
    dry: bool = False,
) -> None:
    _run_with_index_progress_impl(cmd, log, progress_file, dry=dry, cwd=ROOT)


def run_windows_tool(
    exe: Path | str,
    args: list[Any],
    log: Path,
    dry: bool = False,
    needs_display: bool = True,
) -> None:
    _run_windows_tool_impl(exe, args, log, dry=dry, needs_display=needs_display, cwd=ROOT)


def run_python_script(script: Path, args: list[Any], log: Path, dry: bool = False) -> None:
    run_python_stage(
        script,
        args,
        log,
        dry=dry,
        root=ROOT,
        expose_disk_pkg=_expose_disk_studio_package,
    )


def run_blender_script(
    script: Path,
    args: list[Any],
    log: Path,
    backend: str,
    blender: Path,
    dry: bool = False,
    blend: Path | None = None,
    factory: bool = False,
    addon_path: str | Path | None = None,
    bridge: Any = None,
) -> None:
    run_blender_stage(
        script,
        args,
        log,
        backend,
        blender,
        dry=dry,
        blend=blend,
        factory=factory,
        addon_path=addon_path,
        bridge=bridge,
        root=ROOT,
        expose_disk_pkg=_expose_disk_studio_package,
    )


def generate_eff_source(
    animestudio: Path | str,
    game: Path | str,
    prefab: str,
    target: Path | str,
    work: Path | str,
    log: Path | str,
    dry: bool = False,
    regenerate: bool = False,
    workspace: Path | str | None = None,
    resolver: Any = None,
) -> Path:
    return _generate_eff_source_impl(
        animestudio,
        game,
        prefab,
        target,
        work,
        log,
        dry=dry,
        regenerate=regenerate,
        workspace=workspace,
        resolver=resolver,
        root=ROOT,
    )


def build_arg_parser() -> argparse.ArgumentParser:
    """Construct the CLI argument parser for ``efmi2eff-cli``."""
    ap = argparse.ArgumentParser(
        description=(
            f'{APP_NAME} v{APP_VERSION} - '
            'Convert one EFMI/XXMI mod to an EFF Format 3 package'
        )
    )
    ap.add_argument('--version', action='version', version=f'{APP_NAME} {APP_VERSION}')
    ap.add_argument(
        '--lang',
        choices=['system', 'zh-CN', 'en-US'],
        help='override UI/progress language for this run',
    )
    ap.add_argument('--data-root', help=argparse.SUPPRESS)
    ap.add_argument('--mod', required=True, help='EFMI/XXMI mod directory')
    ap.add_argument(
        '--eff',
        help='official unpacked .eff source package; generated with AnimeStudio when missing',
    )
    ap.add_argument(
        '--character',
        help='character id/alias/internal code in config/characters.json',
    )
    ap.add_argument('--offline-source', action='store_true',
                    help='use an explicit existing EFF source without game access or regeneration')
    ap.add_argument('--profile', help='per-mod override JSON')
    ap.add_argument('--out', help='output package directory')
    ap.add_argument('--work', help='intermediate work directory')
    ap.add_argument('--reports', help='report output directory (default outputs/reports)')
    ap.add_argument('--install', help='copy result into this plugin mods directory')
    ap.add_argument('--blender', help='Blender 5.2 blender.exe or portable directory')
    ap.add_argument('--backend', choices=['blender-exe', 'bpy-module'], default='blender-exe')
    ap.add_argument('--eff-addon', help='EFF_Blender addon directory or its parent addons dir')
    ap.add_argument('--animestudio', help='AnimeStudio.GUI.exe or its directory')
    ap.add_argument(
        '--animestudio-workspace',
        help='shared AnimeStudio index workspace (default dependencies/animestudio-workspace)',
    )
    ap.add_argument('--game', help='Arknights Endfield directory containing Endfield.exe')
    ap.add_argument('--prefab', help='official character prefab VFS path')
    ap.add_argument(
        '--regenerate-source',
        action='store_true',
        help='regenerate the official .eff source even when it already exists',
    )
    ap.add_argument(
        '--yes',
        action='store_true',
        help='answer yes to dependency download confirmations',
    )
    ap.add_argument(
        '--no-download',
        action='store_true',
        help='never download missing dependencies',
    )
    ap.add_argument(
        '--non-interactive',
        action='store_true',
        help='never prompt; fail when a dependency or path is missing',
    )
    ap.add_argument('--lods', help='comma separated LOD targets (default 0,1,2,3)')
    ap.add_argument(
        '--auto-lod',
        action='store_true',
        help='automatically simplify LOD1/LOD2/LOD3 meshes using meshoptimizer instead of sharing LOD0',
    )
    ap.add_argument(
        '--auto-lod-preset',
        choices=['quality', 'balanced', 'performance'],
        default='quality',
        help='target triangle budget preset for --auto-lod (default quality)',
    )
    ap.add_argument(
        '--auto-lod-no-protect-face',
        action='store_true',
        help='allow --auto-lod to simplify face/eye parts as well',
    )
    ap.add_argument(
        '--auto-lod-no-protect-hair',
        action='store_true',
        help='disable gentle hair triangle retention boost for --auto-lod',
    )
    ap.add_argument(
        '--auto-lod-no-lock-border',
        action='store_true',
        help='allow --auto-lod to collapse open UV/mesh boundary edges',
    )
    ap.add_argument(
        '--optimize-textures',
        action='store_true',
        help='run post-export UV atlas repacking and hardware texture optimization',
    )
    ap.add_argument(
        '--texture-tier',
        choices=['smart', 'strict', '4k', '2k', '1k', 'original', 'lossless', 'tight4k'],
        default='smart',
        help=(
            'target tier for --optimize-textures: smart (default, no downscale, '
            'safe BC7 + auto mips), strict (bit-preserving), 4k (balanced), '
            '2k (VRAM), 1k (extreme), original (no texture changes)'
        ),
    )
    ap.add_argument(
        '--texture-mips',
        choices=['auto', 'keep', 'full'],
        default=None,
        help=(
            'mip policy for --optimize-textures: auto (full only when the source '
            'template streams mips, default), keep (exact stored count), full'
        ),
    )
    ap.add_argument(
        '--no-texture-mips',
        action='store_true',
        help='legacy alias for --texture-mips keep',
    )
    ap.add_argument(
        '--no-texture-compress',
        action='store_true',
        help='skip compressing uncompressed RGBA textures during --optimize-textures',
    )
    ap.add_argument(
        '--ttl-material-token',
        help='explicit official transparent mesh token (auto-detected when omitted)',
    )
    ap.add_argument(
        '--no-ttl',
        action='store_true',
        help='disable automatic TTL transparent material export',
    )
    ap.add_argument('--no-switches', action='store_true')
    ap.add_argument(
        '--no-studio-panel',
        action='store_true',
        help='skip the plugin appearance panel and its artwork without disabling native controls',
    )
    ap.add_argument(
        '--cutout-mode',
        choices=('auto', 'pixel', 'geometry'),
        default='auto',
        help=(
            'cutout mask handling: auto (zero-loss geometry culling for triangle-clean '
            'masks, pixel alpha-test otherwise), pixel, or geometry (0 extra textures)'
        ),
    )
    ap.add_argument(
        '--cutout-max-dim',
        type=int,
        default=0,
        help=(
            'max edge in pixels for baked Cutout_*.dds textures: 0=auto (2048px when '
            'a base texture spawns >=4 cutout variants), >0=explicit cap, -1=original'
        ),
    )
    ap.add_argument(
        '--material-highlight-policy',
        choices=('auto', 'original', 'neutral', 'fabric'),
        default='auto',
        help=(
            'inherited high-gloss cleanup for replaced clothing: auto (only confirmed '
            'risk combinations, default), original (keep source look), neutral (remove '
            'inherited specular bands, iridescence and clearcoat, keep normal specular), '
            'fabric (also remove metallic and strong specular from plain cloth)'
        ),
    )
    ap.add_argument(
        '--force-out',
        action='store_true',
        help=(
            'replace an existing non-empty --out directory that has no export marker, '
            'an installed package in the game\'s mods/mod_library, or an existing '
            'non-empty --install target'
        ),
    )
    ap.add_argument(
        '--dissolve-transitions',
        action='store_true',
        help='emit script_version=3 mod-local spring dissolve rules for Parts',
    )
    ap.add_argument(
        '--synthesize-rain-controls',
        action='store_true',
        help='add a rain intensity control when the mod supplies a RabbitFX RainMap',
    )
    ap.add_argument(
        '--emit-dissolve-logic-pack',
        action='store_true',
        help='also write a standalone type=logic outfit-dissolve pack beside the export',
    )
    ap.add_argument(
        '--no-body-base',
        action='store_true',
        help=(
            'do not add a complement-gated official-body base Part; use when the '
            'mod already draws a full body in every switch state '
            '(same as --adapter body_base=off)'
        ),
    )
    ap.add_argument(
        '--adapter',
        action='append',
        default=[],
        metavar='NAME=on|off',
        help=(
            'switch one post-export adapter on or off; repeatable, for example '
            '--adapter body_base=off'
        ),
    )
    ap.add_argument(
        '--shape-probe',
        action='store_true',
        help=(
            'experimental: nudge shape-bearing meshes by 1 mm so EFF instantiates '
            'the author mesh and keeps the shape sliders, instead of baking them'
        ),
    )
    ap.add_argument(
        '--bake-shapes',
        action='store_true',
        help=(
            'apply each EFMI shape channel at its default weight to the mesh and '
            'drop the slider; use when the body mesh is unchanged from the game '
            'mesh so the runtime never registers the morph channels'
        ),
    )
    ap.add_argument(
        '--no-colors',
        action='store_true',
        help='disable automatic colour-variant switches detected from EFMI bindings',
    )
    ap.add_argument(
        '--collapse-switch',
        action='append',
        metavar='LABEL=VALUE',
        help=(
            'freeze one switch at VALUE, remove its unreachable parts and prune '
            'unused resources; repeatable, for example --collapse-switch T=31'
        ),
    )
    ap.add_argument(
        '--drop-part',
        action='append',
        metavar='GLOB',
        help='remove matching parts after collapsing a switch; repeatable',
    )
    ap.add_argument(
        '--audit',
        action='store_true',
        help='run full 3-script Blender audits + mod.ini key/texture checks after export',
    )
    ap.add_argument(
        '--fail-on-broken-draws',
        '--no-skip-broken-draws',
        action='store_true',
        dest='fail_on_broken_draws',
        help='abort export if any draw fails mesh reconstruction instead of skipping broken draws',
    )
    ap.add_argument('--switch-overrides', help=tr('cli.help.switch_overrides'))
    ap.add_argument(
        '--switch-key',
        action='append',
        help='override one switch key, for example $swapkey0=F4; repeatable',
    )
    ap.add_argument('--switch-label', action='append', help=tr('cli.help.switch_label'))
    ap.add_argument(
        '--physics',
        choices=['off', 'inherit'],
        help='experimental physics conversion',
    )
    ap.add_argument(
        '--max-texture-size',
        type=int,
        default=0,
        help='optional VRAM optimization: cap exported DDS textures',
    )
    ap.add_argument(
        '--keep-blends',
        action='store_true',
        help='save intermediate .blend files',
    )
    ap.add_argument(
        '--legacy-multiprocess',
        action='store_true',
        help='force legacy 7-process Blender execution instead of fast single-session pipeline',
    )
    ap.add_argument(
        '--official-blend-cache',
        help='directory for per-character cached official .blend files',
    )
    ap.add_argument(
        '--source-meta',
        default='',
        help=argparse.SUPPRESS,
    )
    ap.add_argument('--dry-run', action='store_true')
    return ap


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for ``studio.cli.convert`` and ``efmi2eff-cli``."""
    ensure_utf8_stdio()
    raw_argv = sys.argv[1:] if argv is None else list(argv)
    if raw_argv and raw_argv[0] == '--deps-action':
        return deps_cli_main(['--action', *raw_argv[1:]])
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    # A misspelled adapter name or value is a usage error: report it here, with
    # the valid names, instead of failing deep inside the conversion.
    from studio.pipeline.adapters import resolve_adapter_switches

    try:
        args.adapter_switches = resolve_adapter_switches(args.adapter or [])
    except ValueError as exc:
        parser.error(str(exc))
    return run_conversion(
        args,
        root=ROOT,
        run_python_fn=run_python_script,
        run_blender_fn=run_blender_script,
    )


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as exc:  # noqa: BLE001 - Broad catch: top-level CLI error exit
        print('ERROR', exc, file=sys.stderr)
        raise SystemExit(1) from exc
