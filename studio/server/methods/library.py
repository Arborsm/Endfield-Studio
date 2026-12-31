"""library.* methods: EFF mod library scan and lifecycle operations.

The EFF library lives in ``<game_dir>/plugin/mods`` (active) and
``<game_dir>/plugin/mod_library`` (archive). Every mutation emits
``mods.changed`` so connected frontends rescan. Preview images are exposed
through dynamic fs roots, never as raw paths the webview cannot read.
"""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import threading

from studio.core.characters import list_characters
from studio.core.mod_library.activation import (
    activate_mod_in_library,
    archive_mods_to_library,
    deactivate_mod_to_library,
    delete_eff_mod,
)
from studio.core.mod_library.importer import import_eff_source
from studio.core.mod_library.prefs import (
    add_ignored_folder,
    is_folder_ignored,
    list_char_assignments,
    list_ignored_folders,
    list_library_groups,
    remove_ignored_folder,
    save_group_assignments,
)
from studio.core.mod_library.rename import rename_eff_mod
from studio.core.mod_library.scanner import (
    build_char_token_map,
    inactive_base,
    scan_eff_library as scan_raw_eff_library,
)
from studio.core.mod_library.trash import (
    list_eff_trash,
    list_efmi_trash,
    purge_eff_trash,
    purge_efmi_trash,
    restore_eff_mod,
    restore_efmi_mod,
    trash_eff_mod,
    trash_efmi_mod,
)
from studio.core.mod_library.service import (
    LIBRARY_MUTATION_LOCK,
    resolve_plugin_dir,
    scan_eff_library as scan_eff_library_service,
    thumbnail_for,
)
from studio.core.mod_library.switches import load_eff_mod_switches, save_eff_mod_switches
from studio.core.mod_profiles import (
    character_key,
    delete_mod_profile,
    get_mod_profile,
    list_mod_profiles,
    normalized_character,
    save_mod_profile,
)
from studio.i18n import current_language, tr
from studio.server.context import ServerContext
from studio.server.rpc import JsonRpcError, invalid_params

_MUTATION_LOCK = LIBRARY_MUTATION_LOCK
_thumbnail_for = thumbnail_for
inspect_package_optimization: Any = None
estimate_package_plan: Any = None
_TEXDIAG_CACHE_LOCK = threading.Lock()
_TEXDIAG_MOD_CACHE: dict[tuple[str, int, int, int, str, bool, str], dict] = {}
_TEXDIAG_CACHE_MAX_ENTRIES = 2048


def _invalidate_texture_diagnostics_cache() -> None:
    with _TEXDIAG_CACHE_LOCK:
        _TEXDIAG_MOD_CACHE.clear()


def _plugin_dir(ctx: ServerContext, params: dict | None) -> Path:
    try:
        return resolve_plugin_dir(ctx, params)
    except (FileNotFoundError, ValueError) as exc:
        raise invalid_params(str(exc)) from exc


def _scan(ctx: ServerContext, params: dict | None) -> dict:
    try:
        return scan_eff_library_service(ctx, params)
    except (FileNotFoundError, ValueError) as exc:
        raise invalid_params(str(exc)) from exc


def _changed(ctx: ServerContext) -> dict:
    try:
        snap = _scan(ctx, None)
        ctx.notify('mods.changed', snap)
        return snap
    except Exception:  # noqa: BLE001 - Broad catch: notification refresh must not fail mutation
        ctx.notify('mods.changed', {})
        return {}


def _ecosystem_param(params: dict | None) -> str:
    """Return the library ecosystem addressed by a params dict (defaults to EFF)."""
    if isinstance(params, dict):
        eco = str(params.get('ecosystem') or '').strip().lower()
        if 'ecosystem' in params and eco not in ('eff', 'efmi'):
            raise invalid_params('expected eff or efmi for library operation')
        if eco:
            return eco
    return 'eff'


def _efmi_mods_root(ctx: ServerContext) -> Path:
    from studio.ecosystems.efmi.runtime import resolve_efmi_mods_dir

    root = resolve_efmi_mods_dir(ctx)
    if root is None or not root.is_dir():
        raise invalid_params('EFMI Mods directory is not configured')
    return root


def _efmi_scan_changed(ctx: ServerContext) -> dict:
    """Rescan the EFMI library and broadcast the ecosystem-scoped change event."""
    from studio.ecosystems.registry import get_adapter

    try:
        snap = get_adapter('efmi').scan_mods(ctx, force=True)
    except (OSError, ValueError, RuntimeError) as exc:
        ctx.log_warning('efmi.scan', str(exc))
        snap = {}
    ctx.notify('ecosystem.mods.changed', {'ecosystem': 'efmi', 'scan': snap})
    return snap


def _folder_path(
    ctx: ServerContext,
    params: dict,
    *,
    must_exist: bool = True,
    check_ignored: bool = True,
) -> tuple[Path, Path]:
    plugin = _plugin_dir(ctx, params)
    folder = str(params.get('folder') or '')
    in_mods = bool(params.get('inMods', True))
    if not folder or '/' in folder or '\\' in folder or ':' in folder or folder.startswith('.'):
        raise invalid_params('library operation requires a simple "folder" name')
    if check_ignored and is_folder_ignored(ctx.data_root, plugin, folder):
        raise invalid_params(tr('library.errors.ignored_mod', folder=folder))
    base = plugin/'mods' if in_mods else inactive_base(plugin, folder)
    path = (base / folder).resolve()
    if path.parent != base.resolve() or path.name != folder or folder != folder.strip():
        raise invalid_params('folder must be a direct library child, not a link')
    if must_exist and not path.is_dir():
        raise invalid_params(f'mod folder not found: {folder}')
    return plugin, path


def import_into_library(
    ctx: ServerContext,
    targets: list,
    params: dict | None = None,
    *,
    emit: bool = True,
    move_source: bool = False,
) -> list[str]:
    """Module-level EFF import shared by ``library.drop`` and ``gb.download``."""
    with LIBRARY_MUTATION_LOCK:
        plugin = _plugin_dir(ctx, params or {})
        imported = []
        for target in targets:
            imported.extend(
                import_eff_source(
                    Path(target),
                    plugin,
                    overwrite=False,
                    move_source=move_source,
                    data_root=ctx.data_root,
                    origin=str((params or {}).get('origin') or 'imported'),
                )
            )
    if emit:
        _changed(ctx)
    return [str(p) for p in imported]


def _linked_texture(plugin: Path, model: str):
    from studio.textures.packages import model_links
    link = model_links(plugin).get(model.casefold())
    if link and link.get('results', {}).get('textureRevision'):
        return dict(id=link['textureId'], revision=link['results']['textureRevision'],
                    disabled=not link['textureEnabled'])
    return None


def register(registry: dict) -> None:
    """Register ``library.*`` JSON-RPC handlers."""

    def library_scan(ctx: ServerContext, params):
        return _scan(ctx, params if isinstance(params, dict) else None)

    def library_activate(ctx: ServerContext, params):
        if not isinstance(params, dict):
            raise invalid_params('library.activate expects an object')
        exclusive = bool(params.get('exclusive'))
        deactivated_others: list[str] = []
        with LIBRARY_MUTATION_LOCK:
            plugin, path = _folder_path(ctx, params)
            if exclusive and not _linked_texture(plugin, path.name):
                current_scan = scan_raw_eff_library(
                    ctx.resource_root, plugin, force=False, data_root=ctx.data_root
                )
                entries = current_scan.get('entries') or []
                target_entry = next(
                    (e for e in entries if e.get('folder_name') == path.name),
                    None,
                )
                target_char = character_key(target_entry or {})
                if target_char:
                    for e in entries:
                        fname = str(e.get('folder_name') or '')
                        if fname and fname != path.name and e.get('active'):
                            if character_key(e) == target_char:
                                try:
                                    deactivate_mod_to_library(
                                        plugin, fname, data_root=ctx.data_root
                                    )
                                    deactivated_others.append(fname)
                                except (OSError, RuntimeError, ValueError) as exc:
                                    ctx.log_warning(
                                        'library.activate',
                                        f'exclusive deactivate failed for {fname}: {exc}',
                                    )
            result = activate_mod_in_library(
                ctx.resource_root,
                plugin,
                path.name,
                data_root=ctx.data_root,
                enforce_mutex=exclusive,
            )
            if exclusive:
                for fname in result.get('disabled') or []:
                    if fname not in deactivated_others:
                        deactivated_others.append(fname)
        snap = _changed(ctx)
        return {'result': result, 'deactivated': deactivated_others, 'scan': snap,
                'linkedTexture': _linked_texture(plugin, path.name)}

    def library_deactivate(ctx: ServerContext, params):
        if not isinstance(params, dict):
            raise invalid_params('library.deactivate expects an object')
        with LIBRARY_MUTATION_LOCK:
            plugin, path = _folder_path(ctx, params)
            outcome = deactivate_mod_to_library(plugin, path.name, data_root=ctx.data_root)
        snap = _changed(ctx)
        return {'result': outcome, 'scan': snap, 'linkedTexture': _linked_texture(plugin, path.name)}

    def library_archive(ctx: ServerContext, params):
        if not isinstance(params, dict):
            raise invalid_params('library.archive expects an object')
        with LIBRARY_MUTATION_LOCK:
            plugin, path = _folder_path(ctx, params)
            moved = archive_mods_to_library(
                ctx.resource_root, plugin, [path.name], data_root=ctx.data_root
            )
        snap = _changed(ctx)
        return {'moved': moved, 'scan': snap,
                'linkedTexture': _linked_texture(plugin, path.name) if moved['moved'] else None}

    def library_delete(ctx: ServerContext, params):
        if not isinstance(params, dict):
            raise invalid_params('library.delete expects an object')
        if params.get('confirm') is not True:
            raise invalid_params('library.delete requires "confirm": true')
        if _ecosystem_param(params) == 'efmi':
            from studio.ecosystems.efmi.library import delete_efmi_mod, scan_efmi_library

            mod_id = params.get('modId') or params.get('folder')
            if not isinstance(mod_id, str) or not mod_id.strip():
                raise invalid_params('library.delete requires "modId" for EFMI')
            with LIBRARY_MUTATION_LOCK:
                mods_root = _efmi_mods_root(ctx)
                try:
                    if params.get('permanent') is True:
                        delete_efmi_mod(ctx, mod_id, explicit_dir=str(mods_root))
                        trashed = None
                    else:
                        scan = scan_efmi_library(ctx, explicit_dir=str(mods_root))
                        entry = next((e for e in scan['entries'] if e['id'] == mod_id), None)
                        if entry is None:
                            raise ValueError(tr('library.errors.mod_not_found', folder=mod_id))
                        trashed = trash_efmi_mod(
                            ctx.data_root, mods_root, mod_id,
                            char_id=entry['char_id'], char_display=entry['char_display'],
                            size_mb=entry['size_mb'],
                        )
                except (OSError, ValueError, RuntimeError) as exc:
                    raise invalid_params(str(exc)) from exc
            snap = _efmi_scan_changed(ctx)
            return {'deleted': mod_id, 'trashed': trashed, 'scan': snap}
        with LIBRARY_MUTATION_LOCK:
            plugin, path = _folder_path(ctx, params)
            in_mods = bool(params.get('inMods', True))
            try:
                if params.get('permanent') is True:
                    delete_eff_mod(plugin, path.name, in_mods, data_root=ctx.data_root)
                    trashed = None
                else:
                    current = scan_raw_eff_library(
                        ctx.resource_root, plugin, force=False, data_root=ctx.data_root
                    )
                    entry = next((e for e in current['entries'] if e['folder_name'] == path.name
                                  and e['in_mods'] == in_mods), None)
                    if entry is None:
                        raise ValueError(tr('library.errors.mod_not_found', folder=path.name))
                    trashed = trash_eff_mod(
                        ctx.data_root, plugin, path.name, in_mods,
                        char_id=entry['char_id'], char_display=entry['char_display'], size_mb=entry['size_mb'],
                    )
            except (OSError, ValueError, RuntimeError) as exc:
                raise invalid_params(str(exc)) from exc
        snap = _changed(ctx)
        return {'deleted': path.name, 'trashed': trashed, 'scan': snap}

    def library_rename(ctx: ServerContext, params):
        if not isinstance(params, dict):
            raise invalid_params('library.rename expects an object')
        if not str(params.get('folder') or '').strip() or not str(params.get('newName') or '').strip():
            raise invalid_params('library.rename requires "folder" and "newName"')
        with LIBRARY_MUTATION_LOCK:
            plugin, path = _folder_path(ctx, params)
            in_mods = bool(params.get('inMods', True))
            try:
                result = rename_eff_mod(
                    ctx.resource_root,
                    plugin,
                    path.name,
                    str(params['newName']),
                    in_mods,
                    data_root=ctx.data_root,
                )
            except (OSError, RuntimeError, ValueError) as exc:
                raise invalid_params(str(exc)) from exc
        snap = _changed(ctx)
        return {**result, 'scan': snap}

    def library_trash_list(ctx: ServerContext, params):
        if _ecosystem_param(params) == 'efmi':
            return {'items': list_efmi_trash(ctx.data_root, _efmi_mods_root(ctx))}
        try:
            plugin = _plugin_dir(ctx, params)
        except JsonRpcError:
            return {'items': []}
        return {'items': list_eff_trash(ctx.data_root, plugin_dir=plugin)}

    def library_restore(ctx: ServerContext, params):
        if not isinstance(params, dict) or not str(params.get('id') or '').strip():
            raise invalid_params('library.restore requires "id"')
        if _ecosystem_param(params) == 'efmi':
            with LIBRARY_MUTATION_LOCK:
                mods_root = _efmi_mods_root(ctx)
                try:
                    restored = restore_efmi_mod(ctx.data_root, mods_root, str(params['id']))
                except (OSError, RuntimeError, ValueError) as exc:
                    raise invalid_params(str(exc)) from exc
            snap = _efmi_scan_changed(ctx)
            return {'restored': restored, 'scan': snap}
        with LIBRARY_MUTATION_LOCK:
            plugin = _plugin_dir(ctx, params)
            try:
                restored = restore_eff_mod(
                    ctx.data_root,
                    plugin,
                    str(params['id']),
                    root=ctx.resource_root,
                )
            except (OSError, RuntimeError, ValueError) as exc:
                raise invalid_params(str(exc)) from exc
        snap = _changed(ctx)
        return {'restored': restored, 'scan': snap}

    def library_purge(ctx: ServerContext, params):
        if params is not None and not isinstance(params, dict):
            raise invalid_params('library.purge expects an object')
        tid = (params or {}).get('id')
        if params and 'id' in params and (not isinstance(tid, str) or not tid.strip()):
            raise invalid_params('library.purge expects a non-empty trash id or no id')
        eco = _ecosystem_param(params)
        if eco == 'efmi':
            with LIBRARY_MUTATION_LOCK:
                try:
                    purged = purge_efmi_trash(ctx.data_root, _efmi_mods_root(ctx), tid or None)
                except (OSError, ValueError) as exc:
                    raise invalid_params(str(exc)) from exc
            snap = _efmi_scan_changed(ctx)
            return {'purged': purged, 'scan': snap}
        with LIBRARY_MUTATION_LOCK:
            try:
                purged = purge_eff_trash(ctx.data_root, tid or None, plugin_dir=_plugin_dir(ctx, params))
            except (OSError, ValueError) as exc:
                raise invalid_params(str(exc)) from exc
        snap = _changed(ctx)
        return {'purged': purged, 'scan': snap}

    def library_ignore(ctx: ServerContext, params):
        if not isinstance(params, dict):
            raise invalid_params('library.ignore expects an object')
        pattern = str(params.get('pattern') or params.get('folder') or '').strip()
        if not pattern:
            raise invalid_params('library.ignore requires "pattern" or "folder"')
        if _ecosystem_param(params) == 'efmi':
            from studio.core.characters import clean_efmi_folder_name
            from studio.ecosystems.efmi.library import validated_efmi_mod_path

            mods_root = _efmi_mods_root(ctx)
            try:
                with LIBRARY_MUTATION_LOCK:
                    if params.get('folder'):
                        folder = validated_efmi_mod_path(ctx.data_root, mods_root, str(params['folder']))
                        pattern = clean_efmi_folder_name(folder.relative_to(mods_root).parts[0])
                    ignored = add_ignored_folder(ctx.data_root, mods_root, pattern, sync_switcher=False)
            except ValueError as exc:
                raise invalid_params(str(exc)) from exc
            snap = _efmi_scan_changed(ctx)
            return {'ignored_folders': ignored, 'scan': snap}
        plugin = _plugin_dir(ctx, params)
        folder = str(params.get('folder') or '').strip()
        if folder and not any(ch in folder for ch in '*?'):
            _folder_path(ctx, {**params, 'folder': folder}, check_ignored=False)
        try:
            with LIBRARY_MUTATION_LOCK:
                ignored = add_ignored_folder(ctx.data_root, plugin, pattern)
        except ValueError as exc:
            raise invalid_params(str(exc)) from exc
        snap = _changed(ctx)
        return {'ignored_folders': ignored, 'scan': snap}

    def library_unignore(ctx: ServerContext, params):
        if not isinstance(params, dict):
            raise invalid_params('library.unignore expects an object')
        pattern = str(params.get('pattern') or params.get('folder') or '').strip()
        if not pattern:
            raise invalid_params('library.unignore requires "pattern" or "folder"')
        if _ecosystem_param(params) == 'efmi':
            mods_root = _efmi_mods_root(ctx)
            with LIBRARY_MUTATION_LOCK:
                ignored = remove_ignored_folder(ctx.data_root, mods_root, pattern, sync_switcher=False)
            snap = _efmi_scan_changed(ctx)
            return {'ignored_folders': ignored, 'scan': snap}
        plugin = _plugin_dir(ctx, params)
        with LIBRARY_MUTATION_LOCK:
            ignored = remove_ignored_folder(ctx.data_root, plugin, pattern)
        snap = _changed(ctx)
        return {'ignored_folders': ignored, 'scan': snap}

    def library_groups_list(ctx: ServerContext, params):
        if _ecosystem_param(params) != 'eff':
            raise invalid_params('custom groups are only available for EFF')
        plugin = _plugin_dir(ctx, params if isinstance(params, dict) else None)
        return {
            'groups': list_library_groups(ctx.data_root, plugin),
            'char_assignments': list_char_assignments(ctx.data_root, plugin),
        }

    def library_groups_save(ctx: ServerContext, params):
        if _ecosystem_param(params) != 'eff':
            raise invalid_params('custom groups are only available for EFF')
        if not isinstance(params, dict) or not isinstance(params.get('groups'), list):
            raise invalid_params('library.groups.save requires a "groups" array')
        if 'char_assignments' in params and not isinstance(params['char_assignments'], dict):
            raise invalid_params('library.groups.save requires an object for char_assignments')
        plugin = _plugin_dir(ctx, params)
        with LIBRARY_MUTATION_LOCK:
            try:
                groups, assignments = save_group_assignments(
                    ctx.data_root, plugin, params['groups'], params.get('char_assignments')
                )
            except ValueError as exc:
                raise invalid_params(str(exc)) from exc
        return {'groups': groups, 'char_assignments': assignments}

    def library_import(ctx: ServerContext, params):
        if not isinstance(params, dict) or not params.get('sourcePath'):
            raise invalid_params('library.import requires "sourcePath"')
        source = Path(str(params['sourcePath']))
        if not source.exists():
            raise invalid_params(f'import source not found: {source}')
        with LIBRARY_MUTATION_LOCK:
            plugin = _plugin_dir(ctx, params)
            imported = import_eff_source(
                source,
                plugin,
                overwrite=bool(params.get('overwrite')),
                data_root=ctx.data_root,
                origin='imported',
            )
        _changed(ctx)
        return {'imported': [str(p) for p in imported]}

    def library_get_switches(ctx: ServerContext, params):
        if not isinstance(params, dict):
            raise invalid_params('library.getSwitches expects an object')
        _, path = _folder_path(ctx, params)
        return load_eff_mod_switches(path)

    def library_save_switches(ctx: ServerContext, params):
        if not isinstance(params, dict):
            raise invalid_params('library.saveSwitches expects an object')
        ini_path = params.get('iniPath')
        edits = params.get('edits')
        if not ini_path or not isinstance(edits, dict):
            raise invalid_params('library.saveSwitches requires "iniPath" and "edits" object')
        key_switch_enabled = (
            params.get('keySwitchEnabled')
            if isinstance(params.get('keySwitchEnabled'), bool)
            else None
        )
        normalized_edits = {
            str(k): {str(ek): str(ev) for ek, ev in (v or {}).items()}
            for k, v in edits.items()
        }
        with LIBRARY_MUTATION_LOCK:
            saved = save_eff_mod_switches(
                Path(str(ini_path)),
                normalized_edits,
                key_switch_enabled=key_switch_enabled,
            )
        _changed(ctx)
        return {'saved': str(saved)}

    def library_texture_diagnostics(ctx: ServerContext, params):
        """Fast whole-library texture/VRAM diagnostics using DDS and .effres headers only."""
        from studio.core.texture_optimizer import (
            _package_ini_path,
            _texture_linear_settings_from_sections,
            scan_dds_inventory,
        )
        from studio.ecosystems.eff.atlas_repacker import (
            estimate_package_plan as _default_estimate_package_plan,
            inspect_package_optimization as _default_inspect_package_optimization,
        )
        from studio.ecosystems.eff.texture_graph import analyze_graph
        from studio.pipeline.efmi.vanilla_base import _read_ini

        inspect_fn = inspect_package_optimization or _default_inspect_package_optimization
        estimate_fn = estimate_package_plan or _default_estimate_package_plan

        options = params if isinstance(params, dict) else {}
        plugin = _plugin_dir(ctx, options)
        force = bool(options.get('force'))
        mip_policy = str(options.get('mipPolicy') or 'auto').strip().lower()
        if mip_policy not in ('auto', 'keep', 'full'):
            mip_policy = 'auto'
        compress_rgba = options.get('compressRgba', True) is not False
        lang = current_language()
        scan = scan_raw_eff_library(
            ctx.resource_root, plugin, force=force, data_root=ctx.data_root
        )
        entries = scan.get('entries') or []

        def _backup_size(root: Path, name: str) -> float:
            bdir = root / name
            if not bdir.is_dir():
                return 0.0
            total = 0
            for item in bdir.rglob('*'):
                if item.is_file():
                    try:
                        total += item.stat().st_size
                    except OSError:
                        pass
            return round(total / 1048576, 1)

        def _one(entry: dict) -> dict:
            folder = str(entry.get('folder_name') or '')
            root = Path(str(entry.get('path') or ''))
            resolved_root = root.resolve()
            meta_fields = {
                'folder': folder,
                'name': folder,
                'path': str(root),
                'inMods': bool(entry.get('in_mods')),
                'active': bool(entry.get('active')),
                'charId': str(entry.get('char_id') or ''),
                'charDisplay': str(entry.get('char_display') or ''),
                'preview': entry.get('preview') or None,
                'diskMb': float(entry.get('size_mb') or 0.0),
            }

            ini_path = _package_ini_path(resolved_root)
            if ini_path is not None:
                try:
                    st_ini = ini_path.stat()
                    ini_mtime_ns, ini_size = st_ini.st_mtime_ns, st_ini.st_size
                except OSError:
                    ini_mtime_ns, ini_size = 0, 0
            else:
                ini_mtime_ns, ini_size = 0, 0
            try:
                state_mtime_ns = (resolved_root / 'state.ini').stat().st_mtime_ns
            except OSError:
                state_mtime_ns = 0

            mod_key = (
                str(resolved_root),
                ini_mtime_ns,
                ini_size,
                state_mtime_ns,
                mip_policy,
                bool(compress_rgba),
                lang,
            )
            if not force:
                with _TEXDIAG_CACHE_LOCK:
                    cached_diag = _TEXDIAG_MOD_CACHE.get(mod_key)
                if cached_diag is not None:
                    row = dict(meta_fields)
                    row.update(cached_diag)
                    return row

            diag = {
                'textureCount': 0,
                'textureMb': 0.0,
                'meshMb': 0.0,
                'meshGpuMb': 0.0,
                'vramMb': 0.0,
                'lod0Triangles': 0,
                'hasRealLods': False,
                'hasAutoLod': False,
                'hasLodBackup': False,
                'lodLevels': [0],
                'count8k': 0,
                'count4k': 0,
                'mip1Count': 0,
                'largeSingleMipCount': 0,
                'uncompressedCount': 0,
                'estimatedRenderers': 0,
                'uvOccupancyPct': None,
                'uvAnalysisState': 'pending',
                'wrapUnsafeCount': 0,
                'hasTextureBackup': False,
                'textureBackupMb': 0.0,
                'legacyBackupMb': 0.0,
                'optimizedMode': None,
                'riskLevel': 'ok',
                'estimates': {},
                'textureBudget': {},
                'skipReasons': [],
                'error': None,
            }
            dds_map: dict[str, dict | None] | None = None
            try:
                inventory = scan_dds_inventory(resolved_root)
                dds_map = {}
                for item in inventory:
                    item_path = item.get('path')
                    if isinstance(item_path, Path):
                        try:
                            rel_posix = item_path.relative_to(resolved_root).as_posix()
                        except ValueError:
                            continue
                        info_only = {k: v for k, v in item.items() if k != 'path'}
                        dds_map[rel_posix.casefold()] = info_only
                        low_key = rel_posix.lower()
                        if low_key not in dds_map:
                            dds_map[low_key] = info_only
                diag['textureCount'] = len(inventory)
                tex_bytes = sum(int(x.get('size') or 0) for x in inventory)
                diag['textureMb'] = round(tex_bytes / 1048576, 1)
                diag['count8k'] = sum(1 for x in inventory if max(int(x.get('width') or 0), int(x.get('height') or 0)) >= 8192)
                diag['count4k'] = sum(1 for x in inventory if 4096 <= max(int(x.get('width') or 0), int(x.get('height') or 0)) < 8192)
                diag['mip1Count'] = sum(1 for x in inventory if int(x.get('mips') or 1) <= 1 and max(int(x.get('width') or 0), int(x.get('height') or 0)) >= 32)
                diag['largeSingleMipCount'] = sum(
                    1 for x in inventory
                    if int(x.get('mips') or 1) == 1
                    and max(0, int(x.get('size') or 0) - (148 if int(x.get('dxgi') or 0) else 128)) >= 32 * 1024 * 1024
                )
                diag['uncompressedCount'] = sum(1 for x in inventory if x.get('is_uncompressed'))
            except Exception as exc:  # noqa: BLE001 - one bad package must not fail the library scan
                diag['error'] = str(exc)

            try:
                sections = None
                linear_map = None
                graph = None
                if ini_path is not None:
                    _, sections, _ = _read_ini(ini_path)
                    linear_map = _texture_linear_settings_from_sections(sections)
                    graph = analyze_graph(resolved_root, sections)
                quick = inspect_fn(
                    resolved_root,
                    include_uv_analysis=False,
                    data_root=ctx.data_root,
                    resource_root=ctx.resource_root,
                    sections=sections,
                    dds_inventory=dds_map,
                    graph=graph,
                )
                health = quick.get('health') or {}
                diag['meshMb'] = float(health.get('totalMeshMb') or 0.0)
                diag['meshGpuMb'] = float(health.get('totalMeshGpuMb') or 0.0)
                diag['lod0Triangles'] = int(health.get('lod0Triangles') or 0)
                diag['hasRealLods'] = bool(health.get('hasRealLods'))
                diag['hasAutoLod'] = bool(health.get('hasAutoLod'))
                diag['hasLodBackup'] = bool(health.get('hasLodBackup'))
                diag['restoreLodFirst'] = bool(health.get('restoreLodFirst'))
                diag['lodLevels'] = list(health.get('lodLevels') or [0])
                diag['estimatedRenderers'] = int(health.get('estimatedRenderers') or 0)
                diag['hasTextureBackup'] = bool(quick.get('hasTextureBackup'))
                diag['textureBackupMb'] = float(quick.get('textureBackupMb') or 0.0)
                meta = quick.get('atlasRepackMeta') or {}
                if isinstance(meta, dict) and meta.get('mode'):
                    diag['optimizedMode'] = str(meta.get('mode'))
                groups = quick.get('textureGroups') or []
                ready = [g for g in groups if g.get('analysisState') == 'ready' and g.get('uvOccupancyPct') is not None]
                if ready:
                    total_mb = sum(float(g.get('totalMb') or 0.0) for g in ready) or 1.0
                    diag['uvOccupancyPct'] = round(
                        sum(float(g.get('uvOccupancyPct') or 0.0) * float(g.get('totalMb') or 0.0) for g in ready) / total_mb,
                        1,
                    )
                    diag['uvAnalysisState'] = 'cached' if len(ready) < len(groups) else 'ready'
                diag['wrapUnsafeCount'] = sum(1 for g in groups if any(
                    code in ('uv-wrap', 'uv-transform', 'texture_transform') for code in g.get('skipReasons', ())
                ))
                diag['skipReasons'] = sorted({
                    str(reason)
                    for group in groups
                    for reason in (group.get('skipReasons') or ())
                    if str(reason)
                })
                budget = health.get('textureBudget')
                if isinstance(budget, dict):
                    diag['textureBudget'] = dict(budget)
                # One shared planner feeds all six presets, so the numbers a user
                # sees match the optimizer decisions instead of a flat bpp guess.
                plan_estimates = estimate_fn(
                    resolved_root,
                    quick,
                    mip_policy=mip_policy,
                    compress_rgba=compress_rgba,
                    data_root=ctx.data_root,
                    sections=sections,
                    linear_map=linear_map,
                    dds_inventory=dds_map,
                    graph=graph,
                )
                if isinstance(plan_estimates, dict) and plan_estimates:
                    diag['estimates'] = {
                        str(tier): dict(estimate)
                        for tier, estimate in plan_estimates.items()
                        if isinstance(estimate, dict)
                    }
            except Exception:
                # Texture-only diagnostics are still useful for malformed / legacy packages.
                pass

            # Use texture VRAM + estimated GPU vertex/index buffers (not on-disk .effres
            # author snapshots, which are 5-10x larger than actual GPU geometry memory).
            diag['vramMb'] = round(float(diag['textureMb']) + float(diag['meshGpuMb']), 1)
            legacy_mb = _backup_size(root, '.orig_textures_backup')
            diag['legacyBackupMb'] = legacy_mb
            diag['textureBackupMb'] = round(float(diag['textureBackupMb']) + legacy_mb, 1)
            diag['hasTextureBackup'] = bool(diag['hasTextureBackup'] or legacy_mb > 0)
            budget = diag['textureBudget'] if isinstance(diag['textureBudget'], dict) else {}
            mesh_mb = float(diag['meshGpuMb'] or 0.0)
            if budget:
                current_mb = float(budget.get('currentBytes') or 0) / 1048576 + mesh_mb
                worst_mb = float(budget.get('worstBytes') or 0) / 1048576 + mesh_mb
            else:
                # No graph budget: fall back to the measured texture bytes plus
                # the GPU mesh estimate (never to an 8K file-count shortcut).
                current_mb = worst_mb = float(diag['vramMb'] or 0.0)
            if worst_mb >= 600 or current_mb >= 600 or diag['estimatedRenderers'] >= 1000:
                diag['riskLevel'] = 'high'
            elif (
                worst_mb >= 300
                or current_mb >= 300
                or diag['count4k'] >= 4
                or diag['mip1Count'] > 0
                or diag['largeSingleMipCount'] > 0
                or diag['uncompressedCount'] > 0
            ):
                diag['riskLevel'] = 'warn'

            with _TEXDIAG_CACHE_LOCK:
                if len(_TEXDIAG_MOD_CACHE) >= _TEXDIAG_CACHE_MAX_ENTRIES:
                    _TEXDIAG_MOD_CACHE.clear()
                _TEXDIAG_MOD_CACHE[mod_key] = dict(diag)

            row = dict(meta_fields)
            row.update(diag)
            return row

        rows = [_one(entry) for entry in entries]

        active_texture_mb = round(sum(float(r.get('textureMb') or 0.0) for r in rows if r.get('active')), 1)
        all_texture_mb = round(sum(float(r.get('textureMb') or 0.0) for r in rows), 1)
        active_vram_mb = round(sum(float(r.get('vramMb') or 0.0) for r in rows if r.get('active')), 1)
        all_vram_mb = round(sum(float(r.get('vramMb') or 0.0) for r in rows), 1)
        summary = {
            'modCount': len(rows),
            'activeCount': sum(1 for r in rows if r.get('active')),
            'activeTextureMb': active_texture_mb,
            'allTextureMb': all_texture_mb,
            'activeVramMb': active_vram_mb,
            'allVramMb': all_vram_mb,
            'count8k': sum(int(r.get('count8k') or 0) for r in rows),
            'count4k': sum(int(r.get('count4k') or 0) for r in rows),
            'mip1Count': sum(int(r.get('mip1Count') or 0) for r in rows),
            'largeSingleMipCount': sum(int(r.get('largeSingleMipCount') or 0) for r in rows),
            'uncompressedCount': sum(int(r.get('uncompressedCount') or 0) for r in rows),
            'activeCount8k': sum(int(r.get('count8k') or 0) for r in rows if r.get('active')),
            'activeCount4k': sum(int(r.get('count4k') or 0) for r in rows if r.get('active')),
            'activeMip1Count': sum(int(r.get('mip1Count') or 0) for r in rows if r.get('active')),
            'activeLargeSingleMipCount': sum(int(r.get('largeSingleMipCount') or 0) for r in rows if r.get('active')),
            'activeUncompressedCount': sum(int(r.get('uncompressedCount') or 0) for r in rows if r.get('active')),
            'sharedLod0Count': sum(1 for r in rows if not r.get('hasRealLods')),
            'activeSharedLod0Count': sum(1 for r in rows if r.get('active') and not r.get('hasRealLods')),
            'backupMb': round(sum(float(r.get('textureBackupMb') or 0.0) for r in rows), 1),
        }
        budgets = [b for b in (r.get('textureBudget') for r in rows) if isinstance(b, dict) and b]
        if budgets:
            summary['textureBudget'] = {
                'declaredBytes': sum(int(b.get('declaredBytes') or 0) for b in budgets),
                'defaultBytes': sum(int(b.get('defaultBytes') or 0) for b in budgets),
                'currentBytes': sum(int(b.get('currentBytes') or 0) for b in budgets),
                'worstBytes': sum(int(b.get('worstBytes') or 0) for b in budgets),
                'conservative': any(bool(b.get('conservative')) for b in budgets),
            }
        return {'pluginDir': str(plugin), 'entries': rows, 'summary': summary}

    def library_optimize_textures(ctx: ServerContext, params):
        """Run texture optimization as a job over the given mod folders."""
        if not isinstance(params, dict):
            raise invalid_params('library.optimizeTextures expects an object')
        folders = params.get('folders')
        if not isinstance(folders, list) or not folders:
            raise invalid_params(
                'library.optimizeTextures requires a non-empty "folders" list'
            )
        plugin = _plugin_dir(ctx, params)
        mod_dirs = []
        for entry in folders:
            folder = str(entry.get('folder') if isinstance(entry, dict) else entry)
            if not folder or folder.startswith('.') or '/' in folder or '\\' in folder or ':' in folder:
                raise invalid_params(f'Not an EFF model folder: {folder}')
            in_mods = bool(entry.get('inMods', True)) if isinstance(entry, dict) else True
            base = plugin/'mods' if in_mods else inactive_base(plugin, folder)
            candidate = (base / folder).resolve()
            try:
                candidate.relative_to(base.resolve())
            except ValueError as exc:
                raise invalid_params(f'folder escapes library root: {folder}') from exc
            if candidate.is_dir():
                mod_dirs.append(candidate)
        if not mod_dirs:
            raise invalid_params('no valid mod folders to optimize')
        spec = tempfile.NamedTemporaryFile(
            mode='w',
            suffix='.json',
            prefix='texopt-mods-',
            delete=False,
            encoding='utf-8',
        )
        json.dump([str(p) for p in mod_dirs], spec)
        spec.close()
        if getattr(sys, 'frozen', False):
            cmd = [sys.executable, '--texopt-worker', '--mods', spec.name]
        else:
            cli = ctx.resource_root / 'studio' / 'cli' / 'texopt.py'
            cmd = [sys.executable, str(cli), '--mods', spec.name]
        cmd += ['--data-root', str(ctx.data_root), '--delete-mods-file']
        if params.get('backup'):
            cmd.append('--backup')
        if params.get('compressRgba') is False:
            cmd.append('--no-compress')
        if params.get('halfStep'):
            cmd.append('--half-step')
        raw_tier = str(params.get('samplingTier') or params.get('textureTier') or '').strip().lower()
        raw_tier = {'lossless': 'strict', 'tight4k': '4k'}.get(raw_tier, raw_tier)
        legacy_max_dim = 'maxDim' in params and params.get('maxDim') is not None
        if raw_tier:
            # An explicit tier always wins; unknown ids fall back to the default
            # smart preset instead of silently becoming a legacy downscale.
            tier = raw_tier if raw_tier in ('smart', 'strict', '4k', '2k', '1k', 'original') else 'smart'
        elif legacy_max_dim:
            tier = ''
        else:
            tier = 'smart'
        if not tier:
            cmd += ['--max-dim', str(int(params.get('maxDim') or 2048))]
        mip_policy = str(params.get('mipPolicy') or '').strip().lower()
        if mip_policy not in ('auto', 'keep', 'full'):
            legacy_mips = params.get('generateMips')
            mip_policy = ('full' if legacy_mips else 'keep') if isinstance(legacy_mips, bool) else ''
        if mip_policy:
            cmd += ['--mip-policy', mip_policy]
        optimize_textures = params.get('optimizeTextures', True) is not False
        generate_lods = bool(params.get('generateLods'))
        if not optimize_textures and not generate_lods:
            raise invalid_params('enable at least one optimization (textures or LODs)')
        if not optimize_textures:
            cmd.append('--skip-textures')
        if generate_lods:
            cmd.append('--generate-lods')
            lod_preset = str(params.get('lodPreset') or 'quality').strip()
            if lod_preset in ('quality', 'balanced', 'performance'):
                cmd += ['--lod-preset', lod_preset]
            if params.get('lodProtectFace') is False:
                cmd.append('--no-lod-protect-face')
            if params.get('lodProtectHair') is False:
                cmd.append('--no-lod-protect-hair')
        if tier:
            cmd += ['--sampling-tier', tier]
        job = ctx.jobs.start('texopt', cmd, cwd=ctx.resource_root, label='texture-optimize')
        return {'jobId': job.id, 'modCount': len(mod_dirs)}

    def library_drop(ctx: ServerContext, params):
        """Classify dropped paths: import EFF packages or stage EFMI mods."""
        if not isinstance(params, dict) or not isinstance(params.get('paths'), list):
            raise invalid_params('library.drop requires a "paths" list')
        import shutil
        from studio.core.mod_library.drop import classify_and_prepare_drop, find_staged_root
        staging_root = ctx.data_root / 'inputs' / 'efmi-mods' / '_staging'
        staging_root.mkdir(parents=True, exist_ok=True)
        outcomes = []
        total_paths = len(params['paths'])

        def notify(
            path: Path,
            index: int,
            phase: str,
            bytes_done: int = 0,
            bytes_total: int = 0,
        ) -> None:
            try:
                ctx.notify(
                    'drop.progress',
                    {
                        'path': str(path),
                        'name': path.name,
                        'index': index,
                        'total': total_paths,
                        'phase': phase,
                        'bytesDone': bytes_done,
                        'bytesTotal': bytes_total,
                    },
                )
            except OSError:
                pass

        for index, raw in enumerate(params['paths'], 1):
            src_path = Path(str(raw))
            if not src_path.exists():
                outcomes.append({'path': str(raw), 'kind': 'missing'})
                continue
            notify(src_path, index, 'scan')

            def progress(
                phase: str,
                done: int,
                total: int,
                _src: Path = src_path,
                _index: int = index,
            ) -> None:
                notify(_src, _index, phase, done, total)

            try:
                kind, targets, reason = classify_and_prepare_drop(
                    src_path,
                    staging_root,
                    progress=progress,
                )
            except Exception as exc:  # noqa: BLE001 - Broad catch: per-file isolation
                outcomes.append(
                    {'path': str(src_path), 'kind': 'error', 'error': str(exc)[:200]}
                )
                notify(src_path, index, 'error')
                continue
            if kind == 'eff':
                notify(src_path, index, 'import')
                eff_targets = targets or [src_path]
                staged_root = find_staged_root(eff_targets[0], staging_root) if targets else None
                try:
                    imported = import_into_library(
                        ctx,
                        eff_targets,
                        params,
                        emit=False,
                        move_source=staged_root is not None,
                    )
                    outcomes.append(
                        {'path': str(src_path), 'kind': 'eff', 'imported': imported}
                    )
                finally:
                    if staged_root is not None and staged_root.exists():
                        shutil.rmtree(staged_root, ignore_errors=True)
            elif kind == 'efmi':
                outcomes.append(
                    {
                        'path': str(src_path),
                        'kind': 'efmi',
                        'staged': [str(t) for t in targets],
                    }
                )
            else:
                outcomes.append(
                    {
                        'path': str(src_path),
                        'kind': 'unknown',
                        'reason': reason or 'not_mod_dir',
                    }
                )
            notify(src_path, index, 'done')
        if any(o['kind'] == 'eff' for o in outcomes):
            _changed(ctx)
        return {'outcomes': outcomes}

    def library_efmi_batch(ctx: ServerContext, params):
        """Enqueue conversions for all mods found by efmi.scan (or a subset)."""
        if not isinstance(params, dict):
            params = {}
        from studio.core.characters import CharacterDetectionBatch
        from studio.core.mod_library.efmi_scan import scan_efmi_mods_dir
        from studio.server.methods.queue import queue_for
        from studio.ecosystems.efmi.library import matches_efmi_ignore

        base_path = Path(params['dir']).resolve() if params.get('dir') else _efmi_mods_root(ctx)
        ignored = list_ignored_folders(ctx.data_root, base_path)
        mods = [
            mod for mod in scan_efmi_mods_dir(base_path)
            if not matches_efmi_ignore(ignored, Path(mod['path']).relative_to(base_path).as_posix())
        ]
        names = params.get('names')
        if isinstance(names, list) and names:
            mods = [m for m in mods if m.get('name') in names]
        if not mods:
            return {'added': []}
        default_install = str(
            params.get('installDir') or ctx.settings().get('install_dir') or ''
        ).strip()
        items = []
        detector = CharacterDetectionBatch()
        for mod in mods:
            mod_path = Path(mod['path'])
            if params.get('character'):
                det = str(params['character'])
                reason = 'manual'
            else:
                try:
                    det_val, reason_val = detector.detect(mod_path)
                    det = det_val or ''
                    reason = reason_val or ''
                except (OSError, ValueError, RuntimeError):
                    det, reason = '', ''
            item = {
                'modDir': mod['path'],
                'name': mod.get('name', ''),
                'character': det,
                'detectedCharacter': det,
                'detectionReason': reason,
                'enabled': True,
            }
            if default_install:
                item['installDir'] = default_install
            items.append(item)
        return {'added': queue_for(ctx).add(items)}

    def library_profiles_list(ctx: ServerContext, params):
        eco = (
            str((params or {}).get('ecosystem') or '').strip().lower() or None
            if isinstance(params, dict)
            else None
        )
        return {'profiles': list_mod_profiles(ctx.data_root, ecosystem=eco)}

    def library_profiles_save(ctx: ServerContext, params):
        if not isinstance(params, dict) or not str(params.get('name') or '').strip():
            raise invalid_params('library.profiles.save requires "name"')
        name = str(params['name']).strip()
        eco = str(params.get('ecosystem') or 'eff').strip().lower()
        active_mods: list[str] = []
        state_snapshots: dict[str, str] = {}
        if eco == 'eff':
            plugin = _plugin_dir(ctx, params)
            scan = scan_raw_eff_library(
                ctx.resource_root, plugin, force=False, data_root=ctx.data_root
            )
            for e in scan.get('entries') or []:
                if not e.get('active'):
                    continue
                fname = str(e.get('folder_name') or '')
                if not fname:
                    continue
                active_mods.append(fname)
                state_path = Path(str(e.get('path') or '')) / 'state.ini'
                if state_path.is_file():
                    try:
                        state_snapshots[fname] = state_path.read_text(
                            encoding='utf-8',
                            errors='replace',
                        )
                    except OSError:
                        pass
        else:
            from studio.ecosystems.registry import get_adapter
            adapter = get_adapter(eco)
            scan = adapter.scan_mods(ctx, force=False)
            for e in scan.get('entries') or []:
                if e.get('enabled'):
                    mid = str(e.get('id') or e.get('name') or '')
                    if mid:
                        active_mods.append(mid)
        saved = save_mod_profile(
            ctx.data_root,
            name=name,
            ecosystem=eco,
            active_mods=active_mods,
            state_snapshots=state_snapshots,
        )
        return {'profile': saved, 'profiles': list_mod_profiles(ctx.data_root, ecosystem=eco)}

    def library_profiles_apply(ctx: ServerContext, params):
        if not isinstance(params, dict) or not params.get('id'):
            raise invalid_params('library.profiles.apply requires "id"')
        profile = get_mod_profile(ctx.data_root, str(params['id']))
        if profile is None:
            raise invalid_params(f'profile not found: {params["id"]}')
        eco = str(profile.get('ecosystem') or 'eff').lower()
        exclusive = bool(params.get('exclusive', True))
        wanted = {str(x) for x in (profile.get('activeMods') or [])}
        states = profile.get('stateIni') or {}
        activated: list[str] = []
        deactivated: list[str] = []
        if eco == 'eff':
            with LIBRARY_MUTATION_LOCK:
                plugin = _plugin_dir(ctx, params)
                ignored_folders = list_ignored_folders(ctx.data_root, plugin)
                scan = scan_raw_eff_library(
                    ctx.resource_root, plugin, force=False, data_root=ctx.data_root
                )
                entries = scan.get('entries') or []
                active_by_char: dict[str, str] = {}
                for e in entries:
                    fname = str(e.get('folder_name') or '')
                    if not fname:
                        continue
                    is_active = bool(e.get('active'))
                    if is_active and fname not in wanted:
                        try:
                            deactivate_mod_to_library(
                                plugin,
                                fname,
                                data_root=ctx.data_root,
                                ignored_folders=ignored_folders,
                            )
                            deactivated.append(fname)
                        except (OSError, RuntimeError, ValueError) as exc:
                            ctx.log_warning(
                                'library.profiles.apply',
                                f'deactivate {fname}: {exc}',
                            )
                    elif is_active and fname in wanted:
                        cid = str(e.get('char_id') or '')
                        if normalized_character(cid):
                            active_by_char[cid] = fname
                for e in entries:
                    fname = str(e.get('folder_name') or '')
                    if not fname or fname not in wanted:
                        continue
                    if not e.get('active'):
                        cid = str(e.get('char_id') or '')
                        if exclusive and normalized_character(cid):
                            prev_active = active_by_char.get(cid)
                            if prev_active and prev_active != fname:
                                try:
                                    deactivate_mod_to_library(
                                        plugin,
                                        prev_active,
                                        data_root=ctx.data_root,
                                        ignored_folders=ignored_folders,
                                    )
                                    deactivated.append(prev_active)
                                except (OSError, RuntimeError, ValueError) as exc:
                                    ctx.log_warning(
                                        'library.profiles.apply',
                                        f'mutex deactivate {prev_active}: {exc}',
                                    )
                        try:
                            activate_mod_in_library(
                                ctx.resource_root,
                                plugin,
                                fname,
                                data_root=ctx.data_root,
                                ignored_folders=ignored_folders,
                                enforce_mutex=False,
                            )
                            activated.append(fname)
                            if normalized_character(cid):
                                active_by_char[cid] = fname
                        except (OSError, RuntimeError, ValueError) as exc:
                            ctx.log_warning(
                                'library.profiles.apply',
                                f'activate {fname}: {exc}',
                            )
                    if fname in states and isinstance(states[fname], str):
                        dest_state = plugin / 'mods' / fname / 'state.ini'
                        if dest_state.parent.is_dir():
                            try:
                                dest_state.write_text(states[fname], encoding='utf-8')
                            except OSError:
                                pass
            snap = _changed(ctx)
            return {
                'ok': True,
                'profile': profile,
                'activated': activated,
                'deactivated': deactivated,
                'scan': snap,
            }
        if eco == 'bem':
            from studio.ecosystems.bem.library import scan_bem_library, set_bem_mods_enabled_batch

            scan = scan_bem_library(ctx, force=True)
            desired: dict[str, bool] = {}
            for e in scan.get('entries') or []:
                mid = str(e.get('id') or e.get('name') or '')
                if mid:
                    desired[mid] = mid in wanted
            try:
                activated, deactivated = set_bem_mods_enabled_batch(ctx, desired)
            except (OSError, RuntimeError, ValueError) as exc:
                ctx.log_warning('library.profiles.apply', f'bem batch: {exc}')
            snap = scan_bem_library(ctx, force=False)
            ctx.notify('ecosystem.mods.changed', {'ecosystem': 'bem', 'scan': snap})
            return {
                'ok': True,
                'profile': profile,
                'activated': activated,
                'deactivated': deactivated,
                'scan': snap,
            }
        if eco == 'efmi':
            from studio.ecosystems.efmi.library import scan_efmi_library, set_efmi_mod_enabled

            scan = scan_efmi_library(ctx, force=True)
            for e in scan.get('entries') or []:
                mid = str(e.get('id') or e.get('name') or '')
                if not mid:
                    continue
                is_on = bool(e.get('enabled'))
                if is_on and mid not in wanted:
                    try:
                        set_efmi_mod_enabled(ctx, mid, False)
                        deactivated.append(mid)
                    except (OSError, RuntimeError, ValueError) as exc:
                        ctx.log_warning('library.profiles.apply', f'disable efmi/{mid}: {exc}')
                elif not is_on and mid in wanted:
                    try:
                        set_efmi_mod_enabled(ctx, mid, True)
                        activated.append(mid)
                    except (OSError, RuntimeError, ValueError) as exc:
                        ctx.log_warning('library.profiles.apply', f'enable efmi/{mid}: {exc}')
            snap = scan_efmi_library(ctx, force=False)
            ctx.notify('ecosystem.mods.changed', {'ecosystem': 'efmi', 'scan': snap})
            return {
                'ok': True,
                'profile': profile,
                'activated': activated,
                'deactivated': deactivated,
                'scan': snap,
            }
        from studio.ecosystems.registry import get_adapter
        adapter = get_adapter(eco)
        scan = adapter.scan_mods(ctx, force=True)
        for e in scan.get('entries') or []:
            mid = str(e.get('id') or e.get('name') or '')
            if not mid:
                continue
            is_on = bool(e.get('enabled'))
            in_active = bool(e.get('in_active_dir', True))
            if is_on and mid not in wanted:
                try:
                    adapter.set_mod_enabled(ctx, mid, False, in_active_dir=in_active)
                    deactivated.append(mid)
                except (OSError, RuntimeError, ValueError) as exc:
                    ctx.log_warning('library.profiles.apply', f'disable {eco}/{mid}: {exc}')
            elif not is_on and mid in wanted:
                try:
                    adapter.set_mod_enabled(ctx, mid, True, in_active_dir=in_active)
                    activated.append(mid)
                except (OSError, RuntimeError, ValueError) as exc:
                    ctx.log_warning('library.profiles.apply', f'enable {eco}/{mid}: {exc}')
        snap = adapter.scan_mods(ctx, force=True)
        return {
            'ok': True,
            'profile': profile,
            'activated': activated,
            'deactivated': deactivated,
            'scan': snap,
        }

    def library_profiles_delete(ctx: ServerContext, params):
        if not isinstance(params, dict) or not params.get('id'):
            raise invalid_params('library.profiles.delete requires "id"')
        deleted = delete_mod_profile(ctx.data_root, str(params['id']))
        eco = str(params.get('ecosystem') or '').strip().lower() or None
        return {
            'deleted': deleted,
            'profiles': list_mod_profiles(ctx.data_root, ecosystem=eco),
        }

    def library_mod_details(ctx: ServerContext, params):
        if not isinstance(params, dict):
            raise invalid_params('library.modDetails expects an object')
        from studio.core.mod_library.details import inspect_mod_details

        eco = str(params.get('ecosystem') or 'eff').strip().lower()
        if eco not in ('eff', 'efmi', 'bem'):
            raise invalid_params(f'unsupported ecosystem: {eco}')
        plugin = None
        if eco == 'eff':
            plugin, target_path = _folder_path(ctx, params, must_exist=False, check_ignored=False)
            mod_id = str(params.get('folder') or target_path.name)
            in_mods = bool(params.get('inMods', True))
        else:
            raw_path = str(params.get('path') or '').strip()
            if not raw_path:
                raise invalid_params('library.modDetails requires "path" for EFMI/BEM')
            target_path = Path(raw_path)
            mod_id = str(params.get('modId') or target_path.name)
            in_mods = bool(params.get('inActiveDir', True))
        return inspect_mod_details(
            ctx,
            ecosystem=eco,
            mod_path=target_path,
            mod_id=mod_id,
            in_mods=in_mods,
            plugin_dir=plugin,
        )

    def library_update_mod_meta(ctx: ServerContext, params):
        if not isinstance(params, dict):
            raise invalid_params('library.updateModMeta expects an object')
        from studio.core.mod_library.meta_store import update_mod_meta

        eco = str(params.get('ecosystem') or 'eff').strip().lower()
        if eco not in ('eff', 'efmi', 'bem'):
            raise invalid_params(f'unsupported ecosystem: {eco}')
        patch = params.get('patch')
        if not isinstance(patch, dict):
            raise invalid_params('library.updateModMeta requires a "patch" object')
        if eco == 'eff':
            _, target_path = _folder_path(ctx, params, must_exist=False, check_ignored=False)
            mod_id = str(params.get('folder') or target_path.name)
        else:
            raw_path = str(params.get('path') or '').strip()
            if not raw_path:
                raise invalid_params('library.updateModMeta requires "path" for EFMI/BEM')
            target_path = Path(raw_path)
            mod_id = str(params.get('modId') or target_path.name)
        saved = update_mod_meta(ctx.data_root, eco, str(target_path), patch, mod_id=mod_id)
        if eco == 'eff':
            snap = _changed(ctx)
        elif eco == 'efmi':
            snap = _efmi_scan_changed(ctx)
        else:
            from studio.ecosystems.registry import get_adapter
            snap = get_adapter('bem').scan_mods(ctx, force=False)
            ctx.notify('ecosystem.mods.changed', {'ecosystem': 'bem', 'scan': snap})
        return {'meta': saved, 'scan': snap}

    def library_batch_action(ctx: ServerContext, params):
        """Execute activate / deactivate / archive / trash / delete on multiple mods in one pass."""
        if not isinstance(params, dict):
            raise invalid_params('library.batchAction expects an object')
        eco = str(params.get('ecosystem') or 'eff').strip().lower()
        action = str(params.get('action') or '').strip().lower()
        items = params.get('items')
        if eco not in ('eff', 'efmi', 'bem'):
            raise invalid_params(f'unsupported ecosystem: {eco}')
        if action not in ('activate', 'deactivate', 'archive', 'trash', 'delete'):
            raise invalid_params(f'unsupported batch action: {action}')
        if not isinstance(items, list) or not items:
            raise invalid_params('library.batchAction requires a non-empty "items" array')
        if action in ('trash', 'delete') and params.get('confirm') is not True:
            raise invalid_params(f'library.batchAction "{action}" requires "confirm": true')

        succeeded: list[str] = []
        errors: list[dict[str, str]] = []

        if eco == 'eff':
            exclusive = bool(params.get('exclusive', False))
            with LIBRARY_MUTATION_LOCK:
                plugin = _plugin_dir(ctx, params)
                current = scan_raw_eff_library(
                    ctx.resource_root, plugin, force=False, data_root=ctx.data_root
                )
                entry_map = {
                    (str(e.get('folder_name') or ''), bool(e.get('in_mods'))): e
                    for e in (current.get('entries') or [])
                }
                for raw in items:
                    if not isinstance(raw, dict):
                        continue
                    folder = str(raw.get('folder') or raw.get('id') or '').strip()
                    in_mods = bool(raw.get('inMods', True))
                    if not folder:
                        continue
                    try:
                        _, path = _folder_path(ctx, {'folder': folder, 'inMods': in_mods})
                        if action == 'activate':
                            activate_mod_in_library(
                                ctx.resource_root,
                                plugin,
                                path.name,
                                data_root=ctx.data_root,
                                enforce_mutex=exclusive,
                            )
                        elif action in ('deactivate', 'archive'):
                            if in_mods:
                                deactivate_mod_to_library(plugin, path.name, data_root=ctx.data_root)
                        elif action == 'trash':
                            ent = entry_map.get((path.name, in_mods)) or {}
                            trash_eff_mod(
                                ctx.data_root,
                                plugin,
                                path.name,
                                in_mods,
                                char_id=str(ent.get('char_id') or ''),
                                char_display=str(ent.get('char_display') or ''),
                                size_mb=float(ent.get('size_mb') or 0.0),
                            )
                        elif action == 'delete':
                            delete_eff_mod(plugin, path.name, in_mods, data_root=ctx.data_root)
                        succeeded.append(path.name)
                    except (OSError, ValueError, RuntimeError, JsonRpcError) as exc:
                        errors.append({'id': folder, 'error': str(exc)})
            snap = _changed(ctx)
            return {'succeeded': succeeded, 'errors': errors, 'scan': snap}

        if eco == 'efmi':
            from studio.ecosystems.efmi.library import (
                delete_efmi_mod,
                scan_efmi_library,
                set_efmi_mod_enabled,
            )

            with LIBRARY_MUTATION_LOCK:
                mods_root = _efmi_mods_root(ctx)
                scan_before = (
                    scan_efmi_library(ctx, explicit_dir=str(mods_root))
                    if action == 'trash'
                    else {'entries': []}
                )
                entry_map = {str(e.get('id') or ''): e for e in (scan_before.get('entries') or [])}
                for raw in items:
                    if not isinstance(raw, dict):
                        continue
                    mid = str(raw.get('modId') or raw.get('id') or '').strip()
                    if not mid:
                        continue
                    try:
                        if action == 'activate':
                            set_efmi_mod_enabled(ctx, mid, True, explicit_dir=str(mods_root))
                        elif action in ('deactivate', 'archive'):
                            set_efmi_mod_enabled(ctx, mid, False, explicit_dir=str(mods_root))
                        elif action == 'trash':
                            ent = entry_map.get(mid) or {}
                            trash_efmi_mod(
                                ctx.data_root,
                                mods_root,
                                mid,
                                char_id=str(ent.get('char_id') or ''),
                                char_display=str(ent.get('char_display') or ''),
                                size_mb=float(ent.get('size_mb') or 0.0),
                            )
                        elif action == 'delete':
                            delete_efmi_mod(ctx, mid, explicit_dir=str(mods_root))
                        succeeded.append(mid)
                    except (OSError, ValueError, RuntimeError) as exc:
                        errors.append({'id': mid, 'error': str(exc)})
            snap = _efmi_scan_changed(ctx)
            return {'succeeded': succeeded, 'errors': errors, 'scan': snap}

        # BEM batch actions
        from studio.ecosystems.bem.library import (
            delete_bem_mod,
            scan_bem_library,
            set_bem_mods_enabled_batch,
        )

        if action in ('activate', 'deactivate', 'archive'):
            want_on = action == 'activate'
            desired = {
                str(raw.get('modId') or raw.get('id') or '').strip(): want_on
                for raw in items
                if isinstance(raw, dict) and str(raw.get('modId') or raw.get('id') or '').strip()
            }
            act_ids, deact_ids = set_bem_mods_enabled_batch(ctx, desired)
            succeeded = act_ids if want_on else deact_ids
        else:
            for raw in items:
                if not isinstance(raw, dict):
                    continue
                mid = str(raw.get('modId') or raw.get('id') or '').strip()
                if not mid:
                    continue
                try:
                    delete_bem_mod(ctx, mid)
                    succeeded.append(mid)
                except (OSError, ValueError, RuntimeError) as exc:
                    errors.append({'id': mid, 'error': str(exc)})
        snap = scan_bem_library(ctx, force=False)
        ctx.notify('ecosystem.mods.changed', {'ecosystem': 'bem', 'scan': snap})
        return {'succeeded': succeeded, 'errors': errors, 'scan': snap}

    def library_reconvert(ctx: ServerContext, params):
        """Queue one or more installed EFF packages for reconversion from their EFMI source."""
        if not isinstance(params, dict):
            raise invalid_params('library.reconvert expects an object')
        from studio.core.export_manifest import read_export_manifest
        from studio.core.mod_library.drop import classify_and_prepare_drop
        from studio.core.mod_library.meta_store import (
            get_mod_meta,
            resolve_efmi_source,
            update_mod_meta,
        )
        from studio.ecosystems.efmi.runtime import resolve_efmi_mods_dir
        from studio.paths import Work
        from studio.server.methods.queue import queue_for

        raw_targets = params.get('items')
        if not isinstance(raw_targets, list):
            if params.get('folder'):
                raw_targets = [{
                    'folder': params['folder'],
                    'inMods': bool(params.get('inMods', True)),
                    'overrideSourcePath': params.get('overrideSourcePath') or '',
                }]
            else:
                raise invalid_params('library.reconvert requires "folder" or "items"')

        plugin = _plugin_dir(ctx, params)
        efmi_mods_dir = resolve_efmi_mods_dir(ctx)
        staging_root = ctx.data_root / Work.DROPPED
        staging_root.mkdir(parents=True, exist_ok=True)
        auto_start = bool(params.get('autoStart', False))

        queued_entries: list[dict] = []
        skipped: list[dict[str, str]] = []

        for raw in raw_targets:
            if not isinstance(raw, dict) or not raw.get('folder'):
                continue
            folder = str(raw['folder'])
            in_mods = bool(raw.get('inMods', True))
            override_src = str(raw.get('overrideSourcePath') or '').strip()
            try:
                _, pkg_dir = _folder_path(ctx, {'folder': folder, 'inMods': in_mods})
            except JsonRpcError as exc:
                skipped.append({'folder': folder, 'reason': exc.message})
                continue

            manifest = read_export_manifest(pkg_dir)
            meta = get_mod_meta(ctx.data_root, 'eff', str(pkg_dir), mod_id=folder)
            if override_src:
                ov = Path(override_src)
                if not ov.exists():
                    skipped.append({'folder': folder, 'reason': f'source not found: {override_src}'})
                    continue
                update_mod_meta(ctx.data_root, 'eff', str(pkg_dir), {'linked_efmi_path': str(ov.resolve())})
                meta = get_mod_meta(ctx.data_root, 'eff', str(pkg_dir), mod_id=folder)

            src = resolve_efmi_source(
                ctx.data_root,
                manifest=manifest,
                meta=meta,
                efmi_mods_dir=efmi_mods_dir,
                scan_efmi_library_fallback=True,
            )
            if not src.get('canOneClickReconvert') or not src.get('path'):
                skipped.append({'folder': folder, 'reason': 'efmi_source_missing'})
                continue

            resolved_src = Path(str(src['path']))
            mod_dir_for_convert: Path | None = None
            if resolved_src.is_file():
                try:
                    kind, targets, _reason = classify_and_prepare_drop(resolved_src, staging_root)
                except Exception as exc:  # noqa: BLE001
                    skipped.append({'folder': folder, 'reason': str(exc)[:180]})
                    continue
                if kind != 'efmi' or not targets:
                    skipped.append({'folder': folder, 'reason': 'archive_no_efmi'})
                    continue
                if len(targets) == 1:
                    mod_dir_for_convert = Path(targets[0])
                else:
                    efmi_name = str(src.get('efmiName') or folder).casefold()
                    matched = next(
                        (Path(t) for t in targets if Path(t).name.casefold() == efmi_name),
                        Path(targets[0]),
                    )
                    mod_dir_for_convert = matched
            elif resolved_src.is_dir():
                mod_dir_for_convert = resolved_src

            if mod_dir_for_convert is None or not mod_dir_for_convert.is_dir():
                skipped.append({'folder': folder, 'reason': 'efmi_source_missing'})
                continue

            saved_opts = (
                dict(manifest.get('convert_options'))
                if isinstance(manifest, dict) and isinstance(manifest.get('convert_options'), dict)
                else {}
            )
            character = str((manifest or {}).get('character') or saved_opts.get('character') or '')
            install_base = str(pkg_dir.parent)
            q_item: dict = {
                **saved_opts,
                'modDir': str(mod_dir_for_convert),
                'name': folder,
                'character': character,
                'installDir': install_base,
                'forceOut': True,
                'targetEcosystem': 'eff',
                'enabled': True,
            }
            if src.get('archiveId'):
                q_item['sourceArchiveId'] = src['archiveId']
            if src.get('originPath'):
                q_item['sourceOriginPath'] = src['originPath']
            if src.get('gbModId'):
                q_item['sourceGbModId'] = int(src['gbModId'])
            if src.get('gbFileId'):
                q_item['sourceGbFileId'] = int(src['gbFileId'])
            queued_entries.append(q_item)

        added, duplicates = queue_for(ctx).add_detailed(queued_entries) if queued_entries else ([], [])
        started = False
        if auto_start and added:
            started = queue_for(ctx).start()
        return {
            'added': added,
            'duplicates': duplicates,
            'skipped': skipped,
            'started': started,
        }

    def library_source_archive_summary(ctx: ServerContext, params):
        del params
        from studio.core.mod_library.source_archive import source_archive_summary
        return source_archive_summary(ctx.data_root, ctx.settings())

    def library_source_archive_clear(ctx: ServerContext, params):
        del params
        from studio.core.mod_library.source_archive import clear_source_archive, source_archive_summary
        res = clear_source_archive(ctx.data_root)
        return {**res, 'summary': source_archive_summary(ctx.data_root, ctx.settings())}

    def library_source_archive_remove(ctx: ServerContext, params):
        if not isinstance(params, dict) or not params.get('archiveId'):
            raise invalid_params('library.sourceArchive.remove requires "archiveId"')
        from studio.core.mod_library.source_archive import remove_archived_source, source_archive_summary
        res = remove_archived_source(ctx.data_root, str(params['archiveId']))
        return {**res, 'summary': source_archive_summary(ctx.data_root, ctx.settings())}

    registry['library.scan'] = library_scan
    registry['library.activate'] = library_activate
    registry['library.deactivate'] = library_deactivate
    registry['library.archive'] = library_archive
    registry['library.delete'] = library_delete
    registry['library.import'] = library_import
    registry['library.getSwitches'] = library_get_switches
    registry['library.saveSwitches'] = library_save_switches
    registry['library.textureDiagnostics'] = library_texture_diagnostics
    registry['library.optimizeTextures'] = library_optimize_textures
    registry['library.drop'] = library_drop
    registry['library.efmiBatch'] = library_efmi_batch
    registry['library.profiles.list'] = library_profiles_list
    registry['library.profiles.save'] = library_profiles_save
    registry['library.profiles.apply'] = library_profiles_apply
    registry['library.profiles.delete'] = library_profiles_delete
    registry['library.rename'] = library_rename
    registry['library.trash.list'] = library_trash_list
    registry['library.restore'] = library_restore
    registry['library.purge'] = library_purge
    registry['library.ignore'] = library_ignore
    registry['library.unignore'] = library_unignore
    registry['library.groups.list'] = library_groups_list
    registry['library.groups.save'] = library_groups_save
    registry['library.modDetails'] = library_mod_details
    registry['library.updateModMeta'] = library_update_mod_meta
    registry['library.batchAction'] = library_batch_action
    registry['library.reconvert'] = library_reconvert
    registry['library.sourceArchive.summary'] = library_source_archive_summary
    registry['library.sourceArchive.clear'] = library_source_archive_clear
    registry['library.sourceArchive.remove'] = library_source_archive_remove
