"""Fast cached scanner over AnimeStudio's local ``endfield_assets.eidx`` for offline animations.

Extracts per-character postmodel prefab bundles, character & shared body-type
``AnimationClip`` records, UI menu / deco ``AnimatorController`` bundles, and
``data_facemorph_avatar_*`` bundles into a compact disk cache
(``<data_root>/work/cache/animations/local-clips/index-cache.json``) invalidated whenever
``endfield_assets.eidx`` changes.
"""
from __future__ import annotations

import json
import mmap
import os
from pathlib import Path
import re
import struct
import threading

from studio.paths import resolve_deps_dir, Work

_INDEX_CACHE_VERSION = 3
_MEM_LOCK = threading.Lock()
_MEM_CACHE: dict[str, tuple[int, int, dict]] = {}

# Matches character & shared body-type AnimationClips in endfield_assets.eidx:
#   \x01<uleb128 name_len><clip_name><uleb128 path_len>assets/beyond/arts/entity/actor/<bodytype>/<actor_or_common>/animations/...<ext>\x0dAnimationClip<i64 path_id><len><bundle>
_ACTOR_CLIP_RE = re.compile(
    rb'assets/beyond/arts/entity/actor/([a-z0-9_]+)/([a-z0-9_]+)/animations/([a-z0-9_/.-]{1,260}\.(?:fbx|anim))\x0dAnimationClip(.{8}).(Bundles/Windows/[^\x00-\x20]+?\.ab)',
    re.DOTALL,
)

# Matches companion / misc weapon prop AnimationClips (e.g. wpn_misc_0032 sheep clips):
_PROP_CLIP_RE = re.compile(
    rb'assets/beyond/arts/entity/wpn/misc/([a-z0-9_]+)/animations/([a-z0-9_/.-]{1,260}\.(?:fbx|anim))\x0dAnimationClip(.{8}).(Bundles/Windows/[^\x00-\x20]+?\.ab)',
    re.DOTALL,
)

# Matches character postmodel prefab bundle:
_POSTMODEL_RE = re.compile(
    rb'assets/beyond/dynamicassets/gameplay/actors/postmodels/characters/(chr_[0-9]+_[a-z0-9_]+)_postmodel\.prefab\x0aGameObject.{8}.(Bundles/Windows/[^\x00-\x20]+?\.ab)',
    re.DOTALL,
)

# Matches ability-entity postmodel prefab bundle (e.g. abilityentity_chr_0025_ardelia_sheep_postmodel):
_ABILITY_ENTITY_RE = re.compile(
    rb'(assets/beyond/dynamicassets/gameplay/actors/postmodels/abilityentities/(abilityentity_[a-z0-9_]+_postmodel)\.prefab)\x0aGameObject.{8}.(Bundles/Windows/[^\x00-\x20]+?\.ab)',
    re.DOTALL,
)

# Matches UI menu controller bundle:
_UI_CTRL_RE = re.compile(
    rb'assets/beyond/dynamicassets/gameplay/prefabs/uimodels/(chr_[0-9]+_[a-z0-9_]+)_controller\.controller[^\x00-\x1f]{0,4}[\x01-\x30][A-Za-z0-9_]+.{8}.(Bundles/Windows/[^\x00-\x20]+?\.ab)',
    re.DOTALL,
)

# Matches UI deco controller bundle:
_DECO_CTRL_RE = re.compile(
    rb'assets/beyond/dynamicassets/gameplay/prefabs/uimodels/decoitems/(chr_[0-9]+_[a-z0-9_]+_deco_[0-9]+)_controller\.controller[^\x00-\x1f]{0,4}[\x01-\x30][A-Za-z0-9_]+.{8}.(Bundles/Windows/[^\x00-\x20]+?\.ab)',
    re.DOTALL,
)

# Matches UI deco prefab bundle:
_DECO_PREFAB_RE = re.compile(
    rb'(assets/beyond/dynamicassets/gameplay/prefabs/uimodels/decoitems/(chr_[0-9]+_[a-z0-9_]+_deco_[0-9]+)\.prefab)\x0aGameObject.{8}.(Bundles/Windows/[^\x00-\x20]+?\.ab)',
    re.DOTALL,
)

# Matches facemorph avatar MonoBehaviour bundle:
_FACE_AVATAR_RE = re.compile(
    rb'assets/beyond/dynamicassets/gamedata/skeletalmorph/skeletalmorphcfg/([a-z0-9_]+)/data_facemorph_avatar_([a-z0-9_]+)\.asset\x0dMonoBehaviour(.{8}).(Bundles/Windows/[^\x00-\x20]+?\.ab)',
    re.DOTALL,
)


def _extract_preceding_name(data: mmap.mmap, path_start: int, path_len: int) -> str:
    """Recover the exact length-prefixed Unity asset m_Name immediately before the container path."""
    if path_len < 128:
        if path_start < 3 or data[path_start - 1] != path_len:
            return ''
        name_end = path_start - 1
    else:
        b0 = (path_len & 0x7F) | 0x80
        b1 = path_len >> 7
        if path_start < 4 or data[path_start - 2] != b0 or data[path_start - 1] != b1:
            return ''
        name_end = path_start - 2

    # Check 1-byte name length (< 128): \x01 <nlen> <name[nlen]>
    max_n = min(127, name_end - 2)
    for nlen in range(1, max_n + 1):
        len_pos = name_end - nlen - 1
        if data[len_pos] == nlen and data[len_pos - 1] == 1:
            raw = data[len_pos + 1:name_end]
            if all(32 <= b < 127 for b in raw):
                return raw.decode('ascii')
    # Check 2-byte name length (128..255): \x01 <b0> <b1> <name[nlen]>
    for nlen in range(128, min(255, name_end - 3) + 1):
        len_pos = name_end - nlen - 2
        if data[len_pos] == ((nlen & 0x7F) | 0x80) and data[len_pos + 1] == (nlen >> 7) and data[len_pos - 1] == 1:
            raw = data[len_pos + 2:name_end]
            if all(32 <= b < 127 for b in raw):
                return raw.decode('ascii')
    return ''


def _classify_source(rel_path: str, name: str) -> str:
    low = rel_path.lower()
    nlow = name.lower()
    if low.startswith('ui/') or '_ui_' in nlow or '_uiteam_' in nlow or nlow.endswith('_gacha'):
        return 'ui'
    if low.startswith('battle/') or '_battle_' in nlow:
        return 'battle'
    if low.startswith('interact/') or '_interact_' in nlow:
        return 'interact'
    if low.startswith('dialog/') or '_dialog_' in nlow:
        return 'dialog'
    if low.startswith('3c/') or any(k in nlow for k in ('_idle', '_walk', '_run', '_sprint', '_relax', '_jump', '_fall')):
        return '3c'
    return ''


def _guess_loop(name: str) -> bool:
    low = name.lower()
    return (
        '_loop' in low
        or low.endswith('idle')
        or '_idle_' in low
        or '_uiteam_idle' in low
        or low.endswith('_pose')
        or low.endswith('_camera_01')
    )


def default_eidx_path(deps_dir: Path | None = None) -> Path:
    base = Path(deps_dir) if deps_dir else resolve_deps_dir()
    return base / 'animestudio-workspace' / 'index' / 'endfield_assets.eidx'


def _scan_eidx(eidx_path: Path) -> dict:
    """Single-pass mmap scan extracting all animation-relevant asset references."""
    postmodels: dict[str, str] = {}
    ability_entities: dict[str, dict] = {}
    ui_controllers: dict[str, str] = {}
    deco_controllers: dict[str, list[dict]] = {}
    deco_prefabs: dict[str, dict] = {}
    face_avatars: dict[str, dict] = {}
    actor_body_type: dict[str, str] = {}
    actor_clips: dict[str, list[dict]] = {}
    body_common_clips: dict[str, list[dict]] = {}
    prop_clips: dict[str, list[dict]] = {}
    # Deduplicate (actor, clip_name, path_id)
    seen_clips: set[tuple[str, str, int]] = set()

    with eidx_path.open('rb') as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
        if not data[:25].startswith((
            b'\x13EFF_END_FIELD_INDEX\x03\x00\x00\x00',
            b'\x14EIEM_END_FIELD_INDEX\x03\x00\x00\x00',
        )):
            raise ValueError('Unsupported AnimeStudio index')

        for m in _POSTMODEL_RE.finditer(data):
            chr_key = m.group(1).decode('ascii', 'ignore').lower()
            if chr_key not in postmodels:
                postmodels[chr_key] = m.group(2).decode('ascii', 'ignore')

        for m in _ABILITY_ENTITY_RE.finditer(data):
            prefab_path = m.group(1).decode('ascii', 'ignore')
            stem = m.group(2).decode('ascii', 'ignore').lower()
            bundle = m.group(3).decode('ascii', 'ignore')
            if stem not in ability_entities:
                ability_entities[stem] = {'prefab': prefab_path, 'bundle': bundle}

        for m in _UI_CTRL_RE.finditer(data):
            chr_key = m.group(1).decode('ascii', 'ignore').lower()
            if chr_key not in ui_controllers:
                ui_controllers[chr_key] = m.group(2).decode('ascii', 'ignore')

        for m in _DECO_CTRL_RE.finditer(data):
            deco_id = m.group(1).decode('ascii', 'ignore').lower()
            chr_key = deco_id.rsplit('_deco_', 1)[0]
            bundle = m.group(2).decode('ascii', 'ignore')
            lst = deco_controllers.setdefault(chr_key, [])
            if not any(x['id'] == deco_id for x in lst):
                lst.append({'id': deco_id, 'bundle': bundle})

        for m in _DECO_PREFAB_RE.finditer(data):
            prefab_path = m.group(1).decode('ascii', 'ignore')
            deco_id = m.group(2).decode('ascii', 'ignore').lower()
            bundle = m.group(3).decode('ascii', 'ignore')
            if deco_id not in deco_prefabs:
                deco_prefabs[deco_id] = {'prefab': prefab_path, 'bundle': bundle}

        for m in _FACE_AVATAR_RE.finditer(data):
            body = m.group(1).decode('ascii', 'ignore').lower()
            actor = m.group(2).decode('ascii', 'ignore').lower()
            pid = struct.unpack('<q', m.group(3))[0]
            bundle = m.group(4).decode('ascii', 'ignore')
            if actor not in face_avatars:
                face_avatars[actor] = {'body': body, 'bundle': bundle, 'pathId': pid}

        for m in _ACTOR_CLIP_RE.finditer(data):
            body = m.group(1).decode('ascii', 'ignore').lower()
            actor = m.group(2).decode('ascii', 'ignore').lower()
            rel = m.group(3).decode('ascii', 'ignore')
            pid = struct.unpack('<q', m.group(4))[0]
            bundle = m.group(5).decode('ascii', 'ignore')
            path_len = m.end(3) - m.start(0)
            name = _extract_preceding_name(data, m.start(0), path_len) or Path(rel).stem
            # Skip cloth-only / curve-only / additive helper / camera-only clips from main list
            nlow = name.lower()
            if any(skip in nlow for skip in ('onlycloth', '_curve_collection', '_uncommon_trs', '_cloth_ao', '_cam')):
                continue
            dedup_key = (f'{body}/{actor}', name, pid)
            if dedup_key in seen_clips:
                continue
            seen_clips.add(dedup_key)
            rec = {
                'name': name,
                'path': rel,
                'bundle': bundle,
                'pathId': pid,
                'source': _classify_source(rel, name),
                'loop': _guess_loop(name),
            }
            if actor == 'common':
                body_common_clips.setdefault(body, []).append(rec)
            else:
                actor_body_type.setdefault(actor, body)
                actor_clips.setdefault(actor, []).append(rec)

        for m in _PROP_CLIP_RE.finditer(data):
            prop_id = m.group(1).decode('ascii', 'ignore').lower()
            rel = m.group(2).decode('ascii', 'ignore')
            pid = struct.unpack('<q', m.group(3))[0]
            bundle = m.group(4).decode('ascii', 'ignore')
            path_len = m.end(2) - m.start(0)
            name = _extract_preceding_name(data, m.start(0), path_len) or Path(rel).stem
            nlow = name.lower()
            if any(skip in nlow for skip in ('onlycloth', '_curve_collection', '_uncommon_trs', '_cloth_ao', '_cam')):
                continue
            dedup_key = (f'prop/{prop_id}', name, pid)
            if dedup_key in seen_clips:
                continue
            seen_clips.add(dedup_key)
            prop_clips.setdefault(prop_id, []).append(
                {
                    'name': name,
                    'path': rel,
                    'bundle': bundle,
                    'pathId': pid,
                    'source': _classify_source(rel, name),
                    'loop': _guess_loop(name),
                }
            )

    # Sort clips deterministically
    for lst in actor_clips.values():
        lst.sort(key=lambda r: (r['name'].lower(), r['pathId']))
    for lst in body_common_clips.values():
        lst.sort(key=lambda r: (r['name'].lower(), r['pathId']))
    for lst in prop_clips.values():
        lst.sort(key=lambda r: (r['name'].lower(), r['pathId']))

    return {
        'version': _INDEX_CACHE_VERSION,
        'postmodels': postmodels,
        'abilityEntities': ability_entities,
        'uiControllers': ui_controllers,
        'decoControllers': deco_controllers,
        'decoPrefabs': deco_prefabs,
        'faceAvatars': face_avatars,
        'actorBodyTypes': actor_body_type,
        'actorClips': actor_clips,
        'bodyCommonClips': body_common_clips,
        'propClips': prop_clips,
    }


def lookup_cab_bundles(eidx_path: Path, cab_names: set[str]) -> dict[str, str]:
    """Resolve a small set of ``CAB-*`` names to their ``Bundles/Windows/...ab`` paths via eidx."""
    if not cab_names or not eidx_path.is_file():
        return {}
    out: dict[str, str] = {}
    with eidx_path.open('rb') as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
        for cab in cab_names:
            needle = b'\x02' + bytes([len(cab)]) + cab.encode('ascii')
            idx = data.find(needle)
            if idx < 0:
                continue
            pos = idx + len(needle)
            if pos >= len(data):
                continue
            blen = data[pos]
            if blen & 0x80:
                blen = (blen & 0x7F) | (data[pos + 1] << 7)
                pos += 2
            else:
                pos += 1
            bundle = data[pos:pos + blen].decode('ascii', 'ignore')
            if bundle.startswith('Bundles/'):
                out[cab] = bundle
    return out


def load_local_anim_index(data_root: Path, deps_dir: Path | None = None) -> dict | None:
    """Return the cached local animation index, scanning ``endfield_assets.eidx`` once per update."""
    eidx_path = default_eidx_path(deps_dir)
    if not eidx_path.is_file():
        return None
    try:
        st = eidx_path.stat()
    except OSError:
        return None

    cache_key = str(eidx_path.resolve())
    with _MEM_LOCK:
        mem = _MEM_CACHE.get(cache_key)
        if mem is not None and mem[0] == st.st_mtime_ns and mem[1] == st.st_size:
            return mem[2]

    cache_file = data_root / Work.CLIPS / 'index-cache.json'
    if cache_file.is_file():
        try:
            doc = json.loads(cache_file.read_text(encoding='utf-8'))
            if (
                isinstance(doc, dict)
                and doc.get('version') == _INDEX_CACHE_VERSION
                and doc.get('mtime_ns') == st.st_mtime_ns
                and doc.get('size') == st.st_size
                and isinstance(doc.get('postmodels'), dict)
            ):
                with _MEM_LOCK:
                    _MEM_CACHE[cache_key] = (st.st_mtime_ns, st.st_size, doc)
                return doc
        except (OSError, ValueError, TypeError):
            pass

    doc = _scan_eidx(eidx_path)
    doc['mtime_ns'] = st.st_mtime_ns
    doc['size'] = st.st_size
    try:
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache_file.with_suffix(f'.{os.getpid()}.tmp')
        tmp.write_text(json.dumps(doc, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
        tmp.replace(cache_file)
    except OSError:
        pass
    with _MEM_LOCK:
        _MEM_CACHE[cache_key] = (st.st_mtime_ns, st.st_size, doc)
    return doc


def resolve_local_character(index: dict, character_hint: str) -> tuple[str | None, str | None]:
    """Resolve *character_hint* (e.g. ``ardelia``, ``chr_0025_ardelia``, ``lino``) to ``(chr_key, actor)``."""
    from studio.viewer.warfarin_clips import ACTOR_TO_WARFARIN_KEY

    hint = (character_hint or '').strip().lower()
    if not hint:
        return None, None
    postmodels: dict[str, str] = index.get('postmodels') or {}

    chr_key = ACTOR_TO_WARFARIN_KEY.get(hint)
    if not chr_key and hint.startswith('chr_'):
        chr_key = hint.removesuffix('_postmodel')
    if not chr_key:
        norm = hint.replace('_', '').replace('-', '')
        for k, v in ACTOR_TO_WARFARIN_KEY.items():
            if k.replace('_', '').replace('-', '') == norm:
                chr_key = v
                break
    if not chr_key:
        for k in sorted(postmodels):
            actor = k.split('_', 2)[-1]
            if actor == hint or k == hint or k.endswith('_' + hint):
                chr_key = k
                break
    if not chr_key or chr_key not in postmodels:
        return None, None
    actor = chr_key.split('_', 2)[-1]
    return chr_key, actor


def list_local_clips_for_character(index: dict, chr_key: str, actor: str) -> list[dict]:
    """Return actor-specific + shared body-type AnimationClip records for one character."""
    own = list((index.get('actorClips') or {}).get(actor) or [])
    body = (index.get('actorBodyTypes') or {}).get(actor)
    if not body:
        fav = (index.get('faceAvatars') or {}).get(actor)
        if fav:
            body = fav.get('body')
    seen_names = {c['name'].lower() for c in own}
    combined = list(own)
    if body:
        for c in (index.get('bodyCommonClips') or {}).get(body) or []:
            if c['name'].lower() not in seen_names:
                seen_names.add(c['name'].lower())
                combined.append(c)
    return combined
