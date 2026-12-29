"""Material slot and author-channel transfer helpers."""
from __future__ import annotations

from typing import Any


def material_assignment(
    obj: Any, slot: int, source: Any, *, template: Any = None, **details: Any,
) -> dict[str, Any]:
    """Identify the target and the material checked for overrides on this pass.

    The template may be a transparent donor rather than the original slot's
    material. The assigned material can in turn be a clone of that template.
    """
    if template is None:
        template = source
    assigned = obj.data.materials[slot]
    return {
        'object': obj.name,
        'target': obj.data.get('eiem_target_asset') or obj.data.get('eiem_asset'),
        'material_slot': slot,
        'material': template.name if template is not None else None,
        'source_material': source.name if source is not None else None,
        'exported_material': assigned.name if assigned is not None else None,
        **details,
    }


def material_slot_for_object(obj: Any, entry: dict[str, Any]) -> int:
    """Renderer/material slot represented by this one-draw reconstructed object."""
    # Expanded renderer passes are the same EFMI draw, but must select the
    # original renderer's later material slot rather than the primary submesh
    # slot.  The expansion stage owns this explicit override; all downstream
    # material-variant logic can then treat the pass as an ordinary object.
    try:
        explicit = int(obj.get('efmi_effective_material_slot', -1))
    except (TypeError, ValueError):
        explicit = -1
    if explicit >= 0:
        return explicit

    submeshes = entry.get('official_submeshes') or []
    first = int(obj.get('efmi_draw_first', -1))
    count = int(obj.get('efmi_draw_count', -1))
    if len(submeshes) > 1:
        for slot, sub in enumerate(submeshes):
            try:
                if int(sub[1]) == first and int(sub[2]) == count:
                    return slot
            except (TypeError, ValueError, IndexError):
                pass
    try:
        return int(entry.get('material_slot', 0))
    except (TypeError, ValueError):
        return 0


def renderer_material_pass_slots(
    submesh_count: int,
    renderer_material_count: int,
    primary_slot: int,
) -> list[int]:
    """Return renderer material slots that draw ``primary_slot``'s submesh.

    Unity renders submesh ``i`` with material ``i``.  When a renderer has more
    materials than the mesh has submeshes, every extra material repeats the
    *last* submesh.  EFF Format 3 cannot express that multi-material array in
    one replacement renderer, so the converter must emit one Part for each of
    these slots.  Slots belonging to earlier submeshes never repeat.
    """
    if primary_slot < 0 or primary_slot >= renderer_material_count:
        return []
    if submesh_count <= 0 or renderer_material_count <= submesh_count:
        return [primary_slot]
    last_submesh = submesh_count - 1
    if primary_slot != last_submesh:
        return [primary_slot]
    return list(range(last_submesh, renderer_material_count))


def should_neutralize_inherited_hair_brow_mask(
    material: Any,
    texture_overrides: dict[str, str],
    uv_layout_matches_official: bool,
) -> bool:
    """Whether an inherited official ``_HairBrowMask`` is unsafe on this mesh.

    The mask is a shader visibility control authored in the source hair
    mesh's UV space, not a reusable surface detail.  A mod-supplied mask is
    authoritative; exact/high-coverage UV matches may also legitimately reuse
    the official mask.  Otherwise thresholding must be neutralized rather
    than changing `_DrawUnderBrow`, which would alter the renderer's stencil
    lane instead of fixing the incompatible UV lookup.
    """
    if uv_layout_matches_official or '_HairBrowMask' in texture_overrides:
        return False
    if material is None:
        return False
    return (
        'eiem_texture._HairBrowMask' in material
        and 'eiem_float._HairBrowMaskThreshold' in material
    )


def match_official_vertices(
    ef_co_q: Any,
    ef_uv_q: Any,
    ef_tris: Any,
    off_co_q: Any,
    off_uv_q: Any,
    off_tris: Any,
    off_frames: Any = None,
) -> tuple[Any, dict[str, int]]:
    """Return the official vertex whose frame each reconstructed vertex inherits (or -1).

    Inputs are quantized positions ``(n, 3)`` / UV0 ``(n, 2)`` integer arrays
    and triangle vertex triples (winding as authored) of the reconstructed
    draw (``ef_*``) and of the official mesh (``off_*``), both in the same
    object space.  ``off_frames`` is an optional ``(n_off, k)`` array of the
    official per-vertex frame values (tangent, sign, normal) used only to
    decide whether several candidates are interchangeable.

    A vertex inherits an official frame only when that frame is provably its
    own:

    * ``exact`` - its (position, UV0) key occurs exactly once in the official
      mesh;
    * ``corner`` - the key occurs several times (hard edges, double-sided
      shells: one position and UV carrying different normals), and the
      triangle corners it belongs to - its key followed by the keys of the
      next two corners in winding order - single out one official vertex,
      or only candidates with identical frames;
    * ``position`` - no (position, UV0) match, but every official vertex at
      that position carries the same frame, so the UV edit cannot change
      which frame applies.

    Everything else stays unmatched (``-1``): the caller keeps the vertex's
    own normal and leaves its tangent for regeneration.  Taking the first
    official vertex at the position instead hands the vertex a sibling's
    normal - up to 180 degrees off on double-sided geometry.
    """
    import numpy as np

    n_ef = len(ef_co_q)
    n_off = len(off_co_q)
    off_keys = [
        tuple(row)
        for row in np.concatenate([off_co_q, off_uv_q], axis=1).tolist()
    ]
    ef_keys = [
        tuple(row)
        for row in np.concatenate([ef_co_q, ef_uv_q], axis=1).tolist()
    ]
    by_key: dict[tuple[int, ...], list[int]] = {}
    by_position: dict[tuple[int, ...], list[int]] = {}
    for index, key in enumerate(off_keys):
        by_key.setdefault(key, []).append(index)
        by_position.setdefault(key[:3], []).append(index)

    if off_frames is not None:
        frames = np.asarray(off_frames, dtype=np.float64).reshape(n_off, -1)

        def interchangeable(candidates: list[int]) -> bool:
            values = frames[candidates]
            return bool(np.abs(values - values[0]).max() <= 1e-5)
    else:
        def interchangeable(candidates: list[int]) -> bool:
            return len(candidates) == 1

    def corner_keys(keys: list[tuple[int, ...]], tris: Any, wanted: Any):
        for a, b, c in np.asarray(tris, dtype=np.int64).reshape(-1, 3).tolist():
            for v, n1, n2 in ((a, b, c), (b, c, a), (c, a, b)):
                if wanted is None or v in wanted:
                    yield v, (keys[v], keys[n1], keys[n2])

    ambiguous = {
        index for index, key in enumerate(ef_keys)
        if len(by_key.get(key, ())) > 1
    }
    candidates: dict[int, set[int]] = {}
    if ambiguous:
        official_corners: dict[tuple[Any, ...], set[int]] = {}
        for v, corner in corner_keys(off_keys, off_tris, None):
            if len(by_key[off_keys[v]]) > 1:
                official_corners.setdefault(corner, set()).add(v)
        # A corner absent from the official mesh (an edited neighbour) is no
        # evidence either way; corners that are present must all agree.
        for v, corner in corner_keys(ef_keys, ef_tris, ambiguous):
            found = official_corners.get(corner)
            if found:
                candidates[v] = (
                    set(found) if v not in candidates else candidates[v] & found
                )

    matches = np.full(n_ef, -1, dtype=np.int32)
    counts = {'exact': 0, 'corner': 0, 'position': 0, 'unmatched': 0}
    for index, key in enumerate(ef_keys):
        same_key = by_key.get(key, ())
        if len(same_key) == 1:
            matches[index] = same_key[0]
            counts['exact'] += 1
            continue
        if same_key:
            chosen = sorted(candidates.get(index, ()))
            if chosen and interchangeable(chosen):
                matches[index] = chosen[0]
                counts['corner'] += 1
                continue
        else:
            same_position = by_position.get(key[:3], [])
            if same_position and interchangeable(same_position):
                matches[index] = same_position[0]
                counts['position'] += 1
                continue
        counts['unmatched'] += 1
    return matches, counts


class _OfficialVertexIndex:
    """Immutable per-official-mesh vertex/corner index shared across draws."""

    __slots__ = (
        'n_off',
        'off_keys',
        'by_key',
        'by_position',
        'off_frames',
        'source_values',
        '_off_mesh',
        '_official_corners',
        '_off_tris',
    )

    def __init__(
        self,
        off_mesh: Any,
        n_off: int,
        off_keys: list[tuple[int, ...]],
        by_key: dict[tuple[int, ...], list[int]],
        by_position: dict[tuple[int, ...], list[int]],
        off_frames: Any,
        source_values: dict[str, Any],
    ) -> None:
        self.n_off = n_off
        self.off_keys = off_keys
        self.by_key = by_key
        self.by_position = by_position
        self.off_frames = off_frames
        self.source_values = source_values
        self._off_mesh = off_mesh
        self._official_corners: dict[tuple[Any, ...], set[int]] | None = None
        self._off_tris: Any = None

    def get_corners(self) -> dict[tuple[Any, ...], set[int]]:
        """Lazily build the ambiguous-vertex triangle-corner lookup table."""
        if self._official_corners is not None:
            return self._official_corners
        import numpy as np

        mesh = self._off_mesh
        if not mesh.loop_triangles:
            mesh.calc_loop_triangles()
        tris = np.empty(len(mesh.loop_triangles) * 3, dtype=np.int64)
        mesh.loop_triangles.foreach_get('vertices', tris)
        self._off_tris = tris.reshape(-1, 3)
        corners: dict[tuple[Any, ...], set[int]] = {}
        off_keys = self.off_keys
        by_key = self.by_key
        for a, b, c in self._off_tris.tolist():
            for v, n1, n2 in ((a, b, c), (b, c, a), (c, a, b)):
                if len(by_key[off_keys[v]]) > 1:
                    corners.setdefault((off_keys[v], off_keys[n1], off_keys[n2]), set()).add(v)
        self._official_corners = corners
        return corners


def _match_with_official_index(
    ef_co_q: Any,
    ef_uv_q: Any,
    ef_tris: Any,
    index_obj: _OfficialVertexIndex,
) -> tuple[Any, dict[str, int]]:
    import numpy as np

    n_ef = len(ef_co_q)
    by_key = index_obj.by_key
    by_position = index_obj.by_position
    frames = index_obj.off_frames

    ef_keys = [
        tuple(row)
        for row in np.concatenate([ef_co_q, ef_uv_q], axis=1).tolist()
    ]

    if frames is not None:
        def interchangeable(candidates: list[int]) -> bool:
            values = frames[candidates]
            return bool(np.abs(values - values[0]).max() <= 1e-5)
    else:
        def interchangeable(candidates: list[int]) -> bool:
            return len(candidates) == 1

    ambiguous = {
        idx for idx, key in enumerate(ef_keys)
        if len(by_key.get(key, ())) > 1
    }
    candidates: dict[int, set[int]] = {}
    if ambiguous:
        official_corners = index_obj.get_corners()
        # A corner absent from the official mesh (an edited neighbour) is no
        # evidence either way; corners that are present must all agree.
        for a, b, c in np.asarray(ef_tris, dtype=np.int64).reshape(-1, 3).tolist():
            for v, n1, n2 in ((a, b, c), (b, c, a), (c, a, b)):
                if v in ambiguous:
                    found = official_corners.get((ef_keys[v], ef_keys[n1], ef_keys[n2]))
                    if found:
                        candidates[v] = (
                            set(found) if v not in candidates else candidates[v] & found
                        )

    matches = np.full(n_ef, -1, dtype=np.int32)
    counts = {'exact': 0, 'corner': 0, 'position': 0, 'unmatched': 0}
    for idx, key in enumerate(ef_keys):
        same_key = by_key.get(key, ())
        if len(same_key) == 1:
            matches[idx] = same_key[0]
            counts['exact'] += 1
            continue
        if same_key:
            chosen = sorted(candidates.get(idx, ()))
            if chosen and interchangeable(chosen):
                matches[idx] = chosen[0]
                counts['corner'] += 1
                continue
        else:
            same_position = by_position.get(key[:3], [])
            if same_position and interchangeable(same_position):
                matches[idx] = same_position[0]
                counts['position'] += 1
                continue
        counts['unmatched'] += 1
    return matches, counts


def transfer_author_channels(
    ef: Any, off: Any, *, official_cache: dict[int, Any] | None = None,
) -> dict[str, Any] | None:
    """Transfer lossless official Tangent/TangentSign/SourceNormal to vertices that are official.

    ``match_official_vertices`` decides which official vertex (if any) each
    reconstructed vertex is; the transfer runs only when at least 80% of the
    vertices have a unique exact (position, UV0) match.
    """
    import numpy as np

    n_ef = len(ef.data.vertices)
    n_off = len(off.data.vertices)
    if n_ef == 0 or n_off == 0:
        return None
    ef_uv = ef.data.uv_layers.get('UV0')
    off_uv = off.data.uv_layers.get('UV0')
    if ef_uv is None or off_uv is None:
        return None

    def first_uvs_np(mesh: Any, layer: Any, n_verts: int) -> Any:
        out = np.zeros((n_verts, 2), dtype=np.float32)
        n_loops = len(mesh.loops)
        if n_loops == 0:
            return out
        vidx = np.empty(n_loops, dtype=np.int32)
        mesh.loops.foreach_get('vertex_index', vidx)
        uvs = np.empty(n_loops * 2, dtype=np.float32)
        layer.data.foreach_get('uv', uvs)
        uvs = uvs.reshape(-1, 2)
        out[vidx[::-1]] = uvs[::-1]
        return out

    def point_values_np(
        mesh: Any, name: str, data_type: str, count: int
    ) -> Any:
        attribute = mesh.attributes.get(name)
        if (
            attribute is None
            or attribute.domain != 'POINT'
            or attribute.data_type != data_type
        ):
            return None
        if data_type == 'FLOAT_VECTOR':
            buf = np.empty(count * 3, dtype=np.float32)
            attribute.data.foreach_get('vector', buf)
            return buf.reshape(-1, 3)
        buf = np.empty(count, dtype=np.float32)
        attribute.data.foreach_get('value', buf)
        return buf

    def triangles_np(mesh: Any) -> Any:
        if not mesh.loop_triangles:
            mesh.calc_loop_triangles()
        tris = np.empty(len(mesh.loop_triangles) * 3, dtype=np.int64)
        mesh.loop_triangles.foreach_get('vertices', tris)
        return tris.reshape(-1, 3)

    off_ptr = off.data.as_pointer() if hasattr(off.data, 'as_pointer') else id(off.data)
    off_index: _OfficialVertexIndex | None = (
        official_cache.get(off_ptr) if official_cache is not None else None
    )
    if off_index is None:
        off_co = np.empty(n_off * 3, dtype=np.float32)
        off.data.vertices.foreach_get('co', off_co)
        off_co_q = np.rint(off_co.reshape(-1, 3).astype(np.float64) * 100000.0).astype(
            np.int64
        )
        off_uv_q = np.rint(
            first_uvs_np(off.data, off_uv, n_off).astype(np.float64) * 100000.0
        ).astype(np.int64)
        off_keys = [
            tuple(row)
            for row in np.concatenate([off_co_q, off_uv_q], axis=1).tolist()
        ]
        by_key: dict[tuple[int, ...], list[int]] = {}
        by_position: dict[tuple[int, ...], list[int]] = {}
        for idx, key in enumerate(off_keys):
            by_key.setdefault(key, []).append(idx)
            by_position.setdefault(key[:3], []).append(idx)

        source_values_map: dict[str, Any] = {}
        off_frame_columns = []
        for name, data_type in (
            ('Tangent', 'FLOAT_VECTOR'),
            ('TangentSign', 'FLOAT'),
            ('SourceNormal', 'FLOAT_VECTOR'),
        ):
            values = point_values_np(off.data, name, data_type, n_off)
            if values is not None:
                source_values_map[name] = values
                off_frame_columns.append(values.reshape(n_off, -1))
        off_frames = (
            np.concatenate(off_frame_columns, axis=1).astype(np.float64, copy=False)
            if off_frame_columns
            else None
        )
        off_index = _OfficialVertexIndex(
            off.data, n_off, off_keys, by_key, by_position, off_frames, source_values_map,
        )
        if official_cache is not None:
            official_cache[off_ptr] = off_index

    ef_co = np.empty(n_ef * 3, dtype=np.float32)
    ef.data.vertices.foreach_get('co', ef_co)
    ef_co_q = np.rint(ef_co.reshape(-1, 3).astype(np.float64) * 100000.0).astype(
        np.int64
    )
    ef_uv_q = np.rint(
        first_uvs_np(ef.data, ef_uv, n_ef).astype(np.float64) * 100000.0
    ).astype(np.int64)

    matches, match_counts = _match_with_official_index(
        ef_co_q, ef_uv_q, triangles_np(ef.data), off_index,
    )
    coverage = match_counts['exact'] / n_ef
    # Authored frame deltas are relative to the mod's decoded VB0, not the
    # donor's normals/tangents. Replacing that basis changes the endpoints.
    if coverage < 0.8 or ef.get('efmi_dense_morph') or ef.get('efmi_interpolated_channels'):
        return {'coverage': coverage, 'applied': False}

    def write_points_np(mesh: Any, name: str, data_type: str, arr: Any) -> None:
        attribute = mesh.attributes.get(name)
        if attribute is not None and (
            attribute.domain != 'POINT' or attribute.data_type != data_type
        ):
            mesh.attributes.remove(attribute)
            attribute = None
        if attribute is None:
            attribute = mesh.attributes.new(
                name=name, type=data_type, domain='POINT'
            )
        flat = np.ascontiguousarray(arr, dtype=np.float32).ravel()
        if data_type == 'FLOAT_VECTOR':
            attribute.data.foreach_set('vector', flat)
        else:
            attribute.data.foreach_set('value', flat)

    matched_mask = matches >= 0
    matched_src = matches[matched_mask]
    ef_normals_fallback = None
    if not matched_mask.all():
        ef_normals_fallback = np.empty(n_ef * 3, dtype=np.float32)
        ef.data.vertices.foreach_get('normal', ef_normals_fallback)
        ef_normals_fallback = ef_normals_fallback.reshape(-1, 3)

    transferred: list[str] = []
    normalized_source_normals = None
    ef_source_normals = point_values_np(
        ef.data, 'SourceNormal', 'FLOAT_VECTOR', n_ef
    )

    def usable_normal(values: Any) -> bool:
        return bool(
            np.isfinite(values).all()
            and float(np.dot(values, values)) > 1e-12
        )

    def fallback_normal(index: int) -> Any:
        for values in (ef_source_normals, ef_normals_fallback):
            if values is not None and index < len(values):
                candidate = np.asarray(values[index], dtype=np.float32)
                if usable_normal(candidate):
                    return candidate
        return np.asarray((0.0, 0.0, 1.0), dtype=np.float32)

    off_sources = off_index.source_values
    for name, data_type in (
        ('Tangent', 'FLOAT_VECTOR'),
        ('TangentSign', 'FLOAT'),
        ('SourceNormal', 'FLOAT_VECTOR'),
    ):
        source_values = off_sources.get(name)
        if source_values is None:
            continue
        if data_type == 'FLOAT_VECTOR':
            if name == 'SourceNormal' and ef_normals_fallback is not None:
                out_arr = ef_normals_fallback.copy()
            else:
                out_arr = np.zeros((n_ef, 3), dtype=np.float32)
            out_arr[matched_mask] = source_values[matched_src]
        else:
            out_arr = np.ones(n_ef, dtype=np.float32)
            out_arr[matched_mask] = source_values[matched_src]
        if name == 'SourceNormal':
            lengths = np.linalg.norm(out_arr, axis=1)
            bad_rows = np.flatnonzero(
                (~np.isfinite(lengths)) | (lengths <= 1e-6)
            )
            for index in bad_rows:
                out_arr[index] = fallback_normal(int(index))
            lengths = np.linalg.norm(out_arr, axis=1)
            nonzero = lengths > 1e-6
            out_arr[nonzero] = out_arr[nonzero] / lengths[nonzero][:, None]
            normalized_source_normals = out_arr
        write_points_np(ef.data, name, data_type, out_arr)
        transferred.append(name)

    if normalized_source_normals is not None:
        from studio.pipeline.blender.export.transfer import (
            record_normal_baseline,
        )

        ef.data.normals_split_custom_set_from_vertices(normalized_source_normals)
        ef.data.update()
        record_normal_baseline(ef.data)
    return {
        'coverage': coverage,
        'applied': bool(transferred),
        'attributes': transferred,
        'matches': match_counts,
    }
