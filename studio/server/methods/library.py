"""library.* methods: EFF mod library scan and lifecycle operations.

The EFF library lives in ``<game_dir>/plugin/mods`` (active) and
``<game_dir>/plugin/mod_library`` (archive). Every mutation emits
``mods.changed`` so connected frontends rescan. Preview images are exposed
through dynamic fs roots, never as raw paths the webview cannot read.
"""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import tempfile
import threading
import time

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
    save_char_assignments,
    save_library_groups,
)
from studio.core.mod_library.rename import rename_eff_mod
from studio.core.mod_library.scanner import scan_eff_library as scan_raw_eff_library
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
from studio.core.texture_optimizer import estimate_direct_resize_mb, scan_dds_inventory
from studio.ecosystems.eff.atlas_repacker import inspect_package_optimization
from studio.core.mod_profiles import (
    delete_mod_profile,
    get_mod_profile,
    list_mod_profiles,
    save_mod_profile,
)
from studio.i18n import current_language, tr
from studio.server.context import ServerContext
from studio.server.rpc import invalid_params

_MUTATION_LOCK = LIBRARY_MUTATION_LOCK
_thumbnail_for = thumbnail_for
_TEXDIAG_CACHE_LOCK = threading.Lock()
_TEXDIAG_CACHE: dict[tuple[str, str], tuple[float, dict]] = {}
_TEXDIAG_CACHE_TTL_SECONDS = 20.0


def _invalidate_texture_diagnostics_cache() -> None:
    with _TEXDIAG_CACHE_LOCK:
        _TEXDIAG_CACHE.clear()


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
    _invalidate_texture_diagnostics_cache()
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
    except Exception:  # noqa: BLE001 - notification refresh must not fail mutation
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
    if not folder or '/' in folder or '\\' in folder or folder in ('.', '..'):
        raise invalid_params('library operation requires a simple "folder" name')
    if check_ignored and is_folder_ignored(ctx.data_root, plugin, folder):
        raise invalid_params(tr('library.errors.ignored_mod', folder=folder))
    base = plugin / ('mods' if in_mods else 'mod_library')
    path = (base / folder).resolve()
    try:
        path.relative_to(base.resolve())
    except ValueError as exc:
        raise invalid_params('folder escapes the library root') from exc
    if must_exist and not path.is_dir():
        raise invalid_params(f'mod folder not found: {folder}')
    return plugin, path


def import_into_library(
    ctx: ServerContext,
    targets: list,
    params: dict | None = None,
) -> list[str]:
    """Module-level EFF import shared by ``library.drop`` and ``gb.download``."""
    with LIBRARY_MUTATION_LOCK:
        plugin = _plugin_dir(ctx, params or {})
        imported = []
        for target in targets:
            imported.extend(import_eff_source(Path(target), plugin, overwrite=False))
    _changed(ctx)
    return [str(p) for p in imported]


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
            if exclusive:
                current_scan = scan_raw_eff_library(
                    ctx.resource_root, plugin, force=False, data_root=ctx.data_root
                )
                entries = current_scan.get('entries') or []
                target_entry = next(
                    (e for e in entries if e.get('folder_name') == path.name),
                    None,
                )
                target_char = (
                    str((target_entry or {}).get('char_display') or '').strip().casefold()
                )
                if target_char and target_char not in ('-', '—', '未知', 'unknown'):
                    for e in entries:
                        fname = str(e.get('folder_name') or '')
                        if fname and fname != path.name and e.get('active'):
                            peer_char = str(e.get('char_display') or '').strip().casefold()
                            if peer_char == target_char:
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
                ctx.resource_root, plugin, path.name, data_root=ctx.data_root
            )
        snap = _changed(ctx)
        return {'result': result, 'deactivated': deactivated_others, 'scan': snap}

    def library_deactivate(ctx: ServerContext, params):
        if not isinstance(params, dict):
            raise invalid_params('library.deactivate expects an object')
        with LIBRARY_MUTATION_LOCK:
            plugin, path = _folder_path(ctx, params)
            outcome = deactivate_mod_to_library(plugin, path.name, data_root=ctx.data_root)
        snap = _changed(ctx)
        return {'result': outcome, 'scan': snap}

    def library_archive(ctx: ServerContext, params):
        if not isinstance(params, dict):
            raise invalid_params('library.archive expects an object')
        with LIBRARY_MUTATION_LOCK:
            plugin, path = _folder_path(ctx, params)
            moved = archive_mods_to_library(
                ctx.resource_root, plugin, [path.name], data_root=ctx.data_root
            )
        snap = _changed(ctx)
        return {'moved': moved, 'scan': snap}

    def library_delete(ctx: ServerContext, params):
        if not isinstance(params, dict):
            raise invalid_params('library.delete expects an object')
        if params.get('confirm') is not True:
            raise invalid_params('library.delete requires "confirm": true')
        if _ecosystem_param(params) == 'efmi':
            from studio.ecosystems.efmi.library import delete_efmi_mod

            mod_id = str(params.get('modId') or params.get('folder') or '').strip()
            if not mod_id:
                raise invalid_params('library.delete requires "modId" for EFMI')
            with LIBRARY_MUTATION_LOCK:
                mods_root = _efmi_mods_root(ctx)
                if params.get('permanent') is True:
                    try:
                        delete_efmi_mod(ctx, mod_id)
                    except (OSError, ValueError, RuntimeError) as exc:
                        raise invalid_params(str(exc)) from exc
                    trashed = None
                else:
                    entry = None
                    try:
                        from studio.ecosystems.registry import get_adapter

                        cur = get_adapter('efmi').scan_mods(ctx, force=False)
                        entry = next(
                            (e for e in cur.get('entries') or [] if e.get('id') == mod_id),
                            None,
                        )
                    except Exception:  # noqa: BLE001 - metadata is best effort
                        entry = None
                    try:
                        trashed = trash_efmi_mod(
                            ctx.data_root,
                            mods_root,
                            mod_id,
                            char_id=str((entry or {}).get('char_id') or ''),
                            char_display=str((entry or {}).get('char_display') or ''),
                            size_mb=float((entry or {}).get('size_mb') or 0.0),
                        )
                    except (OSError, ValueError, RuntimeError) as exc:
                        raise invalid_params(str(exc)) from exc
            snap = _efmi_scan_changed(ctx)
            return {'deleted': mod_id, 'trashed': trashed, 'scan': snap}
        with LIBRARY_MUTATION_LOCK:
            plugin, path = _folder_path(ctx, params)
            in_mods = bool(params.get('inMods', True))
            if params.get('permanent') is True:
                delete_eff_mod(plugin, path.name, in_mods, data_root=ctx.data_root)
                trashed = None
            else:
                entry = None
                try:
                    current = scan_raw_eff_library(
                        ctx.resource_root, plugin, force=False, data_root=ctx.data_root
                    )
                    entry = next(
                        (
                            e
                            for e in current.get('entries') or []
                            if e.get('folder_name') == path.name
                            and bool(e.get('in_mods')) == in_mods
                        ),
                        None,
                    )
                except Exception:  # noqa: BLE001 - metadata is best effort
                    entry = None
                trashed = trash_eff_mod(
                    ctx.data_root,
                    plugin,
                    path.name,
                    in_mods,
                    char_id=str((entry or {}).get('char_id') or ''),
                    char_display=str((entry or {}).get('char_display') or ''),
                    size_mb=float((entry or {}).get('size_mb') or 0.0),
                )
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
            return {'items': list_efmi_trash(ctx.data_root)}
        plugin: Path | None = None
        try:
            plugin = _plugin_dir(ctx, params if isinstance(params, dict) else None)
        except Exception:
            plugin = None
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
        tid = str(params.get('id') or '').strip() if isinstance(params, dict) else ''
        eco = _ecosystem_param(params)
        if eco == 'efmi':
            with LIBRARY_MUTATION_LOCK:
                try:
                    purged = purge_efmi_trash(ctx.data_root, tid or None)
                except (OSError, ValueError) as exc:
                    raise invalid_params(str(exc)) from exc
            snap = _efmi_scan_changed(ctx)
            return {'purged': purged, 'scan': snap}
        with LIBRARY_MUTATION_LOCK:
            try:
                purged = purge_eff_trash(ctx.data_root, tid or None)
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

            mods_root = _efmi_mods_root(ctx)
            folder = str(params.get('folder') or '').strip()
            if folder and not any(ch in folder for ch in '*?'):
                candidate = (mods_root / folder.replace('\\', '/')).resolve()
                try:
                    candidate.relative_to(mods_root)
                except ValueError as exc:
                    raise invalid_params('folder escapes the EFMI Mods directory') from exc
                if not candidate.is_dir():
                    raise invalid_params(f'mod folder not found: {folder}')
                top = folder.replace('\\', '/').strip('/').split('/', 1)[0]
                pattern = clean_efmi_folder_name(top) or top
            try:
                ignored = add_ignored_folder(ctx.data_root, mods_root, pattern)
            except ValueError as exc:
                raise invalid_params(str(exc)) from exc
            snap = _efmi_scan_changed(ctx)
            return {'ignored_folders': ignored, 'scan': snap}
        plugin = _plugin_dir(ctx, params)
        folder = str(params.get('folder') or '').strip()
        if folder and not any(ch in folder for ch in '*?'):
            _folder_path(ctx, {**params, 'folder': folder}, check_ignored=False)
        try:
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
            ignored = remove_ignored_folder(ctx.data_root, mods_root, pattern)
            snap = _efmi_scan_changed(ctx)
            return {'ignored_folders': ignored, 'scan': snap}
        plugin = _plugin_dir(ctx, params)
        ignored = remove_ignored_folder(ctx.data_root, plugin, pattern)
        snap = _changed(ctx)
        return {'ignored_folders': ignored, 'scan': snap}

    def library_groups_list(ctx: ServerContext, params):
        plugin = _plugin_dir(ctx, params if isinstance(params, dict) else None)
        return {
            'groups': list_library_groups(ctx.data_root, plugin),
            'char_assignments': list_char_assignments(ctx.data_root, plugin),
        }

    def library_groups_save(ctx: ServerContext, params):
        if not isinstance(params, dict) or not isinstance(params.get('groups'), list):
            raise invalid_params('library.groups.save requires a "groups" array')
        plugin = _plugin_dir(ctx, params)
        groups = save_library_groups(ctx.data_root, plugin, params['groups'])
        assignments = list_char_assignments(ctx.data_root, plugin)
        if isinstance(params.get('char_assignments'), dict):
            assignments = save_char_assignments(
                ctx.data_root, plugin, params['char_assignments']
            )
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
        plugin = _plugin_dir(ctx, params if isinstance(params, dict) else None)
        force = bool((params or {}).get('force')) if isinstance(params, dict) else False
        cache_key = (str(plugin), current_language())
        now = time.monotonic()
        if not force:
            with _TEXDIAG_CACHE_LOCK:
                hit = _TEXDIAG_CACHE.get(cache_key)
                if hit is not None and (now - hit[0]) < _TEXDIAG_CACHE_TTL_SECONDS:
                    return hit[1]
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
            row = {
                'folder': folder,
                'name': folder,
                'path': str(root),
                'inMods': bool(entry.get('in_mods')),
                'active': bool(entry.get('active')),
                'charId': str(entry.get('char_id') or ''),
                'charDisplay': str(entry.get('char_display') or ''),
                'preview': entry.get('preview') or None,
                'diskMb': float(entry.get('size_mb') or 0.0),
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
                'error': None,
            }
            try:
                inventory = scan_dds_inventory(root)
                row['textureCount'] = len(inventory)
                tex_bytes = sum(int(x.get('size') or 0) for x in inventory)
                row['textureMb'] = round(tex_bytes / 1048576, 1)
                row['count8k'] = sum(1 for x in inventory if max(int(x.get('width') or 0), int(x.get('height') or 0)) >= 8192)
                row['count4k'] = sum(1 for x in inventory if 4096 <= max(int(x.get('width') or 0), int(x.get('height') or 0)) < 8192)
                row['mip1Count'] = sum(1 for x in inventory if int(x.get('mips') or 1) <= 1 and max(int(x.get('width') or 0), int(x.get('height') or 0)) >= 32)
                row['largeSingleMipCount'] = sum(
                    1 for x in inventory
                    if int(x.get('mips') or 1) == 1
                    and max(0, int(x.get('size') or 0) - (148 if int(x.get('dxgi') or 0) else 128)) >= 32 * 1024 * 1024
                )
                row['uncompressedCount'] = sum(1 for x in inventory if x.get('is_uncompressed'))
                row['estimates'] = {
                    'lossless': estimate_direct_resize_mb(inventory, max_dim=0),
                    '4k': estimate_direct_resize_mb(inventory, max_dim=4096),
                    '2k': estimate_direct_resize_mb(inventory, max_dim=2048),
                    '1k': estimate_direct_resize_mb(inventory, max_dim=1024),
                }
            except Exception as exc:  # noqa: BLE001 - one bad package must not fail the library scan
                row['error'] = str(exc)

            try:
                quick = inspect_package_optimization(
                    root,
                    include_uv_analysis=False,
                    data_root=ctx.data_root,
                    resource_root=ctx.resource_root,
                )
                health = quick.get('health') or {}
                row['meshMb'] = float(health.get('totalMeshMb') or 0.0)
                row['meshGpuMb'] = float(health.get('totalMeshGpuMb') or 0.0)
                row['lod0Triangles'] = int(health.get('lod0Triangles') or 0)
                row['hasRealLods'] = bool(health.get('hasRealLods'))
                row['hasAutoLod'] = bool(health.get('hasAutoLod'))
                row['hasLodBackup'] = bool(health.get('hasLodBackup'))
                row['lodLevels'] = list(health.get('lodLevels') or [0])
                row['estimatedRenderers'] = int(health.get('estimatedRenderers') or 0)
                row['hasTextureBackup'] = bool(quick.get('hasTextureBackup'))
                row['textureBackupMb'] = float(quick.get('textureBackupMb') or 0.0)
                meta = quick.get('atlasRepackMeta') or {}
                if isinstance(meta, dict) and meta.get('mode'):
                    row['optimizedMode'] = str(meta.get('mode'))
                groups = quick.get('textureGroups') or []
                ready = [g for g in groups if g.get('analysisState') == 'ready' and g.get('uvOccupancyPct') is not None]
                if ready:
                    total_mb = sum(float(g.get('totalMb') or 0.0) for g in ready) or 1.0
                    row['uvOccupancyPct'] = round(
                        sum(float(g.get('uvOccupancyPct') or 0.0) * float(g.get('totalMb') or 0.0) for g in ready) / total_mb,
                        1,
                    )
                    row['uvAnalysisState'] = 'cached' if len(ready) < len(groups) else 'ready'
                    # Fold cached UV-atlas packing savings into estimates when they beat direct resize.
                    uv_lossless_saved = round(
                        sum(float((g.get('losslessTarget') or {}).get('savedMb') or 0.0) for g in ready),
                        1,
                    )
                    uv_tight4k_saved = round(
                        sum(
                            float(
                                ((g.get('tight4kTarget') or g.get('losslessTarget')) or {}).get('savedMb')
                                or 0.0
                            )
                            for g in ready
                        ),
                        1,
                    )
                    if uv_lossless_saved > float((row['estimates'].get('lossless') or {}).get('savedMb') or 0.0):
                        row['estimates']['lossless'] = {
                            'beforeMb': row['textureMb'],
                            'afterMb': round(max(0.0, row['textureMb'] - uv_lossless_saved), 1),
                            'savedMb': uv_lossless_saved,
                            'candidates': sum(1 for g in ready if (g.get('losslessTarget') or {}).get('savedMb')),
                        }
                    if uv_tight4k_saved > float((row['estimates'].get('4k') or {}).get('savedMb') or 0.0):
                        row['estimates']['4k'] = {
                            'beforeMb': row['textureMb'],
                            'afterMb': round(max(0.0, row['textureMb'] - uv_tight4k_saved), 1),
                            'savedMb': uv_tight4k_saved,
                            'candidates': sum(
                                1 for g in ready if ((g.get('tight4kTarget') or g.get('losslessTarget')) or {}).get('savedMb')
                            ),
                        }
                row['wrapUnsafeCount'] = sum(1 for g in groups if g.get('wrapUnsafe'))
            except Exception:
                # Texture-only diagnostics are still useful for malformed / legacy packages.
                pass

            # Use texture VRAM + estimated GPU vertex/index buffers (not on-disk .effres
            # author snapshots, which are 5-10x larger than actual GPU geometry memory).
            row['vramMb'] = round(float(row['textureMb']) + float(row['meshGpuMb']), 1)
            legacy_mb = _backup_size(root, '.orig_textures_backup')
            row['legacyBackupMb'] = legacy_mb
            row['textureBackupMb'] = round(float(row['textureBackupMb']) + legacy_mb, 1)
            row['hasTextureBackup'] = bool(row['hasTextureBackup'] or legacy_mb > 0)
            if row['count8k'] > 0 or row['textureMb'] >= 600 or row['estimatedRenderers'] >= 1000:
                row['riskLevel'] = 'high'
            elif row['textureMb'] >= 300 or row['count4k'] >= 4 or row['mip1Count'] > 0 or row['largeSingleMipCount'] > 0 or row['uncompressedCount'] > 0:
                row['riskLevel'] = 'warn'
            return row

        with ThreadPoolExecutor(max_workers=4, thread_name_prefix='lib-texdiag') as pool:
            rows = list(pool.map(_one, entries))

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
        result = {'pluginDir': str(plugin), 'entries': rows, 'summary': summary}
        with _TEXDIAG_CACHE_LOCK:
            _TEXDIAG_CACHE[cache_key] = (time.monotonic(), result)
        return result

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
            in_mods = bool(entry.get('inMods', True)) if isinstance(entry, dict) else True
            base = plugin / ('mods' if in_mods else 'mod_library')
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
        cmd += [
            '--max-dim', str(int(params.get('maxDim') or 2048)),
            '--data-root', str(ctx.data_root),
            '--delete-mods-file',
        ]
        if params.get('backup'):
            cmd.append('--backup')
        if params.get('compressRgba') is False:
            cmd.append('--no-compress')
        if params.get('halfStep'):
            cmd.append('--half-step')
        if params.get('generateMips'):
            cmd.append('--generate-mips')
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
        tier = str(params.get('samplingTier') or '').strip()
        if tier in ('lossless', '4k', '2k', '1k'):
            cmd += ['--sampling-tier', tier]
        job = ctx.jobs.start('texopt', cmd, cwd=ctx.resource_root, label='texture-optimize')
        return {'jobId': job.id, 'modCount': len(mod_dirs)}

    def library_drop(ctx: ServerContext, params):
        """Classify dropped paths: import EFF packages or stage EFMI mods."""
        if not isinstance(params, dict) or not isinstance(params.get('paths'), list):
            raise invalid_params('library.drop requires a "paths" list')
        from studio.core.mod_library.drop import classify_and_prepare_drop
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
                imported = import_into_library(ctx, targets or [src_path], params)
                outcomes.append(
                    {'path': str(src_path), 'kind': 'eff', 'imported': imported}
                )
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
        from studio.core.characters import auto_detect_character
        from studio.core.mod_library.efmi_scan import scan_efmi_mods_dir
        from studio.server.methods.queue import queue_for
        base = (
            params.get('dir')
            or ctx.settings().get('efmi_mods_dir')
            or str(ctx.data_root / 'inputs' / 'efmi-mods')
        )
        base_path = Path(str(base)).resolve()
        mods = scan_efmi_mods_dir(base_path)
        from studio.ecosystems.efmi.library import is_efmi_folder_ignored

        def _is_ignored(mod: dict) -> bool:
            try:
                rel = Path(str(mod['path'])).resolve().relative_to(base_path).as_posix()
            except ValueError:
                return False
            return is_efmi_folder_ignored(ctx.data_root, base_path, rel)

        mods = [m for m in mods if not _is_ignored(m)]
        names = params.get('names')
        if isinstance(names, list) and names:
            mods = [m for m in mods if m.get('name') in names]
        if not mods:
            return {'added': []}
        default_install = str(
            params.get('installDir') or ctx.settings().get('install_dir') or ''
        ).strip()
        items = []
        for mod in mods:
            mod_path = Path(mod['path'])
            if params.get('character'):
                det = str(params['character'])
                reason = 'manual'
            else:
                try:
                    det_val, reason_val = auto_detect_character(None, mod_path)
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
        wanted = {str(x) for x in (profile.get('activeMods') or [])}
        states = profile.get('stateIni') or {}
        activated: list[str] = []
        deactivated: list[str] = []
        if eco == 'eff':
            with LIBRARY_MUTATION_LOCK:
                plugin = _plugin_dir(ctx, params)
                scan = scan_raw_eff_library(
                    ctx.resource_root, plugin, force=True, data_root=ctx.data_root
                )
                entries = scan.get('entries') or []
                for e in entries:
                    fname = str(e.get('folder_name') or '')
                    if not fname:
                        continue
                    is_active = bool(e.get('active'))
                    if is_active and fname not in wanted:
                        try:
                            deactivate_mod_to_library(plugin, fname, data_root=ctx.data_root)
                            deactivated.append(fname)
                        except (OSError, RuntimeError, ValueError) as exc:
                            ctx.log_warning(
                                'library.profiles.apply',
                                f'deactivate {fname}: {exc}',
                            )
                for e in entries:
                    fname = str(e.get('folder_name') or '')
                    if not fname or fname not in wanted:
                        continue
                    if not e.get('active'):
                        try:
                            activate_mod_in_library(
                                ctx.resource_root, plugin, fname, data_root=ctx.data_root
                            )
                            activated.append(fname)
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
