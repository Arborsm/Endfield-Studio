"""Assemble generic NPC avatars from the local Endfield asset index.

The game does not ship assembled pedestrian NPC prefabs.  It ships an avatar
template, part mesh tables, material-variant tables, and accessory tables; this
module combines those runtime data tables into one ordinary viewer package.
"""
from __future__ import annotations

import hashlib
import io
import json
import mmap
import os
from pathlib import Path
import re
import struct
import sys
from tempfile import TemporaryDirectory
import zlib

from studio.core.effmesh_io import unwrap_effmesh_bytes
from studio.viewer.facilities import resolve_renderer_asset, write_facility_package
from studio.viewer.npc_order import GENERIC_NPC_ORDER
from studio.paths import resolve_deps_dir

_INDEX_ROWS: dict[tuple[str, int, int], list[tuple[str, str, str, int, str]]] = {}


def _read_varint(stream) -> int:
    shift = 0
    value = 0
    while True:
        raw = stream.read(1)
        if not raw:
            raise EOFError('truncated index varint')
        byte = raw[0]
        value |= (byte & 0x7f) << shift
        if byte < 0x80:
            return value
        shift += 7


def _read_string(stream) -> str:
    length = _read_varint(stream)
    return stream.read(length).decode('utf-8', 'replace')


def _npc_index_rows(index: Path) -> list[tuple[str, str, str, int, str]]:
    """Return asset rows used by pedestrian NPC assembly, cached per index file."""
    stat = index.stat()
    key = (str(index), stat.st_mtime_ns, stat.st_size)
    if key in _INDEX_ROWS:
        return _INDEX_ROWS[key]
    rows: list[tuple[str, str, str, int, str]] = []
    with index.open('rb') as stream:
        magic = _read_string(stream)
        if magic not in ('EFF_END_FIELD_INDEX', 'EIEM_END_FIELD_INDEX'):
            raise ValueError('Unsupported AnimeStudio index')
        stream.read(4)
        _read_string(stream)
        while True:
            raw = stream.read(1)
            if not raw:
                break
            tag = raw[0]
            if tag == 0:
                break
            if tag == 1:
                name = _read_string(stream)
                container = _read_string(stream)
                kind = _read_string(stream)
                path_id = struct.unpack('<q', stream.read(8))[0]
                bundle = _read_string(stream)
                lowered = container.lower()
                # GPU-baked copies are runtime derivatives of the same source
                # asset.  They intentionally reuse object names and therefore
                # must not compete with the authored mesh/material rows.
                if '/generated/bakedmesh/' in lowered or '/generated/bakedmaterial/' in lowered:
                    continue
                if '/npc/' in lowered or '/npc/' in name.lower():
                    rows.append((name, container, kind, path_id, bundle))
            elif tag == 2:
                _read_string(stream)
                _read_string(stream)
                count = struct.unpack('<i', stream.read(4))[0]
                for _ in range(count):
                    _read_string(stream)
            else:
                raise ValueError(f'Unsupported AnimeStudio index record {tag}')
    _INDEX_ROWS.clear()
    _INDEX_ROWS[key] = rows
    return rows


def _signed_crc32(text: str) -> int:
    value = zlib.crc32(text.encode('utf-8')) & 0xffffffff
    return value - 0x100000000 if value & 0x80000000 else value


def _template_paths(template: dict) -> dict[str, str]:
    names = template.get('bonePathsStr') or []
    rows = template.get('bonePaths') or []
    out: dict[str, str] = {}
    for index, row in enumerate(rows):
        indexes = row.get('boneIdxs') or []
        if not indexes:
            continue
        parts = [names[i] for i in indexes if i < len(names) and names[i]]
        if parts:
            full = '/'.join(parts)
            # Unity may hash either the leaf bone name or any `/`-separated
            # suffix of the full transform path (upstream ModelConverter
            # indexes every suffix for the same reason).
            cursor = full
            while cursor:
                out[str(zlib.crc32(cursor.encode('utf-8')))] = full
                if '/' not in cursor:
                    break
                cursor = cursor.split('/', 1)[1]
    return out


def _part_tokens(avatar_mesh: dict) -> dict[str, str]:
    out = {}
    for row in avatar_mesh.get('prefabItems') or []:
        path = str(row.get('prefabPath') or '')
        stem = Path(path).stem
        pieces = path.replace('\\', '/').split('/')
        token = pieces[-3].lower() if len(pieces) >= 3 else ''
        if stem:
            out[stem] = token
    return out


def _mesh_record(rows, mesh_name: str, token: str = '', part_name: str = ''):
    matches = [row for row in rows if row[2] == 'Mesh' and row[0] == mesh_name]
    if token:
        narrowed = [row for row in matches if token in row[1].replace('\\', '/').lower()]
        if narrowed:
            matches = narrowed
    # Clothing variants often reuse the same LOD object name inside several
    # sibling FBX files (for example hsfarmer_a_01/02/04).  The part name's
    # trailing variant suffix selects the owning FBX whenever one exists.
    if len(matches) > 1 and part_name:
        suffix = re.search(r'((?:_[a-z])?_\d+)$', part_name.lower())
        if suffix:
            wanted = suffix.group(1)
            narrowed = [row for row in matches if Path(row[1]).stem.lower().endswith(wanted)]
            if narrowed:
                matches = narrowed
    if len(matches) != 1:
        raise ValueError(f'Expected one NPC mesh {mesh_name}, found {len(matches)}')
    return matches[0]


def _material_record(rows, material_name: str):
    matches = [row for row in rows if row[2] == 'Material' and row[0] == material_name]
    if len(matches) != 1:
        raise ValueError(f'Expected one NPC material {material_name}, found {len(matches)}')
    return matches[0]


def _material_name_by_code(rows, code: int) -> str:
    matches = [row[0] for row in rows if row[2] == 'Material' and _signed_crc32(row[0]) == code]
    if len(matches) != 1:
        raise ValueError(f'Expected one NPC material for variant code {code}, found {len(matches)}')
    return matches[0]


def _default_material_names(rows, mesh_name: str) -> list[str]:
    stem = mesh_name[:-5] if mesh_name.endswith('_lod0') else mesh_name
    exact = 'M_' + stem[2:] if stem.startswith('S_') else 'M_' + stem
    if any(row[2] == 'Material' and row[0] == exact for row in rows):
        return [exact]
    # A few appendage materials are authored only under one pedestrian family
    # even though the generated prefabs use them across families (for example
    # boy loong ears reference the girl loong-ear material).  Substitute only
    # the family segment and require a unique real material row.
    family_match = re.match(r'M_npc_([^_]+)_(.+)$', exact)
    if family_match:
        tail = family_match.group(2)
        candidates = sorted({
            row[0] for row in rows
            if row[2] == 'Material' and re.match(r'M_npc_[^_]+_' + re.escape(tail) + r'$', row[0])
        })
        if candidates:
            return candidates[:1]
    # Pedestrian overlay meshes share template-level materials rather than
    # per-part materials. Their numbered common_a_XX variant selects the
    # corresponding comXX shadow material; hair-shadow overlays use the one
    # shared hair-shadow material.
    lowered = stem.lower()
    if '_eyeshadow_' in lowered:
        match = re.search(r'_a_(\d+)$', lowered)
        if match:
            shared = 'M_npc_common_shared_eyeshadow_com' + match.group(1)
            if any(row[2] == 'Material' and row[0] == shared for row in rows):
                return [shared]
    if '_hs_' in lowered:
        shared = 'M_npc_common_shared_hairshadow_com01'
        if any(row[2] == 'Material' and row[0] == shared for row in rows):
            return [shared]
    # Accessory lenses use the transparent companion material (`..._t_01`)
    # rather than a second opaque numbered material.
    numbered = re.match(r'^(M_.+?)(?:_(\d+))?$', exact)
    if numbered:
        prefix = numbered.group(1) + '_t_'
        transparent = sorted(row[0] for row in rows if row[2] == 'Material' and row[0].startswith(prefix))
        if transparent:
            return transparent[:1]
    raise ValueError(f'Cannot infer default material for NPC mesh {mesh_name}')


def _mono_record(rows, object_name: str, marker: str):
    matches = [row for row in rows if row[2] == 'MonoBehaviour' and row[0] == object_name]
    if not matches:
        matches = [row for row in rows if row[2] == 'MonoBehaviour' and object_name in row[1].lower()]
    if marker:
        narrowed = [row for row in matches if marker in row[1].lower()]
        if narrowed:
            matches = narrowed
    if len(matches) != 1:
        raise ValueError(f'Expected one NPC data asset {object_name}, found {len(matches)}')
    return matches[0]


def _extract(entries: list[dict], destination: Path, tool: Path, game: Path, workspace: Path, scratch: Path) -> None:
    from studio.core.endfield_exporter import endfield_exporter, extract_entries
    exporter = endfield_exporter(tool.parent, game, workspace)
    extract_entries(exporter, entries, destination)


def _effmesh_bone_table(path: Path) -> dict[str, str]:
    """Read the hash→renderer-path palette from an EFFMESH v6/v7 payload."""
    raw = path.read_bytes()
    if not raw.startswith(b'EFFMESH\0'):
        raise ValueError(f'not an EFFMESH payload: {path}')
    stream = io.BytesIO(unwrap_effmesh_bytes(raw))

    def varint() -> int:
        shift = 0
        value = 0
        while True:
            chunk = stream.read(1)
            if not chunk:
                raise EOFError('truncated EFFMESH varint')
            byte = chunk[0]
            value |= (byte & 0x7f) << shift
            if byte < 0x80:
                return value
            shift += 7

    def text() -> str:
        return stream.read(varint()).decode('utf-8', 'replace')

    stream.seek(12)  # magic + version
    text()
    text()
    text()
    stream.read(4)  # vertex count
    for _ in range(12):
        count = struct.unpack('<i', stream.read(4))[0]
        stream.seek(count * 4, 1)
    count = struct.unpack('<i', stream.read(4))[0]
    stream.seek(count * 4, 1)
    count = struct.unpack('<i', stream.read(4))[0]
    stream.seek(count * 24, 1)
    count = struct.unpack('<i', stream.read(4))[0]
    stream.seek(count * 32, 1)
    count = struct.unpack('<i', stream.read(4))[0]
    stream.seek(count * 64, 1)
    hash_count = struct.unpack('<i', stream.read(4))[0]
    hashes = [struct.unpack('<I', stream.read(4))[0] for _ in range(hash_count)]
    path_count = struct.unpack('<i', stream.read(4))[0]
    paths = [text() for _ in range(path_count)]
    return {str(hashes[i]): paths[i] for i in range(min(len(hashes), len(paths))) if paths[i]}


def _variant_prefab(rows, part_name: str, token: str) -> str | None:
    """Find the generated variant prefab that shares one avatar part stem."""
    stem = part_name.lower()
    containers = sorted({
        row[1] for row in rows
        if row[2] == 'GameObject' and row[1].lower().endswith('/' + stem + '_variant.prefab')
    })
    if token:
        narrowed = [path for path in containers if token in path.lower()]
        if narrowed:
            containers = narrowed
    return containers[0] if containers else None


def _normalise_donor_path(path: str) -> str:
    head = 'Root/Bip001/Bip001_Pelvis/Bip001_Spine/Bip001_Spine1/Bip001_Spine2/Bip001_Neck/Bip001_Head'
    if path == 'Bip001_Head':
        return head
    if path.startswith('Bip001_Head/'):
        return head + '/' + path.split('/', 1)[1]
    return path


def _export_donor_bone_map(rows, part_names: list[str], tokens: dict[str, str], tool: Path,
                           game: Path, workspace: Path, scratch: Path) -> dict[str, str]:
    """Recover facial/appendage joint paths from generated variant prefabs.

    AvatarMesh tables store only hashes.  Generated variant prefabs contain the
    same mesh objects with live SkinnedMeshRenderer bone references, making them
    the authoritative donor for joints absent from the base template.
    """
    out: dict[str, str] = {}
    exported: set[str] = set()
    for part in part_names:
        prefab = _variant_prefab(rows, part.lower(), tokens.get(part, ''))
        if not prefab or prefab in exported:
            continue
        exported.add(prefab)
        destination = scratch / ('donor-' + str(len(exported)))
        from studio.core.endfield_exporter import endfield_exporter
        exporter = endfield_exporter(tool.parent, game, workspace)
        package = destination / Path(prefab).with_suffix('.eff')
        exporter.export_prefab_package(prefab, package)
        for mesh in (package / 'meshes').glob('*_lod0.mesh'):
            for key, value in _effmesh_bone_table(mesh).items():
                out.setdefault(key, _normalise_donor_path(value))
    return out


_PROFESSION_LABELS = {
    'bodyguard': ('TGCC Security Guard', '商会保镖'),
    'dajiang': ('Stockader', '寨民'),
    'efengineer': ('Endfield Engineer', '终末地工程师'),
    'efpilot': ('Endfield Pilot', '终末地飞行员'),
    'efpolice': ('Endfield Security', '终末地安保员'),
    'efscholar': ('Endfield Staff', '终末地工作人员'),
    'efstaff': ('Endfield Staff', '终末地工作人员'),
    'hsengineer': ('HAS Tianshi', '宏科院天师'),
    'hsfarmer': ('HAS Farmer', '宏科院职农'),
    'hspolice': ('Wuling Watchguard', '巡卫'),
    'hsstudent': ('HAS Student', '宏科院学生'),
    'hsswat': ('Yinglung', '应龙队员'),
    'hsteacher': ('HAS Tianshi', '宏科院天师'),
    'hsworker': ('HAS Resident', '宏科院居民'),
    'rfg': ('Refugee', '难民'),
    'riverbandits': ('Stockader', '寨民'),
    'shenjiaoe': ('Yinglung', '应龙队员'),
    'staff': ('Liino Fan', '梨诺粉丝'),
    'swat': ('Endfield Security', '终末地安保员'),
    'tgccsales': ('TGCC Salesman', '商会商人'),
    'unionminer': ('UWST Crew Mate', '工团成员'),
    'unionscholar': ('UWST Crew Mate', '工团成员'),
    'wuduanxue': ('Yinglung', '应龙队员'),
}
_NPC_FAMILIES = ('gentleman', 'grandpa', 'grandma', 'grand', 'strongm', 'fattym', 'strong', 'lady', 'girl', 'boy', 'kids', 'kidm', 'kidf', 'kid')


def _profession_root(npc_id: str) -> str:
    rest = npc_id.removeprefix('npc_').removeprefix('tpl_')
    for family in _NPC_FAMILIES:
        prefix = family + '_'
        if rest.startswith(prefix):
            rest = rest[len(prefix):]
            break
    root = rest.split('_', 1)[0].lower()
    # Some pedestrian families encode sex as a terminal m/f on the profession
    # token (hsfarmerm, rfgf, ...).  Normalize only when the stripped root is a
    # known profession, preserving ids such as strongm that are family names.
    if len(root) > 1 and root[-1] in 'mf' and root[:-1] in _PROFESSION_LABELS:
        root = root[:-1]
    return root


def generic_npc_display_name(npc_id: str, language: str = 'zh', sequence: int | None = None) -> str:
    if '_shiying' in npc_id.lower():
        labels = ('Blightshade', '蚀影')
    else:
        labels = _PROFESSION_LABELS.get(_profession_root(npc_id), (npc_id, npc_id))
    base = labels[0] if language.startswith('en') else labels[1]
    return f'{base} ({sequence})' if sequence is not None else base


def npc_prefab_manifest(root: Path, configured_game: str | None) -> set[str]:
    """List locally available NPC PrefabInfo JSON names, with a small work cache."""
    cache = root / 'work' / 'viewer-previews' / 'npc-prefab-manifest-cache.json'
    try:
        from studio.deps.resolver import DependencyResolver
        resolver = DependencyResolver(root, interactive=False, allow_download=False)
        def log_dependency_resolution(message: str) -> None:
            try:
                print(message, file=sys.stderr, flush=True)
            except OSError:
                pass
        resolver.log = log_dependency_resolution
        game_path = Path(resolver.resolve_game_dir(configured=configured_game))
        game = str(game_path)
    except (OSError, RuntimeError, ValueError):
        return set()
    if cache.is_file():
        try:
            payload = json.loads(cache.read_text(encoding='utf-8'))
            if payload.get('game') == game and isinstance(payload.get('files'), list):
                return set(payload['files'])
        except (OSError, ValueError, TypeError):
            pass
    try:
        tool = Path(resolver.resolve_animestudio())
        workspace = resolve_deps_dir(root) / 'animestudio-workspace'
        with TemporaryDirectory() as temporary:
            scratch = Path(temporary)
            target = scratch / 'manifest'
            _extract([{'kind': 'VfsFile', 'vfsPath': 'Json/NPC/PrefabInfo/manifest.json', 'output': 'manifest.json'}],
                     target, tool, game_path, workspace, scratch)
            payload = json.loads((target / 'manifest.json').read_text(encoding='utf-8-sig'))
            lines = payload.get('files') or []
    except Exception as exc:  # noqa: BLE001 - Broad catch: isolate optional VFS manifest probe
        try:
            cache.parent.mkdir(parents=True, exist_ok=True)
            (cache.parent / 'npc-prefab-manifest-error.log').write_text(repr(exc), encoding='utf-8')
        except OSError:
            pass
        return set()
    files = sorted('Json/NPC/PrefabInfo/' + str(line).strip() for line in lines if str(line).strip())
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps({'game': game, 'files': files}, ensure_ascii=False, indent=2), encoding='utf-8')
    return set(files)


def generic_npc_entries(root: Path, configured_game: str | None, language: str = 'zh') -> list[dict]:
    """Data-driven pedestrian NPC catalog entries in the official presentation order."""
    files = npc_prefab_manifest(root, configured_game)
    available = {
        Path(name).stem for name in files
        if name.startswith('Json/NPC/PrefabInfo/') and name.endswith('.json')
    }
    ordered = sorted((npc_id for npc_id in available if npc_id in GENERIC_NPC_ORDER),
                     key=lambda npc_id: GENERIC_NPC_ORDER[npc_id])
    try:
        diag = root / 'work' / 'viewer-previews' / 'npc-catalog-diag.json'
        diag.parent.mkdir(parents=True, exist_ok=True)
        diag.write_text(json.dumps({'files': len(files), 'available': len(available), 'ordered': len(ordered),
                                    'game': configured_game}, ensure_ascii=False), encoding='utf-8')
    except OSError:
        pass
    counters: dict[str, int] = {}
    out: list[dict] = []
    for npc_id in ordered:
        key = generic_npc_display_name(npc_id, 'en')
        counters[key] = counters.get(key, 0) + 1
        sequence = counters[key]
        out.append({
            'source': 'official',
            'category': 'generic',
            'name': npc_id,
            'charDisplay': generic_npc_display_name(npc_id, language, sequence),
            'catalogOrder': GENERIC_NPC_ORDER[npc_id],
            'active': False,
            'path': '',
            'npcAssembly': npc_id,
            'preview': None,
        })
    return out


def export_npc(directory: Path, npc_id: str, tool: Path, game: Path, workspace: Path) -> None:
    """Build one assembled NPC package entirely from local game/runtime data."""
    if os.name != 'nt':
        raise RuntimeError(
            'NPC viewer package export requires Windows (pythonnet + the AnimeStudio .NET '
            'assemblies); character prefab export still works on Linux through Wine'
        )
    directory.mkdir(parents=True, exist_ok=True)
    index = workspace / 'index/endfield_assets.eidx'
    rows = _npc_index_rows(index)
    with TemporaryDirectory() as temporary, index.open('rb') as stream, mmap.mmap(
        stream.fileno(), 0, access=mmap.ACCESS_READ
    ) as data:
        scratch = Path(temporary)
        config_rel = f'Json/NPC/PrefabInfo/{npc_id}.json'
        initial = [dict(kind='VfsFile', vfsPath=config_rel, output='config.json')]
        kind = npc_id.split('_')[1] if npc_id.startswith('npc_') and len(npc_id.split('_')) > 1 else ''
        # The template kind is the avatar family segment used by data names (for example girl).
        family = npc_id.split('_')[1] if npc_id.startswith('npc_') else 'girl'
        # PrefabInfo itself is authoritative.  Extract it first, then resolve data rows.
        _extract(initial, scratch, tool, game, workspace, scratch)
        config = json.loads((scratch / 'config.json').read_text(encoding='utf-8-sig'))
        family = str(config.get('avatarMeshName') or '').rstrip('/').split('/')[-1].lower() or family
        avatar_name = f'data_npc_avatarmesh_{family}'
        template_name = f'data_npc_avatartemplet_{family}'
        data_rows = [
            _mono_record(rows, avatar_name, '/avatarmesh/'),
            _mono_record(rows, template_name, '/avatartemplet/'),
        ]
        accessory_names = [row.get('name') for row in config.get('accessories') or [] if row.get('name') and not row.get('bIsHidden')]
        accessory_rows = [_mono_record(rows, name, '/accessory/') for name in accessory_names]
        requests = [
            dict(kind='MonoBehaviour', name=data_rows[0][0], bundle=data_rows[0][4], output='avatar.json'),
            dict(kind='MonoBehaviour', name=data_rows[1][0], bundle=data_rows[1][4], output='template.json'),
        ]
        for number, row in enumerate(accessory_rows):
            requests.append(dict(kind='MonoBehaviour', name=row[0], bundle=row[4], output=f'accessory{number}.json'))
        _extract(requests, scratch, tool, game, workspace, scratch)
        avatar = json.loads((scratch / 'avatar.json').read_text(encoding='utf-8-sig'))
        template = json.loads((scratch / 'template.json').read_text(encoding='utf-8-sig'))
        accessories = [json.loads((scratch / f'accessory{i}.json').read_text(encoding='utf-8-sig')) for i in range(len(accessory_rows))]

        slots_by_name = {row.get('name'): row for row in avatar.get('avatarSlotMeshDatas') or []}
        tokens = _part_tokens(avatar)
        bone_map = _template_paths(template)
        part_names = [str(name) for name in config.get('partNameIdList') or []]
        bone_map.update(_export_donor_bone_map(rows, part_names, tokens, tool, game, workspace, scratch))
        # Accessory meshes carry their own small joint (for example glass_jnt).
        # Mount types are described by the avatar template; point helper nodes
        # are attachment markers, while the skinned accessory joint is authored
        # below the nearest real parent bone.  Inverse binds supply the exact
        # rest offset, so preserve that hierarchy instead of special-casing one
        # accessory name.
        mount_paths = {
            int(row.get('mountType') or 0): str(row.get('avatarBonePath') or '')
            for row in template.get('mountconfigs') or []
        }
        accessory_mounts = [int(row.get('mountPoint') or 0) for row in config.get('accessories') or []
                            if row.get('name') and not row.get('bIsHidden')]
        for accessory, mount_point in zip(accessories, accessory_mounts):
            mount_path = mount_paths.get(mount_point, '')
            if not mount_path:
                continue
            parent_path = mount_path
            leaf = mount_path.rsplit('/', 1)[-1]
            if leaf.endswith('_point') and '/' in mount_path:
                parent_path = mount_path.rsplit('/', 1)[0]
            parent_leaf = parent_path.rsplit('/', 1)[-1]
            for meshes in (accessory.get('meshAssets') or {}).values():
                if not isinstance(meshes, list):
                    continue
                for row in meshes:
                    root_bone = str(row.get('rootBoneName') or '')
                    if not root_bone:
                        continue
                    relative = parent_leaf + '/' + root_bone
                    bone_map[str(zlib.crc32(relative.encode('utf-8')))] = parent_path + '/' + root_bone
        bone_entries = [dict(hash=key, path=path) for key, path in bone_map.items()]

        render_codes = {
            str(render): code for render, code in zip(config.get('renders') or [], config.get('materialCodes') or [])
        }
        mesh_specs: list[tuple[dict, str, list[str]]] = []
        seen_meshes: set[str] = set()

        def add_mesh(row: dict, token: str, override_code: int | None, part_name: str = '') -> None:
            mesh_name = row['meshName']
            if mesh_name in seen_meshes or not mesh_name.endswith('_lod0'):
                return
            seen_meshes.add(mesh_name)
            record = _mesh_record(rows, mesh_name, token, str(part_name))
            if override_code is not None:
                material_names = [_material_name_by_code(rows, override_code)]
            else:
                material_names = _default_material_names(rows, mesh_name)
            mesh_specs.append((dict(kind='Mesh', pathId=str(record[3]), source=record[1], bundle=record[4],
                                    output=f'meshes/{mesh_name}.mesh', boneMap=bone_entries), mesh_name, material_names))

        for part_name in part_names:
            slot = slots_by_name.get(part_name)
            if not slot:
                raise ValueError(f'{npc_id} references missing NPC part {part_name}')
            token = tokens.get(str(part_name), '')
            for row in slot.get('partSubMeshsLOD0') or []:
                mesh_base = row['meshName'][:-5] if row['meshName'].endswith('_lod0') else row['meshName']
                add_mesh(row, token, render_codes.get(mesh_base), part_name)

        for accessory in accessories:
            for row in (accessory.get('meshAssets') or {}).get('partSubMeshsLOD0') or []:
                add_mesh(row, '', None)

        material_requests: dict[str, dict] = {}
        mesh_extract_requests = []
        renderers = []
        for request, mesh_name, material_names in mesh_specs:
            mesh_extract_requests.append(request)
            slots = []
            for material_name in material_names:
                material = _material_record(rows, material_name)
                key = f'mat_{material[3]}'
                slots.append(key)
                material_requests[key] = dict(kind='Material', name=material[0], pathId=str(material[3]), bundle=material[4], output=key + '.json')
            renderers.append((request['output'], slots))
        _extract(list(material_requests.values()), scratch, tool, game, workspace, scratch)

        # Resolve texture objects referenced by the extracted materials.  The
        # object path ID is unique in the AnimeStudio index for these NPC assets.
        textures: dict[str, str] = {}
        materials: dict[str, tuple[dict, dict[str, str]]] = {}
        binary_requests = list(mesh_extract_requests)
        texture_slots_wanted = {
            '_BaseColorMap', '_BaseMap', '_NormalMap', '_BumpMap', '_EmissiveMap', '_EmissionMap',
            '_MROMap', '_MetallicGlossMap', '_DiffRampMap', '_SpecRampMap', '_SDFLightmap',
            '_SDFMask', '_LineMap', '_MatcapTex', '_ShadowLutTex', '_HighlightMap', '_OutlineMask',
        }
        for key, request in material_requests.items():
            material = json.loads((scratch / request['output']).read_text(encoding='utf-8-sig'))
            slots: dict[str, str] = {}
            for slot, env in (material.get('m_SavedProperties') or {}).get('m_TexEnvs', {}).items():
                pid = (env.get('m_Texture') or {}).get('m_PathID') or 0
                if not pid or slot not in texture_slots_wanted:
                    continue
                texture = f'tex_{pid}'
                slots[slot] = texture
                if texture not in textures:
                    asset = resolve_renderer_asset(data, 'Texture2D', pid)
                    textures[texture] = f'textures/{texture}.png'
                    binary_requests.append(dict(kind='Texture2D', pathId=str(pid), source=asset.path,
                                                bundle=asset.bundle, output=textures[texture]))
            materials[key] = (material, slots)
        _extract(binary_requests, directory, tool, game, workspace, scratch)
        config_ref = type('NpcReference', (), {'path': f'vfs:{config_rel}'})()
        write_facility_package(directory, config_ref, npc_id, renderers, materials, textures)


def export_package(root: Path, npc_id: str, configured_game: str | None) -> Path:
    """Export or reuse one assembled NPC viewer package."""
    digest = hashlib.sha256(('npc-assembly:' + npc_id).encode()).hexdigest()[:20]
    target = root / 'work' / 'viewer-official' / digest / (npc_id + '.eff')
    if (target / 'mod.ini').is_file():
        return target
    from studio.deps.resolver import DependencyResolver
    resolver = DependencyResolver(root, interactive=False, allow_download=False)

    def log_dependency_resolution(message: str) -> None:
        try:
            print(message, file=sys.stderr, flush=True)
        except OSError:
            pass

    resolver.log = log_dependency_resolution
    exe = Path(resolver.resolve_animestudio())
    game = Path(resolver.resolve_game_dir(configured=configured_game))
    workspace = resolve_deps_dir(root) / 'animestudio-workspace'
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target.parent) as publish:
        ready = Path(publish) / 'package'
        export_npc(ready, npc_id, exe, game, workspace)
        ready.rename(target)
    return target
