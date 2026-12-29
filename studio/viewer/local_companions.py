"""Offline-first companion entity export, deco controller pairing, and decor remapping.

Resolves character companion EFF packages (such as Ardelia's pink sheep
``abilityentity_chr_0025_ardelia_sheep_postmodel``), pairs local UI deco
``AnimatorController`` states and companion ``AnimationClip`` records onto local
character ``.glb`` clips with zero network dependency, and supplements camera
framing, handheld props, and stage effects from local Warfarin caches when
present.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
from typing import Any

from studio.core.official_sources import (
    canonical_package_path,
    find_official_companions,
    is_companion_ability_stem,
    is_valid_official_package,
    legacy_hashed_package_path,
)
from studio.paths import resolve_deps_dir, Work
from studio.viewer.local_anim_glb import (
    clip_file_id,
    ensure_local_clip_glb,
    load_postmodel_skeleton,
    parse_ui_controller_menu,
)
from studio.viewer.local_anim_index import (
    load_local_anim_index,
    resolve_local_character,
)
from studio.viewer.package_descriptor import describe_package, resolve_toon_textures

_DECO_CLIPS_CACHE_VERSION = 1
_COMPANION_EXPORT_LOCK = threading.Lock()
_HIDDEN_DECO_TOKENS = ('disappear', 'dispappear', 'display_off', 'displayoff')
_PROP_ENTITY_RE = re.compile(r'^(?:a|s)_(wpn_misc_\d+)_', re.I)


def is_hidden_deco_clip(clip_name: str) -> bool:
    """Return True when a deco controller clip is a hidden/off placeholder."""
    low = str(clip_name or '').strip().lower()
    if not low:
        return True
    return any(tok in low for tok in _HIDDEN_DECO_TOKENS)


def find_local_companion_prefabs(index: dict, actor: str) -> list[dict]:
    """Return persistent companion ``abilityentity_*`` prefab entries for *actor*."""
    actor_clean = str(actor or '').strip().lower()
    if not actor_clean:
        return []
    ability_entities: dict[str, dict] = index.get('abilityEntities') or {}
    out: list[dict] = []
    token = f'_{actor_clean}_'
    for stem in sorted(ability_entities):
        if token not in stem or not is_companion_ability_stem(stem):
            continue
        info = ability_entities[stem]
        if isinstance(info, dict) and info.get('prefab'):
            out.append(
                {
                    'stem': stem,
                    'prefab': str(info['prefab']),
                    'bundle': str(info.get('bundle') or ''),
                }
            )
    return out


def ensure_actor_companion_packages(
    data_root: Path,
    actor: str,
    configured_game: str | Path | None = None,
    *,
    resource_root: Path | None = None,
    deps_dir: Path | None = None,
    on_stage: Any = None,
) -> list[Path]:
    """Locate or export companion EFF packages for *actor* when local VFS is ready."""
    existing = find_official_companions(data_root, actor, resource_root=resource_root)
    if existing:
        return existing

    index = load_local_anim_index(data_root, deps_dir=deps_dir)
    if index is None:
        return []
    prefabs = find_local_companion_prefabs(index, actor)
    if not prefabs:
        return []

    with _COMPANION_EXPORT_LOCK:
        existing = find_official_companions(data_root, actor, resource_root=resource_root)
        if existing:
            return existing

        try:
            from studio.deps.resolver import DependencyResolver

            resolver = DependencyResolver(data_root, interactive=False, allow_download=False)

            def _log_stderr(message: str) -> None:
                try:
                    print(message, file=sys.stderr, flush=True)
                except OSError:
                    pass

            resolver.log = _log_stderr
            exe = resolver.resolve_animestudio()
            game_arg = str(configured_game) if configured_game else None
            game = resolver.resolve_game_dir(configured=game_arg)
            base_deps = Path(deps_dir) if deps_dir else resolve_deps_dir(data_root)
            workspace = base_deps / 'animestudio-workspace'
        except (OSError, RuntimeError, ValueError):
            return find_official_companions(data_root, actor, resource_root=resource_root)

        for entry in prefabs:
            prefab = entry['prefab']
            target = canonical_package_path(data_root, prefab)
            if is_valid_official_package(target):
                continue
            legacy = legacy_hashed_package_path(data_root, prefab)
            if legacy != target and is_valid_official_package(legacy):
                continue
            stem_label = Path(prefab).stem.removesuffix('_postmodel')
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                with TemporaryDirectory(prefix='eff-comp-', ignore_cleanup_errors=True) as tmp, TemporaryDirectory(
                    dir=target.parent, ignore_cleanup_errors=True
                ) as publish:
                    from studio import platform_compat as pc

                    if pc.NATIVE_WINDOWS:
                        staged = Path(tmp) / 'pkg'
                        from studio.core.endfield_exporter import (
                            endfield_exporter,
                            is_exporter_cached,
                        )

                        if on_stage and not is_exporter_cached(
                            Path(exe).parent, Path(game), workspace
                        ):
                            on_stage('vfs', stem_label)
                        exporter = endfield_exporter(Path(exe).parent, Path(game), workspace)
                        if on_stage:
                            on_stage('unpack', stem_label)
                        staged.mkdir(parents=True, exist_ok=True)
                        exporter.export_prefab_package(prefab, staged)
                    else:
                        staged = Path(tmp) / Path(prefab).with_suffix('.eff')
                        if on_stage:
                            on_stage('unpack', stem_label)
                        command, child_env = pc.tool_command(
                            exe,
                            ['--export-eff-prefab', str(game), str(workspace), prefab, tmp],
                            needs_display=True,
                        )
                        subprocess.run(
                            command,
                            check=True,
                            env=child_env,
                            stdout=subprocess.DEVNULL,
                            timeout=600,
                        )
                    if not (staged / 'mod.ini').is_file():
                        continue
                    ready = Path(publish) / 'package'
                    shutil.copytree(staged, ready)
                    ready.rename(target)
                    try:
                        from studio.core.source_versions import write_source_info

                        write_source_info(target, prefab)
                    except OSError:
                        pass
            except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
                continue

    return find_official_companions(data_root, actor, resource_root=resource_root)


def attach_actor_companions(
    ctx: Any,
    model: dict[str, Any],
    actor: str,
    cache_dir: Path,
    tex_cache_root_id: str,
    *,
    exclude_dir: Path | None = None,
    on_stage: Any = None,
) -> None:
    """Populate ``model['companions']`` for *actor* when companion packages exist."""
    actor_clean = str(actor or '').strip().lower()
    if not actor_clean:
        return
    resource_root = getattr(ctx, 'resource_root', None)
    game_dir = ctx.settings().get('game_dir') if hasattr(ctx, 'settings') else None
    companions: list[dict[str, Any]] = []
    seen: set[Path] = set()
    for comp_dir in ensure_actor_companion_packages(
        ctx.data_root,
        actor_clean,
        game_dir,
        resource_root=resource_root,
        on_stage=on_stage,
    ):
        if comp_dir in seen or (exclude_dir is not None and comp_dir == exclude_dir):
            continue
        seen.add(comp_dir)
        try:
            comp_imports: dict[str, dict[str, Any] | None] = {}
            comp_model = describe_package(comp_dir, parsed_imports=comp_imports)
        except (FileNotFoundError, OSError, ValueError):
            continue
        comp_root_id = ctx.register_dynamic_root('viewer-companion', comp_dir)
        comp_model['rootId'] = comp_root_id
        comp_model['packageDir'] = str(comp_dir)
        comp_model['texCacheDir'] = str(cache_dir)
        comp_model['texCacheRootId'] = tex_cache_root_id
        comp_model['toonTextures'] = resolve_toon_textures(
            ctx, comp_model, parsed_imports=comp_imports
        )
        companions.append(comp_model)
    if companions:
        model['companions'] = companions


def _normalize_action_suffix(raw_suffix: str) -> str:
    """Normalize minor UI/3c naming differences between character and companion clips."""
    low = raw_suffix.strip('_').lower()
    low = re.sub(r'^\d+_', '', low)
    if low.endswith('_01') and (
        low.startswith('ui_') and not low.startswith(('ui_overview_start', 'ui_overview_loop'))
    ):
        return low[:-3]
    return low


def _load_cached_json(path: Path) -> Any:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError, TypeError):
        return None


def _supplement_cached_warfarin_decor(
    data_root: Path,
    resource_root: Path | None,
    chr_key: str,
    local_clips: list[dict],
    local_menu: dict,
    local_deco_map: dict[str, str],
    *,
    allow_network: bool = True,
) -> tuple[dict[str, dict], dict[str, dict[str, dict]], dict[str, Any], bool]:
    """Read local Warfarin caches first (and fetch missing JSON manifests if online) for decor."""
    cache_dir = data_root / Work.WARFARIN
    roots = [data_root / 'inputs' / 'warfarin', cache_dir]
    if resource_root and resource_root.resolve() != data_root.resolve():
        roots.append(resource_root / 'inputs' / 'warfarin')

    metadata: dict[str, Any] = {}
    wf_clips_list: list[dict] = []
    wf_menu: dict[str, Any] = {}
    manifests: dict[str, dict] = {
        'deco': {},
        'decoEffects': {},
        'moves': {},
        'camera': {},
    }

    for root in roots:
        cdir = root / chr_key
        if not cdir.is_dir():
            continue
        if not metadata:
            mdoc = _load_cached_json(cdir / 'metadata.json')
            if isinstance(mdoc, dict):
                metadata = mdoc
        if not wf_clips_list:
            cdoc = _load_cached_json(cdir / 'clips.json')
            if isinstance(cdoc, list):
                wf_clips_list = cdoc
        if not wf_menu:
            if isinstance(metadata.get('menu'), dict):
                wf_menu = metadata['menu']
            else:
                menudoc = _load_cached_json(cdir / 'menu.json')
                if isinstance(menudoc, dict):
                    wf_menu = menudoc
        for mkey in tuple(manifests):
            if manifests[mkey]:
                continue
            if isinstance(metadata.get(mkey), dict):
                manifests[mkey] = metadata[mkey]
            else:
                fdoc = _load_cached_json(cdir / f'{mkey}.json')
                if isinstance(fdoc, dict):
                    manifests[mkey] = fdoc

    catalog_doc = _load_cached_json(cache_dir / 'catalog-v8.json')
    models = (catalog_doc.get('models') or {}) if isinstance(catalog_doc, dict) else {}
    cat_entry = models.get(chr_key) if isinstance(models.get(chr_key), dict) else {}

    need_fetch_keys = [k for k, val in manifests.items() if not val]
    if allow_network and (need_fetch_keys or not models or not wf_clips_list):
        try:
            from studio.viewer.warfarin_clips import fetch_and_cache_data_json, load_catalog

            if not models:
                catalog_doc, version = load_catalog(cache_dir)
                models = (catalog_doc.get('models') or {}) if isinstance(catalog_doc, dict) else {}
                cat_entry = models.get(chr_key) if isinstance(models.get(chr_key), dict) else {}
            else:
                _, version = load_catalog(cache_dir)

            if isinstance(cat_entry, dict) and cat_entry:
                jobs: list[tuple[str, Path, str]] = []
                if not wf_clips_list and cat_entry.get('clips'):
                    jobs.append(
                        ('clips', cache_dir / chr_key / 'clips.json', str(cat_entry['clips']))
                    )
                for mkey in need_fetch_keys:
                    mhash = str(cat_entry.get(mkey) or '')
                    if mhash:
                        jobs.append((mkey, cache_dir / chr_key / f'{mkey}.json', mhash))
                if jobs:
                    with ThreadPoolExecutor(max_workers=min(5, len(jobs))) as pool:
                        futures = {
                            k: pool.submit(fetch_and_cache_data_json, dest, h, version, cache_dir)
                            for k, dest, h in jobs
                        }
                        for k, fut in futures.items():
                            try:
                                doc = fut.result()
                            except Exception:  # noqa: BLE001 - Broad catch: offline-safe fallback
                                doc = None
                            if k == 'clips' and isinstance(doc, list):
                                wf_clips_list = doc
                            elif k in manifests and isinstance(doc, dict):
                                manifests[k] = doc
        except Exception:  # noqa: BLE001 - Broad catch: offline-safe fallback
            pass

    has_potential = bool(
        (cat_entry or {}).get('potential')
        or (cache_dir / chr_key / 'potential' / 'manifest.json').is_file()
    )

    local_by_name: dict[str, list[str]] = {}
    for item in local_clips:
        nlow = str(item.get('name') or '').lower()
        lfile = str(item.get('file') or '')
        if nlow and lfile:
            bucket = local_by_name.setdefault(nlow, [])
            if lfile not in bucket:
                bucket.append(lfile)

    wf_key_to_local: dict[str, list[str]] = {}
    for name_low, lfiles in local_by_name.items():
        wf_key_to_local[name_low] = list(lfiles)
    for c in wf_clips_list:
        if not isinstance(c, dict):
            continue
        wf_file = str(c.get('file') or '')
        nlow = str(c.get('name') or '').lower()
        if wf_file and nlow in local_by_name:
            wf_key_to_local[wf_file] = list(local_by_name[nlow])

    # State-by-state fallback alignment when clips.json is absent from warfarin-cache.
    wf_states = wf_menu.get('states') if isinstance(wf_menu, dict) else None
    loc_states = local_menu.get('states') if isinstance(local_menu, dict) else None
    if isinstance(wf_states, dict) and isinstance(loc_states, dict):
        for st_name, wf_st in wf_states.items():
            loc_st = loc_states.get(st_name)
            if not isinstance(wf_st, dict) or not isinstance(loc_st, dict):
                continue
            wf_clip = str(wf_st.get('clip') or '')
            loc_clip = str(loc_st.get('clip') or '')
            if wf_clip and loc_clip:
                bucket = wf_key_to_local.setdefault(wf_clip, [])
                if loc_clip not in bucket:
                    bucket.append(loc_clip)

    deco = manifests['deco']
    fx = manifests['decoEffects']
    moves = manifests['moves']
    camera_pages = (
        manifests['camera'].get('pages', {})
        if isinstance(manifests['camera'].get('pages'), dict)
        else {}
    )

    raw_assets = [
        item for item in (deco.get('items') or []) if item.get('kind') in ('static', 'deco')
    ] + list(fx.get('items') or [])
    ids = {str(item['n']) for item in raw_assets if isinstance(item, dict) and 'n' in item}
    descriptors: dict[str, dict] = {
        str(item['n']): dict(item) for item in raw_assets if isinstance(item, dict) and 'n' in item
    }
    deco_kinds = {str(k): v.get('kind') for k, v in descriptors.items()}

    links: dict[str, dict[str, dict]] = {}
    for source in (deco, fx):
        hide_table = source.get('hide') if isinstance(source.get('hide'), dict) else {}
        clips_table = source.get('clips') if isinstance(source.get('clips'), dict) else {}
        for wf_clip_key, configs in clips_table.items():
            if not isinstance(configs, dict):
                continue
            mapped_locals = wf_key_to_local.get(str(wf_clip_key)) or wf_key_to_local.get(
                str(wf_clip_key).lower()
            )
            if not mapped_locals:
                continue
            hide_windows = (
                hide_table.get(wf_clip_key, {})
                if isinstance(hide_table.get(wf_clip_key), dict)
                else {}
            )
            for local_file in mapped_locals:
                enabled: dict[str, dict] = {}
                for n, cfg in configs.items():
                    n_str = str(n)
                    if n_str not in ids or not isinstance(cfg, dict) or not cfg.get('shows', True):
                        continue
                    merged = dict(cfg)
                    if deco_kinds.get(n_str) == 'deco' and merged.get('file'):
                        if local_file in local_deco_map:
                            merged['file'] = local_deco_map[local_file]
                    windows = hide_windows.get(n) or hide_windows.get(n_str)
                    if windows:
                        merged['hide'] = windows
                    enabled[n_str] = merged
                if enabled:
                    links.setdefault(local_file, {}).update(enabled)

    primary = next(
        (w for w in (moves.get('weapons') or []) if isinstance(w, dict) and w.get('index') == 0),
        {},
    )
    weapon_id = str(primary.get('weapon') or '')
    weapon_entry = models.get(weapon_id) if isinstance(models.get(weapon_id), dict) else {}
    weapon_file = ((weapon_entry or {}).get('model') or {}).get('glb')
    if weapon_file and primary.get('fight'):
        descriptors['menu-weapon'] = {
            'kind': 'static',
            'assetKind': 'models',
            'file': weapon_file,
            'mount': primary['fight'],
            'scale': primary.get('scale', 1),
        }
        fx_items = {str(it.get('n')): it for it in (fx.get('items') or []) if isinstance(it, dict)}
        for state, definition in (local_menu.get('states') or {}).items():
            if not isinstance(definition, dict) or not definition.get('clip'):
                continue
            if state.startswith('Weapon.') or state.endswith('.FromWeapon'):
                local_clip_file = str(definition['clip'])
                cue_entry: dict[str, Any] = {'shows': True}
                if state.endswith('.FromWeapon'):
                    fx_cues = links.get(local_clip_file, {})
                    ends = [
                        cue.get('end')
                        for n, cue in fx_cues.items()
                        if str((fx_items.get(str(n)) or {}).get('mount') or '').startswith('wep')
                        and cue.get('end')
                    ]
                    if ends:
                        cue_entry['end'] = max(ends)
                links.setdefault(local_clip_file, {})['menu-weapon'] = cue_entry

    for row in moves.get('rows') or []:
        if not isinstance(row, dict):
            continue
        for part in row.get('parts') or []:
            if not isinstance(part, dict):
                continue
            for index_i, cue in enumerate(((part.get('events') or {}).get('effects')) or []):
                if not isinstance(cue, dict):
                    continue
                effect = (moves.get('effects') or {}).get(cue.get('effect')) or {}
                target_type = (cue.get('target') or {}).get('type')
                if not effect.get('model') or target_type not in (None, 'self'):
                    continue
                mount = cue.get('mountPoint') or ''
                name = f"{cue['effect']}:{mount}:{index_i}"
                descriptors[name] = {
                    'kind': 'particles',
                    'file': effect['model'],
                    'mount': mount,
                    'particles': effect.get('particles'),
                    'animation': effect.get('animation'),
                    'systems': effect.get('systems'),
                }

    return descriptors, links, camera_pages, has_potential


def resolve_local_companion_and_decor(
    data_root: Path,
    resource_root: Path | None,
    index: dict,
    chr_key: str,
    actor: str,
    local_clips: list[dict],
    menu_data: dict,
    need_exporter: Any,
    deps_dir: Path | None = None,
    *,
    allow_network: bool = True,
) -> dict[str, Any]:
    """Build offline companion ``deco`` pairings and cached decor/camera metadata."""
    deco_map: dict[str, str] = {}
    deco_records: dict[str, dict] = {}

    companion_prefabs = find_local_companion_prefabs(index, actor)
    has_unpacked_companion = bool(
        find_official_companions(data_root, actor, resource_root=resource_root)
    )
    deco_ctrls = (index.get('decoControllers') or {}).get(chr_key) or []
    deco_prefabs = index.get('decoPrefabs') or {}

    if (companion_prefabs or has_unpacked_companion) and deco_ctrls:
        primary_ctrl = next(
            (c for c in deco_ctrls if str(c.get('id') or '').endswith('_deco_1')),
            deco_ctrls[0],
        )
        deco_id = str(primary_ctrl['id'])
        ctrl_bundle = str(primary_ctrl['bundle'])
        skeleton_bundle = str(
            (deco_prefabs.get(deco_id) or {}).get('bundle')
            or (companion_prefabs[0]['bundle'] if companion_prefabs else '')
        )
        skeleton_cache_name = f'skeleton-{deco_id}.json'
        menu_cache_name = f'deco-menu-{deco_id}.json'

        deco_menu: dict[str, Any] = {}
        deco_menu_path = data_root / Work.CLIPS / chr_key / menu_cache_name
        cached_dm = _load_cached_json(deco_menu_path)
        if (
            isinstance(cached_dm, dict)
            and cached_dm.get('bundle') == ctrl_bundle
            and isinstance(cached_dm.get('states'), dict)
            and isinstance(cached_dm.get('clipRecords'), dict)
        ):
            deco_menu = cached_dm
        else:
            exp = need_exporter()
            if exp is not None:
                try:
                    deco_menu = parse_ui_controller_menu(
                        exp,
                        data_root,
                        chr_key,
                        ctrl_bundle,
                        {},
                        deps_dir=deps_dir,
                        cache_filename=menu_cache_name,
                    )
                except Exception:  # noqa: BLE001 - Broad catch: CLR deco controller fallback
                    deco_menu = {}

        ctrl_records: dict[str, dict] = deco_menu.get('clipRecords') or {}
        if skeleton_bundle:
            for cfile, rec in ctrl_records.items():
                if is_hidden_deco_clip(rec.get('name', '')):
                    continue
                deco_records[cfile] = {
                    'name': rec['name'],
                    'bundle': rec['bundle'],
                    'pathId': int(rec['pathId']),
                    'duration': float(rec.get('duration') or 0.0),
                    'loop': bool(rec.get('loop', False)),
                    'skeletonBundle': skeleton_bundle,
                    'skeletonCache': skeleton_cache_name,
                }

        # 1. Pair UI menu states 1-to-1 with character menu controller states.
        char_states = (menu_data or {}).get('states') or {}
        deco_states = (deco_menu or {}).get('states') or {}
        for state_name, char_st in char_states.items():
            if not isinstance(char_st, dict) or not char_st.get('clip'):
                continue
            deco_st = deco_states.get(state_name)
            if not isinstance(deco_st, dict) or not deco_st.get('clip'):
                continue
            deco_file = str(deco_st['clip'])
            rec_info = ctrl_records.get(deco_file) or {}
            clip_label = str(rec_info.get('name') or deco_file)
            if is_hidden_deco_clip(clip_label):
                continue
            deco_map[str(char_st['clip'])] = deco_file

        # 2. Discover prop entity ID (e.g. wpn_misc_0032) & pair non-UI companion clips.
        prop_ids: set[str] = set()
        for rec in ctrl_records.values():
            m_prop = _PROP_ENTITY_RE.match(str(rec.get('name') or ''))
            if m_prop:
                prop_ids.add(m_prop.group(1).lower())
        if not prop_ids and skeleton_bundle:
            skel_cache = data_root / Work.CLIPS / chr_key / skeleton_cache_name
            skel_doc = _load_cached_json(skel_cache)
            if skel_doc is None:
                exp = need_exporter()
                if exp is not None:
                    try:
                        skel_doc = load_postmodel_skeleton(
                            exp,
                            data_root,
                            chr_key,
                            skeleton_bundle,
                            skeleton_cache_name=skeleton_cache_name,
                        )
                    except Exception:  # noqa: BLE001 - Broad catch: optional skeleton probe
                        skel_doc = None
            if isinstance(skel_doc, dict):
                for node in skel_doc.get('nodes') or []:
                    m_prop = _PROP_ENTITY_RE.match(str((node or {}).get('name') or ''))
                    if m_prop:
                        prop_ids.add(m_prop.group(1).lower())

        prop_clips_index = index.get('propClips') or {}
        prop_by_suffix: dict[str, dict] = {}
        actor_prefix = f'a_actor_{actor}_'
        for prop_id in sorted(prop_ids):
            prop_prefix = f'a_{prop_id}_'
            for prec in prop_clips_index.get(prop_id) or []:
                pname = str(prec.get('name') or '')
                if is_hidden_deco_clip(pname):
                    continue
                plow = pname.lower()
                pfile = clip_file_id(pname, int(prec['pathId']))
                if skeleton_bundle and pfile not in deco_records:
                    deco_records[pfile] = {
                        'name': pname,
                        'bundle': str(prec['bundle']),
                        'pathId': int(prec['pathId']),
                        'duration': float(prec.get('duration') or 0.0),
                        'loop': bool(prec.get('loop', False)),
                        'skeletonBundle': skeleton_bundle,
                        'skeletonCache': skeleton_cache_name,
                    }
                if plow.startswith(prop_prefix):
                    suf = _normalize_action_suffix(plow[len(prop_prefix) :])
                    prop_by_suffix.setdefault(suf, {'file': pfile, 'name': pname})
                elif plow.startswith(actor_prefix):
                    suf = _normalize_action_suffix(plow[len(actor_prefix) :])
                    prop_by_suffix.setdefault(suf, {'file': pfile, 'name': pname})

        if prop_by_suffix:
            for c_item in local_clips:
                cfile = str(c_item.get('file') or '')
                if not cfile or cfile in deco_map:
                    continue
                clow = str(c_item.get('name') or '').lower()
                if not clow.startswith(actor_prefix):
                    continue
                csuf = _normalize_action_suffix(clow[len(actor_prefix) :])
                hit = prop_by_suffix.get(csuf)
                if hit:
                    deco_map[cfile] = str(hit['file'])

        if deco_records:
            deco_cache = data_root / Work.CLIPS / chr_key / 'deco-clips.json'
            try:
                deco_cache.parent.mkdir(parents=True, exist_ok=True)
                existing_doc = _load_cached_json(deco_cache)
                merged_clips = (
                    dict(existing_doc.get('clips') or {})
                    if isinstance(existing_doc, dict)
                    and existing_doc.get('version') == _DECO_CLIPS_CACHE_VERSION
                    else {}
                )
                merged_clips.update(deco_records)
                payload = {
                    'version': _DECO_CLIPS_CACHE_VERSION,
                    'decoMap': deco_map,
                    'clips': merged_clips,
                }
                if existing_doc != payload:
                    tmp = deco_cache.with_suffix(f'.{os.getpid()}.tmp')
                    tmp.write_text(
                        json.dumps(payload, ensure_ascii=False, separators=(',', ':')),
                        encoding='utf-8',
                    )
                    tmp.replace(deco_cache)
            except OSError:
                pass

    assets, asset_clips, camera_pages, has_potential = _supplement_cached_warfarin_decor(
        data_root,
        resource_root,
        chr_key,
        local_clips,
        menu_data or {},
        deco_map,
        allow_network=allow_network,
    )

    return {
        'deco': deco_map,
        'assets': assets,
        'assetClips': asset_clips,
        'camera': camera_pages,
        'potential': has_potential,
    }


def ensure_local_deco_clip(
    exporter: Any,
    data_root: Path,
    chr_key: str,
    clip_file: str,
) -> tuple[Path, dict] | None:
    """Synthesize a companion/deco ``.glb`` clip recorded in ``deco-clips.json``."""
    deco_cache = data_root / Work.CLIPS / chr_key / 'deco-clips.json'
    doc = _load_cached_json(deco_cache)
    if not isinstance(doc, dict) or doc.get('version') != _DECO_CLIPS_CACHE_VERSION:
        return None
    clips_map = doc.get('clips')
    if not isinstance(clips_map, dict):
        return None
    rec = clips_map.get(clip_file)
    if rec is None:
        low = clip_file.lower()
        rec = next(
            (
                v
                for k, v in clips_map.items()
                if k.lower() == low or str(v.get('name') or '').lower() == low
            ),
            None,
        )
    if not isinstance(rec, dict) or not rec.get('skeletonBundle'):
        return None

    return ensure_local_clip_glb(
        exporter,
        data_root,
        chr_key,
        str(rec['skeletonBundle']),
        rec,
        skeleton_cache_name=str(rec.get('skeletonCache') or 'skeleton-deco.json'),
    )


def get_local_character_deco_clip(
    data_root: Path,
    game_dir: str | Path | None,
    character_hint: str,
    clip_file: str,
    *,
    get_exporter_fn: Any,
    deps_dir: Path | None = None,
) -> dict[str, Any] | None:
    """Resolve and synthesize a paired local companion animation for ``viewer.decoClip``."""
    index = load_local_anim_index(data_root, deps_dir=deps_dir)
    if index is None:
        return None
    chr_key, _actor = resolve_local_character(index, character_hint)
    if not chr_key:
        return None

    deco_cache = data_root / Work.CLIPS / chr_key / 'deco-clips.json'
    doc = _load_cached_json(deco_cache)
    if not isinstance(doc, dict) or doc.get('version') != _DECO_CLIPS_CACHE_VERSION:
        return None
    deco_map = doc.get('decoMap') or {}
    clips_map = doc.get('clips') or {}
    paired_file = deco_map.get(clip_file)
    if not paired_file:
        return {'matched': chr_key, 'clip': None, 'offline': True}

    rec = clips_map.get(paired_file) or {}
    clips_dir = data_root / Work.CLIPS / chr_key / 'clips'
    direct = clips_dir / Path(paired_file).name
    if not (direct.is_file() and direct.stat().st_size > 64):
        exp = get_exporter_fn(data_root, game_dir=game_dir, deps_dir=deps_dir)
        if exp is None:
            return None
        hit = ensure_local_deco_clip(exp, data_root, chr_key, paired_file)
        if hit is None:
            return None
        direct, meta = hit
    else:
        meta = rec

    return {
        'matched': chr_key,
        'offline': True,
        'clipsDir': direct.parent,
        'clip': {
            'file': direct.name,
            'loop': bool(meta.get('loop', rec.get('loop', False))),
            'item': 1,
            'downloaded': True,
            'relativePath': direct.name,
        },
    }
