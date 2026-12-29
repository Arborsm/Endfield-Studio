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
    EXPORT_FORMAT_VERSION,
    EXPORT_MANIFEST_NAME,
    export_status_from_manifest,
    read_export_manifest,
)
from studio.core.mod_library.meta_store import (
    ensure_imported_at_batch,
    format_timestamp,
    logical_mod_key,
    resolve_efmi_source,
)
from studio.core.source_versions import MIN_SOURCE_VERSION, version_tuple
from studio.core.mod_library.junctions import (
    is_mod_junction,
    read_allow_mod_junctions,
    resolve_mod_junction_target,
)
from studio.core.mod_library.prefs import list_ignored_folders, matches_ignored_folder
from studio.i18n import current_language, tr
from studio.paths import Work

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


_UNSET: Any = object()
_KEY_SWITCH_RE = re.compile(r'^\[KeySwitch\d+\]', re.M)
_PREVIEW_NAMES = (
    'preview.jpg', 'preview.jpeg', 'preview.png',
    '1.jpg', '1.png', 'cover.jpg', 'cover.png',
)
_PREVIEW_RANK = {name: idx for idx, name in enumerate(_PREVIEW_NAMES)}


def _export_status_from_manifest(
    manifest: dict[str, Any] | None,
    *,
    dismissed_rev: int = 0,
    lang: str = 'zh-CN',
) -> dict[str, Any]:
    """Compute export status from an already-parsed manifest without re-reading disk."""
    return export_status_from_manifest(manifest, dismissed_rev=dismissed_rev, lang=lang)


def _manifest_character(
    root: Path,
    folder: Path,
    roster: list[dict[str, Any]] | None = None,
    *,
    manifest: dict[str, Any] | None | object = _UNSET,
) -> tuple[str, str] | None:
    """Resolve the official character recorded in a Studio export manifest.

    Ultimate/alternate prefabs reuse the base character's asset names (for
    example ``chr_0030_zhuangfy_ult`` renders ``S_actor_zhuangfy_body_02``),
    so an INI token scan collapses them onto the base character.  Studio writes
    the exact character id into ``.eff-studio-export.json``; trust it first.
    """
    if manifest is _UNSET:
        manifest = read_export_manifest(folder)
    if not manifest or not isinstance(manifest, dict):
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
    *,
    manifest: dict[str, Any] | None | object = _UNSET,
    include_switch_count: bool = True,
) -> tuple[str, str, int]:
    """Resolve a package's character, preferring its export manifest over INI tokens."""
    manifest_char = _manifest_character(root, folder, roster=roster, manifest=manifest)
    if manifest_char is not None:
        sw = _switch_count(_read_ini(ini_path)) if include_switch_count else 0
        return *manifest_char, sw
    return match_char_from_ini(ini_path, token_map, include_switch_count=include_switch_count)


def _read_ini(ini_path: Path) -> str:
    try:
        return ini_path.read_text(encoding='utf-8', errors='ignore')
    except OSError:
        return ''


def _switch_count(text: str) -> int:
    if '[KeySwitch' not in text:
        return 0
    return len(_KEY_SWITCH_RE.findall(text))


def match_char_from_ini(
    ini_path: Path,
    token_map: list[tuple[str, str, str]],
    *,
    include_switch_count: bool = True,
) -> tuple[str, str, int]:
    """Return (char_id, display_name, switch_count) parsed from a mod.ini / mod.ini.off."""
    txt = _read_ini(ini_path)
    switch_count = _switch_count(txt) if include_switch_count else 0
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
    for name in _PREVIEW_NAMES:
        p = folder / name
        if p.is_file():
            return p
    return None


def dir_size_mb(folder: Path) -> float:
    _, _, mb = _scan_folder_fast(folder)
    return mb


def _scan_folder_fast_with_preview(folder: Path) -> tuple[list[Path], list[Path], float, str]:
    """Single-pass os.scandir walk returning (live_inis, off_inis, size_mb, preview_path)."""
    live: list[Path] = []
    off: list[Path] = []
    total_bytes = 0
    best_preview_rank = len(_PREVIEW_NAMES)
    best_preview_path = ''
    folder_str = str(folder)
    stack: list[str] = [folder_str]
    is_root = True
    case_insensitive_fs = os.name == 'nt'
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                        elif entry.is_file(follow_symlinks=False):
                            try:
                                total_bytes += entry.stat(follow_symlinks=False).st_size
                            except OSError:
                                pass
                            name = entry.name
                            low = name.lower()
                            if low == 'mod.ini':
                                live.append(Path(entry.path))
                            elif low == 'mod.ini.off':
                                off.append(Path(entry.path))
                            elif is_root:
                                rank_key = low if case_insensitive_fs else name
                                rank = _PREVIEW_RANK.get(rank_key)
                                if rank is not None and rank < best_preview_rank:
                                    best_preview_rank = rank
                                    best_preview_path = entry.path
                    except OSError:
                        pass
        except OSError:
            pass
        is_root = False
    if len(live) > 1:
        live.sort(key=lambda x: (len(x.parts), str(x)))
    if len(off) > 1:
        off.sort(key=lambda x: (len(x.parts), str(x)))
    return live, off, round(total_bytes / (1024 * 1024), 1), best_preview_path


def _scan_folder_fast(folder: Path) -> tuple[list[Path], list[Path], float]:
    """Single-pass os.scandir walk returning (live_inis, off_inis, size_mb)."""
    live, off, mb, _ = _scan_folder_fast_with_preview(folder)
    return live, off, mb


def find_mod_inis(folder: Path) -> tuple[list[Path], list[Path]]:
    live, off, _ = _scan_folder_fast(folder)
    return live, off


def detect_mod_folder_char(
    root: Path,
    folder: Path,
    token_map: list[tuple[str, str, str]] | None = None,
    *,
    roster: list[dict[str, Any]] | None = None,
) -> str:
    """Fast character id detection for a single EFF mod folder.

    Uses ``_FOLDER_META_CACHE`` when fresh, then checks root
    ``.eff-studio-export.json`` and root ``mod.ini``/``mod.ini.off`` without
    walking asset subdirectories or running ``_switch_count``.
    """
    folder = Path(folder)
    folder_key = str(folder)
    try:
        dir_mtime_ns = folder.stat().st_mtime_ns
    except OSError:
        return 'other'
    manifest_mtime_ns = _safe_mtime_ns(folder / EXPORT_MANIFEST_NAME)

    with _CACHE_LOCK:
        hit = _FOLDER_META_CACHE.get(folder_key)
    if hit is not None:
        sig, meta = hit
        (
            _sig_lang, sig_dir_mtime, sig_manifest_mtime,
            sig_ini_rel, sig_ini_mtime, sig_ini_size,
        ) = sig
        if (
            sig_dir_mtime == dir_mtime_ns
            and sig_manifest_mtime == manifest_mtime_ns
            and sig_ini_rel
        ):
            try:
                st_ini = (folder / sig_ini_rel).stat()
                if st_ini.st_mtime_ns == sig_ini_mtime and st_ini.st_size == sig_ini_size:
                    return str(meta.get('char_id') or 'other')
            except OSError:
                pass

    if manifest_mtime_ns > 0:
        manifest_char = _manifest_character(root, folder, roster=roster)
        if manifest_char is not None:
            return manifest_char[0]

    root_ini: Path | None = None
    for name in ('mod.ini', 'mod.ini.off'):
        cand = folder / name
        if cand.is_file():
            root_ini = cand
            break

    if root_ini is None:
        live, off = find_mod_inis(folder)
        inis = live or off
        if not inis:
            return 'other'
        root_ini = inis[0]

    tmap = token_map if token_map is not None else build_char_token_map(root, characters=roster)
    cid, _, _ = match_char_from_ini(root_ini, tmap, include_switch_count=False)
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
_LOADED_META_CACHE_FILES: set[str] = set()
_META_CACHE_VERSION = 1
_META_CACHE_FILENAME = 'library-scan-meta-v1.json'
_META_CACHE_MUTATED_EXTERNALLY = False


def _meta_cache_path(data_root: Path) -> Path:
    return Path(data_root) / Work.CACHE / _META_CACHE_FILENAME


def _load_meta_cache_if_needed(data_root: Path) -> bool:
    """Load persisted folder metadata cache once per data_root. Returns True if file existed."""
    cache_path = _meta_cache_path(data_root)
    norm = os.path.normcase(str(cache_path))
    with _CACHE_LOCK:
        if norm in _LOADED_META_CACHE_FILES:
            return True
        _LOADED_META_CACHE_FILES.add(norm)
    if not cache_path.is_file():
        return False
    try:
        doc = json.loads(cache_path.read_text(encoding='utf-8'))
    except (OSError, ValueError, TypeError):
        return False
    if not isinstance(doc, dict) or doc.get('version') != _META_CACHE_VERSION:
        return False
    raw_entries = doc.get('entries')
    if not isinstance(raw_entries, dict):
        return False
    loaded: dict[str, tuple[tuple[Any, ...], dict[str, Any]]] = {}
    for key, val in raw_entries.items():
        if not isinstance(key, str) or not isinstance(val, list) or len(val) != 2:
            continue
        sig_list, meta = val
        if not isinstance(sig_list, list) or len(sig_list) != 6 or not isinstance(meta, dict):
            continue
        loaded[key] = (tuple(sig_list), meta)
    if loaded:
        with _CACHE_LOCK:
            for key, entry in loaded.items():
                _FOLDER_META_CACHE.setdefault(key, entry)
    return True


def _save_meta_cache(data_root: Path) -> None:
    """Atomically persist `_FOLDER_META_CACHE` to `Work.CACHE / library-scan-meta-v1.json`."""
    global _META_CACHE_MUTATED_EXTERNALLY
    cache_path = _meta_cache_path(data_root)
    with _CACHE_LOCK:
        payload = {
            'version': _META_CACHE_VERSION,
            'entries': {
                k: [list(sig), meta] for k, (sig, meta) in _FOLDER_META_CACHE.items()
            },
        }
        _META_CACHE_MUTATED_EXTERNALLY = False
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache_path.with_name(f'.{cache_path.name}.{os.getpid()}.{threading.get_ident()}.tmp')
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')
        os.replace(tmp, cache_path)
    except OSError:
        pass


def transfer_folder_meta_cache(
    old_path: Path | str,
    new_path: Path | str,
    *,
    live: bool | None = None,
) -> bool:
    """Transfer a cached folder metadata entry from ``old_path`` to ``new_path``.

    When ``live`` is supplied (e.g. after ``mod.ini`` <-> ``mod.ini.off`` rename
    during activation/deactivation), refresh ``dir_mtime_ns`` and the INI
    filename/stat signature so the subsequent ``force=False`` scan hits cache.
    """
    global _META_CACHE_MUTATED_EXTERNALLY
    old_key = str(Path(old_path).resolve()) if not isinstance(old_path, str) else old_path
    new_key = str(Path(new_path).resolve()) if not isinstance(new_path, str) else new_path
    if old_key == new_key and live is None:
        return False
    with _CACHE_LOCK:
        item = _FOLDER_META_CACHE.pop(old_key, None)
        if item is None:
            return False
        sig, meta = item
        updated = dict(meta)
        updated['path'] = new_key
        updated['folder_name'] = os.path.basename(new_key)
        prev = str(updated.get('preview_path') or '')
        if prev and old_key != new_key and prev.startswith(old_key + os.sep):
            updated['preview_path'] = new_key + prev[len(old_key):]

        if live is not None:
            sig_lang, _sig_dir_mtime, sig_manifest_mtime, sig_ini_rel, _sig_ini_mtime, _sig_ini_size = sig
            new_ini_rel = sig_ini_rel
            if isinstance(sig_ini_rel, str):
                low_rel = sig_ini_rel.lower()
                if live and low_rel.endswith('mod.ini.off'):
                    new_ini_rel = sig_ini_rel[:-4]
                elif not live and low_rel.endswith('mod.ini'):
                    new_ini_rel = sig_ini_rel + '.off'
            try:
                new_dir_mtime = os.stat(new_key).st_mtime_ns
                new_ini_path = os.path.join(new_key, new_ini_rel)
                st_ini = os.stat(new_ini_path)
            except OSError:
                _META_CACHE_MUTATED_EXTERNALLY = True
                return False
            updated['live'] = bool(live)
            sig = (
                sig_lang,
                new_dir_mtime,
                sig_manifest_mtime,
                new_ini_rel,
                st_ini.st_mtime_ns,
                st_ini.st_size,
            )
        _FOLDER_META_CACHE[new_key] = (sig, updated)
        _META_CACHE_MUTATED_EXTERNALLY = True
        return True


def invalidate_library_cache(plugin_dir: Path | None = None) -> None:
    with _CACHE_LOCK:
        if plugin_dir is None:
            _FOLDER_META_CACHE.clear()
            _LOADED_META_CACHE_FILES.clear()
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

    cache_file_existed = False
    if data_root is not None and not force:
        cache_file_existed = _load_meta_cache_if_needed(data_root)
    cache_dirty = False

    entries: list[dict[str, Any]] = []
    for sub_dir, in_mods in ((mods_dir, True), (lib_dir, False), (plugin_dir / 'disabled_mods', False)):
        if not sub_dir.is_dir():
            continue
        sub_dir_resolved = sub_dir.resolve()
        sub_dir_str = str(sub_dir_resolved)
        try:
            sub_entries = sorted(os.scandir(sub_dir_resolved), key=lambda d: d.name.lower())
        except OSError:
            continue
        for dent in sub_entries:
            try:
                dname = dent.name
                if dname.startswith('.'):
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
                if matches_ignored_folder(ignored_folders, dname.strip()):
                    continue
                if junction_target is not None:
                    resolved_path = str(junction_target)
                    dir_mtime_ns = os.stat(resolved_path).st_mtime_ns
                else:
                    resolved_path = os.path.join(sub_dir_str, dname)
                    # Use os.stat rather than DirEntry.stat on NTFS: FindFirstFile's
                    # parent-index timestamp can lag ~0.5-1 ms behind the directory's
                    # actual $STANDARD_INFORMATION mtime right after a write.
                    dir_mtime_ns = os.stat(resolved_path).st_mtime_ns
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
                        and (manifest_mtime_ns == 0 or '_manifest_slim' in meta)
                    ):
                        ini_candidate = os.path.join(resolved_path, sig_ini_rel)
                        try:
                            st_ini = os.stat(ini_candidate)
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
                    and (marker_mtime_ns > 0 or (is_live and dname in switcher_selected))
                )
                cached_entry['folder_name'] = dname
                cached_entry['path'] = resolved_path
                cached_entry['in_mods'] = in_mods
                cached_entry['managed'] = is_managed
                cached_entry['active'] = bool(in_mods and is_live)
                cached_entry['is_junction'] = entry_is_junction
                cached_entry['junction_target'] = str(junction_target) if junction_target else ''
                entries.append(cached_entry)
                continue

            scan_root = junction_target if junction_target is not None else ent
            live, off, size_mb, preview_path = _scan_folder_fast_with_preview(scan_root)
            if not live and not off:
                continue
            ini_for_parse = live[0] if live else off[0]
            manifest = read_export_manifest(scan_root) if manifest_mtime_ns > 0 else None
            if token_map is None:
                roster = list_characters(root)
                token_map = build_char_token_map(root, characters=roster)
            char_id, char_disp, sw_cnt = match_package_character(
                root, scan_root, ini_for_parse, token_map, roster=roster, manifest=manifest
            )
            is_managed = bool(
                in_mods
                and (marker_mtime_ns > 0 or (bool(live) and dname in switcher_selected))
            )
            try:
                xp = _export_status_from_manifest(manifest, lang=lang)
            except (OSError, ValueError, TypeError):
                xp = {
                    'state': 'unknown',
                    'reason': '',
                    'severity': '',
                    'manifest': None,
                    'converter_rev': 0,
                    'missed_milestones': [],
                }
            mf = xp.get('manifest') or {}
            manifest_slim: dict[str, Any] | None = None
            if isinstance(manifest, dict):
                manifest_slim = {
                    'export_format_version': manifest.get('export_format_version'),
                    'converter_rev': manifest.get('converter_rev'),
                    'studio_version': manifest.get('studio_version'),
                    'exported_at': manifest.get('exported_at'),
                    'imported_at': manifest.get('imported_at'),
                    'source_animestudio_version': manifest.get('source_animestudio_version'),
                    'features': manifest.get('features'),
                    'source': manifest.get('source'),
                }
            record = {
                'folder_name': dname,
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
                'preview_path': preview_path,
                'export_state': xp.get('state') or 'unknown',
                'export_stale_reason': xp.get('reason') or '',
                'export_severity': xp.get('severity') or '',
                'export_studio_version': str(mf.get('studio_version') or ''),
                'exported_at': str(mf.get('exported_at') or ''),
                'manifest_imported_at': str(mf.get('imported_at') or ''),
                'converter_rev': int(xp.get('converter_rev') or 0),
                '_manifest_slim': manifest_slim,
            }
            entries.append(record)
            try:
                ini_rel = ini_for_parse.relative_to(scan_root).as_posix()
                st_ini = ini_for_parse.stat()
                sig = (
                    lang, dir_mtime_ns, manifest_mtime_ns, ini_rel,
                    st_ini.st_mtime_ns, st_ini.st_size,
                )
                with _CACHE_LOCK:
                    prev_cached = _FOLDER_META_CACHE.get(resolved_path)
                    _FOLDER_META_CACHE[resolved_path] = (sig, dict(record))
                if prev_cached != (sig, record):
                    cache_dirty = True
            except OSError:
                pass

    if data_root is not None and (
        cache_dirty
        or _META_CACHE_MUTATED_EXTERNALLY
        or (not cache_file_existed and _FOLDER_META_CACHE)
    ):
        _save_meta_cache(data_root)

    # Hydrate unified metadata ledger (imported_at, notes, tags, dismissed upgrade rev)
    # and live converter milestone + fast EFMI source availability.
    meta_by_key: dict[str, dict[str, Any]] = {}
    if data_root is not None and entries:
        meta_by_key = ensure_imported_at_batch(
            data_root,
            [
                {
                    'ecosystem': 'eff',
                    'path': e['path'],
                    'id': e['folder_name'],
                    'manifest_imported_at': e.get('manifest_imported_at') or '',
                    'manifest_exported_at': e.get('exported_at') or '',
                    'origin': 'converted' if e.get('exported_at') else 'local',
                }
                for e in entries
            ],
        )

    for e in entries:
        slim = e.pop('_manifest_slim', None)
        m_key = logical_mod_key('eff', e['path'], e['folder_name'])
        mrec = meta_by_key.get(m_key) or {}
        imp_ts = float(mrec.get('imported_at') or 0.0)
        e['imported_at'] = imp_ts
        e['imported_at_iso'] = format_timestamp(imp_ts)
        e['origin'] = str(mrec.get('origin') or ('converted' if e.get('exported_at') else 'local'))
        e['note'] = str(mrec.get('note') or '')
        e['tags'] = list(mrec.get('tags') or [])
        dismissed_rev = int(mrec.get('dismissed_converter_rev') or 0)
        xp_live = _export_status_from_manifest(slim, dismissed_rev=dismissed_rev, lang=lang)
        e['export_state'] = xp_live.get('state') or 'unknown'
        e['export_stale_reason'] = xp_live.get('reason') or ''
        e['export_severity'] = xp_live.get('severity') or ''
        e['converter_rev'] = int(xp_live.get('converter_rev') or 0)
        missed = xp_live.get('missed_milestones') or []
        e['missed_milestones_count'] = len(missed)
        if slim is not None:
            src_res = resolve_efmi_source(
                data_root,
                manifest=slim,
                meta=mrec,
                scan_efmi_library_fallback=False,
            )
            e['source_status'] = src_res['status']
            e['can_reconvert'] = bool(src_res['canOneClickReconvert'])
        else:
            e['source_status'] = ''
            e['can_reconvert'] = False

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
