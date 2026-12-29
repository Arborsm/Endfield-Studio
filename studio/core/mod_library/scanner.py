"""EFF mod/library scanning and mod.ini live-state helpers."""
from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path
from typing import Any

from studio.core.characters import character_variant_info, list_characters, resolve_character
from studio.core.export_manifest import (
    EXPORT_MANIFEST_NAME,
    mod_export_status,
    read_export_manifest,
)
from studio.core.mod_library.junctions import (
    is_mod_junction,
    read_allow_mod_junctions,
    resolve_mod_junction_target,
)
from studio.core.mod_library.prefs import is_folder_ignored, list_ignored_folders
from studio.i18n import current_language, tr

SKIP_EFMI_DIR_TOKENS = (
    'disabled', 'rabbitfx', 'efmittl', 'orfix', 'texfx', 'shaderfixes',
    'buffervalues', 'crossib', 'hairlineskip', 'ibskip', 'core', 'libs',
    'lib', 'utils', 'tools', 'backups', 'backup', 'gui', 'textures', 'buffers',
)


SKIP_INI_TOKENS = (
    'disabled', 'rabbitfx', 'efmittl', 'orfix', 'texfx', 'ibskip',
    'hairoutlineskip', 'crossibclassifier', 'chestdrag', 'lenstransparency',
    'colorpanel', 'gui', 'detecthover', 'drawpublic', 'mouse', 'velo',
)


# Form-specific target asset/path markers for alternate prefabs that reuse the
# base character's texture paths (e.g. Zhuang Fangyi ultimate uses *_02 meshes
# while normal Zhuang Fangyi uses *_01; Si Boss uses monster/boss/jsspsi meshes
# while reusing actor/girl/jsspsi textures). Never include cloth_02 for
# zhuangfangyi_ult because base zhuangfangyi also ships s_actor_zhuangfy_cloth_02.
FORM_SPECIFIC_TOKENS: dict[str, tuple[str, ...]] = {
    'zhuangfangyi_ult': (
        'chr_0030_zhuangfy_ult',
        'zhuangfy_ult',
        'zhuangfangyi_ult',
        'sk_actor_zhuangfy_02',
        'zhuangfy_body_02',
        'zhuangfy_body_03',
        'zhuangfy_face_02',
        'zhuangfy_hair_02',
        'zhuangfy_vfxbody',
        'zhuangfy_eyebrow_02',
        'zhuangfy_eyeshadow_02',
        'zhuangfy_hairshadow_02',
        'zhuangfy_iris_02',
        'zhuangfy_tail_02',
    ),
    'si_boss': (
        'eny_0134_jsspsi',
        'monster_boss_jsspsi',
        'monster/boss/jsspsi',
        'boss_jsspsi',
        'boss/jsspsi',
    ),
}


def build_char_token_map(
    root: Path,
    characters: list[dict[str, Any]] | None = None,
) -> list[tuple[str, str, str]]:
    """Return list of (lowercase_token, char_id, display_name) sorted longest-first."""
    chars = list_characters(root) if characters is None else characters
    tokens: list[tuple[str, str, str]] = []
    seen: set[str] = set()
    for ch in chars:
        cid = str(ch.get('id') or '')
        disp = str(ch.get('display_name') or cid)
        internal = str(ch.get('internal') or '').lower()
        prefab = str(ch.get('prefab') or '').lower()
        cands = list(FORM_SPECIFIC_TOKENS.get(cid.lower(), ()))
        if internal:
            cands.append(internal)
            m = re.match(r'^chr_\d+_([a-z0-9_]+)$', internal)
            if m:
                cands.append(f'actor_{m.group(1)}')
                cands.append(m.group(1))
        if prefab:
            stem = Path(prefab).stem
            cands.append(stem)
        for tok in cands:
            tok = tok.strip().lower()
            if len(tok) >= 3 and tok not in seen:
                seen.add(tok)
                tokens.append((tok, cid, disp))
    tokens.sort(key=lambda x: len(x[0]), reverse=True)
    return tokens


def _manifest_character(
    root: Path,
    folder: Path,
    roster: list[dict[str, Any]] | None = None,
) -> tuple[str, str] | None:
    """Resolve the official character recorded in a Studio export manifest.

    Ultimate/alternate prefabs reuse the base character's asset names (for
    example ``chr_0030_zhuangfy_ult`` renders ``S_actor_zhuangfy_body_02``),
    so an INI token scan collapses them onto the base character.  Studio writes
    the exact character id into ``.eff-studio-export.json``; trust it first.
    """
    manifest = read_export_manifest(folder)
    if not manifest:
        return None
    candidates: list[str] = []
    raw_character = str(manifest.get('character') or '').strip()
    if raw_character:
        candidates.append(raw_character)
    source = str(manifest.get('source_package') or '').strip()
    if source:
        stem = Path(source).stem
        if stem.endswith('_postmodel'):
            stem = stem[: -len('_postmodel')]
        candidates.append(stem)
    for raw in candidates:
        raw = raw.strip()
        if not raw:
            continue
        if raw.lower().endswith('.eff'):
            raw = Path(raw).stem
            if raw.endswith('_postmodel'):
                raw = raw[: -len('_postmodel')]
        try:
            entry = resolve_character(root, raw, roster=roster)
        except (FileNotFoundError, TypeError, ValueError):
            continue
        cid = str(entry.get('id') or '').strip()
        if cid:
            return cid, str(entry.get('display_name') or cid)
    return None


def match_package_character(
    root: Path,
    folder: Path,
    ini_path: Path,
    token_map: list[tuple[str, str, str]],
    roster: list[dict[str, Any]] | None = None,
) -> tuple[str, str, int]:
    """Resolve a package's character, preferring its export manifest over INI tokens."""
    manifest_char = _manifest_character(root, folder, roster=roster)
    _cid, _disp, switch_count = match_char_from_ini(ini_path, token_map)
    if manifest_char is not None:
        return manifest_char[0], manifest_char[1], switch_count
    return _cid, _disp, switch_count


def match_char_from_ini(
    ini_path: Path, token_map: list[tuple[str, str, str]]
) -> tuple[str, str, int]:
    """Return (char_id, display_name, switch_count) parsed from a mod.ini / mod.ini.off."""
    try:
        txt = ini_path.read_text(encoding='utf-8', errors='ignore')
    except OSError:
        return 'other', tr('library.other_group'), 0

    switch_count = len(re.findall(r'^\[KeySwitch\d+\]', txt, re.M))
    target_votes: dict[str, int] = {}
    source_votes: dict[str, int] = {}
    disp_map: dict[str, str] = {}

    for raw in txt.splitlines():
        low = raw.strip().lower()
        if low.startswith(('target.path=', 'target.asset=')):
            bucket = target_votes
        elif low.startswith(('source.path=', 'source.asset=')):
            bucket = source_votes
        else:
            continue
        for tok, cid, disp in token_map:
            if tok in low:
                bucket[cid] = bucket.get(cid, 0) + 1
                disp_map[cid] = disp
                break

    chosen = target_votes or source_votes
    if chosen:
        best_cid = max(chosen.items(), key=lambda kv: kv[1])[0]
        # Variant forms (ult/boss) share base-character textures; if any target
        # mesh explicitly hits a variant whose base won the raw vote, prefer the variant.
        for cand_cid in chosen:
            if cand_cid == best_cid:
                continue
            vinfo = character_variant_info(cand_cid)
            if vinfo is not None and vinfo[0] == best_cid and vinfo[1] in ('ult', 'boss'):
                best_cid = cand_cid
                break
        return best_cid, disp_map.get(best_cid, best_cid), switch_count
    return 'other', tr('library.other_group'), switch_count


def find_preview_in_dir(folder: Path) -> Path | None:
    for name in (
        'preview.jpg', 'preview.jpeg', 'preview.png',
        '1.jpg', '1.png', 'cover.jpg', 'cover.png',
    ):
        p = folder / name
        if p.is_file():
            return p
    return None


def dir_size_mb(folder: Path) -> float:
    _, _, mb = _scan_folder_fast(folder)
    return mb


def _scan_folder_fast(folder: Path) -> tuple[list[Path], list[Path], float]:
    """Single-pass os.scandir walk returning (live_inis, off_inis, size_mb)."""
    live: list[Path] = []
    off: list[Path] = []
    total_bytes = 0
    stack: list[Path] = [folder]
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(Path(entry.path))
                        elif entry.is_file(follow_symlinks=False):
                            try:
                                total_bytes += entry.stat(follow_symlinks=False).st_size
                            except OSError:
                                pass
                            low = entry.name.lower()
                            if low == 'mod.ini':
                                live.append(Path(entry.path))
                            elif low == 'mod.ini.off':
                                off.append(Path(entry.path))
                    except OSError:
                        pass
        except OSError:
            pass
    live.sort(key=lambda x: (len(x.parts), str(x)))
    off.sort(key=lambda x: (len(x.parts), str(x)))
    return live, off, round(total_bytes / (1024 * 1024), 1)


def find_mod_inis(folder: Path) -> tuple[list[Path], list[Path]]:
    live, off, _ = _scan_folder_fast(folder)
    return live, off


def detect_mod_folder_char(
    root: Path,
    folder: Path,
    token_map: list[tuple[str, str, str]] | None = None,
) -> str:
    """Fast character id detection for a single EFF mod folder."""
    tmap = token_map if token_map is not None else build_char_token_map(root)
    live, off, _ = _scan_folder_fast(folder)
    inis = live or off
    if not inis:
        return 'other'
    cid, _, _ = match_package_character(root, folder, inis[0], tmap)
    return cid


def set_folder_inis_live(folder: Path, make_live: bool) -> int:
    """Rename all mod.ini <-> mod.ini.off inside folder. Returns count renamed."""
    live, off = find_mod_inis(folder)
    targets = off if make_live else live
    changed = 0
    for src in targets:
        dst = src.with_name('mod.ini' if make_live else 'mod.ini.off')
        if dst.exists() and dst != src:
            dst.unlink(missing_ok=True)
        src.rename(dst)
        changed += 1
    return changed


MANAGED_MARKER = '.eff_managed'


def load_switcher_selected_folders(plugin_dir: Path) -> set[str]:
    """Read active folder names tracked by eff_mod_switcher_state.json (if present)."""
    out: set[str] = set()
    for name in ('eff_mod_switcher_state.json', 'eff_mod_switcher.json'):
        p = plugin_dir / name
        if not p.is_file():
            continue
        try:
            data = json.loads(p.read_text(encoding='utf-8-sig', errors='ignore'))
            sel = data.get('selected') or data.get('selectedByChar') or {}
            if isinstance(sel, dict):
                for v in sel.values():
                    if isinstance(v, str) and v.strip():
                        out.add(v.strip())
        except (OSError, ValueError, TypeError):
            pass
    return out


_CACHE_LOCK = threading.Lock()
_FOLDER_META_CACHE: dict[str, tuple[tuple[Any, ...], dict[str, Any]]] = {}


def invalidate_library_cache(plugin_dir: Path | None = None) -> None:
    with _CACHE_LOCK:
        if plugin_dir is None:
            _FOLDER_META_CACHE.clear()
            return
        prefix = os.path.normcase(str(Path(plugin_dir).resolve()))
        stale = [k for k in _FOLDER_META_CACHE if os.path.normcase(k).startswith(prefix)]
        for k in stale:
            _FOLDER_META_CACHE.pop(k, None)


def _safe_mtime_ns(path: Path) -> int:
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return 0


def inactive_base(plugin: Path, folder: str) -> Path:
    """Keep the archive readable alongside disabled packages without guessing duplicate IDs."""
    disabled = plugin/'disabled_mods'
    archive = plugin/'mod_library'
    if (disabled/folder).is_dir():
        if (archive/folder).exists():
            raise ValueError(f'Duplicate inactive EFF package: {folder}')
        return disabled
    return archive


def scan_eff_library(
    root: Path,
    plugin_dir: Path,
    *,
    force: bool = False,
    data_root: Path | None = None,
) -> dict[str, Any]:
    """Scan `<plugin_dir>/mods` and `<plugin_dir>/mod_library` for EFF packages.

    Folders matching the per-plugin ignore list (``library-prefs.json``) are
    skipped entirely and reported through ``ignored_folders`` so the UI can
    manage the rules.
    """
    plugin_dir = Path(plugin_dir).resolve()
    mods_dir = plugin_dir / 'mods'
    lib_dir = plugin_dir / 'mod_library'
    ignored_folders = list_ignored_folders(data_root, plugin_dir)
    allow_junctions = read_allow_mod_junctions(plugin_dir)
    token_map: list[tuple[str, str, str]] | None = None
    roster: list[dict[str, Any]] | None = None
    switcher_selected = load_switcher_selected_folders(plugin_dir)
    lang = current_language()

    entries: list[dict[str, Any]] = []
    seen_cache_keys: set[str] = set()
    for sub_dir, in_mods in ((mods_dir, True), (lib_dir, False), (plugin_dir/'disabled_mods', False)):
        if not sub_dir.is_dir():
            continue
        try:
            sub_entries = sorted(os.scandir(sub_dir), key=lambda d: d.name.lower())
        except OSError:
            continue
        for dent in sub_entries:
            try:
                if dent.name.startswith('.'):
                    continue
                ent = Path(dent.path)
                entry_is_junction = in_mods and is_mod_junction(ent)
                junction_target: Path | None = None
                if entry_is_junction:
                    if not allow_junctions:
                        continue
                    junction_target = resolve_mod_junction_target(ent)
                    if junction_target is None:
                        continue
                elif dent.is_symlink() or not dent.is_dir(follow_symlinks=False):
                    continue
                if is_folder_ignored(data_root, plugin_dir, dent.name):
                    continue
                resolved_path = str(junction_target if junction_target is not None else ent.resolve())
                seen_cache_keys.add(resolved_path)
                dir_mtime_ns = (junction_target or ent).stat().st_mtime_ns
                manifest_mtime_ns = _safe_mtime_ns(ent / EXPORT_MANIFEST_NAME)
                marker_mtime_ns = _safe_mtime_ns(ent / MANAGED_MARKER) if in_mods else 0
            except OSError:
                continue

            cached_entry: dict[str, Any] | None = None
            if not force:
                with _CACHE_LOCK:
                    hit = _FOLDER_META_CACHE.get(resolved_path)
                if hit is not None:
                    sig, meta = hit
                    (
                        sig_lang, sig_dir_mtime, sig_manifest_mtime,
                        sig_ini_rel, sig_ini_mtime, sig_ini_size,
                    ) = sig
                    if (
                        sig_lang == lang
                        and sig_dir_mtime == dir_mtime_ns
                        and sig_manifest_mtime == manifest_mtime_ns
                        and sig_ini_rel
                    ):
                        ini_candidate = ent / sig_ini_rel
                        try:
                            st_ini = ini_candidate.stat()
                            if (
                                st_ini.st_mtime_ns == sig_ini_mtime
                                and st_ini.st_size == sig_ini_size
                            ):
                                cached_entry = dict(meta)
                        except OSError:
                            pass

            if cached_entry is not None:
                is_live = bool(cached_entry['live'])
                is_managed = bool(
                    in_mods
                    and (marker_mtime_ns > 0 or (is_live and dent.name in switcher_selected))
                )
                cached_entry['in_mods'] = in_mods
                cached_entry['managed'] = is_managed
                cached_entry['active'] = bool(in_mods and is_live)
                cached_entry['is_junction'] = entry_is_junction
                cached_entry['junction_target'] = str(junction_target) if junction_target else ''
                entries.append(cached_entry)
                continue

            live, off, size_mb = _scan_folder_fast(ent)
            if not live and not off:
                continue
            ini_for_parse = live[0] if live else off[0]
            if token_map is None:
                roster = list_characters(root)
                token_map = build_char_token_map(root, characters=roster)
            char_id, char_disp, sw_cnt = match_package_character(
                root, ent, ini_for_parse, token_map, roster=roster
            )
            prev = find_preview_in_dir(ent)
            is_managed = bool(
                in_mods
                and (marker_mtime_ns > 0 or (bool(live) and dent.name in switcher_selected))
            )
            try:
                xp = mod_export_status(ent)
            except (OSError, ValueError, TypeError):
                xp = {'state': 'unknown', 'reason': '', 'severity': '', 'manifest': None}
            mf = xp.get('manifest') or {}
            record = {
                'folder_name': dent.name,
                'path': resolved_path,
                'in_mods': in_mods,
                'managed': is_managed,
                'live': bool(live),
                'active': bool(in_mods and live),
                'is_junction': entry_is_junction,
                'junction_target': str(junction_target) if junction_target else '',
                'char_id': char_id,
                'char_display': char_disp,
                'switch_count': sw_cnt,
                'size_mb': size_mb,
                'preview_path': str(prev.resolve()) if prev else '',
                'export_state': xp.get('state') or 'unknown',
                'export_stale_reason': xp.get('reason') or '',
                'export_severity': xp.get('severity') or '',
                'export_studio_version': str(mf.get('studio_version') or ''),
                'exported_at': str(mf.get('exported_at') or ''),
            }
            entries.append(record)
            try:
                ini_rel = ini_for_parse.relative_to(ent).as_posix()
                st_ini = ini_for_parse.stat()
                sig = (
                    lang, dir_mtime_ns, manifest_mtime_ns, ini_rel,
                    st_ini.st_mtime_ns, st_ini.st_size,
                )
                with _CACHE_LOCK:
                    _FOLDER_META_CACHE[resolved_path] = (sig, dict(record))
            except OSError:
                pass

    # Detect unmanaged folders sitting in plugin/mods/ and same-character conflicts
    in_mods_list = [e for e in entries if e['in_mods']]
    unmanaged_in_mods = [e for e in in_mods_list if not e['managed']]
    active_by_char: dict[str, list[dict[str, Any]]] = {}
    for e in entries:
        if e['active'] and e['char_id'] != 'other':
            active_by_char.setdefault(e['char_id'], []).append(e)
    conflicts = {cid: lst for cid, lst in active_by_char.items() if len(lst) > 1}

    entries.sort(key=lambda e: (not e['active'], e['char_display'], e['folder_name'].lower()))
    return {
        'plugin_dir': str(plugin_dir),
        'mods_dir': str(mods_dir),
        'library_dir': str(lib_dir),
        'entries': entries,
        'in_mods_count': len(in_mods_list),
        'unmanaged_in_mods_count': len(unmanaged_in_mods),
        'active_count': sum(1 for e in entries if e['active']),
        'library_count': sum(1 for e in entries if not e['in_mods']),
        'conflict_chars': list(conflicts.keys()),
        'conflict_count': sum(len(v) - 1 for v in conflicts.values()),
        'ignored_folders': ignored_folders,
        'allow_mod_junctions': allow_junctions,
    }

_build_char_token_map = build_char_token_map
_match_char_from_ini = match_char_from_ini
_find_preview_in_dir = find_preview_in_dir
_dir_size_mb = dir_size_mb
_find_mod_inis = find_mod_inis
_load_switcher_selected_folders = load_switcher_selected_folders
