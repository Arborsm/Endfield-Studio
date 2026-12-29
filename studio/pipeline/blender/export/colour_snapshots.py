"""Share native geometry only between verified colour variants in one export."""
from __future__ import annotations

from contextlib import contextmanager
from hashlib import sha256
import struct

import numpy as np


_FORMATS = {
    'FLOAT': ('value', 'f4', 1), 'FLOAT_VECTOR': ('vector', 'f4', 3),
    'FLOAT2': ('vector', 'f4', 2), 'FLOAT_COLOR': ('color', 'f4', 4),
    'BYTE_COLOR': ('color', 'f4', 4), 'INT': ('value', 'i4', 1),
    'BOOLEAN': ('value', '?', 1), 'INT32_2D': ('value', 'i4', 2),
}


_ZERO_GROUPS = struct.pack('<I', 0)
_ROW_STRUCTS: dict[int, struct.Struct] = {}


def _geometry_key(obj, weight_rows=None):
    mesh = obj.data
    if not mesh.get('eiem_asset'):
        return None
    digest = sha256()

    def add(collection, field, dtype, width):
        values = np.empty(len(collection) * width, dtype=dtype)
        collection.foreach_get(field, values)
        digest.update(values)

    # Blender stores most geometry in attributes, including UVs, colour, sharp
    # edges and the source tangent frame. Check evaluated normals separately.
    layout = []
    for attr in mesh.attributes:
        if attr.name in ('.edge_verts', '.corner_vert', '.corner_edge', 'custom_normal'):
            continue  # Compared via topology and evaluated corner normals below.
        if attr.data_type not in _FORMATS:
            return None
        layout.append((attr.name, attr.domain, attr.data_type, len(attr.data)))
        add(attr.data, *_FORMATS[attr.data_type])
    add(mesh.vertices, 'co', 'f4', 3)
    add(mesh.edges, 'vertices', 'i4', 2)
    add(mesh.loops, 'vertex_index', 'i4', 1)
    add(mesh.loops, 'edge_index', 'i4', 1)
    add(mesh.polygons, 'loop_start', 'i4', 1)
    add(mesh.polygons, 'material_index', 'i4', 1)
    add(mesh.corner_normals, 'vector', 'f4', 3)
    if mesh.shape_keys:
        keys = mesh.shape_keys
        if not keys.use_relative:
            return None
        layout.append(('basis', keys.reference_key.name))
        for block in keys.key_blocks:
            layout.append((block.name, block.relative_key.name, block.vertex_group, len(block.data)))
            add(block.data, 'co', 'f4', 3)
    row_structs = _ROW_STRUCTS
    zero_groups = _ZERO_GROUPS
    parts: list[bytes] = []
    append_part = parts.append
    for vertex in mesh.vertices:
        groups = vertex.groups
        ng = len(groups)
        if ng == 0:
            row = zero_groups
        elif ng == 1:
            fmt = row_structs.get(1)
            if fmt is None:
                fmt = row_structs[1] = struct.Struct('<IIf')
            g0 = groups[0]
            row = fmt.pack(1, g0.group, g0.weight)
        elif ng == 2:
            fmt = row_structs.get(2)
            if fmt is None:
                fmt = row_structs[2] = struct.Struct('<IIfIf')
            g0, g1 = groups[0], groups[1]
            row = fmt.pack(2, g0.group, g0.weight, g1.group, g1.weight)
        elif ng == 3:
            fmt = row_structs.get(3)
            if fmt is None:
                fmt = row_structs[3] = struct.Struct('<IIfIfIf')
            g0, g1, g2 = groups[0], groups[1], groups[2]
            row = fmt.pack(3, g0.group, g0.weight, g1.group, g1.weight, g2.group, g2.weight)
        elif ng == 4:
            fmt = row_structs.get(4)
            if fmt is None:
                fmt = row_structs[4] = struct.Struct('<IIfIfIfIf')
            g0, g1, g2, g3 = groups[0], groups[1], groups[2], groups[3]
            row = fmt.pack(4, g0.group, g0.weight, g1.group, g1.weight, g2.group, g2.weight, g3.group, g3.weight)
        else:
            fmt = row_structs.get(ng)
            if fmt is None:
                fmt = row_structs[ng] = struct.Struct('<I' + 'If' * ng)
            vals = [ng]
            for influence in groups:
                vals.append(influence.group)
                vals.append(influence.weight)
            row = fmt.pack(*vals)
        append_part(row)
    digest.update(b''.join(parts))
    if weight_rows is not None:
        weight_rows.extend(parts)
    armatures = tuple(m.object.as_pointer() for m in obj.modifiers if m.type == 'ARMATURE' and m.object)
    props = tuple((key, obj[key]) for key in sorted(obj.keys())
                  if key.startswith(('eiem_bone', 'eiem_bind', 'eiem_vertex_group', 'efmi_vertex_group')))
    # Controls and material identities are emitted per object, outside write_mesh.
    metadata = tuple((k, mesh[k]) for k in sorted(mesh.keys())
                     if k.startswith('eiem_') and k not in ('eiem_control_id', 'eiem_control_owner'))
    return (layout, digest.digest(), armatures, tuple(g.name for g in obj.vertex_groups), props, metadata)


@contextmanager
def reuse_colour_snapshots(native, objects, copies, skin_rows=None):
    original = getattr(native, '_cached_mesh_snapshot', None)
    snapshot_type = getattr(native, '_MeshSnapshot', None)
    names = {obj.name for obj in objects}
    families = {}
    for row in copies:
        if row.get('kind') == 'cvar' and row.get('source') in names and row.get('object') in names:
            families[row['source']] = families[row['object']] = row['source']
    if not families or not original or not snapshot_type:
        yield
        return
    saved = {}
    excluded = set()

    def cached(addon, obj, *args, **kwargs):
        family = families.get(obj.name)
        if family is None or family in excluded:
            return original(addon, obj, *args, **kwargs)
        try:
            if skin_rows is None:
                key = _geometry_key(obj)
            else:
                skin_rows.clear()
                rows = []
                key = _geometry_key(obj, rows)
                if key is not None:
                    skin_rows[obj.name] = rows
            if key is not None and family in saved and key == saved[family][0]:
                return saved[family][1], True
        except (AttributeError, TypeError, RuntimeError, ValueError):
            key = None
        tangents = getattr(addon, 'mesh_export_tangents', None)
        if key is None or family in saved or not tangents:
            return original(addon, obj, *args, **kwargs)

        # Generated corner frames can differ between otherwise identical meshes.
        # Observe what the installed writer actually used, without regenerating it.
        reusable = False

        def observe(*a, **kw):
            nonlocal reusable
            result = tangents(*a, **kw)
            reusable = not len(result[1])
            return result

        addon.mesh_export_tangents = observe
        try:
            snapshot, hit = original(addon, obj, *args, **kwargs)
        finally:
            addon.mesh_export_tangents = tangents
        if reusable:
            if not isinstance(snapshot, snapshot_type):
                snapshot = snapshot_type(snapshot)
            saved[family] = key, snapshot
        else:
            excluded.add(family)
        return snapshot, hit

    native._cached_mesh_snapshot = cached
    try:
        yield
    finally:
        native._cached_mesh_snapshot = original
