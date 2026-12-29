"""EFF mod library service helpers shared by ecosystems and RPC handlers.

Centralizes the mutation lock, plugin directory resolution, HiDPI thumbnail
generation, and dynamic-root-enriched library scanning so domain adapters in
``studio.ecosystems`` never import from ``studio.server``.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
import os
from pathlib import Path
import stat as stat_mod
import threading
from typing import Any

from studio.core.mod_library.scanner import scan_eff_library as scan_raw_eff_library
from studio.core.mod_profiles import compute_character_conflicts
from studio.paths import Work

# Serialize all library mutations: they move directories around and a
# concurrent scan+delete could otherwise race.
# The EFMI RPC and its standalone lifecycle helpers share the same lock.
LIBRARY_MUTATION_LOCK = threading.RLock()


def resolve_plugin_dir(ctx: Any, params: dict[str, Any] | None = None) -> Path:
    """Resolve ``<game_dir>/plugin`` from explicit params, settings, or auto-detection."""
    explicit = (params or {}).get('gameDir') if isinstance(params, dict) else None
    game_dir = explicit or ctx.settings().get('game_dir')
    if not game_dir:
        try:
            from studio.deps.resolver import DependencyResolver
            probe = DependencyResolver(
                ctx.data_root,
                interactive=False,
                assume_yes=False,
                allow_download=False,
            ).probe_all()
            detected = probe.get('game_dir') or {}
            if detected.get('ok') and detected.get('path'):
                game_dir = detected['path']
        except (OSError, RuntimeError, ValueError):
            pass
    if not game_dir:
        raise ValueError('game directory is not configured; set settings.game_dir first')
    plugin = (Path(str(game_dir)) / 'plugin').resolve()
    if not plugin.is_dir():
        raise FileNotFoundError(f'plugin directory not found: {plugin}')
    return plugin


def thumbnail_for(ctx: Any, src: Path) -> Path | None:
    """Return a cached 720px HiDPI JPEG thumbnail for ``src``."""
    try:
        from PIL import Image, ImageOps
    except ImportError:
        return None
    cache_dir = ctx.data_root / Work.THUMBNAILS
    cache_dir.mkdir(parents=True, exist_ok=True)
    try:
        stat = src.stat()
    except OSError:
        return None
    digest = hashlib.md5(str(src).encode('utf-8'), usedforsecurity=False).hexdigest()[:16]
    key = f'{digest}_{int(stat.st_mtime)}_{stat.st_size}_720.jpg'
    dest = cache_dir / key
    if dest.is_file():
        return dest
    try:
        with Image.open(src) as opened:
            img = ImageOps.exif_transpose(opened)
            img.thumbnail((720, 720), Image.Resampling.LANCZOS)
            img.convert('RGB').save(dest, 'JPEG', quality=90, optimize=True)
        return dest
    except (OSError, ValueError):
        return None


def scan_eff_library(ctx: Any, params: dict[str, Any] | None = None) -> dict[str, Any]:
    """Scan the EFF mod library and populate ``studiofs`` thumbnail/root references."""
    plugin = resolve_plugin_dir(ctx, params)
    force = bool((params or {}).get('force')) if isinstance(params, dict) else False
    data_root = getattr(ctx, 'data_root', None)
    result = scan_raw_eff_library(ctx.resource_root, plugin, force=force, data_root=data_root)
    plugin_root = ctx.register_dynamic_root('game-plugin', plugin)
    cache_dir = ctx.data_root / Work.THUMBNAILS
    existing_thumbs: set[str] = set()
    try:
        with os.scandir(cache_dir) as it:
            for dent in it:
                if dent.is_file(follow_symlinks=False):
                    existing_thumbs.add(dent.name)
    except OSError:
        pass

    thumbs: dict[str, Path | None] = {}
    valid_previews: set[str] = set()
    missing_sources: list[Path] = []
    missing_seen: set[str] = set()
    for entry in result['entries']:
        preview = entry.get('preview_path') or ''
        if not preview:
            continue
        try:
            st = os.stat(preview)
        except OSError:
            continue
        if not stat_mod.S_ISREG(st.st_mode):
            continue
        valid_previews.add(preview)
        digest = hashlib.md5(preview.encode('utf-8'), usedforsecurity=False).hexdigest()[:16]
        key = f'{digest}_{int(st.st_mtime)}_{st.st_size}_720.jpg'
        if key in existing_thumbs:
            thumbs[preview] = cache_dir / key
        elif preview not in missing_seen:
            missing_seen.add(preview)
            missing_sources.append(Path(preview))

    if missing_sources:
        with ThreadPoolExecutor(max_workers=6) as pool:
            for src_path, thumb in zip(
                missing_sources,
                pool.map(lambda s: thumbnail_for(ctx, s), missing_sources),
            ):
                thumbs[str(src_path)] = thumb

    # Register after missing_sources runs so a freshly created cache_dir exists.
    cache_root = ctx.register_dynamic_root('thumbnails', cache_dir)

    plugin_str = str(plugin)
    plugin_prefix = os.path.normcase(plugin_str) + os.sep
    prefix_len = len(plugin_prefix)
    for entry in result['entries']:
        preview = entry.pop('preview_path', '') or ''
        entry['preview'] = None
        entry['previewFull'] = None
        if preview and preview in valid_previews:
            full_ref = None
            if plugin_root:
                if not entry.get('is_junction') and os.path.normcase(preview).startswith(plugin_prefix):
                    rel = preview[prefix_len:].replace('\\', '/')
                    full_ref = {'rootId': plugin_root, 'relativePath': rel}
                else:
                    try:
                        rel = Path(preview).resolve().relative_to(plugin).as_posix()
                        full_ref = {'rootId': plugin_root, 'relativePath': rel}
                    except ValueError:
                        pass
            entry['previewFull'] = full_ref
            thumb = thumbs.get(preview)
            if thumb and cache_root:
                entry['preview'] = {'rootId': cache_root, 'relativePath': thumb.name}
            elif full_ref:
                entry['preview'] = full_ref
    result['pluginRootId'] = plugin_root
    result['conflicts'] = compute_character_conflicts(
        result.get('entries') or [],
        id_key='folder_name',
        active_key='active',
        char_key='char_display',
    )
    return result
