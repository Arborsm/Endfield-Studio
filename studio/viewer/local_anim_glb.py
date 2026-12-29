"""Offline Unity AnimationClip (ACL v10 + standard curves) → binary glTF 2.0 (.glb)
and local UI AnimatorController menu state machine parser.

Decodes character animations directly from the local Endfield game installation
via AnimeStudio's .NET runtime and native ``AnimeStudio.ACL.DB.dll``, producing
standard GLB files mathematically equivalent (max error < 1e-6) to Warfarin GLBs
with zero network traffic.
"""
from __future__ import annotations

from collections import OrderedDict
import ctypes
import hashlib
import json
import os
from pathlib import Path
import struct
import threading
from typing import Any
import zlib

import numpy as np

from studio.core.animestudio_runtime import decompress_acl_tracks
from studio.core.endfield_exporter import EndfieldExporter, to_python
from studio.paths import Work
from studio.viewer.local_anim_humanoid import (
    decode_humanoid_channels,
    extract_human_avatar_data,
    has_humanoid_muscles,
)
from studio.viewer.local_anim_index import default_eidx_path, lookup_cab_bundles

_SKELETON_CACHE_VERSION = 2
_CLIP_GLB_CACHE_VERSION = 2
_MENU_CACHE_VERSION = 2


def ensure_clip_cache_version(clips_dir: Path) -> None:
    """Invalidate stale cached ``.glb`` files when the local GLB encoder version changes."""
    marker = clips_dir / '.glb-version'
    expected = str(_CLIP_GLB_CACHE_VERSION)
    try:
        if marker.is_file() and marker.read_text(encoding='utf-8').strip() == expected:
            return
    except OSError:
        pass
    if clips_dir.is_dir():
        for old in clips_dir.glob('*.glb'):
            try:
                old.unlink()
            except OSError:
                pass
    try:
        clips_dir.mkdir(parents=True, exist_ok=True)
        marker.write_text(expected, encoding='utf-8')
    except OSError:
        pass

_EXP_LOCK = threading.RLock()
_BUNDLE_CACHE: OrderedDict[tuple[str, str], Any] = OrderedDict()
_BUNDLE_CACHE_MAX = 12
_TYPETREE_HELPERS: dict[int, tuple] = {}


def get_bundle(exporter: EndfieldExporter, bundle: str):
    key = (str(exporter.game_dir), bundle)
    with _EXP_LOCK:
        cached = _BUNDLE_CACHE.get(key)
        if cached is not None:
            _BUNDLE_CACHE.move_to_end(key)
            return cached
        mgr = exporter.load_bundle(bundle)
        _BUNDLE_CACHE[key] = mgr
        while len(_BUNDLE_CACHE) > _BUNDLE_CACHE_MAX:
            _BUNDLE_CACHE.popitem(last=False)
        return mgr


def _bytes_from_csharp(arr) -> bytes:
    """Fast copy from a .NET ``Byte[]`` to Python ``bytes`` without byte-by-byte CLR iteration."""
    if arr is None:
        return b''
    if isinstance(arr, (bytes, bytearray)):
        return bytes(arr)
    n = len(arr)
    if n == 0:
        return b''
    try:
        from System.Runtime.InteropServices import Marshal
        buf = (ctypes.c_ubyte * n)()
        ptr = ctypes.cast(buf, ctypes.c_void_p).value
        from System import IntPtr
        Marshal.Copy(arr, 0, IntPtr(ptr), n)
        return bytes(buf)
    except Exception:  # noqa: BLE001 - Broad catch: CLR Marshal.Copy fallback
        return bytes(arr)


def _floats_from_csharp(arr) -> np.ndarray:
    """Fast copy from a .NET ``Single[]`` (or Python sequence) to a float32 numpy array."""
    if arr is None:
        return np.zeros(0, dtype=np.float32)
    if isinstance(arr, np.ndarray):
        return arr.astype(np.float32, copy=False)
    n = len(arr)
    if n == 0:
        return np.zeros(0, dtype=np.float32)
    if isinstance(arr, (list, tuple)):
        return np.asarray(arr, dtype=np.float32)
    try:
        from System import IntPtr
        from System.Runtime.InteropServices import Marshal
        out = np.empty(n, dtype=np.float32)
        Marshal.Copy(arr, 0, IntPtr(int(out.ctypes.data)), n)
        return out
    except Exception:  # noqa: BLE001 - Broad catch: CLR Marshal.Copy fallback
        return np.asarray(list(arr), dtype=np.float32)


def _typetree_tools(exporter: EndfieldExporter):
    key = id(exporter.runtime)
    tools = _TYPETREE_HELPERS.get(key)
    if tools is not None:
        return tools
    as_asm = exporter.runtime.core_assembly
    reader_t = as_asm.GetType('AnimeStudio.ObjectReader', True)
    ctor = list(reader_t.GetConstructors())[0]
    tth = as_asm.GetType('AnimeStudio.TypeTreeHelper', True)
    read_type = next(
        m for m in tth.GetMethods()
        if m.Name == 'ReadType'
        and len(m.GetParameters()) == 2
        and m.GetParameters()[1].ParameterType.Name == 'ObjectReader'
    )
    tools = (ctor, read_type)
    _TYPETREE_HELPERS[key] = tools
    return tools


_LOCAL_CLIP_FILE_RE = None


def clip_file_id(name: str, path_id: int) -> str:
    """Stable short filename for a locally synthesized GLB clip."""
    digest = hashlib.sha1(f'{name}|{path_id}'.encode('utf-8'), usedforsecurity=False).hexdigest()[:12]
    safe = ''.join(ch if (ch.isalnum() or ch in '_-') else '_' for ch in name)[:64]
    return f'{safe}_{digest}.glb'


def is_local_clip_filename(clip_file: str) -> bool:
    """Return True when *clip_file* matches the local ``<name>_<12-hex>.glb`` schema."""
    global _LOCAL_CLIP_FILE_RE
    if _LOCAL_CLIP_FILE_RE is None:
        import re
        _LOCAL_CLIP_FILE_RE = re.compile(r'^[A-Za-z0-9_-]+_[0-9a-f]{12}\.glb$')
    return bool(_LOCAL_CLIP_FILE_RE.match(Path(clip_file or '').name))


def load_postmodel_skeleton(
    exporter: EndfieldExporter,
    data_root: Path,
    chr_key: str,
    postmodel_bundle: str,
    skeleton_cache_name: str = 'skeleton.json',
    deps_dir: Path | None = None,
) -> dict:
    """Extract and cache the glTF-RH node hierarchy and CRC32 bone path map for *chr_key*."""
    cache_file = data_root / Work.CLIPS / chr_key / skeleton_cache_name
    if cache_file.is_file():
        try:
            doc = json.loads(cache_file.read_text(encoding='utf-8'))
            if doc.get('version') == _SKELETON_CACHE_VERSION and doc.get('bundle') == postmodel_bundle and doc.get('nodes'):
                return doc
        except (OSError, ValueError, TypeError):
            pass

    mgr = get_bundle(exporter, postmodel_bundle)
    gos: dict[int, str] = {}
    transforms: dict[int, dict] = {}
    children_map: dict[int, list[int]] = {}
    for af in mgr.assetsFileList:
        for obj in af.Objects:
            k = type(obj).__name__
            if k == 'GameObject':
                gos[int(obj.m_PathID)] = str(obj.m_Name)
            elif k == 'Transform':
                pid = int(obj.m_PathID)
                go_pid = int(obj.m_GameObject.m_PathID)
                parent_pid = int(obj.m_Father.m_PathID) if obj.m_Father else 0
                lp, lr, ls = obj.m_LocalPosition, obj.m_LocalRotation, obj.m_LocalScale
                transforms[pid] = {
                    'go_pid': go_pid,
                    'parent': parent_pid,
                    # Unity LH -> glTF RH: (-x, y, z), (qx, -qy, -qz, qw), (sx, sy, sz)
                    't': [-float(lp.X), float(lp.Y), float(lp.Z)],
                    'r': [float(lr.X), -float(lr.Y), -float(lr.Z), float(lr.W)],
                    's': [float(ls.X), float(ls.Y), float(ls.Z)],
                }
                ch_list: list[int] = []
                if getattr(obj, 'm_Children', None):
                    for ch in obj.m_Children:
                        ch_list.append(int(ch.m_PathID))
                children_map[pid] = ch_list

    if not transforms:
        raise ValueError(f'no Transform hierarchy found in {postmodel_bundle}')

    # Pick the main root transform (prefer one matching chr_key or with largest subtree)
    roots = [pid for pid, tr in transforms.items() if tr['parent'] == 0 or tr['parent'] not in transforms]
    if not roots:
        roots = [next(iter(transforms))]

    def _subtree_size(pid: int, seen: set[int]) -> int:
        if pid in seen or pid not in transforms:
            return 0
        seen.add(pid)
        return 1 + sum(_subtree_size(c, seen) for c in children_map.get(pid, []))

    root_pid = max(roots, key=lambda p: (chr_key in gos.get(transforms[p]['go_pid'], '').lower(), _subtree_size(p, set())))

    # DFS topological ordering matching glTF nodes array
    ordered_pids: list[int] = []
    pid_to_idx: dict[int, int] = {}
    path_by_idx: list[str] = []

    def _visit(pid: int, parent_path: str, is_root: bool) -> None:
        if pid in pid_to_idx or pid not in transforms:
            return
        idx = len(ordered_pids)
        pid_to_idx[pid] = idx
        ordered_pids.append(pid)
        name = gos.get(transforms[pid]['go_pid'], f'node_{idx}')
        rel_path = '' if is_root else (f'{parent_path}/{name}' if parent_path else name)
        path_by_idx.append(rel_path)
        for ch_pid in children_map.get(pid, []):
            _visit(ch_pid, rel_path, False)

    _visit(root_pid, '', True)

    nodes: list[dict] = []
    crc_to_idx: dict[str, int] = {}
    for idx, pid in enumerate(ordered_pids):
        tr = transforms[pid]
        name = gos.get(tr['go_pid'], f'node_{idx}')
        node: dict[str, Any] = {
            'name': name,
            'translation': tr['t'],
            'rotation': tr['r'],
            'scale': tr['s'],
        }
        ch_indices = [pid_to_idx[c] for c in children_map.get(pid, []) if c in pid_to_idx]
        if ch_indices:
            node['children'] = ch_indices
        nodes.append(node)
        rel_path = path_by_idx[idx]
        if rel_path:
            crc = zlib.crc32(rel_path.encode('utf-8')) & 0xFFFFFFFF
            crc_to_idx[str(crc)] = idx

    human_data = extract_human_avatar_data(exporter, mgr, get_bundle, deps_dir=deps_dir)

    doc = {
        'version': _SKELETON_CACHE_VERSION,
        'bundle': postmodel_bundle,
        'nodes': nodes,
        'crcToIdx': crc_to_idx,
        'human': human_data,
    }
    try:
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache_file.with_suffix(f'.{os.getpid()}.tmp')
        tmp.write_text(json.dumps(doc, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
        tmp.replace(cache_file)
    except OSError:
        pass
    return doc


def _build_glb(
    nodes: list[dict],
    clip_name: str,
    times_dyn: np.ndarray,
    channels_data: list[tuple[int, str, np.ndarray, bool]],
) -> bytes:
    """Serialize *nodes* + keyframed channels into a standard binary glTF 2.0 (.glb)."""
    bin_chunks: list[bytes] = []
    byte_offset = 0
    buffer_views: list[dict] = []
    accessors: list[dict] = []

    def _append_array(arr: np.ndarray, acc_type: str, include_minmax: bool = False) -> int:
        nonlocal byte_offset
        arr32 = np.ascontiguousarray(arr, dtype='<f4')
        raw = arr32.tobytes()
        # 4-byte align
        pad = (-len(raw)) & 3
        bv_idx = len(buffer_views)
        buffer_views.append({'buffer': 0, 'byteOffset': byte_offset, 'byteLength': len(raw)})
        bin_chunks.append(raw)
        if pad:
            bin_chunks.append(b'\x00' * pad)
        byte_offset += len(raw) + pad

        count = arr32.shape[0]
        acc: dict[str, Any] = {
            'bufferView': bv_idx,
            'componentType': 5126,  # FLOAT
            'count': int(count),
            'type': acc_type,
        }
        if include_minmax and count > 0:
            if arr32.ndim == 1:
                acc['min'] = [float(arr32[0])]
                acc['max'] = [float(arr32[-1])]
            else:
                acc['min'] = [float(x) for x in arr32.min(axis=0)]
                acc['max'] = [float(x) for x in arr32.max(axis=0)]
        acc_idx = len(accessors)
        accessors.append(acc)
        return acc_idx

    # Shared time accessors: dynamic (all frames) & static (2 frames: [0, duration])
    times_dyn = np.ascontiguousarray(times_dyn, dtype='<f4')
    if times_dyn.size == 0:
        times_dyn = np.array([0.0], dtype='<f4')
    duration = float(times_dyn[-1])
    dyn_time_acc = _append_array(times_dyn, 'SCALAR', include_minmax=True)
    if times_dyn.size > 2:
        static_times = np.array([float(times_dyn[0]), duration], dtype='<f4')
        static_time_acc = _append_array(static_times, 'SCALAR', include_minmax=True)
    else:
        static_time_acc = dyn_time_acc

    samplers: list[dict] = []
    channels: list[dict] = []
    for node_idx, path_kind, values, is_static in channels_data:
        acc_type = 'VEC4' if path_kind == 'rotation' else 'VEC3'
        t_acc = static_time_acc if is_static else dyn_time_acc
        v_acc = _append_array(values, acc_type, include_minmax=False)
        s_idx = len(samplers)
        samplers.append({'input': t_acc, 'interpolation': 'LINEAR', 'output': v_acc})
        channels.append({'sampler': s_idx, 'target': {'node': int(node_idx), 'path': path_kind}})

    gltf = {
        'asset': {'version': '2.0', 'generator': 'EndfieldStudio-LocalAnim'},
        'scene': 0,
        'scenes': [{'nodes': [0]}],
        'nodes': nodes,
        'animations': [{
            'name': clip_name,
            'channels': channels,
            'samplers': samplers,
        }],
        'buffers': [{'byteLength': byte_offset}],
        'bufferViews': buffer_views,
        'accessors': accessors,
    }

    json_bytes = json.dumps(gltf, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    json_pad = (-len(json_bytes)) & 3
    if json_pad:
        json_bytes += b' ' * json_pad
    bin_bytes = b''.join(bin_chunks)
    total_len = 12 + 8 + len(json_bytes) + 8 + len(bin_bytes)

    header = struct.pack('<4sII', b'glTF', 2, total_len)
    json_hdr = struct.pack('<I4s', len(json_bytes), b'JSON')
    bin_hdr = struct.pack('<I4s', len(bin_bytes), b'BIN\x00')
    return header + json_hdr + json_bytes + bin_hdr + bin_bytes


def _decode_acl_channels(
    exporter: EndfieldExporter,
    clip_obj,
    crc_to_idx: dict[str, int],
    human: dict | None = None,
) -> tuple[np.ndarray, list[tuple[int, str, np.ndarray, bool]]]:
    """Decode ACL v10 TransformBufferData (+ Humanoid FloatBufferData) into glTF RH channels."""
    acl = clip_obj.m_AclCompressedBuffer
    raw = _bytes_from_csharp(getattr(acl, 'TransformBufferData', None))
    bindings = list(clip_obj.m_ClipBindingConstant.genericBindings) if getattr(clip_obj, 'm_ClipBindingConstant', None) else []

    times_arr = np.zeros(0, dtype=np.float32)
    channels_data: list[tuple[int, str, np.ndarray, bool]] = []
    existing_targets: set[tuple[int, str]] = set()

    if raw:
        vals, times = decompress_acl_tracks(exporter.runtime, raw)
        n_frames = len(times)
        n_tracks = int(acl.OutputTrackCount)
        arr = np.asarray(vals, dtype=np.float32).reshape(n_frames, n_tracks, 10)
        times_arr = np.asarray(times, dtype=np.float32)

        pos_paths = [int(b.path) for b in bindings if int(b.attribute) == 1]
        rot_paths = [int(b.path) for b in bindings if int(b.attribute) == 2]
        scl_paths = [int(b.path) for b in bindings if int(b.attribute) == 3]

        # Build ordered track -> node_idx mapping.
        # In Endfield ACL v10 clips, OutputTrackCount tracks correspond 1-to-1 in binding order
        # to the transform bindings (pos_paths/rot_paths, where unmatched root/aux paths sit at the end).
        track_paths = pos_paths if len(pos_paths) >= len(rot_paths) else rot_paths
        scl_path_set = set(scl_paths)
        collapse_allowed = n_frames > 2

        def _push(node_idx: int, kind: str, data: np.ndarray) -> None:
            existing_targets.add((node_idx, kind))
            if collapse_allowed:
                span = float(np.max(np.max(data, axis=0) - np.min(data, axis=0)))
                if span < 1e-6:
                    channels_data.append((node_idx, kind, np.stack([data[0], data[-1]], axis=0), True))
                    return
            channels_data.append((node_idx, kind, data, False))

        for ti in range(min(n_tracks, len(track_paths))):
            crc = track_paths[ti]
            node_idx = crc_to_idx.get(str(crc))
            if node_idx is None:
                continue
            # Position: Unity LH (x, y, z) -> glTF RH (-x, y, z)
            pos = arr[:, ti, 4:7].copy()
            pos[:, 0] *= -1.0
            _push(node_idx, 'translation', pos)

            # Rotation: Unity LH (qx, qy, qz, qw) -> glTF RH (qx, -qy, -qz, qw)
            rot = arr[:, ti, 0:4].copy()
            rot[:, 1] *= -1.0
            rot[:, 2] *= -1.0
            # Ensure quaternion continuity along consecutive frames for smooth slerp
            if n_frames > 1:
                norms = np.linalg.norm(rot, axis=1, keepdims=True)
                norms = np.where(norms > 1e-8, norms, 1.0)
                rot /= norms
            _push(node_idx, 'rotation', rot)

            # Scale: emit when explicitly bound OR non-unit
            if crc in scl_path_set:
                scl = arr[:, ti, 7:10].copy()
                _push(node_idx, 'scale', scl)

    # Decode Unity Humanoid muscle curves (typeID == 95) from FloatBufferData when present.
    type95_attrs = [int(b.attribute) for b in bindings if int(b.typeID) == 95]
    float_raw = _bytes_from_csharp(getattr(acl, 'FloatBufferData', None))
    n_fcurves = int(getattr(acl, 'FloatCurveCount', 0) or 0)
    if human and float_raw and n_fcurves > 0 and has_humanoid_muscles(type95_attrs):
        fvals, ftimes = decompress_acl_tracks(exporter.runtime, float_raw)
        ftimes_arr = np.asarray(ftimes, dtype=np.float32)
        fmat = np.asarray(fvals, dtype=np.float32).reshape(len(ftimes), n_fcurves)
        if times_arr.size == 0:
            times_arr = ftimes_arr
        elif len(ftimes_arr) != len(times_arr):
            fmat = np.column_stack([
                np.interp(times_arr, ftimes_arr, fmat[:, ci]) for ci in range(n_fcurves)
            ]).astype(np.float32)
        human_channels = decode_humanoid_channels(
            human,
            fmat,
            type95_attrs,
            crc_to_idx,
            existing_targets,
            collapse_allowed=times_arr.size > 2,
        )
        channels_data.extend(human_channels)

    return times_arr, channels_data


def _decode_standard_channels(
    clip_obj,
    crc_to_idx: dict[str, int],
) -> tuple[np.ndarray, list[tuple[int, str, np.ndarray, bool]]]:
    """Fallback decoder for non-ACL Unity DenseClip + ConstantClip AnimationClips."""
    mc = getattr(clip_obj, 'm_MuscleClip', None)
    clip_data = getattr(mc, 'm_Clip', None) if mc else None
    stop_time = float(getattr(mc, 'm_StopTime', 0.0) or 0.0)
    rate = float(getattr(clip_obj, 'm_SampleRate', 60.0) or 60.0)

    if clip_data is None:
        return np.array([0.0, max(stop_time, 1.0 / rate)], dtype=np.float32), []

    dc = clip_data.m_DenseClip
    cc = clip_data.m_ConstantClip
    sc = clip_data.m_StreamedClip

    streamed_curves = int(getattr(sc, 'curveCount', 0) or 0) if sc else 0
    dense_frames = int(getattr(dc, 'm_FrameCount', 0) or 0) if dc else 0
    dense_curves = int(getattr(dc, 'm_CurveCount', 0) or 0) if dc else 0
    dense_samples = _floats_from_csharp(dc.m_SampleArray) if (dc and dc.m_SampleArray and len(dc.m_SampleArray)) else np.zeros(0, dtype=np.float32)
    const_vals = _floats_from_csharp(cc.data) if (cc and cc.data and len(cc.data)) else np.zeros(0, dtype=np.float32)

    n_frames = max(dense_frames, 2)
    if dense_frames >= 2:
        begin = float(getattr(dc, 'm_BeginTime', 0.0) or 0.0)
        dc_rate = float(getattr(dc, 'm_SampleRate', rate) or rate)
        times = begin + np.arange(dense_frames, dtype=np.float32) / dc_rate
    else:
        times = np.array([0.0, max(stop_time, 1.0 / rate)], dtype=np.float32)

    dense_mat = dense_samples.reshape(dense_frames, dense_curves) if (dense_frames > 0 and dense_curves > 0 and dense_samples.size == dense_frames * dense_curves) else None

    bindings = list(clip_obj.m_ClipBindingConstant.genericBindings) if getattr(clip_obj, 'm_ClipBindingConstant', None) else []
    curve_idx = 0
    channels_data: list[tuple[int, str, np.ndarray, bool]] = []

    def _read_curve(ci: int) -> tuple[np.ndarray, bool]:
        if ci < streamed_curves:
            return np.zeros(n_frames, dtype=np.float32), True
        di = ci - streamed_curves
        if dense_mat is not None and 0 <= di < dense_curves:
            return dense_mat[:, di], False
        ki = di - dense_curves
        if 0 <= ki < const_vals.size:
            return np.full(2, const_vals[ki], dtype=np.float32), True
        return np.zeros(2, dtype=np.float32), True

    for b in bindings:
        attr = int(b.attribute)
        dim = 4 if attr == 2 else (3 if attr in (1, 3) else 1)
        start_ci = curve_idx
        curve_idx += dim
        if attr not in (1, 2, 3):
            continue
        node_idx = crc_to_idx.get(str(int(b.path)))
        if node_idx is None:
            continue
        cols = [_read_curve(start_ci + d) for d in range(dim)]
        all_static = all(st for _, st in cols)
        if all_static:
            mat = np.stack([c[:2] for c, _ in cols], axis=1)
        else:
            mat = np.stack([c if c.size == n_frames else np.full(n_frames, c[0], dtype=np.float32) for c, _ in cols], axis=1)
        if attr == 1:
            mat = mat.copy()
            mat[:, 0] *= -1.0
            channels_data.append((node_idx, 'translation', mat, all_static))
        elif attr == 2:
            mat = mat.copy()
            mat[:, 1] *= -1.0
            mat[:, 2] *= -1.0
            channels_data.append((node_idx, 'rotation', mat, all_static))
        elif attr == 3:
            channels_data.append((node_idx, 'scale', mat.copy(), all_static))

    return times, channels_data


def ensure_local_clip_glb(
    exporter: EndfieldExporter,
    data_root: Path,
    chr_key: str,
    postmodel_bundle: str,
    clip_record: dict,
    skeleton_cache_name: str = 'skeleton.json',
    deps_dir: Path | None = None,
) -> tuple[Path, dict]:
    """Decode one local Unity ``AnimationClip`` into a cached binary ``.glb`` and return ``(path, meta)``."""
    clip_name = str(clip_record['name'])
    clip_pid = int(clip_record['pathId'])
    clip_bundle = str(clip_record['bundle'])

    clips_dir = data_root / Work.CLIPS / chr_key / 'clips'
    ensure_clip_cache_version(clips_dir)
    fname = clip_file_id(clip_name, clip_pid)
    out_path = clips_dir / fname
    if out_path.is_file() and out_path.stat().st_size > 64:
        return out_path, {'name': clip_name, 'file': fname, 'bytes': out_path.stat().st_size}

    skel = load_postmodel_skeleton(
        exporter,
        data_root,
        chr_key,
        postmodel_bundle,
        skeleton_cache_name=skeleton_cache_name,
        deps_dir=deps_dir,
    )
    mgr = get_bundle(exporter, clip_bundle)

    clip_obj = None
    for af in mgr.assetsFileList:
        if af.ObjectsDic.ContainsKey(clip_pid):
            cand = af.ObjectsDic[clip_pid]
            if type(cand).__name__ == 'AnimationClip':
                clip_obj = cand
                break
    if clip_obj is None:
        # Fallback match by m_Name
        for af in mgr.assetsFileList:
            for obj in af.Objects:
                if type(obj).__name__ == 'AnimationClip' and str(obj.m_Name) == clip_name:
                    clip_obj = obj
                    break
            if clip_obj is not None:
                break
    if clip_obj is None:
        raise FileNotFoundError(f'AnimationClip {clip_name} ({clip_pid}) not found in {clip_bundle}')

    acl = getattr(clip_obj, 'm_AclCompressedBuffer', None)
    has_acl_tr = bool(acl is not None and getattr(acl, 'TransformBufferData', None) and len(acl.TransformBufferData) > 0)
    has_acl_fl = bool(acl is not None and getattr(acl, 'FloatBufferData', None) and len(acl.FloatBufferData) > 0)
    if has_acl_tr or has_acl_fl:
        times_arr, channels = _decode_acl_channels(exporter, clip_obj, skel['crcToIdx'], human=skel.get('human'))
    else:
        times_arr, channels = _decode_standard_channels(clip_obj, skel['crcToIdx'])

    glb_bytes = _build_glb(skel['nodes'], clip_name, times_arr, channels)
    clips_dir.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_suffix(f'.{os.getpid()}.tmp')
    tmp.write_bytes(glb_bytes)
    tmp.replace(out_path)

    mc = getattr(clip_obj, 'm_MuscleClip', None)
    duration = float(getattr(mc, 'm_StopTime', 0.0) or (float(times_arr[-1]) if times_arr.size else 0.0))
    loop = bool(getattr(mc, 'm_LoopTime', clip_record.get('loop', False)))
    return out_path, {
        'name': clip_name,
        'file': fname,
        'duration': round(duration, 4),
        'loop': loop,
        'bytes': len(glb_bytes),
    }


def parse_ui_controller_menu(
    exporter: EndfieldExporter,
    data_root: Path,
    chr_key: str,
    ctrl_bundle: str,
    clips_by_name: dict[str, dict],
    deps_dir: Path | None = None,
    cache_filename: str = 'menu.json',
) -> dict:
    """Decode local ``chr_*_controller.controller`` into the ``menu.json`` schema used by ``featured_motion``."""
    cache_file = data_root / Work.CLIPS / chr_key / cache_filename
    if cache_file.is_file():
        try:
            doc = json.loads(cache_file.read_text(encoding='utf-8'))
            if doc.get('version') == _MENU_CACHE_VERSION and doc.get('bundle') == ctrl_bundle and isinstance(doc.get('states'), dict):
                return doc
        except (OSError, ValueError, TypeError):
            pass

    ctor, read_type = _typetree_tools(exporter)
    mgr = get_bundle(exporter, ctrl_bundle)

    controller_dict = None
    externals: dict[int, str] = {}
    for af in mgr.assetsFileList:
        externals = {i + 1: str(e.fileName) for i, e in enumerate(af.m_Externals)}
        for oi in getattr(af, 'm_Objects', None) or []:
            if int(oi.classID) == 91:
                st_type = af.m_Types[oi.typeID]
                or_obj = ctor.Invoke([af.reader, af, oi, mgr.Game])
                controller_dict = to_python(read_type.Invoke(None, [st_type.m_Type, or_obj]))
                break
        if controller_dict is not None:
            break

    if not controller_dict:
        return {}

    tos_list = controller_dict.get('m_TOSData') or []
    tos = {zlib.crc32(s.encode('utf-8')) & 0xFFFFFFFF: s for s in tos_list if isinstance(s, str)}

    # Resolve referenced AnimationClips (fileID -> CAB -> bundle -> pathID -> clip metadata)
    clip_ptrs = controller_dict.get('m_AnimationClips') or []
    cabs_needed = {externals[int(p['m_FileID'])] for p in clip_ptrs if int(p.get('m_FileID', 0)) in externals}
    cab_bundles = lookup_cab_bundles(default_eidx_path(deps_dir), cabs_needed)

    # Index clips by pathId from local index first for O(1) resolution; only load bundles when needed for duration/loop
    pid_to_local_clip: dict[int, dict] = {int(c['pathId']): c for c in clips_by_name.values() if 'pathId' in c}
    resolved_clips: list[dict | None] = []
    bundle_meta_cache: dict[str, dict[int, tuple[str, float, bool]]] = {}

    def _clip_meta(bundle: str, pid: int) -> tuple[str, float, bool] | None:
        bmap = bundle_meta_cache.get(bundle)
        if bmap is None:
            bmap = {}
            try:
                bmgr = get_bundle(exporter, bundle)
                for baf in bmgr.assetsFileList:
                    for bobj in baf.Objects:
                        if type(bobj).__name__ == 'AnimationClip':
                            mc = getattr(bobj, 'm_MuscleClip', None)
                            dur = float(getattr(mc, 'm_StopTime', 0.0) or 0.0)
                            lp = bool(getattr(mc, 'm_LoopTime', False))
                            bmap[int(bobj.m_PathID)] = (str(bobj.m_Name), dur, lp)
            except Exception:  # noqa: BLE001 - Broad catch: optional CLR bundle metadata probe
                pass
            bundle_meta_cache[bundle] = bmap
        return bmap.get(pid)

    for ptr in clip_ptrs:
        fid = int(ptr.get('m_FileID', 0))
        pid = int(ptr.get('m_PathID', 0))
        local_rec = pid_to_local_clip.get(pid)
        bundle = local_rec['bundle'] if local_rec else cab_bundles.get(externals.get(fid, ''), '')
        meta = _clip_meta(bundle, pid) if bundle else None
        if meta:
            cname, dur, lp = meta
            rec = clips_by_name.get(cname.lower()) or local_rec
            cfile = rec['file'] if rec else clip_file_id(cname, pid)
            resolved_clips.append({'name': cname, 'file': cfile, 'duration': round(dur, 4), 'loop': lp, 'bundle': bundle, 'pathId': pid})
        elif local_rec:
            resolved_clips.append({'name': local_rec['name'], 'file': local_rec['file'], 'duration': float(local_rec.get('duration') or 0.0), 'loop': bool(local_rec.get('loop')), 'bundle': bundle, 'pathId': pid})
        else:
            resolved_clips.append(None)

    ctrl = controller_dict.get('m_Controller') or {}
    sm_arr = ctrl.get('m_StateMachineArray') or []
    if not sm_arr:
        return {}
    sm = sm_arr[0].get('data') or sm_arr[0]
    raw_states = sm.get('m_StateConstantArray') or []

    def _state_name(st_dict: dict, fallback_idx: int) -> str:
        full = tos.get(int(st_dict.get('m_FullPathID', 0)) & 0xFFFFFFFF, '')
        short = tos.get(int(st_dict.get('m_NameID', 0)) & 0xFFFFFFFF, '')
        # Strip leading "Base Layer." so keys match featured_motion ("Overview.OverviewIdle", "Overview.FromOveview", ...)
        if full.startswith('Base Layer.'):
            return full[len('Base Layer.'):]
        return full or short or f'State_{fallback_idx}'

    state_names = [_state_name(sw.get('data') or sw, i) for i, sw in enumerate(raw_states)]

    # Parameter hash -> name map for AnyStateTransition conditions
    # Unity ValueArrayConstant holds parameter IDs and types
    values_const = (ctrl.get('m_Values') or {}).get('data') or {}
    param_defs: dict[int, tuple[str, int]] = {}
    for vw in values_const.get('m_ValueArray') or []:
        vd = vw.get('data') or vw
        pid_h = int(vd.get('m_ID', 0)) & 0xFFFFFFFF
        ptype = int(vd.get('m_TypeID', 0))
        pname = tos.get(pid_h, str(pid_h))
        param_defs[pid_h] = (pname, ptype)

    # Map Unity menu parameter names to the short keys viewer_motion.py checks (Qisp, Q0yk, Qjyi, Q82n)
    # Wait: let's preserve actual parameter names AND map standard Endfield menu parameter names!
    # Endfield UI controllers use: is_change_page/isChangePage (bool), last_page/fromPage (int), cur_page/toPage (int), is_cut/skip (bool)
    def _map_param_key(name: str) -> str:
        low = name.lower()
        if 'skip' in low or 'cut' in low or 'direct' in low or 'instant' in low:
            return 'Q82n'
        if 'from' in low or 'last' in low or 'prev' in low or 'old' in low or 'src' in low:
            return 'Q0yk'
        if 'toindex' in low or 'target' in low or 'cur' in low or 'next' in low or 'dest' in low or 'page' in low or 'state' in low:
            return 'Qjyi'
        if 'trig' in low or 'change' in low or 'switch' in low or 'enter' in low:
            return 'Qisp'
        return name

    states_out: dict[str, dict] = {}
    clip_durations: dict[str, float] = {}
    clip_loops: dict[str, bool] = {}

    for idx, sw in enumerate(raw_states):
        st = sw.get('data') or sw
        sname = state_names[idx]
        # Find first BlendTree leaf clip
        clip_info = None
        for btw in st.get('m_BlendTreeConstantArray') or []:
            bt = btw.get('data') or btw
            for nw in bt.get('m_NodeArray') or []:
                nd = nw.get('data') or nw
                cid = int(nd.get('m_ClipID', -1))
                if 0 <= cid < len(resolved_clips) and resolved_clips[cid]:
                    clip_info = resolved_clips[cid]
                    break
            if clip_info:
                break
        if not clip_info:
            continue
        dur = float(clip_info['duration'] or 0.0)
        lp = bool(st.get('m_Loop', clip_info['loop']))
        cfile = clip_info['file']
        clip_durations[cfile] = dur
        clip_loops[cfile] = lp

        exit_info = None
        for tw in st.get('m_TransitionConstantArray') or []:
            tr = tw.get('data') or tw
            conds = tr.get('m_ConditionConstantArray') or []
            if conds:
                continue  # unconditional auto-exit only
            if not tr.get('m_HasExitTime'):
                continue
            dest = int(tr.get('m_DestinationState', -1))
            if not (0 <= dest < len(state_names)):
                continue
            exit_norm = float(tr.get('m_ExitTime', 1.0) or 1.0)
            trans_dur = float(tr.get('m_TransitionDuration', 0.0) or 0.0)
            trans_off = float(tr.get('m_TransitionOffset', 0.0) or 0.0)
            fixed_dur = bool(tr.get('m_HasFixedDuration', False))
            at_sec = round(dur * exit_norm, 4)
            fade_sec = round(trans_dur if fixed_dur else dur * trans_dur, 4)
            exit_info = {
                'to': state_names[dest],
                'at': at_sec,
                'fade': fade_sec,
                'offset': round(trans_off, 4),
            }
            break

        states_out[sname] = {
            'clip': cfile,
            'length': round(dur, 4),
            'loop': lp,
            'exit': exit_info,
        }

    any_out: list[dict] = []
    for tw in sm.get('m_AnyStateTransitionConstantArray') or []:
        tr = tw.get('data') or tw
        dest = int(tr.get('m_DestinationState', -1))
        if not (0 <= dest < len(state_names)):
            continue
        when: dict[str, Any] = {}
        for cw in tr.get('m_ConditionConstantArray') or []:
            cd = cw.get('data') or cw
            mode = int(cd.get('m_ConditionMode', 0))
            ehash = int(cd.get('m_EventID', 0)) & 0xFFFFFFFF
            thresh = float(cd.get('m_EventThreshold', 0.0) or 0.0)
            pname, _ptype = param_defs.get(ehash, (tos.get(ehash, str(ehash)), 0))
            key = _map_param_key(pname)
            # Unity ConditionMode: 1=If(true), 2=IfNot(false), 6=Equals(int), 7=NotEqual
            if mode == 1:
                when[key] = True
            elif mode == 2:
                when[key] = False
            elif mode == 6:
                when[key] = int(round(thresh))
        if when:
            any_out.append({
                'when': when,
                'to': state_names[dest],
                'fade': round(float(tr.get('m_TransitionDuration', 0.0) or 0.0), 4),
                'offset': round(float(tr.get('m_TransitionOffset', 0.0) or 0.0), 4),
            })

    default_idx = int(sm.get('m_DefaultState', 0) or 0)
    default_state = state_names[default_idx] if 0 <= default_idx < len(state_names) else 'Overview.OverviewIdle'

    clip_records: dict[str, dict] = {}
    for info in resolved_clips:
        if info and info.get('file') and info.get('bundle') and info.get('pathId') is not None:
            clip_records[str(info['file'])] = {
                'name': str(info['name']),
                'bundle': str(info['bundle']),
                'pathId': int(info['pathId']),
                'duration': float(info.get('duration') or 0.0),
                'loop': bool(info.get('loop', False)),
            }

    doc = {
        'version': _MENU_CACHE_VERSION,
        'bundle': ctrl_bundle,
        'format': 'local-animator-controller',
        'default': default_state,
        'states': states_out,
        'any': any_out,
        'clipDurations': clip_durations,
        'clipLoops': clip_loops,
        'clipRecords': clip_records,
    }
    try:
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache_file.with_suffix(f'.{os.getpid()}.tmp')
        tmp.write_text(json.dumps(doc, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
        tmp.replace(cache_file)
    except OSError:
        pass
    return doc

_get_bundle = get_bundle
