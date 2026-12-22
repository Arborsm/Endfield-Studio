"""Validate exported Format 3 bone_sources against EFMI merged-slot donors.

Run inside the fully attached conversion scene:
blender -b scene.blend -noaudio --python studio/pipeline/blender/audits/exported_bone_sources.py -- <slot_map> <package_dir> <out_json>
"""
from __future__ import annotations

import configparser
import json
import os
from pathlib import Path
import re
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[4]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from studio.paths import data_root as _data_root  # noqa: E402


def _deps_dir(fallback: Path) -> Path:
    try:
        from studio.paths import resolve_deps_dir

        return resolve_deps_dir(fallback)
    except (ImportError, OSError):
        return Path(fallback) / 'dependencies'


def _load_eiem_format() -> Any:
    try:
        from EFF_Blender import eiem_format

        return eiem_format
    except ImportError:
        candidates: list[Path] = []
        for env_key in ('EFF_ADDON_DIR', 'EFF_ADDON'):
            val = os.environ.get(env_key, '').strip()
            if val:
                p = Path(val)
                candidates.extend([p, p / 'EFF_Blender', p / 'addons' / 'EFF_Blender'])
        bus = os.environ.get('BLENDER_USER_SCRIPTS', '').strip()
        if bus:
            candidates.append(Path(bus) / 'addons' / 'EFF_Blender')
        candidates.extend([
            _deps_dir(_data_root()) / 'addon-scripts' / 'addons' / 'EFF_Blender',
            ROOT / 'addon-scripts' / 'addons' / 'EFF_Blender',
            ROOT / 'reference' / 'upstream' / 'EFF-blender',
        ])
        for cand in candidates:
            if (cand / 'eiem_format.py').is_file():
                resolved = str(cand.resolve())
                if resolved not in sys.path:
                    sys.path.insert(0, resolved)
                break
        import eiem_format

        return eiem_format


def json_prop(owner: Any, key: str, default: Any) -> Any:
    """Decode a JSON custom property on ``owner``, returning ``default`` on error."""
    try:
        return json.loads(owner.get(key, ''))
    except (TypeError, ValueError):
        return default


def norm_donor(value: Any) -> tuple[str, str, int]:
    """Normalize a 3-element bone-source donor tuple."""
    return (str(value[0]), str(value[1]), int(value[2]))


def norm_donors(values: Any) -> list[tuple[str, str, int]]:
    """Deduplicate and normalize valid 3-tuple bone-source donors."""
    donors: list[tuple[str, str, int]] = []
    for value in values or []:
        if isinstance(value, (list, tuple)) and len(value) == 3:
            donor = norm_donor(value)
            if donor[0] and donor[1] and donor[2] >= 0 and donor not in donors:
                donors.append(donor)
    return donors


def _find_official(bpy: Any, token: str) -> Any:
    lowered = token.lower()
    matches = [
        o
        for o in bpy.data.objects
        if o.type == 'MESH'
        and 'efmi_component' not in o
        and not o.get('efmi_conditional_passthrough')
        and '__ctex_' not in o.name
        and lowered in o.name.lower()
    ]
    if len(matches) != 1:
        raise RuntimeError(
            f'official token {token} candidates={[o.name for o in matches]}'
        )
    return matches[0]


def _part_ids(mesh_part_id: Any, name: str) -> list[str]:
    """Return every Part id the add-on can give object ``name``.

    ``mesh_part_id(name, slot, split)`` yields ``Mesh<id>``, ``Mesh<id>_mat``
    and ``Mesh<id>_matN`` (a further renderer material slot), shortening a
    long id to a 14-character stem plus a digest of the whole name.
    """
    seen: dict[str, None] = {}
    for slot, split in ((0, 1), (0, 2), (1, 2), (2, 3), (3, 4)):
        part_id = mesh_part_id(name, slot, split)
        seen[part_id] = None
        seen['Mesh_Part' + part_id.removeprefix('Mesh')] = None
    return list(seen)


def _section_by_part_id(
    mesh_part_id: Any, name: str, mesh_of_part: dict[str, str]
) -> str | None:
    """Find the exported Mesh section of object ``name`` by its Part id.

    The exporter derives the Part id with ``eiem_native_export.mesh_part_id``
    (one Part per object, or per renderer material slot); asking the add-on for
    that id keeps this lookup in step with the export.
    """
    for part_id in _part_ids(mesh_part_id, name):
        section = mesh_of_part.get(part_id.casefold())
        if section:
            return section
    return None


def slot_donor(off: Any, local_index: int) -> tuple[str, str, int] | None:
    """Resolve the canonical donor tuple for ``local_index`` on official mesh ``off``."""
    candidates = json_prop(off, 'eiem_bone_source_candidates_json', [])
    if isinstance(candidates, list) and 0 <= local_index < len(candidates):
        donors = norm_donors(candidates[local_index])
        if donors:
            return donors[0]
    sources = json_prop(off, 'eiem_bone_sources_json', [])
    if isinstance(sources, list) and 0 <= local_index < len(sources):
        donors = norm_donors([sources[local_index]])
        if donors:
            return donors[0]
    target_path = str(
        off.data.get('eiem_target_path', off.data.get('eiem_source', ''))
    )
    target_asset = str(
        off.data.get('eiem_target_asset', off.data.get('eiem_asset', off.name))
    )
    if target_path and target_asset:
        return (target_path, target_asset, int(local_index))
    return None


def main(argv: list[str] | None = None) -> int:
    """Audit exported Format 3 bone_sources against merged-slot donors."""
    import bpy

    eiem_format = _load_eiem_format()
    if argv is None:
        args = sys.argv[sys.argv.index('--') + 1 :] if '--' in sys.argv else []
    else:
        args = list(argv)
    if len(args) < 3:
        raise SystemExit(
            'usage: studio/pipeline/blender/audits/exported_bone_sources.py -- '
            '<slot_map> <package_dir> <out_json>'
        )
    slot_map_path = Path(args[0]).resolve()
    package = Path(args[1]).resolve()
    out = Path(args[2]).resolve()
    slot_map = json.loads(slot_map_path.read_text(encoding='utf-8'))
    components = {int(k): v for k, v in slot_map['components'].items()}
    donor_only = {
        int(k): v
        for k, v in (slot_map.get('donor_only_components') or {}).items()
    }
    all_slot_owners = {**donor_only, **components}

    slot_donors: dict[str, tuple[str, str, int]] = {}
    slot_owner: dict[str, int] = {}
    slot_collisions: list[dict[str, int]] = []
    for cid, entry in sorted(all_slot_owners.items()):
        off = _find_official(bpy, Path(entry['mesh']).stem)
        for slot, info in entry.get('slots', {}).items():
            gs = str(slot)
            if gs in slot_owner:
                slot_collisions.append({
                    'slot': int(slot),
                    'first_component': slot_owner[gs],
                    'second_component': cid,
                })
            slot_owner[gs] = cid
            donor = slot_donor(off, int(info.get('local_index', 0)))
            if donor:
                slot_donors[gs] = donor

    cp = configparser.ConfigParser(interpolation=None, delimiters=('=',))
    cp.optionxform = str  # type: ignore[assignment]
    cp.read(package / 'mod.ini', encoding='utf-8-sig')

    # Map normalized object tokens to exported Mesh sections (supporting both
    # legacy `Mesh_Part<name>` and readable `Mesh<name>` Format-3 IDs).
    mesh_sections_by_key: dict[str, str] = {}
    for sec in cp.sections():
        if sec.startswith('Mesh') and cp[sec].get('path'):
            stem = Path(cp[sec]['path']).stem
            mesh_sections_by_key[sec.casefold()] = sec
            mesh_sections_by_key[stem.casefold()] = sec
    mesh_of_part: dict[str, str] = {}
    for sec in cp.sections():
        mesh = cp[sec].get('mesh') if sec.startswith('Part') else None
        if mesh and cp.has_section(mesh):
            mesh_of_part[('Mesh' + sec[4:]).casefold()] = mesh
            mesh_of_part[('Mesh_Part' + sec[4:]).casefold()] = mesh

    try:
        from EFF_Blender.eiem_native_export import mesh_part_id
    except ImportError:
        mesh_part_id = None

    rows: list[dict[str, Any]] = []
    mismatches: list[dict[str, Any]] = []
    unmatched: list[str] = []
    recon_objects = sorted(
        (
            o
            for o in bpy.data.objects
            if o.type == 'MESH' and 'efmi_component' in o
        ),
        key=lambda o: o.name,
    )
    for obj in recon_objects:
        norm_name = re.sub(r'[^A-Za-z0-9_.-]', '_', obj.name)
        norm_alnum = re.sub(r'[^A-Za-z0-9_]', '_', obj.name)
        section = (
            mesh_sections_by_key.get(('Mesh_Part' + norm_name).casefold())
            or mesh_sections_by_key.get(('Mesh' + norm_alnum).casefold())
            or mesh_sections_by_key.get(norm_alnum.casefold())
            or mesh_sections_by_key.get(('Part' + norm_alnum).casefold())
        )
        if (not section or not cp[section].get('path')) and mesh_part_id:
            section = _section_by_part_id(mesh_part_id, obj.name, mesh_of_part)
        if not section or not cp.has_section(section) or not cp[section].get('path'):
            unmatched.append(obj.name)
            continue
        payload = eiem_format.read_format3_mesh_resource(
            package / cp[section]['path']
        )
        paths = payload.get('bone_paths') or []
        sources = [norm_donor(v) for v in payload.get('bone_sources') or []]
        index = {path: i for i, path in enumerate(paths)}
        group_slots = json_prop(obj, 'efmi_vertex_group_bone_slots_json', {})
        group_paths = json_prop(obj, 'eiem_vertex_group_bone_paths_json', {})
        checked = 0
        bad: list[dict[str, Any]] = []
        for group in obj.vertex_groups:
            path = group_paths.get(group.name)
            slot = str(group_slots.get(group.name, ''))
            if not path or path not in index or slot not in slot_donors:
                continue
            checked += 1
            expected = slot_donors[slot]
            actual = (
                sources[index[path]] if index[path] < len(sources) else None
            )
            if actual != expected:
                bad.append({
                    'group': group.name,
                    'slot': int(slot),
                    'path': path,
                    'expected': expected,
                    'actual': actual,
                })
        rows.append({
            'object': obj.name,
            'section': section,
            'exported_paths': len(paths),
            'checked_groups': checked,
            'mismatches': len(bad),
        })
        if bad:
            mismatches.append({
                'object': obj.name,
                'section': section,
                'bad': bad,
            })

    report = {
        'package': str(package),
        'slot_map': str(slot_map_path),
        'slot_collisions': slot_collisions[:20],
        'objects': rows,
        'unmatched_objects': unmatched,
        'mismatch_objects': mismatches,
        'counts': {
            'objects': len(rows),
            'checked_groups': sum(r['checked_groups'] for r in rows),
            'mismatched_groups': (
                sum(r['mismatches'] for r in rows) + len(slot_collisions)
            ),
            'mismatch_objects': (
                len(mismatches) + (1 if slot_collisions else 0)
            ),
            'slot_collisions': len(slot_collisions),
            'unmatched_objects': len(unmatched),
        },
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8'
    )
    print('BONE_SOURCE_AUDIT', report['counts'])
    if unmatched:
        print('BONE_SOURCE_AUDIT_UNMATCHED', unmatched[:20])
    print('WROTE', out)
    return 0


if __name__ == '__main__':
    main()
