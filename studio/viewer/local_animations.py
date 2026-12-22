"""Offline-first local Endfield animation & facial rig provider for the 3D viewer.

Synthesizes character animation GLBs, UI menu state machines, battle/locomotion
featured playlists, and bone-driven facial rigs directly from the local game
installation via AnimeStudio's .NET runtime + ``AnimeStudio.ACL.DB.dll`` —
eliminating external Warfarin CDN downloads whenever the local game & index are
available.
"""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import re
import threading
from typing import Any

from studio.core.animestudio_runtime import is_animestudio_runtime_ready
from studio.paths import resolve_deps_dir
from studio.paths import resource_root as default_resource_root
from studio.viewer.local_anim_glb import (
    clip_file_id,
    ensure_clip_cache_version,
    ensure_local_clip_glb,
    get_bundle,
    is_local_clip_filename,
    parse_ui_controller_menu,
)
from studio.viewer.local_anim_index import (
    default_eidx_path,
    list_local_clips_for_character,
    load_local_anim_index,
    resolve_local_character,
)
from studio.viewer.local_companions import (
    ensure_local_deco_clip,
    get_local_character_deco_clip as _get_local_deco_clip_impl,
    resolve_local_companion_and_decor,
)
from studio.viewer.local_face_rig import build_local_face_rig
from studio.viewer.motion import featured_motion
from studio.viewer.warfarin_clips import resolve_local_motion_audio

_META_CACHE_VERSION = 2
_INIT_LOCK = threading.RLock()
_PYTHONNET_OK: bool | None = None
_AUTO_GAME_DIR_CACHE: dict[str, Path | None] = {}


def _pythonnet_available() -> bool:
    global _PYTHONNET_OK
    if _PYTHONNET_OK is not None:
        return _PYTHONNET_OK
    try:
        _PYTHONNET_OK = importlib.util.find_spec('pythonnet') is not None
    except (ImportError, ValueError):
        _PYTHONNET_OK = False
    return _PYTHONNET_OK


def _resolve_game_and_tools(data_root: Path, game_dir: str | Path | None = None, deps_dir: Path | None = None) -> tuple[Path, Path, Path] | None:
    """Return ``(tool_dir, game_dir, workspace)`` when local AnimeStudio + game VFS + eidx are ready."""
    if not _pythonnet_available():
        return None
    base_deps = Path(deps_dir) if deps_dir else resolve_deps_dir()
    eidx = default_eidx_path(base_deps)
    if not eidx.is_file():
        return None
    tool_dir = base_deps / 'animestudio'
    ready, _reason = is_animestudio_runtime_ready(tool_dir, deps_dir=base_deps)
    if not ready:
        return None

    gpath: Path | None = None
    if game_dir:
        cand = Path(game_dir)
        if cand.is_dir():
            gpath = cand
    if gpath is None:
        rkey = str(data_root.resolve())
        with _INIT_LOCK:
            has_cached = rkey in _AUTO_GAME_DIR_CACHE
            cached_g = _AUTO_GAME_DIR_CACHE.get(rkey)
        if has_cached:
            gpath = cached_g
        else:
            try:
                from studio.deps.resolver import DependencyResolver
                res = DependencyResolver(data_root, interactive=False, allow_download=False)
                # Never emit diagnostic prints onto stdout (JSON-RPC channel in sidecar mode).
                res.log = lambda _msg: None
                gpath = res.resolve_game_dir()
            except (OSError, RuntimeError, ValueError):
                gpath = None
            with _INIT_LOCK:
                _AUTO_GAME_DIR_CACHE[rkey] = gpath
    if gpath is None or not gpath.is_dir():
        return None
    workspace = base_deps / 'animestudio-workspace'
    return tool_dir, gpath, workspace


def _get_exporter(data_root: Path, game_dir: str | Path | None = None, deps_dir: Path | None = None):
    resolved = _resolve_game_and_tools(data_root, game_dir=game_dir, deps_dir=deps_dir)
    if resolved is None:
        return None
    tool_dir, gpath, workspace = resolved
    from studio.core.endfield_exporter import endfield_exporter
    return endfield_exporter(tool_dir, gpath, workspace)


def _filter_character_clips(own_and_common: list[dict], actor: str) -> list[dict]:
    """Keep all actor-specific clips plus useful shared locomotion/combat clips (skip noisy NPC common dialogs)."""
    out: list[dict] = []
    actor_token = f'_{actor}_'
    for c in own_and_common:
        name = str(c.get('name') or '')
        nlow = name.lower()
        is_own = actor_token in nlow or f'/{actor}/' in str(c.get('path') or '').lower()
        if not is_own:
            # Shared body-type pool: drop generic NPC dialog, additive offsets, meshspace/aim/climb helpers
            if c.get('source') == 'dialog' or '_dialog_' in nlow:
                continue
            if any(skip in nlow for skip in ('_additive', '_meshspace', '_aim_', '_turn_', '_stepon_', '_bump_', '_avoid_', '_wading', '_zipline', '_climb', '_swim', '_ladder', '_push', '_pull', '_carry', '_crouch', '_prone')):
                continue
        out.append(c)
    return out


def _actor_facial_anim_names(exporter, actor: str) -> set[str]:
    prefix = f'Json/SkeletalMorph/SkeletalMorphAnim/MorphAnimation/data_facialmorph_anim_{actor}_anim_'
    base_len = len('Json/SkeletalMorph/SkeletalMorphAnim/MorphAnimation/data_facialmorph_anim_')
    out: set[str] = set()
    try:
        for key in exporter.archive_keys(prefix, '.json'):
            out.add(key[base_len:-5].lower())
    except Exception:  # noqa: BLE001 - Broad catch: optional CLR VFS key scan
        pass
    return out


def _read_clip_durations(exporter, records: list[dict]) -> dict[str, tuple[float, bool]]:
    """Inspect Unity AnimationClip headers (m_StopTime, m_LoopTime) grouped by bundle (fast, no ACL decode)."""
    by_bundle: dict[str, list[dict]] = {}
    for rec in records:
        by_bundle.setdefault(str(rec['bundle']), []).append(rec)

    out: dict[str, tuple[float, bool]] = {}
    for bundle, recs in by_bundle.items():
        try:
            mgr = get_bundle(exporter, bundle)
        except Exception:  # noqa: BLE001 - Broad catch: skip unreadable CLR bundle
            continue
        wanted_pids = {int(r['pathId']): r for r in recs}
        wanted_names = {str(r['name']).lower(): r for r in recs}
        for af in mgr.assetsFileList:
            for obj in af.Objects:
                if type(obj).__name__ != 'AnimationClip':
                    continue
                pid = int(obj.m_PathID)
                rec = wanted_pids.get(pid) or wanted_names.get(str(obj.m_Name).lower())
                if rec is None:
                    continue
                mc = getattr(obj, 'm_MuscleClip', None)
                dur = round(float(getattr(mc, 'm_StopTime', 0.0) or 0.0), 4)
                lp = bool(getattr(mc, 'm_LoopTime', rec.get('loop', False)))
                out[str(rec['file'])] = (dur, lp)
    return out


def _build_local_moves(clips: list[dict], actor: str) -> dict:
    """Synthesize a ``moves`` dict for ``featured_motion()`` from local battle/move clips."""
    by_suffix: list[tuple[str, dict]] = [(c['name'].lower(), c) for c in clips]

    def _find(*patterns: str, prefer_own: bool = True) -> dict | None:
        for pat in patterns:
            rx = re.compile(pat, re.I)
            matches = [c for n, c in by_suffix if rx.search(n) and '_dialog_' not in n and '_ui_' not in n and '_add' not in n]
            if not matches:
                continue
            if prefer_own:
                own = [c for c in matches if f'_{actor}_' in c['name'].lower()]
                if own:
                    return own[0]
            return matches[0]
        return None

    rows: list[dict] = []

    def _part(c: dict, at: float = 0.0) -> dict:
        dur = float(c.get('duration') or 1.0)
        return {'clip': c['file'], 'at': round(at, 4), 'offset': 0.0, 'speed': 1.0, 'length': dur, 'fade': 0.0}

    def _add_single(kind: str, key: str, clip: dict | None, loop: bool = False, swing: int | None = None) -> None:
        if not clip:
            return
        row: dict[str, Any] = {'id': kind, 'key': key, 'parts': [_part(clip)], 'loop': loop}
        if swing is not None:
            row['swing'] = swing
        rows.append(row)

    def _add_chain(kind: str, key: str, chain_clips: list[dict | None], loop: bool = False) -> None:
        valid = [c for c in chain_clips if c is not None]
        if not valid:
            return
        parts = []
        at = 0.0
        for c in valid:
            parts.append(_part(c, at))
            at += float(c.get('duration') or 1.0)
        rows.append({'id': kind, 'key': key, 'parts': parts, 'loop': loop})

    _add_single('draw', 'to_fight', _find(r'_idle_to_battle$'))
    for i in range(1, 6):
        c = _find(rf'_battle_attack_0?{i}$')
        if c:
            _add_single('attack', f'attack{i}', c, swing=i - 1)
    _add_single('finisher', 'power_attack', _find(r'_battle_power_attack$'))
    _add_chain('dive', 'plunging_attack_start', [
        _find(r'_battle_air_atk_start$'),
        _find(r'_battle_air_atk_loop$'),
        _find(r'_battle_air_atk_end$'),
    ])
    _add_single('skill', 'normal_skill', _find(r'_battle_normal_skill$'))
    _add_single('combo', 'combo_skill', _find(r'_battle_combo_skill$'))

    ult_start = _find(r'_battle_skill_ult_start$')
    ult_loop = _find(r'_battle_skill_ult_loop$')
    ult_end = _find(r'_battle_skill_ult_end$')
    if ult_start or ult_loop or ult_end:
        _add_chain('ultimate', 'ultimate_skill', [ult_start, ult_loop, ult_end])
    else:
        _add_single('ultimate', 'ultimate_skill', _find(r'_battle_skill_ult$', r'_battle_ult$'))

    _add_single(
        'dodge',
        'perfect_dodge_front_l',
        _find(r'_battle_dodge_f_l', r'_battle_dodge_f'),
    )
    _add_single(
        'dodge',
        'perfect_dodge_back_l',
        _find(r'_battle_dodge_b_l', r'_battle_dodge_b'),
    )
    _add_single('dodge', 'normal_dodge_l', _find(r'_battle_normal_dodge'))
    _add_chain('dash', 'dash_l', [_find(r'_sprint_dash_l'), _find(r'_sprint_dash_r')])
    _add_chain('jump', 'jump_start_l', [
        _find(r'_idle_jump_start_l'),
        _find(r'_fall_loop_l'),
        _find(r'_idle_jump_land_l'),
    ])
    _add_single('hit', 'hurt_weak', _find(r'_battle_hit_f$', r'_battle_hit_whack_l$'))
    _add_single('heavyHit', 'hurt_heavy', _find(r'_battle_hit_heavy$'))
    _add_chain('launched', 'blown_start', [
        _find(r'_battle_blown_start$'),
        _find(r'_battle_blown_loop$'),
        _find(r'_battle_blown_end$'),
    ])
    _add_single('stunned', 'stun', _find(r'_battle_stun_loop$'), loop=True)
    _add_single('defeat', 'dead', _find(r'_battle_dead$'))

    return {'rows': rows}


def _collect_featured_candidates(clips: list[dict], actor: str) -> list[dict]:
    """Identify multi-part chain clips whose exact duration is needed for part ``at`` offsets.

    Single-part clips already populate their exact duration on playback via ``body.duration``,
    so pre-scanning only multi-part chains avoids opening dozens of bundles on first load.
    """
    suffixes = (
        '_battle_skill_ult_start', '_battle_skill_ult_loop', '_battle_skill_ult_end',
        '_battle_air_atk_start', '_battle_air_atk_loop', '_battle_air_atk_end',
        '_battle_blown_start', '_battle_blown_loop', '_battle_blown_end',
    )
    selected = []
    for c in clips:
        nlow = c['name'].lower()
        if '_dialog_' in nlow or '_ui_' in nlow:
            continue
        if nlow.endswith(suffixes):
            selected.append(c)
    return selected


def list_local_character_clips(
    data_root: Path,
    game_dir: str | Path | None,
    character_hint: str,
    deps_dir: Path | None = None,
    resource_root: Path | None = None,
) -> dict | None:
    """List local animations & menu/move/battle programs for *character_hint*, or ``None`` if unavailable."""
    index = load_local_anim_index(data_root, deps_dir=deps_dir)
    if index is None:
        return None
    if _resolve_game_and_tools(data_root, game_dir=game_dir, deps_dir=deps_dir) is None:
        return None

    all_chars = sorted(index.get('postmodels', {}).keys())
    chr_key, actor = resolve_local_character(index, character_hint)
    if not chr_key or not actor:
        return {
            'characters': all_chars,
            'matched': None,
            'clips': [],
            'defaultClip': None,
            'featured': [],
            'clipsDir': None,
            'offline': True,
        }

    exporter_box: list[Any] = [None]

    def _need_exporter():
        if exporter_box[0] is None:
            exporter_box[0] = _get_exporter(data_root, game_dir=game_dir, deps_dir=deps_dir)
        return exporter_box[0]

    raw_clips = _filter_character_clips(list_local_clips_for_character(index, chr_key, actor), actor)
    clips_dir = data_root / 'work' / 'local-clips' / chr_key / 'clips'
    ensure_clip_cache_version(clips_dir)
    cached_glbs = {f.name: f.stat().st_size for f in clips_dir.iterdir() if f.is_file() and f.suffix == '.glb'}

    # Load cached per-character clip durations/loops & facial anim index
    meta_file = data_root / 'work' / 'local-clips' / chr_key / 'clip-meta.json'
    cached_meta: dict[str, dict] = {}
    cached_face_anims: set[str] | None = None
    if meta_file.is_file():
        try:
            doc = json.loads(meta_file.read_text(encoding='utf-8'))
            if doc.get('version') in (1, _META_CACHE_VERSION) and isinstance(doc.get('clips'), dict):
                cached_meta = doc['clips']
                if doc.get('version') == _META_CACHE_VERSION and isinstance(doc.get('faceAnims'), list):
                    cached_face_anims = {str(x).lower() for x in doc['faceAnims']}
        except (OSError, ValueError, TypeError):
            pass

    clips_by_name: dict[str, dict] = {}
    records: list[dict] = []
    for c in raw_clips:
        rec = dict(c)
        rec['file'] = clip_file_id(c['name'], int(c['pathId']))
        nlow = c['name'].lower()
        if nlow not in clips_by_name or Path(str(c.get('path') or '')).stem.lower() == nlow:
            clips_by_name[nlow] = rec
        records.append(rec)

    # Parse local UI AnimatorController menu state machine (hit disk cache before touching .NET/VFS)
    menu_data: dict = {}
    ctrl_bundle = (index.get('uiControllers') or {}).get(chr_key)
    if ctrl_bundle:
        menu_cache = data_root / 'work' / 'local-clips' / chr_key / 'menu.json'
        if menu_cache.is_file():
            try:
                mdoc = json.loads(menu_cache.read_text(encoding='utf-8'))
                if mdoc.get('bundle') == ctrl_bundle and isinstance(mdoc.get('states'), dict):
                    menu_data = mdoc
            except (OSError, ValueError, TypeError):
                menu_data = {}
        if not menu_data:
            exp = _need_exporter()
            if exp is not None:
                try:
                    menu_data = parse_ui_controller_menu(
                        exp, data_root, chr_key, ctrl_bundle, clips_by_name, deps_dir=deps_dir,
                    )
                except Exception:  # noqa: BLE001 - Broad catch: CLR controller parse fallback
                    menu_data = {}

    menu_durations = menu_data.get('clipDurations') or {}
    menu_loops = menu_data.get('clipLoops') or {}

    # Populate missing durations for multi-part chain clips once and persist to clip-meta.json
    featured_cands = _collect_featured_candidates(records, actor)
    missing_featured = [
        c for c in featured_cands
        if c['file'] not in menu_durations and c['file'] not in cached_meta
    ]
    meta_dirty = False
    if missing_featured:
        exp = _need_exporter()
        if exp is not None:
            fresh = _read_clip_durations(exp, missing_featured)
            for fname, (dur, lp) in fresh.items():
                cached_meta[fname] = {'duration': dur, 'loop': lp}
                meta_dirty = True
    for fname, dur in menu_durations.items():
        if fname not in cached_meta:
            cached_meta[fname] = {'duration': float(dur), 'loop': bool(menu_loops.get(fname, False))}
            meta_dirty = True

    # Match local actor facial anims (cached in clip-meta.json to skip VFS scan on repeat opens)
    if cached_face_anims is None:
        exp = _need_exporter()
        face_anims = _actor_facial_anim_names(exp, actor) if exp is not None else set()
        meta_dirty = True
    else:
        face_anims = cached_face_anims

    if meta_dirty:
        try:
            meta_file.parent.mkdir(parents=True, exist_ok=True)
            tmp = meta_file.with_suffix(f'.{os.getpid()}.tmp')
            tmp.write_text(
                json.dumps(
                    {'version': _META_CACHE_VERSION, 'clips': cached_meta, 'faceAnims': sorted(face_anims)},
                    separators=(',', ':'),
                ),
                encoding='utf-8',
            )
            tmp.replace(meta_file)
        except OSError:
            pass

    actor_prefix = f'a_actor_{actor}_'

    clips_out: list[dict] = []
    for rec in records:
        fname = rec['file']
        cm = cached_meta.get(fname) or {}
        dur = float(menu_durations.get(fname, cm.get('duration', 0.0)) or 0.0)
        lp = bool(menu_loops.get(fname, cm.get('loop', rec.get('loop', False))))
        item: dict[str, Any] = {
            'file': fname,
            'name': rec['name'],
            'source': rec['source'],
            'duration': dur,
            'loop': lp,
            'bytes': int(cached_glbs.get(fname, 0)),
            # Local clips decode in-process in ~0.06–0.5s with zero network download
            'downloaded': fname in cached_glbs,
            'local': True,
        }
        nlow = rec['name'].lower()
        if nlow.startswith(actor_prefix):
            suffix = nlow[len(actor_prefix):]
            cand_anim = f'{actor}_anim_{suffix}'
            if cand_anim in face_anims:
                item['face'] = {'anim': cand_anim}
        clips_out.append(item)

    res_root = resource_root or default_resource_root()
    fallback_moves = _build_local_moves(clips_out, actor)
    primary_by_name = {name: rec['file'] for name, rec in clips_by_name.items()}
    moves, sounds_manifest, tracks_manifest = resolve_local_motion_audio(
        data_root,
        res_root,
        chr_key,
        clips_out,
        fallback_moves,
        primary_by_name=primary_by_name,
    )
    decor_bundle = resolve_local_companion_and_decor(
        data_root,
        res_root,
        index,
        chr_key,
        actor,
        clips_out,
        menu_data or {},
        _need_exporter,
        deps_dir=deps_dir,
    )
    programs, featured = featured_motion(
        clips_out,
        menu_data or {},
        moves,
        {},
        {},
        sounds_manifest,
        tracks_manifest,
    )
    default_clip = '@overview' if '@overview' in programs else (
        next((it['file'] for grp in featured for it in grp.get('items', [])), None)
    )

    return {
        'sounds': sounds_manifest.get('clips', {}),
        'tracks': tracks_manifest,
        'assets': decor_bundle['assets'],
        'assetClips': decor_bundle['assetClips'],
        'programs': programs,
        'camera': decor_bundle['camera'],
        'deco': decor_bundle['deco'],
        'potential': decor_bundle['potential'],
        'characters': all_chars,
        'matched': chr_key,
        'clips': clips_out,
        'defaultClip': default_clip,
        'featured': featured,
        'clipsDir': clips_dir,
        'offline': True,
    }


def ensure_local_character_clip(
    data_root: Path,
    game_dir: str | Path | None,
    character_hint: str,
    clip_file: str,
    deps_dir: Path | None = None,
) -> tuple[Path, str] | None:
    """Resolve and synthesize one local clip ``.glb`` on demand, or return ``None`` if not a local clip."""
    index = load_local_anim_index(data_root, deps_dir=deps_dir)
    if index is None:
        return None
    chr_key, actor = resolve_local_character(index, character_hint)
    if not chr_key or not actor:
        return None

    # Fast hit if already synthesized on disk
    clips_dir = data_root / 'work' / 'local-clips' / chr_key / 'clips'
    ensure_clip_cache_version(clips_dir)
    direct = clips_dir / Path(clip_file).name
    if direct.is_file() and direct.stat().st_size > 64:
        return direct, chr_key

    exporter = _get_exporter(data_root, game_dir=game_dir, deps_dir=deps_dir)
    if exporter is None:
        return None

    deco_hit = ensure_local_deco_clip(exporter, data_root, chr_key, clip_file)
    if deco_hit is not None:
        out_path, _deco_meta = deco_hit
        return out_path, chr_key

    postmodel_bundle = (index.get('postmodels') or {}).get(chr_key)
    if not postmodel_bundle:
        return None

    all_recs = list_local_clips_for_character(index, chr_key, actor)
    target = None
    for rec in all_recs:
        fid = clip_file_id(rec['name'], int(rec['pathId']))
        if fid == clip_file or rec['name'].lower() == clip_file.lower():
            target = rec
            break
    if target is None:
        return None

    out_path, meta = ensure_local_clip_glb(
        exporter,
        data_root,
        chr_key,
        postmodel_bundle,
        target,
        deps_dir=deps_dir,
    )
    # Persist discovered duration/loop into clip-meta.json
    if meta.get('duration'):
        meta_file = data_root / 'work' / 'local-clips' / chr_key / 'clip-meta.json'
        try:
            doc = json.loads(meta_file.read_text(encoding='utf-8')) if meta_file.is_file() else {'version': _META_CACHE_VERSION, 'clips': {}}
            doc.setdefault('clips', {})[out_path.name] = {
                'duration': float(meta['duration']),
                'loop': bool(meta.get('loop', False)),
            }
            tmp = meta_file.with_suffix(f'.{os.getpid()}.tmp')
            tmp.write_text(json.dumps(doc, separators=(',', ':')), encoding='utf-8')
            tmp.replace(meta_file)
        except (OSError, ValueError, TypeError):
            pass
    return out_path, chr_key


def get_local_character_face_rig(
    data_root: Path,
    game_dir: str | Path | None,
    character_hint: str,
    deps_dir: Path | None = None,
) -> dict | None:
    """Build or load cached local bone-driven facial rig JSON, or ``None`` if unavailable."""
    index = load_local_anim_index(data_root, deps_dir=deps_dir)
    if index is None:
        return None
    chr_key, actor = resolve_local_character(index, character_hint)
    if not chr_key or not actor:
        return None

    # Fast cache hit without even initializing pythonnet!
    cache_file = data_root / 'work' / 'local-clips' / chr_key / 'face.json'
    if cache_file.is_file():
        try:
            doc = json.loads(cache_file.read_text(encoding='utf-8'))
            if isinstance(doc, dict) and doc.get('bones') and doc.get('emotions'):
                return {'matched': chr_key, 'face': doc, 'offline': True}
        except (OSError, ValueError, TypeError):
            pass

    fav = (index.get('faceAvatars') or {}).get(actor)
    if not fav or not fav.get('bundle'):
        return None
    exporter = _get_exporter(data_root, game_dir=game_dir, deps_dir=deps_dir)
    if exporter is None:
        return None

    face = build_local_face_rig(exporter, data_root, chr_key, actor, fav['bundle'])
    if face is None:
        return None
    return {'matched': chr_key, 'face': face, 'offline': True}


def get_local_character_deco_clip(
    data_root: Path,
    game_dir: str | Path | None,
    character_hint: str,
    clip_file: str,
    deps_dir: Path | None = None,
) -> dict | None:
    """Resolve and synthesize a paired local companion animation clip, or ``None`` if unavailable."""
    return _get_local_deco_clip_impl(
        data_root,
        game_dir,
        character_hint,
        clip_file,
        get_exporter_fn=_get_exporter,
        deps_dir=deps_dir,
    )
