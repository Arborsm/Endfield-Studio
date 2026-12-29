"""viewer.* methods: Format-3 package description, v-flipped textures, switches, and clips."""
from __future__ import annotations

import base64
import binascii
from collections import OrderedDict
import hashlib
import io
import json
import os
import re
import shutil
import tempfile
import threading
from pathlib import Path

from studio.paths import Work
from studio import platform_compat as pc
from studio.core.characters import list_characters
from studio.core.mod_library.service import resolve_plugin_dir, scan_eff_library
from studio.server.context import ServerContext
from studio.server.rpc import invalid_params
from studio.viewer.package_descriptor import (
    describe_package as _describe_package_impl,
)
from studio.viewer.package_descriptor import (
    extract_material_props,
    friendly_component_label,
    friendly_part_name,
    natural_key,
    norm_pkg_name,
    parse_package_ini,
    resolve_package_ini,
    resolve_toon_textures,
)
from studio.viewer.preferences import save_preferences
from studio.viewer.warfarin_clips import (
    ensure_clip_downloaded,
    get_character_deco_clip,
    get_character_face_rig,
    list_character_clips,
    motion_asset,
    motion_textures,
    resolve_character_key,
    studio_stage_asset,
)

# Backward-compatible aliases used by existing tests and scripts.
_extract_material_props = extract_material_props
_friendly_component_label = friendly_component_label
_friendly_part_name = friendly_part_name
_natural_key = natural_key
_norm_pkg_name = norm_pkg_name
_parse_package_ini = parse_package_ini
_resolve_toon_textures = resolve_toon_textures


def package_mod_id(pkg_dir: Path) -> str:
    """Declared [Mod] id for a package, falling back to the folder name."""
    ini_path = resolve_package_ini(Path(pkg_dir))
    if ini_path is not None:
        try:
            declared = parse_package_ini(ini_path).get('Mod', {}).get('id', '').strip()
        except OSError:
            declared = ''
        if declared:
            return declared
    return Path(pkg_dir).name


_BASE_DESC_CACHE_MAX = 16
_BASE_DESC_CACHE_LOCK = threading.Lock()
_BASE_DESC_CACHE: OrderedDict[
    tuple[str, int, int],
    tuple[dict, dict[str, dict | None]],
] = OrderedDict()


def _clone_base_desc(desc: dict) -> dict:
    """Shallow-clone top-level mutable containers so callers cannot poison the cache."""
    cloned = desc.copy()
    for field in ('parts', 'toonTextures', 'materialPayloads', 'materialProps', 'materials', 'textures'):
        value = desc.get(field)
        if isinstance(value, dict):
            cloned[field] = value.copy()
    return cloned


def _describe_official_base_cached(base_dir: Path) -> tuple[dict, dict[str, dict | None]]:
    """Cache official base package descriptions keyed by (resolved path, mod.ini mtime_ns, size)."""
    resolved = base_dir.resolve()
    ini_path = resolved / 'mod.ini'
    st = ini_path.stat()
    key = (str(resolved), st.st_mtime_ns, st.st_size)
    with _BASE_DESC_CACHE_LOCK:
        cached = _BASE_DESC_CACHE.get(key)
        if cached is not None:
            _BASE_DESC_CACHE.move_to_end(key)
            return _clone_base_desc(cached[0]), cached[1]
    parsed_imports: dict[str, dict | None] = {}
    desc = describe_package(resolved, parsed_imports=parsed_imports)
    with _BASE_DESC_CACHE_LOCK:
        _BASE_DESC_CACHE[key] = (_clone_base_desc(desc), parsed_imports)
        while len(_BASE_DESC_CACHE) > _BASE_DESC_CACHE_MAX:
            _BASE_DESC_CACHE.popitem(last=False)
    return desc, parsed_imports


def describe_package(
    pkg_dir: Path,
    *,
    parsed_imports: dict[str, dict | None] | None = None,
) -> dict:
    """Describe an EFF package directory, translating missing/unreadable INI errors to JsonRpcError."""
    try:
        return _describe_package_impl(pkg_dir, parsed_imports=parsed_imports)
    except FileNotFoundError as exc:
        raise invalid_params(str(exc)) from exc
    except PermissionError as exc:
        from studio.i18n import tr
        target = getattr(exc, 'filename', None) or str(pkg_dir)
        raise invalid_params(tr('viewer.errors.permission_denied', path=target)) from exc


def register(registry: dict) -> None:
    """Register ``viewer.*`` JSON-RPC handlers."""

    def viewer_describe(ctx: ServerContext, params):
        if not isinstance(params, dict):
            raise invalid_params('viewer.describe expects an object')
        raw_path = str(params.get('path') or '').strip()
        explicit_eco = str(params.get('ecosystem') or '').strip().lower()

        if raw_path:
            candidate = Path(raw_path).resolve()
            from studio.ecosystems.bem.reader import classify_bem_file
            if explicit_eco == 'bem' or (
                candidate.is_file() and classify_bem_file(candidate) in ('bem', 'bem_zip')
            ):
                from studio.ecosystems.bem.viewer import describe_bem_for_viewer
                if not candidate.is_file():
                    raise invalid_params(f'BEM package file not found: {candidate}')
                return describe_bem_for_viewer(ctx, candidate)
            if explicit_eco == 'efmi' or (
                candidate.is_dir() and resolve_package_ini(candidate) is None
            ):
                from studio.core.mod_library.efmi_scan import looks_like_efmi_character_mod
                if candidate.is_dir() and looks_like_efmi_character_mod(candidate) is not None:
                    from studio.ecosystems.efmi.viewer import describe_efmi_for_viewer
                    return describe_efmi_for_viewer(ctx, candidate)

        def _emit_progress(stage: str, detail: str = '') -> None:
            try:
                ctx.notify('viewer.progress', {'stage': stage, 'detail': detail})
            except OSError:
                pass

        if params.get('npcAssembly'):
            npc_id = str(params['npcAssembly'])
            _emit_progress('unpack', npc_id)
            from studio.viewer.npcs import export_package as export_npc_package
            pkg_dir = export_npc_package(ctx.data_root, npc_id, ctx.settings().get('game_dir'))
        elif params.get('prefab'):
            from studio.viewer.index import export_package as export_prefab_package
            pkg_dir = export_prefab_package(
                ctx.data_root,
                str(params['prefab']),
                ctx.settings().get('game_dir'),
                on_stage=_emit_progress,
            )
        elif raw_path:
            pkg_dir = Path(raw_path)
        else:
            folder = str(params.get('folder') or '')
            in_mods = bool(params.get('inMods', True))
            if not folder or '/' in folder or '\\' in folder:
                raise invalid_params('viewer.describe requires "path" or a simple "folder"')
            try:
                plugin = resolve_plugin_dir(ctx, params)
            except (FileNotFoundError, ValueError) as exc:
                raise invalid_params(str(exc)) from exc
            from studio.core.mod_library.scanner import inactive_base
            pkg_dir = (plugin/'mods' if in_mods else inactive_base(plugin, folder)) / folder
        pkg_dir = pkg_dir.resolve()
        if not pkg_dir.is_dir():
            raise invalid_params(f'package directory not found: {pkg_dir}')
        _emit_progress('describe', pkg_dir.name)
        model_imports: dict[str, dict | None] = {}
        model = describe_package(pkg_dir, parsed_imports=model_imports)
        is_official = bool(
            params.get('prefab')
            or params.get('npcAssembly')
            or pkg_dir.name.endswith('.eff')
        )
        model.setdefault('ecosystem', 'official' if is_official else 'eff')
        model.setdefault(
            'capabilities',
            {
                'animation': True,
                'expressions': True,
                'saveState': model['ecosystem'] == 'eff',
            },
        )
        actor = str(model.get('actor') or '').strip()
        source_package = str(model.get('sourcePackage') or '').strip()
        source_stem = Path(source_package).stem
        if source_stem.endswith('_postmodel'):
            source_stem = source_stem[: -len('_postmodel')]
        hops = [
            str(model.get('sourceCharacter') or '').strip().casefold(),
            str(model.get('officialInternal') or '').strip().casefold(),
            source_stem.casefold(),
        ]
        roster = list_characters(getattr(ctx, 'resource_root', None))
        char_entry = None
        for hint in hops:
            if not hint:
                continue
            char_entry = next(
                (
                    entry
                    for entry in roster
                    if hint
                    in {
                        entry['id'].casefold(),
                        entry['internal'].casefold(),
                        *(alias.casefold() for alias in entry.get('aliases', [])),
                    }
                ),
                None,
            )
            if char_entry is not None:
                break
        if char_entry is None and actor:
            wf_key = resolve_character_key(actor)
            if wf_key:
                by_internal = {entry['internal'].casefold(): entry for entry in roster}
                char_entry = by_internal.get(wf_key.casefold())
        if char_entry is not None:
            model['charId'] = char_entry['id']
            model['charDisplay'] = char_entry['display_name']
            model['officialInternal'] = char_entry['internal']
        root_id = ctx.register_dynamic_root('viewer-pkg', pkg_dir)
        cache_dir = (ctx.data_root / Work.TEXTURES).resolve()
        cache_dir.mkdir(parents=True, exist_ok=True)
        tex_cache_root_id = ctx.register_dynamic_root('viewer-texcache-v2', cache_dir)
        model['rootId'] = root_id
        model['packageDir'] = str(pkg_dir)
        model['texCacheDir'] = str(cache_dir)
        model['texCacheRootId'] = tex_cache_root_id
        model['toonTextures'] = resolve_toon_textures(
            ctx, model, parsed_imports=model_imports
        )

        actor = str(model.get('actor') or '').strip().lower()
        from studio.core.official_sources import find_official_character_source
        from studio.viewer.local_companions import attach_actor_companions
        resource_root = getattr(ctx, 'resource_root', None)
        if model['replaces'] and actor and re.fullmatch(r'[a-z0-9_]+', actor):
            base_key = str(model.get('officialInternal') or '')
            if not base_key:
                base_key = resolve_character_key(actor) or ''
            base_dir = find_official_character_source(
                ctx.data_root,
                internal=base_key,
                actor=actor,
                resource_root=resource_root,
            )
            if base_dir and base_dir != pkg_dir and (base_dir / 'mod.ini').is_file():
                model['officialBasePath'] = str(base_dir)
                base, base_imports = _describe_official_base_cached(base_dir)
                by_asset = {
                    part['sourceAsset'].casefold(): part
                    for part in base['parts'].values()
                    if part.get('sourceAsset')
                }
                inherited_materials = {}
                for key, replacement in model['replaces'].items():
                    original = by_asset.get((replacement['targetAsset'] or key).casefold(), {})
                    slots = original.get('materials', [])
                    for entry in replacement['parts']:
                        name = entry.removeprefix('Part')
                        part = model['parts'].get(name)
                        if not part or part['material']:
                            continue
                        slot = str(part.get('materialSlot') or '0')
                        if slot.isdecimal() and int(slot) < len(slots) and slots[int(slot)]:
                            inherited_materials[name] = slots[int(slot)]
                if inherited_materials:
                    model['inheritedMaterials'] = inherited_materials
                replaced = {
                    str(item['targetAsset'] or key).casefold()
                    for key, item in model['replaces'].items()
                }
                base['parts'] = {
                    name: part
                    for name, part in base['parts'].items()
                    if part.get('sourceAsset')
                    and part['sourceAsset'].casefold() not in replaced
                    and part.get('defaultVisible')
                }
                if base['parts'] or inherited_materials:
                    base.update(
                        rootId=ctx.register_dynamic_root('viewer-base', base_dir),
                        packageDir=str(base_dir),
                        texCacheDir=str(cache_dir),
                        texCacheRootId=tex_cache_root_id,
                    )
                    base['toonTextures'] = resolve_toon_textures(
                        ctx, base, parsed_imports=base_imports
                    )
                    model['baseParts'] = base
        if actor:
            attach_actor_companions(
                ctx,
                model,
                actor,
                cache_dir,
                tex_cache_root_id,
                exclude_dir=pkg_dir,
                on_stage=_emit_progress,
            )
        if not model.get('officialBasePath') and actor and re.fullmatch(r'[a-z0-9_]+', actor):
            base_key = str(model.get('officialInternal') or '')
            if not base_key:
                base_key = resolve_character_key(actor) or ''
            base_dir = find_official_character_source(
                ctx.data_root,
                internal=base_key,
                actor=actor,
                resource_root=resource_root,
            )
            if base_dir and base_dir != pkg_dir and (base_dir / 'mod.ini').is_file():
                model['officialBasePath'] = str(base_dir)
        # Strip bulky raw EFFMAT payloads from the JSON-RPC response now that
        # materialProps (including effmatTextures) and toonTextures are resolved.
        model.pop('materialPayloads', None)
        if isinstance(model.get('baseParts'), dict):
            model['baseParts'].pop('materialPayloads', None)
        for comp in model.get('companions') or ():
            if isinstance(comp, dict):
                comp.pop('materialPayloads', None)
        return model

    def viewer_texture(ctx: ServerContext, params):
        """Transcode one package DDS to a vertically-flipped cached PNG and return its fs ref."""
        if not isinstance(params, dict):
            raise invalid_params('viewer.texture expects an object')
        pkg_dir_raw = str(params.get('packageDir') or '').strip()
        rel = str(params.get('dds') or '').strip()
        if not pkg_dir_raw or not rel:
            raise invalid_params('viewer.texture requires "packageDir" and "dds"')
        max_size = int(params.get('maxSize', 2048) or 0)
        flip_y = bool(params.get('flipY', True))
        pkg_dir = Path(pkg_dir_raw).resolve()
        src = (pkg_dir / rel).resolve()
        try:
            src.relative_to(pkg_dir)
        except ValueError as exc:
            raise invalid_params('dds path escapes the package') from exc
        if not src.is_file():
            raise invalid_params(f'dds not found: {rel}')

        stat = src.stat()
        key = hashlib.md5(
            f'v2|{src}|{stat.st_size}|{int(stat.st_mtime)}|{max_size}|{int(flip_y)}'.encode(),
            usedforsecurity=False,
        ).hexdigest()[:20]
        cache_dir = (ctx.data_root / Work.TEXTURES).resolve()
        cache_dir.mkdir(parents=True, exist_ok=True)
        out = cache_dir / f'{key}.png'
        if not out.is_file():
            from studio.core.texture_optimizer import find_texconv, texconv_png_decode_format
            texconv = find_texconv(ctx.data_root)
            if not texconv:
                raise invalid_params(
                    'texconv.exe not found; install shared tools from the deps page'
                )
            with tempfile.TemporaryDirectory(dir=cache_dir) as tmp_dir:
                dec_fmt = texconv_png_decode_format(src)
                args = ['-f', dec_fmt]
                if flip_y:
                    args.append('-vflip')
                args += ['-o', tmp_dir, '-ft', 'png', '-y', str(src)]
                cp = pc.run_tool(texconv, args, timeout=120, capture=True)
                produced = Path(tmp_dir) / (src.stem + '.png')
                if cp.returncode != 0 or not produced.is_file():
                    tail = (cp.stdout or '').strip()[-160:]
                    raise invalid_params(f'texconv failed for {rel}: {tail}')
                tmp_out = cache_dir / f'{key}.{os.getpid()}.tmp.png'
                resized_ok = False
                if max_size > 0:
                    try:
                        from PIL import Image
                        with Image.open(produced) as im:
                            if max(im.size) > max_size:
                                scale = max_size / max(im.size)
                                nw = max(1, int(round(im.size[0] * scale)))
                                nh = max(1, int(round(im.size[1] * scale)))
                                im.resize((nw, nh), Image.Resampling.BILINEAR).save(tmp_out)
                                resized_ok = True
                    except ImportError:
                        pass
                if not resized_ok:
                    shutil.copyfile(produced, tmp_out)
                tmp_out.replace(out)
                try:
                    from studio.core.cache_manager import trim_viewer_tex_cache
                    trim_viewer_tex_cache(cache_dir)
                except OSError:
                    pass
        root_id = ctx.register_dynamic_root('viewer-texcache-v2', cache_dir)
        return {'rootId': root_id, 'relativePath': out.name, 'cached': True}

    def viewer_clips(ctx: ServerContext, params):
        """List animation clips for a character (offline local game assets first)."""
        if not isinstance(params, dict):
            raise invalid_params('viewer.clips expects an object')
        character = str(params.get('character') or '').strip()
        game_dir = ctx.settings().get('game_dir')
        result = None
        try:
            from studio.viewer.local_animations import list_local_character_clips
            local_res = list_local_character_clips(
                ctx.data_root,
                game_dir,
                character,
                resource_root=ctx.resource_root,
            )
            if local_res is not None and local_res.get('matched'):
                result = local_res
        except Exception as exc:  # noqa: BLE001 - Broad catch: fall back to Warfarin catalog
            ctx.log_warning(
                'viewer.clips',
                f'local animation load failed for {character!r}, falling back to Warfarin: {exc}',
            )
            result = None
        if result is None:
            result = list_character_clips(ctx.data_root, ctx.resource_root, character)
        clips_dir = result.pop('clipsDir', None)
        root_key = 'local-clips' if result.get('offline') else 'warfarin-clips'
        root_id = (
            ctx.register_dynamic_root(root_key, clips_dir)
            if clips_dir and clips_dir.is_dir()
            else None
        )
        for c in result.get('clips') or []:
            c['rootId'] = root_id
        result['rootId'] = root_id
        return result

    def viewer_fetch_clip(ctx: ServerContext, params):
        """Decode local clip GLB on demand (or download Warfarin clip fallback)."""
        if not isinstance(params, dict):
            raise invalid_params('viewer.fetchClip expects an object')
        character = str(params.get('character') or '').strip()
        clip_file = str(params.get('file') or '').strip()
        if not character or not clip_file:
            raise invalid_params('viewer.fetchClip requires "character" and "file"')
        game_dir = ctx.settings().get('game_dir')
        local_error: Exception | None = None
        is_local_id = False
        try:
            from studio.viewer.local_animations import (
                ensure_local_character_clip,
                is_local_clip_filename,
            )
            is_local_id = is_local_clip_filename(clip_file)
            local_hit = ensure_local_character_clip(
                ctx.data_root,
                game_dir,
                character,
                clip_file,
            )
            if local_hit is not None:
                dest, chr_key = local_hit
                root_id = ctx.register_dynamic_root('local-clips', dest.parent)
                return {
                    'rootId': root_id,
                    'relativePath': dest.name,
                    'file': dest.name,
                    'character': chr_key,
                    'offline': True,
                }
        except Exception as exc:  # noqa: BLE001 - Broad catch: capture local decode error
            local_error = exc
            ctx.log_warning(
                'viewer.fetchClip',
                f'local clip decode failed for {character!r}/{clip_file!r}: {exc}',
            )
        if is_local_id:
            # Never send a locally synthesized ``<name>_<sha1>.glb`` id to
            # Warfarin CDN (which would always return a misleading HTTP 404).
            if local_error is not None:
                raise invalid_params(
                    f'local clip decode failed for {clip_file}: {str(local_error)[:180]}'
                ) from local_error
            from studio.core.animestudio_runtime import is_animestudio_runtime_ready
            from studio.paths import resolve_deps_dir
            deps_dir = resolve_deps_dir(ctx.data_root)
            ready, reason = is_animestudio_runtime_ready(
                deps_dir / 'animestudio',
                deps_dir=deps_dir,
                resource_root=ctx.resource_root,
            )
            detail = reason or 'local game directory or clip record unavailable'
            raise invalid_params(f'local clip unavailable for {clip_file}: {detail}')
        chr_key = resolve_character_key(character) or character
        try:
            dest = ensure_clip_downloaded(
                ctx.data_root,
                ctx.resource_root,
                chr_key,
                clip_file,
            )
        except Exception as exc:  # noqa: BLE001 - Broad catch: convert fetch error to RPC error
            raise invalid_params(f'failed to fetch clip {clip_file}: {str(exc)[:140]}') from exc
        root_id = ctx.register_dynamic_root('warfarin-clips', dest.parent)
        return {
            'rootId': root_id,
            'relativePath': dest.name,
            'file': dest.name,
            'character': chr_key,
        }

    def viewer_motion_asset(ctx: ServerContext, params):
        try:
            path = motion_asset(ctx.data_root, params['kind'], params['file'])
        except (ValueError, KeyError, TypeError) as exc:
            raise invalid_params(str(exc)) from exc
        refs = {}
        if params['kind'] in ('props', 'effects', 'models'):
            for uri, tex in motion_textures(ctx.data_root, path).items():
                refs[uri] = {
                    'rootId': ctx.register_dynamic_root('warfarin-motion', tex.parent),
                    'relativePath': tex.name,
                }
        return {
            'rootId': ctx.register_dynamic_root('warfarin-motion', path.parent),
            'relativePath': path.name,
            'dependencies': refs,
        }

    def viewer_potential(ctx: ServerContext, params):
        from studio.viewer.potential import potential_emitters
        emitters, directory = potential_emitters(
            ctx.data_root,
            str(params.get('character') or ''),
        )
        root = ctx.register_dynamic_root('warfarin-potential', directory) if directory else None
        return {'rootId': root, 'emitters': emitters}

    def viewer_stage(ctx: ServerContext, params):
        del params
        path = studio_stage_asset(ctx.data_root)
        if path is None:
            return None
        return {
            'rootId': ctx.register_dynamic_root('warfarin-stage', path.parent),
            'relativePath': path.name,
        }

    def viewer_deco_clip(ctx: ServerContext, params):
        """Resolve/cache the companion animation paired with one character clip."""
        if not isinstance(params, dict):
            raise invalid_params('viewer.decoClip expects an object')
        character = str(params.get('character') or '').strip()
        clip_file = str(params.get('file') or '').strip()
        if not character or not clip_file:
            raise invalid_params('viewer.decoClip requires "character" and "file"')
        game_dir = ctx.settings().get('game_dir')
        try:
            from studio.viewer.local_animations import get_local_character_deco_clip

            local_deco = get_local_character_deco_clip(
                ctx.data_root,
                game_dir,
                character,
                clip_file,
            )
            if local_deco is not None:
                clips_dir = local_deco.pop('clipsDir', None)
                local_clip = local_deco.get('clip')
                if isinstance(local_clip, dict) and clips_dir:
                    local_clip['rootId'] = ctx.register_dynamic_root('local-clips', clips_dir)
                return local_deco
        except Exception as exc:  # noqa: BLE001 - Broad catch: fall back to Warfarin deco clip
            ctx.log_warning(
                'viewer.decoClip',
                f'local deco clip decode failed for {character!r}/{clip_file!r}, '
                f'falling back to Warfarin: {exc}',
            )
        result = get_character_deco_clip(
            ctx.data_root,
            ctx.resource_root,
            character,
            clip_file,
        )
        clip = result.get('clip')
        if isinstance(clip, dict) and clip.get('file'):
            chr_key = str(
                result.get('matched') or resolve_character_key(character) or character
            )
            try:
                dest = ensure_clip_downloaded(
                    ctx.data_root,
                    ctx.resource_root,
                    chr_key,
                    str(clip['file']),
                )
                root_id = ctx.register_dynamic_root('warfarin-clips', dest.parent)
                clip['rootId'] = root_id
                clip['relativePath'] = dest.name
                clip['downloaded'] = True
            except Exception as exc:  # noqa: BLE001 - Broad catch: attach clip fetch error
                clip['error'] = str(exc)[:140]
                clip['downloaded'] = False
        return result

    def viewer_save_state(ctx: ServerContext, params):
        """Persist viewer variable state to the package's state.ini."""
        del ctx
        if not isinstance(params, dict):
            raise invalid_params('viewer.saveState expects an object')
        pkg_raw = str(params.get('packageDir') or '').strip()
        variables = params.get('variables')
        if not pkg_raw or not isinstance(variables, dict):
            raise invalid_params('viewer.saveState requires "packageDir" and "variables"')
        pkg_dir = Path(pkg_raw).resolve()
        if resolve_package_ini(pkg_dir) is None:
            raise invalid_params(f'mod.ini not found in {pkg_dir}')
        state_path = pkg_dir / 'state.ini'
        try:
            save_preferences(state_path, package_mod_id(pkg_dir), variables)
        except (ValueError, OverflowError) as exc:
            raise invalid_params(str(exc)) from exc
        return {'ok': True, 'path': str(state_path), 'count': len(variables)}

    def viewer_save_preview(ctx: ServerContext, params):
        """Save a 4:3 JPEG cover image (preview.jpg) into a mod folder."""
        if not isinstance(params, dict):
            raise invalid_params('viewer.savePreview expects an object')
        pkg_raw = str(params.get('packageDir') or '').strip()
        data_url = str(params.get('dataUrl') or '').strip()
        if not pkg_raw or not data_url:
            raise invalid_params('viewer.savePreview requires "packageDir" and "dataUrl"')
        target_path = Path(pkg_raw).resolve()
        pkg_dir = target_path.parent if target_path.is_file() else target_path
        if not pkg_dir.is_dir():
            raise invalid_params(f'mod directory not found: {pkg_dir}')
        for protected in (
            ctx.data_root / 'inputs' / 'eff-character-sources',
            ctx.data_root / Work.VIEWER_OFFICIAL,
        ):
            try:
                pkg_dir.relative_to(protected.resolve())
                raise invalid_params(
                    'cannot write preview.jpg into an official unpacked source directory'
                )
            except ValueError:
                pass
        if ',' in data_url and data_url.startswith('data:'):
            b64_part = data_url.split(',', 1)[1]
        else:
            b64_part = data_url
        try:
            raw_bytes = base64.b64decode(b64_part)
        except (binascii.Error, ValueError) as exc:
            raise invalid_params(f'invalid image dataUrl: {exc}') from exc

        dest = pkg_dir / 'preview.jpg'
        for old in pkg_dir.glob('preview.*'):
            if old.name.lower() != 'preview.jpg':
                try:
                    old.unlink()
                except OSError:
                    pass
        try:
            from PIL import Image
            with Image.open(io.BytesIO(raw_bytes)) as opened:
                img = opened.convert('RGB')
                w, h = img.size
                target_ratio = 4.0 / 3.0
                if w / max(1, h) > target_ratio:
                    new_w = int(round(h * target_ratio))
                    left = max(0, (w - new_w) // 2)
                    img = img.crop((left, 0, left + new_w, h))
                else:
                    new_h = int(round(w / target_ratio))
                    top = max(0, int((h - new_h) * 0.25))
                    img = img.crop((0, top, w, min(h, top + new_h)))
                img.thumbnail((768, 576), Image.Resampling.LANCZOS)
                img.save(dest, format='JPEG', quality=90, optimize=True)
        except ImportError:
            dest.write_bytes(raw_bytes)
        except (OSError, ValueError) as exc:
            raise invalid_params(f'failed to process preview image: {exc}') from exc

        thumb_dir = ctx.data_root / Work.THUMBNAILS
        if thumb_dir.is_dir():
            digest = hashlib.md5(
                str(dest).encode('utf-8'),
                usedforsecurity=False,
            ).hexdigest()[:16]
            for old_t in thumb_dir.glob(f'{digest}_*'):
                try:
                    old_t.unlink()
                except OSError:
                    pass
        ctx.notify('mods.changed', {})
        return {'ok': True, 'path': str(dest), 'sizeKb': max(1, dest.stat().st_size // 1024)}

    def viewer_list_packages(ctx: ServerContext, params):
        """Enumerate EFF, BEM, EFMI, and official packages for the 3D viewer."""
        packages: list[dict] = []
        seen_paths: set[str] = set()
        seen_names: set[str] = set()

        try:
            scan = scan_eff_library(ctx, None)
            for entry in scan.get('entries') or []:
                raw_path = str(entry.get('path') or '')
                resolved = str(Path(raw_path).resolve()) if raw_path else ''
                if resolved:
                    seen_paths.add(resolved.lower())
                folder_key = norm_pkg_name(str(entry.get('folder_name') or ''))
                if folder_key:
                    seen_names.add(folder_key)
                active = bool(entry.get('active'))
                packages.append(
                    {
                        'name': entry.get('folder_name', ''),
                        'path': resolved or raw_path,
                        'source': 'mods' if active else 'library',
                        'ecosystem': 'eff',
                        'charDisplay': entry.get('char_display', ''),
                        'active': active,
                        'folderName': entry.get('folder_name', ''),
                        'inMods': bool(entry.get('in_mods')),
                        'sizeMb': float(entry.get('size_mb') or 0.0),
                        'switchCount': int(entry.get('switch_count') or 0),
                        'preview': entry.get('preview'),
                    }
                )
        except (FileNotFoundError, OSError, ValueError):
            pass

        export_roots: list[Path] = [ctx.data_root / 'outputs' / 'exports']
        resource_root = getattr(ctx, 'resource_root', None)
        if resource_root and Path(resource_root) != ctx.data_root:
            export_roots.append(Path(resource_root) / 'outputs' / 'exports')

        from studio.core.mod_library.scanner import build_char_token_map, match_char_from_ini
        character_roster = list_characters(getattr(ctx, 'resource_root', None))
        tokens = build_char_token_map(
            Path(resource_root or ctx.data_root),
            characters=character_roster,
        )
        for base in export_roots:
            if not base.is_dir():
                continue
            exp_root_id = ctx.register_dynamic_root('viewer-exports', base)
            for d in sorted(base.iterdir(), key=lambda p: p.name.lower()):
                if not d.is_dir() or not (d / 'mod.ini').is_file():
                    continue
                resolved = str(d.resolve())
                if resolved.lower() in seen_paths:
                    continue
                export_key = norm_pkg_name(d.name)
                if export_key and export_key in seen_names:
                    continue
                seen_paths.add(resolved.lower())
                if export_key:
                    seen_names.add(export_key)
                preview = None
                for pname in ('preview.jpg', 'preview.png', 'preview.webp'):
                    if (d / pname).is_file():
                        preview = {'rootId': exp_root_id, 'relativePath': f'{d.name}/{pname}'}
                        break
                total_bytes = sum(f.stat().st_size for f in d.rglob('*') if f.is_file())
                packages.append(
                    {
                        'name': d.name,
                        'path': resolved,
                        'source': 'exports',
                        'ecosystem': 'eff',
                        'charDisplay': match_char_from_ini(d / 'mod.ini', tokens)[1],
                        'active': False,
                        'sizeMb': round(total_bytes / (1024 * 1024), 2),
                        'switchCount': 0,
                        'preview': preview,
                    }
                )

        try:
            from studio.ecosystems.bem.library import scan_bem_library
            bem_scan = scan_bem_library(ctx, force=False)
            for entry in bem_scan.get('entries') or []:
                bpath = str(entry.get('path') or '')
                if not bpath or bpath.lower() in seen_paths:
                    continue
                seen_paths.add(bpath.lower())
                packages.append(
                    {
                        'name': entry.get('name', ''),
                        'path': bpath,
                        'source': 'bem',
                        'ecosystem': 'bem',
                        'charDisplay': entry.get('char_display', ''),
                        'active': bool(entry.get('enabled')),
                        'sizeMb': float(entry.get('size_mb') or 0.0),
                        'switchCount': int(entry.get('switch_count') or 0),
                        'preview': entry.get('preview'),
                    }
                )
        except (FileNotFoundError, OSError, ValueError):
            pass

        bem_export_dir = ctx.data_root / 'outputs' / 'bem-exports'
        if bem_export_dir.is_dir():
            from studio.ecosystems.bem.reader import BemFormatError, read_bem_summary
            for bf in sorted(bem_export_dir.glob('*.bem'), key=lambda p: p.name.lower()):
                resolved = str(bf.resolve())
                if resolved.lower() in seen_paths:
                    continue
                seen_paths.add(resolved.lower())
                try:
                    summ = read_bem_summary(bf)
                    packages.append(
                        {
                            'name': summ['name'],
                            'path': resolved,
                            'source': 'bem',
                            'ecosystem': 'bem',
                            'charDisplay': summ.get('character_id', ''),
                            'active': False,
                            'sizeMb': float(summ.get('size_mb') or 0.0),
                            'switchCount': len(summ.get('option_groups') or []),
                            'preview': None,
                        }
                    )
                except BemFormatError:
                    continue

        try:
            from studio.ecosystems.efmi.library import scan_efmi_library
            efmi_scan = scan_efmi_library(ctx, force=False)
            for entry in efmi_scan.get('entries') or []:
                epath = str(entry.get('path') or '')
                if not epath or epath.lower() in seen_paths:
                    continue
                seen_paths.add(epath.lower())
                packages.append(
                    {
                        'name': entry.get('name', ''),
                        'path': epath,
                        'source': 'efmi',
                        'ecosystem': 'efmi',
                        'charDisplay': entry.get('char_display', ''),
                        'active': bool(entry.get('enabled')),
                        'sizeMb': float(entry.get('size_mb') or 0.0),
                        'switchCount': int(entry.get('switch_count') or 0),
                        'preview': entry.get('preview'),
                    }
                )
        except (FileNotFoundError, OSError, ValueError):
            pass

        order = {'mods': 0, 'bem': 1, 'efmi': 2, 'exports': 3, 'library': 4, 'official': 5}

        from studio.core.official_sources import iter_official_source_dirs
        from studio.viewer.index import (
            FACILITY_ORDER,
            MAJOR_POSTMODELS,
            PROP_ORDER,
            is_catalog_weapon,
            is_playable_operator,
            operator_sort_order,
            package_path,
            prefab_catalog,
            weapon_sort_order,
        )

        roster = {
            entry['internal'].casefold(): entry
            for entry in character_roster
        }
        seen_official_stems: set[str] = set()
        for d in iter_official_source_dirs(ctx.data_root, resource_root=resource_root):
            if not d.name.startswith('chr_') and d.stem not in PROP_ORDER:
                continue
            resolved = str(d.resolve())
            stem_key = d.stem.casefold()
            if resolved.lower() in seen_paths or stem_key in seen_official_stems:
                continue
            seen_paths.add(resolved.lower())
            seen_official_stems.add(stem_key)
            m_actor = re.match(r'^chr_\d+_([a-z0-9]+?)_', d.name, re.I)
            char_disp = m_actor.group(1) if m_actor else d.name
            character = roster.get(d.stem.removesuffix('_postmodel').casefold())
            portrait = None
            if character:
                char_disp = character['display_name']
                icon_name = f"{character['id']}.png"
                if (
                    resource_root
                    and (Path(resource_root) / 'assets' / 'character_icons' / icon_name).is_file()
                ):
                    portrait = ctx.roots.ref('resource', 'assets', 'character_icons', icon_name)
            packages.append(
                {
                    'name': d.name,
                    'path': resolved,
                    'source': 'official',
                    'charDisplay': char_disp,
                    'category': 'operator' if d.name.startswith('chr_') else 'prop',
                    'active': False,
                    'sizeMb': 0,
                    'switchCount': 0,
                    'preview': portrait,
                }
            )

        locale_index = 2 if str((params or {}).get('language', '')).startswith('en') else 1
        local_major = set()
        operator_copies = []
        for item in packages:
            stem = Path(item['name']).stem
            if item['source'] == 'official' and stem in MAJOR_POSTMODELS:
                if is_playable_operator(stem):
                    operator_copies.append(item.copy())
                local_major.add(stem)
                order_index, *_ = MAJOR_POSTMODELS[stem]
                item.update(
                    category='npc',
                    catalogOrder=order_index,
                    charDisplay=MAJOR_POSTMODELS[stem][locale_index],
                )
        packages.extend(operator_copies)
        preview_dir = ctx.data_root / Work.PREVIEWS / 'weapon-icons'
        name_file = preview_dir.parent / 'weapon-names.json'
        enemy_file = preview_dir.parent / 'enemy-names.json'
        enemy_icons = preview_dir.parent / 'Texture2D'
        enemy_root = (
            ctx.register_dynamic_root('viewer-enemy-icons', enemy_icons)
            if enemy_icons.is_dir()
            else None
        )
        lang = 'en' if locale_index == 2 else 'zh'
        enemy_labels = (
            json.loads(enemy_file.read_text(encoding='utf-8')).get(lang, {})
            if enemy_file.is_file()
            else {}
        )
        npc_file = preview_dir.parent / 'npc-characters.json'
        npc_characters = (
            json.loads(npc_file.read_text(encoding='utf-8')) if npc_file.is_file() else {}
        )
        names = {}
        language = str((params or {}).get('language') or 'zh')
        if name_file.is_file():
            translations = json.loads(name_file.read_text(encoding='utf-8'))
            names = translations.get('en' if language.startswith('en') else 'zh', {})
        preview_root = (
            ctx.register_dynamic_root('viewer-official-icons', preview_dir)
            if preview_dir.is_dir()
            else None
        )
        local_names = {p['name'].casefold() for p in packages if p['source'] == 'official'}
        from studio.viewer.npcs import generic_npc_entries
        packages.extend(
            generic_npc_entries(ctx.data_root, ctx.settings().get('game_dir'), language)
        )
        for prefab, category in prefab_catalog(ctx.data_root).items():
            stem = Path(prefab).stem
            if category == 'generic':
                continue
            if category == 'npc' and (stem not in MAJOR_POSTMODELS or stem in local_major):
                continue
            if category == 'weapon' and not is_catalog_weapon(stem):
                continue
            if category == 'prop' and stem + '.eff' in local_names:
                continue
            local_source_dirs = {
                'assets/beyond/dynamicassets/gameplay/actors/postmodels/characters',
                'assets/beyond/dynamicassets/gameplay/actors/postmodels/abilityentities',
            }
            if (
                prefab.rsplit('/', 1)[0] in local_source_dirs
                and stem.casefold() + '.eff' in local_names
            ):
                continue
            preview = None
            display = names.get(stem, stem.removesuffix('_postmodel'))
            if category == 'operator':
                character = roster.get(stem.removesuffix('_postmodel').casefold())
                if character:
                    display = character['display_name']
                    icon_name = f"{character['id']}.png"
                    if (
                        resource_root
                        and (
                            Path(resource_root)
                            / 'assets'
                            / 'character_icons'
                            / icon_name
                        ).is_file()
                    ):
                        preview = ctx.roots.ref('resource', 'assets', 'character_icons', icon_name)
                else:
                    m_op = re.match(r'^chr_\d+_([a-z0-9]+)$', stem.removesuffix('_postmodel'), re.I)
                    if m_op:
                        display = m_op.group(1).capitalize()
            if category == 'enemy':
                enemy_id = stem.removesuffix('_postmodel')
                display = enemy_labels.get(enemy_id) or enemy_id
                icon = f'adventure_{enemy_id}.png'
                if enemy_root and (enemy_icons / icon).is_file():
                    preview = {'rootId': enemy_root, 'relativePath': icon}
            if category == 'npc':
                template = 'npc_' + stem.removesuffix('_postmodel')
                character = roster.get(npc_characters.get(template, ''))
                if character:
                    display = character['display_name']
                    icon_name = f"{character['id']}.png"
                    if (
                        resource_root
                        and (Path(resource_root) / 'assets/character_icons' / icon_name).is_file()
                    ):
                        preview = ctx.roots.ref('resource', 'assets', 'character_icons', icon_name)
            if category == 'weapon' and preview_root and (preview_dir / (stem + '.png')).is_file():
                preview = {'rootId': preview_root, 'relativePath': stem + '.png'}
            packages.append(
                {
                    'source': 'official',
                    'category': category,
                    'name': stem,
                    'charDisplay': (
                        MAJOR_POSTMODELS[stem][locale_index] if category == 'npc' else display
                    ),
                    'catalogOrder': MAJOR_POSTMODELS[stem][0] if category == 'npc' else 0,
                    'active': False,
                    'path': str(package_path(ctx.data_root, prefab)),
                    'prefab': prefab,
                    'preview': preview,
                }
            )
        packages = [
            item
            for item in packages
            if item.get('category') != 'operator'
            or is_playable_operator(Path(item['name']).stem)
        ]
        for item in packages:
            if item.get('category') == 'operator':
                item['catalogOrder'] = operator_sort_order(Path(item['name']).stem)
            elif item.get('category') == 'prop':
                item['catalogOrder'] = PROP_ORDER.get(Path(item['name']).stem, len(PROP_ORDER))
            elif item.get('category') == 'facility':
                item['catalogOrder'] = FACILITY_ORDER.get(item['name'], len(FACILITY_ORDER))
        packages.sort(
            key=lambda item: (
                order.get(item['source'], 9),
                weapon_sort_order(item['name'])
                if item.get('category') == 'weapon'
                else item.get('catalogOrder', 0),
                item['name'].lower(),
            )
        )
        return {'packages': packages}

    def viewer_face_rig(ctx: ServerContext, params):
        """Return bone-driven facial expression rig data (offline local game assets first)."""
        if not isinstance(params, dict):
            raise invalid_params('viewer.faceRig expects an object')
        character = str(params.get('character') or '').strip()
        if not character:
            return {'matched': None, 'face': None}
        try:
            from studio.viewer.local_animations import get_local_character_face_rig
            local_face = get_local_character_face_rig(
                ctx.data_root,
                ctx.settings().get('game_dir'),
                character,
            )
            if local_face is not None:
                return local_face
        except Exception as exc:  # noqa: BLE001 - Broad catch: fall back to Warfarin face rig
            ctx.log_warning(
                'viewer.faceRig',
                f'local face rig build failed for {character!r}, falling back to Warfarin: {exc}',
            )
        return get_character_face_rig(ctx.data_root, ctx.resource_root, character)

    registry['viewer.describe'] = viewer_describe
    registry['viewer.texture'] = viewer_texture
    registry['viewer.motionAsset'] = viewer_motion_asset
    registry['viewer.potential'] = viewer_potential
    registry['viewer.stage'] = viewer_stage
    registry['viewer.clips'] = viewer_clips
    registry['viewer.fetchClip'] = viewer_fetch_clip
    registry['viewer.decoClip'] = viewer_deco_clip
    registry['viewer.saveState'] = viewer_save_state
    registry['viewer.savePreview'] = viewer_save_preview
    registry['viewer.listPackages'] = viewer_list_packages
    registry['viewer.faceRig'] = viewer_face_rig
