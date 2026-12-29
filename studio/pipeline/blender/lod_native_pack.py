"""Blender-side native pack writer for Auto-LOD on non-Windows hosts.

``studio.ecosystems.eff.lod_generator`` plans and simplifies LOD meshes on the
host. Turning them into Format 3 ``.effres`` files needs EFF's shared native
pack: ``eff_author_core.dll`` (source CAB schema), ``bcrypt`` snapshot hashing
and ``eff_author_assets.dll`` (typed export + manifest validation). Those are
Windows-only, so on Linux this script runs inside the Windows Blender through
Wine, like the conversion pipeline stages. On Windows the generator calls the
DLLs in-process and never needs this script.

Usage (arguments after ``--``)::

    blender -b --factory-startup -noaudio --python lod_native_pack.py -- <job.json> <result.json>

Job JSON (paths are already translated to Windows paths by ``BlenderBridge``):

    addonDir       EFF_Blender add-on directory (``nativepack/`` + ``eiem_format.py``)
    toolsDir       shared native tools directory (``nativepack/eff_author_*.dll``)
    sourcePackage  official unpacked ``.eff`` source package of the character
    modRoot        mod package directory (``mod.ini`` must exist)
    modId          ``[Mod] id`` of the package
    meshes         meshes to write; each carries partId, meshId, path, material,
                   targetPath, targetAsset, vertices, indices, bonePaths,
                   shapeNames, authorData (base64 EFFMESH snapshot)

Result JSON: ``{"ok": true, "files": [...], "validationStatus": 0, "validation": "..."}``
on success,
otherwise ``{"ok": false, "error": "..."}``.
"""
from __future__ import annotations

import base64
import copy
import ctypes
from functools import lru_cache
import hashlib
import importlib
import importlib.util
import inspect
import json
import struct
import sys
import traceback
import types
import zlib
from pathlib import Path

MESHOPT_CHUNK_BYTES = 512 * 1024 * 1024  # DLL hard cap is 2 GiB
_MAGIC_EFFMESH = b'EFFMESH\0'
_MAX_EFFMESH_BYTES = 512 * 1024 * 1024


def _is_effmesh_v7(data: bytes) -> bool:
    return (
        len(data) >= 16
        and data[:8] == _MAGIC_EFFMESH
        and struct.unpack_from('<i', data, 8)[0] == 7
    )


def _unwrap_effmesh_v7(data: bytes) -> bytes:
    """Decompress EFFMESH v7 (zlib-wrapped v6) snapshots into raw EFFMESH v6 bytes."""
    if not _is_effmesh_v7(data):
        return data
    raw_len, = struct.unpack_from('<I', data, 12)
    if raw_len < 12 or raw_len > _MAX_EFFMESH_BYTES:
        raise ValueError('invalid compressed EFF mesh extent')
    decomp = zlib.decompressobj()
    raw = decomp.decompress(data[16:], raw_len + 1)
    raw += decomp.flush()
    if decomp.unused_data or len(raw) != raw_len or raw[:8] != _MAGIC_EFFMESH:
        raise ValueError('compressed EFF mesh payload mismatch')
    if struct.unpack_from('<i', raw, 8)[0] != 6:
        raise ValueError('compressed EFF mesh inner version mismatch')
    return raw


def _write_result(result_path: str, payload: dict) -> None:
    target = Path(result_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')


class _TypedAuthorWriter:
    """Byte-identical to ``lod_generator._TypedAuthorWriter`` (EFF_AUTHOR_TYPED_INPUT/1)."""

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

    def strings(self, values: list) -> None:
        self.integer(len(values))
        for item in values:
            self.string(item)


def _build_typed_author_input_buffer(mod_id: str, templates: list, meshes: list) -> bytearray:
    writer = _TypedAuthorWriter()
    writer.string('EFF_AUTHOR_TYPED_INPUT/1')
    writer.string(mod_id)
    template_indices: dict = {}
    writer.integer(len(templates))
    for index, row in enumerate(templates):
        template_indices[(row['kind'], row['path'], row['asset'])] = index
        for value in (row['kind'], row['path'], row['asset'], row['cab']):
            writer.string(value)
        writer.signed_integer(row['pathId'])
        writer.string(row['file'])
        writer.string(row['sha256'])
    writer.integer(len(meshes))
    for row in meshes:
        for value in (
            row['partId'], row['meshId'], row['path'], row['material'],
            row['targetPath'], row['targetAsset'],
        ):
            writer.string(value)
        writer.integer(template_indices[('Mesh', row['targetPath'], row['targetAsset'])])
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


def _build_typed_author_input(mod_id: str, templates: list, meshes: list) -> bytes:
    return bytes(_build_typed_author_input_buffer(mod_id, templates, meshes))


def _buffer_ubyte_ptr(buf: bytearray):
    if not buf:
        return ctypes.POINTER(ctypes.c_ubyte)()
    return (ctypes.c_ubyte * len(buf)).from_buffer(buf)


# Self-contained copy of writer_fastpaths.native_mesh_builder (this script runs
# inside Wine Blender without the repository root on sys.path).
_NATIVE_MESH_SHA = '335a319026eeec8c519862a94beb08e5156bac2cda2e0b07bfa16010391eb6e9'
_REPLACED_ARRAYS = {'m_BindPose', 'm_BoneNameHashes', 'm_BonesAABB', 'm_IndexBuffer'}


@lru_cache(maxsize=4)
def _mesh_writer_verified(fn) -> bool:
    try:
        return hashlib.sha256(inspect.getsource(fn).strip().encode()).hexdigest() == _NATIVE_MESH_SHA
    except (OSError, TypeError):
        return False


def _clone_tree_node(node, *, discard: bool = False):
    value = copy.copy(node)
    if discard and node.schema.type == 'Array':
        value.data = []
    elif isinstance(node.data, dict):
        value.data = {
            k: _clone_tree_node(v, discard=discard or k in _REPLACED_ARRAYS)
            for k, v in node.data.items()
        }
    elif isinstance(node.data, list):
        value.data = [_clone_tree_node(v) for v in node.data]
    return value


class _FastTemplate:
    def __init__(self, tree) -> None:
        self.tree = tree

    def __deepcopy__(self, memo):
        return _clone_tree_node(self.tree)


def _wrap_native_mesh_builder(build):
    if not _mesh_writer_verified(build):
        return build

    def compact(tree, author, name):
        return build(_FastTemplate(tree), author, name)

    return compact


def _load_assets_dll(path: Path):
    lib = ctypes.CDLL(str(path))
    lib.EFF_AuthorAssetsAbi.argtypes = []
    lib.EFF_AuthorAssetsAbi.restype = ctypes.c_uint
    lib.EFF_AuthorAssets_ExportTypedW.argtypes = [
        ctypes.POINTER(ctypes.c_ubyte), ctypes.c_size_t, ctypes.c_wchar_p,
        ctypes.c_void_p, ctypes.c_size_t,
    ]
    lib.EFF_AuthorAssets_ExportTypedW.restype = ctypes.c_int
    lib.EFF_AuthorAssets_ValidateManifestW.argtypes = [
        ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_ubyte), ctypes.c_size_t,
        ctypes.c_void_p, ctypes.c_size_t,
    ]
    lib.EFF_AuthorAssets_ValidateManifestW.restype = ctypes.c_int
    return lib


def _load_eiem_format(addon_dir: Path):
    name = '_eff_lod_eiem_format_blender'
    cached = sys.modules.get(name)
    if cached is not None:
        return cached
    spec = importlib.util.spec_from_file_location(name, addon_dir / 'eiem_format.py')
    if spec is None or spec.loader is None:
        raise ImportError(f'failed to load eiem_format.py from {addon_dir}')
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _load_nativepack(addon_dir: Path) -> dict:
    np_root = addon_dir / 'nativepack'
    pkg_name = '_eff_lod_nativepack_blender'
    if pkg_name not in sys.modules:
        pkg = types.ModuleType(pkg_name)
        pkg.__path__ = [str(np_root)]
        sys.modules[pkg_name] = pkg
    return {
        name: importlib.import_module(f'{pkg_name}.{name}')
        for name in ('type_tree', 'hashing', 'serialized_file', 'author_source', 'mesh', 'delta_apply')
    }


def _export_chunk(
    lib,
    mod_id: str,
    templates: list,
    meshes: list,
    mod_root: Path,
    legacy_v6_fallback: bool = False,
) -> bool:
    template_by_key = {(t['kind'], t['path'], t['asset']): t for t in templates}
    chunk_templates: list = []
    seen_tpl: set = set()
    for mesh in meshes:
        key = ('Mesh', mesh['targetPath'], mesh['targetAsset'])
        if key not in seen_tpl and key in template_by_key:
            seen_tpl.add(key)
            chunk_templates.append(template_by_key[key])

    def _unwrap_rows(rows: list) -> list:
        return [
            dict(row, authorData=_unwrap_effmesh_v7(row['authorData']))
            if _is_effmesh_v7(row.get('authorData') or b'')
            else row
            for row in rows
        ]

    active_meshes = _unwrap_rows(meshes) if legacy_v6_fallback else meshes
    payload = _build_typed_author_input_buffer(mod_id, chunk_templates, active_meshes)
    resp = ctypes.create_string_buffer(65536)
    status = lib.EFF_AuthorAssets_ExportTypedW(
        _buffer_ubyte_ptr(payload),
        len(payload),
        str(mod_root),
        resp,
        len(resp),
    )
    dll_msg = resp.value.decode('utf-8', 'replace')
    if (
        status != 0
        and not legacy_v6_fallback
        and 'snapshot signature/version' in dll_msg
        and any(_is_effmesh_v7(m.get('authorData') or b'') for m in meshes)
    ):
        legacy_v6_fallback = True
        payload = _build_typed_author_input_buffer(mod_id, chunk_templates, _unwrap_rows(meshes))
        resp = ctypes.create_string_buffer(65536)
        status = lib.EFF_AuthorAssets_ExportTypedW(
            _buffer_ubyte_ptr(payload),
            len(payload),
            str(mod_root),
            resp,
            len(resp),
        )
        dll_msg = resp.value.decode('utf-8', 'replace')
    if status != 0:
        raise RuntimeError(dll_msg or 'eff_author_assets.dll failed')
    return legacy_v6_fallback


def _validate_manifest(lib, mod_root: Path, ini_name: str = 'mod.ini') -> tuple[int, str]:
    ini_path = mod_root / ini_name
    ini_bytes = ini_path.read_bytes()
    buf = ctypes.create_string_buffer(ini_bytes, len(ini_bytes))
    resp = ctypes.create_string_buffer(65536)
    status = lib.EFF_AuthorAssets_ValidateManifestW(
        str(mod_root),
        ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)),
        len(ini_bytes),
        resp,
        len(resp),
    )
    return int(status), resp.value.decode('utf-8', 'replace')


def _resolve_templates(author_source, source_package: Path, targets: list) -> list:
    """Return the typed-export template rows for the requested (path, asset) Mesh targets."""
    rows: dict = {}
    for target_path, target_asset in targets:
        key = ('Mesh', target_path, target_asset)
        if key in rows:
            continue
        res = author_source.resolve('Mesh', target_path, target_asset)
        cab = res['native']['cab']
        cab_row = author_source.rows[cab]
        snap_file = (source_package / cab_row['snapshot']['file']).resolve()
        rows[key] = {
            'kind': 'Mesh',
            'path': target_path,
            'asset': target_asset,
            'cab': cab,
            'pathId': int(res['native']['pathId']),
            'file': str(snap_file),
            'sha256': str(cab_row['snapshot']['sha256']),
        }
    return list(rows.values())


def _fill_native_fields(
    mods,
    eiem_format,
    author_source,
    mesh: dict,
    *,
    tree_cache: dict | None = None,
    build_mesh=None,
) -> None:
    """Build the Unity native geometry fields for one simplified mesh against its LOD template."""
    author = mesh.get('author')
    if author is None:
        author = eiem_format.decode_mesh(_unwrap_effmesh_v7(mesh['authorData']))
    key = (mesh['targetPath'], mesh['targetAsset'])
    if tree_cache is not None and key in tree_cache:
        template_tree = tree_cache[key]
    else:
        res = author_source.resolve('Mesh', mesh['targetPath'], mesh['targetAsset'])
        template_tree = author_source.tree(res)
        if tree_cache is not None:
            tree_cache[key] = template_tree
    builder = build_mesh if build_mesh is not None else _wrap_native_mesh_builder(mods['mesh'].native_mesh)
    native_tree, _precision = builder(template_tree, author, mesh['targetAsset'])
    encode_value = mods['type_tree'].encode
    mesh['fieldData'] = {
        field: encode_value(native_tree[field])
        for field in mods['delta_apply'].GEOMETRY_FIELDS
    }


def texture_template_flags(source, targets: list) -> dict:
    """External pixel storage alone does not imply Unity streaming residency."""
    flags = {}
    for path, asset in targets:
        matches = source.find_all('Texture2D', path, asset)
        if len(matches) != 1:
            continue
        try:
            tree = source.tree(matches[0])
            stream = tree['m_StreamData']
            flags[f'{path}|{asset}'.casefold()] = {
                'streamingMipmaps': bool(tree['m_StreamingMipmaps'].data),
                'isReadable': bool(tree['m_IsReadable'].data),
                'streamPath': str(stream['path'].data), 'streamSize': int(stream['size'].data),
                'width': int(tree['m_Width'].data), 'height': int(tree['m_Height'].data),
                'mipCount': int(tree['m_MipCount'].data), 'format': int(tree['m_TextureFormat'].data),
            }
        except (KeyError, ValueError):
            # An unsupported Unity schema provides no evidence for adding mips.
            continue
    return flags


def run(job_path: str, result_path: str) -> dict:
    job = json.loads(Path(job_path).read_text(encoding='utf-8'))
    lib = _load_assets_dll(Path(job['toolsDir']) / 'nativepack' / 'eff_author_assets.dll')
    if lib.EFF_AuthorAssetsAbi() != 3:
        raise RuntimeError('Unsupported eff_author_assets.dll ABI')
    if job.get('validateOnly'):
        status, message = _validate_manifest(lib, Path(job['modRoot']), job['iniName'])
        return {'ok': True, 'validationStatus': status, 'validation': message}
    addon_dir = Path(job['addonDir'])
    eiem_format = _load_eiem_format(addon_dir)
    mods = _load_nativepack(addon_dir)
    author_core = mods['author_source'].AuthorCore(Path(job['toolsDir']) / 'nativepack' / 'eff_author_core.dll')
    author_source = mods['author_source'].AuthorSource(Path(job['sourcePackage']), author_core)
    if 'textureTargets' in job:
        return {'ok': True, 'flags': texture_template_flags(author_source, job['textureTargets'])}
    source_package = Path(job['sourcePackage'])
    mod_root = Path(job['modRoot'])
    meshes = job['meshes']

    # Native field encoding needs the official template tree of each LOD target.
    tree_cache: dict = {}
    build_mesh = _wrap_native_mesh_builder(mods['mesh'].native_mesh)
    for mesh in meshes:
        mesh['authorData'] = base64.b64decode(mesh['authorData'])
        _fill_native_fields(
            mods,
            eiem_format,
            author_source,
            mesh,
            tree_cache=tree_cache,
            build_mesh=build_mesh,
        )

    templates = _resolve_templates(author_source, source_package, [
        (m['targetPath'], m['targetAsset']) for m in meshes
    ])
    written: list = []
    chunk: list = []
    chunk_bytes = 0
    legacy_v6_fallback = False
    for mesh in meshes:
        est = len(mesh['authorData']) + sum(len(v) for v in mesh['fieldData'].values()) + 4096
        if chunk and chunk_bytes + est > MESHOPT_CHUNK_BYTES:
            legacy_v6_fallback = _export_chunk(
                lib, job['modId'], templates, chunk, mod_root, legacy_v6_fallback
            )
            chunk, chunk_bytes = [], 0
        chunk.append(mesh)
        chunk_bytes += est
    if chunk:
        legacy_v6_fallback = _export_chunk(
            lib, job['modId'], templates, chunk, mod_root, legacy_v6_fallback
        )
    written.extend(str(m['path']) for m in meshes)

    status, message = _validate_manifest(lib, mod_root)
    return {'ok': True, 'files': written, 'validationStatus': status, 'validation': message}


def main() -> int:
    argv = sys.argv[sys.argv.index('--') + 1 :] if '--' in sys.argv else sys.argv[1:]
    if len(argv) != 2:
        print('usage: blender -b --python lod_native_pack.py -- <job.json> <result.json>', file=sys.stderr)
        return 2
    try:
        result = run(argv[0], argv[1])
    except Exception as exc:  # report through the result file, Blender's exit code is unreliable
        traceback.print_exc()
        result = {'ok': False, 'error': f'{type(exc).__name__}: {exc}'}
    _write_result(argv[1], result)
    return 0 if result['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
