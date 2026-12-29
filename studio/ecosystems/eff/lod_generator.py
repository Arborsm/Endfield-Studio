"""Unified EFF Format 3 automatic LOD generator powered by meshoptimizer v1.3.

Works on any Format 3 EFF mod directory on disk — both as a post-export pass
in the EFMI -> EFF conversion pipeline and as a standalone one-click optimizer
for existing EFF mods in the Mod Library — without a conversion ``.blend``.
On Windows the whole pass runs in-process. On other hosts the DLL-bound steps
of stage 3 run inside the Windows Blender through Wine
(``studio/pipeline/blender/lod_native_pack.py``).

Architecture:
1. Reads LOD0 ``EFFMESH v6`` author snapshots from ``meshes/*.effres``.
2. Simplifies geometry per part/category using native ``eff_meshopt``
   (``meshopt_simplifyWithAttributes`` + ``LockBorder``) while preserving
   authored custom normals, tangents, UVs, and 4-bone skin weights.
3. Encodes native Unity CAB + ``EFFMESH v6`` Format-3 ``.effres`` meshes via
   EFF's shared ``nativepack`` + ``eff_author_assets.dll``
   (``EFF_AuthorAssets_ExportTypedW``) against the character's official
   ``lod1``/``lod2``/``lod3`` templates.
4. Splits ``[Replace*]`` rules into per-LOD rules only where geometry actually
   shrinks (leaving protected face / tiny parts shared on LOD0 with zero bloat),
   and validates the final ``mod.ini`` with ``EFF_AuthorAssets_ValidateManifestW``.
"""
from __future__ import annotations

import base64
import concurrent.futures
import configparser
import ctypes
import hashlib
import importlib.util
import inspect
import json
import os
import re
import struct
import subprocess
import sys
import tempfile
import time
import types
from pathlib import Path
from typing import Any, Callable

import numpy as np

from studio import platform_compat as pc
from studio.core.effmesh_io import (
    EFFMESH_SKIN_DTYPE,
    MAGIC_EFFMESH,
    decode_effmesh_fast,
    encode_effmesh_fast,
    is_effmesh_v7,
    unwrap_effmesh_bytes,
    wrap_effmesh_v7,
)
from studio.core.effres import EffresError, read_mesh_resource_meta
from studio.core.export_manifest import read_export_manifest
from studio.core.official_sources import (
    find_official_character_source,
    iter_official_source_dirs,
)
from studio.deps import native_tools
from studio.paths import data_root as default_data_root, resolve_deps_dir
from studio.pipeline.blender.export.writer_fastpaths import native_mesh_builder
from studio.pipeline.efmi.vanilla_base import (
    _kv,
    _read_ini,
    _Section,
    _set_kv,
    _write_ini,
)
from studio.pipeline.shared.meshopt import (
    LOD_PRESETS,
    EffmeshLodContext,
    classify_part_category,
    effective_part_ratio,
    is_meshopt_available,
    meshopt_version,
    prepare_effmesh_lod_context,
    simplify_effmesh_dict,
)
from studio.viewer.warfarin_clips import resolve_character_key

AUTO_LOD_META_FILE = '.auto-lod.json'
AUTO_LOD_BACKUP_INI = '.auto-lod-backup.ini'
_LOD_TOKEN_RE = re.compile(r'(?<![a-z0-9])lod([0-9]+)(?![a-z0-9])', re.I)
_SAFE_ID_RE = re.compile(r'[^A-Za-z0-9_.-]+')
_ACTOR_PATH_RE = re.compile(r'assets/beyond/arts/entity/(?:actor|weapon)/[^/]+/([^/]+)/', re.I)

_RUNTIME_CACHE: dict[str, Any] = {}
_ASSETS_DLL_CACHE: dict[str, ctypes.CDLL] = {}


def _package_ini_path(root: Path) -> Path:
    for name in ('mod.ini', 'mod.ini.off'):
        candidate = root / name
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(f'No mod.ini or mod.ini.off found in {root}')


def _safe_identifier(text: str) -> str:
    cleaned = _SAFE_ID_RE.sub('_', str(text or '').strip())
    if not cleaned:
        cleaned = 'part'
    if not cleaned[0].isalpha() and cleaned[0] != '_':
        cleaned = 'P_' + cleaned
    return cleaned


def _lod_level_of_text(text: str) -> int | None:
    matches = {int(m.group(1)) for m in _LOD_TOKEN_RE.finditer(str(text or ''))}
    return next(iter(matches)) if len(matches) == 1 else None


def _lod_family_key(asset: str) -> str:
    return _LOD_TOKEN_RE.sub('{lod}', str(asset or '').strip().lower())


def _find_eff_addon_dir(data_root: Path | None = None) -> Path:
    repo_root = Path(__file__).resolve().parents[3]
    deps_dir = resolve_deps_dir(data_root)
    for candidate in pc.eff_addon_dir_candidates(deps_dir, repo_root):
        if (candidate / 'eiem_format.py').is_file() and (
            candidate / 'nativepack' / 'author_source.py'
        ).is_file():
            return candidate.resolve()
    raise FileNotFoundError(
        'EFF_Blender addon (with nativepack/) not found. Please install/update EFF_Blender in Dependencies.'
    )


def _find_native_tools_dir(data_root: Path | None = None) -> Path:
    try:
        from studio.deps.resolver import DependencyResolver

        resolver = DependencyResolver(
            data_root or default_data_root(),
            interactive=False,
            assume_yes=False,
            allow_download=False,
        )
        resolved = resolver.find_eff_native_tools()
        if resolved is not None and native_tools.is_nativepack_dir(resolved):
            return Path(resolved).resolve()
    except (ImportError, OSError, TypeError, ValueError):
        pass

    deps_dir = resolve_deps_dir(data_root)
    search_roots = [deps_dir / 'eff-resources']
    local_app = os.environ.get('LOCALAPPDATA', '').strip()
    if local_app:
        search_roots.append(Path(local_app) / 'EFF')
    xdg_data = os.environ.get('XDG_DATA_HOME', '').strip()
    if xdg_data:
        search_roots.append(Path(xdg_data) / 'EFF')
    for root in search_roots:
        found = native_tools.installed_tools(root)
        if found is not None and native_tools.is_nativepack_dir(found):
            return found.resolve()
    for _label, found in native_tools.legacy_toolchains():
        if native_tools.is_nativepack_dir(found):
            return found.resolve()
    raise FileNotFoundError(
        'EFF shared native tools (eff_author_assets.dll & eff_author_core.dll) not found. '
        'Please install EFF Native Tools in Dependencies.'
    )


def _load_eff_authoring_runtime(data_root: Path | None = None) -> dict[str, Any]:
    """Load EFF_Blender's pure-Python eiem_format + nativepack + native DLL paths."""
    addon_dir = _find_eff_addon_dir(data_root)
    tools_dir = _find_native_tools_dir(data_root)
    cache_key = f'{addon_dir}|{tools_dir}'
    cached = _RUNTIME_CACHE.get(cache_key)
    if cached is not None:
        return cached

    def _load_mod(name: str, path: Path) -> Any:
        if name in sys.modules:
            return sys.modules[name]
        spec = importlib.util.spec_from_file_location(name, path)
        if spec is None or spec.loader is None:
            raise ImportError(f'Cannot load {path}')
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
        return mod

    eiem_format = _load_mod('_eff_lod_eiem_format', addon_dir / 'eiem_format.py')
    core_dll = tools_dir / 'nativepack' / 'eff_author_core.dll'
    assets_dll = tools_dir / 'nativepack' / 'eff_author_assets.dll'

    # The author DLLs (and the nativepack snapshot hashing through bcrypt) are
    # Windows-only. A PE DLL on a non-Windows host cannot be loaded in-process;
    # the DLL-bound steps then run inside the Windows Blender through Wine
    # (``studio/pipeline/blender/lod_native_pack.py``), like the export pipeline.
    uses_wine = not pc.NATIVE_WINDOWS and pc.is_pe(assets_dll)

    np_modules: dict[str, Any] = {}
    if not uses_wine:
        np_root = addon_dir / 'nativepack'
        pkg_name = '_eff_lod_nativepack'
        if pkg_name not in sys.modules:
            pkg = types.ModuleType(pkg_name)
            pkg.__path__ = [str(np_root)]
            sys.modules[pkg_name] = pkg
        for mod_name in ('type_tree', 'hashing', 'serialized_file', 'author_source', 'mesh', 'delta_apply'):
            np_modules[mod_name] = importlib.import_module(f'{pkg_name}.{mod_name}')

    runtime = {
        'addon_dir': addon_dir,
        'tools_dir': tools_dir,
        'core_dll': core_dll,
        'assets_dll': assets_dll,
        'eiem_format': eiem_format,
        'nativepack': np_modules,
        'uses_wine': uses_wine,
    }
    _RUNTIME_CACHE[cache_key] = runtime
    return runtime


def _source_manifest_mesh_match_counts(official_source: Path) -> dict[tuple[str, str], int]:
    """Return Mesh ``(logicalPath, name)`` target -> match count from an official source manifest.

    DLL-free equivalent of ``AuthorSource.find_all('Mesh', path, asset)`` for
    the planning stage, which only needs to know whether a target is unique.
    """
    manifest = json.loads(
        (Path(official_source) / 'source' / 'manifest.json').read_text(encoding='utf-8-sig')
    )
    counts: dict[tuple[str, str], int] = {}
    for row in manifest.get('resources') or []:
        if row.get('type') == 'Mesh':
            key = (str(row.get('logicalPath')), str(row.get('name')))
            counts[key] = counts.get(key, 0) + 1
    return counts


def _resolve_blender_for_wine(data_root: Path | None = None) -> Path:
    """Locate the Windows Blender used to run the DLL-bound Auto-LOD steps under Wine."""
    from studio.deps.resolver import DependencyResolver

    resolver = DependencyResolver(
        data_root or default_data_root(),
        interactive=False,
        assume_yes=False,
        allow_download=False,
    )
    return Path(resolver.resolve_blender(None))


def _run_native_pack_job(
    job: dict[str, Any],
    work_dir: Path,
    data_root: Path | None = None,
) -> dict[str, Any]:
    """Run ``lod_native_pack.py`` in the Windows Blender through Wine and return its result JSON.

    The host never loads the PE author DLLs; Blender does, in the same Wine
    process model the conversion pipeline already uses.
    """
    bridge = pc.BlenderBridge(_resolve_blender_for_wine(data_root))
    if not bridge.export_capable:
        raise RuntimeError(pc.export_backend_error(bridge.blender))
    work_dir.mkdir(parents=True, exist_ok=True)
    job_path = bridge.write_job_file(work_dir / 'lod-native-pack-job.json', job)
    result_path = work_dir / 'lod-native-pack-result.json'
    result_path.unlink(missing_ok=True)
    script = Path(__file__).resolve().parents[2] / 'pipeline' / 'blender' / 'lod_native_pack.py'
    argv, env = bridge.command(script, [job_path, result_path], factory=True, cwd=work_dir)
    proc = subprocess.run(
        argv,
        cwd=str(work_dir),
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding='utf-8',
        errors='replace',
    )
    if not result_path.is_file():
        raise RuntimeError(
            f'Auto-LOD native pack did not report a result under Wine (exit {proc.returncode}):\n'
            f'{(proc.stdout or "")[-3000:]}'
        )
    result = json.loads(result_path.read_text(encoding='utf-8'))
    if not result.get('ok'):
        raise RuntimeError(f'Auto-LOD native pack failed: {result.get("error")}')
    return result


def _load_assets_dll(path: Path) -> ctypes.CDLL:
    key = str(path.resolve())
    lib = _ASSETS_DLL_CACHE.get(key)
    if lib is not None:
        return lib
    lib = ctypes.CDLL(key)
    lib.EFF_AuthorAssetsAbi.argtypes = []
    lib.EFF_AuthorAssetsAbi.restype = ctypes.c_uint
    lib.EFF_AuthorAssets_ExportTypedW.argtypes = [
        ctypes.POINTER(ctypes.c_ubyte),
        ctypes.c_size_t,
        ctypes.c_wchar_p,
        ctypes.c_void_p,
        ctypes.c_size_t,
    ]
    lib.EFF_AuthorAssets_ExportTypedW.restype = ctypes.c_int
    if hasattr(lib, 'EFF_AuthorAssets_ValidateManifestW'):
        lib.EFF_AuthorAssets_ValidateManifestW.argtypes = [
            ctypes.c_wchar_p,
            ctypes.POINTER(ctypes.c_ubyte),
            ctypes.c_size_t,
            ctypes.c_void_p,
            ctypes.c_size_t,
        ]
        lib.EFF_AuthorAssets_ValidateManifestW.restype = ctypes.c_int
    _ASSETS_DLL_CACHE[key] = lib
    return lib


class _TypedAuthorWriter:
    def __init__(self) -> None:
        self.data = bytearray()

    def integer(self, value: int) -> None:
        self.data.extend(int(value).to_bytes(8, 'little', signed=False))

    def signed_integer(self, value: int) -> None:
        self.data.extend(int(value).to_bytes(8, 'little', signed=True))

    def string(self, value: str) -> None:
        encoded = str(value).encode('utf-8', 'strict')
        self.integer(len(encoded))
        self.data.extend(encoded)

    def blob(self, value: bytes) -> None:
        raw = bytes(value)
        self.integer(len(raw))
        self.data.extend(raw)

    def strings(self, values: list[str]) -> None:
        self.integer(len(values))
        for item in values:
            self.string(item)


def _build_typed_author_input_buffer(
    mod_id: str,
    templates: list[dict[str, Any]],
    meshes: list[dict[str, Any]],
) -> bytearray:
    writer = _TypedAuthorWriter()
    writer.string('EFF_AUTHOR_TYPED_INPUT/1')
    writer.string(mod_id)
    template_indices: dict[tuple[str, str, str], int] = {}
    writer.integer(len(templates))
    for index, row in enumerate(templates):
        key = (row['kind'], row['path'], row['asset'])
        template_indices[key] = index
        for value in (row['kind'], row['path'], row['asset'], row['cab']):
            writer.string(value)
        writer.signed_integer(row['pathId'])
        writer.string(row['file'])
        writer.string(row['sha256'])
    writer.integer(len(meshes))
    for row in meshes:
        for value in (
            row['partId'],
            row['meshId'],
            row['path'],
            row['material'],
            row['targetPath'],
            row['targetAsset'],
        ):
            writer.string(value)
        idx = template_indices.get(('Mesh', row['targetPath'], row['targetAsset']))
        if idx is None:
            raise ValueError(
                f"Format 3 Mesh template is not declared: {row['targetPath']} / {row['targetAsset']}"
            )
        writer.integer(idx)
        writer.integer(row['vertices'])
        writer.integer(row['indices'])
        writer.strings(row['bonePaths'])
        writer.strings(row['shapeNames'])
        fields = row['fieldData']
        writer.integer(len(fields))
        for name in sorted(fields):
            writer.string(name)
            writer.blob(fields[name])
        writer.blob(row['authorData'])
    writer.integer(0)  # textures
    return writer.data


def _build_typed_author_input(
    mod_id: str,
    templates: list[dict[str, Any]],
    meshes: list[dict[str, Any]],
) -> bytes:
    return bytes(_build_typed_author_input_buffer(mod_id, templates, meshes))


def _buffer_ubyte_ptr(buf: bytearray) -> Any:
    if not buf:
        return ctypes.POINTER(ctypes.c_ubyte)()
    return (ctypes.c_ubyte * len(buf)).from_buffer(buf)


_TYPED_EXPORT_MAX_CHUNK_BYTES = 512 * 1024 * 1024  # 512 MiB (DLL hard cap is 2 GiB)


def _estimate_typed_mesh_bytes(mesh: dict[str, Any]) -> int:
    total = len(mesh.get('authorData') or b'')
    for blob in (mesh.get('fieldData') or {}).values():
        total += len(blob) + 64
    return total + 4096


def _chunk_typed_meshes(
    meshes: list[dict[str, Any]],
    *,
    max_chunk_bytes: int = _TYPED_EXPORT_MAX_CHUNK_BYTES,
) -> list[list[dict[str, Any]]]:
    chunks: list[list[dict[str, Any]]] = []
    cur: list[dict[str, Any]] = []
    cur_bytes = 0
    for mesh in meshes:
        est = _estimate_typed_mesh_bytes(mesh)
        if cur and cur_bytes + est > max_chunk_bytes:
            chunks.append(cur)
            cur = [mesh]
            cur_bytes = est
        else:
            cur.append(mesh)
            cur_bytes += est
    if cur:
        chunks.append(cur)
    return chunks


def _read_format3_mesh_snapshot(
    eiem_format: Any,
    path: Path,
    *,
    prefer_arrays: bool = False,
) -> dict[str, Any]:
    """Read a Format-3 ``.effres`` editable snapshot, supporting EFFMESH v7 even on older add-ons.

    When ``prefer_arrays=True``, decodes v6/v7 snapshots directly into NumPy
    arrays via ``decode_effmesh_fast`` (falling back to ``eiem_format.decode_mesh``
    for any unknown version/schema).
    """
    path = Path(path)
    if prefer_arrays:
        try:
            meta = read_mesh_resource_meta(path)
            with path.open('rb') as stream:
                stream.seek(meta.author_offset)
                author_data = stream.read(meta.author_bytes)
            if len(author_data) != meta.author_bytes:
                raise ValueError('truncated format-3 editable Mesh snapshot')
            if meta.author_hash and hashlib.sha256(author_data).hexdigest().upper() != meta.author_hash:
                raise ValueError('format-3 editable Mesh snapshot checksum differs')
            fallback = getattr(eiem_format, 'decode_mesh', None)
            payload = decode_effmesh_fast(author_data, fallback=fallback)
            if meta.vertex_count and payload.get('vertex_count') != meta.vertex_count:
                raise ValueError('format-3 editable Mesh geometry counts differ from native Mesh metadata')
            if meta.index_count and len(payload.get('indices') if payload.get('indices') is not None else ()) != meta.index_count:
                raise ValueError('format-3 editable Mesh geometry counts differ from native Mesh metadata')
            if meta.part:
                payload['part'] = meta.part
            if meta.author_hash:
                payload['author_hash'] = meta.author_hash
            return payload
        except (EffresError, OSError):
            return eiem_format.read_format3_mesh_resource(path)
    if hasattr(eiem_format, '_unwrap_mesh_snapshot'):
        return eiem_format.read_format3_mesh_resource(path)
    if hasattr(eiem_format, 'decode_mesh'):
        try:
            meta = read_mesh_resource_meta(path)
        except (EffresError, OSError):
            return eiem_format.read_format3_mesh_resource(path)
        with path.open('rb') as stream:
            stream.seek(meta.author_offset)
            author_data = stream.read(meta.author_bytes)
        if len(author_data) != meta.author_bytes:
            raise ValueError('truncated format-3 editable Mesh snapshot')
        if meta.author_hash and hashlib.sha256(author_data).hexdigest().upper() != meta.author_hash:
            raise ValueError('format-3 editable Mesh snapshot checksum differs')
        unwrapped = unwrap_effmesh_bytes(author_data)
        payload = eiem_format.decode_mesh(unwrapped)
        if meta.vertex_count and payload.get('vertex_count') != meta.vertex_count:
            raise ValueError('format-3 editable Mesh geometry counts differ from native Mesh metadata')
        if meta.index_count and len(payload.get('indices') or ()) != meta.index_count:
            raise ValueError('format-3 editable Mesh geometry counts differ from native Mesh metadata')
        if meta.part:
            payload['part'] = meta.part
        if meta.author_hash:
            payload['author_hash'] = meta.author_hash
        return payload
    return eiem_format.read_format3_mesh_resource(path)


_VERIFIED_NATIVE_MESH_SHA256 = '335a319026eeec8c519862a94beb08e5156bac2cda2e0b07bfa16010391eb6e9'
_NATIVE_MESH_VERIFIED_CACHE: dict[int, bool] = {}
_REPLACED_TEMPLATE_ARRAYS = frozenset(
    {'m_BindPose', 'm_BoneNameHashes', 'm_BonesAABB', 'm_IndexBuffer'}
)


def _has_array_or_seq(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, np.ndarray):
        return bool(value.size)
    return bool(len(value))


def _author_to_stock_lists(author: dict[str, Any]) -> dict[str, Any]:
    """Convert an array-backed author dict back to plain Python lists for stock fallback."""
    if not author.get('_effmesh_arrays'):
        return author
    out = dict(author)
    for key in ('vertices', 'normals', 'tangents', 'colors', 'indices', 'bone_hashes', 'blend_weights'):
        val = out.get(key)
        if isinstance(val, np.ndarray):
            out[key] = val.tolist()
    uvs = out.get('uvs')
    if uvs is not None:
        out['uvs'] = [u.tolist() if isinstance(u, np.ndarray) else list(u) for u in uvs]
    skin = out.get('skin')
    if isinstance(skin, np.ndarray) and skin.dtype == EFFMESH_SKIN_DTYPE:
        out['skin'] = list(zip(skin['w'].tolist(), skin['b'].tolist()))
    bp = out.get('bindposes')
    if isinstance(bp, np.ndarray):
        out['bindposes'] = bp.tolist()
    add = out.get('additional')
    if isinstance(add, np.ndarray):
        out['additional'] = add.tolist()
    bv = out.get('blend_vertices')
    if isinstance(bv, np.ndarray) and bv.dtype.names:
        out['blend_vertices'] = [
            (int(r['i']), tuple(r['v'].tolist()), tuple(r['n'].tolist()), tuple(r['t'].tolist()))
            for r in bv
        ]
    out.pop('_effmesh_arrays', None)
    out.pop('_skin_w64', None)
    out.pop('_skin_b32', None)
    return out


def _clone_type_tree_node(node: Any, *, discard: bool = False) -> Any:
    import copy

    value = copy.copy(node)
    if discard and node.schema.type == 'Array':
        value.data = []
    elif isinstance(node.data, dict):
        value.data = {
            k: _clone_type_tree_node(v, discard=discard or k in _REPLACED_TEMPLATE_ARRAYS)
            for k, v in node.data.items()
        }
    elif isinstance(node.data, list):
        value.data = [_clone_type_tree_node(v) for v in node.data]
    return value


def _is_verified_native_mesh(fn: Any) -> bool:
    fid = id(fn)
    cached = _NATIVE_MESH_VERIFIED_CACHE.get(fid)
    if cached is not None:
        return cached
    try:
        ok = hashlib.sha256(inspect.getsource(fn).strip().encode()).hexdigest() == _VERIFIED_NATIVE_MESH_SHA256
    except (OSError, TypeError):
        ok = False
    _NATIVE_MESH_VERIFIED_CACHE[fid] = ok
    return ok


def _build_native_mesh_fast(
    mesh_mod: Any,
    fallback_build: Any,
    template: Any,
    author: dict[str, Any],
    name: str,
) -> tuple[Any, dict[str, Any]]:
    """Zero-roundtrip NumPy fast path for verified ``EFF_Blender/nativepack/mesh.py:native_mesh``.

    Falls back to ``fallback_build`` for unverified addon revisions, morph-bearing
    meshes (``blend_channels``), or ``additional`` shape normals.
    """
    if (
        not _is_verified_native_mesh(mesh_mod.native_mesh)
        or _has_array_or_seq(author.get('blend_channels'))
        or _has_array_or_seq(author.get('additional'))
    ):
        return fallback_build(template, _author_to_stock_lists(author), name)

    require = mesh_mod.require
    vector = mesh_mod.vector
    aabb_fn = mesh_mod.aabb
    frame_stream = mesh_mod.frame_stream

    mesh = _clone_type_tree_node(template)
    count = int(author['vertex_count'])
    positions = np.asarray(author['vertices'], dtype=np.float64).reshape(count, 3)
    require(count > 0 and bool(np.all(np.isfinite(positions))), 'empty or nonfinite author geometry')
    normals = np.asarray(author['normals'], dtype=np.float64).reshape(count, 3)

    uv_channels = author['uvs']
    require(count > 0 and len(uv_channels) == 8, 'UV channel count')
    blender_coordinates = author.get('coordinate', 'unity-y-up-left-handed') == 'Blender'
    uvs: list[np.ndarray | None] = []
    for values in uv_channels:
        if not _has_array_or_seq(values):
            uvs.append(None)
            continue
        arr_uv = np.asarray(values, dtype='<f4')
        dimension = arr_uv.size // count
        require(2 <= dimension <= 4 and arr_uv.size == count * dimension, 'UV shape')
        uv = arr_uv.reshape(count, dimension)
        if blender_coordinates:
            uv = uv.copy()
            uv[:, 1] = 1.0 - uv[:, 1]
        uvs.append(uv)

    raw_tangents = author.get('tangents')
    has_tangents = _has_array_or_seq(raw_tangents)
    tangents = np.asarray(raw_tangents, dtype=np.float64).reshape(count, 4 if has_tangents else 0)
    if blender_coordinates and uvs[0] is not None and tangents.size:
        tangents = tangents.copy()
        tangents[:, 3] *= -1.0

    require(
        not mesh['m_CollisionMeshBaked'].data and not mesh['m_CollisionMeshOnly'].data,
        'collision-only source Mesh unsupported',
    )
    source_channels = mesh['m_VertexData']['m_Channels'].items()
    stream0, frame_dimension, precision = frame_stream(source_channels, positions, normals, tangents)

    channels = [dict(stream=0, offset=0, format=0, dimension=0) for _ in range(14)]
    channels[0] = dict(stream=0, offset=0, format=0, dimension=3)
    channels[1] = dict(stream=0, offset=12, format=0, dimension=frame_dimension)
    if frame_dimension == 3 and tangents.size:
        channels[2] = dict(stream=0, offset=24, format=0, dimension=4)
    arrays: list[np.ndarray] = []
    offset = 0
    for i, values in enumerate(uvs):
        if values is None:
            continue
        dim = values.shape[1]
        flags = source_channels[i + 4]['dimension'].data & 0xF0
        channels[i + 4] = dict(stream=1, offset=offset, format=0, dimension=flags | dim)
        arrays.append(values)
        offset += dim * 4
    raw_colors = author.get('colors')
    if _has_array_or_seq(raw_colors):
        channels[3] = dict(stream=1, offset=offset, format=0, dimension=4)
        arrays.append(np.asarray(raw_colors, dtype='<f4').reshape(count, 4))
        offset += 16
    require(offset <= 255, 'vertex stream stride exceeds byte offset')
    stream1 = np.column_stack(arrays).astype('<f4').tobytes() if arrays else b''

    bindposes = author['bindposes']
    bone_paths = author['bone_paths']
    bone_hashes = author['bone_hashes']
    palette = len(bone_paths)
    require(len(bindposes) == len(bone_hashes) == palette, 'author bone palette metadata differs')
    raw_skin = author.get('skin')
    if not palette:
        require(not _has_array_or_seq(raw_skin), 'unskinned geometry contains skin influences')
        skin_bytes = b''
        weights = np.empty((0, 4), dtype=np.float64)
        bone_indices = np.empty((0, 4), dtype=np.uint32)
        weight_error = 0.0
    elif '_skin_w64' in author and '_skin_b32' in author:
        weights = np.asarray(author['_skin_w64'], dtype=np.float64)
        bone_indices = np.asarray(author['_skin_b32'], dtype=np.uint32)
        orig_w = weights
    elif isinstance(raw_skin, np.ndarray) and raw_skin.dtype == EFFMESH_SKIN_DTYPE:
        require(raw_skin.shape[0] == count, 'author skin vertex count')
        orig_w = raw_skin['w']
        weights = orig_w.astype(np.float64)
        bone_indices = raw_skin['b'].astype(np.uint32)
    else:
        return fallback_build(template, _author_to_stock_lists(author), name)

    if palette:
        require(
            weights.shape == bone_indices.shape == (count, 4)
            and bool(np.all(np.isfinite(weights)))
            and bool(np.all(weights >= 0))
            and bool(np.all(weights.sum(axis=1) > 0)),
            'invalid author skin influences',
        )
        require(
            int(bone_indices.max()) < palette and int(bone_indices.max()) < 256,
            'skin indices exceed palette or UInt8 storage',
        )
        w_norm = weights / weights.sum(axis=1)[:, None]
        scaled = w_norm * 65535
        quantized = np.floor(scaled).astype(np.uint32)
        remainder = 65535 - quantized.sum(axis=1)
        order = np.argsort(-(scaled - quantized), axis=1, kind='stable')
        for extra in range(4):
            rows = np.where(remainder > extra)[0]
            quantized[rows, order[rows, extra]] += 1
        require(bool(np.all(quantized.sum(axis=1) == 65535)), 'UNorm16 weight sum')
        skin_struct = np.empty(count, dtype=[('weights', '<u2', (4,)), ('bones', 'u1', (4,))])
        skin_struct['weights'], skin_struct['bones'] = quantized, bone_indices
        weight_error = float(np.max(np.abs(quantized / 65535 - orig_w)))
        require(weight_error <= 3e-5, 'skin quantization error')
        skin_bytes = skin_struct.tobytes()
        weights = w_norm
        channels[12] = dict(stream=2, offset=0, format=4, dimension=4)
        channels[13] = dict(stream=2, offset=8, format=6, dimension=4)

    s0_bytes = stream0.tobytes()
    vertex_data = bytearray()
    for stream in (s0_bytes, stream1, skin_bytes):
        vertex_data.extend(stream)
        pad = (-len(vertex_data)) % 16
        if pad:
            vertex_data.extend(b'\x00' * pad)

    mesh.set('m_Name', name)
    mesh_mod.write_shapes(mesh, author)

    local_bounds = aabb_fn(positions)
    idx_arr = np.asarray(author['indices'], dtype=np.uint32)
    idx_len = int(idx_arr.size)
    width = 4 if (idx_len > 0 and int(idx_arr.max()) > 65535) else 2
    submeshes_out = []
    sub_template = mesh['m_SubMeshes'].items()[0]
    cursor = 0
    for topology, start, length, base, first, vertices in author['submeshes']:
        require(
            topology == 0
            and start == cursor
            and length >= 0
            and length % 3 == 0
            and start + length <= idx_len,
            'invalid author SubMesh index range/topology',
        )
        cursor += length
        sub = _clone_type_tree_node(sub_template)
        for key, value in dict(
            firstByte=start * width,
            indexCount=length,
            topology=topology,
            baseVertex=base,
            firstVertex=first,
            vertexCount=vertices,
            localAABB=local_bounds,
        ).items():
            sub.set(key, value)
        submeshes_out.append(sub)
    require(cursor == idx_len, 'author SubMeshes do not cover indices in order')
    mesh['m_SubMeshes'].set_items(submeshes_out)
    mesh.set('m_IndexFormat', 1 if width == 4 else 0)
    mesh['m_IndexBuffer'].set_items(idx_arr.astype('<u4' if width == 4 else '<u2', copy=False).tobytes())

    matrix_schema = mesh['m_BindPose'].array_node().schema.children[1]
    matrix_fields = {c.name for c in matrix_schema.children}
    require(
        matrix_fields == {f'e{r}{c}' for r in range(4) for c in range(4)},
        'native bindpose schema',
    )
    bp_arr = np.asarray(bindposes, dtype=np.float64).reshape(palette, 16) if palette else np.empty((0, 16))
    bp_list = bp_arr.tolist()
    mesh['m_BindPose'].set_items(
        [{f'e{r}{c}': v[r + c * 4] for r in range(4) for c in range(4)} for v in bp_list]
    )
    mesh['m_BoneNameHashes'].set_items(
        bone_hashes.tolist() if isinstance(bone_hashes, np.ndarray) else bone_hashes
    )

    # Vectorized per-bone AABB: O(V*4) bucketed pass instead of O(palette*V*4).
    per_bone: list[dict[str, Any]] = []
    if palette:
        nz_v, nz_k = np.nonzero(weights > 0)
        nz_b = bone_indices[nz_v, nz_k]
        b_order = np.argsort(nz_b, kind='stable')
        b_sorted = nz_b[b_order]
        v_sorted = nz_v[b_order]
        slot_bounds = np.searchsorted(b_sorted, np.arange(palette + 1))
        for slot in range(palette):
            s = int(slot_bounds[slot])
            e = int(slot_bounds[slot + 1])
            if s == e:
                low = high = np.zeros(3)
            else:
                sel_v = v_sorted[s:e]
                mat = bp_arr[slot].reshape(4, 4, order='F')
                transformed = positions[sel_v] @ mat[:3, :3].T + mat[:3, 3]
                low = transformed.min(axis=0)
                high = transformed.max(axis=0)
            per_bone.append(dict(m_Min=vector(low), m_Max=vector(high)))
    mesh['m_BonesAABB'].set_items(per_bone)
    mesh['m_VariableBoneCountWeights']['m_Data'].set_items([])
    mesh.set('m_MeshCompression', 0)
    mesh['m_VertexData'].set('m_VertexCount', count)
    mesh['m_VertexData']['m_Channels'].set_items(channels)
    mesh['m_VertexData'].set('m_DataSize', bytes(vertex_data))
    mesh_mod.expand_shaped_frames(mesh)
    for packed in mesh['m_CompressedMesh'].data.values():
        if isinstance(packed.data, dict):
            packed.set('m_NumItems', 0)
            packed['m_Data'].set_items(b'')
            packed.set('m_BitSize', 0)
            for key in ('m_Range', 'm_Start'):
                if key in packed.data:
                    packed.set(key, 0.0)
    mesh['m_CompressedMesh'].set('m_UVInfo', 0)
    mesh.set('m_LocalAABB', local_bounds)
    for key in ('m_BakedConvexCollisionMesh', 'm_BakedTriangleCollisionMesh'):
        require(not mesh[key].items(), 'nonempty native collision payload requires its own rebuild')
    mesh['m_StreamData'].set('offset', 0)
    mesh['m_StreamData'].set('size', 0)
    mesh['m_StreamData'].set('path', '')
    mesh.set('m_BonesPerVertex', 4 if skin_bytes else 0)
    if not skin_bytes:
        mesh.set('m_RootBoneNameHash', 0)
    precision.update(weightMaxError=weight_error, indexBytes=width)
    return mesh, precision


def _encode_effmesh_v7(eiem_format: Any, author_dict: dict[str, Any]) -> bytes:
    """Encode an editable mesh snapshot, wrapping v6 payloads into EFFMESH v7 when smaller."""
    fallback = getattr(eiem_format, 'encode_mesh', None)
    if (
        int(author_dict.get('version', 6)) == 6
        and 'vertex_count' in author_dict
        and 'coordinate' in author_dict
    ):
        raw = encode_effmesh_fast(author_dict, compress=True, fallback=fallback)
        if is_effmesh_v7(raw):
            return raw
        if (
            len(raw) >= 512
            and raw[:8] == MAGIC_EFFMESH
            and struct.unpack_from('<i', raw, 8)[0] == 6
        ):
            wrapped = wrap_effmesh_v7(raw)
            if len(wrapped) < len(raw):
                return wrapped
        return raw
    raw = eiem_format.encode_mesh(author_dict)
    if is_effmesh_v7(raw):
        return raw
    if (
        len(raw) >= 512
        and raw[:8] == MAGIC_EFFMESH
        and struct.unpack_from('<i', raw, 8)[0] == 6
    ):
        wrapped = wrap_effmesh_v7(raw)
        if len(wrapped) < len(raw):
            return wrapped
    return raw


def _export_typed_meshes_chunked(
    assets_dll: Any,
    mod_id: str,
    templates: list[dict[str, Any]],
    typed_meshes: list[dict[str, Any]],
    root: Path,
    *,
    max_chunk_bytes: int = _TYPED_EXPORT_MAX_CHUNK_BYTES,
) -> list[str]:
    """Invoke ``EFF_AuthorAssets_ExportTypedW`` in <=512 MiB batches to avoid the 2 GiB DLL cap.

    Automatically falls back from EFFMESH v7 to uncompressed v6 if an older
    ``eff_author_assets.dll`` rejects the v7 header with ``snapshot signature/version``.
    """
    if assets_dll.EFF_AuthorAssetsAbi() != 3:
        raise RuntimeError('Unsupported eff_author_assets.dll ABI')
    template_by_key = {(t['kind'], t['path'], t['asset']): t for t in templates}
    written_paths: list[str] = []
    legacy_v6_fallback = False

    def _unwrap_chunk(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [
            dict(row, authorData=unwrap_effmesh_bytes(row['authorData']))
            if is_effmesh_v7(row.get('authorData') or b'')
            else row
            for row in rows
        ]

    for chunk in _chunk_typed_meshes(typed_meshes, max_chunk_bytes=max_chunk_bytes):
        chunk_templates: list[dict[str, Any]] = []
        seen_tpl: set[tuple[str, str, str]] = set()
        for mesh in chunk:
            key = ('Mesh', mesh['targetPath'], mesh['targetAsset'])
            if key not in seen_tpl and key in template_by_key:
                seen_tpl.add(key)
                chunk_templates.append(template_by_key[key])
        active_chunk = _unwrap_chunk(chunk) if legacy_v6_fallback else chunk
        payload = _build_typed_author_input_buffer(mod_id, chunk_templates, active_chunk)
        resp = ctypes.create_string_buffer(65536)
        status = assets_dll.EFF_AuthorAssets_ExportTypedW(
            _buffer_ubyte_ptr(payload),
            len(payload),
            str(root),
            resp,
            len(resp),
        )
        dll_msg = resp.value.decode('utf-8', 'replace')
        if (
            status != 0
            and not legacy_v6_fallback
            and 'snapshot signature/version' in dll_msg
            and any(is_effmesh_v7(m.get('authorData') or b'') for m in chunk)
        ):
            legacy_v6_fallback = True
            legacy_chunk = _unwrap_chunk(chunk)
            payload = _build_typed_author_input_buffer(mod_id, chunk_templates, legacy_chunk)
            resp = ctypes.create_string_buffer(65536)
            status = assets_dll.EFF_AuthorAssets_ExportTypedW(
                _buffer_ubyte_ptr(payload),
                len(payload),
                str(root),
                resp,
                len(resp),
            )
            dll_msg = resp.value.decode('utf-8', 'replace')
        if status != 0:
            raise RuntimeError(dll_msg or 'eff_author_assets.dll failed')
        written_paths.extend(str(m['path']) for m in chunk)
    return written_paths


def validate_package_manifest(
    package_dir: Path | str,
    *,
    data_root: Path | None = None,
) -> tuple[bool, str]:
    """Validate a Format 3 mod directory using ``EFF_AuthorAssets_ValidateManifestW``."""
    root = Path(package_dir).resolve()
    ini_path = _package_ini_path(root)
    runtime = _load_eff_authoring_runtime(data_root=data_root)
    if runtime['uses_wine']:
        with tempfile.TemporaryDirectory(prefix='eff_validate_') as td:
            result = _run_native_pack_job({
                'toolsDir': str(runtime['tools_dir']), 'modRoot': str(root),
                'validateOnly': True, 'iniName': ini_path.name,
            }, Path(td), data_root=data_root)
        return result['validationStatus'] == 0, result['validation']
    ini_bytes = ini_path.read_bytes()
    lib = _load_assets_dll(runtime['assets_dll'])
    if not hasattr(lib, 'EFF_AuthorAssets_ValidateManifestW'):
        return True, 'validator unavailable in DLL'
    buf = ctypes.create_string_buffer(ini_bytes, len(ini_bytes))
    resp = ctypes.create_string_buffer(65536)
    status = lib.EFF_AuthorAssets_ValidateManifestW(
        str(root),
        ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)),
        len(ini_bytes),
        resp,
        len(resp),
    )
    msg = resp.value.decode('utf-8', 'replace')
    return status == 0, msg


def _extract_actor_hint(root: Path, sections: list[_Section]) -> tuple[str, str]:
    """Return ``(actor_token, explicit_source_package_path)`` for one EFF package."""
    manifest = read_export_manifest(root) or {}
    source_pkg = str(manifest.get('source_package') or '').strip()
    source_char = str(manifest.get('character') or '').strip()
    if source_pkg and Path(source_pkg).is_dir():
        stem = Path(source_pkg).stem.removesuffix('_postmodel')
        return source_char or stem, source_pkg

    for sec in sections:
        if sec.name.startswith('Replace'):
            tpath = _kv(sec, 'target.path')
            m = _ACTOR_PATH_RE.search(tpath)
            if m:
                return m.group(1).lower(), ''
        elif sec.name.startswith('Material'):
            spath = _kv(sec, 'source.path')
            m = _ACTOR_PATH_RE.search(spath)
            if m:
                return m.group(1).lower(), ''
    return source_char, ''


def _manifest_matches_assets(source_dir: Path, target_assets: set[str]) -> bool:
    manifest_file = source_dir / 'source' / 'manifest.json'
    if not manifest_file.is_file():
        return False
    if not target_assets:
        return True
    try:
        text = manifest_file.read_text(encoding='utf-8-sig', errors='ignore').lower()
    except OSError:
        return False
    return any(asset in text for asset in target_assets)


def resolve_official_source_for_package(
    package_dir: Path | str,
    sections: list[_Section] | None = None,
    *,
    explicit_source: Path | str | None = None,
    data_root: Path | None = None,
    resource_root: Path | None = None,
) -> tuple[Path | None, str]:
    """Locate the unpacked official ``.eff`` source package for a Format 3 mod."""
    root = Path(package_dir).resolve()
    if explicit_source:
        p = Path(explicit_source).resolve()
        if (p / 'source' / 'manifest.json').is_file():
            return p, p.stem.removesuffix('_postmodel')

    if sections is None:
        _, sections, _ = _read_ini(_package_ini_path(root))

    target_assets = {
        _kv(sec, 'target.asset').lower()
        for sec in sections
        if sec.name.startswith('Replace') and _kv(sec, 'target.asset')
    }

    actor_hint, manifest_source = _extract_actor_hint(root, sections)
    if manifest_source and _manifest_matches_assets(Path(manifest_source), target_assets):
        return Path(manifest_source).resolve(), actor_hint

    repo_root = Path(__file__).resolve().parents[3]
    res_root = resource_root or repo_root
    d_root = data_root or default_data_root()

    # 1. Exact/stem lookup via official_sources (check mapped internal name first, then raw hint)
    internal_candidates: list[str] = []
    if actor_hint:
        mapped = resolve_character_key(actor_hint)
        if mapped:
            internal_candidates.append(mapped)
        if actor_hint not in internal_candidates:
            internal_candidates.append(actor_hint)

    for internal_key in internal_candidates:
        found = find_official_character_source(
            d_root,
            internal=internal_key,
            actor=actor_hint,
            resource_root=res_root,
        )
        if found is not None and _manifest_matches_assets(found, target_assets):
            return found.resolve(), actor_hint

    # 2. Fallback: match target.asset directly across ALL canonical & legacy official source caches
    #    (inputs/eff-character-sources, inputs/eff-weapon-sources, work/cache/viewer/official, inputs/eff-source)
    if target_assets:
        for entry in iter_official_source_dirs(d_root, resource_root=res_root):
            if _manifest_matches_assets(entry, target_assets):
                return entry.resolve(), actor_hint or entry.stem.removesuffix('_postmodel')

    return None, actor_hint


def _index_official_lods(
    official_source: Path,
) -> tuple[dict[str, dict[int, dict[str, str]]], dict[tuple[str, str], dict[str, str]]]:
    """Index official ``source/manifest.json`` Mesh resources by LOD family and material bindings."""
    manifest = json.loads((official_source / 'source' / 'manifest.json').read_text(encoding='utf-8-sig'))
    by_family: dict[str, dict[int, dict[str, str]]] = {}
    mesh_by_identity: dict[str, dict[str, Any]] = {}
    mat_by_identity: dict[str, dict[str, Any]] = {}
    for row in manifest.get('resources') or []:
        rtype = row.get('type')
        ident = row.get('identity')
        if rtype == 'Mesh':
            if ident:
                mesh_by_identity[ident] = row
            asset = str(row.get('name') or '')
            lvl = _lod_level_of_text(asset)
            if lvl is not None:
                fam = _lod_family_key(asset)
                bundle = str((row.get('native') or {}).get('bundle') or '')
                by_family.setdefault(fam, {})[lvl] = {
                    'path': str(row.get('logicalPath') or ''),
                    'asset': asset,
                    'bundle': bundle,
                }
        elif rtype == 'Material' and ident:
            mat_by_identity[ident] = row

    # Map (mesh_path.lower(), mesh_asset) -> first official material binding
    mat_bindings: dict[tuple[str, str], dict[str, str]] = {}
    for use in manifest.get('rendererUses') or []:
        mesh_ident = (use.get('mesh') or {}).get('identity')
        mesh_row = mesh_by_identity.get(mesh_ident)
        if not mesh_row:
            continue
        mats = use.get('materials') or []
        if not mats:
            continue
        mat_ident = (mats[0] or {}).get('identity')
        mat_row = mat_by_identity.get(mat_ident)
        if not mat_row:
            continue
        key = (str(mesh_row.get('logicalPath') or '').lower(), str(mesh_row.get('name') or ''))
        mat_bindings.setdefault(
            key,
            {
                'mesh.path': str(mesh_row.get('logicalPath') or ''),
                'mesh.asset': str(mesh_row.get('name') or ''),
                'material.path': str(mat_row.get('logicalPath') or ''),
                'material.asset': str(mat_row.get('name') or ''),
            },
        )
    return by_family, mat_bindings


def _parse_replace_lods(sec: _Section) -> dict[int, dict[str, str]]:
    """Resolve each numbered LOD against the section's shared FBX path."""
    lods: dict[int, dict[str, str]] = {}
    for line in sec.lines:
        if '=' not in line:
            continue
        k, v = line.split('=', 1)
        k = k.strip()
        v = v.strip()
        m = re.fullmatch(r'lod\.([1-9][0-9]*)\.(path|asset|bundle)', k)
        if m:
            lods.setdefault(int(m.group(1)), {})[m.group(2)] = v
    shared_path = _kv(sec, 'lod.path')
    if shared_path:
        for spec in lods.values():
            if not spec.get('path'):
                spec['path'] = shared_path
    return lods


def _parse_material_bindings(sec: _Section) -> list[dict[str, str]]:
    """Extract numbered ``material_binding.N.*`` records from one ``[Part*]`` section."""
    by_idx: dict[int, dict[str, str]] = {}
    for line in sec.lines:
        if '=' not in line:
            continue
        k, v = line.split('=', 1)
        k = k.strip()
        v = v.strip()
        m = re.fullmatch(r'material_binding\.(\d+)\.(mesh\.path|mesh\.asset|material\.path|material\.asset)', k)
        if m:
            by_idx.setdefault(int(m.group(1)), {})[m.group(2)] = v
    return [by_idx[idx] for idx in sorted(by_idx)]


def _read_auto_lod_meta(root: Path) -> dict[str, Any] | None:
    meta_path = root / AUTO_LOD_META_FILE
    if not meta_path.is_file():
        return None
    try:
        data = json.loads(meta_path.read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def inspect_package_lods(
    package_dir: Path | str,
    *,
    explicit_source: Path | str | None = None,
    data_root: Path | None = None,
    resource_root: Path | None = None,
) -> dict[str, Any]:
    """Inspect a Format 3 EFF mod directory and return current LOD & part metrics."""
    root = Path(package_dir).resolve()
    ini_path = _package_ini_path(root)
    _, sections, _ = _read_ini(ini_path)
    sec_by_name = {s.name: s for s in sections}
    mod_sec = sec_by_name.get('Mod')
    mod_id = _kv(mod_sec, 'id') if mod_sec else root.name
    mod_fmt = _kv(mod_sec, 'format') if mod_sec else ''

    official_source, actor = resolve_official_source_for_package(
        root,
        sections,
        explicit_source=explicit_source,
        data_root=data_root,
        resource_root=resource_root,
    )
    official_lods: dict[str, dict[int, dict[str, str]]] = {}
    if official_source is not None:
        official_lods, _ = _index_official_lods(official_source)

    # Read mesh metadata once per [Mesh*] section
    mesh_info: dict[str, dict[str, Any]] = {}
    for sec in sections:
        if not sec.name.startswith('Mesh'):
            continue
        rel = _kv(sec, 'path')
        if not rel:
            continue
        mpath = (root / rel).resolve()
        if not mpath.is_file():
            continue
        try:
            meta = read_mesh_resource_meta(mpath)
            mesh_info[sec.name] = {
                'path': rel,
                'vertices': meta.vertex_count,
                'triangles': meta.index_count // 3,
                'indices': meta.index_count,
                'shapes': list(meta.shape_names),
                'bones': len(meta.bone_paths),
                'authorHash': meta.author_hash,
                'bytes': mpath.stat().st_size,
            }
        except (EffresError, OSError):
            continue

    lod_buckets: dict[int, dict[str, Any]] = {}
    lod0_hashes: set[str] = set()
    parts_report: list[dict[str, Any]] = []
    available_levels: set[int] = {0}

    for sec in sections:
        if not sec.name.startswith('Replace'):
            continue
        if _kv(sec, 'handling') == 'skip':
            continue
        t_asset = _kv(sec, 'target.asset')
        t_path = _kv(sec, 'target.path')
        parts_csv = _kv(sec, 'parts')
        part_ids = [p.strip() for p in parts_csv.split(',') if p.strip()]
        if not part_ids:
            continue

        rule_lod = _lod_level_of_text(t_asset)
        if rule_lod is None:
            rule_lod = 0
        declared_lods = _parse_replace_lods(sec)
        fam = _lod_family_key(t_asset)
        fam_official = official_lods.get(fam, {})

        covered_lods = [rule_lod] + sorted(declared_lods.keys())
        for lvl in covered_lods:
            available_levels.add(lvl)
            bucket = lod_buckets.setdefault(
                lvl,
                {
                    'parts': 0,
                    'meshIds': set(),
                    'authorHashes': set(),
                    'triangles': 0,
                    'vertices': 0,
                    'bytes': 0,
                },
            )
            for pid in part_ids:
                psec = sec_by_name.get(pid)
                if not psec:
                    continue
                mid = _kv(psec, 'mesh')
                mi = mesh_info.get(mid)
                if not mi:
                    continue
                bucket['parts'] += 1
                bucket['meshIds'].add(mid)
                bucket['authorHashes'].add(mi['authorHash'])
                bucket['triangles'] += mi['triangles']
                bucket['vertices'] += mi['vertices']
                if lvl == 0:
                    lod0_hashes.add(mi['authorHash'])

        if rule_lod == 0:
            possible_lods = sorted(
                {lvl for lvl in (*declared_lods.keys(), *fam_official.keys()) if lvl > 0}
            )
            for lvl in possible_lods:
                available_levels.add(lvl)
            for pid in part_ids:
                psec = sec_by_name.get(pid)
                if not psec:
                    continue
                mid = _kv(psec, 'mesh')
                mi = mesh_info.get(mid)
                if not mi:
                    continue
                category = classify_part_category(t_asset, pid)
                parts_report.append(
                    {
                        'partId': pid,
                        'meshId': mid,
                        'meshPath': mi['path'],
                        'replaceRule': sec.name,
                        'targetAsset': t_asset,
                        'targetPath': t_path,
                        'category': category,
                        'triangles': mi['triangles'],
                        'vertices': mi['vertices'],
                        'hasShapes': bool(mi['shapes']),
                        'availableLods': possible_lods,
                    }
                )

    current_lod_stats: dict[str, dict[str, Any]] = {}
    for lvl in sorted(lod_buckets):
        b = lod_buckets[lvl]
        unique_bytes = sum(mesh_info[m]['bytes'] for m in b['meshIds'] if m in mesh_info)
        shared_with_lod0 = lvl > 0 and bool(b['authorHashes']) and b['authorHashes'].issubset(lod0_hashes)
        current_lod_stats[str(lvl)] = {
            'parts': b['parts'],
            'uniqueMeshes': len(b['meshIds']),
            'triangles': b['triangles'],
            'vertices': b['vertices'],
            'bytes': unique_bytes,
            'sharedWithLod0': shared_with_lod0,
        }

    auto_meta = _read_auto_lod_meta(root)
    sorted_levels = sorted(available_levels)
    target_lod_levels = [lvl for lvl in sorted_levels if lvl > 0]
    has_real_lods = any(
        int(k) > 0 and not bool(v.get('sharedWithLod0'))
        for k, v in current_lod_stats.items()
        if str(k).isdigit()
    )
    return {
        'packageDir': str(root),
        'modId': mod_id,
        'format': mod_fmt,
        'actor': actor,
        'officialSource': str(official_source) if official_source else '',
        'hasOfficialSource': official_source is not None,
        'meshoptAvailable': is_meshopt_available(),
        'meshoptVersion': meshopt_version() if is_meshopt_available() else 0,
        'hasAutoLod': auto_meta is not None,
        'autoLodMeta': auto_meta,
        'hasRealLods': has_real_lods,
        'hasBackup': (root / AUTO_LOD_BACKUP_INI).is_file(),
        'availableLodLevels': sorted_levels,
        'targetLodLevels': target_lod_levels,
        'currentLodStats': current_lod_stats,
        'parts': parts_report,
        'presets': LOD_PRESETS,
    }


def _rewrite_part_for_lod(
    base_part: _Section,
    *,
    new_part_id: str,
    new_mesh_id: str,
    lod_target_path: str,
    lod_target_asset: str,
    official_mat_bindings: dict[tuple[str, str], dict[str, str]],
    strip_shapes: bool = True,
) -> _Section:
    """Clone a LOD0 ``[Part*]`` section for LOD ``L``, remapping mesh and material_binding."""
    bindings = _parse_material_bindings(base_part)
    matched_binding: dict[str, str] | None = None
    for b in bindings:
        if b.get('mesh.asset', '').lower() == lod_target_asset.lower():
            matched_binding = b
            break
    if matched_binding is None:
        matched_binding = official_mat_bindings.get(
            (lod_target_path.lower(), lod_target_asset)
        )

    lines: list[str] = []
    saw_mesh = False
    for line in base_part.lines:
        if '=' not in line:
            continue
        k, v = line.split('=', 1)
        ks = k.strip()
        if ks == 'mesh':
            lines.append(f'mesh={new_mesh_id}')
            saw_mesh = True
            continue
        if ks.startswith('material_binding.'):
            continue
        if strip_shapes and (ks.startswith('shape.') or ks.startswith('source_shape.')):
            continue
        lines.append(line)
    if not saw_mesh:
        lines.insert(0, f'mesh={new_mesh_id}')

    if matched_binding is not None:
        for field in ('mesh.path', 'mesh.asset', 'material.path', 'material.asset'):
            val = matched_binding.get(field, '')
            if val:
                lines.append(f'material_binding.0.{field}={val}')
    return _Section(new_part_id, lines)


def _strip_lod_material_bindings_from_lod0_part(
    part_sec: _Section,
    removed_assets_lower: set[str],
) -> None:
    """Keep only remaining target material_bindings on the LOD0 part, re-indexed 0..k."""
    if not removed_assets_lower:
        return
    bindings = _parse_material_bindings(part_sec)
    if not bindings:
        return
    kept = [b for b in bindings if b.get('mesh.asset', '').lower() not in removed_assets_lower]
    if len(kept) == len(bindings):
        return
    new_lines = [
        line
        for line in part_sec.lines
        if not (
            '=' in line
            and line.split('=', 1)[0].strip().startswith('material_binding.')
        )
    ]
    for idx, b in enumerate(kept):
        for field in ('mesh.path', 'mesh.asset', 'material.path', 'material.asset'):
            val = b.get(field, '')
            if val:
                new_lines.append(f'material_binding.{idx}.{field}={val}')
    part_sec.lines = new_lines


def generate_package_lods(
    package_dir: Path | str,
    *,
    levels: list[int] | tuple[int, ...] = (1, 2, 3),
    preset: str = 'quality',
    ratios: dict[int, float] | dict[str, float] | None = None,
    target_error: float | None = None,
    protect_face: bool = True,
    protect_hair: bool = True,
    lock_border: bool = True,
    min_triangles: int = 400,
    backup: bool = True,
    source_package: Path | str | None = None,
    data_root: Path | None = None,
    resource_root: Path | None = None,
    progress_cb: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Generate genuine simplified LOD1/2/3 meshes for an EFF Format 3 package.

    Idempotent: if auto-LOD was previously applied, cleanly regenerates from
    the preserved LOD0 backup INI and removes obsolete ``*_autolod*.effres``
    files upon success. Atomic rollback restores the prior state on error.
    """
    t0 = time.perf_counter()
    root = Path(package_dir).resolve()
    ini_path = _package_ini_path(root)
    backup_ini = root / AUTO_LOD_BACKUP_INI
    prev_meta = _read_auto_lod_meta(root)
    prev_files: set[str] = set((prev_meta or {}).get('generatedFiles') or [])

    if not is_meshopt_available():
        raise RuntimeError(
            'Native meshoptimizer (eff_meshopt.dll / libeff_meshopt.so) is not available. '
            'Build it: plugins/eff-meshopt/build.bat (Windows) or '
            'bash plugins/eff-meshopt/build.sh (Linux).'
        )

    preset_cfg = LOD_PRESETS.get(preset, LOD_PRESETS['quality'])
    resolved_ratios: dict[int, float] = dict(preset_cfg['ratios'])
    if ratios:
        for k, v in ratios.items():
            lvl = int(k)
            if 1 <= lvl <= 4:
                resolved_ratios[lvl] = max(0.05, min(1.0, float(v)))
    err_limit = float(
        target_error if target_error is not None else preset_cfg['target_error']
    )
    hair_boost = float(preset_cfg.get('hair_boost', 1.20))
    target_levels = sorted({int(lvl) for lvl in levels if 1 <= int(lvl) <= 4})
    if not target_levels:
        raise ValueError('levels must include at least one LOD in 1..4')

    def _emit(stage: str, message: str, percent: int) -> None:
        if progress_cb is not None:
            try:
                progress_cb({'stage': stage, 'message': message, 'percent': percent})
            except Exception:
                pass

    _emit('init', 'Loading EFF authoring runtime and package INI...', 5)

    # Start from the clean backup INI if re-running, else current INI
    base_ini_bytes = backup_ini.read_bytes() if backup_ini.is_file() else ini_path.read_bytes()
    prior_live_ini_bytes = ini_path.read_bytes()
    base_ini_source = backup_ini if backup_ini.is_file() else ini_path
    header, sections, crlf = _read_ini(base_ini_source)
    sec_by_name = {s.name: s for s in sections}

    mod_sec = sec_by_name.get('Mod')
    if mod_sec is None or _kv(mod_sec, 'format') != '3':
        raise ValueError(f'Package {root.name} is not an EFF Format 3 mod')
    mod_id = _kv(mod_sec, 'id') or root.name

    official_source, actor = resolve_official_source_for_package(
        root,
        sections,
        explicit_source=source_package,
        data_root=data_root,
        resource_root=resource_root,
    )
    if official_source is None:
        raise FileNotFoundError(
            f'Official unpacked .eff source not found for actor "{actor or root.name}". '
            'Please unpack or sync the character official source first.'
        )

    official_lods, official_mat_bindings = _index_official_lods(official_source)
    runtime = _load_eff_authoring_runtime(data_root=data_root)
    eiem_format = runtime['eiem_format']
    uses_wine = runtime['uses_wine']
    np_mods = runtime['nativepack']
    if uses_wine:
        # Planning only needs to know whether an LOD target has exactly one
        # official Mesh template; that is answerable from the manifest alone.
        # The DLL-bound template tree / native field encoding / export / validation
        # run later inside the Windows Blender (``lod_native_pack.py``).
        template_counts = _source_manifest_mesh_match_counts(official_source)

        def _has_unique_mesh_template(path: str, asset: str) -> bool:
            return template_counts.get((path, asset), 0) == 1
    else:
        author_core = np_mods['author_source'].AuthorCore(runtime['core_dll'])
        author_source = np_mods['author_source'].AuthorSource(official_source, author_core)
        encode_value = np_mods['type_tree'].encode
        build_mesh = native_mesh_builder(np_mods['mesh'].native_mesh)
        geometry_fields = np_mods['delta_apply'].GEOMETRY_FIELDS

        def _has_unique_mesh_template(path: str, asset: str) -> bool:
            return len(author_source.find_all('Mesh', path, asset)) == 1

    # Read mesh headers once (fast, avoids decoding skipped/protected snapshots)
    mesh_meta_cache: dict[str, tuple[str, int, int] | None] = {}
    def _mesh_meta(mesh_id: str) -> tuple[str, int, int] | None:
        msec = sec_by_name.get(mesh_id)
        if msec is None:
            raise KeyError(f'Mesh section missing: {mesh_id}')
        rel = _kv(msec, 'path')
        if rel not in mesh_meta_cache:
            try:
                meta = read_mesh_resource_meta(root / rel)
                mesh_meta_cache[rel] = (rel, int(meta.vertex_count), int(meta.index_count // 3))
            except (EffresError, OSError):
                mesh_meta_cache[rel] = None
        return mesh_meta_cache[rel]

    # Lazily read each unique LOD0 mesh snapshot and hoist reusable NumPy arrays
    loaded_meshes: dict[str, dict[str, Any]] = {}
    lod_contexts: dict[str, EffmeshLodContext] = {}
    def _load_mesh(mesh_id: str) -> tuple[str, dict[str, Any]]:
        msec = sec_by_name.get(mesh_id)
        if msec is None:
            raise KeyError(f'Mesh section missing: {mesh_id}')
        rel = _kv(msec, 'path')
        if rel not in loaded_meshes:
            loaded_meshes[rel] = _read_format3_mesh_snapshot(
                eiem_format, root / rel, prefer_arrays=True
            )
        return rel, loaded_meshes[rel]

    # Collect eligible LOD0 Replace rules
    replace_sections = [
        s
        for s in sections
        if s.name.startswith('Replace')
        and _kv(s, 'handling') != 'skip'
        and _kv(s, 'parts')
    ]
    # Track already-claimed (path.lower(), asset) so we never create duplicates
    claimed_targets: set[tuple[str, str]] = set()
    for sec in sections:
        if not sec.name.startswith('Replace'):
            continue
        tp, ta = _kv(sec, 'target.path'), _kv(sec, 'target.asset')
        if tp and ta:
            claimed_targets.add((tp.lower(), ta))

    _emit('simplify', f'Simplifying meshes for LOD {target_levels}...', 20)

    new_sections: list[_Section] = []
    typed_meshes: list[dict[str, Any]] = []
    templates_map: dict[tuple[str, str, str], dict[str, Any]] = {}
    generated_files: list[str] = []
    # Cache simplified author dicts per (lod0_rel_path, level, effective_ratio_key)
    simplify_cache: dict[tuple[str, int, int], tuple[dict[str, Any], dict[str, Any]]] = {}
    # Cache encoded EFFMESH v7 bytes per (lod0_rel_path, level, effective_ratio_key)
    encoded_author_cache: dict[tuple[str, int, int], bytes] = {}
    # Cache native typed payload fields per (sim_key, lod_path, lod_asset)
    encoded_lod_cache: dict[tuple[tuple[str, int, int], str, str], tuple[bytes, dict[str, bytes]]] = {}

    lod0_total_tris = 0
    lod0_total_verts = 0
    lod_totals: dict[int, dict[str, int]] = {
        lvl: {'orig_tris': 0, 'new_tris': 0, 'orig_verts': 0, 'new_verts': 0, 'simplified_parts': 0}
        for lvl in target_levels
    }
    part_results: list[dict[str, Any]] = []

    used_section_names: set[str] = {s.name for s in sections}
    def _unique_section(base: str) -> str:
        name = _safe_identifier(base)
        if name not in used_section_names:
            used_section_names.add(name)
            return name
        idx = 2
        while f'{name}_{idx}' in used_section_names:
            idx += 1
        out = f'{name}_{idx}'
        used_section_names.add(out)
        return out

    used_mesh_paths: set[str] = {
        _kv(s, 'path').lower() for s in sections if s.name.startswith('Mesh') and _kv(s, 'path')
    }
    def _unique_mesh_rel(stem: str) -> str:
        safe = _safe_identifier(stem)[:96]
        cand = f'meshes/{safe}.effres'
        if cand.lower() not in used_mesh_paths:
            used_mesh_paths.add(cand.lower())
            return cand
        idx = 2
        while f'meshes/{safe}_{idx}.effres'.lower() in used_mesh_paths:
            idx += 1
        cand = f'meshes/{safe}_{idx}.effres'
        used_mesh_paths.add(cand.lower())
        return cand

    template_tree_cache: dict[tuple[str, str], Any] = {}
    def _register_template(target_path: str, target_asset: str) -> dict[str, Any]:
        if uses_wine:
            # Templates are resolved inside the Wine Blender against the DLL-backed source.
            return {'kind': 'Mesh', 'path': target_path, 'asset': target_asset}
        res = author_source.resolve('Mesh', target_path, target_asset)
        key = ('Mesh', target_path, target_asset)
        if key not in templates_map:
            cab = res['native']['cab']
            cab_row = author_source.rows[cab]
            snap_file = (official_source / cab_row['snapshot']['file']).resolve()
            templates_map[key] = {
                'kind': 'Mesh',
                'path': target_path,
                'asset': target_asset,
                'cab': cab,
                'pathId': int(res['native']['pathId']),
                'file': str(snap_file),
                'sha256': str(cab_row['snapshot']['sha256']),
            }
        return res

    # Pass 1: plan all rules/levels/parts and collect unique simplify tasks.
    # Skipped/protected/tiny meshes only read their lightweight .effres header here.
    rule_plans: list[dict[str, Any]] = []
    simplify_tasks: dict[tuple[str, int, int], tuple[str, float]] = {}  # key -> (mesh_id, eff_ratio)
    for rsec in replace_sections:
        t_path = _kv(rsec, 'target.path')
        t_asset = _kv(rsec, 'target.asset')
        rule_lod = _lod_level_of_text(t_asset)
        if rule_lod not in (None, 0):
            # Already an explicit non-LOD0 Replace rule in base INI; leave untouched
            continue
        part_ids = [p.strip() for p in _kv(rsec, 'parts').split(',') if p.strip()]
        if not part_ids:
            continue

        declared_lods = _parse_replace_lods(rsec)
        fam = _lod_family_key(t_asset)
        fam_official = official_lods.get(fam, {})

        valid_parts: list[tuple[str, _Section, str, str, int, int]] = []
        for pid in part_ids:
            psec = sec_by_name.get(pid)
            if not psec:
                continue
            mid = _kv(psec, 'mesh')
            if not mid:
                continue
            meta = _mesh_meta(mid)
            if meta is not None:
                rel0, vcount, tris = meta
            else:
                rel0, author0 = _load_mesh(mid)
                vcount = int(author0['vertex_count'])
                tris = len(author0['indices']) // 3
            lod0_total_tris += tris
            lod0_total_verts += vcount
            valid_parts.append((pid, psec, mid, rel0, vcount, tris))

        level_plans: list[dict[str, Any]] = []
        for lvl in target_levels:
            lod_spec = declared_lods.get(lvl) or fam_official.get(lvl)
            if not lod_spec:
                continue
            lod_path = lod_spec.get('path', '')
            lod_asset = lod_spec.get('asset', '')
            lod_bundle = lod_spec.get('bundle', '') or (
                fam_official.get(lvl, {}).get('bundle', '')
            )
            if not lod_path or not lod_asset:
                continue
            if (lod_path.lower(), lod_asset) in claimed_targets and lvl not in declared_lods:
                # Another existing Replace rule already owns this LOD target
                continue
            if not _has_unique_mesh_template(lod_path, lod_asset):
                continue

            base_ratio = resolved_ratios.get(lvl, 0.5)
            part_entries: list[dict[str, Any]] = []
            for pid, psec, mid, rel0, vcount, tris in valid_parts:
                category = classify_part_category(t_asset, pid)
                eff_ratio = effective_part_ratio(
                    category,
                    lvl,
                    base_ratio,
                    protect_face=protect_face,
                    protect_hair=protect_hair,
                    hair_boost=hair_boost,
                )
                cache_key = (rel0, lvl, int(round(eff_ratio * 10000)))
                needs_simplify = vcount > 0 and tris > min_triangles and eff_ratio < 0.995
                if needs_simplify and cache_key not in simplify_tasks:
                    simplify_tasks[cache_key] = (mid, eff_ratio)
                part_entries.append({
                    'pid': pid,
                    'psec': psec,
                    'mid': mid,
                    'rel0': rel0,
                    'vcount': vcount,
                    'tris': tris,
                    'category': category,
                    'eff_ratio': eff_ratio,
                    'cache_key': cache_key,
                    'needs_simplify': needs_simplify,
                })
            level_plans.append({
                'lvl': lvl,
                'lod_path': lod_path,
                'lod_asset': lod_asset,
                'lod_bundle': lod_bundle,
                'declared_lods': declared_lods,
                'part_entries': part_entries,
            })
        rule_plans.append({
            'rsec': rsec,
            't_path': t_path,
            't_asset': t_asset,
            'part_ids': part_ids,
            'level_plans': level_plans,
        })

    # Pre-load snapshots & hoist immutable LOD0 contexts serially for meshes that need simplification.
    needed_rels: set[str] = set()
    for mid, _ratio in simplify_tasks.values():
        rel0, author0 = _load_mesh(mid)
        if rel0 not in lod_contexts and author0 is not None:
            needed_rels.add(rel0)
    max_workers = max(1, min(4, os.cpu_count() or 1))
    if len(needed_rels) > 1 and max_workers > 1:
        def _prep_ctx(rel0: str) -> tuple[str, EffmeshLodContext]:
            return rel0, prepare_effmesh_lod_context(loaded_meshes[rel0])
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(max_workers, len(needed_rels))) as ex:
            for rel0, ctx in ex.map(_prep_ctx, sorted(needed_rels)):
                lod_contexts[rel0] = ctx
    else:
        for rel0 in sorted(needed_rels):
            lod_contexts[rel0] = prepare_effmesh_lod_context(loaded_meshes[rel0])

    # Run independent mesh simplifications with bounded parallelism.
    if simplify_tasks:
        ordered_sim_keys = list(simplify_tasks.keys())
        def _run_simplify(key: tuple[str, int, int]) -> tuple[dict[str, Any], dict[str, Any]]:
            rel0, _lvl, _rk = key
            _mid, eff_ratio = simplify_tasks[key]
            return simplify_effmesh_dict(
                loaded_meshes[rel0],
                eff_ratio,
                target_error=err_limit,
                lock_border=lock_border,
                min_triangles=min_triangles,
                strip_shapes=True,
                copy_unchanged=False,
                context=lod_contexts.get(rel0),
                return_arrays=True,
            )
        if len(ordered_sim_keys) > 1 and max_workers > 1:
            with concurrent.futures.ThreadPoolExecutor(max_workers=min(max_workers, len(ordered_sim_keys))) as ex:
                sim_results = list(ex.map(_run_simplify, ordered_sim_keys))
        else:
            sim_results = [_run_simplify(k) for k in ordered_sim_keys]
        for key, pair in zip(ordered_sim_keys, sim_results):
            simplify_cache[key] = pair

    # Pass 2: assemble deterministic stats/plans and collect unique encode tasks for split LODs.
    split_plans: list[dict[str, Any]] = []
    encode_tasks: dict[tuple[tuple[str, int, int], str, str], tuple[dict[str, Any], str, str]] = {}
    author_encode_tasks: dict[tuple[str, int, int], dict[str, Any]] = {}
    total_rules = max(1, len(rule_plans))
    for rule_idx, rplan in enumerate(rule_plans):
        rsec = rplan['rsec']
        t_asset = rplan['t_asset']
        part_ids = rplan['part_ids']
        split_levels_for_rule: set[int] = set()
        split_assets_for_rule: set[str] = set()

        for lplan in rplan['level_plans']:
            lvl = lplan['lvl']
            lod_path = lplan['lod_path']
            lod_asset = lplan['lod_asset']
            lod_bundle = lplan['lod_bundle']
            declared_lods = lplan['declared_lods']

            per_part_plan: list[tuple[dict[str, Any], dict[str, Any] | None, dict[str, Any]]] = []
            any_simplified = False
            for pe in lplan['part_entries']:
                cache_key = pe['cache_key']
                if cache_key in simplify_cache:
                    sim_author, stats = simplify_cache[cache_key]
                else:
                    sim_author = None
                    stats = {
                        'orig_verts': pe['vcount'],
                        'orig_tris': pe['tris'],
                        'new_verts': pe['vcount'],
                        'new_tris': pe['tris'],
                        'ratio': 1.0,
                        'error': 0.0,
                        'simplified': False,
                        'skipped_reason': (
                            'empty' if (pe['vcount'] <= 0 or pe['tris'] <= 0)
                            else 'protected' if pe['eff_ratio'] >= 0.995
                            else 'below_min_triangles'
                        ),
                    }
                if stats['simplified']:
                    any_simplified = True
                lod_totals[lvl]['orig_tris'] += stats['orig_tris']
                lod_totals[lvl]['new_tris'] += stats['new_tris']
                lod_totals[lvl]['orig_verts'] += stats['orig_verts']
                lod_totals[lvl]['new_verts'] += stats['new_verts']
                if stats['simplified']:
                    lod_totals[lvl]['simplified_parts'] += 1
                part_results.append(
                    {
                        'partId': pe['pid'],
                        'targetAsset': t_asset,
                        'lod': lvl,
                        'category': pe['category'],
                        **stats,
                    }
                )
                per_part_plan.append((pe, sim_author, stats))

            if not any_simplified:
                if lvl not in declared_lods:
                    _set_kv(rsec, f'lod.{lvl}.path', lod_path)
                    _set_kv(rsec, f'lod.{lvl}.asset', lod_asset)
                    if lod_bundle:
                        _set_kv(rsec, f'lod.{lvl}.bundle', lod_bundle)
                    claimed_targets.add((lod_path.lower(), lod_asset))
                continue

            split_levels_for_rule.add(lvl)
            split_assets_for_rule.add(lod_asset.lower())
            claimed_targets.add((lod_path.lower(), lod_asset))

            # Resolve DLL-backed template tree serially on the main thread.
            if not uses_wine:
                tkey = (lod_path, lod_asset)
                if tkey not in template_tree_cache:
                    template_res = _register_template(lod_path, lod_asset)
                    template_tree_cache[tkey] = author_source.tree(template_res)
            else:
                _register_template(lod_path, lod_asset)

            # Ensure unsimplified sibling parts in a split rule have their author dict loaded.
            resolved_entries: list[tuple[dict[str, Any], dict[str, Any]]] = []
            for pe, sim_author, _stats in per_part_plan:
                if sim_author is None:
                    _rel, sim_author = _load_mesh(pe['mid'])
                cache_key = pe['cache_key']
                if cache_key not in author_encode_tasks:
                    author_encode_tasks[cache_key] = sim_author
                enc_key = (cache_key, lod_path, lod_asset)
                if not uses_wine and enc_key not in encode_tasks:
                    encode_tasks[enc_key] = (sim_author, lod_path, lod_asset)
                resolved_entries.append((pe, sim_author))

            split_plans.append({
                'lvl': lvl,
                'lod_path': lod_path,
                'lod_asset': lod_asset,
                'lod_bundle': lod_bundle,
                'entries': resolved_entries,
            })

        if split_levels_for_rule:
            prefixes = tuple(f'lod.{lvl}.' for lvl in split_levels_for_rule)
            rsec.lines = [
                line
                for line in rsec.lines
                if not (
                    '=' in line and line.split('=', 1)[0].strip().startswith(prefixes)
                )
            ]
            if not _parse_replace_lods(rsec):
                rsec.lines = [
                    line for line in rsec.lines
                    if line.partition('=')[0].strip() != 'lod.path'
                ]
            for pid in part_ids:
                psec = sec_by_name.get(pid)
                if psec is not None:
                    _strip_lod_material_bindings_from_lod0_part(psec, split_assets_for_rule)

        pct = 20 + int(40 * (rule_idx + 1) / total_rules)
        _emit('simplify', f'Processed {rule_idx + 1}/{total_rules} targets...', pct)

    # Encode EFFMESH v7 once per unique simplified author dict (bounded parallelism).
    if author_encode_tasks:
        ordered_author_keys = list(author_encode_tasks.keys())
        def _encode_author(key: tuple[str, int, int]) -> bytes:
            return _encode_effmesh_v7(eiem_format, author_encode_tasks[key])
        if len(ordered_author_keys) > 1 and max_workers > 1:
            with concurrent.futures.ThreadPoolExecutor(max_workers=min(max_workers, len(ordered_author_keys))) as ex:
                author_blobs = list(ex.map(_encode_author, ordered_author_keys))
        else:
            author_blobs = [_encode_author(k) for k in ordered_author_keys]
        for key, blob in zip(ordered_author_keys, author_blobs):
            encoded_author_cache[key] = blob

    # Build native mesh + TypeTree fields once per unique (sim_key, lod_path, lod_asset).
    if not uses_wine and encode_tasks:
        ordered_enc_keys = list(encode_tasks.keys())
        mesh_mod = np_mods['mesh']
        def _build_native_fields(
            key: tuple[tuple[str, int, int], str, str],
        ) -> tuple[bytes, dict[str, bytes]]:
            sim_key, lod_path, lod_asset = key
            sim_author = encode_tasks[key][0]
            native_tree, _precision = _build_native_mesh_fast(
                mesh_mod, build_mesh, template_tree_cache[(lod_path, lod_asset)], sim_author, lod_asset
            )
            field_data = {
                field: encode_value(native_tree[field]) for field in geometry_fields
            }
            return encoded_author_cache[sim_key], field_data
        if len(ordered_enc_keys) > 1 and max_workers > 1:
            with concurrent.futures.ThreadPoolExecutor(max_workers=min(max_workers, len(ordered_enc_keys))) as ex:
                enc_results = list(ex.map(_build_native_fields, ordered_enc_keys))
        else:
            enc_results = [_build_native_fields(k) for k in ordered_enc_keys]
        for key, res in zip(ordered_enc_keys, enc_results):
            encoded_lod_cache[key] = res

    # Pass 3: emit sections and typed_meshes in exact deterministic order.
    for sp in split_plans:
        lvl = sp['lvl']
        lod_path = sp['lod_path']
        lod_asset = sp['lod_asset']
        lod_bundle = sp['lod_bundle']
        lod_part_ids: list[str] = []
        for pe, sim_author in sp['entries']:
            pid = pe['pid']
            psec = pe['psec']
            cache_key = pe['cache_key']
            new_part_id = _unique_section(f'{pid}_autolod{lvl}')
            new_mesh_id = _unique_section(f'Mesh_{new_part_id}')
            new_rel = _unique_mesh_rel(f'{pid}_autolod{lvl}')

            if uses_wine:
                author_bytes = encoded_author_cache[cache_key]
                field_data: dict[str, bytes] = {}
                author_data: Any = base64.b64encode(author_bytes).decode('ascii')
            else:
                author_bytes, field_data = encoded_lod_cache[(cache_key, lod_path, lod_asset)]
                author_data = author_bytes
            part_material = _kv(psec, 'material')

            typed_meshes.append(
                {
                    'partId': new_part_id,
                    'meshId': new_mesh_id,
                    'path': new_rel,
                    'material': part_material,
                    'targetPath': lod_path,
                    'targetAsset': lod_asset,
                    'vertices': int(sim_author['vertex_count']),
                    'indices': len(sim_author['indices']),
                    'bonePaths': list(sim_author.get('bone_paths') or []),
                    'shapeNames': [ch[0] for ch in (sim_author.get('blend_channels') or [])],
                    'fieldData': field_data,
                    'authorData': author_data,
                }
            )
            generated_files.append(new_rel)

            new_sections.append(_Section(new_mesh_id, [f'path={new_rel}']))
            new_sections.append(
                _rewrite_part_for_lod(
                    psec,
                    new_part_id=new_part_id,
                    new_mesh_id=new_mesh_id,
                    lod_target_path=lod_path,
                    lod_target_asset=lod_asset,
                    official_mat_bindings=official_mat_bindings,
                    strip_shapes=True,
                )
            )
            lod_part_ids.append(new_part_id)

        replace_name = _unique_section(f'Replace{lod_asset}')
        replace_lines = [
            f'target.path={lod_path}',
            f'target.asset={lod_asset}',
        ]
        if lod_bundle:
            replace_lines.append(f'target.bundle={lod_bundle}')
        replace_lines.append('parts=' + ','.join(lod_part_ids))
        new_sections.append(_Section(replace_name, replace_lines))

    _emit('simplify', f'Prepared {len(typed_meshes)} LOD meshes...', 75)

    if not typed_meshes:
        # Nothing qualified for simplification (e.g. face-only mod or tiny parts)
        elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
        return {
            'packageDir': str(root),
            'modId': mod_id,
            'generatedMeshes': 0,
            'generatedFiles': [],
            'lod0Triangles': lod0_total_tris,
            'lod0Vertices': lod0_total_verts,
            'lodStats': {str(k): v for k, v in lod_totals.items()},
            'parts': part_results,
            'validation': 'NO_CHANGES_NEEDED',
            'elapsedMs': elapsed_ms,
        }

    # Commit atomically: save backup INI once, write updated mod.ini, run native writer + validator.
    _emit('write', f'Writing {len(typed_meshes)} Format 3 LOD meshes via eff_author_assets.dll...', 80)
    created_backup = False
    if backup and not backup_ini.is_file():
        backup_ini.write_bytes(base_ini_bytes)
        created_backup = True

    all_sections = list(sections) + new_sections
    written_files: list[Path] = []
    try:
        _write_ini(ini_path, header, all_sections, crlf)
        # Note: EFF_AuthorAssets_ExportTypedW expects mod.ini to exist (if mod is disabled as mod.ini.off,
        # temporarily expose mod.ini for the native writer and restore mod.ini.off afterward).
        temp_ini_alias: Path | None = None
        if ini_path.name != 'mod.ini' and not uses_wine:
            temp_ini_alias = root / 'mod.ini'
            temp_ini_alias.write_bytes(ini_path.read_bytes())
        written_files = [root / rel for rel in generated_files]
        if uses_wine:
            _emit(
                'write',
                f'Writing {len(typed_meshes)} Format 3 LOD meshes via Wine Blender '
                '(eff_author_assets.dll)...',
                82,
            )
            pack_result = _run_native_pack_job(
                {
                    'addonDir': str(runtime['addon_dir']),
                    'toolsDir': str(runtime['tools_dir']),
                    'sourcePackage': str(official_source),
                    'modRoot': str(root),
                    'modId': mod_id,
                    'meshes': typed_meshes,
                },
                root / '.studio-lod-work',
                data_root=data_root,
            )
            valid = int(pack_result.get('validationStatus', -1)) == 0
            val_msg = str(pack_result.get('validation') or '')
            _emit('validate', 'Validated generated Format 3 manifest in Wine Blender', 92)
        else:
            try:
                assets_dll = _load_assets_dll(runtime['assets_dll'])
                _export_typed_meshes_chunked(
                    assets_dll,
                    mod_id,
                    list(templates_map.values()),
                    typed_meshes,
                    root,
                )
            finally:
                if temp_ini_alias is not None and temp_ini_alias.exists():
                    temp_ini_alias.unlink(missing_ok=True)

            _emit('validate', 'Validating generated Format 3 manifest...', 92)
            valid, val_msg = validate_package_manifest(root, data_root=data_root)
        if not valid:
            raise RuntimeError(f'Manifest validation failed: {val_msg}')
    except Exception:
        # Roll back cleanly so the user's mod is never left half-written
        ini_path.write_bytes(prior_live_ini_bytes)
        for wf in written_files:
            try:
                wf.unlink(missing_ok=True)
            except OSError:
                pass
        if created_backup:
            backup_ini.unlink(missing_ok=True)
        raise

    # Remove stale autolod files from any previous generation
    new_file_set = {rel.lower() for rel in generated_files}
    for old_rel in prev_files:
        if old_rel.lower() not in new_file_set:
            try:
                (root / old_rel).unlink(missing_ok=True)
            except OSError:
                pass

    elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
    generated_bytes = sum(
        (root / rel).stat().st_size for rel in generated_files if (root / rel).is_file()
    )
    meta = {
        'version': 1,
        'meshoptVersion': meshopt_version(),
        'generatedAt': time.strftime('%Y-%m-%d %H:%M:%S'),
        'preset': preset,
        'levels': target_levels,
        'ratios': {str(k): v for k, v in resolved_ratios.items()},
        'targetError': err_limit,
        'protectFace': protect_face,
        'protectHair': protect_hair,
        'lockBorder': lock_border,
        'minTriangles': min_triangles,
        'generatedFiles': generated_files,
        'generatedMeshes': len(typed_meshes),
        'generatedBytes': generated_bytes,
        'lod0Triangles': lod0_total_tris,
        'lod0Vertices': lod0_total_verts,
        'lodStats': {str(k): v for k, v in lod_totals.items()},
        'validation': val_msg,
    }
    (root / AUTO_LOD_META_FILE).write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding='utf-8'
    )
    _emit('done', f'Generated {len(typed_meshes)} LOD meshes in {elapsed_ms} ms', 100)
    return {
        'packageDir': str(root),
        'modId': mod_id,
        'generatedMeshes': len(typed_meshes),
        'generatedFiles': generated_files,
        'generatedBytes': generated_bytes,
        'lod0Triangles': lod0_total_tris,
        'lod0Vertices': lod0_total_verts,
        'lodStats': {str(k): v for k, v in lod_totals.items()},
        'parts': part_results,
        'validation': val_msg,
        'elapsedMs': elapsed_ms,
    }


def revert_package_lods(package_dir: Path | str) -> dict[str, Any]:
    """Restore the pre-auto-LOD ``mod.ini`` and delete generated ``*_autolod*.effres`` files."""
    root = Path(package_dir).resolve()
    ini_path = _package_ini_path(root)
    backup_ini = root / AUTO_LOD_BACKUP_INI
    if not backup_ini.is_file():
        raise FileNotFoundError(f'No auto-LOD backup found in {root}')
    meta = _read_auto_lod_meta(root) or {}
    gen_files = list(meta.get('generatedFiles') or [])

    ini_path.write_bytes(backup_ini.read_bytes())
    removed = 0
    for rel in gen_files:
        p = root / rel
        if p.is_file():
            p.unlink(missing_ok=True)
            removed += 1
    # Clean any stray autolod mesh files not referenced by restored INI
    restored_text = ini_path.read_text(encoding='utf-8', errors='ignore').lower()
    meshes_dir = root / 'meshes'
    if meshes_dir.is_dir():
        for cand in meshes_dir.glob('*_autolod*.effres'):
            rel = f'meshes/{cand.name}'.lower()
            if rel not in restored_text:
                cand.unlink(missing_ok=True)
                removed += 1
    backup_ini.unlink(missing_ok=True)
    (root / AUTO_LOD_META_FILE).unlink(missing_ok=True)
    valid, val_msg = True, 'skipped'
    try:
        valid, val_msg = validate_package_manifest(root)
    except Exception:
        pass
    return {
        'packageDir': str(root),
        'reverted': True,
        'removedFiles': removed,
        'valid': valid,
        'validation': val_msg,
    }
