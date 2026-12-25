"""UV-sampled cutout masks: pixel-level alpha-test partitioning and geometry fallback.

EFMI mods frequently keep one base body or garment draw and bind state-dependent
UV cutout masks (``ps-t61``, ``ps-t116``, ``Resource*FXMap*``, ``Cutout``) across
outfit switch combinations to discard pixels in the pixel shader
(``if (FXMap.a < 1.0) discard``).

In Endfield's Unity/D3D11 runtime, raw ``VB1`` ``TEXCOORD0``, official
``EFFMESH`` (``eiem_coordinate_space = 'unity-y-up-left-handed'``), and
``EFF_Blender`` ``UV0`` all share the same native UV convention where
``v = 0.0`` addresses row ``0`` of a D3D11/DDS texture and ``v = 1.0``
addresses row ``H - 1`` (matching RabbitFX HLSL
``int2(float2(width, height) * uv)`` with **no** V-flip).

This module:
1. Decodes cutout mask planes and accurately tests whether a mask touches any
   pixel inside a mesh's UV triangles (via a 2D summed-area table + barycentric
   and interior pixel checks).
2. Partitions the switch domain using last-write-wins semantics, dropping
   100%-masked states cleanly.
3. Supports **pixel-level alpha-test** partitioning for compatible
   ``HGRP/CharacterNPR`` materials (preserving exact geometry and 4K/8K lace
   edges via ``_EnableAlphaTest=1`` + baked ``_BaseMap.a``), and retains
   lossless compacted **geometry-level triangle culling** as fallback for
   skin/stocking/non-alpha-test shaders where ``_BaseMap.a`` carries shading
   data rather than opacity.
"""
from __future__ import annotations

from collections.abc import Iterable
from collections.abc import Mapping
from collections.abc import Sequence
import json
import math
import re
from pathlib import Path
from typing import Any

import numpy as np

from studio.pipeline.blender.export.conditions import Box
from studio.pipeline.blender.export.conditions import FALSE
from studio.pipeline.blender.export.conditions import and_condition_boxes
from studio.pipeline.blender.export.conditions import combine_conditions
from studio.pipeline.blender.export.conditions import disjoint_condition_boxes
from studio.pipeline.blender.export.conditions import or_condition_boxes
from studio.pipeline.blender.export.conditions import subtract_condition_boxes
from studio.pipeline.blender.export.textures import _decode_rgba
from studio.pipeline.blender.export.transfer import record_normal_baseline


def threshold_to_uint8_cutoff(
    threshold: float | None,
    default: int = 128,
) -> int:
    """Convert a normalized alpha-test threshold in ``[0, 1]`` to uint8 ``[1, 255]``.

    Examples:
        ``0.995`` -> ``254``, ``0.5`` -> ``128``, ``None`` -> ``default``.
    """
    fallback = max(1, min(255, int(default)))
    if threshold is None:
        return fallback
    value = float(threshold)
    if not math.isfinite(value):
        return fallback
    return max(1, min(255, int(round(value * 255.0))))


def should_block_cutout_for_gradient(
    mask_plane: np.ndarray,
    tri_uv: np.ndarray | None = None,
    *,
    gradient_ratio_limit: float = 0.01,
) -> tuple[bool, float]:
    """Return (blocked, raw intermediate share) without counting sparse AA as a ramp."""
    from studio.pipeline.efmi.shader_probe import analyze_mask_histogram

    hist = analyze_mask_histogram(mask_plane, tri_uv)
    blocked = hist.intermediate_ratio >= gradient_ratio_limit and not hist.is_edge_antialiased
    return blocked, hist.intermediate_ratio


def gradient_cutout_diagnostic(draw_name: str, resource: str, ratio: float) -> dict[str, Any]:
    """Explain skipping the extra clip without assuming how the material was baked."""
    return {
        'draw_name': draw_name,
        'layer': f'cutout:{resource}',
        'capability': 'alpha_test',
        'tier': 'unsupported',
        'effect_summary': (
            f'{resource}: skipped extra binary clipping of a gradient mask / '
            '渐变遮罩未追加二值裁切'
        ),
        'why_not_exact': (
            f'{ratio:.2%} intermediate texels; a binary test cannot preserve partial opacity / '
            f'中间值纹素占 {ratio:.2%}，二值裁切无法保留半透明度'
        ),
        'what_is_lost': (
            'No separate mask discard or per-pixel layer compositing in the cutout pass / '
            '裁切阶段不单独执行遮罩丢弃或逐像素多层合成'
        ),
        'applied_fallback': (
            'Keep the current geometry, material and any baked opacity; no additional alpha test / '
            '保留现有几何、材质和已烘焙的不透明度，不追加 alpha test'
        ),
        'evidence': [f'mask_resource={resource}', f'mask_intermediate_ratio={ratio:.5f}'],
    }


def extract_cutout_plane(mask_rgba: np.ndarray) -> np.ndarray:
    """Select the 2D uint8 cutout channel from a decoded ``HxWx4`` RGBA mask.

    RabbitFX ``FXMap`` / ``ps-t61`` / ``ps-t116`` cutouts store coverage in
    alpha (``255`` visible, ``0`` discarded; BC7 blocks may quantize ``0`` to
    ``1..8``).  When alpha is uniformly ``255`` and RGB carries a grayscale
    mask, fall back to the red channel.
    """
    if mask_rgba.ndim != 3 or mask_rgba.shape[2] < 4:
        raise ValueError(f'expected HxWx4 RGBA mask, got {mask_rgba.shape}')
    alpha = mask_rgba[..., 3]
    a_min = int(alpha.min())
    a_max = int(alpha.max())
    if a_min < 128 < a_max or a_max < 128:
        return alpha
    red = mask_rgba[..., 0]
    r_min = int(red.min())
    r_max = int(red.max())
    if r_min < 128 < r_max or (a_min >= 250 and r_max < 128):
        return red
    return alpha


def _wrap_dx_uv(coord: np.ndarray) -> np.ndarray:
    """Wrap UV coordinates outside ``[0, 1]`` while preserving exact ``1.0``."""
    out = np.asarray(coord, dtype=np.float32).copy()
    bad = ~np.isfinite(out)
    if bad.any():
        out[bad] = 0.0
    outside = (out < 0.0) | (out > 1.0)
    if outside.any():
        out[outside] = out[outside] - np.floor(out[outside])
    return np.clip(out, 0.0, 1.0)


def compute_kept_triangle_mask(
    tri_uv: np.ndarray,
    mask_plane: np.ndarray,
    *,
    cutoff: int = 128,
    flip_v: bool = False,
) -> np.ndarray:
    """Return boolean ``(T,)`` array of triangles kept after UV cutout culling.

    Args:
        tri_uv: ``(T, 3, 2)`` float32 loop UVs in native Unity/D3D11 UV0 space
            (``v = 0`` samples ``mask_plane[0, :]``).  Set ``flip_v=True`` only
            when passing Blender bottom-up UVs (``eiem_coordinate_space == 'Blender'``).
        mask_plane: ``(H, W)`` uint8 cutout coverage plane (``>= cutoff`` keeps).
        cutoff: Alpha-test threshold in ``[1, 255]`` (default ``128`` = ``0.5``).
        flip_v: Whether to apply ``1.0 - v`` before sampling ``mask_plane``.

    Returns:
        Boolean ``(T,)`` mask where ``True`` retains the triangle and ``False``
        culls it.
    """
    ntris = len(tri_uv)
    if ntris == 0:
        return np.ones(0, dtype=bool)
    height, width = mask_plane.shape[:2]
    if height <= 0 or width <= 0:
        return np.ones(ntris, dtype=bool)

    u_raw = tri_uv[:, :, 0]
    v_raw = tri_uv[:, :, 1]
    uc = u_raw.mean(axis=1, keepdims=True)
    vc = v_raw.mean(axis=1, keepdims=True)

    all_u = _wrap_dx_uv(np.concatenate([u_raw, uc], axis=1))
    v_cat = np.concatenate([v_raw, vc], axis=1)
    all_v = _wrap_dx_uv(1.0 - v_cat if flip_v else v_cat)

    px = np.clip((all_u * width).astype(np.int32), 0, width - 1)
    py = np.clip((all_v * height).astype(np.int32), 0, height - 1)

    samples = mask_plane[py, px]  # (T, 4): v0, v1, v2, centroid
    below = samples < cutoff
    all_verts_masked = below[:, 0] & below[:, 1] & below[:, 2]
    centroid_and_two = (samples[:, 3] < max(1, cutoff // 2)) & (
        below[:, :3].sum(axis=1) >= 2
    )
    culled = all_verts_masked | centroid_and_two
    return ~culled


def _masked_sat(
    mask_plane: np.ndarray,
    cutoff: int,
    sat_cache: dict[tuple[int, int], np.ndarray] | None = None,
) -> np.ndarray:
    """Return ``(H+1, W+1)`` 2D prefix-sum table of ``(mask_plane < cutoff)``."""
    key = (id(mask_plane), int(cutoff))
    if sat_cache is not None and key in sat_cache:
        return sat_cache[key]
    h, w = mask_plane.shape[:2]
    sat = np.zeros((h + 1, w + 1), dtype=np.int32)
    sat[1:, 1:] = (mask_plane < cutoff).astype(np.int32)
    np.cumsum(sat[1:, 1:], axis=0, out=sat[1:, 1:])
    np.cumsum(sat[1:, 1:], axis=1, out=sat[1:, 1:])
    if sat_cache is not None:
        sat_cache[key] = sat
    return sat


def _sample_triangle_10pt(
    tri_uv: np.ndarray,
    mask_plane: np.ndarray,
    *,
    flip_v: bool = False,
) -> np.ndarray:
    """Sample ``mask_plane`` at 10 barycentric points per triangle ``(T, 10)``."""
    height, width = mask_plane.shape[:2]
    v0 = tri_uv[:, 0, :]
    v1 = tri_uv[:, 1, :]
    v2 = tri_uv[:, 2, :]
    pts = np.stack(
        [
            v0,
            v1,
            v2,
            0.5 * (v0 + v1),
            0.5 * (v1 + v2),
            0.5 * (v2 + v0),
            (v0 + v1 + v2) / 3.0,
            (2.0 * v0 + v1 + v2) / 4.0,
            (v0 + 2.0 * v1 + v2) / 4.0,
            (v0 + v1 + 2.0 * v2) / 4.0,
        ],
        axis=1,
    )  # (T, 10, 2)
    all_u = _wrap_dx_uv(pts[:, :, 0])
    all_v = _wrap_dx_uv(1.0 - pts[:, :, 1] if flip_v else pts[:, :, 1])
    px = np.clip((all_u * width).astype(np.int32), 0, width - 1)
    py = np.clip((all_v * height).astype(np.int32), 0, height - 1)
    return mask_plane[py, px]


def cutout_mask_touches_mesh(
    tri_uv: np.ndarray,
    mask_plane: np.ndarray,
    *,
    cutoff: int = 128,
    flip_v: bool = False,
    sat_cache: dict[tuple[int, int], np.ndarray] | None = None,
) -> bool:
    """Return True if ``mask_plane < cutoff`` intersects any triangle in ``tri_uv``.

    Uses a 2D summed-area table (SAT) to reject non-overlapping UV regions in
    O(T) with zero false positives, then verifies hits with 10-point barycentric
    sampling and an exact interior pixel check for any remaining bbox-overlapping
    triangles.
    """
    ntris = len(tri_uv)
    if ntris == 0:
        return False
    height, width = mask_plane.shape[:2]
    if height <= 0 or width <= 0:
        return False
    if not bool((mask_plane < cutoff).any()):
        return False

    u_raw = np.asarray(tri_uv[:, :, 0], dtype=np.float32)
    v_raw = np.asarray(tri_uv[:, :, 1], dtype=np.float32)
    v_eff = 1.0 - v_raw if flip_v else v_raw
    finite = np.isfinite(u_raw).all(axis=1) & np.isfinite(v_eff).all(axis=1)
    if not bool(finite.any()):
        return False

    u_min = u_raw.min(axis=1)
    u_max = u_raw.max(axis=1)
    v_min = v_eff.min(axis=1)
    v_max = v_eff.max(axis=1)

    # Triangles contained within a single [0, 1] tile can be tested exactly via SAT.
    in_tile = (
        finite
        & (u_min >= 0.0)
        & (u_max <= 1.0)
        & (v_min >= 0.0)
        & (v_max <= 1.0)
    )
    candidate = np.zeros(ntris, dtype=bool)
    candidate[~in_tile & finite] = True
    if bool(in_tile.any()):
        sat = _masked_sat(mask_plane, cutoff, sat_cache)
        x0 = np.clip((u_min[in_tile] * width).astype(np.int32), 0, width - 1)
        x1 = np.clip((u_max[in_tile] * width).astype(np.int32), 0, width - 1)
        y0 = np.clip((v_min[in_tile] * height).astype(np.int32), 0, height - 1)
        y1 = np.clip((v_max[in_tile] * height).astype(np.int32), 0, height - 1)
        counts = (
            sat[y1 + 1, x1 + 1]
            - sat[y0, x1 + 1]
            - sat[y1 + 1, x0]
            + sat[y0, x0]
        )
        candidate[in_tile] = counts > 0

    if not bool(candidate.any()):
        return False

    cand_uv = tri_uv[candidate]
    samples = _sample_triangle_10pt(cand_uv, mask_plane, flip_v=flip_v)
    if bool((samples < cutoff).any()):
        return True

    # Final exact interior check for in-tile triangles whose bbox hit masked
    # pixels that fell between the 10 barycentric probe points.
    cand_indices = np.flatnonzero(candidate & in_tile)
    for idx in cand_indices[:4096]:
        tri = tri_uv[idx]
        ux = tri[:, 0]
        vy = 1.0 - tri[:, 1] if flip_v else tri[:, 1]
        px0 = max(0, min(width - 1, int(ux.min() * width)))
        px1 = max(0, min(width - 1, int(ux.max() * width)))
        py0 = max(0, min(height - 1, int(vy.min() * height)))
        py1 = max(0, min(height - 1, int(vy.max() * height)))
        sub = mask_plane[py0 : py1 + 1, px0 : px1 + 1]
        ys, xs = np.nonzero(sub < cutoff)
        if xs.size == 0:
            continue
        pu = (xs + px0 + 0.5) / width
        pv = (ys + py0 + 0.5) / height
        # Barycentric point-in-triangle test.
        ax, ay = float(ux[0]), float(vy[0])
        bx, by = float(ux[1]), float(vy[1])
        cx, cy = float(ux[2]), float(vy[2])
        denom = (by - cy) * (ax - cx) + (cx - bx) * (ay - cy)
        if abs(denom) < 1e-12:
            continue
        w0 = ((by - cy) * (pu - cx) + (cx - bx) * (pv - cy)) / denom
        w1 = ((cy - ay) * (pu - cx) + (ax - cx) * (pv - cy)) / denom
        w2 = 1.0 - w0 - w1
        if bool(((w0 >= -1e-4) & (w1 >= -1e-4) & (w2 >= -1e-4)).any()):
            return True
    return False


AUTO_CUTOUT_VARIANT_THRESHOLD = 4
AUTO_CUTOUT_MULTI_VARIANT_MAX_DIM = 2048


def resolve_cutout_bake_max_dim(
    requested_max_dim: int,
    variant_count: int,
    *,
    auto_threshold: int = AUTO_CUTOUT_VARIANT_THRESHOLD,
    auto_cap: int = AUTO_CUTOUT_MULTI_VARIANT_MAX_DIM,
) -> int:
    """Resolve the effective pixel cap for baked ``Cutout_*.dds`` textures.

    - ``requested_max_dim < 0``: disable capping (always keep source size).
    - ``requested_max_dim > 0``: cap every baked cutout texture at this edge.
    - ``requested_max_dim == 0`` (auto): keep full resolution for small fan-out
      and automatically cap at ``auto_cap`` (2048px) once a base texture spawns
      ``>= auto_threshold`` (4) distinct cutout variants.
    """
    req = int(requested_max_dim)
    if req < 0:
        return 0
    if req > 0:
        return req
    if int(variant_count) >= int(auto_threshold):
        return int(auto_cap)
    return 0


def cutout_masks_equivalent_on_mesh(
    tri_uv: np.ndarray,
    plane_a: np.ndarray,
    plane_b: np.ndarray,
    *,
    cutoff: int = 128,
    flip_v: bool = False,
    exact: bool = False,
) -> bool:
    """Return True if ``plane_a`` and ``plane_b`` agree on every pixel inside ``tri_uv``."""
    if plane_a is plane_b:
        return True
    if plane_a.shape != plane_b.shape:
        return False
    if exact:
        diff = plane_a != plane_b
    else:
        diff = (plane_a < cutoff) != (plane_b < cutoff)
    if not bool(diff.any()):
        return True
    diff_mask = np.where(diff, np.uint8(0), np.uint8(255))
    return not cutout_mask_touches_mesh(
        tri_uv, diff_mask, cutoff=128, flip_v=flip_v
    )


def cutout_mask_is_triangle_clean(
    tri_uv: np.ndarray,
    mask_plane: np.ndarray,
    *,
    cutoff: int = 128,
    flip_v: bool = False,
    sat_cache: dict[tuple[int, int], np.ndarray] | None = None,
) -> bool:
    """Return True iff every triangle in ``tri_uv`` is 100% kept or 100% masked.

    When True, geometry-level triangle culling is pixel-identical to baking a
    per-variant alpha-test texture and produces zero extra ``Cutout_*.dds``.
    """
    ntris = len(tri_uv)
    if ntris == 0:
        return True
    keep = compute_kept_triangle_mask(
        tri_uv, mask_plane, cutoff=cutoff, flip_v=flip_v
    )
    if bool(keep.any()) and cutout_mask_touches_mesh(
        tri_uv[keep],
        mask_plane,
        cutoff=cutoff,
        flip_v=flip_v,
        sat_cache=sat_cache,
    ):
        return False
    culled = ~keep
    if bool(culled.any()):
        inv_mask = (255 - np.asarray(mask_plane, dtype=np.uint8)).astype(
            np.uint8
        )
        inv_cutoff = max(1, min(255, 256 - int(cutoff)))
        if cutout_mask_touches_mesh(
            tri_uv[culled],
            inv_mask,
            cutoff=inv_cutoff,
            flip_v=flip_v,
        ):
            return False
    return True


def _assign_cutout_resources(
    draw_boxes: list[Box],
    cutout_refs: Sequence[tuple[Any, str]],
    switch_domains: Mapping[str, Sequence[int]],
    defaults: Mapping[str, int | float] | None = None,
    dynamic: Iterable[str] | None = None,
    toggle_aliases: Mapping[str, Any] | None = None,
    *,
    persist_variables: Iterable[str] | None = None,
    time_variables: Iterable[str] | None = None,
    float_switch_domains: Mapping[str, Sequence[float]] | None = None,
) -> list[tuple[list[Box], str]]:
    """Resolve last-write-wins ``(boxes, resource_name)`` cutout assignments."""
    remaining = [dict(b) for b in draw_boxes]
    assigned: list[tuple[list[Box], str]] = []

    for raw_cond, res_name in reversed(list(cutout_refs)):
        if not remaining:
            break
        res_clean = str(res_name or '').strip()
        if isinstance(raw_cond, str):
            cond_text = raw_cond.strip()
        elif isinstance(raw_cond, Iterable):
            cond_text = combine_conditions([str(x) for x in raw_cond])
        else:
            cond_text = ''

        if cond_text:
            c_boxes = disjoint_condition_boxes(
                cond_text,
                switch_domains,
                defaults=defaults,
                dynamic=dynamic,
                toggle_aliases=toggle_aliases,
                persist_variables=persist_variables,
            time_variables=time_variables,
                float_switch_domains=float_switch_domains,
            )
            if c_boxes == FALSE:
                continue
            if c_boxes is None:
                c_boxes = [{}]
        else:
            c_boxes = [{}]

        hit = and_condition_boxes(remaining, c_boxes, switch_domains)
        if not hit:
            continue
        remaining = subtract_condition_boxes(remaining, hit, switch_domains)
        if res_clean and res_clean.lower() != 'null':
            assigned.append((hit, res_clean))
        else:
            assigned.append((hit, ''))

    if remaining:
        assigned.append((remaining, ''))
    return assigned


def partition_cutout_states(
    draw_boxes: list[Box],
    cutout_refs: Sequence[tuple[Any, str]],
    tri_uv: np.ndarray,
    resolve_mask_plane: Any,
    switch_domains: Mapping[str, Sequence[int]],
    defaults: Mapping[str, int | float] | None = None,
    dynamic: Iterable[str] | None = None,
    toggle_aliases: Mapping[str, Any] | None = None,
    *,
    persist_variables: Iterable[str] | None = None,
    time_variables: Iterable[str] | None = None,
    float_switch_domains: Mapping[str, Sequence[float]] | None = None,
    flip_v: bool = False,
) -> list[tuple[list[Box], np.ndarray | None, list[str]]]:
    """Partition ``draw_boxes`` by active cutout masks using last-write-wins.

    States whose cutout masks produce the exact same kept triangle bitmask are
    coalesced into minimal disjoint box covers.  States where 100% of triangles
    are culled are dropped completely.
    """
    ntris = len(tri_uv)
    if ntris == 0 or not draw_boxes or not cutout_refs:
        return [(draw_boxes, None, [])]

    assigned = _assign_cutout_resources(
        draw_boxes,
        cutout_refs,
        switch_domains,
        defaults=defaults,
        dynamic=dynamic,
        toggle_aliases=toggle_aliases,
        persist_variables=persist_variables,
            time_variables=time_variables,
        float_switch_domains=float_switch_domains,
    )

    # Evaluate kept triangle masks per unique resource and group by bitmask.
    plane_cache: dict[str, np.ndarray | None] = {}
    keep_by_res: dict[str, np.ndarray | None] = {'': None}
    for _boxes, res_name in assigned:
        if not res_name or res_name in keep_by_res:
            continue
        if res_name not in plane_cache:
            plane_cache[res_name] = resolve_mask_plane(res_name)
        plane = plane_cache[res_name]
        if plane is None:
            keep_by_res[res_name] = None
        else:
            keep = compute_kept_triangle_mask(tri_uv, plane, flip_v=flip_v)
            keep_by_res[res_name] = None if bool(keep.all()) else keep

    grouped_boxes: dict[bytes, list[Box]] = {}
    grouped_mask: dict[bytes, np.ndarray | None] = {}
    grouped_res: dict[bytes, list[str]] = {}
    full_key = b'__FULL__'

    for boxes, res_name in reversed(assigned):
        keep = keep_by_res.get(res_name)
        if keep is not None and not bool(keep.any()):
            # 100% of triangles culled in these states -> emit nothing!
            continue
        sig = full_key if keep is None else keep.tobytes()
        if sig in grouped_boxes:
            grouped_boxes[sig] = or_condition_boxes(
                grouped_boxes[sig], boxes, switch_domains
            )
        else:
            grouped_boxes[sig] = [dict(b) for b in boxes]
            grouped_mask[sig] = keep
            grouped_res[sig] = []
        if res_name and res_name not in grouped_res[sig]:
            grouped_res[sig].append(res_name)

    return [
        (grouped_boxes[sig], grouped_mask[sig], grouped_res[sig])
        for sig in grouped_boxes
    ]


def assign_pixel_cutout_material(obj: Any, slot: int, original: Any, baked: Any) -> None:
    """Install this cell's material, not the first cell's inherited mask.

    The first variant reuses the source object. A later copy can therefore
    start with its sibling's alpha-test material even when its own mask does
    not touch this mesh. Restore the original material and its alpha state.
    """
    obj.data.materials[slot] = original if baked is None else baked
    if baked is not None:
        obj['efmi_cutout_applied'] = True
    elif 'efmi_cutout_applied' in obj:
        del obj['efmi_cutout_applied']


def partition_pixel_cutout_states(
    draw_boxes: list[Box],
    cutout_refs: Sequence[tuple[Any, str]],
    tri_uv: np.ndarray,
    resolve_mask_plane: Any,
    switch_domains: Mapping[str, Sequence[int]],
    defaults: Mapping[str, int | float] | None = None,
    dynamic: Iterable[str] | None = None,
    toggle_aliases: Mapping[str, Any] | None = None,
    *,
    persist_variables: Iterable[str] | None = None,
    time_variables: Iterable[str] | None = None,
    float_switch_domains: Mapping[str, Sequence[float]] | None = None,
    cutoff: int = 128,
    flip_v: bool = False,
    sat_cache: dict[tuple[int, int], np.ndarray] | None = None,
    exact_alpha: bool = False,
) -> list[tuple[list[Box], str]]:
    """Partition ``draw_boxes`` for pixel-level alpha-test cutout baking.

    Returns ``[(boxes, mask_resource_name), ...]`` where:
    - States whose mask does not touch any pixel inside ``tri_uv`` coalesce
      under ``''`` (leave base material untouched).
    - States where 100% of triangles are fully masked (all 10 barycentric probe
      points per triangle ``< cutoff``) are dropped completely.
    - Partially masked states retain intact geometry and carry the active
      ``mask_resource_name`` for pixel-level ``_EnableAlphaTest`` baking; masks
      that are pixel-identical on every triangle of ``tri_uv`` coalesce onto the
      same canonical ``mask_resource_name`` to avoid baking duplicate textures.
    """
    ntris = len(tri_uv)
    if ntris == 0 or not draw_boxes or not cutout_refs:
        return [(draw_boxes, '')]

    assigned = _assign_cutout_resources(
        draw_boxes,
        cutout_refs,
        switch_domains,
        defaults=defaults,
        dynamic=dynamic,
        toggle_aliases=toggle_aliases,
        persist_variables=persist_variables,
        time_variables=time_variables,
        float_switch_domains=float_switch_domains,
    )

    # Classify each referenced cutout resource on this mesh:
    # 'none' (untouched), 'drop' (100% masked), or 'pixel' (partial mask).
    plane_cache: dict[str, np.ndarray | None] = {}
    status_by_res: dict[str, str] = {'': 'none'}
    canonical_by_res: dict[str, str] = {'': ''}
    canonical_planes: list[tuple[str, np.ndarray]] = []
    for _boxes, res_name in assigned:
        if not res_name or res_name in status_by_res:
            continue
        if res_name not in plane_cache:
            plane_cache[res_name] = resolve_mask_plane(res_name)
        plane = plane_cache[res_name]
        if plane is None or not cutout_mask_touches_mesh(
            tri_uv, plane, cutoff=cutoff, flip_v=flip_v, sat_cache=sat_cache
        ):
            status_by_res[res_name] = 'none'
            canonical_by_res[res_name] = ''
            continue
        samples = _sample_triangle_10pt(tri_uv, plane, flip_v=flip_v)
        if not bool((samples >= cutoff).any()):
            status_by_res[res_name] = 'drop'
        else:
            status_by_res[res_name] = 'pixel'
            matched = ''
            for canon_name, canon_plane in canonical_planes:
                if cutout_masks_equivalent_on_mesh(
                    tri_uv,
                    canon_plane,
                    plane,
                    cutoff=cutoff,
                    flip_v=flip_v,
                    exact=exact_alpha,
                ):
                    matched = canon_name
                    break
            if matched:
                canonical_by_res[res_name] = matched
            else:
                canonical_by_res[res_name] = res_name
                canonical_planes.append((res_name, plane))

    grouped_boxes: dict[str, list[Box]] = {}
    for boxes, res_name in reversed(assigned):
        st = status_by_res.get(res_name, 'none')
        if st == 'drop':
            continue
        key = canonical_by_res.get(res_name, res_name) if st == 'pixel' else ''
        if key in grouped_boxes:
            grouped_boxes[key] = or_condition_boxes(
                grouped_boxes[key], boxes, switch_domains
            )
        else:
            grouped_boxes[key] = [dict(b) for b in boxes]

    return [(grouped_boxes[key], key) for key in grouped_boxes]


def build_culled_blender_object(
    bpy: Any,
    source_obj: Any,
    keep_poly_mask: np.ndarray,
    new_name: str,
) -> Any:
    """Create a compacted copy of ``source_obj`` keeping ``keep_poly_mask``."""
    src_me = source_obj.data
    n_polys = len(src_me.polygons)
    n_verts = len(src_me.vertices)
    n_loops = len(src_me.loops)
    if len(keep_poly_mask) != n_polys:
        raise ValueError(
            f'{source_obj.name}: polygon mask length {len(keep_poly_mask)} != {n_polys}'
        )

    poly_verts = np.empty(n_polys * 3, dtype=np.int32)
    src_me.polygons.foreach_get('vertices', poly_verts)
    poly_verts = poly_verts.reshape(n_polys, 3)

    loop_starts = np.empty(n_polys, dtype=np.int32)
    src_me.polygons.foreach_get('loop_start', loop_starts)
    poly_loops = (
        loop_starts[:, None] + np.arange(3, dtype=np.int32)[None, :]
    )  # (P, 3)

    mat_indices = np.empty(n_polys, dtype=np.int32)
    src_me.polygons.foreach_get('material_index', mat_indices)

    kept_poly_verts = poly_verts[keep_poly_mask]
    kept_loops = poly_loops[keep_poly_mask].ravel()
    kept_mat_indices = mat_indices[keep_poly_mask]

    used_v, inverse = np.unique(kept_poly_verts.ravel(), return_inverse=True)
    new_faces = inverse.reshape(-1, 3)
    n_new_verts = len(used_v)
    n_new_polys = len(new_faces)

    src_co = np.empty(n_verts * 3, dtype=np.float32)
    src_me.vertices.foreach_get('co', src_co)
    new_co = src_co.reshape(n_verts, 3)[used_v]

    new_me = bpy.data.meshes.new(new_name[:60])
    new_me.from_pydata(
        new_co.astype(np.float64).tolist(),
        [],
        new_faces.astype(np.uint32).tolist(),
    )
    new_me.polygons.foreach_set(
        'use_smooth', np.ones(n_new_polys, dtype=np.int8)
    )
    new_me.polygons.foreach_set('material_index', kept_mat_indices)
    new_me.validate(verbose=False)
    new_me.update()

    for slot in source_obj.material_slots:
        new_me.materials.append(slot.material)

    # Copy UV layers (`UV0`, `UV2`, etc.).
    for src_uv in src_me.uv_layers:
        uv_buf = np.empty(n_loops * 2, dtype=np.float32)
        src_uv.data.foreach_get('uv', uv_buf)
        uv_kept = uv_buf.reshape(n_loops, 2)[kept_loops].ravel()
        dst_uv = new_me.uv_layers.new(name=src_uv.name)
        dst_uv.data.foreach_set('uv', uv_kept)
        if src_uv.active:
            dst_uv.active = True
        if src_uv.active_render:
            dst_uv.active_render = True

    # Copy custom POINT attributes (`Tangent`, `TangentSign`, `SourceNormal`,
    # and the `UV<n>_ZW` halves of 4D UV channels).
    extra_names = sorted(
        attr.name for attr in src_me.attributes
        if re.fullmatch(r'UV\d_ZW|EFF_Morph(?:Normal|Tangent)_\d+', attr.name)
    )
    for attr_name in ('Tangent', 'TangentSign', 'SourceNormal', 'efmi_morph_vertex', *extra_names):
        src_attr = src_me.attributes.get(attr_name)
        if src_attr is None or src_attr.domain != 'POINT':
            continue
        dtype = src_attr.data_type
        dst_attr = new_me.attributes.new(
            name=attr_name, type=dtype, domain='POINT'
        )
        if dtype == 'FLOAT_VECTOR':
            buf = np.empty(n_verts * 3, dtype=np.float32)
            src_attr.data.foreach_get('vector', buf)
            dst_attr.data.foreach_set(
                'vector',
                np.ascontiguousarray(buf.reshape(n_verts, 3)[used_v]).ravel(),
            )
        elif dtype == 'FLOAT2':
            buf = np.empty(n_verts * 2, dtype=np.float32)
            src_attr.data.foreach_get('vector', buf)
            dst_attr.data.foreach_set(
                'vector',
                np.ascontiguousarray(buf.reshape(n_verts, 2)[used_v]).ravel(),
            )
        elif dtype in ('FLOAT', 'INT'):
            buf = np.empty(n_verts, dtype=np.float32 if dtype == 'FLOAT' else np.int32)
            src_attr.data.foreach_get('value', buf)
            dst_attr.data.foreach_set(
                'value', np.ascontiguousarray(buf[used_v]).ravel()
            )

    # Copy custom split normals per loop corner and refresh normal baseline CRC.
    try:
        cn = np.empty(n_loops * 3, dtype=np.float32)
        src_me.corner_normals.foreach_get('vector', cn)
        kept_cn = cn.reshape(n_loops, 3)[kept_loops]
        new_me.normals_split_custom_set([tuple(v) for v in kept_cn])
        new_me.update()
        if new_me.attributes.get('SourceNormal') is not None:
            record_normal_baseline(new_me)
    except Exception:
        pass

    for key in src_me.keys():
        if key in ('eiem_control_id', 'eiem_control_owner', 'eiem_normal_baseline_crc'):
            continue
        if key.startswith(('eiem_', 'author_')):
            new_me[key] = src_me[key]

    src_group_names = [g.name for g in source_obj.vertex_groups]
    new_obj = source_obj.copy()
    new_obj.data = new_me
    new_obj.name = new_name
    for stale in ('eiem_part_section', 'eiem_controls_mesh_id'):
        if stale in new_obj:
            del new_obj[stale]
    new_obj['efmi_cutout_applied'] = True

    # Copy vertex-group weights for `used_v` (preserving group order & slot JSON!).
    # In Blender 4.0+/5.2, vertex_group_names live on Mesh (`obj.data`), so
    # assigning a freshly created `new_me` leaves `new_obj.vertex_groups` empty
    # until recreated in exact index order.
    if src_group_names:
        if not new_obj.vertex_groups:
            for g_name in src_group_names:
                new_obj.vertex_groups.new(name=g_name)
        batches: dict[tuple[int, float], list[int]] = {}
        for new_vi, old_vi in enumerate(used_v.tolist()):
            for elem in src_me.vertices[old_vi].groups:
                w_val = float(elem.weight)
                if w_val > 0.0:
                    batches.setdefault((int(elem.group), w_val), []).append(new_vi)
        vgroups_by_idx = {g.index: g for g in new_obj.vertex_groups}
        for (g_idx, w_val), v_ids in sorted(batches.items()):
            grp = vgroups_by_idx.get(g_idx)
            if grp is not None:
                grp.add(v_ids, w_val, 'REPLACE')

    # Copy shape keys (`Basis` + all relative/multi-frame morph targets).
    if src_me.shape_keys and src_me.shape_keys.key_blocks:
        for block in src_me.shape_keys.key_blocks:
            dst_block = new_obj.shape_key_add(name=block.name, from_mix=False)
            b_co = np.empty(n_verts * 3, dtype=np.float32)
            block.data.foreach_get('co', b_co)
            dst_co = np.ascontiguousarray(
                b_co.reshape(n_verts, 3)[used_v], dtype=np.float32
            ).ravel()
            dst_block.data.foreach_set('co', dst_co)
            dst_block.slider_min = block.slider_min
            dst_block.slider_max = block.slider_max
            dst_block.value = block.value

    link_col = (
        source_obj.users_collection[0]
        if source_obj.users_collection
        else bpy.context.scene.collection
    )
    link_col.objects.link(new_obj)
    new_obj.hide_render = False
    try:
        new_obj.hide_set(False)
    except RuntimeError:
        pass
    return new_obj


def extract_object_triangle_uvs(obj: Any) -> np.ndarray | None:
    """Return ``(P, 3, 2)`` native Unity/D3D11 ``UV0`` coordinates for ``obj``.

    Reconstructed EFMI meshes and imported official EFF meshes use
    ``eiem_coordinate_space = 'unity-y-up-left-handed'``, where ``UV0`` is
    already in native D3D11/DDS space (``v = 0`` -> row ``0``).  If a mesh
    explicitly declares ``eiem_coordinate_space == 'Blender'``, V is flipped
    to match ``EFF_Blender/nativepack/mesh.py:game_texture_coordinates``.
    """
    me = obj.data
    n_polys = len(me.polygons)
    n_loops = len(me.loops)
    if n_polys == 0 or n_loops != n_polys * 3:
        return None
    uv_layer = me.uv_layers.get('UV0')
    if uv_layer is None and len(me.uv_layers):
        uv_layer = me.uv_layers[0]
    if uv_layer is None:
        return None
    uv_buf = np.empty(n_loops * 2, dtype=np.float32)
    uv_layer.data.foreach_get('uv', uv_buf)
    tri_uv = uv_buf.reshape(n_polys, 3, 2)
    coord = str(me.get('eiem_coordinate_space', 'unity-y-up-left-handed'))
    if coord == 'Blender':
        tri_uv = tri_uv.copy()
        tri_uv[:, :, 1] = 1.0 - tri_uv[:, :, 1]
    return tri_uv


def load_cutout_plane_from_resource(
    res_name: str,
    efmi_resources: Mapping[str, Any],
    mod_root: Path,
    plane_cache: dict[str, np.ndarray | None],
) -> np.ndarray | None:
    """Resolve ``res_name`` via ``efmi_resources`` and decode its cutout plane."""
    if res_name in plane_cache:
        return plane_cache[res_name]
    info = efmi_resources.get(res_name)
    if info is None:
        for k, v in efmi_resources.items():
            if str(k).casefold() == res_name.casefold():
                info = v
                break
    rel = ''
    if isinstance(info, dict):
        rel = str(info.get('normalized_filename') or info.get('filename') or '')
    if not rel:
        plane_cache[res_name] = None
        return None
    full_path = (mod_root / rel).resolve()
    if not full_path.is_file():
        plane_cache[res_name] = None
        return None
    rgba = _decode_rgba(full_path)
    if rgba is None:
        plane_cache[res_name] = None
        return None
    plane = extract_cutout_plane(rgba)
    plane_cache[res_name] = plane
    return plane


def parse_object_cutout_refs(obj: Any) -> list[tuple[Any, str]]:
    """Read ``efmi_cutout_refs_json`` + fallback ``FXMap``/``Cutout`` texture override."""
    refs: list[tuple[Any, str]] = []
    raw_json = obj.get('efmi_cutout_refs_json', '')
    if raw_json:
        try:
            parsed = json.loads(raw_json)
            if isinstance(parsed, list):
                for item in parsed:
                    if isinstance(item, (list, tuple)) and len(item) == 2:
                        refs.append((item[0], str(item[1])))
        except (TypeError, ValueError):
            pass
    if not refs:
        tex_json = obj.get('efmi_texture_overrides_json', '')
        if tex_json:
            try:
                tex_map = json.loads(tex_json)
            except (TypeError, ValueError):
                tex_map = {}
            if isinstance(tex_map, dict):
                for kind in ('FXMap', 'Cutout', 'CutoutMask'):
                    info = tex_map.get(kind)
                    if isinstance(info, dict) and info.get('resource'):
                        refs.append(([], str(info['resource'])))
    return refs
