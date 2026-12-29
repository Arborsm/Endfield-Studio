"""Command-line argv builder for EFMI -> EFF conversion jobs."""
from __future__ import annotations

from pathlib import Path
import json
import sys
from typing import Any


def resolve_convert_cli_command(ctx: Any) -> list[str]:
    """Return the interpreter/executable prefix for invoking ``studio.cli.convert``."""
    if getattr(sys, 'frozen', False):
        exe_dir = Path(sys.executable).resolve().parent
        for name in (
            'efmi2eff-cli.exe',
            'efmi-converter-cli.exe',
            'efmi2eff-cli',
            'efmi-converter-cli',
        ):
            candidate = exe_dir / name
            if candidate.is_file():
                return [str(candidate)]
    return [sys.executable, str(ctx.resource_root / 'studio' / 'cli' / 'convert.py')]


_TIER_ALIASES = {'lossless': 'strict', 'tight4k': '4k'}
_TIERS = ('smart', 'strict', '4k', '2k', '1k', 'original')


def _texture_tier(value: Any) -> str:
    """Return the canonical six-tier id, accepting legacy lossless/tight4k ids."""
    raw = str(value or '').strip().lower()
    raw = _TIER_ALIASES.get(raw, raw)
    return raw if raw in _TIERS else 'smart'


def _texture_mip_policy(opts: dict[str, Any]) -> str:
    """Return the mip policy, migrating the legacy ``textureGenerateMips`` boolean."""
    raw = str(opts.get('textureMipPolicy') or '').strip().lower()
    if raw in ('auto', 'keep', 'full'):
        return raw
    legacy = opts.get('textureGenerateMips')
    if isinstance(legacy, bool):
        return 'full' if legacy else 'keep'
    return 'auto'


_MATERIAL_HIGHLIGHT_POLICIES = ('auto', 'original', 'neutral', 'fabric')


def _material_highlight_policy(opts: dict[str, Any]) -> str:
    """Return the EFF material highlight policy; unknown values fall back to auto."""
    raw = str(opts.get('materialHighlightPolicy') or '').strip().lower()
    return raw if raw in _MATERIAL_HIGHLIGHT_POLICIES else 'auto'


def build_convert_command(ctx: Any, opts: dict[str, Any]) -> list[str]:
    """Build the EFMI -> EFF conversion CLI command from structured options."""
    mod_dir = str(opts.get('modDir') or '').strip()
    if not mod_dir:
        raise ValueError('efmi.convert requires "modDir"')
    cmd = [
        *resolve_convert_cli_command(ctx),
        '--mod',
        mod_dir,
        '--lods',
        str(opts.get('lods') or '0,1,2,3'),
        '--yes',
        '--non-interactive',
    ]
    if opts.get('character'):
        cmd += ['--character', str(opts['character'])]
    if opts.get('eff'):
        cmd += ['--eff', str(opts['eff'])]
    for key in ('out', 'work', 'reports'):
        if opts.get(key):
            cmd += [f'--{key}', str(opts[key])]
    if opts.get('offlineSource'):
        cmd.append('--offline-source')
    install_dir = str(opts.get('installDir') or '').strip()
    if install_dir:
        cmd += ['--install', install_dir]
    settings = ctx.settings()
    blender = opts.get('blender') or settings.get('blender_path')
    game = opts.get('game') or settings.get('game_dir')
    if blender:
        cmd += ['--blender', str(blender)]
    if game:
        cmd += ['--game', str(game)]
    animestudio = opts.get('animestudio') or settings.get('animestudio_path')
    eff_addon = opts.get('eff_addon') or settings.get('eff_addon_path')
    if animestudio:
        cmd += ['--animestudio', str(animestudio)]
    if eff_addon:
        cmd += ['--eff-addon', str(eff_addon)]
    if opts.get('switches') is False:
        cmd.append('--no-switches')
    if opts.get('generateStudioPanel') is False:
        cmd.append('--no-studio-panel')
    cutout_mode = str(opts.get('cutoutMode') or '').strip().lower()
    if cutout_mode in ('pixel', 'geometry'):
        cmd += ['--cutout-mode', cutout_mode]
    cutout_max_dim = opts.get('cutoutMaxDim')
    if isinstance(cutout_max_dim, int) and not isinstance(cutout_max_dim, bool) and cutout_max_dim != 0:
        cmd += ['--cutout-max-dim', str(cutout_max_dim)]
    material_policy = _material_highlight_policy(opts)
    if material_policy != 'auto':
        cmd += ['--material-highlight-policy', material_policy]
    if opts.get('bakeShapes'):
        cmd.append('--bake-shapes')
    if opts.get('shapeProbe'):
        cmd.append('--shape-probe')
    if opts.get('bodyBase') is False:
        cmd.append('--no-body-base')
    # ``adapters`` maps a post-export adapter name to on/off.  Only real
    # booleans are accepted: anything else is a bug in the caller, not a value
    # to guess at.  Sorted so the command line is stable for tests and logs.
    adapters = opts.get('adapters')
    if adapters is not None and not isinstance(adapters, dict):
        raise ValueError('adapters must be an object mapping adapter names to booleans')
    for name in sorted(adapters or {}):
        enabled = adapters[name]
        if not isinstance(enabled, bool):
            raise ValueError(f'adapter {name!r} must be true or false, got {enabled!r}')
        cmd += ['--adapter', f'{name}={"on" if enabled else "off"}']
    if opts.get('colors') is False:
        cmd.append('--no-colors')
    if opts.get('ttl') is False:
        cmd.append('--no-ttl')
    ttl_token = str(opts.get('ttlMaterialToken') or '').strip()
    if ttl_token:
        cmd += ['--ttl-material-token', ttl_token]
    if str(opts.get('physics') or 'off') == 'inherit':
        cmd += ['--physics', 'inherit']
    if opts.get('regenerateSource'):
        cmd.append('--regenerate-source')
    backend = str(opts.get('backend') or '').strip()
    if backend in ('blender-exe', 'bpy-module') and backend != 'blender-exe':
        cmd += ['--backend', backend]
    if opts.get('legacyMultiprocess'):
        cmd.append('--legacy-multiprocess')
    if opts.get('keepBlends'):
        cmd.append('--keep-blends')
    if opts.get('forceOut'):
        cmd.append('--force-out')
    for item in (opts.get('dropParts') or []):
        glob_str = str(item or '').strip()
        if glob_str:
            cmd += ['--drop-part', glob_str]
    for item in (opts.get('collapseSwitches') or []):
        spec = str(item or '').strip()
        if spec:
            cmd += ['--collapse-switch', spec]
    for item in (opts.get('switchKeys') or []):
        spec = str(item or '').strip()
        if spec:
            cmd += ['--switch-key', spec]
    for item in (opts.get('switchLabels') or []):
        spec = str(item or '').strip()
        if spec:
            cmd += ['--switch-label', spec]
    if opts.get('audit'):
        cmd.append('--audit')
    if opts.get('failOnBrokenDraws') or opts.get('skipBrokenDraws') is False:
        cmd.append('--fail-on-broken-draws')
    max_tex = int(opts.get('maxTextureSize') or 0)
    if opts.get('optimizeTextures'):
        cmd.append('--optimize-textures')
        tex_tier = _texture_tier(opts.get('textureTier'))
        if tex_tier != 'smart':
            cmd += ['--texture-tier', tex_tier]
        mip_policy = _texture_mip_policy(opts)
        if mip_policy != 'auto':
            cmd += ['--texture-mips', mip_policy]
        if opts.get('textureCompressRgba') is False:
            cmd.append('--no-texture-compress')
    elif max_tex != 0:
        cmd += ['--max-texture-size', str(max_tex)]
    if opts.get('autoLod'):
        cmd.append('--auto-lod')
        preset = str(opts.get('autoLodPreset') or 'quality').strip()
        if preset in ('quality', 'balanced', 'performance') and preset != 'quality':
            cmd += ['--auto-lod-preset', preset]
        if opts.get('autoLodProtectFace') is False:
            cmd.append('--auto-lod-no-protect-face')
        if opts.get('autoLodProtectHair') is False:
            cmd.append('--auto-lod-no-protect-hair')
        if opts.get('autoLodLockBorder') is False:
            cmd.append('--auto-lod-no-lock-border')
    if opts.get('allowDownload') is False:
        cmd.append('--no-download')
    if opts.get('profile'):
        cmd += ['--profile', str(opts['profile'])]
    source_meta: dict[str, Any] = {}
    if opts.get('sourceArchiveId'):
        source_meta['archive_id'] = str(opts['sourceArchiveId'])
    if opts.get('sourceOriginPath'):
        source_meta['origin_path'] = str(opts['sourceOriginPath'])
    if opts.get('sourceGbModId'):
        try:
            source_meta['gb_mod_id'] = int(opts['sourceGbModId'])
        except (TypeError, ValueError):
            pass
    if opts.get('sourceGbFileId'):
        try:
            source_meta['gb_file_id'] = int(opts['sourceGbFileId'])
        except (TypeError, ValueError):
            pass
    if source_meta:
        cmd += ['--source-meta', json.dumps(source_meta, ensure_ascii=False, separators=(',', ':'))]
    if opts.get('dryRun'):
        cmd.append('--dry-run')
    return cmd
