"""EFF Format 3 package inspector, EFFMAT kind-2 patcher, and backup snapshot manager."""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import time
from pathlib import Path
from typing import Any

from studio.core.effres import (
    HEADER_SIZE,
    HEADER_STRUCT,
    KIND_MATERIAL,
    MAGIC_ENVELOPE,
    EffresError,
    read_material_resource,
    read_mesh_resource_meta,
)
from studio.pipeline.efmi.ini_parser import parse_ini

BACKUP_ROOT_DIR = '.studio-workshop-backup'
WORKSHOP_STATE_FILE = '.studio-workshop-state.json'

EFFMAT_ALLOWED_KINDS = frozenset({
    'format',
    'float',
    'int',
    'value4',
    'color',
    'texture',
    'texture_scale',
    'texture_offset',
    'keyword',
    'remove',
    'tag',
    'render_queue',
    'source',
    'shader',
})


def _resolve_mod_ini(pkg_dir: Path) -> Path:
    ini = pkg_dir / 'mod.ini'
    if ini.is_file():
        return ini
    off = pkg_dir / 'mod.ini.off'
    if off.is_file():
        return off
    return ini


def _parse_effmat_entries(text: str) -> dict[str, Any]:
    """Parse EFFMAT key=value edits into structured buckets."""
    floats: dict[str, float] = {}
    colors: dict[str, list[float]] = {}
    keywords: dict[str, bool] = {}
    textures: dict[str, str] = {}
    texture_scales: dict[str, list[float]] = {}
    texture_offsets: dict[str, list[float]] = {}
    tags: dict[str, str] = {}
    raw_edits: dict[str, str] = {}
    render_queue: int | None = None

    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith((';', '#')) or '=' not in line:
            continue
        key, val = line.split('=', 1)
        key = key.strip()
        val = val.strip()
        if key == 'format':
            continue
        raw_edits[key] = val
        if key.startswith('float.') or key.startswith('int.'):
            prop = key.split('.', 1)[1]
            try:
                floats[prop] = float(val)
            except ValueError:
                pass
        elif key.startswith('color.') or key.startswith('value4.'):
            prop = key.split('.', 1)[1]
            nums = [x.strip() for x in val.split(',') if x.strip()]
            try:
                parsed = [float(x) for x in nums[:4]]
                if len(parsed) == 3:
                    parsed.append(1.0)
                if len(parsed) == 4:
                    colors[prop] = parsed
            except ValueError:
                pass
        elif key.startswith('keyword.'):
            prop = key.split('.', 1)[1]
            keywords[prop] = val.lower() in ('1', 'true', 'yes', 'on')
        elif key.startswith('texture.'):
            textures[key.split('.', 1)[1]] = val
        elif key.startswith('texture_scale.'):
            try:
                texture_scales[key.split('.', 1)[1]] = [float(x) for x in val.split(',')[:2]]
            except ValueError:
                pass
        elif key.startswith('texture_offset.'):
            try:
                texture_offsets[key.split('.', 1)[1]] = [float(x) for x in val.split(',')[:2]]
            except ValueError:
                pass
        elif key.startswith('tag.'):
            tags[key.split('.', 1)[1]] = val
        elif key == 'render_queue':
            try:
                render_queue = int(float(val))
            except ValueError:
                pass

    return {
        'floats': floats,
        'colors': colors,
        'keywords': keywords,
        'textures': textures,
        'textureScales': texture_scales,
        'textureOffsets': texture_offsets,
        'tags': tags,
        'renderQueue': render_queue,
        'rawEdits': raw_edits,
    }


def patch_effmat_bytes(original_bytes: bytes, edits: dict[str, str | None]) -> bytes:
    """Apply validated ``EFFMAT`` key=value edits while preserving any Format 3 envelope."""
    for key in edits:
        prefix = key.split('.', 1)[0]
        if prefix not in EFFMAT_ALLOWED_KINDS:
            raise ValueError(f'Unsupported EFFMAT edit key: {key!r}')

    if original_bytes.startswith(MAGIC_ENVELOPE) and len(original_bytes) >= HEADER_SIZE:
        magic, version, kind, meta_len, payload_len, digest = HEADER_STRUCT.unpack_from(original_bytes, 0)
        if magic != MAGIC_ENVELOPE or version != 3 or kind != KIND_MATERIAL:
            raise EffresError(f'Invalid kind=2 material envelope (kind={kind})')
        meta = original_bytes[HEADER_SIZE:HEADER_SIZE + meta_len]
        payload = original_bytes[HEADER_SIZE + meta_len:HEADER_SIZE + meta_len + payload_len]
        new_payload = _patch_effmat_text(payload.decode('utf-8-sig', 'strict'), edits).encode('utf-8')
        new_header = HEADER_STRUCT.pack(
            MAGIC_ENVELOPE, 3, KIND_MATERIAL, len(meta), len(new_payload), hashlib.sha256(meta).digest()
        )
        return new_header + meta + new_payload

    text = original_bytes.decode('utf-8-sig', 'replace')
    return _patch_effmat_text(text, edits).encode('utf-8')


def _patch_effmat_text(text: str, edits: dict[str, str | None]) -> str:
    lines = text.splitlines()
    if not any(ln.strip() == 'format=EFFMAT' for ln in lines):
        lines.insert(0, 'format=EFFMAT')
    remaining = dict(edits)
    out: list[str] = []
    for raw in lines:
        stripped = raw.strip()
        if stripped and not stripped.startswith((';', '#')) and '=' in stripped:
            key = stripped.split('=', 1)[0].strip()
            if key in remaining:
                val = remaining.pop(key)
                if val is not None:
                    out.append(f'{key}={val}')
                continue
        out.append(raw)
    # Append newly added keys before any embedded Unity JSON comment block if present.
    insert_idx = len(out)
    for idx, raw in enumerate(out):
        if 'EFF_MATERIAL_IMPORT' in raw:
            insert_idx = idx
            break
    added_lines = [f'{k}={v}' for k, v in remaining.items() if v is not None]
    out[insert_idx:insert_idx] = added_lines
    return '\n'.join(out) + '\n'


def clone_effmat_resource(src_path: Path, dst_path: Path, edits: dict[str, str | None]) -> None:
    """Clone an ``EFFMAT`` `.effres` or `.mat` file with patched edits."""
    raw = src_path.read_bytes()
    patched = patch_effmat_bytes(raw, edits)
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    dst_path.write_bytes(patched)


def inspect_workshop_package(pkg_dir: str | Path) -> dict[str, Any]:
    """Inspect an EFF Format 3 package for the visual Workshop editor."""
    root = Path(pkg_dir).resolve()
    ini_path = _resolve_mod_ini(root)
    if not ini_path.is_file():
        raise FileNotFoundError(f'No mod.ini found in {root}')

    _pre, sections = parse_ini(ini_path)
    sec_map = {sec.name: sec for sec in sections}
    mod_sec = sec_map.get('Mod')
    mod_kv = mod_sec.kv if mod_sec else {}

    mod_id = str(mod_kv.get('id') or root.name).strip()
    mod_name = str(mod_kv.get('name') or mod_id).strip()
    mod_type = str(mod_kv.get('type') or '').strip()
    try:
        script_version = int(str(mod_kv.get('script_version') or '0').strip() or 0)
    except ValueError:
        script_version = 0

    # Textures
    textures: dict[str, dict[str, Any]] = {}
    for sec in sections:
        if not sec.name.startswith('Texture'):
            continue
        dds = str(sec.kv.get('dds') or sec.kv.get('path') or '').replace('\\', '/').strip()
        linear = str(sec.kv.get('linear') or '').strip().lower() in ('1', 'true', 'yes')
        tex_file = (root / dds) if dds else None
        textures[sec.name] = {
            'id': sec.name,
            'path': dds,
            'linear': linear,
            'source': str(sec.kv.get('source') or '').strip(),
            'exists': bool(tex_file and tex_file.is_file()),
            'sizeBytes': tex_file.stat().st_size if (tex_file and tex_file.is_file()) else 0,
        }

    # Materials
    materials: dict[str, dict[str, Any]] = {}
    for sec in sections:
        if not sec.name.startswith('Material'):
            continue
        rel = str(sec.kv.get('path') or sec.kv.get('effres') or sec.kv.get('file') or '').replace('\\', '/').strip()
        mat_path = (root / rel) if rel else None
        parsed_mat: dict[str, Any] = {
            'floats': {}, 'colors': {}, 'keywords': {}, 'textures': {},
            'textureScales': {}, 'textureOffsets': {}, 'tags': {}, 'renderQueue': None, 'rawEdits': {},
        }
        if mat_path and mat_path.is_file():
            try:
                meta = read_material_resource(mat_path, include_payload=True)
                parsed_mat = _parse_effmat_entries(meta.effmat_text)
            except (OSError, EffresError, ValueError):
                pass
        materials[sec.name] = {
            'id': sec.name,
            'path': rel,
            'source': str(sec.kv.get('source') or '').strip(),
            'sourceAsset': str(sec.kv.get('source_asset') or '').strip(),
            **parsed_mat,
        }

    # Meshes & bone discovery
    meshes: dict[str, dict[str, Any]] = {}
    bone_set: set[str] = set()
    for sec in sections:
        if not sec.name.startswith('Mesh'):
            continue
        rel = str(sec.kv.get('path') or sec.kv.get('effres') or sec.kv.get('file') or '').replace('\\', '/').strip()
        mesh_path = (root / rel) if rel else None
        verts = 0
        tris = 0
        bone_paths: list[str] = []
        shape_names: list[str] = []
        if mesh_path and mesh_path.is_file():
            try:
                meta = read_mesh_resource_meta(mesh_path)
                verts = meta.vertex_count
                tris = meta.index_count // 3
                bone_paths = list(meta.bone_paths)
                shape_names = list(meta.shape_names)
                bone_set.update(bone_paths)
            except (OSError, EffresError, ValueError):
                pass
        meshes[sec.name] = {
            'id': sec.name,
            'path': rel,
            'vertices': verts,
            'triangles': tris,
            'boneCount': len(bone_paths),
            'shapeNames': shape_names,
        }

    # Replace sections -> map part -> target.asset, replace section, and LOD level
    part_to_replace: dict[str, dict[str, Any]] = {}
    replaces: list[dict[str, Any]] = []
    for sec in sections:
        if not sec.name.startswith('Replace'):
            continue
        target_asset = str(
            sec.kv.get('target.asset')
            or sec.kv.get('target_asset')
            or sec.kv.get('asset')
            or ''
        ).strip()
        raw_parts = str(sec.kv.get('parts') or '')
        part_ids = [p.strip() for p in re.split(r'[\s,]+', raw_parts) if p.strip()]
        lod_match = re.search(r'(?<![a-z0-9])lod(\d+)(?![a-z0-9])', target_asset, re.IGNORECASE)
        lod_level = int(lod_match.group(1)) if lod_match else 0
        replaces.append({
            'id': sec.name,
            'targetAsset': target_asset,
            'lodLevel': lod_level,
            'parts': part_ids,
        })
        for pid in part_ids:
            norm_pid = pid if pid.startswith('Part') else f'Part{pid}'
            info_entry = {
                'replaceId': sec.name,
                'targetAsset': target_asset,
                'lodLevel': lod_level,
            }
            part_to_replace.setdefault(pid, info_entry)
            part_to_replace.setdefault(norm_pid, info_entry)

    # Parts
    parts: list[dict[str, Any]] = []
    for sec in sections:
        if not sec.name.startswith('Part'):
            continue
        mesh_id = str(sec.kv.get('mesh') or '').strip()
        mat_id = str(sec.kv.get('material') or sec.kv.get('materials') or '').strip()
        if ',' in mat_id:
            mat_id = mat_id.split(',', 1)[0].strip()
        visible_expr = str(sec.kv.get('visible') or '').strip()
        scene_name = sec.name[4:] if sec.name.startswith('Part') and len(sec.name) > 4 else sec.name
        rep_info = part_to_replace.get(sec.name) or part_to_replace.get(scene_name) or {}
        mesh_info = meshes.get(mesh_id, {})
        mat_info = materials.get(mat_id, {})
        target_asset = str(rep_info.get('targetAsset') or '')
        lod_level = int(rep_info.get('lodLevel') or 0)
        if lod_level == 0:
            lm = re.search(r'(?<![a-z0-9])lod([1-9]\d*)(?![a-z0-9])', sec.name, re.IGNORECASE)
            if lm:
                lod_level = int(lm.group(1))
        # Build readable slot label from target_asset or materialId
        slot_src = target_asset or mat_info.get('sourceAsset') or mat_id
        slot_m = re.search(r'(body|cloth|hairt?|face|eyebrow|eyeshadow|iris|eye|weapon|wpn|acc|skirt|dress|shoe|sock|hat|wing|tail|vfx)(?:_\d+)?', slot_src, re.IGNORECASE)
        display_label = slot_m.group(0) if slot_m else (target_asset or scene_name)
        parts.append({
            'id': sec.name,
            'sceneName': scene_name,
            'displayLabel': display_label,
            'meshId': mesh_id,
            'meshPath': mesh_info.get('path', ''),
            'materialId': mat_id,
            'materialPath': mat_info.get('path', ''),
            'replaceId': str(rep_info.get('replaceId') or ''),
            'targetAsset': target_asset,
            'lodLevel': lod_level,
            'visibleExpr': visible_expr,
            'vertices': mesh_info.get('vertices', 0),
            'triangles': mesh_info.get('triangles', 0),
            'shapeNames': mesh_info.get('shapeNames', []),
        })
    # Sort: LOD0 first, then largest triangle count first so main visible parts appear on top
    parts.sort(key=lambda p: (p['lodLevel'], -p['triangles'], p['id']))

    # Keys & switches & parameters
    keys: list[dict[str, Any]] = []
    for sec in sections:
        if not sec.name.startswith('Key'):
            continue
        keys.append({
            'id': sec.name,
            'key': str(sec.kv.get('key') or '').strip(),
            'variable': str(sec.kv.get('variable') or '').strip(),
            'type': str(sec.kv.get('type') or 'cycle').strip(),
            'values': str(sec.kv.get('values') or '').strip(),
            'label': str(sec.kv.get('label') or '').strip(),
            'group': str(sec.kv.get('group') or '').strip(),
        })

    parameters: list[dict[str, Any]] = []
    for sec in sections:
        if not sec.name.startswith('Parameter'):
            continue
        parameters.append({
            'id': sec.name,
            'variable': str(sec.kv.get('variable') or '').strip(),
            'type': str(sec.kv.get('type') or 'float').strip(),
            'default': str(sec.kv.get('default') or '0').strip(),
            'min': str(sec.kv.get('min') or '').strip(),
            'max': str(sec.kv.get('max') or '').strip(),
            'label': str(sec.kv.get('label') or sec.name).strip(),
            'group': str(sec.kv.get('group') or '').strip(),
            'public': str(sec.kv.get('public') or 'true').strip().lower() in ('1', 'true', 'yes'),
            'uiType': str(sec.kv.get('ui.type') or '').strip(),
        })

    # Existing workshop saved state if any; otherwise reverse-import existing mod.ini effects
    saved_spec: dict[str, Any] | None = None
    imported_from_ini = False
    state_file = root / WORKSHOP_STATE_FILE
    if state_file.is_file():
        try:
            loaded = json.loads(state_file.read_text(encoding='utf-8'))
            if isinstance(loaded, dict):
                saved_spec = loaded
        except (OSError, ValueError):
            saved_spec = None
    if saved_spec is None:
        from studio.workshop.importer import import_existing_effects_from_ini
        imported = import_existing_effects_from_ini(sections, parts)
        if imported is not None:
            saved_spec = imported
            imported_from_ini = True

    # Bones sorted (leaf name + full path)
    bones = sorted(bone_set)

    # Detect existing rules/interacts/springs/audio/transitions/cloth counts
    existing_counts = {
        'rules': sum(1 for s in sections if s.name.startswith('Rule')),
        'interacts': sum(1 for s in sections if s.name.startswith('Interact')),
        'springs': sum(1 for s in sections if s.name.startswith('Spring')),
        'transitions': sum(1 for s in sections if s.name.startswith('Transition')),
        'clothProfiles': sum(1 for s in sections if s.name.startswith('ClothProfile')),
        'colliders': sum(1 for s in sections if s.name.startswith('Collider')),
        'audios': sum(1 for s in sections if s.name.startswith('Audio')),
        'animations': sum(1 for s in sections if s.name.startswith('Animation')),
    }

    return {
        'packageDir': str(root),
        'iniPath': str(ini_path),
        'modId': mod_id,
        'modName': mod_name,
        'modType': mod_type,
        'scriptVersion': script_version,
        'parts': parts,
        'materials': list(materials.values()),
        'textures': list(textures.values()),
        'replaces': replaces,
        'keys': keys,
        'parameters': parameters,
        'bones': bones,
        'existingCounts': existing_counts,
        'savedSpec': saved_spec,
        'importedFromIni': imported_from_ini,
        'backups': list_backup_snapshots(root),
    }


def create_backup_snapshot(
    pkg_dir: Path,
    label: str,
    rel_paths: list[str],
) -> dict[str, Any]:
    """Copy existing files into ``.studio-workshop-backup/<snap_id>/`` before mutating."""
    root = Path(pkg_dir).resolve()
    snap_id = time.strftime('%Y%m%d-%H%M%S') + f'-{int(time.time() * 1000) % 1000:03d}'
    snap_dir = root / BACKUP_ROOT_DIR / snap_id
    snap_dir.mkdir(parents=True, exist_ok=True)
    saved_files: list[str] = []
    created_files: list[str] = []
    seen: set[str] = set()
    for rel in rel_paths:
        norm = rel.replace('\\', '/').lstrip('/')
        if not norm or norm in seen:
            continue
        seen.add(norm)
        src = root / norm
        if src.is_file():
            dst = snap_dir / norm
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            saved_files.append(norm)
        else:
            created_files.append(norm)
    meta = {
        'id': snap_id,
        'label': label or 'Workshop save',
        'createdAt': time.time(),
        'savedFiles': saved_files,
        'createdFiles': created_files,
    }
    (snap_dir / 'manifest.json').write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding='utf-8'
    )
    return meta


def list_backup_snapshots(pkg_dir: str | Path) -> list[dict[str, Any]]:
    root = Path(pkg_dir).resolve()
    broot = root / BACKUP_ROOT_DIR
    if not broot.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for entry in sorted(broot.iterdir(), reverse=True):
        mf = entry / 'manifest.json'
        if not mf.is_file():
            continue
        try:
            data = json.loads(mf.read_text(encoding='utf-8'))
            if isinstance(data, dict):
                out.append(data)
        except (OSError, ValueError):
            continue
    return out[:25]


def restore_backup_snapshot(pkg_dir: str | Path, snapshot_id: str) -> dict[str, Any]:
    root = Path(pkg_dir).resolve()
    snap_dir = root / BACKUP_ROOT_DIR / snapshot_id
    mf = snap_dir / 'manifest.json'
    if not mf.is_file():
        raise FileNotFoundError(f'Backup snapshot not found: {snapshot_id}')
    meta = json.loads(mf.read_text(encoding='utf-8'))
    restored = 0
    removed = 0
    for rel in meta.get('savedFiles') or []:
        src = snap_dir / rel
        if src.is_file():
            dst = root / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            restored += 1
    for rel in meta.get('createdFiles') or []:
        target = root / rel
        if target.is_file():
            target.unlink(missing_ok=True)
            removed += 1
    return {
        'snapshotId': snapshot_id,
        'restoredFiles': restored,
        'removedFiles': removed,
    }
