"""Scoped fast paths for the installed EFF writer, with stock fallbacks."""
from __future__ import annotations

import copy
from contextlib import contextmanager
from functools import lru_cache
from hashlib import sha256
import inspect
import struct
from types import SimpleNamespace


# Both optimizations rely on internal writer contracts. Unknown revisions must
# use the original implementation until verified against real package exports.
_SKIN = '3258333af27720f1429adb69464d4b661f887417fb824dddb10d0c0312fbceb6'
_MESH = '335a319026eeec8c519862a94beb08e5156bac2cda2e0b07bfa16010391eb6e9'
_TANGENTS = '644d780ae6532e5f4b2882e07ec23a9f0ec7700e73b67a30d74df390fbfe37df'


@lru_cache(maxsize=8)
def _verified(fn, digest):
    try:
        return sha256(inspect.getsource(fn).strip().encode()).hexdigest() == digest
    except (OSError, TypeError):
        return False


class _SkinObject:
    def __init__(self, obj, vertices):
        self._obj = obj
        self.data = SimpleNamespace(vertices=vertices, loops=())

    def __getattr__(self, key):
        return getattr(self._obj, key)

    def __getitem__(self, key):
        return self._obj[key]


def bind_skin(writer, obj, armature, source, cache, rows, **kwargs):
    if armature is not None and len(source) >= 1024 and _verified(writer, _SKIN):
        if rows:
            result = _bind_patterns(writer, obj, armature, source, cache, rows, **kwargs)
            if result is not None:
                return result
        if not kwargs.get('independent', False):
            result = _fast_bind_skin(writer, obj, armature, source, cache)
            if result is not None:
                return result
    return writer(obj, armature, source, cache, **kwargs)


def _fast_bind_skin(writer, obj, armature, source, cache):
    """Streamlined single-pass skin binding matching stock EFF writer semantics.

    Falls back to ``writer`` on any unexpected state (bone additions, missing
    group, unweighted used vertex, or missing donor candidates) so diagnostics
    and error formatting stay 100% identical to the stock writer.
    """
    addon_globals = getattr(writer, '__globals__', None)
    if not addon_globals:
        return None
    source_skin_binding = addon_globals.get('source_skin_binding')
    parse_json_property = addon_globals.get('parse_json_property')
    skin_export_context = addon_globals.get('_skin_export_context')
    shared_candidates_fn = addon_globals.get('shared_bone_source_candidates')
    explicit_paths_fn = addon_globals.get('explicit_skeleton_bone_index_paths')
    if not (source_skin_binding and parse_json_property and skin_export_context
            and shared_candidates_fn and explicit_paths_fn):
        return None

    original = source_skin_binding(obj, armature)
    hashes = [int(x) for x in parse_json_property(obj, 'eiem_bone_hashes_json', [])]
    if not original or len(hashes) != len(original):
        return None
    context = skin_export_context(armature, cache)
    by_path = context['by_path']
    if not set(original).issubset(by_path.keys()):
        return None
    by_name = context['by_name']
    imported_group_paths = parse_json_property(obj, 'eiem_vertex_group_bone_paths_json', {})
    if not isinstance(imported_group_paths, dict):
        imported_group_paths = {}

    paths = list(original)
    path_slots = {path: idx for idx, path in enumerate(paths)}
    name_slots = {by_path[p].name: idx for idx, p in enumerate(paths)}
    group_names = [group.name for group in obj.vertex_groups]
    n_groups = len(group_names)
    group_slots_list = [-1] * n_groups
    group_paths_list: list[str | None] = [None] * n_groups
    for idx, gname in enumerate(group_names):
        mapped = imported_group_paths.get(gname)
        gpath = mapped if mapped in by_path else by_name.get(gname)
        group_paths_list[idx] = gpath
        if gpath in path_slots:
            group_slots_list[idx] = path_slots[gpath]
        elif gname in name_slots:
            group_slots_list[idx] = name_slots[gname]

    mesh = obj.data
    n_verts = len(mesh.vertices)
    n_loops = len(mesh.loops)
    try:
        import numpy as np
        loop_v = np.empty(n_loops, dtype=np.int32)
        mesh.loops.foreach_get('vertex_index', loop_v)
        used_mask = bytearray(n_verts)
        if n_loops:
            used_arr = np.zeros(n_verts, dtype=np.uint8)
            used_arr[loop_v] = 1
            used_mask = used_arr.tolist()
    except (AttributeError, TypeError, RuntimeError, ValueError):
        return None

    skin_weights: list[tuple[float, float, float, float]] = [None] * n_verts  # type: ignore[list-item]
    skin_indices: list[tuple[int, int, int, int]] = [None] * n_verts  # type: ignore[list-item]
    reduced = 0
    _zero_w = (0.0, 0.0, 0.0, 0.0)
    _zero_i = (0, 0, 0, 0)
    for vertex in mesh.vertices:
        vi = vertex.index
        groups = vertex.groups
        if not groups:
            if used_mask[vi]:
                return None  # Let stock writer raise its localized error.
            skin_weights[vi] = _zero_w
            skin_indices[vi] = _zero_i
            continue
        infs = []
        for g in groups:
            w = g.weight
            if w > 0.0:
                gi = g.group
                if gi < 0 or gi >= n_groups:
                    return None
                gp = group_paths_list[gi]
                if gp is not None and gp not in original:
                    return None  # Has bone additions; use stock writer.
                si = group_slots_list[gi]
                if si < 0:
                    return None  # Unknown vertex group; preserve error message.
                infs.append((w, si))
        ni = len(infs)
        if ni == 0:
            if used_mask[vi]:
                return None
            skin_weights[vi] = _zero_w
            skin_indices[vi] = _zero_i
        elif ni == 1:
            w0, i0 = infs[0]
            if abs(w0 - 1.0) > 1e-5:
                w0 = 1.0
            skin_weights[vi] = (w0, 0.0, 0.0, 0.0)
            skin_indices[vi] = (i0, 0, 0, 0)
        elif ni == 2:
            a, b = infs[0], infs[1]
            if (b[0] > a[0]) or (b[0] == a[0] and b[1] < a[1]):
                a, b = b, a
            w0, i0 = a
            w1, i1 = b
            total = w0 + w1
            if total and abs(total - 1.0) > 1e-5:
                w0 /= total
                w1 /= total
            skin_weights[vi] = (w0, w1, 0.0, 0.0)
            skin_indices[vi] = (i0, i1, 0, 0)
        elif ni == 3:
            infs.sort(key=lambda pair: (-pair[0], pair[1]))
            (w0, i0), (w1, i1), (w2, i2) = infs
            total = w0 + w1 + w2
            if total and abs(total - 1.0) > 1e-5:
                w0 /= total
                w1 /= total
                w2 /= total
            skin_weights[vi] = (w0, w1, w2, 0.0)
            skin_indices[vi] = (i0, i1, i2, 0)
        elif ni == 4:
            infs.sort(key=lambda pair: (-pair[0], pair[1]))
            (w0, i0), (w1, i1), (w2, i2), (w3, i3) = infs
            total = w0 + w1 + w2 + w3
            if total and abs(total - 1.0) > 1e-5:
                w0 /= total
                w1 /= total
                w2 /= total
                w3 /= total
            skin_weights[vi] = (w0, w1, w2, w3)
            skin_indices[vi] = (i0, i1, i2, i3)
        else:
            reduced += 1
            infs.sort(key=lambda pair: (-pair[0], pair[1]))
            (w0, i0), (w1, i1), (w2, i2), (w3, i3) = infs[:4]
            total = w0 + w1 + w2 + w3
            w0, w1, w2, w3 = w0 / total, w1 / total, w2 / total, w3 / total
            total2 = w0 + w1 + w2 + w3
            if total2 and abs(total2 - 1.0) > 1e-5:
                w0 /= total2
                w1 /= total2
                w2 /= total2
                w3 /= total2
            skin_weights[vi] = (w0, w1, w2, w3)
            skin_indices[vi] = (i0, i1, i2, i3)

    if reduced:
        print('[EFF] %s: %d vertices reduced to the four strongest normalized skin influences' % (obj.name, reduced))

    used_slots_set: set[int] = set()
    add_slot = used_slots_set.add
    for vi in source:
        w0, w1, w2, w3 = skin_weights[vi]
        i0, i1, i2, i3 = skin_indices[vi]
        if w0 > 0.0:
            add_slot(i0)
        if w1 > 0.0:
            add_slot(i1)
        if w2 > 0.0:
            add_slot(i2)
        if w3 > 0.0:
            add_slot(i3)
    if not used_slots_set:
        return ([], [], [], [], [], [], [])

    used_slots = sorted(used_slots_set)
    remap = [0] * len(paths)
    for new_i, old_i in enumerate(used_slots):
        remap[old_i] = new_i
    exported_skin = []
    append_skin = exported_skin.append
    for vi in source:
        w = skin_weights[vi]
        i0, i1, i2, i3 = skin_indices[vi]
        append_skin((
            w,
            (
                remap[i0] if w[0] > 0.0 else 0,
                remap[i1] if w[1] > 0.0 else 0,
                remap[i2] if w[2] > 0.0 else 0,
                remap[i3] if w[3] > 0.0 else 0,
            ),
        ))

    paths = [paths[idx] for idx in used_slots]
    hashes = [hashes[idx] for idx in used_slots]
    if 'candidates' not in context:
        context['candidates'] = shared_candidates_fn(armature)
    catalog = context['candidates']
    authored_nodes = context['authored']
    source_candidates = []
    for path in paths:
        candidates = list(catalog.get(path, []))
        if not candidates and authored_nodes.get(path, True):
            return None  # Preserve stock error message.
        source_candidates.append(candidates)
    if (
        len(source_candidates) != len(paths)
        or any(
            any(
                not isinstance(c, tuple) or len(c) != 3 or not c[0] or not c[1] or c[2] < 0
                for c in candidates
            )
            for candidates in source_candidates
        )
    ):
        return None
    sources = [candidates[0] if candidates else ('', '', 0) for candidates in source_candidates]
    return (
        exported_skin,
        [original[p] for p in paths],
        hashes,
        paths,
        explicit_paths_fn(armature, paths, context),
        sources,
        source_candidates,
    )


def export_tangents_fast(writer, mesh, source_normals, normal_corners, preserve_normals):
    """Vectorized NumPy validator for authored Tangent/TangentSign streams.

    Runs only when the installed ``mesh_export_tangents`` matches ``_TANGENTS``
    and ``preserve_normals`` is True with all point frames provably valid and
    orthogonal to ``source_normals``. Falls back to ``writer`` otherwise.
    """
    if preserve_normals and _verified(writer, _TANGENTS):
        result = _fast_validate_tangents(writer, mesh, source_normals)
        if result is not None:
            return result
    return writer(mesh, source_normals, normal_corners, preserve_normals)


def _fast_validate_tangents(writer, mesh, source_normals):
    addon_globals = getattr(writer, '__globals__', None)
    if not addon_globals:
        return None
    resolve_attr = addon_globals.get('resolve_author_attribute')
    if resolve_attr is None:
        return None
    n_verts = len(mesh.vertices)
    if n_verts == 0:
        return None
    tangent_name = resolve_attr(mesh, 'point', 'tangent', 'FLOAT_VECTOR')
    sign_name = resolve_attr(mesh, 'point', 'tangent_sign', 'FLOAT')
    tangent_attr = mesh.attributes.get(tangent_name) if tangent_name else None
    sign_attr = mesh.attributes.get(sign_name) if sign_name else None
    if tangent_attr is None or sign_attr is None:
        return None
    if (
        tangent_attr.domain != 'POINT'
        or tangent_attr.data_type != 'FLOAT_VECTOR'
        or sign_attr.domain != 'POINT'
        or sign_attr.data_type != 'FLOAT'
        or len(tangent_attr.data) != n_verts
        or len(sign_attr.data) != n_verts
        or len(source_normals) != n_verts
    ):
        return None
    if not (hasattr(tangent_attr.data, 'foreach_get') and hasattr(sign_attr.data, 'foreach_get')):
        return None
    try:
        import numpy as np

        vec_buf = np.empty(n_verts * 3, dtype=np.float32)
        sign_buf = np.empty(n_verts, dtype=np.float32)
        tangent_attr.data.foreach_get('vector', vec_buf)
        sign_attr.data.foreach_get('value', sign_buf)
        vecs = vec_buf.reshape(n_verts, 3)
        finite = np.isfinite(vecs).all(axis=1) & np.isfinite(sign_buf)
        if not bool(finite.all()):
            return None
        nonzero = (vecs != 0.0).any(axis=1)
        sign_ok = (sign_buf == -1.0) | (sign_buf == 1.0)
        if not bool((nonzero & sign_ok).all()):
            return None
        vecs64 = vecs.astype(np.float64)
        norms64 = np.asarray(source_normals, dtype=np.float64).reshape(n_verts, 3)
        t_len2 = (vecs64 * vecs64).sum(axis=1)
        n_len2 = (norms64 * norms64).sum(axis=1)
        if not bool(((t_len2 > 0.0) & (n_len2 > 0.0)).all()):
            return None
        cosine = np.abs((vecs64 * norms64).sum(axis=1)) / (np.sqrt(t_len2) * np.sqrt(n_len2))
        # Stay safely clear of float32 mathutils.Vector rounding right at 2e-3.
        if not bool((cosine <= 1.99e-3).all()):
            return None
        # Convert float32 -> float64 Python floats matching RNA foreach_get into list.
        vx = vecs64[:, 0].tolist()
        vy = vecs64[:, 1].tolist()
        vz = vecs64[:, 2].tolist()
        sg = sign_buf.astype(np.float64).tolist()
        return list(zip(vx, vy, vz, sg)), []
    except (AttributeError, TypeError, RuntimeError, ValueError):
        return None


def _bind_patterns(writer, obj, armature, source, cache, rows, **kwargs):
    # Preserve even unused vertices for palette construction. Only compact the
    # list of exported influences, never the writer's bone/source metadata.
    if len(rows) != len(obj.data.vertices):
        return None
    distinct = dict.fromkeys(rows)
    if len(distinct) * 3 > len(rows):
        return None  # Rebuilding mostly unique influences costs more than RNA.
    representatives = []
    for index, key in enumerate(distinct):
        distinct[key] = index
        groups = [SimpleNamespace(group=g, weight=w)
                  for g, w in struct.iter_unpack('<If', key[4:]) if w > 0]
        if not groups:
            return None  # Preserve the writer's unweighted vertex checks.
        representatives.append(SimpleNamespace(index=index, groups=groups))
    order = [distinct[rows[i]] for i in source]
    unique = list(dict.fromkeys(order))
    try:
        result = writer(_SkinObject(obj, representatives), armature, unique, cache, **kwargs)
    except ValueError:
        return None  # Preserve original vertex numbers in diagnostics.
    if len(result[0]) != len(unique):
        return None
    bound = dict(zip(unique, result[0]))
    return ([bound[i] for i in order], *result[1:])


_REPLACED_ARRAYS = {'m_BindPose', 'm_BoneNameHashes', 'm_BonesAABB', 'm_IndexBuffer'}


def _clone(node, *, discard=False):
    # Value nodes are mutable, but the compiled schema and packed bytes are
    # read-only during native_mesh. Share those, not the mutable containers.
    value = copy.copy(node)
    if discard and node.schema.type == 'Array':
        # The writer calls set_items unconditionally. It only needs the schema.
        value.data = []
    elif isinstance(node.data, dict):
        value.data = {k: _clone(v, discard=discard or k in _REPLACED_ARRAYS)
                      for k, v in node.data.items()}
    elif isinstance(node.data, list):
        value.data = [_clone(v) for v in node.data]
    return value


class _Template:
    def __init__(self, tree):
        self.tree = tree

    def __deepcopy__(self, memo):
        return _clone(self.tree)


def native_mesh_builder(build):
    """Compact only templates whose writer replaces the discarded arrays."""
    if not _verified(build, _MESH):
        return build

    def compact(tree, author, name):
        return build(_Template(tree), author, name)
    return compact


@contextmanager
def compact_templates(native):
    original = getattr(native, 'native_mesh_fields', None)
    if original is None:
        yield
        return
    wrappers = {}

    def fields(modules, *args, **kwargs):
        build = modules['mesh'].native_mesh
        if build not in wrappers:
            compact = native_mesh_builder(build)
            if compact is not build:
                wrappers[build] = SimpleNamespace(native_mesh=compact)
        if build in wrappers:
            modules = dict(modules, mesh=wrappers[build])
        return original(modules, *args, **kwargs)

    native.native_mesh_fields = fields
    try:
        yield
    finally:
        native.native_mesh_fields = original
