"""Offline bone-driven facial expression rig builder from local Endfield VFS & bundles.

Synthesizes the exact ``WarfarinFaceRigData`` schema (``bones``, ``base``,
``ctrls``, ``emotions``, ``blinks``, ``speyes``, ``anims``) consumed by
``apps/studio-desktop/src/viewer/faceRig.ts`` directly from:

1. ``data_facemorph_avatar_<actor>.asset`` (Unity MonoBehaviour with
   ``ManagedReferencesRegistry`` read via ``EiemAnimationSourceReader``) -> ``bones``, ``base``, ``ctrls``
2. ``Json/StringPool/StringPool*.byte`` (LZ4-compressed ``USPC`` string table)
3. ``Json/SkeletalMorph/SkeletalMorphAnim/Emotion/*.json`` (MemoryPack binary) -> ``emotions``
4. ``Json/SkeletalMorph/SkeletalMorphAnim/MorphAnimation/*.json`` (MemoryPack + Unity Hermite curves) -> ``blinks``, ``speyes``, ``anims``

Results are cached to ``<data_root>/work/cache/animations/local-clips/<chr_key>/face.json`` so
subsequent opens are instant with zero network requests.
"""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import struct
import threading
from typing import Any

from studio.core.endfield_exporter import EndfieldExporter
from studio.paths import Work

_FACE_CACHE_VERSION = 1
_POOL_LOCK = threading.Lock()
_POOL_CACHE: dict[tuple[str, int], list[str]] = {}
_SHARED_EMO_LOCK = threading.Lock()
_SHARED_EMO_CACHE: dict[str, tuple[dict, dict, dict]] = {}


def _lz4_decompress(src: bytes) -> bytes:
    """Decompress one raw LZ4 block (used by Endfield ``USPC`` StringPool chunks)."""
    out = bytearray()
    i, n = 0, len(src)
    while i < n:
        tok = src[i]
        i += 1
        lit = tok >> 4
        if lit == 15:
            while i < n:
                b = src[i]
                i += 1
                lit += b
                if b != 255:
                    break
        out.extend(src[i:i + lit])
        i += lit
        if i >= n:
            break
        off = src[i] | (src[i + 1] << 8)
        i += 2
        mlen = (tok & 15) + 4
        if mlen == 19:
            while i < n:
                b = src[i]
                i += 1
                mlen += b
                if b != 255:
                    break
        start = len(out) - off
        if off >= mlen:
            out.extend(out[start:start + mlen])
        else:
            for k in range(mlen):
                out.append(out[start + k])
    return bytes(out)


def _string_pool_lookup(exporter: EndfieldExporter, idx: int) -> str:
    if idx < 0 or idx > 500_000:
        return ''
    chunk_id, row = divmod(idx, 4000)
    cache_key = (str(exporter.game_dir), chunk_id)
    with _POOL_LOCK:
        chunk = _POOL_CACHE.get(cache_key)
    if chunk is None:
        vpath = f'Json/StringPool/StringPool{chunk_id}.byte'
        try:
            raw = exporter.read_vfs(vpath)
        except Exception:  # noqa: BLE001 - Broad catch: CLR VFS read fallback
            return ''
        base = 4 if len(raw) >= 8 and raw[4:8] == b'USPC' else 0
        if len(raw) < base + 24 or raw[base:base + 4] != b'USPC':
            return ''
        _, _, _, count, _, comp = struct.unpack_from('<4sIIIII', raw, base)
        payload = _lz4_decompress(raw[base + 24:base + 24 + comp])
        offsets = struct.unpack_from(f'<{count}I', payload, 4)
        sbase = 4 + count * 4
        chunk = []
        for i in range(count):
            pos = sbase + offsets[i]
            slen = struct.unpack_from('<I', payload, pos)[0]
            chunk.append(payload[pos + 4:pos + 4 + slen].decode('utf-8', 'ignore'))
        with _POOL_LOCK:
            _POOL_CACHE[cache_key] = chunk
    return chunk[row] if 0 <= row < len(chunk) else ''


def _sample_hermite_curve(keys: list[tuple[float, float, float, float]], duration: float, rate: int = 60) -> list[float]:
    """Evaluate a Unity AnimationCurve (cubic Hermite spline) at fixed *rate* Hz."""
    n_samples = max(2, int(round(duration * rate)) + 1)
    if not keys:
        return [0.0] * n_samples
    if len(keys) == 1:
        val = round(keys[0][1], 4)
        return [val] * n_samples
    out: list[float] = []
    ki = 0
    last = len(keys) - 1
    for frame in range(n_samples):
        t = frame / float(rate)
        if t <= keys[0][0]:
            out.append(round(keys[0][1], 4))
            continue
        if t >= keys[last][0]:
            out.append(round(keys[last][1], 4))
            continue
        while ki < last - 1 and keys[ki + 1][0] < t:
            ki += 1
        t0, v0, _in0, out0 = keys[ki]
        t1, v1, in1, _out1 = keys[ki + 1]
        dt = t1 - t0
        if dt <= 1e-8 or math.isinf(out0) or math.isinf(in1):
            out.append(round(v0, 4))
            continue
        u = (t - t0) / dt
        u2 = u * u
        u3 = u2 * u
        h00 = 2.0 * u3 - 3.0 * u2 + 1.0
        h10 = u3 - 2.0 * u2 + u
        h01 = -2.0 * u3 + 3.0 * u2
        h11 = u3 - u2
        val = h00 * v0 + h10 * dt * out0 + h01 * v1 + h11 * dt * in1
        if not math.isfinite(val):
            val = v0
        out.append(round(val, 4))
    return out


def _read_curve_list(exporter: EndfieldExporter, raw: bytes, off: int) -> tuple[list[tuple[str, list[tuple[float, float, float, float]]]], int]:
    if off + 4 > len(raw):
        return [], off
    cnt = struct.unpack_from('<i', raw, off)[0]
    off += 4
    if cnt <= 0:
        return [], off
    curves = []
    for _ in range(cnt):
        if off + 6 > len(raw):
            break
        _mc = raw[off]
        off += 1
        sid = struct.unpack_from('<i', raw, off)[0]
        off += 4
        _cc = raw[off]
        off += 1
        _pre, _post, nkeys = struct.unpack_from('<3i', raw, off)
        off += 12
        keys = []
        for _ in range(max(0, nkeys)):
            if off + 28 > len(raw):
                break
            t, v, it, ot, _iw, _ow, _wm = struct.unpack_from('<6fi', raw, off)
            off += 28
            keys.append((t, v, it, ot))
        cname = _string_pool_lookup(exporter, sid)
        if cname:
            curves.append((cname, keys))
    return curves, off


def _parse_morph_animation(exporter: EndfieldExporter, raw: bytes, rate: int = 60) -> dict | None:
    """Decode one ``Json/SkeletalMorph/SkeletalMorphAnim/MorphAnimation/*.json`` MemoryPack binary."""
    if len(raw) < 16 or raw[0] < 10:
        return None
    try:
        off = 1
        brow_l, off = _read_curve_list(exporter, raw, off)
        brow_r, off = _read_curve_list(exporter, raw, off)
        duration = float(struct.unpack_from('<f', raw, off)[0])
        off += 4
        eye_l, off = _read_curve_list(exporter, raw, off)
        eye_r, off = _read_curve_list(exporter, raw, off)
        # Fields 5..7: isLipSync (byte), pauseBlink (byte), int32 (0), then mouth curves (field 8)
        pause_blink = False
        mouth: list = []
        if off + 6 <= len(raw):
            _is_lip = raw[off]
            pause_blink = bool(raw[off + 1])
            off += 2
            # Field 7 is either int32 count (0) or extra part list; check if mouth follows at +4
            if off + 4 <= len(raw):
                extra_cnt = struct.unpack_from('<i', raw, off)[0]
                if extra_cnt == 0:
                    off += 4
                    mouth, off = _read_curve_list(exporter, raw, off)
                else:
                    mouth, off = _read_curve_list(exporter, raw, off)
        if duration <= 0.0:
            # Infer duration from max key time
            max_t = 0.0
            for group in (brow_l, brow_r, eye_l, eye_r, mouth):
                for _, ks in group:
                    if ks:
                        max_t = max(max_t, ks[-1][0])
            duration = max(max_t, 1.0 / rate)

        parts: dict[str, list[list[Any]]] = {}
        for part_key, group in (('browL', brow_l), ('browR', brow_r), ('eyeL', eye_l), ('eyeR', eye_r), ('mouth', mouth)):
            if not group:
                continue
            compiled = [[cname, _sample_hermite_curve(ks, duration, rate)] for cname, ks in group]
            if compiled:
                parts[part_key] = compiled
        if not parts:
            return None
        res: dict[str, Any] = {'rate': rate, 'duration': round(duration, 6), 'parts': parts}
        if pause_blink:
            res['pauseBlink'] = True
        return res
    except (struct.error, IndexError, ValueError, TypeError, OverflowError):
        return None


def _parse_emotion(exporter: EndfieldExporter, raw: bytes) -> dict | None:
    """Decode one ``Json/SkeletalMorph/SkeletalMorphAnim/Emotion/*.json`` MemoryPack binary."""
    if len(raw) < 32 or raw[0] < 9:
        return None
    try:
        off = 1
        blink_sid = struct.unpack_from('<i', raw, off)[0]
        off += 4
        interval, rng, speed, _max_spd = struct.unpack_from('<4f', raw, off)
        off += 16
        n_micro = struct.unpack_from('<i', raw, off)[0]
        off += 4 + max(0, n_micro) * 4
        _emo_name_sid = struct.unpack_from('<i', raw, off)[0]
        off += 4
        _prio = struct.unpack_from('<i', raw, off)[0]
        off += 4
        if off >= len(raw):
            return None
        _pose_fields = raw[off]
        off += 1

        def _read_weights(pos: int) -> tuple[list[list[Any]], int]:
            cnt = struct.unpack_from('<i', raw, pos)[0]
            pos += 4
            if cnt <= 0:
                return [], pos
            items = []
            for _ in range(cnt):
                _fc = raw[pos]
                pos += 1
                sid, w = struct.unpack_from('<if', raw, pos)
                pos += 8
                cname = _string_pool_lookup(exporter, sid)
                if cname:
                    items.append([cname, round(float(w), 4)])
            return items, pos

        brow_l, off = _read_weights(off)
        brow_r, off = _read_weights(off)
        eye_l, off = _read_weights(off)
        eye_r, off = _read_weights(off)
        _lip_flag = raw[off]
        off += 1
        mouth, off = _read_weights(off)

        # Tail of PoseConfig (3 int32s) + field 9 (int32) + field 10 (speye strId) + field 11 (speyeSpeed float)
        speye_name = ''
        speye_speed = 1.0
        if off + 24 <= len(raw):
            off += 16
            speye_sid = struct.unpack_from('<i', raw, off)[0]
            off += 4
            speye_speed = float(struct.unpack_from('<f', raw, off)[0])
            raw_sp = _string_pool_lookup(exporter, speye_sid)
            if raw_sp:
                speye_name = Path(raw_sp).stem

        parts: dict[str, list[list[Any]]] = {}
        for k, v in (('eyeL', eye_l), ('eyeR', eye_r), ('browL', brow_l), ('browR', brow_r), ('mouth', mouth)):
            if v:
                parts[k] = v

        raw_blink = _string_pool_lookup(exporter, blink_sid)
        blink_name = Path(raw_blink).stem if raw_blink else ''

        out: dict[str, Any] = {'parts': parts}
        if blink_name:
            out['blink'] = blink_name
        if interval > 0:
            out['interval'] = round(float(interval), 4)
        if rng >= 0:
            out['range'] = round(float(rng), 4)
        if speed > 0:
            out['speed'] = round(float(speed), 4)
        if speye_name:
            out['speye'] = speye_name
            out['speyeSpeed'] = round(float(speye_speed), 4)
        return out
    except (struct.error, IndexError, ValueError, TypeError, OverflowError):
        return None


def _load_shared_emotions_and_blinks(exporter: EndfieldExporter) -> tuple[dict, dict, dict]:
    """Load shared emotions, blinks, and speye drift curves once per game install."""
    gkey = str(exporter.game_dir)
    with _SHARED_EMO_LOCK:
        cached = _SHARED_EMO_CACHE.get(gkey)
        if cached is not None:
            return cached

    emotions: dict[str, dict] = {}
    blink_names: set[str] = set()
    speye_names: set[str] = set()

    emo_prefix = 'Json/SkeletalMorph/SkeletalMorphAnim/Emotion/data_facialmorph_emotion_'
    for key in exporter.archive_keys(emo_prefix, '.json'):
        emo_id = key[len(emo_prefix):-5].lower()
        try:
            parsed = _parse_emotion(exporter, exporter.read_vfs(key))
        except Exception:  # noqa: BLE001 - Broad catch: CLR VFS emotion decode isolation
            parsed = None
        if parsed is None:
            continue
        emotions[emo_id] = parsed
        if parsed.get('blink'):
            blink_names.add(str(parsed['blink']))
        if parsed.get('speye'):
            speye_names.add(str(parsed['speye']))

    blinks: dict[str, dict] = {}
    for bname in sorted(blink_names):
        vpath = f'Json/SkeletalMorph/SkeletalMorphAnim/MorphAnimation/{bname}.json'
        try:
            parsed = _parse_morph_animation(exporter, exporter.read_vfs(vpath))
            if parsed:
                blinks[bname] = parsed
        except Exception:  # noqa: BLE001 - Broad catch: CLR VFS blink decode isolation
            continue

    speyes: dict[str, dict] = {}
    for sname in sorted(speye_names):
        vpath = f'Json/SkeletalMorph/SkeletalMorphAnim/MorphAnimation/{sname}.json'
        try:
            parsed = _parse_morph_animation(exporter, exporter.read_vfs(vpath))
            if parsed:
                speyes[sname] = parsed
        except Exception:  # noqa: BLE001 - Broad catch: CLR VFS speye decode isolation
            continue

    result = (emotions, blinks, speyes)
    with _SHARED_EMO_LOCK:
        _SHARED_EMO_CACHE[gkey] = result
    return result


def build_local_face_rig(
    exporter: EndfieldExporter,
    data_root: Path,
    chr_key: str,
    actor: str,
    face_avatar_bundle: str,
) -> dict | None:
    """Build and cache ``work/cache/animations/local-clips/<chr_key>/face.json`` from local game data."""
    cache_file = data_root / Work.CLIPS / chr_key / 'face.json'
    if cache_file.is_file():
        try:
            doc = json.loads(cache_file.read_text(encoding='utf-8'))
            if doc.get('_version') == _FACE_CACHE_VERSION and doc.get('bones') and doc.get('emotions'):
                return doc
        except (OSError, ValueError, TypeError):
            pass

    from System.Reflection import BindingFlags
    flags = BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic
    src_reader = exporter.runtime.gui_assembly.GetType('AnimeStudio.GUI.EiemAnimationSourceReader', True)
    read_m = src_reader.GetMethod('Read', flags)

    mgr = exporter.load_bundle(face_avatar_bundle)
    avatar_doc = None
    for af in mgr.assetsFileList:
        for obj in af.Objects:
            if type(obj).__name__ == 'MonoBehaviour':
                try:
                    cand = json.loads(str(read_m.Invoke(None, [obj])))
                except Exception:  # noqa: BLE001 - Broad catch: CLR MonoBehaviour probe
                    continue
                if isinstance(cand, dict) and isinstance(cand.get('data'), dict) and 'allBoneNames' in cand['data']:
                    avatar_doc = cand
                    break
        if avatar_doc is not None:
            break

    if not avatar_doc:
        return None

    adata = avatar_doc['data']
    bones: list[str] = [str(b) for b in (adata.get('allBoneNames') or [])]
    if not bones:
        return None

    # Map boneID -> index in bones list via basePoseConfig ordering
    base_cfg = adata.get('basePoseConfig') or []
    bone_id_to_idx: dict[int, int] = {}
    base: list[list[float]] = []
    for idx, entry in enumerate(base_cfg):
        bid = int(entry.get('boneID', idx))
        bone_id_to_idx[bid] = idx
        p = entry.get('position') or {}
        r = entry.get('rotation') or {}
        s = entry.get('scale') or {}
        base.append([
            round(float(p.get('x', 0.0)), 6),
            round(float(p.get('y', 0.0)), 6),
            round(float(p.get('z', 0.0)), 6),
            round(float(r.get('x', 0.0)), 4),
            round(float(r.get('y', 0.0)), 4),
            round(float(r.get('z', 0.0)), 4),
            round(float(s.get('x', 1.0)), 4),
            round(float(s.get('y', 1.0)), 4),
            round(float(s.get('z', 1.0)), 4),
        ])

    # Build ctrls map from morphMappingNames + references.RefIds
    refs_by_rid: dict[int, dict] = {}
    for ref in (avatar_doc.get('references') or {}).get('RefIds') or []:
        rid = ref.get('rid')
        if rid is not None and isinstance(ref.get('data'), dict):
            refs_by_rid[int(rid)] = ref['data']

    ctrl_names = adata.get('morphMappingNames') or []
    ctrl_cfgs = adata.get('morphMappingCfgs') or []
    ctrls: dict[str, list[list[float]]] = {}
    for idx, cfg in enumerate(ctrl_cfgs):
        if idx >= len(ctrl_names):
            break
        cname = str(ctrl_names[idx])
        rid = cfg.get('rid') if isinstance(cfg, dict) else None
        rdata = refs_by_rid.get(int(rid)) if rid is not None else None
        if not rdata:
            continue
        rows: list[list[float]] = []
        for b in rdata.get('bones') or []:
            bid = int(b.get('boneID', -1))
            bidx = bone_id_to_idx.get(bid)
            if bidx is None:
                continue
            p = b.get('position') or {}
            r = b.get('rotation') or {}
            s = b.get('scale') or {}
            px, py, pz = float(p.get('x', 0.0)), float(p.get('y', 0.0)), float(p.get('z', 0.0))
            rx, ry, rz = float(r.get('x', 0.0)), float(r.get('y', 0.0)), float(r.get('z', 0.0))
            sx, sy, sz = float(s.get('x', 0.0)), float(s.get('y', 0.0)), float(s.get('z', 0.0))
            if abs(sx) > 1e-6 or abs(sy) > 1e-6 or abs(sz) > 1e-6:
                rows.append([
                    bidx,
                    round(px, 6), round(py, 6), round(pz, 6),
                    round(rx, 4), round(ry, 4), round(rz, 4),
                    round(sx, 4), round(sy, 4), round(sz, 4),
                ])
            elif any(abs(v) > 1e-7 for v in (px, py, pz, rx, ry, rz)):
                rows.append([
                    bidx,
                    round(px, 6), round(py, 6), round(pz, 6),
                    round(rx, 4), round(ry, 4), round(rz, 4),
                ])
        if rows:
            ctrls[cname] = rows

    emotions, blinks, speyes = _load_shared_emotions_and_blinks(exporter)

    # Actor-specific facial animations (e.g. ardelia_anim_battle_attack_01)
    anims: dict[str, dict] = {}
    anim_prefix = f'Json/SkeletalMorph/SkeletalMorphAnim/MorphAnimation/data_facialmorph_anim_{actor}_anim_'
    for key in exporter.archive_keys(anim_prefix, '.json'):
        anim_id = key[len('Json/SkeletalMorph/SkeletalMorphAnim/MorphAnimation/data_facialmorph_anim_'):-5].lower()
        try:
            parsed = _parse_morph_animation(exporter, exporter.read_vfs(key))
            if parsed:
                anims[anim_id] = parsed
        except Exception:  # noqa: BLE001 - Broad catch: CLR VFS anim decode isolation
            continue

    face_doc = {
        '_version': _FACE_CACHE_VERSION,
        'bones': bones,
        'base': base,
        'ctrls': ctrls,
        'emotions': emotions,
        'blinks': blinks,
        'speyes': speyes,
        'anims': anims,
    }
    try:
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache_file.with_suffix(f'.{os.getpid()}.tmp')
        tmp.write_text(json.dumps(face_doc, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
        tmp.replace(cache_file)
    except OSError:
        pass
    return face_doc
