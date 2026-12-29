"""Three-layer character & weapon target registry and per-mod profile manager.

Layer 1 (Target Registry):
    Official character and weapon definitions (id, display_name, internal code,
    prefab path, official .eff package path, aliases). Loaded from
    ``config/characters.json`` (both ``characters`` and ``weapons``) and
    augmented automatically from local ``.eff`` packages and the local
    AnimeStudio asset index (``endfield_assets.eidx``).

Layer 2 (Pipeline Defaults):
    Universal conversion defaults (materials, switches, color switches,
    auto TTL transparent donor detection, LOD 0..3). Never duplicated per
    target.

Layer 3 (Per-Mod Profile):
    Mod-specific overrides (switch key/label overrides, explicit TTL donor,
    experimental cloth weight transfer rules) stored per mod so one mod's
    workarounds never pollute other mods of the same target.
"""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
import re
import struct
import threading
from typing import Any

from studio.core.effmesh_io import unwrap_effmesh_bytes
from studio.core.official_sources import canonical_package_path
from studio.core.official_sources import find_official_character_source
from studio.core.official_sources import is_character_source_prefab
from studio.core.official_sources import iter_official_source_dirs
from studio.core.official_sources import legacy_hashed_package_path
from studio.i18n import current_language
from studio.i18n import tr
from studio.paths import data_root as _default_data_root
from studio.paths import Work
from studio.paths import is_frozen, resolve_deps_dir
from studio.paths import resource_root as _default_resource_root

_DISABLED_PREFIX_RE = re.compile(r'^disabled[\s_\-]*', re.IGNORECASE)
_GENERIC_MOD_LEAF_NAMES = frozenset({
    'mod',
    'mods',
    'efmi',
    'xxmi',
    'main',
    'files',
    'data',
    'source',
    'src',
    'pkg',
    'package',
    'release',
    'default',
    'normal',
})
_GENERIC_WRAPPER_NAMES = frozenset({
    'dropped-efmi',
    'jobs',
    'efmi-mods',
    'mods',
    'mod_library',
    'downloads',
    'telegram desktop',
    'desktop',
    'work',
    'inputs',
    'outputs',
    'exports',
    'src',
    'temp',
    'tmp',
    'users',
})


def clean_efmi_folder_name(name: str) -> str:
    """Strip leading ``DISABLED`` prefixes while keeping non-empty text."""
    cleaned = _DISABLED_PREFIX_RE.sub('', str(name or '')).strip()
    return cleaned or str(name or '').strip()


def is_generic_or_numeric_mod_leaf(name: str) -> bool:
    """Return True when a directory leaf name is purely numeric or generic (e.g. ``42``, ``mod``)."""
    cleaned = clean_efmi_folder_name(name)
    if not cleaned:
        return True
    low = cleaned.lower()
    if low in _GENERIC_MOD_LEAF_NAMES:
        return True
    return bool(re.fullmatch(r'[\d._\-]+', low))


def meaningful_efmi_mod_name(
    mod_dir: Path,
    *,
    stop_at: Path | None = None,
    fallback: str = '',
) -> str:
    """Resolve a human-meaningful mod name, inheriting parent folder names over generic leaves."""
    resolved = Path(mod_dir).resolve()
    stop_resolved = Path(stop_at).resolve() if stop_at is not None else None
    leaf = clean_efmi_folder_name(resolved.name)
    if not is_generic_or_numeric_mod_leaf(leaf):
        return leaf

    cur = resolved.parent
    for _ in range(3):
        if cur == cur.parent:
            break
        if stop_resolved is not None and cur == stop_resolved:
            break
        if cur.name.startswith('.'):
            break
        cand = clean_efmi_folder_name(cur.name)
        cand_low = cand.lower()
        if cand_low in _GENERIC_WRAPPER_NAMES:
            break
        if not is_generic_or_numeric_mod_leaf(cand):
            return cand
        cur = cur.parent

    if fallback:
        fb = clean_efmi_folder_name(fallback)
        if fb and not is_generic_or_numeric_mod_leaf(fb):
            return fb
    return leaf or 'mod'


def _split_roots(root: Path | None) -> tuple[Path, Path]:
    """Resolve ``(resource_root, data_root)`` for legacy unified-root callers."""
    if root is None:
        return _default_resource_root(), _default_data_root()
    unified = Path(root).resolve()
    if unified == _default_resource_root() and not is_frozen():
        return unified, _default_data_root()
    return unified, unified


CHARACTER_VARIANTS: dict[str, tuple[str, str]] = {
    'zhuangfangyi_ult': ('zhuangfangyi', 'ult'),
    'si_boss': ('jsspsi', 'boss'),
    'endminfink': ('endminf', 'alt'),
    'endminfunmasked': ('endminf', 'alt'),
    'endminmink': ('endminm', 'alt'),
    'endminmunmasked': ('endminm', 'alt'),
    'chenpast': ('chen', 'alt'),
}


def character_variant_info(char_id: str, known_ids: set[str] | None = None) -> tuple[str, str] | None:
    """Return ``(base_char_id, variant_kind)`` for alternate/ult/boss character forms."""
    cid = str(char_id or '').strip().lower()
    if not cid:
        return None
    mapped = CHARACTER_VARIANTS.get(cid)
    if mapped is not None:
        return mapped
    for suffix, kind in (('_ult', 'ult'), ('_boss', 'boss')):
        if cid.endswith(suffix) and len(cid) > len(suffix):
            base = cid[: -len(suffix)]
            if known_ids is None or base in known_ids:
                return base, kind
    return None


PIPELINE_DEFAULTS: dict[str, Any] = {
    'efmi_materials': True,
    'ttl_transparent': True,
    'switches': True,
    'color_switches': True,
    'lods': '0,1,2,3',
    'physics': 'off',
    'bake_shapes': False,
    'body_base': True,
}


def _prefab_for(internal: str, configured: str | None = None) -> str:
    if configured:
        return configured
    low = internal.lower()
    if low.startswith('wpn_'):
        return f'assets/beyond/dynamicassets/gameplay/prefabs/weapons/{internal}.prefab'
    if low.startswith('eny_'):
        stem = internal if low.endswith('_postmodel') else f'{internal}_postmodel'
        return f'assets/beyond/dynamicassets/gameplay/actors/postmodels/enemies/{stem}.prefab'
    stem = internal if low.endswith('_postmodel') else f'{internal}_postmodel'
    return f'assets/beyond/dynamicassets/gameplay/actors/postmodels/characters/{stem}.prefab'


def _official_path_for(
    root: Path,
    internal: str,
    configured: str | None = None,
    *,
    prefab: str = '',
) -> Path:
    if configured:
        p = Path(configured)
        return p if p.is_absolute() else (root / p).resolve()
    resolved_prefab = _prefab_for(internal, prefab or None)
    return canonical_package_path(root, resolved_prefab).resolve()


def localized_display_name(item: dict[str, Any], language: str | None = None) -> str:
    """Return the localized character/weapon display name with fallback."""
    names = item.get('display_names') if isinstance(item, dict) else None
    if isinstance(names, dict):
        lang = language or current_language()
        value = names.get(lang) or names.get('zh-CN') or names.get('en-US')
        if value:
            return str(value)
    return str(item.get('display_name') or item.get('id') or '')


def _load_dynamic_weapon_names(data_root: Path, res_root: Path) -> dict[str, tuple[str, str]]:
    """Load ``{stem: (zh_name, en_name)}`` from viewer cache or extracted VFS TableCfg."""
    out: dict[str, tuple[str, str]] = {}
    for base in (data_root, res_root):
        name_file = base / Work.PREVIEWS / 'weapon-names.json'
        if name_file.is_file():
            try:
                doc = json.loads(name_file.read_text(encoding='utf-8'))
                zh_map = doc.get('zh') or {}
                en_map = doc.get('en') or {}
                for stem in set(zh_map) | set(en_map):
                    zh = str(zh_map.get(stem) or en_map.get(stem) or stem)
                    en = str(en_map.get(stem) or zh)
                    out[str(stem).lower()] = (zh, en)
                if out:
                    return out
            except (OSError, ValueError, TypeError):
                pass

    # Also check already-cached TableCfg/*.bytes under animestudio-workspace (zero DLL load).
    try:
        ws = resolve_deps_dir(data_root) / 'animestudio-workspace'
        if ws.is_dir():
            item_files = list(ws.rglob('ItemTable.bytes'))
            cn_files = list(ws.rglob('I18nTextTable_CN.bytes'))
            en_files = list(ws.rglob('I18nTextTable_EN.bytes'))
            if item_files and (cn_files or en_files):
                from studio.viewer.item_names import weapon_names
                zh_map = weapon_names(item_files[0], cn_files[0]) if cn_files else {}
                en_map = weapon_names(item_files[0], en_files[0]) if en_files else {}
                for stem in set(zh_map) | set(en_map):
                    zh = str(zh_map.get(stem) or en_map.get(stem) or stem)
                    en = str(en_map.get(stem) or zh)
                    out[str(stem).lower()] = (zh, en)
    except (OSError, ValueError, ImportError):
        pass
    return out


_LIST_CHARACTERS_CACHE_LOCK = threading.Lock()
_LIST_CHARACTERS_CACHE: dict[tuple[str, str, str], tuple[tuple[Any, ...], list[Path], tuple[tuple[int, int, int], ...], list[dict[str, Any]]]] = {}
_LIST_CHARACTERS_CACHE_MAX = 8


def clear_characters_cache() -> None:
    """Clear the cached character roster (for tests or forced reloads)."""
    with _LIST_CHARACTERS_CACHE_LOCK:
        _LIST_CHARACTERS_CACHE.clear()


def _stat_sig(path: Path | str) -> tuple[int, int, int]:
    try:
        st = os.stat(path)
        return (st.st_mtime_ns, st.st_size, st.st_ino)
    except OSError:
        return (-1, -1, -1)


def _dir_mod_ini_sig(base: Path) -> tuple[Any, ...]:
    try:
        st = os.stat(base)
    except OSError:
        return (-1,)
    items: list[tuple[str, int, int, int]] = []
    try:
        with os.scandir(base) as it:
            for dent in it:
                try:
                    if not dent.is_dir(follow_symlinks=False):
                        continue
                    ini_st = os.stat(os.path.join(dent.path, 'mod.ini'))
                    items.append((dent.name.lower(), ini_st.st_mtime_ns, ini_st.st_size, ini_st.st_ino))
                except OSError:
                    items.append((dent.name.lower(), -1, -1, -1))
    except OSError:
        pass
    items.sort()
    return (st.st_mtime_ns, tuple(items))


def _eff_source_sig(eff_src: Path) -> tuple[Any, ...]:
    try:
        st = os.stat(eff_src)
    except OSError:
        return (-1,)
    direct = _dir_mod_ini_sig(eff_src)
    assets = eff_src / 'assets'
    assets_items: list[tuple[str, int, int, int]] = []
    if assets.is_dir():
        for dirpath, dirnames, filenames in os.walk(assets):
            if os.path.basename(dirpath).lower().endswith('.eff'):
                dirnames[:] = []
                if 'mod.ini' in filenames:
                    ini_sig = _stat_sig(os.path.join(dirpath, 'mod.ini'))
                    assets_items.append((os.path.relpath(dirpath, assets).lower(), *ini_sig))
        assets_items.sort()
    return (st.st_mtime_ns, direct, tuple(assets_items))


def _list_characters_env_sig(res_root: Path, data_root: Path) -> tuple[Any, ...]:
    cfg_dir = res_root / 'config'
    cfg_items: list[tuple[str, int, int, int]] = []
    cfg_mtime = -1
    try:
        cfg_mtime = os.stat(cfg_dir).st_mtime_ns
        with os.scandir(cfg_dir) as it:
            for dent in it:
                low = dent.name.lower()
                if not low.endswith('.json') or low == 'character_fingerprints.json':
                    continue
                try:
                    st = dent.stat()
                    cfg_items.append((low, st.st_mtime_ns, st.st_size, st.st_ino))
                except OSError:
                    cfg_items.append((low, -1, -1, -1))
        cfg_items.sort()
    except OSError:
        pass

    deps_dir = resolve_deps_dir(data_root)
    ws_dir = deps_dir / 'animestudio-workspace'
    eidx_sig = _stat_sig(ws_dir / 'index' / 'endfield_assets.eidx')
    wpn_names_sigs = (
        _stat_sig(data_root / Work.PREVIEWS / 'weapon-names.json'),
        _stat_sig(res_root / Work.PREVIEWS / 'weapon-names.json'),
        _stat_sig(ws_dir),
    )

    roots = [data_root] if res_root == data_root else [data_root, res_root]
    src_sigs: list[tuple[Any, ...]] = []
    for r in roots:
        vo_root = r / Work.VIEWER_OFFICIAL
        vo_buckets: list[tuple[str, tuple[Any, ...]]] = []
        try:
            vo_mtime = os.stat(vo_root).st_mtime_ns
            with os.scandir(vo_root) as it:
                for dent in it:
                    try:
                        if dent.is_dir(follow_symlinks=False):
                            vo_buckets.append((dent.name.lower(), _dir_mod_ini_sig(Path(dent.path))))
                    except OSError:
                        pass
            vo_buckets.sort()
            vo_sig: tuple[Any, ...] = (vo_mtime, tuple(vo_buckets))
        except OSError:
            vo_sig = (-1,)
        src_sigs.append((
            _dir_mod_ini_sig(r / 'inputs' / 'eff-character-sources'),
            _dir_mod_ini_sig(r / 'inputs' / 'eff-weapon-sources'),
            vo_sig,
            _eff_source_sig(r / 'inputs' / 'eff-source'),
        ))

    return (cfg_mtime, tuple(cfg_items), eidx_sig, wpn_names_sigs, tuple(src_sigs))


def _clone_roster(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            **e,
            'display_names': dict(e['display_names']) if isinstance(e.get('display_names'), dict) else {},
            'aliases': list(e['aliases']) if isinstance(e.get('aliases'), list) else [],
        }
        for e in entries
    ]


def list_characters(root: Path | None = None) -> list[dict[str, Any]]:
    """Return the complete character & weapon target roster from catalog, VFS index, and .eff sources."""
    res_root, data_root = _split_roots(root)
    lang = current_language()
    cache_key = (str(res_root), str(data_root), lang)
    env_sig = _list_characters_env_sig(res_root, data_root)
    with _LIST_CHARACTERS_CACHE_LOCK:
        cached = _LIST_CHARACTERS_CACHE.get(cache_key)
        if cached is not None:
            cached_env_sig, extra_paths, extra_sigs, cached_roster = cached
            if cached_env_sig == env_sig:
                if not extra_paths or tuple(_stat_sig(p) for p in extra_paths) == extra_sigs:
                    return _clone_roster(cached_roster)

    by_internal: dict[str, dict[str, Any]] = {}
    ordered: list[dict[str, Any]] = []
    # Resolve the canonical base dir once instead of calling nt._getfinalpathname 230+ times.
    char_src_base = data_root / 'inputs' / 'eff-character-sources'
    if char_src_base.exists():
        char_src_base = char_src_base.resolve()
    viewer_off_base = data_root / Work.VIEWER_OFFICIAL
    if viewer_off_base.exists():
        viewer_off_base = viewer_off_base.resolve()

    def _register_catalog_item(item: dict[str, Any], default_kind: str) -> None:
        internal = str(item.get('internal') or '').strip()
        prefab = str(item.get('prefab') or '').strip()
        if not internal and prefab:
            internal = Path(prefab).stem.removesuffix('_postmodel')
        cid = str(item.get('id') or item.get('character') or internal).strip()
        if not internal:
            internal = cid
        if not internal or internal.lower() in by_internal:
            return
        kind = str(
            item.get('kind')
            or ('weapon' if internal.lower().startswith('wpn_') else default_kind)
        )
        full_prefab = _prefab_for(internal, prefab or None)
        configured_pkg = item.get('official_package') or item.get('official_source_dir')
        if configured_pkg:
            off_path = _official_path_for(data_root, internal, configured_pkg, prefab=full_prefab)
        elif is_character_source_prefab(full_prefab):
            stem = full_prefab.rsplit('/', 1)[-1].rsplit('.', 1)[0]
            off_path = char_src_base / f'{stem}.eff'
        else:
            hashed = legacy_hashed_package_path(data_root, full_prefab)
            off_path = viewer_off_base / hashed.parent.name / hashed.name
        raw_aliases = [
            cid.lower(),
            internal.lower(),
            *(str(a).lower() for a in (item.get('aliases') or [])),
        ]
        names_dict = item.get('display_names')
        if isinstance(names_dict, dict):
            for loc_val in names_dict.values():
                if loc_val:
                    raw_aliases.append(str(loc_val).lower())
        entry: dict[str, Any] = {
            'id': cid,
            'kind': kind,
            'display_name': localized_display_name(item, language=lang),
            'display_names': dict(names_dict) if isinstance(names_dict, dict) else {},
            'internal': internal,
            'prefab': full_prefab,
            'official_package': str(off_path),
            'has_source': (off_path / 'mod.ini').is_file(),
            'aliases': list(dict.fromkeys(a for a in raw_aliases if a)),
        }
        if item.get('official_source_dir'):
            entry['official_source_dir'] = str(item['official_source_dir'])
        by_internal[internal.lower()] = entry
        ordered.append(entry)

    catalog_path = res_root / 'config' / 'characters.json'
    if catalog_path.is_file():
        try:
            raw = json.loads(catalog_path.read_text(encoding='utf-8-sig'))
            if isinstance(raw, dict):
                for item in raw.get('characters') or []:
                    if isinstance(item, dict):
                        _register_catalog_item(item, 'character')
                for item in raw.get('weapons') or []:
                    if isinstance(item, dict):
                        _register_catalog_item(item, 'weapon')
            elif isinstance(raw, list):
                for item in raw:
                    if isinstance(item, dict):
                        _register_catalog_item(item, 'character')
        except (OSError, ValueError, TypeError, KeyError):
            pass

    # Merge any legacy standalone config/<name>.json files if present.
    cfg_dir = res_root / 'config'
    if cfg_dir.is_dir():
        for path in sorted(cfg_dir.glob('*.json')):
            if path.name.lower() in ('characters.json', 'character_fingerprints.json'):
                continue
            try:
                data = json.loads(path.read_text(encoding='utf-8-sig'))
            except (OSError, ValueError, TypeError):
                continue
            if not isinstance(data, dict) or not (
                data.get('prefab')
                or data.get('official_package')
                or data.get('official_source_dir')
            ):
                continue
            _register_catalog_item(data, 'character')

    # Dynamically discover newly patched operators and catalog weapons from endfield_assets.eidx.
    try:
        from studio.viewer.index import is_catalog_weapon
        from studio.viewer.index import is_playable_operator
        from studio.viewer.index import prefab_catalog
        from studio.viewer.index import weapon_sort_order
        dyn_catalog = prefab_catalog(data_root)
    except (OSError, ValueError, ImportError):
        dyn_catalog = {}

    if dyn_catalog:
        dyn_wpn_names: dict[str, tuple[str, str]] | None = None
        dyn_weapons: list[tuple[str, str]] = []
        for prefab_path, category in sorted(dyn_catalog.items()):
            stem = Path(prefab_path).stem
            if category == 'operator' and is_playable_operator(stem):
                internal = stem.removesuffix('_postmodel')
                if internal.lower() in by_internal:
                    continue
                parts = internal.split('_', 2)
                short = parts[2] if len(parts) >= 3 else internal
                _register_catalog_item(
                    {
                        'id': short,
                        'kind': 'character',
                        'display_name': short.capitalize(),
                        'internal': internal,
                        'prefab': prefab_path,
                        'aliases': [short.lower(), internal.lower()],
                    },
                    'character',
                )
            elif category in ('weapon', 'prop') and (
                is_catalog_weapon(stem) or stem.lower().startswith('wpn_')
            ):
                if stem.lower() not in by_internal:
                    dyn_weapons.append((stem, prefab_path))
        if dyn_weapons:
            dyn_wpn_names = _load_dynamic_weapon_names(data_root, res_root)
            dyn_weapons.sort(key=lambda pair: weapon_sort_order(pair[0]))
            for stem, prefab_path in dyn_weapons:
                zh_name, en_name = dyn_wpn_names.get(stem.lower(), (stem, stem))
                _register_catalog_item(
                    {
                        'id': stem.lower(),
                        'kind': 'weapon',
                        'display_name': zh_name,
                        'internal': stem.lower(),
                        'prefab': prefab_path,
                        'aliases': [stem.lower(), zh_name.lower(), en_name.lower()],
                        'display_names': {'zh-CN': zh_name, 'en-US': en_name},
                    },
                    'weapon',
                )

    # Single-pass scan of all unpacked official packages across canonical, viewer-official, and eff-source.
    discovered_dirs = iter_official_source_dirs(data_root, resource_root=res_root)
    discovered_by_stem: dict[str, Path] = {}
    for eff_dir in discovered_dirs:
        low_name = eff_dir.name.lower()
        stem = low_name[:-4] if low_name.endswith('.eff') else low_name
        discovered_by_stem.setdefault(stem, eff_dir)
        if stem.endswith('_postmodel'):
            discovered_by_stem.setdefault(stem[: -len('_postmodel')], eff_dir)

    for entry in ordered:
        if entry.get('has_source'):
            continue
        if entry.get('official_source_dir'):
            found = find_official_character_source(
                data_root,
                internal=entry['internal'],
                actor=entry['id'],
                resource_root=res_root,
                configured_dir=entry.get('official_source_dir'),
                prefab=entry['prefab'],
            )
            if found is not None:
                entry['official_package'] = str(found)
                entry['has_source'] = True
                continue
        prefab_stem = Path(str(entry.get('prefab') or '')).stem.lower()
        internal_low = str(entry.get('internal') or '').lower()
        matched = (
            discovered_by_stem.get(prefab_stem)
            or discovered_by_stem.get(internal_low)
            or discovered_by_stem.get(f'{internal_low}_postmodel')
        )
        if matched is not None:
            entry['official_package'] = str(matched)
            entry['has_source'] = True

    # Auto-discover any extra local chr_*_postmodel.eff or wpn_*.eff packages on disk.
    for eff_dir in discovered_dirs:
        low_name = eff_dir.name.lower()
        if not low_name.endswith('.eff'):
            continue
        stem = eff_dir.name[:-4]
        if stem.lower().startswith('chr_') and stem.lower().endswith('_postmodel'):
            internal = stem[: -len('_postmodel')]
            if internal.lower() in by_internal:
                by_internal[internal.lower()]['official_package'] = str(eff_dir)
                by_internal[internal.lower()]['has_source'] = True
                continue
            parts = internal.split('_', 2)
            short = parts[2] if len(parts) >= 3 else internal
            entry = {
                'id': short,
                'kind': 'character',
                'display_name': short,
                'internal': internal,
                'prefab': _prefab_for(internal),
                'official_package': str(eff_dir),
                'has_source': True,
                'aliases': [short.lower(), internal.lower()],
            }
            by_internal[internal.lower()] = entry
            ordered.append(entry)
        elif stem.lower().startswith('wpn_'):
            internal = stem.lower()
            if internal in by_internal:
                by_internal[internal]['official_package'] = str(eff_dir)
                by_internal[internal]['has_source'] = True
                continue
            entry = {
                'id': internal,
                'kind': 'weapon',
                'display_name': internal,
                'internal': internal,
                'prefab': _prefab_for(internal),
                'official_package': str(eff_dir),
                'has_source': True,
                'aliases': [internal],
            }
            by_internal[internal] = entry
            ordered.append(entry)

    known_ids = {str(e.get('id') or '').lower() for e in ordered}
    for entry in ordered:
        vinfo = character_variant_info(str(entry.get('id') or ''), known_ids)
        if vinfo is not None:
            entry['base_id'], entry['variant_kind'] = vinfo

    extra_paths: list[Path] = []
    seen_extra: set[str] = set()
    for entry in ordered:
        cfg_dir = entry.get('official_source_dir')
        if cfg_dir:
            p = Path(str(cfg_dir))
            resolved_cfg = p if p.is_absolute() else (data_root / p)
            ini_candidate = resolved_cfg / 'mod.ini'
            k = str(ini_candidate).casefold()
            if k not in seen_extra:
                seen_extra.add(k)
                extra_paths.append(ini_candidate)
    extra_sigs = tuple(_stat_sig(p) for p in extra_paths)
    with _LIST_CHARACTERS_CACHE_LOCK:
        if len(_LIST_CHARACTERS_CACHE) >= _LIST_CHARACTERS_CACHE_MAX and cache_key not in _LIST_CHARACTERS_CACHE:
            _LIST_CHARACTERS_CACHE.pop(next(iter(_LIST_CHARACTERS_CACHE)))
        _LIST_CHARACTERS_CACHE[cache_key] = (env_sig, extra_paths, extra_sigs, _clone_roster(ordered))

    return ordered


def resolve_character(
    root: Path | None,
    name_or_path: str | None,
    *,
    roster: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Resolve a character or weapon identifier, alias, internal code, or JSON path."""
    if not name_or_path:
        return {}
    raw = str(name_or_path).strip()

    p = Path(raw)
    if p.suffix.lower() == '.json':
        res_root, data_root = _split_roots(root)
        candidate = p if p.is_absolute() else (Path.cwd() / p).resolve()
        if not candidate.is_file():
            candidate = (res_root / p).resolve()
        if candidate.is_file():
            data = json.loads(candidate.read_text(encoding='utf-8-sig'))
            prefab = str(data.get('prefab') or '')
            internal = str(
                data.get('internal')
                or (Path(prefab).stem.removesuffix('_postmodel') if prefab else candidate.stem)
            )
            out = dict(data)
            out.setdefault('id', data.get('character') or candidate.stem)
            out.setdefault('internal', internal)
            full_prefab = _prefab_for(internal, prefab or None)
            out.setdefault('prefab', full_prefab)
            configured_pkg = data.get('official_package') or data.get('official_source_dir')
            found = find_official_character_source(
                data_root,
                internal=internal,
                actor=str(out['id']),
                resource_root=res_root,
                configured_dir=configured_pkg,
                prefab=full_prefab,
            )
            out['official_package'] = str(
                found
                if found is not None
                else _official_path_for(data_root, internal, configured_pkg, prefab=full_prefab)
            )
            return out
        raw = p.stem

    needle = raw.lower()
    if roster is None:
        roster = list_characters(root)
    for entry in roster:
        if needle in (
            entry['id'].lower(),
            entry['internal'].lower(),
            entry['display_name'].lower(),
        ):
            return dict(entry)
    for entry in roster:
        if needle in entry.get('aliases', []):
            return dict(entry)
    raise FileNotFoundError(
        f'Unknown target {name_or_path!r}; not found in config/characters.json or local .eff sources'
    )


def mod_stem(mod_dir: Path) -> str:
    """Compute a clean output package stem, inheriting parent names over numeric/generic leaves."""
    chosen = meaningful_efmi_mod_name(Path(mod_dir))
    return re.sub(r'\s+', '_', chosen).strip('_') or 'mod'


def mod_profile_path(root: Path | None, mod_dir: Path) -> Path:
    _, data_root = _split_roots(root)
    return data_root / Work.MOD_PROFILES / f'{mod_stem(mod_dir)}.json'


def load_mod_profile(
    root: Path | None,
    mod_dir: Path,
    explicit_profile: str | None = None,
) -> tuple[dict[str, Any], Path | None]:
    """Load per-mod overrides (never shared across different mods of the same target)."""
    res_root, _data_root = _split_roots(root)
    mod_dir = Path(mod_dir).resolve()
    candidates: list[Path] = []
    if explicit_profile:
        ep = Path(explicit_profile).expanduser()
        candidates.append(ep if ep.is_absolute() else (Path.cwd() / ep).resolve())
    candidates.extend([
        mod_dir / 'efmi2eff.json',
        mod_profile_path(root, mod_dir),
        res_root / 'config' / 'mod-profiles' / f'{mod_stem(mod_dir)}.json',
    ])
    merged: dict[str, Any] = {}
    chosen: Path | None = None
    for path in reversed(candidates):
        if path.is_file():
            try:
                data = json.loads(path.read_text(encoding='utf-8-sig'))
                if isinstance(data, dict):
                    merged.update(data)
                    chosen = path
            except (OSError, ValueError, TypeError):
                continue
    return merged, chosen


def save_mod_profile(root: Path | None, mod_dir: Path, profile: dict[str, Any]) -> Path:
    path = mod_profile_path(root, mod_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_text(json.dumps(profile, ensure_ascii=False, indent=2), encoding='utf-8')
    tmp.replace(path)
    return path


def _read_varint_str(f) -> str:
    value = 0
    shift = 0
    while True:
        b = f.read(1)
        if not b:
            raise ValueError('EOF')
        byte = b[0]
        value |= (byte & 0x7F) << shift
        if not (byte & 0x80):
            break
        shift += 7
        if shift > 28:
            raise ValueError('bad varint')
    return f.read(value).decode('utf-8', 'replace')


def _official_lod0_index_counts(eff_dir: Path) -> set[int]:
    """Fast seek-based index-count fingerprint for an unpacked official .eff source."""
    counts: set[int] = set()
    meshes_dir = eff_dir / 'meshes'
    if not meshes_dir.is_dir():
        return counts
    is_weapon = eff_dir.name.lower().startswith('wpn_')
    pattern = '*.mesh' if is_weapon else '*_lod0*.mesh'
    for mp in meshes_dir.glob(pattern):
        low_name = mp.name.lower()
        if 'shadow' in low_name or 'vfx' in low_name or 'vxf' in low_name:
            continue
        if is_weapon and '_lod3' in low_name:
            continue
        try:
            with mp.open('rb') as raw_f:
                head = raw_f.read(12)
                if len(head) < 12 or head[:8] != b'EFFMESH\x00':
                    continue
                if struct.unpack_from('<i', head, 8)[0] == 7:
                    f: Any = io.BytesIO(unwrap_effmesh_bytes(head + raw_f.read()))
                    f.seek(12)
                else:
                    f = raw_f
                _read_varint_str(f)  # coordinate
                _read_varint_str(f)  # source
                _read_varint_str(f)  # name
                f.seek(4, 1)  # vertex_count
                for _ in range(12):
                    raw = f.read(4)
                    if len(raw) < 4:
                        raise ValueError('EOF')
                    n = struct.unpack('<i', raw)[0]
                    if n > 0:
                        f.seek(n * 4, 1)
                raw = f.read(4)
                if len(raw) < 4:
                    continue
                icount = struct.unpack('<i', raw)[0]
                if icount >= 100:
                    counts.add(int(icount))
                if icount > 0:
                    f.seek(icount * 4, 1)
                raw = f.read(4)
                if len(raw) == 4:
                    sub_cnt = struct.unpack('<i', raw)[0]
                    for _ in range(max(0, sub_cnt)):
                        rec = f.read(24)
                        if len(rec) < 24:
                            break
                        sub_icount = struct.unpack('<i5I', rec)[2]
                        if sub_icount >= 100:
                            counts.add(int(sub_icount))
        except (OSError, ValueError, struct.error):
            continue
    return counts


def _official_live_ib_hashes(eff_dir: Path) -> set[str]:
    """Compute live DirectX R16/R32 CRC32C IB hashes from an unpacked ``.eff`` package."""
    hashes: set[str] = set()
    meshes_dir = eff_dir / 'meshes'
    if not meshes_dir.is_dir():
        return hashes
    try:
        from studio.pipeline.efmi.texture_hash import crc32c_append
    except ImportError:
        return hashes
    is_weapon = eff_dir.name.lower().startswith('wpn_')
    pattern = '*.mesh' if is_weapon else '*_lod0*.mesh'
    for mp in meshes_dir.glob(pattern):
        if 'shadow' in mp.name.lower():
            continue
        try:
            with mp.open('rb') as raw_f:
                head = raw_f.read(12)
                if len(head) < 12 or head[:8] != b'EFFMESH\x00':
                    continue
                if struct.unpack_from('<i', head, 8)[0] == 7:
                    f: Any = io.BytesIO(unwrap_effmesh_bytes(head + raw_f.read()))
                    f.seek(12)
                else:
                    f = raw_f
                for _ in range(3):
                    _read_varint_str(f)
                f.seek(4, 1)
                for _ in range(12):
                    raw = f.read(4)
                    if len(raw) < 4:
                        raise ValueError('EOF')
                    n = struct.unpack('<i', raw)[0]
                    if n > 0:
                        f.seek(n * 4, 1)
                raw = f.read(4)
                if len(raw) < 4:
                    continue
                icount = struct.unpack('<i', raw)[0]
                if icount <= 0:
                    continue
                raw32 = f.read(icount * 4)
                if len(raw32) < icount * 4:
                    continue
                idx = struct.unpack(f'<{icount}I', raw32)
                raw_ib = struct.pack(f'<{icount}H', *idx) if max(idx, default=0) < 65536 else raw32
                hashes.add(f'{crc32c_append(0, raw_ib):08x}')
        except (OSError, ValueError, struct.error):
            continue
    return hashes


_FINGERPRINT_CACHE: dict[str, set[int]] = {}
_LIVE_HASH_CACHE: dict[str, set[str]] = {}
_StaticFingerprints = dict[str, tuple[frozenset[str], frozenset[int]]]
_IbAliases = dict[str, dict[str, str]]
_STATIC_FP_CACHE: dict[str, tuple[_StaticFingerprints, _IbAliases]] = {}

_AUX_INI_STEMS = frozenset({
    'crossibclassifier',
    'cutoutmask',
    'draw_image',
    'orfix',
    'rabbitfx',
    'mod_rabbitfx',
    'disabled',
    'config',
    'settings',
    'shaderfixes',
})
_GENERIC_PARENT_NAMES = frozenset({
    'dropped-efmi',
    'jobs',
    'efmi-mods',
    'mods',
    'mod_library',
    'downloads',
    'telegram desktop',
    'work',
    'inputs',
    'outputs',
    'exports',
})
_ASCII_ALIAS_RE = re.compile(r'^[a-z0-9_ \-]+$')
_IB_HASH_RE = re.compile(r'^\s*hash\s*=\s*([0-9a-fA-F]{8})\b', re.MULTILINE | re.IGNORECASE)
_ENTRYPOINT_SECTION_RE = re.compile(
    r'^\[TextureOverride[^\]]*EntryPoint[^\]]*\]\s*\n(.*?)(?=^\[|\Z)',
    re.MULTILINE | re.DOTALL | re.IGNORECASE,
)


def _scan_ini_fingerprints(txt: str) -> tuple[set[str], set[int], set[str], set[int]]:
    """Extract ``(entrypoint_hashes, entrypoint_counts, all_hashes, all_counts)``.

    EFMI mods route their *main* interception through framework-generated
    ``[TextureOverride*EntryPoint*]`` sections, while author-written variant
    layers (e.g. ``SiBossVariant_*`` targeting a boss form of the same
    character) declare their own sections.  Treating every hash in the file
    as equally authoritative lets those variant layers outvote the mod's real
    primary target when the two forms share most mesh fingerprints.
    """
    entry_hashes: set[str] = set()
    entry_counts: set[int] = set()
    for block in _ENTRYPOINT_SECTION_RE.findall(txt):
        entry_hashes.update(m.lower() for m in _IB_HASH_RE.findall(block))
        for m in re.finditer(r'match_index_count\s*=\s*(\d+)', block, re.IGNORECASE):
            val = int(m.group(1))
            if val >= 100:
                entry_counts.add(val)
    all_hashes = {m.lower() for m in _IB_HASH_RE.findall(txt)}
    all_counts: set[int] = set()
    for m in re.finditer(r'match_index_count\s*=\s*(\d+)', txt, re.IGNORECASE):
        val = int(m.group(1))
        if val >= 100:
            all_counts.add(val)
    return entry_hashes, entry_counts, all_hashes, all_counts


_REPLACE_PATTERN_RE = re.compile(
    r'^(?P<target>.+?)(?:替换|替換|改|->|→|\s+to\s+)(?P<skin>.+)$',
    re.IGNORECASE,
)


def _load_static_fingerprints(res_root: Path) -> tuple[_StaticFingerprints, _IbAliases]:
    """Load precomputed IB-hash and index-count fingerprints from character_fingerprints.json."""
    key = str(res_root.resolve())
    cached = _STATIC_FP_CACHE.get(key)
    if cached is not None:
        return cached
    out: _StaticFingerprints = {}
    aliases: _IbAliases = {}
    fp_path = res_root / 'config' / 'character_fingerprints.json'
    if fp_path.is_file():
        try:
            doc = json.loads(fp_path.read_text(encoding='utf-8-sig'))
            chars = doc.get('characters') if isinstance(doc, dict) else None
            if isinstance(chars, dict):
                for internal, payload in chars.items():
                    if not isinstance(payload, dict):
                        continue
                    hashes = frozenset(
                        str(h).lower()
                        for h in (payload.get('ib_hashes') or ())
                        if len(str(h)) == 8
                    )
                    counts = frozenset(
                        int(c)
                        for c in (payload.get('index_counts') or ())
                        if int(c) >= 100
                    )
                    name = str(internal).lower()
                    legacy = payload.get('ib_hash_aliases')
                    if isinstance(legacy, dict):
                        aliases[name] = {
                            old.lower(): new.lower() for old, new in legacy.items()
                            if re.fullmatch('[0-9a-fA-F]{8}', old)
                            and isinstance(new, str) and new.lower() in hashes
                        }
                        hashes = hashes.union(aliases[name])
                    out[name] = (hashes, counts)
        except (OSError, ValueError, TypeError):
            pass
    _STATIC_FP_CACHE[key] = out, aliases
    return _STATIC_FP_CACHE[key]


def official_ib_aliases(eff_dir: Path) -> dict[str, str]:
    """Verified older IB -> current IB pairs scoped to this official prefab."""
    _, aliases = _load_static_fingerprints(_default_resource_root())
    internal = eff_dir.stem.lower().removesuffix('_postmodel')
    return aliases.get(internal, {})


def _alias_matches(alias: str, raw_texts: list[str], compact_texts: list[str]) -> bool:
    """Match an alias safely without false substring hits (e.g. 'rossi' inside 'CrossIBClassifier')."""
    alias_low = alias.strip().lower()
    if len(alias_low) < 2:
        return False
    is_ascii = bool(_ASCII_ALIAS_RE.fullmatch(alias_low))
    if is_ascii:
        pattern = re.compile(r'(?<![a-z0-9])' + re.escape(alias_low) + r'(?![a-z0-9])')
        if any(pattern.search(text) for text in raw_texts):
            return True
        compact_alias = re.sub(r'[\s_\-]+', '', alias_low)
        if len(compact_alias) >= 5:
            if any(compact_alias in text for text in compact_texts):
                return True
        return False
    return any(alias_low in text for text in raw_texts)


def _collect_mod_name_texts(mod_dir: Path, inis: list[Path]) -> tuple[list[str], list[str], list[str]]:
    """Collect ``(priority_target_texts, raw_texts, compact_texts)`` for safe alias matching."""
    raw_texts = [mod_dir.name.lower()]
    parent = mod_dir.parent
    if parent != mod_dir and parent.name.lower() not in _GENERIC_PARENT_NAMES:
        raw_texts.append(parent.name.lower())
    for ini in inis[:6]:
        stem = ini.stem.lower()
        if stem not in _AUX_INI_STEMS:
            raw_texts.append(stem)

    priority_targets: list[str] = []
    for text in raw_texts:
        m = _REPLACE_PATTERN_RE.match(text)
        if m:
            prefix = m.group('target').strip()
            if len(prefix) >= 2:
                priority_targets.append(prefix)

    compact_texts = [re.sub(r'[\s_\-]+', '', t) for t in raw_texts]
    return priority_targets, raw_texts, compact_texts


def _pick_best_alias(
    candidates: list[dict[str, Any]],
    priority_targets: list[str],
    raw_texts: list[str],
    compact_texts: list[str],
) -> tuple[str, str] | None:
    """Return ``(id, matched_alias)`` for the strongest alias match among ``candidates``."""
    if priority_targets:
        prio_compact = [re.sub(r'[\s_\-]+', '', t) for t in priority_targets]
        best_prio: tuple[int, str, str] | None = None
        for entry in candidates:
            for alias in entry.get('aliases', []):
                if len(alias) >= 2 and _alias_matches(alias, priority_targets, prio_compact):
                    if best_prio is None or len(alias) > best_prio[0]:
                        best_prio = (len(alias), entry['id'], alias)
        if best_prio is not None:
            return best_prio[1], best_prio[2]

    best_alias: tuple[int, str, str] | None = None
    for entry in candidates:
        for alias in entry.get('aliases', []):
            if len(alias) < 2:
                continue
            if _alias_matches(alias, raw_texts, compact_texts):
                score = len(alias)
                if best_alias is None or score > best_alias[0]:
                    best_alias = (score, entry['id'], alias)
    if best_alias is not None:
        return best_alias[1], best_alias[2]
    return None


class CharacterDetectionBatch:
    """Share the current roster within one request, loading it only for EFMI inputs."""

    def __init__(self) -> None:
        self._roster: list[dict[str, Any]] | None = None

    def detect(self, mod_dir: Path) -> tuple[str | None, str]:
        if self._roster is None:
            self._roster = list_characters()
        return auto_detect_character(None, mod_dir, roster=self._roster)


def auto_detect_character(
    root: Path | None,
    mod_dir: Path,
    parsed: Any = None,
    *,
    roster: list[dict[str, Any]] | None = None,
) -> tuple[str | None, str]:
    """Detect the target character or weapon for a mod by mesh fingerprints or alias match.

    Returns ``(target_id, reason)``.
    """
    res_root, _data_root = _split_roots(root)
    mod_dir = Path(mod_dir).resolve()
    # Batch callers can share one roster for the same root and language.
    if roster is None:
        roster = list_characters(root)
    by_id = {entry['id']: entry for entry in roster}
    static_fps, _ = _load_static_fingerprints(res_root)

    mod_hashes: set[str] = set()
    mod_counts: set[int] = set()
    comp_hashes: set[str] = set()
    comp_counts: set[int] = set()
    inis = sorted(mod_dir.glob('*.ini'), key=lambda p: p.name.lower())
    if not inis and mod_dir.is_dir():
        from studio.core.modular_ini import modular_inis
        _, inis = modular_inis(mod_dir)
    if parsed is not None:
        for comp in getattr(parsed, 'components', {}).values():
            mc = getattr(comp, 'match_index_count', 0) or 0
            if mc >= 100:
                mod_counts.add(int(mc))
                comp_counts.add(int(mc))
            ch = str(getattr(comp, 'hash', '') or '').strip().lower()
            if len(ch) == 8:
                mod_hashes.add(ch)
                comp_hashes.add(ch)
        ini_path = getattr(parsed, 'ini_path', None)
        if ini_path and Path(ini_path).is_file():
            try:
                txt = Path(ini_path).read_text(encoding='utf-8', errors='replace')
                e_h, e_c, a_h, a_c = _scan_ini_fingerprints(txt)
                comp_hashes.update(e_h)
                comp_counts.update(e_c)
                mod_hashes.update(a_h)
                mod_counts.update(a_c)
            except OSError:
                pass
    else:
        for ini in inis[:8]:
            if ini.stem.lower() in ('cutoutmask', 'crossibclassifier', 'draw_image'):
                continue
            try:
                txt = ini.read_text(encoding='utf-8', errors='replace')
            except OSError:
                continue
            e_h, e_c, a_h, a_c = _scan_ini_fingerprints(txt)
            comp_hashes.update(e_h)
            comp_counts.update(e_c)
            mod_hashes.update(a_h)
            mod_counts.update(a_c)

    priority_targets, raw_texts, compact_texts = _collect_mod_name_texts(mod_dir, inis)

    # 1 & 2. Exact EFMI IB-hash and LOD index-count fingerprint matching.
    def _score_against(hashes: set[str], counts: set[int]) -> tuple[list[tuple[int, str]], list[tuple[int, str]]]:
        h_scores: list[tuple[int, str]] = []
        if hashes:
            for entry in roster:
                fp_set: set[str] = set()
                static_h, _ = static_fps.get(entry['internal'].lower(), (frozenset(), frozenset()))
                if static_h:
                    fp_set.update(static_h)
                elif entry.get('has_source'):
                    eff_str = entry['official_package']
                    live_h = _LIVE_HASH_CACHE.get(eff_str)
                    if live_h is None:
                        live_h = _official_live_ib_hashes(Path(eff_str))
                        _LIVE_HASH_CACHE[eff_str] = live_h
                    fp_set.update(live_h)
                if not fp_set:
                    continue
                hits = len(hashes & fp_set)
                if hits > 0:
                    h_scores.append((hits, entry['id']))
            h_scores.sort(key=lambda item: item[0], reverse=True)
        c_scores: list[tuple[int, str]] = []
        if counts:
            for entry in roster:
                fp_set2: set[int] = set()
                _, static_c = static_fps.get(entry['internal'].lower(), (frozenset(), frozenset()))
                if static_c:
                    fp_set2.update(static_c)
                if entry.get('has_source'):
                    eff_str = entry['official_package']
                    local_fp = _FINGERPRINT_CACHE.get(eff_str)
                    if local_fp is None:
                        local_fp = _official_lod0_index_counts(Path(eff_str))
                        _FINGERPRINT_CACHE[eff_str] = local_fp
                    fp_set2.update(local_fp)
                if not fp_set2:
                    continue
                hits = len(counts & fp_set2)
                if hits > 0:
                    c_scores.append((hits, entry['id']))
            c_scores.sort(key=lambda item: item[0], reverse=True)
        return h_scores, c_scores

    # Component entry-point fingerprints are the authoritative primary signal:
    # the EFMI framework routes the mod's *main* interception through these
    # sections, while same-character variant layers (e.g. Si-Dragon's explicit
    # ``SiBossVariant_*`` sections targeting the boss form) live outside the
    # component table.  Scanning the raw INI text mixes those variant hashes
    # into the pot and previously mis-identified the player-form Si-Dragon mod
    # as the boss form (si_boss), binding player-proportioned vertices onto
    # the boss skeleton.  When the component fingerprints alone produce a
    # clear winner, trust them before the whole-file scan.
    if comp_hashes or comp_counts:
        comp_h_scores, comp_c_scores = _score_against(comp_hashes, comp_counts)
        if comp_h_scores and comp_c_scores:
            top_h = comp_h_scores[0]
            top_c = comp_c_scores[0]
            h_clear = len(comp_h_scores) == 1 or top_h[0] > comp_h_scores[1][0]
            c_clear = len(comp_c_scores) == 1 or top_c[0] > comp_c_scores[1][0]
            if (
                top_h[1] == top_c[1]
                and h_clear
                and c_clear
                and top_h[0] >= 2
                and top_c[0] >= 2
            ):
                return top_h[1], tr('characters.detect.mesh_fingerprint', count=top_h[0] + top_c[0])

    hash_scores: list[tuple[int, str]] = []
    if mod_hashes:
        for entry in roster:
            fp_hashes_set: set[str] = set()
            static_h, _ = static_fps.get(entry['internal'].lower(), (frozenset(), frozenset()))
            if static_h:
                fp_hashes_set.update(static_h)
            elif entry.get('has_source'):
                eff_str = entry['official_package']
                live_h = _LIVE_HASH_CACHE.get(eff_str)
                if live_h is None:
                    live_h = _official_live_ib_hashes(Path(eff_str))
                    _LIVE_HASH_CACHE[eff_str] = live_h
                fp_hashes_set.update(live_h)
            if not fp_hashes_set:
                continue
            hits = len(mod_hashes & fp_hashes_set)
            if hits > 0:
                hash_scores.append((hits, entry['id']))
        hash_scores.sort(key=lambda item: item[0], reverse=True)

    count_scores: list[tuple[int, str]] = []
    if mod_counts:
        for entry in roster:
            fp_counts: set[int] = set()
            _, static_counts = static_fps.get(entry['internal'].lower(), (frozenset(), frozenset()))
            if static_counts:
                fp_counts.update(static_counts)
            if entry.get('has_source'):
                eff_str = entry['official_package']
                local_fp = _FINGERPRINT_CACHE.get(eff_str)
                if local_fp is None:
                    local_fp = _official_lod0_index_counts(Path(eff_str))
                    _FINGERPRINT_CACHE[eff_str] = local_fp
                fp_counts.update(local_fp)
            if not fp_counts:
                continue
            hits = len(mod_counts & fp_counts)
            if hits > 0:
                count_scores.append((hits, entry['id']))
        count_scores.sort(key=lambda item: item[0], reverse=True)

    def _select_top_score(scores: list[tuple[int, str]], *, allow_unique_single: bool) -> tuple[int, str] | None:
        if not scores:
            return None
        top_hits = scores[0][0]
        if top_hits == 1:
            if allow_unique_single and len(scores) == 1:
                return scores[0]
            return None
        if len(scores) > 1 and top_hits == scores[1][0]:
            tied_entries = [by_id[cid] for h, cid in scores if h == top_hits and cid in by_id]
            tie_break = _pick_best_alias(tied_entries, priority_targets, raw_texts, compact_texts)
            if tie_break is not None:
                return top_hits, tie_break[0]
            if top_hits < 3:
                return None
        return scores[0]

    best_hash = _select_top_score(hash_scores, allow_unique_single=True)
    best_count = _select_top_score(count_scores, allow_unique_single=False)

    if best_hash and best_count:
        if (
            best_count[1] != best_hash[1]
            and best_count[0] >= best_hash[0] + 2
            and best_count[0] >= 5
        ):
            return best_count[1], tr('characters.detect.mesh_fingerprint', count=best_count[0])
        return best_hash[1], tr('characters.detect.mesh_fingerprint', count=best_hash[0])
    if best_hash:
        return best_hash[1], tr('characters.detect.mesh_fingerprint', count=best_hash[0])
    if best_count:
        return best_count[1], tr('characters.detect.mesh_fingerprint', count=best_count[0])

    # 3. Safe normalized + word-boundary keyword match against folder name, parent, and INI stems.
    matched = _pick_best_alias(roster, priority_targets, raw_texts, compact_texts)
    if matched is not None:
        return matched[0], tr('characters.detect.name_match', alias=matched[1])
    return None, ''
