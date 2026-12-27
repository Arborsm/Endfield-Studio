"""Compatibility facade for the EFF mod library core.

The implementation is split into focused scanner/importer/activation/switches/
efmi_scan/drop modules. Existing callers continue importing this module as
``studio.core.mod_library.manager``.
"""
from __future__ import annotations

from studio.core.mod_library.activation import (
    activate_mod_in_library,
    archive_mods_to_library,
    deactivate_mod_to_library,
    delete_eff_mod,
)
from studio.core.mod_library.drop import classify_and_prepare_drop
from studio.core.mod_library.efmi_scan import (
    detect_efmi_mods_dirs,
    looks_like_efmi_character_mod,
    scan_efmi_mods_dir,
)
from studio.core.mod_library.importer import (
    discover_eff_packages_in_tree,
    find_7z,
    import_eff_source,
    safe_extract_archive,
    unique_dest,
)
from studio.core.mod_library.prefs import (
    add_ignored_folder,
    is_folder_ignored,
    list_char_assignments,
    list_ignored_folders,
    list_library_groups,
    remove_ignored_folder,
    save_char_assignments,
    save_library_groups,
    set_ignored_folders,
)
from studio.core.mod_library.rename import rename_eff_mod, validate_folder_name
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
from studio.core.mod_library.scanner import (
    MANAGED_MARKER,
    SKIP_EFMI_DIR_TOKENS,
    SKIP_INI_TOKENS,
    build_char_token_map,
    dir_size_mb,
    find_mod_inis,
    find_preview_in_dir,
    load_switcher_selected_folders,
    match_char_from_ini,
    scan_eff_library,
    set_folder_inis_live,
)
from studio.core.mod_library.switches import (
    EFF_RESERVED_KEYS,
    EFF_SPECIAL_KEYS,
    load_eff_mod_switches,
    save_eff_mod_switches,
    validate_eff_key_expr,
)

# Backward-compatible underscored aliases.
_build_char_token_map = build_char_token_map
_dir_size_mb = dir_size_mb
_discover_eff_packages_in_tree = discover_eff_packages_in_tree
_find_7z = find_7z
_find_mod_inis = find_mod_inis
_find_preview_in_dir = find_preview_in_dir
_load_switcher_selected_folders = load_switcher_selected_folders
_looks_like_efmi_character_mod = looks_like_efmi_character_mod
_match_char_from_ini = match_char_from_ini
_safe_extract_archive = safe_extract_archive
_unique_dest = unique_dest

__all__ = [
    'EFF_RESERVED_KEYS',
    'EFF_SPECIAL_KEYS',
    'MANAGED_MARKER',
    'SKIP_EFMI_DIR_TOKENS',
    'SKIP_INI_TOKENS',
    'activate_mod_in_library',
    'add_ignored_folder',
    'archive_mods_to_library',
    'build_char_token_map',
    'classify_and_prepare_drop',
    'deactivate_mod_to_library',
    'delete_eff_mod',
    'detect_efmi_mods_dirs',
    'dir_size_mb',
    'discover_eff_packages_in_tree',
    'find_7z',
    'find_mod_inis',
    'find_preview_in_dir',
    'import_eff_source',
    'is_folder_ignored',
    'list_eff_trash',
    'list_efmi_trash',
    'list_ignored_folders',
    'list_library_groups',
    'load_eff_mod_switches',
    'load_switcher_selected_folders',
    'looks_like_efmi_character_mod',
    'match_char_from_ini',
    'purge_eff_trash',
    'purge_efmi_trash',
    'remove_ignored_folder',
    'rename_eff_mod',
    'restore_eff_mod',
    'restore_efmi_mod',
    'safe_extract_archive',
    'save_eff_mod_switches',
    'save_library_groups',
    'scan_eff_library',
    'scan_efmi_mods_dir',
    'set_folder_inis_live',
    'set_ignored_folders',
    'trash_eff_mod',
    'trash_efmi_mod',
    'unique_dest',
    'validate_eff_key_expr',
    'validate_folder_name',
]
