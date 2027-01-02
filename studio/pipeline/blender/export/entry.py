"""Generic reconstructed-EFMI -> EFF Format 3 export.

The scene contains reconstructed EFMI mesh objects (with ``efmi_component`` and
``eiem_vertex_group_bone_paths_json`` on skinned targets) alongside an imported
official EFF character or static weapon/prop package.  A bone-slot map produced
by ``studio/pipeline/blender/bone_slots.py`` supplies the Component -> official
Mesh binding targets, donor-only palette segments, and hash-resolved texture
sections.
"""
from __future__ import annotations

from collections.abc import Iterable
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
import contextlib
import inspect
import json
import math
from pathlib import Path
import re
import shutil
import sys
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[4]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from studio.ecosystems.eff.blender_runner import put_eff_addon_on_path  # noqa: E402
from studio.i18n import tr  # noqa: E402
from studio.pipeline.adapters.rabbitfx_textures import branch_texture  # noqa: E402
from studio.pipeline.blender.export.branch_coverage import (  # noqa: E402
    PartTextures, bound_texture, part_origins, reconcile_texture_parts, selectors_known,
)
from studio.pipeline.blender.bone_slots import _load_or_compute_official_texture_hashes  # noqa: E402
from studio.pipeline.blender.runtime import is_rig_armature  # noqa: E402
from studio.pipeline.blender.export.bones import json_prop  # noqa: E402
from studio.pipeline.blender.export.bones import object_bone_source_catalog  # noqa: E402
from studio.pipeline.blender.export.bones import official_slot_donor  # noqa: E402
from studio.pipeline.blender.export.conditions import Box  # noqa: E402
from studio.pipeline.blender.export.conditions import FALSE  # noqa: E402
from studio.pipeline.blender.export.conditions import _is_static_component_wrapper  # noqa: E402
from studio.pipeline.blender.export.conditions import and_condition_boxes  # noqa: E402
from studio.pipeline.blender.export.conditions import combine_conditions  # noqa: E402
from studio.pipeline.blender.export.conditions import disjoint_condition_boxes  # noqa: E402
from studio.pipeline.blender.export.conditions import draw_switch_conditions  # noqa: E402
from studio.pipeline.blender.export.conditions import eval_scalar_expression  # noqa: E402
from studio.pipeline.blender.export.conditions import or_condition_boxes  # noqa: E402
from studio.pipeline.blender.export.conditions import subtract_condition_boxes  # noqa: E402
from studio.pipeline.blender.export.conditions import switch_condition_alternatives  # noqa: E402
from studio.pipeline.blender.export.cutouts import assign_pixel_cutout_material  # noqa: E402
from studio.pipeline.blender.export.cutouts import build_culled_blender_object  # noqa: E402
from studio.pipeline.blender.export.cutouts import extract_object_triangle_uvs  # noqa: E402
from studio.pipeline.blender.export.cutouts import load_cutout_plane_from_resource  # noqa: E402
from studio.pipeline.blender.export.cutouts import parse_object_cutout_refs  # noqa: E402
from studio.pipeline.blender.export.cutouts import partition_cutout_states  # noqa: E402
from studio.pipeline.blender.export.cutouts import cutout_mask_is_triangle_clean  # noqa: E402
from studio.pipeline.blender.export.cutouts import partition_pixel_cutout_states  # noqa: E402
from studio.pipeline.blender.export.cutouts import resolve_cutout_bake_max_dim  # noqa: E402
from studio.pipeline.blender.export.cutouts import gradient_cutout_diagnostic  # noqa: E402
from studio.pipeline.blender.export.cutouts import should_block_cutout_for_gradient  # noqa: E402
from studio.pipeline.blender.export.cutouts import threshold_to_uint8_cutoff  # noqa: E402
from studio.pipeline.blender.export.naming import colour_cell_name  # noqa: E402
from studio.pipeline.blender.export.naming import conditional_texture_name  # noqa: E402
from studio.pipeline.blender.export.naming import cutout_variant_name  # noqa: E402
from studio.pipeline.blender.export.naming import diffuse_variant_name  # noqa: E402
from studio.pipeline.blender.export.naming import disjunction_box_name  # noqa: E402
from studio.pipeline.blender.export.naming import material_pass_name  # noqa: E402
from studio.pipeline.blender.export.naming import native_ib_variant_name  # noqa: E402
from studio.pipeline.blender.export.naming import unculled_source_name  # noqa: E402
from studio.pipeline.blender.export.naming import vanilla_fallback_name  # noqa: E402
from studio.pipeline.blender.export.resource_ids import (  # noqa: E402
    least_texture_template_patch,
    preload_texture_template_patch,
)
from studio.pipeline.blender.export.resource_ids import local_path_identity  # noqa: E402
from studio.pipeline.blender.export.resource_ids import material_content_items  # noqa: E402
from studio.pipeline.blender.export.resource_ids import stable_material_ids  # noqa: E402
from studio.core.export_manifest import write_export_partial  # noqa: E402
from studio.pipeline.blender.export.outguard import check_output_dir  # noqa: E402
from studio.pipeline.blender.export.highlights import resolve_clothing_highlights  # noqa: E402
from studio.pipeline.blender.export.materials import material_assignment  # noqa: E402
from studio.pipeline.blender.export.materials import material_slot_for_object  # noqa: E402
from studio.pipeline.blender.export.materials import should_neutralize_inherited_hair_brow_mask  # noqa: E402
from studio.pipeline.blender.export.materials import transfer_author_channels  # noqa: E402
from studio.pipeline.blender.export.shape_bindings import bind_switch_driven_shapes_in_ini  # noqa: E402
from studio.pipeline.blender.export.shape_bake import bake_shape_positions  # noqa: E402
from studio.pipeline.blender.export.shape_bake import resolve_shape_default  # noqa: E402
from studio.pipeline.blender.export.switches import collect_unmapped_switches
from studio.pipeline.blender.export.switches import create_efmi_switch_collections  # noqa: E402
from studio.pipeline.blender.export.switches import object_switch_membership  # noqa: E402
from studio.pipeline.blender.export.textures import _TRANSCODED_REPORT  # noqa: E402
from studio.pipeline.blender.export.textures import _dds_is_srgb  # noqa: E402
from studio.pipeline.blender.export.textures import activate_material_alpha_cutout  # noqa: E402
from studio.pipeline.blender.export.textures import activate_material_emission  # noqa: E402
from studio.pipeline.blender.export.textures import bake_cutout_diffuse  # noqa: E402
from studio.pipeline.blender.export.textures import _safe_float_prop  # noqa: E402
from studio.pipeline.blender.export.textures import TTL_VARIANT_SOURCE  # noqa: E402
from studio.pipeline.blender.export.textures import bake_ttl_colour_variants  # noqa: E402
from studio.pipeline.blender.export.textures import bake_lightmap_channel, bake_ttl_diffuse  # noqa: E402
from studio.pipeline.blender.export.textures import clear_ttl_decode_cache  # noqa: E402
from studio.pipeline.blender.export.textures import default_ttl_cache_dir  # noqa: E402
from studio.pipeline.blender.export.textures import find_texconv_for_ttl  # noqa: E402
from studio.pipeline.blender.export.textures import ttl_decode_session  # noqa: E402
from studio.pipeline.blender.export.textures import ttl_variants_are_stepped  # noqa: E402
from studio.pipeline.blender.export.textures import decided_texture_overrides  # noqa: E402
from studio.pipeline.blender.export.textures import decided_ttl_bake_plan  # noqa: E402
from studio.pipeline.efmi.material_decisions import decode_material_decision  # noqa: E402
from studio.pipeline.efmi.official_mat_caps import validate_effmat_edits  # noqa: E402
from studio.pipeline.efmi.rabbitfx_slots import handoff_kind  # noqa: E402
from studio.pipeline.efmi.switch_states import intersect_switch_conditions  # noqa: E402
from studio.pipeline.blender.export.textures import emissive_texture_is_nonblack  # noqa: E402
from studio.pipeline.blender.export.textures import ensure_eff_supported_texture  # noqa: E402
from studio.pipeline.blender.export.textures import file_sha256  # noqa: E402
from studio.pipeline.blender.export.textures import material_supports_pixel_cutout  # noqa: E402
from studio.pipeline.blender.export.textures import material_texture_overrides  # noqa: E402
from studio.pipeline.blender.export.textures import prepare_material_texture  # noqa: E402
from studio.pipeline.blender.export.textures import resolve_material_base_texture_path  # noqa: E402
from studio.pipeline.blender.export.textures import resolve_material_slot_for_kind  # noqa: E402
from studio.pipeline.blender.export.transfer import align_texcoord_channels  # noqa: E402
from studio.pipeline.blender.export.transfer import collect_hidden_targets  # noqa: E402
from studio.pipeline.blender.export.transfer import expand_renderer_material_passes  # noqa: E402
from studio.pipeline.blender.export.transfer import filter_unmodified_targets  # noqa: E402
from studio.pipeline.blender.export.transfer import repair_degenerate_triangles  # noqa: E402
from studio.pipeline.blender.export.transfer import sanitize_vertex_groups  # noqa: E402
from studio.pipeline.blender.runtime import ensure_eff_addon  # noqa: E402
from studio.pipeline.efmi.draw_plan import expand_condition  # noqa: E402
from studio.pipeline.efmi.draw_plan import synthesize_persist_switch_domains  # noqa: E402

_EMISSIVE_PROPS = frozenset({'_EmissionMap', '_EmissiveTex', '_EmissionTex'})
_DONOR_SNAPSHOT_PREFIXES = (
    'eiem_texture.',
    'eiem_float._UseEmission',
    'eiem_keyword._EMISSION',
    'eiem_value4._EmissionColor',
    'eiem_color._EmissionColor',
    'eiem_float._EmissionBrightness',
)


def snapshot_material_donor_state(material: Any) -> str:
    """Record pre-override donor texture and emission properties onto ``material``."""
    snap = {
        str(k): str(material[k])
        for k in material.keys()
        if str(k).startswith(_DONOR_SNAPSHOT_PREFIXES)
    }
    encoded = json.dumps(snap, sort_keys=True)
    material['efmi_donor_snapshot_json'] = encoded
    return encoded


def apply_material_slot_overrides(
    clone: Any,
    overrides: Mapping[str, str],
    addon: Any = None,
) -> None:
    """Apply texture ``overrides`` onto ``clone``, resetting slots when ``path == ''``."""
    raw_snap = clone.get('efmi_donor_snapshot_json', '')
    donor_snap: dict[str, str] = {}
    if isinstance(raw_snap, str) and raw_snap:
        try:
            parsed = json.loads(raw_snap)
            if isinstance(parsed, dict):
                donor_snap = {str(k): str(v) for k, v in parsed.items()}
        except (TypeError, ValueError):
            donor_snap = {}

    for prop, path in overrides.items():
        tex_key = 'eiem_texture.' + prop
        if not path:
            if tex_key in donor_snap:
                clone[tex_key] = donor_snap[tex_key]
            elif tex_key in clone:
                del clone[tex_key]
            if prop in _EMISSIVE_PROPS:
                switched_off = False
                if addon is not None:
                    try:
                        addon.material_editor.features.set_switch(
                            clone, '_UseEmission', False
                        )
                        switched_off = True
                    except (
                        AttributeError,
                        KeyError,
                        RuntimeError,
                        TypeError,
                        ValueError,
                    ):
                        switched_off = False
                if not switched_off:
                    if (
                        'eiem_float._UseEmission' in clone
                        or 'eiem_float._UseEmission' in donor_snap
                        or any(
                            str(k).startswith(
                                (
                                    'eiem_texture._Emission',
                                    'eiem_texture_scale._Emission',
                                    'eiem_texture._Emissive',
                                    'eiem_texture_scale._Emissive',
                                )
                            )
                            for k in clone.keys()
                        )
                    ):
                        clone['eiem_float._UseEmission'] = '0'
                    if 'eiem_keyword._EMISSION' in clone or any(
                        str(k).startswith('eiem_keyword.')
                        for k in clone.keys()
                    ):
                        clone['eiem_keyword._EMISSION'] = '0'
                for em_key in (
                    'eiem_value4._EmissionColor',
                    'eiem_color._EmissionColor',
                    'eiem_float._EmissionBrightness',
                ):
                    if em_key in donor_snap:
                        clone[em_key] = donor_snap[em_key]
                    elif em_key in clone:
                        del clone[em_key]
            continue

        clone[tex_key] = path
        if prop in ('_BumpMap', '_SplitNormalMap', '_NormalMap'):
            clone['eiem_float._UseBumpMap'] = '1'
            try:
                import bpy

                image = bpy.data.images.load(str(path), check_existing=True)
                if addon is not None and not image.get('eiem_section'):
                    image['eiem_section'] = addon.texture_section_base(str(path))
                image['eiem_linear'] = 'true'
            except (ImportError, OSError, RuntimeError, TypeError, ValueError):
                pass
        if prop in _EMISSIVE_PROPS and emissive_texture_is_nonblack(path):
            activate_material_emission(clone, addon)


def expand_conditional_passthrough_passes(
    dup: Any,
    box: Box,
    by_slot: Mapping[int, dict[str, str]],
    ctex_warnings: list[str],
    link_col: Any,
    derived_copies: list[dict[str, Any]],
    switchable: dict[str, Any],
    material_reports: list[dict[str, Any]],
    cond_passthrough_objects: list[Any],
    v_idx: int,
    *,
    apply_overrides_fn: Any,
    material_assignment_fn: Any,
    box_to_assignment_fn: Any,
) -> list[Any]:
    """Clone overridden materials onto a conditional passthrough mesh and expand extra passes.

    Official single-submesh hair renderers (such as ``S_actor_*_hair_01_lod0``)
    carry two material slots (slot 0 opaque ``hair_01`` + slot 1 transparent
    ``hairt_01`` bangs).  All polygons index slot 0, so replacing the renderer
    without emitting ``__mpass<slot>`` clones drops the extra transparent pass.
    """
    from studio.pipeline.blender.export.materials import renderer_material_pass_slots

    polygons = getattr(dup.data, 'polygons', ())
    poly_slots = {int(p.material_index) for p in polygons} if polygons else {0}
    submesh_count = max(poly_slots) + 1 if poly_slots else 1
    primary_slot = min(poly_slots) if poly_slots else 0
    pass_slots = (
        renderer_material_pass_slots(submesh_count, len(dup.data.materials), primary_slot)
        if len(poly_slots) == 1
        else [primary_slot]
    )
    extra_pass_slots = set(pass_slots[1:])

    cloned_slots: dict[int, tuple[Any, dict[str, str]]] = {}
    for s_idx, overrides in sorted(by_slot.items()):
        if s_idx >= len(dup.data.materials):
            continue
        src_m = dup.data.materials[s_idx]
        if src_m is None:
            continue
        clone_m = src_m.copy()
        clone_m.name = f'{src_m.name[:44]}_CT{v_idx}'
        apply_overrides_fn(clone_m, overrides)
        dup.data.materials[s_idx] = clone_m
        cloned_slots[s_idx] = (src_m, overrides)
        if s_idx not in extra_pass_slots:
            material_reports.append(material_assignment_fn(
                dup, s_idx, src_m, texture_overrides=overrides, warnings=list(ctex_warnings),
                passthrough=True, conditional_passthrough=True,
            ))

    if box:
        switchable[dup.name] = box_to_assignment_fn(box)
    cond_passthrough_objects.append(dup)
    emitted: list[Any] = [dup]

    for p_slot in pass_slots[1:]:
        if p_slot >= len(dup.data.materials) or dup.data.materials[p_slot] is None:
            continue
        p_dup = dup.copy()
        p_dup.data = dup.data.copy()
        p_dup.name = material_pass_name(dup.name, p_slot)
        p_dup['efmi_conditional_passthrough'] = True
        p_dup['efmi_effective_material_slot'] = p_slot
        derived_copies.append(
            {'kind': 'mpass', 'source': dup.name, 'index': p_slot, 'object': p_dup.name}
        )
        p_dup.data.polygons.foreach_set(
            'material_index',
            np.full(len(p_dup.data.polygons), p_slot, dtype=np.int32),
        )
        link_col.objects.link(p_dup)
        p_dup.hide_render = False
        try:
            p_dup.hide_set(False)
        except RuntimeError:
            pass
        if box:
            switchable[p_dup.name] = box_to_assignment_fn(box)
        if p_slot in cloned_slots:
            src_m, overrides = cloned_slots[p_slot]
            material_reports.append(material_assignment_fn(
                p_dup, p_slot, src_m, texture_overrides=overrides, warnings=list(ctex_warnings),
                passthrough=True, conditional_passthrough=True,
            ))
        cond_passthrough_objects.append(p_dup)
        emitted.append(p_dup)

    return emitted


def _parse_json_scene_prop(scene: Any, key: str, default: Any) -> Any:
    raw = scene.get(key, '')
    if not raw:
        return default
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return default


def object_condition_text(
    obj: Mapping[str, Any], alias_sources: Mapping[str, str] | None = None
) -> str:
    """Return an object's draw condition, with ``[CommandListProcessToggles]`` aliases expanded.

    ``efmi_conditions`` is written at reconstruction time from the raw draw
    stack, so a compound alias (``$draw_x``, folded by the parser into a
    synthesised ``$swapvar_*_x_*`` variable) still appears under that name.
    Expanding it here is what lets the solver and the domain synthesis below
    see the switches the author gated the draw on.
    """
    return expand_condition(
        str(obj.get('efmi_conditions', '') or ''), alias_sources or {}
    )


def _assignment_to_box(assignment: list[tuple[str, Any]] | None) -> Box:
    """Convert a ``switchable[obj.name]`` compact assignment list into a ``Box``."""
    if not assignment:
        return {}
    box: dict[str, tuple[int, ...]] = {}
    for var, vals in assignment:
        if isinstance(vals, (list, tuple)):
            tup = tuple(sorted({int(v) for v in vals}))
        else:
            tup = (int(vals),)
        if tup:
            box[str(var)] = tup
    return box


def _box_to_assignment(box: Box) -> list[tuple[str, Any]]:
    """Convert a ``Box`` into a ``switchable[obj.name]`` compact assignment list."""
    return [
        (var, vals[0] if len(vals) == 1 else vals)
        for var, vals in sorted(box.items())
    ]


_MATERIAL_SCOPE_IDPROPS = frozenset({
    'eiem_material_scope',
    'eiem_legacy_material_scope',
})


def _sync_material_scope(dst: Any, src: Any) -> None:
    """Sync ``eiem_material_scope`` via RNA without copying stale raw enum ints.

    EFF_Blender v0.50.44 inserted ``"legacy"`` at index 0 of the
    ``Object.eiem_material_scope`` EnumProperty (shifting ``"visible"`` from 0
    to 1) and imports legacy parts with ``obj.eiem_material_scope = "legacy"``.
    Copying raw IDProperty ints between objects can therefore corrupt the enum
    when a donor ``.blend`` was saved under <= v0.50.43; assigning the RNA
    string attribute (falling back cleanly on older addons) avoids the shift.
    """
    if not hasattr(dst, 'eiem_material_scope'):
        return
    scope = getattr(src, 'eiem_material_scope', None)
    if not isinstance(scope, str) or not scope:
        scope = 'legacy'
    try:
        setattr(dst, 'eiem_material_scope', scope)
    except (AttributeError, TypeError, ValueError):
        pass


def _official_material_slot_patch(native_export: Any, objects: list[Any]) -> Any:
    """Return a context manager that makes ``native_export`` keep official submesh slots.

    EFF_Blender <= 0.50.42 resolves a Part slot as
    ``inherited_source_material_slot(slot)``; 0.50.43–0.50.44 (``30ca8c49``)
    resolves it as ``object.get('eiem_material_slot', inherited_source_material_slot(slot))``;
    and ``7a27cd4d``/``44973f79``+ passes a second optional argument
    ``inherited_source_material_slot(slot, matched_slot)``.
    ``eiem_material_slot`` is the slot of the Mod the object was imported from
    and is meaningless for EFMI reconstructions, so it is hidden on the exported
    objects while the function is replaced; all plugin call shapes then yield
    the same official slot and the objects are restored afterwards.
    """
    original_slot = native_export.inherited_source_material_slot
    hidden: list[tuple[Any, Any]] = []

    @contextlib.contextmanager
    def patch():
        native_export.inherited_source_material_slot = _official_material_slot
        try:
            for obj in objects:
                if 'eiem_material_slot' in obj.keys():
                    hidden.append((obj, obj['eiem_material_slot']))
                    del obj['eiem_material_slot']
            yield
        finally:
            # An object deleted during the export raises ReferenceError; it no
            # longer holds the key, and the remaining objects must still be restored.
            for obj, value in reversed(hidden):
                try:
                    obj['eiem_material_slot'] = value
                except ReferenceError:
                    continue
            native_export.inherited_source_material_slot = original_slot

    return patch()


def _id_property_value(value: Any) -> Any:
    """Return a Blender ID property as plain Python data."""
    for method in ('to_dict', 'to_list'):
        if hasattr(value, method):
            return getattr(value, method)()
    return value


def assign_stable_material_ids(objects: list[Any]) -> dict[str, str]:
    """Give the materials ``objects`` export an id that follows their content (``resource_ids``).

    Only materials a polygon of an exported object uses are exported, so only
    they are compared.  The ids are stored in ``eiem_native_id``; the result
    is ``{material name: export id}`` for the materials given one.
    """
    identity_cache: dict[str, str | None] = {}

    def path_identity(value: str) -> str | None:
        if value not in identity_cache:
            identity_cache[value] = local_path_identity(value, file_sha256)
        return identity_cache[value]

    materials: dict[str, Any] = {}
    users: dict[str, list[str]] = {}
    for obj in objects:
        mesh = obj.data
        if not mesh.polygons:
            continue
        indices = np.empty(len(mesh.polygons), dtype=np.int32)
        mesh.polygons.foreach_get('material_index', indices)
        for slot in np.unique(indices).tolist():
            if slot >= len(obj.material_slots):
                continue
            material = obj.material_slots[slot].material
            if material is None:
                continue
            materials[material.name] = material
            users.setdefault(material.name, []).append(f'{obj.name}#{slot}')
    # Group by default id first so singleton non-name-derived materials skip
    # hashing their properties and referenced texture files entirely.
    meta: dict[str, tuple[str, bool]] = {}
    groups: dict[str, list[str]] = {}
    for name, material in materials.items():
        section = str(material.get('eiem_section', '') or '')
        default = 'Material' + re.sub(
            r'[^A-Za-z0-9_.-]', '_', section or name
        ).removeprefix('Material')
        meta[name] = (default, not section)
        groups.setdefault(default.casefold(), []).append(name)
    needs_content: set[str] = set()
    for members in groups.values():
        if len(members) > 1 or meta[members[0]][1]:
            needs_content.update(members)
    rows = {}
    for name, material in materials.items():
        default, name_derived = meta[name]
        if name in needs_content:
            props = {str(k): _id_property_value(material[k]) for k in material.keys()}
            items = material_content_items(props, path_identity)
        else:
            items = []
        rows[name] = (default, items, users[name], name_derived)
    ids = stable_material_ids(rows)
    for name, export_id in ids.items():
        materials[name]['eiem_native_id'] = export_id
    return ids


def _official_material_slot(
    author_slot: int,
    matched_slot: int | None = None,
) -> int:
    """Allow EFMI draw objects to use official submesh indices as slots.

    Accepts the optional ``matched_slot`` parameter introduced in EFF_Blender
    ``7a27cd4d``/``44973f79`` while continuing to return ``author_slot``: EFMI
    draw objects already assign their exact official submesh/pass index to
    ``author_slot``.
    """
    del matched_slot
    if (
        not isinstance(author_slot, int)
        or isinstance(author_slot, bool)
        or author_slot < 0
    ):
        raise ValueError(tr('export.errors.invalid_author_material_slot'))
    return author_slot


def _normalize_color_binding_arms(raw: Any) -> list[tuple[str, dict[str, str]]]:
    """Normalize dict or legacy list ``efmi_color_bindings_json`` into ordered arms."""
    if isinstance(raw, dict):
        arms: list[tuple[str, dict[str, str]]] = []
        for cond_expr, slot_map in raw.items():
            if not isinstance(slot_map, dict):
                continue
            clean = {
                handoff_kind(str(k).strip()): ('' if v is None else str(v).strip())
                for k, v in slot_map.items()
                if str(k).strip()
            }
            if clean:
                arms.append((str(cond_expr).strip(), clean))
        return arms

    if isinstance(raw, list):
        by_cond: dict[str, dict[str, str]] = {}
        order: list[str] = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            var = str(item.get('variable') or '').strip()
            res = str(item.get('resource') or '').strip()
            kind = handoff_kind(str(item.get('kind') or 'Diffuse').strip() or 'Diffuse')
            if not var or not res:
                continue
            try:
                val = int(item.get('value'))
            except (TypeError, ValueError):
                continue
            cond = f'{var} == {val}'
            if cond not in by_cond:
                by_cond[cond] = {}
                order.append(cond)
            by_cond[cond].setdefault(kind, res)
        return [(cond, by_cond[cond]) for cond in order]

    return []


_COLOR_EQUALITY_RE = re.compile(
    r'^\(?\s*\$?([A-Za-z_]\w*)\s*==\s*(-?\d+)\s*\)?$'
)
_COLOR_NEGATED_EQUALITY_RE = re.compile(
    r'^!\s*\(?\s*\$?([A-Za-z_]\w*)\s*==\s*(-?\d+)\s*\)?$'
)
_COLOR_INEQUALITY_RE = re.compile(
    r'^\(?\s*\$?([A-Za-z_]\w*)\s*!=\s*(-?\d+)\s*\)?$'
)


def _prune_redundant_color_complements(
    arms: list[tuple[str, dict[str, str]]],
    switch_domains: Mapping[str, list[int]],
) -> list[tuple[str, dict[str, str]]]:
    """Drop synthesized ``!($var == N)`` arms once every value has an arm.

    EFMI authors often write a chain of independent ``if $var == N`` texture
    assignments.  The parser records the inactive branches as complementary
    ``!($var == N)`` arms (with an empty slot map), and the leftover texture of
    the last branch leaks into those complements.  Refining the state partition
    with both kinds of arms collapses all but the last value onto one material
    (Rossi_Bunny's ``$F`` face selector shipped F=0..6 with the F3 texture).
    When the positive equality arms cover the whole declared domain, the
    complements are redundant: each value already matches exactly one arm.
    """
    positives: dict[str, set[int]] = {}
    for condition, _ in arms:
        match = _COLOR_EQUALITY_RE.match(str(condition).strip())
        if match:
            positives.setdefault('$' + match.group(1), set()).add(int(match.group(2)))
    if not positives:
        return arms
    covered = {
        variable
        for variable, values in positives.items()
        if switch_domains.get(variable)
        and {int(v) for v in switch_domains[variable]} <= values
    }
    kept: list[tuple[str, dict[str, str]]] = []
    for condition, slot_map in arms:
        text = str(condition).strip()
        negated = _COLOR_NEGATED_EQUALITY_RE.match(text) or _COLOR_INEQUALITY_RE.match(
            text
        )
        if negated:
            variable = '$' + negated.group(1)
            if variable in covered:
                continue
            # A complement with an empty slot map only restates "no override"
            # for the values that have no arm; the reset cell below covers them
            # with the correct vanilla fallback.
            if variable in positives and not any(
                str(value).strip() for value in slot_map.values()
            ):
                continue
        kept.append((condition, slot_map))
    return kept


def _reset_uncovered_color_cells(
    cells: list[tuple[Box, dict[Any, Any]]],
    arms: list[tuple[str, dict[Any, Any]]],
    defaults: Mapping[str, Any],
) -> list[tuple[Box, dict[Any, Any]]]:
    """Make states without a colour arm fall back to the vanilla material.

    An independent ``if $var == N`` chain leaves the slot untouched for every
    other value.  When the value taken at defaults is itself one of those arms,
    the base material already carries that conditional texture, so a cell with
    no overrides must be emitted as an explicit reset; otherwise it silently
    reuses the default arm's texture (Rossi_Bunny's iris F=7).
    """
    positives: dict[str, set[int]] = {}
    touched: dict[str, set[str]] = {}
    for condition, slot_map in arms:
        match = _COLOR_EQUALITY_RE.match(str(condition).strip())
        if not match:
            continue
        variable = '$' + match.group(1)
        positives.setdefault(variable, set()).add(int(match.group(2)))
        touched.setdefault(variable, set()).update(
            str(kind) for kind, value in slot_map.items() if str(value).strip()
        )
    if not positives:
        return cells
    out: list[tuple[Box, dict[Any, Any]]] = []
    for box, slot_map in cells:
        if slot_map:
            out.append((box, slot_map))
            continue
        kinds: set[str] = set()
        for variable in box:
            key = '$' + str(variable).lstrip('$')
            if key not in positives:
                continue
            try:
                default_value = int(float(defaults.get(key, -9999)))
            except (TypeError, ValueError):
                continue
            if default_value in positives[key]:
                kinds.update(touched.get(key, ()))
        out.append((box, {kind: '' for kind in sorted(kinds)} if kinds else slot_map))
    return out


def _refine_state_partition(
    initial_boxes: list[Box],
    arms: list[tuple[str, dict[Any, Any]]],
    switch_domains: Mapping[str, list[int]],
    defaults: Mapping[str, int | float],
    dynamic: set[str],
    toggle_aliases: Mapping[str, Any],
    persist_variables: set[str],
    float_switch_domains: Mapping[str, list[float]],
    time_variables: set[str] | None = None,
) -> list[tuple[list[Box], dict[Any, Any]]]:
    """Refine ``initial_boxes`` across ordered conditional assignment ``arms``.

    Each arm overlays its ``{slot_key: value}`` entries onto matching state boxes
    (preserving sequential last-write-wins semantics and independent multi-slot
    orthogonality), then coalesces states that share identical slot maps.
    """
    partition: list[tuple[list[Box], dict[Any, Any]]] = [
        ([dict(b) for b in initial_boxes], {})
    ]
    for cond_expr, payload in arms:
        if not payload:
            continue
        if cond_expr:
            c_boxes = disjoint_condition_boxes(
                cond_expr,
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

        next_part: list[tuple[list[Box], dict[Any, Any]]] = []
        for p_boxes, p_map in partition:
            hit = and_condition_boxes(p_boxes, c_boxes, switch_domains)
            miss = subtract_condition_boxes(p_boxes, c_boxes, switch_domains)
            if hit:
                merged = dict(p_map)
                merged.update(payload)
                next_part.append((hit, merged))
            if miss:
                next_part.append((miss, dict(p_map)))
        partition = next_part

    coalesced_boxes: dict[tuple[tuple[Any, Any], ...], list[Box]] = {}
    coalesced_maps: dict[tuple[tuple[Any, Any], ...], dict[Any, Any]] = {}
    for p_boxes, p_map in partition:
        if not p_boxes:
            continue
        sig = tuple(sorted(p_map.items()))
        if sig in coalesced_boxes:
            coalesced_boxes[sig] = or_condition_boxes(
                coalesced_boxes[sig], p_boxes, switch_domains
            )
        else:
            coalesced_boxes[sig] = [dict(b) for b in p_boxes]
            coalesced_maps[sig] = dict(p_map)
    return [
        (coalesced_boxes[sig], coalesced_maps[sig]) for sig in coalesced_boxes
    ]


def _joint_texture_cells(
    prepared: list[tuple[dict[str, Any], str]],
    slots: list[tuple[Box, dict[str, str]]],
) -> Iterable[tuple[dict[str, Any], str, dict[str, str]]]:
    """Keep baked diffuse state IDs first; add only reachable companion slot cells."""
    if not slots:
        for conditions, texture in prepared:
            yield conditions, texture, {}
        return
    for box, overrides in slots:
        for conditions, texture in prepared:
            joint = intersect_switch_conditions((*conditions.items(), *box.items()))
            if joint is not None:
                yield dict(_box_to_assignment(joint)), texture, overrides


def bake_shape_defaults_into_geometry(
    objects: list[Any],
    shape_specs: Mapping[str, Mapping[str, Any]],
    efmi_defaults: Mapping[str, Any],
    user_state: Mapping[str, Any] | None = None,
) -> list[str]:
    """Flatten each object's shape keys at their EFMI defaults into its mesh.

    ``--bake-shapes`` uses this for mods whose body mesh is identical to the
    game's: the runtime reuses native geometry for such Parts, never registers
    the authored channels, and therefore ignores every slider.  Baking the
    default weight into the vertices reproduces the author's default look with
    plain geometry and removes the dead controls from the export.

    Channels listed in ``efmi_interpolated_channels`` carry authored frame
    weights; they are left alone because a single default weight cannot
    reproduce the interpolation.
    """
    baked: list[str] = []
    seen_meshes: set[int] = set()
    for obj in objects:
        if getattr(obj, 'type', '') != 'MESH':
            continue
        data = getattr(obj, 'data', None)
        if data is None or getattr(data, 'shape_keys', None) is None:
            continue
        identity = data.as_pointer()
        if identity in seen_meshes:
            continue
        seen_meshes.add(identity)
        key_blocks = data.shape_keys.key_blocks
        if len(key_blocks) < 2:
            continue
        try:
            interpolated = set(
                json.loads(obj.get('efmi_interpolated_channels', '[]') or '[]')
            )
        except (TypeError, ValueError):
            interpolated = set()
        vertex_count = len(data.vertices)
        base = np.empty(vertex_count * 3, dtype=np.float32)
        key_blocks[0].data.foreach_get('co', base)
        base = base.reshape((-1, 3))
        channels: list[tuple[np.ndarray, float]] = []
        skipped = False
        for key_block in list(key_blocks)[1:]:
            name = str(getattr(key_block, 'name', ''))
            variable = str(obj.get(f'efmi_shapekey_{name}_variable', '') or '')
            short_var = variable.lstrip('$').rsplit('\\', 1)[-1]
            if not short_var or short_var in interpolated:
                # Interpolated channels need their authored frames; leave the
                # whole mesh untouched so the export keeps its shape controls.
                skipped = True
                break
            default = resolve_shape_default(
                short_var, shape_specs, efmi_defaults, user_state
            )
            if default is None:
                skipped = True
                break
            coords = np.empty(vertex_count * 3, dtype=np.float32)
            key_block.data.foreach_get('co', coords)
            channels.append(
                (coords.reshape((-1, 3)) - base, float(default))
            )
        if skipped or not channels:
            continue
        positions = bake_shape_positions(base, channels)
        obj.shape_key_clear()
        data.vertices.foreach_set('co', positions.reshape(-1))
        data.update()
        for prop in list(obj.keys()):
            if prop.startswith('efmi_shapekey_') or prop in (
                'efmi_shape_keys',
                'efmi_interpolated_channels',
            ):
                del obj[prop]
        if 'eiem_blend_shapes_json' in data.keys():
            del data['eiem_blend_shapes_json']
        baked.append(obj.name)
    return baked


def nudge_shape_meshes(objects: list[Any], delta: float = 1e-3) -> list[str]:
    """Move one vertex of every shape-bearing mesh by ``delta`` metres.

    EFF serves meshes that are identical to the game's own mesh from the native
    renderer and never registers their authored shape channels.  Moving a single
    vertex keeps the authored mesh visually identical while making it a distinct
    geometry, which is enough for the runtime to instantiate it.  This is the
    experimental side of the shape-slider probe: it only makes sense together
    with keeping the shape keys and ``[Control*]`` sections (no baking).
    """
    nudged: list[str] = []
    seen: set[int] = set()
    for obj in objects:
        if getattr(obj, 'type', '') != 'MESH':
            continue
        data = getattr(obj, 'data', None)
        if data is None or getattr(data, 'shape_keys', None) is None:
            continue
        identity = data.as_pointer()
        if identity in seen:
            continue
        seen.add(identity)
        vertex_count = len(data.vertices)
        if not vertex_count:
            continue
        # Move the whole cluster of vertices that shares vertex 0's position, so
        # the exporter still welds them into the same count as the official mesh.
        origin = data.vertices[0].co.copy()
        moved = [
            index
            for index, vertex in enumerate(data.vertices)
            if (vertex.co - origin).length <= 1e-7
        ]
        for index in moved:
            data.vertices[index].co.x += delta
            for block in data.shape_keys.key_blocks:
                block.data[index].co.x += delta
        data.update()
        nudged.append(obj.name)
    return nudged


#: Stages whose failure leaves a package the game cannot load correctly; the
#: export then exits non-zero.  Every other post-export stage only degrades
#: fidelity, and its failure is reported without failing the export.
FATAL_POST_EXPORT_STAGES = frozenset({'ini_normalize'})


def post_export_error(exc: BaseException) -> str:
    return f'{type(exc).__name__}: {exc}'


def run_post_export_stage(
    stage: str,
    action: Callable[[], Any],
    default: Any,
    failures: list[dict[str, str]],
) -> Any:
    """Run one post-export stage; on an exception record it and return ``default``.

    The caller keeps printing the stage's value under its usual tag, so the
    report keeps its shape; ``failures`` gains ``{stage, error}`` and
    ``post_export_exit_code`` decides whether that fails the export.
    """
    try:
        return action()
    except Exception as exc:
        error = post_export_error(exc)
        failures.append({'stage': stage, 'error': error})
        print(f'{stage.upper()}_FAILED', error)
        return default


def post_export_exit_code(failures: list[dict[str, str]]) -> int:
    """2 when a fatal stage failed (the package is not usable), else 0."""
    return 2 if any(f['stage'] in FATAL_POST_EXPORT_STAGES for f in failures) else 0


def ttl_material_token_arg(args: list[str], ttl_on: bool) -> str | None:
    """Return the ``--ttl-material-token`` value, or ``None`` while TTL is off.

    A token names the official material the TTL approximation is cloned from.
    It means nothing while TTL export is off (``--ttl-transparent`` is left
    out for ``--no-ttl``): the token is then not looked up, so one the
    desktop app still sends is not validated and cannot fail the export.
    """
    if not ttl_on:
        return None
    for i, arg in enumerate(args):
        if arg == '--ttl-material-token' and i + 1 < len(args):
            return args[i + 1]
    return None

def ttl_export_args(ttl_on: bool, token: str) -> list[str]:
    """Return the TTL flags the exporter is given.

    ``--ttl-transparent`` is passed only while TTL export is on, and the token
    only together with it: it names the official material the TTL
    approximation is cloned from, so it means nothing while TTL is off.
    """
    if not ttl_on:
        return []
    return ['--ttl-transparent'] + (['--ttl-material-token', token] if token else [])


def installed_root_args(args: list[str]) -> tuple[Path, ...]:
    """Return the paths given as ``--installed-root PATH``.

    The orchestrator passes the game's mod folders this way when the export
    is installed into one of them; the output guard treats what sits below
    these folders as installed packages.
    """
    return tuple(
        Path(args[i + 1]).resolve()
        for i, arg in enumerate(args)
        if arg == '--installed-root' and i + 1 < len(args)
    )


def main(argv: list[str] | None = None) -> int:
    """Export the attached EFMI conversion scene to an EFF Format 3 package."""
    with ttl_decode_session():
        return _main_impl(argv)


def _main_impl(argv: list[str] | None = None) -> int:
    import bpy

    ensure_eff_addon()

    if argv is None:
        args = sys.argv[sys.argv.index('--') + 1 :] if '--' in sys.argv else []
    else:
        args = list(argv)
    if len(args) < 2:
        raise SystemExit(
            'usage: studio/pipeline/blender/export/entry.py -- '
            '<bone_slot_map.json> <output_dir> [--report path] [--lods 0] '
            '[--efmi-materials] [--ttl-transparent]'
        )
    map_path = Path(args[0]).resolve()
    out = Path(args[1]).resolve()
    report_path: Path | None = None
    lod_levels = [0]
    use_efmi_materials = '--efmi-materials' in args
    use_ttl_transparent = '--ttl-transparent' in args
    use_efmi_switches = '--efmi-switches' in args
    bake_shapes = '--bake-shapes' in args
    add_body_base = '--no-body-base' not in args
    force_out = '--force-out' in args
    installed_roots = installed_root_args(args)
    shape_probe = '--shape-probe' in args
    use_efmi_color_switches = (
        use_efmi_switches and '--no-color-switches' not in args
    )
    switch_overrides: dict[str, Any] = {}
    ttl_material_token = ttl_material_token_arg(args, use_ttl_transparent)
    cutout_mode = 'auto'
    cutout_max_dim = 0
    highlight_policy = 'auto'
    for i, arg in enumerate(args):
        if arg == '--report' and i + 1 < len(args):
            report_path = Path(args[i + 1]).resolve()
        if arg == '--lods' and i + 1 < len(args):
            lod_levels = [
                int(x) for x in args[i + 1].split(',') if x.strip()
            ]
        if arg == '--material-highlight-policy' and i + 1 < len(args):
            highlight_policy = args[i + 1]
            if highlight_policy not in ('auto', 'original', 'neutral', 'fabric'):
                raise ValueError(f'Invalid material highlight policy: {highlight_policy}')
        if arg == '--cutout-mode' and i + 1 < len(args):
            raw_mode = str(args[i + 1]).strip().lower()
            if raw_mode in ('auto', 'pixel', 'geometry'):
                cutout_mode = raw_mode
        if arg == '--cutout-max-dim' and i + 1 < len(args):
            try:
                cutout_max_dim = int(args[i + 1])
            except ValueError:
                pass
        if arg == '--switch-overrides' and i + 1 < len(args):
            try:
                switch_overrides = json.loads(
                    Path(args[i + 1]).read_text(encoding='utf-8-sig')
                )
            except (OSError, ValueError) as exc:
                print('WARNING failed to read switch overrides:', exc)

    slot_map = json.loads(map_path.read_text(encoding='utf-8-sig'))
    components = {int(k): v for k, v in slot_map['components'].items()}
    # Refuse an unsafe output directory before any export work, since the
    # package directory is deleted and recreated below.
    out_mod_root = Path(str(slot_map.get('mod_root') or ''))
    if not out_mod_root.is_absolute():
        out_mod_root = (ROOT / out_mod_root).resolve()
    check_output_dir(
        out, out_mod_root, ROOT, force=force_out, installed_roots=installed_roots
    )
    export_profile: dict[str, Any] | None = None
    early_adapter_switches: dict[str, bool] = {}
    for i, arg in enumerate(args):
        if arg == '--profile' and i + 1 < len(args):
            try:
                export_profile = json.loads(
                    Path(args[i + 1]).read_text(encoding='utf-8-sig')
                )
            except (OSError, ValueError) as exc:
                print('WARNING failed to read export profile:', exc)
        elif arg == '--adapters' and i + 1 < len(args):
            try:
                early_adapter_switches = {
                    str(k): bool(v) for k, v in json.loads(args[i + 1]).items()
                }
            except (TypeError, ValueError):
                early_adapter_switches = {}
    from studio.pipeline.adapters import AdapterContext as _EarlyAdapterContext
    from studio.pipeline.adapters import collect_export_policies

    export_policies = collect_export_policies(
        _EarlyAdapterContext(
            mod_root=out_mod_root,
            package=out,
            official_package=Path(slot_map.get('source_package') or ''),
            profile=export_profile,
            adapter_switches=early_adapter_switches or None,
        ),
        switches=early_adapter_switches or None,
    )
    if any(export_policies.values()):
        print('EXPORT_POLICIES', export_policies)
    donor_only_components = {
        int(k): v
        for k, v in (slot_map.get('donor_only_components') or {}).items()
    }
    if 'boss_shared_rows' in slot_map:
        lod_levels = [lod for lod in lod_levels if lod == 0]
        if not lod_levels:
            raise ValueError('This SiBoss palette was baked for LOD0')

    if 'EFF_Blender' not in sys.modules:
        try:
            put_eff_addon_on_path()
        except FileNotFoundError as exc:
            if (os.environ.get('EFF_ADDON_DIR') or '').strip():
                raise RuntimeError(
                    'EFF_Blender add-on could not be loaded for export. Open Dependencies, '
                    'set the EFF_Blender path to the EFF_Blender folder (or reinstall it), then retry. '
                    f'Detail: {exc}'
                ) from exc
    try:
        import EFF_Blender.eiem_blender_addon as addon
    except ImportError as exc:
        raise RuntimeError(
            'EFF_Blender add-on could not be loaded for export. Open Dependencies, '
            'set the EFF_Blender path to the EFF_Blender folder (or reinstall it), then retry. '
            f'Detail: {exc}'
        ) from exc

    is_static_package = bool(slot_map.get('is_static_package')) or (
        bool(components)
        and all(int(v.get('palette_count', 0)) == 0 for v in components.values())
    )
    arm = next(
        (o for o in bpy.data.objects if is_rig_armature(o)), None
    )
    if arm is None and not is_static_package:
        raise RuntimeError('missing armature')

    all_reconstructed = [
        o
        for o in bpy.data.objects
        if o.type == 'MESH' and 'efmi_component' in o
    ]
    all_reconstructed = sorted(
        all_reconstructed, key=lambda o: (int(o['efmi_component']), o.name)
    )
    has_non_geom_work = bool(
        slot_map.get('texture_sections')
        or slot_map.get('conditional_texture_sections')
        or slot_map.get('native_ib_overrides')
        or any(
            v.get('ib_skip_only') or v.get('texture_only_passthrough')
            for v in components.values()
        )
    )
    if not all_reconstructed and not has_non_geom_work:
        raise RuntimeError('no reconstructed EFMI objects')

    scene = bpy.context.scene
    raw_key_swaps = dict(_parse_json_scene_prop(scene, 'efmi_key_swaps_json', {}) or {})
    raw_float_swaps = dict(
        _parse_json_scene_prop(scene, 'efmi_float_key_swaps_json', {}) or {}
    )
    efmi_defaults = dict(_parse_json_scene_prop(scene, 'efmi_defaults_json', {}) or {})
    efmi_resources = dict(
        _parse_json_scene_prop(scene, 'efmi_resources_json', {}) or {}
    )
    toggle_aliases = dict(
        _parse_json_scene_prop(scene, 'efmi_toggle_aliases_json', {}) or {}
    )
    dynamic_variables = set(
        _parse_json_scene_prop(scene, 'efmi_dynamic_variables_json', []) or []
    )
    persist_variables = set(
        _parse_json_scene_prop(scene, 'efmi_persist_variables_json', []) or []
    )
    time_variables = set(
        _parse_json_scene_prop(scene, 'efmi_time_variables_json', []) or []
    )
    shape_specs = dict(
        _parse_json_scene_prop(scene, 'efmi_shape_specs_json', {}) or {}
    )
    efmi_user_state = dict(
        _parse_json_scene_prop(scene, 'efmi_user_state_json', {}) or {}
    )
    from studio.pipeline.efmi.morph_endpoints import driver_key

    endpoint_controls = dict(_parse_json_scene_prop(scene, 'efmi_morph_endpoints_json', {}) or {})
    endpoint_defaults = {driver: resolve_shape_default(channel, shape_specs, efmi_defaults, efmi_user_state)
                         for driver, channel in endpoint_controls.items()}
    condition_defaults = dict(efmi_defaults) if endpoint_controls else efmi_defaults
    for var in tuple(condition_defaults):
        driver = driver_key(var)
        if driver in endpoint_defaults:
            condition_defaults[var] = int((endpoint_defaults[driver] or 0) >= 1)
    condition_defaults.update({driver: int((value or 0) >= 1) for driver, value in endpoint_defaults.items()})

    if use_efmi_color_switches:
        use_efmi_switches = True

    # Build discrete `switch_domains` and `float_switch_domains` (indexing float
    # cycle switches such as `$stocking_opacity = 1.0, 0.85, 0.7` as `0..N-1`
    # while retaining their exact float values for scalar/comparison evaluation).
    key_swaps: dict[str, dict[str, Any]] = {}
    switch_domains: dict[str, list[int]] = {}
    float_switch_domains: dict[str, list[float]] = {}
    efmi_defaults_int: dict[str, int] = {}
    for d_var, d_val in condition_defaults.items():
        if isinstance(d_val, (int, float)) and math.isfinite(float(d_val)):
            if abs(float(d_val) - round(float(d_val))) <= 1e-6:
                efmi_defaults_int[str(d_var)] = int(round(float(d_val)))

    def _register_float_switch(
        svar: str,
        fvals: list[float],
        meta: Mapping[str, Any] | None = None,
    ) -> None:
        if len(fvals) < 2:
            return
        indices = list(range(len(fvals)))
        float_switch_domains[svar] = fvals
        switch_domains[svar] = indices
        info = dict(key_swaps.get(svar) or {})
        if meta:
            for k in ('key', 'label'):
                if meta.get(k) and not info.get(k):
                    info[k] = meta[k]
        info['values'] = indices
        info['float_values'] = fvals
        key_swaps[svar] = info
        raw_def = efmi_defaults.get(svar)
        if raw_def is None:
            for k, v in efmi_defaults.items():
                if str(k).casefold() == svar.casefold():
                    raw_def = v
                    break
        if isinstance(raw_def, (int, float)) and math.isfinite(float(raw_def)):
            nearest_idx = min(
                indices, key=lambda idx: abs(fvals[idx] - float(raw_def))
            )
            efmi_defaults_int[svar] = nearest_idx

    for switch_variable, switch_info_raw in raw_key_swaps.items():
        svar = str(switch_variable)
        if not isinstance(switch_info_raw, dict):
            continue
        raw_vals = [
            float(v)
            for v in (switch_info_raw.get('values') or [])
            if isinstance(v, (int, float)) and math.isfinite(float(v))
        ]
        if not raw_vals:
            continue
        if any(abs(v - round(v)) > 1e-6 for v in raw_vals):
            _register_float_switch(svar, raw_vals, switch_info_raw)
        else:
            int_vals = [int(round(v)) for v in raw_vals]
            switch_domains[svar] = int_vals
            info = dict(switch_info_raw)
            info['values'] = int_vals
            key_swaps[svar] = info

    for switch_variable, f_entry in raw_float_swaps.items():
        svar = str(switch_variable)
        if isinstance(f_entry, dict):
            fvals = [
                float(v)
                for v in (f_entry.get('values') or [])
                if isinstance(v, (int, float)) and math.isfinite(float(v))
            ]
            _register_float_switch(svar, fvals, f_entry)
        elif isinstance(f_entry, (list, tuple)):
            fvals = [
                float(v)
                for v in f_entry
                if isinstance(v, (int, float)) and math.isfinite(float(v))
            ]
            _register_float_switch(svar, fvals)

    # Keep the finite selector internal. It participates in the same draw,
    # material and cutout partition as every other switch, then disappears
    # from the package in favor of a predicate on the real slider.
    if endpoint_controls:
        for var in tuple(key_swaps):
            if driver_key(var) in endpoint_controls:
                key_swaps.pop(var)
                switch_domains.pop(var, None)
                float_switch_domains.pop(var, None)
        for driver in endpoint_controls:
            switch_domains[driver] = [0, 1]
            key_swaps[driver] = {'values': [0, 1]}
        dynamic_variables = {v for v in dynamic_variables if driver_key(v) not in endpoint_controls}

    # Persist variables without a `[Key*]` binding still get a switch domain
    # (see ``synthesize_persist_switch_domains``); the conditions it scans are
    # alias-expanded, like the ones the solver is given below.
    alias_sources: dict[str, str] = dict(
        _parse_json_scene_prop(scene, 'efmi_toggle_alias_sources_json', {}) or {}
    )
    condition_texts: list[str] = [
        object_condition_text(obj, alias_sources) for obj in all_reconstructed
    ] + [
        str(obj.get('efmi_colour_conditions_json', '') or '')
        for obj in all_reconstructed
    ] + [
        combine_conditions(item.get('conditions') or ())
        for item in (slot_map.get('native_ib_overrides') or ())
    ]
    synthesized_persist = synthesize_persist_switch_domains(
        condition_texts,
        {var for var in persist_variables if driver_key(var) not in endpoint_controls}
        if endpoint_controls else persist_variables,
        switch_domains,
        float_switch_domains,
        dynamic_variables,
        key_swaps,
        efmi_defaults,
        legacy_names='efmi_switch_aliases_json' not in scene,
    )
    if synthesized_persist:
        print(
            'SYNTHESIZED_PERSIST_SWITCH_DOMAINS',
            synthesized_persist,
            '(GUI-driven or manual-edit toggles without key bindings)',
        )

    switchable: dict[str, Any] = {}
    always_hidden: set[str] = set()
    alternatives_by_object: dict[str, list[Any]] = {}
    for obj in list(all_reconstructed):
        condition_text = object_condition_text(obj, alias_sources)
        alternatives = switch_condition_alternatives(
            {'efmi_conditions': condition_text, 'efmi_component': obj['efmi_component']},
            toggle_aliases,
            switch_domains,
            efmi_defaults,
            dynamic_variables,
            compact_boxes=True,
            persist_variables=persist_variables,
            time_variables=time_variables,
            float_switch_domains=float_switch_domains,
        )
        if alternatives == FALSE:
            always_hidden.add(obj.name)
            print(
                'CONDITION_ALWAYS_HIDDEN',
                obj.name,
                condition_text,
            )
            continue
        if use_efmi_switches and alternatives is not None:
            alternatives_by_object[obj.name] = alternatives

    # Every object the export stage copies, in the order it copies them
    # (``naming``): ``{kind, source, index, object}``.
    derived_copies: list[dict[str, Any]] = []
    if use_efmi_switches:
        comp_obj_counts: dict[int, int] = {}
        for obj in all_reconstructed:
            cid_o = int(obj['efmi_component'])
            comp_obj_counts[cid_o] = comp_obj_counts.get(cid_o, 0) + 1

        # Compact Cartesian boxes already group single-variable multi-value ORs
        # (`($shoe == 0 || $shoe == 2)`), cloning ONLY when a non-rectangular
        # multi-variable disjunction requires `>= 2` disjoint Cartesian boxes.
        additions = []
        for obj in list(all_reconstructed):
            alternatives = alternatives_by_object.get(obj.name) or []
            if len(alternatives) <= 1:
                continue
            alternatives_by_object[obj.name] = [alternatives[0]]
            for index, alternative in enumerate(alternatives[1:], 1):
                dup = obj.copy()
                dup.data = obj.data.copy()
                dup.name = disjunction_box_name(obj.name, index)
                derived_copies.append(
                    {'kind': 'alt', 'source': obj.name, 'index': index, 'object': dup.name}
                )
                collection = (
                    obj.users_collection[0]
                    if obj.users_collection
                    else bpy.context.scene.collection
                )
                collection.objects.link(dup)
                dup.hide_render = False
                try:
                    dup.hide_set(False)
                except RuntimeError:
                    pass
                alternatives_by_object[dup.name] = [alternative]
                additions.append(dup)
        all_reconstructed.extend(additions)
        print('CONDITION_OR_SPLITS', len(additions))

        cand_by_var: dict[str, list[Any]] = {}
        for obj in all_reconstructed:
            for alternative in alternatives_by_object.get(obj.name) or []:
                for variable, _value in alternative:
                    cand_by_var.setdefault(variable, []).append(obj)
        for obj in all_reconstructed:
            alternatives = alternatives_by_object.get(obj.name)
            if not alternatives:
                continue
            assignment = alternatives[0]
            usable = False
            for variable, _value in assignment:
                if variable in key_swaps or not _is_static_component_wrapper(
                    variable,
                    cand_by_var.get(variable, []),
                    comp_obj_counts,
                    key_swaps,
                ):
                    usable = True
                    break
            if usable and assignment:
                switchable[obj.name] = assignment

    reconstructed = []
    for obj in all_reconstructed:
        if obj.name in always_hidden:
            continue
        if use_efmi_switches and obj.name in switchable:
            reconstructed.append(obj)
        elif not obj.get('hidden_by_default_key_state', False):
            reconstructed.append(obj)

    skip_policy_cids = set(export_policies.get('skip_components') or ())
    if skip_policy_cids:
        reconstructed = [
            o for o in reconstructed if int(o['efmi_component']) not in skip_policy_cids
        ]
    mapped_cids = set(components)
    all_recon_cids = {int(o['efmi_component']) for o in all_reconstructed}
    filtered_lods = slot_map.get('filtered_lod_components', [])
    missing_map = all_recon_cids - mapped_cids
    skipped_unmapped_components = sorted(missing_map.difference(row['component'] for row in filtered_lods))
    if missing_map:
        reconstructed = [
            o for o in reconstructed if int(o['efmi_component']) in mapped_cids
        ]
        if skipped_unmapped_components:
            print('SKIPPED_UNMAPPED_COMPONENTS', skipped_unmapped_components)
        if not reconstructed and not has_non_geom_work:
            raise RuntimeError(
                f'no mapped components remain: unmapped {skipped_unmapped_components}, '
                f'filtered LODs {filtered_lods}'
            )
    recon_cids = {int(o['efmi_component']) for o in reconstructed}

    def target_token(obj: Any) -> str:
        entry = components[int(obj['efmi_component'])]
        draw_targets = entry.get('draw_official_targets') or {}
        if draw_targets and 'efmi_draw_index' in obj:
            hit = draw_targets.get(str(int(obj['efmi_draw_index'])))
            if hit:
                return str(hit)
        range_targets = entry.get('draw_official_targets_by_range') or {}
        if range_targets and 'efmi_draw_first' in obj and 'efmi_draw_count' in obj:
            rkey = f"{int(obj['efmi_draw_first'])}:{int(obj['efmi_draw_count'])}"
            hit = range_targets.get(rkey)
            if hit:
                return str(hit)
        return Path(entry['mesh']).stem

    def find_official(token: str) -> Any:
        lowered = token.lower()
        exact = [
            o
            for o in bpy.data.objects
            if o.type == 'MESH'
            and 'efmi_component' not in o
            and (
                o.name.lower() == lowered
                or str(o.data.get('eiem_asset', '')).lower() == lowered
            )
        ]
        if len(exact) == 1:
            return exact[0]
        candidates = [
            o
            for o in bpy.data.objects
            if o.type == 'MESH'
            and 'efmi_component' not in o
            and lowered in o.name.lower()
        ]
        if len(candidates) != 1:
            raise RuntimeError(
                f'official token {token} '
                f'candidates={[o.name for o in candidates]}'
            )
        return candidates[0]

    official_by_component = {
        cid: find_official(Path(entry['mesh']).stem)
        for cid, entry in components.items()
    }

    def official_for_object(obj: Any) -> Any:
        token = target_token(obj)
        cid_o = int(obj['efmi_component'])
        primary_stem = Path(components[cid_o]['mesh']).stem
        if token.casefold() == primary_stem.casefold() and cid_o in official_by_component:
            return official_by_component[cid_o]
        return find_official(token)

    reconstructed, renderer_material_pass_reports = expand_renderer_material_passes(
        reconstructed,
        components,
        official_by_component,
        switchable,
        official_for_object=official_for_object,
    )
    derived_copies.extend(
        {
            'kind': 'mpass', 'source': row['object'],
            'index': created['material_slot'], 'object': created['object'],
        }
        for row in renderer_material_pass_reports
        for created in row['passes']
    )
    if renderer_material_pass_reports:
        print(
            'EXPANDED_RENDERER_MATERIAL_PASSES',
            len(renderer_material_pass_reports),
            sum(len(row['passes']) for row in renderer_material_pass_reports),
        )
    slot_component: dict[str, int] = {}
    slot_donors: dict[str, Any] = {}
    all_slot_entries = list(components.items()) + list(
        donor_only_components.items()
    )
    for cid, entry in all_slot_entries:
        off = official_by_component.get(cid)
        if off is None:
            try:
                off = find_official(Path(entry['mesh']).stem)
            except RuntimeError:
                continue
        donor_cache: dict[str, Any] = {}
        for global_slot, info in entry.get('slots', {}).items():
            slot = str(global_slot)
            slot_component[slot] = cid
            donor_off = off
            donor_local = int(info.get('local_index', 0))
            donor_mesh_tok = str(info.get('donor_mesh') or '').strip()
            if donor_mesh_tok:
                if donor_mesh_tok not in donor_cache:
                    try:
                        donor_cache[donor_mesh_tok] = find_official(donor_mesh_tok)
                    except RuntimeError:
                        donor_cache[donor_mesh_tok] = off
                donor_off = donor_cache[donor_mesh_tok]
                donor_local = int(info.get('donor_local_index', donor_local))
            donors = official_slot_donor(donor_off, donor_local, addon)
            if donors:
                slot_donors[slot] = donors

    copy_data_keys = (
        'eiem_section',
        'eiem_source',
        'eiem_asset',
        'eiem_target_path',
        'eiem_target_asset',
        'eiem_coordinate_space',
    )
    bindings: list[dict[str, Any]] = []
    bound: list[Any] = []
    material_reports: list[dict[str, Any]] = []
    matched_uvs: set[str] = set()
    effect_diagnostics: list[dict[str, Any]] = []
    seen_effect_diagnostics: set[tuple[Any, ...]] = set()
    expected: PartTextures = {}
    texture_inputs: dict[str, str] = {}
    from studio.pipeline.blender.export.emission import EmissionCoverage

    glow = EmissionCoverage()
    branch_handoffs: dict[str, dict[str, str]] = {}
    mod_root = Path(slot_map.get('mod_root', ''))
    if not mod_root.is_absolute():
        mod_root = (ROOT / mod_root).resolve()

    # Resolve switch-conditioned global texture hash overrides (`#13`).
    cond_tex_sections: list[dict[str, Any]] = list(
        slot_map.get('conditional_texture_sections') or []
    )
    if not cond_tex_sections:
        raw_cond_overrides = _parse_json_scene_prop(
            scene, 'efmi_conditional_texture_overrides_json', []
        )
        src_pkg_str = str(slot_map.get('source_package') or '')
        if raw_cond_overrides and src_pkg_str:
            official_hashes = _load_or_compute_official_texture_hashes(
                Path(src_pkg_str)
            )
            for item in raw_cond_overrides:
                if not isinstance(item, dict):
                    continue
                digest = str(item.get('hash') or '').strip().lower()
                sec_name = official_hashes.get(digest)
                rel = str(item.get('path') or '').replace('\\', '/').strip()
                res_name = str(item.get('resource') or '').strip()
                if not rel and res_name:
                    rinfo = efmi_resources.get(res_name) or {}
                    rel = str(
                        rinfo.get('normalized_filename')
                        or rinfo.get('filename')
                        or ''
                    )
                if sec_name and rel:
                    cond_tex_sections.append({
                        'hash': digest,
                        'section': sec_name,
                        'conditions': [
                            str(c)
                            for c in (item.get('conditions') or ())
                            if str(c).strip()
                        ],
                        'resource': res_name,
                        'path': rel,
                    })

    def apply_overrides_to_material_clone(
        clone: Any, overrides: Mapping[str, str]
    ) -> None:
        """Write texture overrides onto ``clone`` and activate/reset emission as needed."""
        apply_material_slot_overrides(clone, overrides, addon)

    def find_auto_ttl_donor() -> tuple[Any, Any]:
        """Locate a native transparent cloth material on the imported character."""
        candidates = []
        excluded = (
            'hairt',
            'hairshadow',
            'eyeshadow',
            'iris',
            'brow',
            'vfx',
            'face',
            'eye',
        )
        for obj in sorted(bpy.data.objects, key=lambda o: o.name.lower()):
            if obj.type != 'MESH' or 'efmi_component' in obj:
                continue
            low = obj.name.lower()
            if 'lod0' not in low or 'cloth' not in low:
                continue
            if any(bad in low for bad in excluded):
                continue
            for slot in obj.material_slots:
                mat = slot.material
                if mat is None:
                    continue
                if str(mat.get('eiem_float._SurfaceType', '0')).strip() in (
                    '1',
                    '1.0',
                ):
                    bm = str(mat.get('eiem_float._BlendMode', '0')).strip()
                    score = (0 if bm in ('4', '4.0') else 1, low)
                    candidates.append((score, obj, mat))
        if not candidates:
            return None, None
        candidates.sort(key=lambda x: x[0])
        return candidates[0][1], candidates[0][2]

    ttl_source_mat = None
    auto_ttl_donor_info = None
    if ttl_material_token:
        ttl_source_obj = find_official(ttl_material_token)
        ttl_source_mat = next(
            (s.material for s in ttl_source_obj.material_slots if s.material),
            None,
        )
        if ttl_source_mat is None:
            raise RuntimeError(
                f'TTL material token {ttl_material_token} has no material'
            )
    elif use_ttl_transparent and any(
        o.get('efmi_ttl_draw') for o in reconstructed
    ):
        auto_obj, auto_mat = find_auto_ttl_donor()
        if auto_mat is not None:
            ttl_source_mat = auto_mat
            auto_ttl_donor_info = {
                'object': auto_obj.name,
                'material': auto_mat.name,
            }
            print('AUTO_TTL_DONOR', auto_obj.name, auto_mat.name)

    ttl_objects = sorted(
        (o for o in reconstructed if o.get('efmi_ttl_draw')),
        key=lambda o: (
            int(o.get('efmi_component', 0)),
            int(o.get('efmi_draw_first', 0)),
            int(o.get('efmi_draw_count', 0)),
            o.name,
        ),
    )
    ttl_groups: dict[tuple[int, int], list[Any]] = {}
    for obj in ttl_objects:
        grp_key = (
            int(obj.get('efmi_component', 0)),
            int(obj.get('efmi_draw_count', 0)),
        )
        ttl_groups.setdefault(grp_key, []).append(obj)
    ttl_ordered_groups = sorted(
        ttl_groups.values(),
        key=lambda objs: (
            min(int(o.get('efmi_draw_first', 0)) for o in objs),
            min(o.name for o in objs),
        ),
    )
    ttl_layer_order: dict[str, int] = {}
    for layer, objs in enumerate(ttl_ordered_groups, 1):
        for obj in objs:
            ttl_layer_order[obj.name] = layer

    def apply_section_textures(
        material: Any, overrides: dict[str, str], warnings: list[str]
    ) -> None:
        sections = dict(slot_map.get('texture_sections') or {})
        if not use_efmi_switches and cond_tex_sections:
            for item in cond_tex_sections:
                cond_expr = combine_conditions(item.get('conditions') or ())
                if not cond_expr or disjoint_condition_boxes(
                    cond_expr,
                    {},
                    defaults=efmi_defaults,
                    dynamic=dynamic_variables,
                    toggle_aliases=toggle_aliases,
                    persist_variables=persist_variables,
                    time_variables=time_variables,
                ) is None:
                    sections[str(item['section'])] = str(item['path'])
        for key, section in json_prop(
            material, 'eiem_texture_sections_json', {}
        ).items():
            prop = key.removeprefix('texture.')
            if (
                not key.startswith('texture.')
                or section not in sections
                or prop in overrides
            ):
                continue
            path = (mod_root / sections[section]).resolve()
            if not path.is_file():
                warnings.append(f'{section}: missing texture file {path}')
                continue
            overrides[prop], note = ensure_eff_supported_texture(
                path, prop, out
            )
            if note:
                warnings.append(note)

    channel_transfer_reports: list[dict[str, Any]] = []
    texcoord_move_reports: list[dict[str, Any]] = []
    official_vertex_cache: dict[int, Any] = {}
    for ef in reconstructed:
        token = target_token(ef)
        off = find_official(token)
        transfer_result = transfer_author_channels(
            ef, off, official_cache=official_vertex_cache
        )
        if transfer_result:
            transfer_result = dict(transfer_result)
            transfer_result['object'] = ef.name
            channel_transfer_reports.append(transfer_result)
        cid = int(ef['efmi_component'])
        entry = components[cid]
        authored_metadata = {
            key: ef.data[key]
            for key in (
                'author_uv_dimensions_json',
                'eiem_uv_dimensions_json',
                'author_uv_slots_json',
                'eiem_blend_shapes_json',
                'eiem_normal_baseline_crc',
            )
            if key in ef.data
        }
        for key in list(ef.data.keys()):
            if key.startswith('eiem_') or key.startswith('author_'):
                del ef.data[key]
        for key, value in authored_metadata.items():
            ef.data[key] = value
        for key in copy_data_keys:
            if key in off.data:
                ef.data[key] = off.data[key]
        if ef.data.uv_layers:
            ef.data.uv_layers[0].name = 'UV0'
        texcoord_move = align_texcoord_channels(ef, off)
        if texcoord_move:
            texcoord_move_reports.append(texcoord_move)

        group_path_map = ef.get('eiem_vertex_group_bone_paths_json')
        for key in list(ef.keys()):
            if key.startswith('eiem_') and key not in _MATERIAL_SCOPE_IDPROPS:
                del ef[key]
        for key in off.keys():
            if key.startswith('eiem_') and key not in _MATERIAL_SCOPE_IDPROPS:
                ef[key] = off[key]
        material_cid = ef.get('efmi_material_component')
        material_off = official_by_component.get(material_cid, off)
        _sync_material_scope(ef, material_off)
        if group_path_map:
            ef['eiem_vertex_group_bone_paths_json'] = group_path_map

        while len(ef.data.materials):
            ef.data.materials.pop(index=0)
        for slot in material_off.material_slots:
            ef.data.materials.append(slot.material)
        if (
            cid in official_by_component
            and off is not official_by_component[cid]
            and 'efmi_effective_material_slot' not in ef
        ):
            material_slot = 0
        else:
            material_slot = material_slot_for_object(ef, entry)
        if material_slot >= len(ef.data.materials):
            raise RuntimeError(
                f'{ef.name}: official material slot {material_slot} outside '
                f'copied materials ({len(ef.data.materials)})'
            )
        source_mat = ef.data.materials[material_slot]
        material_spec: dict[str, str] = {}
        material_warnings: list[str] = []
        if material_cid is not None and material_cid not in official_by_component:
            material_warnings.append(f'CrossIB material component {material_cid} unavailable; using C{cid}')
        ttl_transparent = use_ttl_transparent and bool(ef.get('efmi_ttl_draw'))
        base_mat = (
            ttl_source_mat
            if ttl_transparent and ttl_source_mat is not None
            else source_mat
        )
        decoded_decision = decode_material_decision(
            ef.get('efmi_material_decision_json')
        )
        if decoded_decision is not None and decoded_decision.diagnostics:
            for diag in decoded_decision.diagnostics:
                branch = branch_texture(diag)
                if branch:
                    kind, resource = branch
                    if ef.get('efmi_morph_endpoint_json'):
                        resource = decoded_decision.textures.get(kind, resource)
                    branch_handoffs.setdefault(ef.name, {})[kind] = resource
                    expected.setdefault(ef.name, {})[kind] = []
                    continue
                diag_key = (
                    diag.draw_name,
                    diag.layer,
                    diag.capability,
                    diag.tier,
                    diag.effect_summary,
                    diag.why_not_exact,
                    diag.what_is_lost,
                    diag.applied_fallback,
                    diag.evidence,
                )
                if diag_key in seen_effect_diagnostics:
                    continue
                seen_effect_diagnostics.add(diag_key)
                effect_diagnostics.append({
                    'draw_name': diag.draw_name,
                    'layer': diag.layer,
                    'capability': diag.capability,
                    'tier': diag.tier,
                    'effect_summary': diag.effect_summary,
                    'why_not_exact': diag.why_not_exact,
                    'what_is_lost': diag.what_is_lost,
                    'applied_fallback': diag.applied_fallback,
                    'evidence': list(diag.evidence),
                })
        applied_props = {}
        bound_resources = {}
        if use_efmi_materials and base_mat is not None:
            material_entry = dict(components.get(material_cid, entry))
            draw_textures_json = ef.get('efmi_texture_overrides_json')
            if draw_textures_json:
                try:
                    draw_textures = json.loads(draw_textures_json)
                except (TypeError, ValueError):
                    draw_textures = None
                if isinstance(draw_textures, dict):
                    material_entry['textures'] = draw_textures
            # An adapter's decision on this draw (``efmi_material_decision_json``,
            # written at reconstruction) settles the texture kinds it names;
            # the parser's table stays in force for every other kind, and for
            # the whole draw when no adapter decided anything.
            decision_warnings: list[str] = []
            if ef.get('efmi_material_decision_json'):
                decided_textures, decision_warnings = decided_texture_overrides(
                    material_entry.get('textures'),
                    ef.get('efmi_material_decision_json'),
                    efmi_resources,
                )
                if decided_textures is not None:
                    material_entry['textures'] = decided_textures
            if ttl_transparent:
                material_entry['ttl_mask_used'] = True
            if decoded_decision is not None and decoded_decision.emission is not None:
                material_entry['glow_resource'] = decoded_decision.emission.glow_resource
                if decoded_decision.emission.glow_resource:
                    glow.resources.add(decoded_decision.emission.glow_resource)
            material_spec, slot_warnings = material_texture_overrides(
                material_entry, base_mat, mod_root, out, inputs=texture_inputs,
                bound_resources=bound_resources,
            )
            material_warnings.extend(decision_warnings + slot_warnings)
            baked_diffuse_rows = json_prop(ef, 'efmi_baked_diffuse_variants_json', [])
            if (
                isinstance(baked_diffuse_rows, list)
                and len(baked_diffuse_rows) == 1
                and isinstance(baked_diffuse_rows[0], dict)
                and not baked_diffuse_rows[0].get('conditions')
            ):
                baked_tex = Path(str(baked_diffuse_rows[0].get('texture') or ''))
                if not baked_tex.is_file():
                    raise ValueError(
                        f'{ef.name}: incomplete baked diffuse variant '
                        f'{baked_diffuse_rows[0]}'
                    )
                resolved_baked = str(baked_tex.resolve())
                material_spec['_BaseMap'] = resolved_baked
                base_input = baked_diffuse_rows[0].get('base_input')
                if base_input and 'Diffuse' in branch_handoffs.get(ef.name, {}):
                    texture_inputs[resolved_baked] = str(Path(base_input).resolve())
                del ef['efmi_baked_diffuse_variants_json']
            for recipe in decoded_decision.bake_recipes if decoded_decision else ():
                if recipe.op != 'lightmap_channel':
                    continue
                light = (material_entry.get('textures') or {}).get('LightMap') or {}
                raw_mor = material_spec.get('_MetallicGlossMap')
                if not raw_mor or recipe.inputs != (light.get('resource'),):
                    raise ValueError(f'{ef.name}: lightmap_channel LightMap mismatch')
                baked_mor = bake_lightmap_channel(Path(raw_mor), map_path.parent / 'mor-textures',
                                                  **recipe.params)
                material_spec['_MetallicGlossMap'] = str(baked_mor)
                texture_inputs[str(baked_mor)] = raw_mor

            ttl_baked = False
            ttl_alpha_expr = str(ef.get('efmi_ttl_alpha_expr') or '').strip()
            resolved_ttl_alpha = ef.get('efmi_ttl_alpha')
            if ttl_alpha_expr and resolved_ttl_alpha is None:
                eval_def = eval_scalar_expression(ttl_alpha_expr, efmi_defaults)
                if eval_def is not None:
                    resolved_ttl_alpha = max(0.0, float(eval_def))

            # The TTL adapter's decision on this draw's opacity
            # (``efmi_material_decision_json``) names the bake: one diffuse per
            # step of the opacity key it kept, or one at the alpha it kept.
            # A draw it did not decide, or a payload it cannot read, takes the
            # fallback path below, unchanged.
            ttl_plan = decided_ttl_bake_plan(
                decoded_decision,
                use_efmi_color_switches and not ef.get('efmi_baked_diffuse_variants_json'),
                float_switch_domains,
                efmi_defaults_int,
                _assignment_to_box(switchable.get(ef.name)) if use_efmi_switches else {},
                ttl_alpha_expr,
                efmi_defaults,
            ) if ttl_transparent and material_spec.get('_BaseMap') else None
            if ttl_plan is not None:
                raw_base_map = material_spec['_BaseMap']
                mask = (
                    (material_entry.get('textures') or {}).get('Mask') or {}
                ).get('path')
                mask_path = mod_root / mask if mask else None
                ttl_channel = ttl_plan.mask_channel
                ttl_invert = ttl_plan.mask_invert
                ttl_cache_dir = default_ttl_cache_dir()
                if ttl_plan.variants:
                    variant_rows: list[dict[str, Any]] = []
                    default_baked: Path | None = None
                    if len(ttl_plan.variants) >= 2:
                        find_texconv_for_ttl()
                        with ThreadPoolExecutor(max_workers=3) as pool:
                            futures = [
                                (
                                    st_idx,
                                    pool.submit(
                                        bake_ttl_diffuse,
                                        raw_base_map,
                                        mask_path,
                                        ttl_channel,
                                        st_alpha,
                                        ttl_cache_dir,
                                        invert=ttl_invert,
                                    ),
                                )
                                for st_idx, st_alpha in ttl_plan.variants
                            ]
                            baked_pairs = [(st_idx, fut.result()) for st_idx, fut in futures]
                    else:
                        baked_pairs = [
                            (
                                st_idx,
                                bake_ttl_diffuse(
                                    raw_base_map,
                                    mask_path,
                                    ttl_channel,
                                    st_alpha,
                                    ttl_cache_dir,
                                    invert=ttl_invert,
                                ),
                            )
                            for st_idx, st_alpha in ttl_plan.variants
                        ]
                    for st_idx, baked_p in baked_pairs:
                        variant_rows.append({
                            'conditions': {ttl_plan.variable: st_idx},
                            'texture': str(baked_p),
                            'source': TTL_VARIANT_SOURCE,
                        })
                        if st_idx == ttl_plan.default_state:
                            default_baked = baked_p
                    material_spec['_BaseMap'] = str(
                        default_baked or variant_rows[0]['texture']
                    )
                    ef['efmi_baked_diffuse_variants_json'] = json.dumps(
                        variant_rows
                    )
                else:
                    material_spec['_BaseMap'] = str(
                        bake_ttl_diffuse(
                            raw_base_map,
                            mask_path,
                            ttl_channel,
                            ttl_plan.alpha,
                            ttl_cache_dir,
                            invert=ttl_invert,
                        )
                    )
                ttl_baked = True
            elif ttl_transparent and material_spec.get('_BaseMap'):
                raw_base_map = material_spec['_BaseMap']
                mask = (
                    (material_entry.get('textures') or {}).get('Mask') or {}
                ).get('path')
                mask_path = mod_root / mask if mask else None
                ttl_channel = int(ef.get('efmi_ttl_mask_channel', 0))
                ttl_invert = bool(ef.get('efmi_ttl_mask_invert', False))
                ttl_cache_dir = default_ttl_cache_dir()

                # Check if `ttl_alpha_expr` is driven by a float cycle switch
                # (`#4`, `#9` `$stocking_opacity / 0.3`).  Note: `$\EFMITTL\alpha`
                # is a pre-saturation multiplier (`saturate(mask * alpha)`) that
                # is routinely `> 1.0`, so never clamp `min(1.0, ...)` before
                # `bake_ttl_diffuse`!
                expr_fvars = [
                    fvar
                    for fvar in float_switch_domains
                    if fvar.casefold() in ttl_alpha_expr.casefold()
                ]
                if (
                    len(expr_fvars) == 1
                    and use_efmi_color_switches
                    and not ef.get('efmi_baked_diffuse_variants_json')
                ):
                    fvar = expr_fvars[0]
                    fvals = float_switch_domains[fvar]
                    def_idx = efmi_defaults_int.get(fvar, 0)
                    ef_box = (
                        _assignment_to_box(switchable.get(ef.name))
                        if use_efmi_switches
                        else {}
                    )
                    allowed_states: set[int] | None = None
                    for b_var, b_vals in ef_box.items():
                        if b_var.casefold() == fvar.casefold():
                            allowed_states = set(b_vals)
                            break
                    reachable_pairs = [
                        (st_idx, fval)
                        for st_idx, fval in enumerate(fvals)
                        if allowed_states is None or st_idx in allowed_states
                    ]
                    if len(reachable_pairs) >= 2:
                        variant_rows: list[dict[str, Any]] = []
                        default_baked: Path | None = None
                        state_alphas: list[tuple[int, float]] = []
                        for st_idx, fval in reachable_pairs:
                            env = dict(efmi_defaults)
                            env[fvar] = fval
                            st_alpha = eval_scalar_expression(
                                ttl_alpha_expr, env
                            )
                            if st_alpha is None:
                                st_alpha = float(
                                    resolved_ttl_alpha
                                    if resolved_ttl_alpha is not None
                                    else 1.0
                                )
                            state_alphas.append((st_idx, max(0.0, float(st_alpha))))
                        find_texconv_for_ttl()
                        with ThreadPoolExecutor(max_workers=3) as pool:
                            futures = [
                                (
                                    st_idx,
                                    pool.submit(
                                        bake_ttl_diffuse,
                                        raw_base_map,
                                        mask_path,
                                        ttl_channel,
                                        st_alpha,
                                        ttl_cache_dir,
                                        invert=ttl_invert,
                                    ),
                                )
                                for st_idx, st_alpha in state_alphas
                            ]
                            baked_pairs = [(st_idx, fut.result()) for st_idx, fut in futures]
                        for st_idx, baked_p in baked_pairs:
                            variant_rows.append({
                                'conditions': {fvar: st_idx},
                                'texture': str(baked_p),
                                'source': TTL_VARIANT_SOURCE,
                            })
                            if st_idx == def_idx:
                                default_baked = baked_p
                        material_spec['_BaseMap'] = str(
                            default_baked or variant_rows[0]['texture']
                        )
                        ef['efmi_baked_diffuse_variants_json'] = json.dumps(
                            variant_rows
                        )
                        ttl_baked = True
                    else:
                        if len(reachable_pairs) == 1:
                            env = dict(efmi_defaults)
                            env[fvar] = reachable_pairs[0][1]
                            single_alpha = eval_scalar_expression(
                                ttl_alpha_expr, env
                            )
                        else:
                            single_alpha = None
                        alpha_scalar = max(
                            0.0,
                            float(
                                single_alpha
                                if single_alpha is not None
                                else (
                                    resolved_ttl_alpha
                                    if resolved_ttl_alpha is not None
                                    else 1.0
                                )
                            ),
                        )
                        material_spec['_BaseMap'] = str(
                            bake_ttl_diffuse(
                                raw_base_map,
                                mask_path,
                                ttl_channel,
                                alpha_scalar,
                                ttl_cache_dir,
                                invert=ttl_invert,
                            )
                        )
                        ttl_baked = True
                else:
                    alpha_scalar = (
                        max(0.0, float(resolved_ttl_alpha))
                        if resolved_ttl_alpha is not None
                        else 1.0
                    )
                    material_spec['_BaseMap'] = str(
                        bake_ttl_diffuse(
                            raw_base_map,
                            mask_path,
                            ttl_channel,
                            alpha_scalar,
                            ttl_cache_dir,
                            invert=ttl_invert,
                        )
                    )
                    ttl_baked = True

            if ttl_baked and 'Diffuse' in branch_handoffs.get(ef.name, {}):
                texture_inputs[material_spec['_BaseMap']] = raw_base_map
                for variant in json_prop(ef, 'efmi_baked_diffuse_variants_json', []):
                    if variant.get('source') == TTL_VARIANT_SOURCE:
                        texture_inputs[variant['texture']] = raw_base_map
            apply_section_textures(base_mat, material_spec, material_warnings)
            transfer_coverage = float(
                (transfer_result or {}).get('coverage', 0.0)
            )
            uv_layout_matches_official = (
                len(ef.data.polygons) == len(off.data.polygons)
                and transfer_coverage >= 0.90
            )
            if uv_layout_matches_official:
                matched_uvs.add(ef.name)
            # `_HairBrowMask` is not a ordinary surface texture: it is a
            # visibility mask authored in the official hair mesh's UV space.
            # Carrying it onto topologically/UV-incompatible replacement hair
            # makes the shader classify unrelated texels as brow/forehead and
            # can erase large parts of the mesh.  A mod-supplied mask remains
            # authoritative; only the incompatible inherited mask is disabled.
            neutralize_inherited_hair_brow_mask = (
                should_neutralize_inherited_hair_brow_mask(
                    base_mat, material_spec, uv_layout_matches_official
                )
            )
            has_v4_transparency = (
                decoded_decision is not None
                and decoded_decision.transparency is not None
            )
            has_v4_mat_props = (
                decoded_decision is not None
                and bool(decoded_decision.material_props)
            )
            has_v4_emission = (
                decoded_decision is not None
                and decoded_decision.emission is not None
            )
            if (
                material_spec
                or ttl_transparent
                or neutralize_inherited_hair_brow_mask
                or has_v4_transparency
                or has_v4_mat_props
                or has_v4_emission
            ):
                clone = base_mat.copy()
                clone.name = (
                    base_mat.name
                    + '_EFMI_C'
                    + str(cid)
                    + '_'
                    + re.sub(r'[^A-Za-z0-9_]+', '_', ef.name)[:28]
                )
                if neutralize_inherited_hair_brow_mask:
                    clone['eiem_float._HairBrowMaskThreshold'] = '0'
                    material_warnings.append(
                        'neutralized inherited UV-space _HairBrowMask on '
                        'replacement geometry'
                    )
                if ttl_transparent:
                    layer = ttl_layer_order.get(ef.name, 1)
                    clone['eiem_render_queue'] = str(3000 + layer)
                    clone['eiem_float._characterRenderQueue'] = str(
                        2000 + layer
                    )
                    if ttl_source_mat is None:
                        for key, value in {
                            '_SurfaceType': '1',
                            '_BlendMode': '0',
                            '_SrcBlend': '5',
                            '_DstBlend': '10',
                            '_AlphaPremultiply': '0',
                            '_AlphaSrcBlend': '1',
                            '_AlphaDstBlend': '10',
                            '_Cull': '2',
                            '_ZWrite': '1',
                            '_TransparentDepthWrite': '1',
                            '_EnableOutline': '0',
                            '_OutlineTransparent': '1',
                            '_QueueOffset': '15',
                            '_TransparentSortPriority': '-15',
                            '_UseShadowLutTex': '1',
                            '_ShadowColorInput': '1',
                            '_EnableAlphaTest': '0',
                            '_UseEmission': '0',
                        }.items():
                            clone['eiem_float.' + key] = value
                        material_warnings.append(
                            'TTL transparent material approximation applied'
                        )
                    else:
                        clone['eiem_float._EnableAlphaTest'] = '0'
                        clone['eiem_float._EnableOutline'] = '0'
                        material_warnings.append(
                            'TTL transparent donor material used: '
                            + ttl_source_mat.name
                        )
                    if ttl_baked:
                        clone['eiem_float._VFXColorAlpha'] = '1'
                    elif resolved_ttl_alpha is not None:
                        clone['eiem_float._VFXColorAlpha'] = str(
                            max(0.0, min(1.0, float(resolved_ttl_alpha)))
                        )
                if has_v4_transparency:
                    t = decoded_decision.transparency
                    assert t is not None
                    if t.mode == 'alpha_test':
                        clone['eiem_float._EnableAlphaTest'] = '1'
                        clone['eiem_keyword._ALPHATEST_ON'] = '1'
                        if t.threshold is not None:
                            clone['eiem_float._AlphaClipThreshold'] = (
                                f'{t.threshold:g}'
                            )
                            if t.threshold > 0.9:
                                material_warnings.append(
                                    f'extreme _AlphaClipThreshold={t.threshold:g} '
                                    'requires in-game verification under BC7 compression'
                                )
                        clone['eiem_render_queue'] = '2450'
                    elif t.mode in ('alpha_blend', 'layered_blend'):
                        blend_edits = {
                            'float._SurfaceType': '1',
                            'float._BlendMode': '0',
                            'float._SrcBlend': str(
                                t.src_blend if t.src_blend is not None else 5
                            ),
                            'float._DstBlend': str(
                                t.dst_blend if t.dst_blend is not None else 10
                            ),
                            'float._AlphaSrcBlend': str(
                                t.alpha_src_blend
                                if t.alpha_src_blend is not None
                                else 1
                            ),
                            'float._AlphaDstBlend': str(
                                t.alpha_dst_blend
                                if t.alpha_dst_blend is not None
                                else 10
                            ),
                            'float._AlphaPremultiply': '0',
                            'float._ZWrite': str(
                                t.zwrite if t.zwrite is not None else 0
                            ),
                            'float._TransparentDepthWrite': str(
                                t.zwrite if t.zwrite is not None else 0
                            ),
                            'float._EnableAlphaTest': '0',
                            'float._EnableOutline': '0',
                            'keyword._ALPHABLEND_ON': '1',
                            'keyword._ALPHATEST_ON': '0',
                            'keyword._ALPHAPREMULTIPLY_ON': '0',
                            'render_queue': str(
                                t.render_queue
                                if t.render_queue is not None
                                else (3000 + (t.layer_index or 1))
                            ),
                        }
                        safe_blend, rejected_blend = validate_effmat_edits(
                            blend_edits
                        )
                        for rejected_reason in rejected_blend:
                            material_warnings.append(
                                f'rejected transparency edit: {rejected_reason}'
                            )
                        for prop_key, prop_val in safe_blend.items():
                            clone['eiem_' + prop_key] = prop_val
                        if not t.donor_material and ttl_source_mat is None:
                            material_warnings.append(
                                f'{t.mode} transparency synthesized without '
                                'an official transparent donor material'
                            )
                    elif t.mode == 'unsupported':
                        material_warnings.append(
                            'unsupported transparency mode; skipped forcing '
                            'alpha_test cutout'
                        )
                # Snapshot pre-override donor state so empty-string `color_bindings`
                # resets (e.g. `$glowToggle == 1 -> {'Emissive': ''}`) can cleanly
                # revert overridden slots and disable emission on non-glow variants.
                snapshot_material_donor_state(clone)
                # Apply texture overrides AFTER TTL base properties so custom
                # emissive overrides on TTL draws still activate `_UseEmission`.
                apply_overrides_to_material_clone(clone, material_spec)
                if has_v4_mat_props:
                    safe_props, rejected_props = validate_effmat_edits(
                        decoded_decision.material_props
                    )
                    for rejected_reason in rejected_props:
                        material_warnings.append(
                            f'rejected material_prop edit: {rejected_reason}'
                        )
                    for prop_key, prop_val in safe_props.items():
                        clone['eiem_' + prop_key] = prop_val
                        applied_props[prop_key] = prop_val
                ef.data.materials[material_slot] = clone
        if len(ef.data.polygons):
            ef.data.polygons.foreach_set(
                'material_index',
                np.full(len(ef.data.polygons), material_slot, dtype=np.int32),
            )
        assigned = ef.data.materials[material_slot]
        material_reports.append(material_assignment(
            ef, material_slot, source_mat,
            template=base_mat if use_efmi_materials else source_mat,
            component=cid,
            source_index=ef.get('efmi_draw_index'),
            pixel_constants=json.loads(ef.get('efmi_pixel_constants_json', '{}')),
            applied_material_props=applied_props,
            bound_resources=bound_resources,
            material_component=material_cid if material_cid is not None else cid,
            material_target=material_off.data.get('eiem_asset') or material_off.name,
            alpha_test={
                'enabled': _safe_float_prop(assigned, 'eiem_float._EnableAlphaTest') > 0.5,
                'threshold': _safe_float_prop(assigned, 'eiem_float._AlphaClipThreshold', 0.5),
            } if assigned is not None else None,
            texture_overrides=material_spec,
            ttl_transparent=ttl_transparent,
            material_decision=ef.get('efmi_material_decision_json'),
            warnings=material_warnings,
        ))

        if arm is not None:
            mod = ef.modifiers.get('EFF Armature') or ef.modifiers.new(
                'EFF Armature', 'ARMATURE'
            )
            mod.object = arm
        is_switch_member = use_efmi_switches and ef.name in switchable
        ef.hide_render = (
            False
            if is_switch_member
            else bool(ef.get('hidden_by_default_key_state', False))
        )
        try:
            ef.hide_set(False)
        except RuntimeError:
            pass
        bound.append(ef)
        bindings.append({
            'efmi_object': ef.name,
            'component': cid,
            'target_token': token,
            'official_object': off.name,
            'target_path': str(ef.data.get('eiem_target_path', '')),
            'target_asset': str(ef.data.get('eiem_target_asset', '')),
            'vertices': len(ef.data.vertices),
            'triangles': (
                len(ef.data.loop_triangles)
                if ef.data.loop_triangles
                else len(ef.data.polygons)
            ),
            'vertex_groups': len(ef.vertex_groups),
            'hidden_by_default': ef.hide_render,
            'material_slot': material_slot,
            'materials': [
                s.material.name if s.material else None
                for s in ef.material_slots
            ],
        })

    def _box_conditions(box: Box) -> dict[str, Any]:
        return {
            var: (vals[0] if len(vals) == 1 else list(vals))
            for var, vals in box.items()
        }

    def color_cell_overrides(
        kind_map: Mapping[str, str], material: Any
    ) -> tuple[dict[str, str], list[str]]:
        """Resolve one colour cell ``{texture kind: resource}`` onto ``material``.

        An empty resource maps the kind's slot to an explicit reset.
        """
        overrides: dict[str, str] = {}
        warnings: list[str] = []
        for kind, res_name in kind_map.items():
            raw_path, missing = (
                efmi_resource_raw_path(res_name)
                if res_name
                else (Path('__reset__.dds'), '')
            )
            if raw_path is None:
                warnings.append(f'colour texture resource {res_name}: {missing}')
                continue
            prop, warn = resolve_material_slot_for_kind(kind, material, raw_path)
            if warn:
                warnings.append(warn)
            if prop is None:
                continue
            if not res_name:
                overrides[prop] = ''
                continue
            if prop in _EMISSIVE_PROPS:
                is_hash_dump = 't=' in raw_path.name.lower()
                orig_em = str(
                    material.get('eiem_float._UseEmission', '0')
                ).strip()
                if (
                    is_hash_dump
                    and orig_em in ('0', '0.0', 'false', '')
                    and not emissive_texture_is_nonblack(raw_path)
                ):
                    continue
            overrides[prop] = prepare_material_texture(
                raw_path, 'GlowMap' if res_name in glow.resources else kind, prop, out, warnings, texture_inputs,
            )
        return overrides, warnings

    def efmi_resource_raw_path(resource_name: str) -> tuple[Path | None, str]:
        """Return ``(file, '')``, or ``(None, why it has none)``."""
        info = efmi_resources.get(resource_name)
        if info is None:
            for k, v in efmi_resources.items():
                if str(k).casefold() == resource_name.casefold():
                    info = v
                    break
        if not isinstance(info, dict):
            return None, 'no [Resource] section defines it'
        rel = str(
            info.get('normalized_filename') or info.get('filename') or ''
        )
        if not rel:
            return None, 'its [Resource] section has no filename'
        path = (mod_root / rel).resolve()
        if not path.is_file():
            return None, f'file not found: {path}'
        return path, ''

    # The first colour cell reuses the source object. Track that cell too,
    # and match subsequent copies by lineage, never by truncated mesh names.
    resource_paths: dict[str, str] = {}

    def branch_path(resource: str) -> str | None:
        if not resource:
            return None  # Explicit reset, never a missing file.
        if resource not in resource_paths:
            path, _ = efmi_resource_raw_path(resource)
            resource_paths[resource] = str(path) if path else ''
        return resource_paths[resource]

    def colour_cells(obj: Any, arms: list[tuple[str, dict[str, str]]]) -> list[tuple[Box, dict[str, str]]]:
        partition = _refine_state_partition(
            [_assignment_to_box(switchable.get(obj.name))], arms,
            switch_domains, efmi_defaults, dynamic_variables, toggle_aliases,
            persist_variables, float_switch_domains, time_variables,
        )
        return _reset_uncovered_color_cells(
            [(box, kinds) for boxes, kinds in partition for box in boxes], arms, efmi_defaults,
        )

    def record_requirements(
        obj: Any, arms: list[tuple[str, dict[str, str]]], cells: list[tuple[Box, dict[str, str]]],
    ) -> None:
        for kind, resource in branch_handoffs.get(obj.name, {}).items():
            selectors = [condition for condition, bindings in arms if kind in bindings]
            if not selectors:
                # A static handoff must survive every unrelated material split.
                expected[obj.name][kind] = [(_assignment_to_box(switchable.get(obj.name)), branch_path(resource))]
            elif cells and selectors_known(selectors, obj.get('efmi_conditions', ''), switch_domains):
                expected[obj.name][kind] = [
                    (box, branch_path(kinds.get(kind, resource))) for box, kinds in cells
                ]

    official_vertex_cache.clear()
    if not use_efmi_color_switches and branch_handoffs:
        for obj in bound:
            if obj.name in branch_handoffs:
                arms = _normalize_color_binding_arms(json_prop(obj, 'efmi_color_bindings_json', None))
                record_requirements(obj, arms, [])

    colour_variant_reports: list[dict[str, Any]] = []
    if use_efmi_color_switches:
        additions = []
        for obj in list(bound):
            joint_variants = json_prop(
                obj, 'efmi_baked_diffuse_variants_json', []
            )
            arms = _normalize_color_binding_arms(json_prop(obj, 'efmi_color_bindings_json', None))
            arms = _prune_redundant_color_complements(arms, switch_domains)
            flat_cells = colour_cells(obj, arms) if arms else []
            record_requirements(obj, arms, flat_cells)
            check_diffuse = 'Diffuse' in branch_handoffs.get(obj.name, {})
            if joint_variants:
                if (
                    len(joint_variants) == 1
                    and isinstance(joint_variants[0], dict)
                    and not joint_variants[0].get('conditions')
                ):
                    continue
                cid = int(obj['efmi_component'])
                slot = material_slot_for_object(obj, components[cid])
                original = obj.data.materials[slot]
                if original is None:
                    raise ValueError(
                        f'{obj.name}: missing source material for baked '
                        f'diffuse variants'
                    )
                prepared = []
                for variant in joint_variants:
                    conditions = variant['conditions']
                    texture = Path(variant['texture'])
                    if not conditions or not texture.is_file():
                        raise ValueError(
                            f'{obj.name}: incomplete baked diffuse variant '
                            f'{variant}'
                        )
                    prepared.append((conditions, str(texture.resolve())))
                if obj.get('efmi_ttl_draw'):
                    # TTL capture draws need the coverage mask baked into EVERY
                    # colour variant, not just the base material — otherwise
                    # switching colour states silently falls back to opaque.
                    # Rows the exporter baked per opacity state already
                    # carry their state's alpha: a rebake at the default
                    # alpha would flatten every state to it.
                    textures = bake_ttl_colour_variants(
                        obj, [tex for _, tex in prepared], mod_root,
                        map_path.parent / 'ttl-textures',
                        stepped=ttl_variants_are_stepped(joint_variants),
                    )
                    prepared = [
                        (conds, tex) for (conds, _), tex in zip(prepared, textures)
                    ]
                if check_diffuse:
                    for variant, (_, texture) in zip(joint_variants, prepared):
                        if variant.get('base_input'):
                            texture_inputs[texture] = str(Path(variant['base_input']).resolve())
                # A stepped opacity bake already owns _BaseMap. It does not
                # implement a simultaneous normal, light or glow switch.
                companion_arms = [
                    (condition, {kind: res for kind, res in kinds.items() if kind != 'Diffuse'})
                    for condition, kinds in arms if kinds.keys() - {'Diffuse'}
                ]
                companion_cells = []
                slot_warnings = []
                if companion_arms:
                    cells = flat_cells if companion_arms == arms else colour_cells(obj, companion_arms)
                    for box, kinds in cells:
                        overrides, warnings = color_cell_overrides(kinds, original)
                        slot_warnings.extend(warnings)
                        companion_cells.append((box, overrides))
                if slot_warnings:
                    material_reports.append({'object': obj.name, 'warnings': slot_warnings})
                joint_cells = _joint_texture_cells(prepared, companion_cells)
                for index, (conditions, texture, overrides) in enumerate(joint_cells):
                    target = obj
                    if index:
                        target = obj.copy()
                        target.data = obj.data.copy()
                        target.name = diffuse_variant_name(obj.name, index)
                        derived_copies.append({
                            'kind': 'diffuse', 'source': obj.name, 'index': index,
                            'object': target.name,
                        })
                        link_col = (
                            obj.users_collection[0]
                            if obj.users_collection
                            else bpy.context.scene.collection
                        )
                        link_col.objects.link(target)
                        if obj.name in switchable:
                            switchable[target.name] = switchable[obj.name]
                        additions.append(target)
                    clone = original.copy()
                    image = bpy.data.images.load(texture, check_existing=True)
                    image['eiem_section'] = addon.texture_section_base(
                        Path(texture)
                    )
                    image['eiem_linear'] = (
                        'false' if _dds_is_srgb(Path(texture)) else 'true'
                    )
                    clone['eiem_texture._BaseMap'] = texture
                    if overrides:
                        apply_overrides_to_material_clone(clone, overrides)
                    target.data.materials[slot] = clone
                    target['efmi_colour_conditions_json'] = json.dumps(
                        conditions, sort_keys=True
                    )
                    colour_variant_reports.append({
                        'object': target.name,
                        'source_object': obj.name,
                        'conditions': conditions,
                        'texture': texture,
                    })
                    source_binding = next(
                        row for row in bindings if row['efmi_object'] == obj.name
                    )
                    if index:
                        source_binding = dict(
                            source_binding, efmi_object=target.name
                        )
                        bindings.append(source_binding)
                    source_binding.update(
                        materials=[
                            s.material.name if s.material else None
                            for s in target.material_slots
                        ],
                        colour_variant={'conditions': conditions},
                    )
                continue

            if not arms:
                continue

            cid = int(obj['efmi_component'])
            entry = components[cid]
            material_slot = material_slot_for_object(obj, entry)
            base_variant_mat = (
                obj.data.materials[material_slot]
                if material_slot < len(obj.data.materials)
                else None
            )
            if base_variant_mat is None:
                continue
            if 'efmi_donor_snapshot_json' not in base_variant_mat:
                snapshot_material_donor_state(base_variant_mat)

            if not flat_cells:
                continue

            # Resolve `{kind: resource_name}` into `{eff_prop: final_path}` per cell.
            resolved_cells: list[tuple[Box, dict[str, str]]] = []
            cell_warnings: list[str] = []
            for box, kind_map in flat_cells:
                prop_overrides, warnings = color_cell_overrides(
                    kind_map, base_variant_mat
                )
                cell_warnings.extend(warnings)
                if obj.get('efmi_ttl_draw') and prop_overrides.get('_BaseMap'):
                    # TTL capture draws need the coverage mask baked into EVERY
                    # colour-variant diffuse, not just the base material —
                    # otherwise switching colour states falls back to opaque.
                    # Same rule as the baked-variant loop above: a diffuse
                    # the exporter already baked per opacity state keeps it.
                    cell_input = prop_overrides['_BaseMap']
                    prop_overrides['_BaseMap'] = bake_ttl_colour_variants(
                        obj, [prop_overrides['_BaseMap']], mod_root,
                        map_path.parent / 'ttl-textures',
                        stepped=ttl_variants_are_stepped(
                            json_prop(obj, 'efmi_baked_diffuse_variants_json', [])
                        ),
                    )[0]
                    if check_diffuse:
                        texture_inputs[prop_overrides['_BaseMap']] = cell_input
                resolved_cells.append((box, prop_overrides))

            if cell_warnings:
                material_reports.append(material_assignment(
                    obj, material_slot, base_variant_mat, component=cid, warnings=cell_warnings,
                ))

            # Coalesce resolved cells whose effective EFF slot overrides match
            # (e.g. when a missing resource fell back to the base material).
            eff_boxes: dict[tuple[tuple[str, str], ...], list[Box]] = {}
            eff_props: dict[tuple[tuple[str, str], ...], dict[str, str]] = {}
            for box, prop_overrides in resolved_cells:
                sig = tuple(sorted(prop_overrides.items()))
                if sig in eff_boxes:
                    eff_boxes[sig] = or_condition_boxes(
                        eff_boxes[sig], [box], switch_domains
                    )
                else:
                    eff_boxes[sig] = [dict(box)]
                    eff_props[sig] = dict(prop_overrides)

            final_cells: list[tuple[Box, dict[str, str]]] = [
                (box, eff_props[sig])
                for sig in eff_boxes
                for box in eff_boxes[sig]
            ]
            if len(final_cells) <= 1:
                if len(final_cells) == 1 and final_cells[0][1]:
                    clone = base_variant_mat.copy()
                    clone.name = (base_variant_mat.name + '_EFMI_VAR0')[:60]
                    apply_overrides_to_material_clone(clone, final_cells[0][1])
                    obj.data.materials[material_slot] = clone
                continue

            for c_idx, (box, prop_overrides) in enumerate(final_cells):
                target = obj
                if c_idx:
                    target = obj.copy()
                    target.data = obj.data.copy()
                    target.name = colour_cell_name(obj.name, c_idx)
                    derived_copies.append({
                        'kind': 'cvar', 'source': obj.name, 'index': c_idx,
                        'object': target.name,
                    })
                    link_col = (
                        obj.users_collection[0]
                        if obj.users_collection
                        else bpy.context.scene.collection
                    )
                    link_col.objects.link(target)
                    target.hide_render = False
                    try:
                        target.hide_set(False)
                    except RuntimeError:
                        pass
                    if obj.name in switchable:
                        switchable[target.name] = switchable[obj.name]
                    additions.append(target)

                for stale_key in ('efmi_colour_variable', 'efmi_colour_option'):
                    if stale_key in target:
                        del target[stale_key]
                cond_payload = {
                    var: (vals[0] if len(vals) == 1 else list(vals))
                    for var, vals in sorted(box.items())
                }
                target['efmi_colour_conditions_json'] = json.dumps(
                    cond_payload, sort_keys=True
                )

                if prop_overrides:
                    clone = base_variant_mat.copy()
                    clone.name = f'{base_variant_mat.name[:46]}_CV{c_idx}'
                    apply_overrides_to_material_clone(clone, prop_overrides)
                    target.data.materials[material_slot] = clone
                else:
                    target.data.materials[material_slot] = base_variant_mat

                colour_variant_reports.append({
                    'object': target.name,
                    'source_object': obj.name,
                    'conditions': cond_payload,
                    'textures': dict(prop_overrides),
                })
                source_binding = next(
                    (
                        row
                        for row in bindings
                        if row['efmi_object'] == obj.name
                    ),
                    None,
                )
                if source_binding is not None:
                    if c_idx:
                        new_b = dict(source_binding, efmi_object=target.name)
                        bindings.append(new_b)
                        source_binding = new_b
                    source_binding.update(
                        materials=[
                            s.material.name if s.material else None
                            for s in target.material_slots
                        ],
                        colour_variant={'conditions': cond_payload},
                    )

        bound.extend(additions)
        unreachable = {
            obj.name
            for obj in bound
            if object_switch_membership(obj, switchable, True) is None
        }
        if unreachable:
            dead_objs = [obj for obj in bound if obj.name in unreachable]
            bound = [obj for obj in bound if obj.name not in unreachable]
            for dead_obj in dead_objs:
                switchable.pop(dead_obj.name, None)
                bpy.data.objects.remove(dead_obj, do_unlink=True)
            bindings = [
                row for row in bindings if row['efmi_object'] not in unreachable
            ]
            colour_variant_reports = [
                row
                for row in colour_variant_reports
                if row['object'] not in unreachable
            ]
            print('EFMI_UNREACHABLE_VARIANTS', sorted(unreachable))
        print(
            'EFMI_COLOUR_VARIANTS',
            len(additions),
            sorted({
                var
                for row in colour_variant_reports
                for var in (
                    row['conditions']
                    if 'conditions' in row
                    else [row.get('variable', '')]
                )
                if var
            }),
        )

    clear_ttl_decode_cache()
    highlight_report = None
    if use_efmi_materials and bound:
        if highlight_policy == 'auto':
            # Use the same Pillow BC decoder shipped with the official author tools.
            from EFF_Blender import eiem_shared_resources
            eiem_shared_resources.add_vendor_path(eiem_shared_resources.find_native_tools())
        highlight_report = resolve_clothing_highlights(
            bound, bindings, matched_uvs, derived_copies, highlight_policy, addon.material_editor.features,
        )
        print('MATERIAL_HIGHLIGHTS', highlight_policy, highlight_report['changed'])

    # Dynamic UV Cutout Mask Stage (runs AFTER color variants so every object
    # has its final `_BaseMap` and donor material):
    # - Uses native Unity/D3D11 UV0 (matching EFFMESH & RabbitFX HLSL).
    # - Prefers native GPU pixel-level alpha-test (`_EnableAlphaTest=1` +
    #   `_ALPHATEST_ON=1` + baked `_BaseMap.a`) on compatible CharacterNPR
    #   cloth/hair materials, preserving intact mesh geometry and 4K/8K edges.
    # - Falls back to geometry-level triangle culling on skin/face/stocking or
    #   non-alpha-test shaders where `_BaseMap.a` carries shading data.
    # - Skips meshes whose UVs never overlap any masked pixel (zero-overhead
    #   no-op) and drops 100%-masked switch states completely.
    cutout_plane_cache: dict[str, np.ndarray | None] = {}
    cutout_sat_cache: dict[tuple[int, int], np.ndarray] = {}
    cutout_mat_cache: dict[tuple[str, str], Any] = {}
    cutout_reports: list[dict[str, Any]] = []
    cutout_cache_dir = (out.parent / '.eff_cutout_cache').resolve()
    official_eff_root = (
        Path(str(slot_map['source_package'])).resolve()
        if slot_map.get('source_package')
        else None
    )
    if bound:
        cutout_domains = switch_domains if use_efmi_switches else {}
        cutout_float_domains = float_switch_domains if use_efmi_switches else {}
        # Pre-count how many distinct cutout resources reference each base
        # texture across bound objects so auto multi-variant capping triggers
        # consistently across components sharing the same base diffuse.
        cutout_fanout_by_base: dict[Path, set[str]] = {}
        if cutout_mode != 'geometry' and cutout_max_dim == 0:
            for probe_obj in bound:
                probe_refs = parse_object_cutout_refs(probe_obj)
                if not probe_refs:
                    continue
                probe_cid = int(probe_obj['efmi_component'])
                probe_slot = material_slot_for_object(probe_obj, components[probe_cid])
                probe_mat = (
                    probe_obj.data.materials[probe_slot]
                    if probe_slot < len(probe_obj.data.materials)
                    else None
                )
                probe_base = (
                    resolve_material_base_texture_path(probe_mat, official_eff_root)
                    if material_supports_pixel_cutout(probe_mat)
                    else None
                )
                if probe_base is None:
                    continue
                bucket = cutout_fanout_by_base.setdefault(probe_base.resolve(), set())
                for _rc, rn in probe_refs:
                    clean_rn = str(rn or '').strip()
                    if clean_rn and clean_rn.lower() != 'null':
                        bucket.add(clean_rn.casefold())
        next_bound: list[Any] = []
        for obj in list(bound):
            cutout_refs = parse_object_cutout_refs(obj)
            if not cutout_refs:
                next_bound.append(obj)
                continue
            tri_uv = extract_object_triangle_uvs(obj)
            if tri_uv is None:
                next_bound.append(obj)
                continue

            draw_boxes = (
                [_assignment_to_box(switchable.get(obj.name))]
                if use_efmi_switches and obj.name in switchable
                else [{}]
            )
            colour_conds = json_prop(obj, 'efmi_colour_conditions_json', {})
            has_colour_conds = isinstance(colour_conds, dict) and bool(
                colour_conds
            )
            if use_efmi_switches and has_colour_conds:
                colour_box: Box = {}
                for c_var, c_vals in colour_conds.items():
                    vals = (
                        tuple(int(v) for v in c_vals)
                        if isinstance(c_vals, (list, tuple))
                        else (int(c_vals),)
                    )
                    colour_box[str(c_var)] = vals
                draw_boxes = and_condition_boxes(
                    draw_boxes, [colour_box], cutout_domains
                )
                if not draw_boxes:
                    next_bound.append(obj)
                    continue

            obj_decision = decode_material_decision(
                obj.get('efmi_material_decision_json')
            )
            obj_transparency = (
                obj_decision.transparency if obj_decision is not None else None
            )
            if (
                obj_transparency is not None
                and obj_transparency.mode
                in ('alpha_blend', 'layered_blend', 'unsupported')
            ):
                cutout_reports.append({
                    'source_object': obj.name,
                    'mode': 'skipped_by_decision',
                    'transparency_mode': obj_transparency.mode,
                    'all_culled': False,
                    'variants': [],
                })
                next_bound.append(obj)
                continue

            cid = int(obj['efmi_component'])
            material_slot = material_slot_for_object(obj, components[cid])
            active_mat = (
                obj.data.materials[material_slot]
                if material_slot < len(obj.data.materials)
                else None
            )
            base_tex_path = (
                resolve_material_base_texture_path(
                    active_mat, official_eff_root
                )
                if material_supports_pixel_cutout(active_mat)
                else None
            )
            use_pixel_cutout = (
                cutout_mode != 'geometry'
                and active_mat is not None
                and base_tex_path is not None
            )
            auto_triangle_clean = False
            pixel_cutoff = (
                threshold_to_uint8_cutoff(obj_transparency.threshold)
                if obj_transparency is not None
                and obj_transparency.mode == 'alpha_test'
                and obj_transparency.threshold is not None
                else 128
            )
            gradient_blocked = False
            if use_pixel_cutout and obj_transparency is None:
                for _raw_cond, rname in cutout_refs:
                    res_clean = str(rname or '').strip()
                    if not res_clean or res_clean.lower() == 'null':
                        continue
                    plane = load_cutout_plane_from_resource(
                        res_clean, efmi_resources, mod_root, cutout_plane_cache
                    )
                    if plane is None:
                        continue
                    blocked, inter_ratio = should_block_cutout_for_gradient(plane, tri_uv)
                    if blocked:
                        diagnostic = gradient_cutout_diagnostic(obj.name, res_clean, inter_ratio)
                        effect_diagnostics.append(diagnostic)
                        cutout_reports.append({
                            'source_object': obj.name,
                            'mode': 'blocked_gradient_cutout',
                            'resource': res_clean,
                            'intermediate_ratio': inter_ratio,
                            'what_is_lost': diagnostic['what_is_lost'],
                            'applied_fallback': diagnostic['applied_fallback'],
                            'all_culled': False,
                            'variants': [],
                        })
                        gradient_blocked = True
                        break
            if gradient_blocked:
                next_bound.append(obj)
                continue

            preserve_alpha = (
                active_mat is not None
                and (
                    str(
                        active_mat.get('eiem_float._EnableAlphaTest', '0')
                    ).strip()
                    not in ('', '0', '0.0', 'false', 'False')
                    or str(
                        active_mat.get('eiem_float._SurfaceType', '0')
                    ).strip()
                    not in ('', '0', '0.0', 'false', 'False')
                )
            )
            if use_pixel_cutout:
                assert active_mat is not None and base_tex_path is not None
                pixel_groups = partition_pixel_cutout_states(
                    draw_boxes,
                    cutout_refs,
                    tri_uv,
                    lambda rname: load_cutout_plane_from_resource(
                        rname, efmi_resources, mod_root, cutout_plane_cache
                    ),
                    cutout_domains,
                    defaults=efmi_defaults,
                    dynamic=dynamic_variables,
                    toggle_aliases=toggle_aliases,
                    persist_variables=persist_variables,
                    time_variables=time_variables,
                    float_switch_domains=cutout_float_domains,
                    cutoff=pixel_cutoff,
                    sat_cache=cutout_sat_cache,
                    exact_alpha=preserve_alpha,
                )
                if not pixel_groups:
                    switchable.pop(obj.name, None)
                    bindings = [
                        row for row in bindings if row['efmi_object'] != obj.name
                    ]
                    cutout_reports.append({
                        'source_object': obj.name,
                        'mode': 'pixel_alpha_test',
                        'all_culled': True,
                        'variants': [],
                    })
                    for col in list(obj.users_collection):
                        col.objects.unlink(obj)
                    continue

                if (
                    len(pixel_groups) == 1
                    and pixel_groups[0][1] == ''
                    and pixel_groups[0][0] == draw_boxes
                ):
                    next_bound.append(obj)
                    continue

                # Zero-loss auto promotion: when every active mask on this mesh
                # cleanly separates whole triangles (no straddling triangles),
                # geometry culling is pixel-identical and emits zero extra DDS.
                active_pixel_res = [r for _b, r in pixel_groups if r]
                if (
                    cutout_mode == 'auto'
                    and not preserve_alpha
                    and active_pixel_res
                ):
                    all_clean = True
                    for rname in active_pixel_res:
                        plane = load_cutout_plane_from_resource(
                            rname, efmi_resources, mod_root, cutout_plane_cache
                        )
                        if plane is None or not cutout_mask_is_triangle_clean(
                            tri_uv,
                            plane,
                            cutoff=pixel_cutoff,
                            sat_cache=cutout_sat_cache,
                        ):
                            all_clean = False
                            break
                    if all_clean:
                        use_pixel_cutout = False
                        auto_triangle_clean = True

            if use_pixel_cutout:
                assert active_mat is not None and base_tex_path is not None
                base_fanout = len(
                    cutout_fanout_by_base.get(base_tex_path.resolve(), ())
                )
                bake_max_dim = resolve_cutout_bake_max_dim(
                    cutout_max_dim,
                    max(base_fanout, len({r for _b, r in pixel_groups if r})),
                )
                src_binding = next(
                    (row for row in bindings if row['efmi_object'] == obj.name),
                    None,
                )
                bindings = [
                    row for row in bindings if row['efmi_object'] != obj.name
                ]
                old_obj_name = obj.name
                flat_pixel: list[tuple[Box, str]] = [
                    (box, res_name)
                    for boxes, res_name in pixel_groups
                    for box in boxes
                ]
                narrowed_domain = not (
                    len(flat_pixel) == 1 and flat_pixel[0][0] == draw_boxes
                )
                if narrowed_domain:
                    switchable.pop(old_obj_name, None)

                created_variants: list[dict[str, Any]] = []
                for v_idx, (box, res_name) in enumerate(flat_pixel):
                    if v_idx == 0:
                        variant_obj = obj
                    else:
                        variant_obj = obj.copy()
                        variant_obj.data = obj.data.copy()
                        variant_obj.name = cutout_variant_name(old_obj_name, v_idx)
                        derived_copies.append({
                            'kind': 'cut', 'source': old_obj_name, 'index': v_idx,
                            'object': variant_obj.name,
                        })
                        link_col = (
                            obj.users_collection[0]
                            if obj.users_collection
                            else bpy.context.scene.collection
                        )
                        link_col.objects.link(variant_obj)
                        variant_obj.hide_render = False
                        try:
                            variant_obj.hide_set(False)
                        except RuntimeError:
                            pass

                    baked_path_str = ''
                    cut_mat = None
                    if res_name:
                        plane = load_cutout_plane_from_resource(
                            res_name,
                            efmi_resources,
                            mod_root,
                            cutout_plane_cache,
                        )
                        if plane is not None:
                            baked_dds = bake_cutout_diffuse(
                                base_tex_path,
                                plane,
                                cutout_cache_dir,
                                preserve_base_alpha=preserve_alpha,
                                max_dim=bake_max_dim,
                            )
                            baked_path_str = str(baked_dds)
                            if branch_handoffs or endpoint_controls:
                                texture_inputs[baked_path_str] = str(base_tex_path)
                            mat_key = (
                                active_mat.name,
                                f'{baked_path_str}@{pixel_cutoff}',
                            )
                            cut_mat = cutout_mat_cache.get(mat_key)
                            if cut_mat is None:
                                cut_mat = active_mat.copy()
                                cut_mat.name = (
                                    active_mat.name[:48] + '_CUTOUT'
                                )[:60]
                                activate_material_alpha_cutout(
                                    cut_mat, baked_dds, addon=addon
                                )
                                if (
                                    obj_transparency is not None
                                    and obj_transparency.mode == 'alpha_test'
                                    and obj_transparency.threshold is not None
                                ):
                                    cut_mat['eiem_float._AlphaClipThreshold'] = (
                                        f'{obj_transparency.threshold:g}'
                                    )
                                cutout_mat_cache[mat_key] = cut_mat
                    assign_pixel_cutout_material(variant_obj, material_slot, active_mat, cut_mat)

                    if narrowed_domain and use_efmi_switches:
                        if 'efmi_colour_conditions_json' in variant_obj:
                            del variant_obj['efmi_colour_conditions_json']
                        if box:
                            switchable[variant_obj.name] = _box_to_assignment(
                                box
                            )
                    next_bound.append(variant_obj)
                    if src_binding is not None:
                        new_row = dict(src_binding)
                        new_row.update(
                            efmi_object=variant_obj.name,
                            vertices=len(variant_obj.data.vertices),
                            triangles=len(variant_obj.data.polygons),
                            cutout_mode='pixel_alpha_test',
                            cutout_resources=[res_name] if res_name else [],
                            materials=[
                                s.material.name if s.material else None
                                for s in variant_obj.material_slots
                            ],
                        )
                        bindings.append(new_row)
                    created_variants.append({
                        'object': variant_obj.name,
                        'mode': 'pixel_alpha_test',
                        'triangles': len(variant_obj.data.polygons),
                        'source_triangles': len(tri_uv),
                        'resources': [res_name] if res_name else [],
                        'baked_diffuse': baked_path_str,
                        'conditions': {
                            k: list(v) for k, v in sorted(box.items())
                        },
                    })
                cutout_reports.append({
                    'source_object': old_obj_name,
                    'mode': 'pixel_alpha_test',
                    'bake_max_dim': bake_max_dim,
                    'all_culled': False,
                    'variants': created_variants,
                })
                continue

            # Geometry-level fallback for skin/face/stocking or non-alpha-test
            # materials whose `_BaseMap.a` cannot be repurposed for clipping.
            groups = partition_cutout_states(
                draw_boxes,
                cutout_refs,
                tri_uv,
                lambda rname: load_cutout_plane_from_resource(
                    rname, efmi_resources, mod_root, cutout_plane_cache
                ),
                cutout_domains,
                defaults=efmi_defaults,
                dynamic=dynamic_variables,
                toggle_aliases=toggle_aliases,
                persist_variables=persist_variables,
                time_variables=time_variables,
                float_switch_domains=cutout_float_domains,
            )
            if not groups:
                switchable.pop(obj.name, None)
                bindings = [
                    row for row in bindings if row['efmi_object'] != obj.name
                ]
                cutout_reports.append({
                    'source_object': obj.name,
                    'mode': 'geometry_cull',
                    'all_culled': True,
                    'variants': [],
                })
                for col in list(obj.users_collection):
                    col.objects.unlink(obj)
                continue

            if (
                len(groups) == 1
                and groups[0][1] is None
                and groups[0][0] == draw_boxes
            ):
                next_bound.append(obj)
                continue

            src_binding = next(
                (row for row in bindings if row['efmi_object'] == obj.name),
                None,
            )
            bindings = [
                row for row in bindings if row['efmi_object'] != obj.name
            ]
            old_obj_name = obj.name
            switchable.pop(old_obj_name, None)

            flat_variants: list[tuple[Box, np.ndarray | None, list[str]]] = [
                (box, keep_mask, res_names)
                for boxes, keep_mask, res_names in groups
                for box in boxes
            ]
            created_variants = []
            reused_source = False
            for v_idx, (box, keep_mask, res_names) in enumerate(flat_variants):
                v_name = (
                    old_obj_name
                    if v_idx == 0
                    else cutout_variant_name(old_obj_name, v_idx)
                )
                if keep_mask is not None:
                    if v_idx == 0:
                        obj.name = unculled_source_name(old_obj_name)
                    variant_obj = build_culled_blender_object(
                        bpy, obj, keep_mask, v_name
                    )
                    if v_idx:
                        derived_copies.append({
                            'kind': 'cut', 'source': old_obj_name, 'index': v_idx,
                            'object': variant_obj.name,
                        })
                elif v_idx == 0:
                    variant_obj = obj
                    reused_source = True
                else:
                    variant_obj = obj.copy()
                    variant_obj.data = obj.data.copy()
                    variant_obj.name = v_name
                    derived_copies.append({
                        'kind': 'cut', 'source': old_obj_name, 'index': v_idx,
                        'object': variant_obj.name,
                    })
                    link_col = (
                        obj.users_collection[0]
                        if obj.users_collection
                        else bpy.context.scene.collection
                    )
                    link_col.objects.link(variant_obj)
                    variant_obj.hide_render = False
                    try:
                        variant_obj.hide_set(False)
                    except RuntimeError:
                        pass

                if use_efmi_switches:
                    if 'efmi_colour_conditions_json' in variant_obj:
                        del variant_obj['efmi_colour_conditions_json']
                    if box:
                        switchable[variant_obj.name] = _box_to_assignment(box)
                next_bound.append(variant_obj)
                if src_binding is not None:
                    new_row = dict(src_binding)
                    new_row.update(
                        efmi_object=variant_obj.name,
                        vertices=len(variant_obj.data.vertices),
                        triangles=len(variant_obj.data.polygons),
                        cutout_mode='geometry_cull',
                        cutout_resources=list(res_names),
                    )
                    bindings.append(new_row)
                created_variants.append({
                    'object': variant_obj.name,
                    'mode': 'geometry_cull',
                    'triangles': len(variant_obj.data.polygons),
                    'source_triangles': len(tri_uv),
                    'resources': list(res_names),
                    'conditions': {k: list(v) for k, v in sorted(box.items())},
                })
            if not reused_source:
                for col in list(obj.users_collection):
                    col.objects.unlink(obj)
                for key in list(obj.keys()):
                    if key.startswith(('eiem_', 'efmi_')):
                        del obj[key]
            cutout_reports.append({
                'source_object': old_obj_name,
                'mode': 'geometry_cull',
                'all_culled': False,
                'variants': created_variants,
            })
        bound = next_bound
        if cutout_reports:
            print(
                'EFMI_CUTOUT_VARIANTS',
                len(cutout_reports),
                sum(len(r['variants']) for r in cutout_reports),
            )

    # Remove malformed metadata from any unbound EFMI leftovers attached to rig.
    bound_set = set(bound)
    for obj in bpy.data.objects:
        if obj.type != 'MESH' or obj in bound_set:
            continue
        if arm is not None and obj.find_armature() != arm:
            continue
        if 'efmi_component' in obj:
            for key in list(obj.keys()):
                if key.startswith('eiem_'):
                    del obj[key]

    # Skip exporting completely unmodified pass-through official targets.
    coverage_by_obj = {
        r['object']: float(r.get('coverage', 0.0))
        for r in channel_transfer_reports
        if isinstance(r, dict) and 'object' in r
    }
    transfer_matches_by_obj = {
        r['object']: dict(r['matches'])
        for r in channel_transfer_reports
        if isinstance(r, dict) and 'object' in r and isinstance(r.get('matches'), dict)
    }
    overrides_by_obj = {
        r['object']: bool(r.get('texture_overrides'))
        for r in material_reports
        if isinstance(r, dict) and 'object' in r
    }
    bound, skipped_unmodified_targets = filter_unmodified_targets(
        bound,
        target_token,
        find_official,
        switchable,
        coverage_by_obj,
        overrides_by_obj,
        keep_targets=export_policies.get('keep_unmodified_targets'),
        transfer_matches_by_obj=transfer_matches_by_obj,
    )

    # Emit cloned official meshes for complement switch states when a raw
    # TextureOverride guards `handling = skip` inside a switch branch.
    if use_efmi_switches:
        for cid, comp_entry in sorted(components.items()):
            fallback_conds = comp_entry.get('vanilla_fallback_conditions') or []
            if not fallback_conds:
                continue
            off = official_by_component.get(cid)
            if off is None:
                continue
            fb_expr = expand_condition(
                combine_conditions(fallback_conds), alias_sources
            )
            fb_alts = switch_condition_alternatives(
                {'efmi_conditions': fb_expr},
                toggle_aliases,
                switch_domains,
                efmi_defaults,
                dynamic_variables,
                compact_boxes=True,
                persist_variables=persist_variables,
                time_variables=time_variables,
                float_switch_domains=float_switch_domains,
            )
            if not fb_alts:
                fb_legacy = draw_switch_conditions(
                    {'efmi_conditions': fb_expr}, toggle_aliases, key_swaps
                )
                fb_alts = [fb_legacy] if fb_legacy else []
            for fb_idx, cond in enumerate(fb_alts):
                if not cond:
                    continue
                dup = off.copy()
                dup.data = off.data.copy()
                dup.name = vanilla_fallback_name(cid, fb_idx, off.name)
                derived_copies.append({
                    'kind': 'vanilla_fallback', 'source': off.name, 'index': fb_idx,
                    'component': cid, 'object': dup.name,
                })
                link_col = (
                    off.users_collection[0]
                    if off.users_collection
                    else bpy.context.scene.collection
                )
                link_col.objects.link(dup)
                dup['efmi_component'] = cid
                dup['efmi_conditions'] = fb_expr
                if (
                    cid not in recon_cids
                    and use_efmi_materials
                    and comp_entry.get('textures')
                ):
                    slot_idx = int(comp_entry.get('material_slot', 0))
                    if (
                        slot_idx < len(dup.data.materials)
                        and dup.data.materials[slot_idx] is not None
                    ):
                        src_m = dup.data.materials[slot_idx]
                        mat_spec, mat_warn = material_texture_overrides(
                            comp_entry, src_m, mod_root, out
                        )
                        if mat_spec:
                            clone_m = src_m.copy()
                            clone_m.name = (
                                src_m.name + '_EFMI_C' + str(cid)
                            )[:60]
                            apply_overrides_to_material_clone(clone_m, mat_spec)
                            dup.data.materials[slot_idx] = clone_m
                            material_reports.append(material_assignment(
                                dup, slot_idx, src_m, component=cid, texture_overrides=mat_spec,
                                ttl_transparent=False, warnings=mat_warn,
                            ))
                dup.hide_render = False
                try:
                    dup.hide_set(False)
                except RuntimeError:
                    pass
                switchable[dup.name] = cond
                bound.append(dup)
                print(
                    'VANILLA_FALLBACK_ADDED',
                    dup.name,
                    f'cid={cid}',
                    f'cond={cond}',
                )

    failed_cids = {
        int(x)
        for x in json_prop(scene, 'efmi_failed_components_json', [])
        if isinstance(x, (int, float))
    }
    failed_cids.update(
        int(x)
        for x in json_prop(scene, 'efmi_native_passthrough_components_json', [])
        if isinstance(x, (int, float))
    )
    hidden_targets = collect_hidden_targets(
        mapped_cids, recon_cids, components, failed_cids, find_official
    )
    occupied: set[Any] = set()
    for obj in bound:
        if 'efmi_component' not in obj:
            continue
        try:
            occupied.add(official_for_object(obj))
        except RuntimeError:
            cid_o = int(obj['efmi_component'])
            if cid_o in official_by_component:
                occupied.add(official_by_component[cid_o])
    occupied.update(hidden_targets)
    # Auto-hide any split-mesh companion official targets whose component was
    # reconstructed so vanilla geometry never overlaps the merged component.
    for cid_m, comp_entry in sorted(components.items()):
        if cid_m not in recon_cids:
            continue
        for comp_mesh_tok in comp_entry.get('split_companion_meshes') or ():
            try:
                comp_off = find_official(str(comp_mesh_tok))
            except RuntimeError:
                comp_off = None
            if comp_off is None or comp_off in occupied:
                continue
            comp_off.hide_render = True
            hidden_targets.append(comp_off)
            occupied.add(comp_off)
            print('SPLIT_COMPANION_HIDDEN_TARGET', cid_m, comp_mesh_tok, '->', comp_off.name)
    # Apply explicit hide_official_targets policy (e.g. secondary split official
    # meshes whose geometry is already covered by a merged component).
    for hide_tok in export_policies.get('hide_official_targets') or ():
        try:
            extra_obj = find_official(str(hide_tok))
        except Exception:
            extra_obj = None
        if extra_obj is None or extra_obj in occupied:
            continue
        extra_obj.hide_render = True
        hidden_targets.append(extra_obj)
        occupied.add(extra_obj)
        print('POLICY_HIDDEN_OFFICIAL_TARGET', hide_tok, '->', extra_obj.name)

    # Switch-conditioned global texture hash overrides (`#13` `$bem_hair`,
    # `$bem_iris`) on untouched official LOD0 meshes.
    cond_passthrough_objects: list[Any] = []
    if use_efmi_materials and use_efmi_switches and cond_tex_sections:
        cond_by_section: dict[str, list[dict[str, Any]]] = {}
        for item in cond_tex_sections:
            sec_name = str(item.get('section') or '').strip()
            if sec_name:
                cond_by_section.setdefault(sec_name, []).append(item)

        for obj in sorted(bpy.context.scene.objects, key=lambda item: item.name):
            if obj.type != 'MESH' or obj in occupied or 'efmi_component' in obj:
                continue
            if not re.search(
                r'_lod0(?:_|$)', str(obj.data.get('eiem_asset', '')), re.I
            ):
                continue

            base_slot_overrides: dict[tuple[int, str], str] = {}
            slot_arms: list[tuple[str, dict[tuple[int, str], str]]] = []
            ctex_warnings: list[str] = []
            matched_conditional = False

            for s_idx, src_mat in enumerate(
                tuple(slot.material for slot in obj.material_slots)
            ):
                if src_mat is None:
                    continue
                base_ov: dict[str, str] = {}
                apply_section_textures(src_mat, base_ov, ctex_warnings)
                for prop, p_val in base_ov.items():
                    base_slot_overrides[(s_idx, prop)] = p_val

                for key, sec_name in json_prop(
                    src_mat, 'eiem_texture_sections_json', {}
                ).items():
                    if not key.startswith('texture.') or sec_name not in cond_by_section:
                        continue
                    prop = key.removeprefix('texture.')
                    for item in cond_by_section[sec_name]:
                        tex_p = (mod_root / str(item['path'])).resolve()
                        if not tex_p.is_file():
                            ctex_warnings.append(
                                f'{sec_name}: missing conditional texture {tex_p}'
                            )
                            continue
                        final_p, note = ensure_eff_supported_texture(
                            tex_p, prop, out
                        )
                        if note:
                            ctex_warnings.append(note)
                        cond_expr = combine_conditions(
                            item.get('conditions') or ()
                        )
                        slot_arms.append((cond_expr, {(s_idx, prop): final_p}))
                        matched_conditional = True

            if not matched_conditional:
                continue

            all_arms: list[tuple[str, dict[tuple[int, str], str]]] = []
            if base_slot_overrides:
                all_arms.append(('', base_slot_overrides))
            all_arms.extend(slot_arms)

            partition = _refine_state_partition(
                [{}],
                all_arms,
                switch_domains,
                efmi_defaults,
                dynamic_variables,
                toggle_aliases,
                persist_variables,
                float_switch_domains,
                time_variables,
            )
            flat_ctex = [
                (box, cell_map)
                for p_boxes, cell_map in partition
                for box in p_boxes
            ]
            if len(flat_ctex) <= 1 and (not flat_ctex or not flat_ctex[0][0]):
                continue

            occupied.add(obj)
            for v_idx, (box, cell_map) in enumerate(flat_ctex):
                dup = obj.copy()
                dup.data = obj.data.copy()
                dup.name = conditional_texture_name(obj.name, v_idx)
                derived_copies.append(
                    {'kind': 'ctex', 'source': obj.name, 'index': v_idx, 'object': dup.name}
                )
                dup['efmi_conditional_passthrough'] = True
                link_col = (
                    obj.users_collection[0]
                    if obj.users_collection
                    else bpy.context.scene.collection
                )
                link_col.objects.link(dup)
                dup.hide_render = False
                try:
                    dup.hide_set(False)
                except RuntimeError:
                    pass

                by_slot: dict[int, dict[str, str]] = {}
                for (s_idx, prop), p_val in cell_map.items():
                    by_slot.setdefault(s_idx, {})[prop] = p_val

                expand_conditional_passthrough_passes(
                    dup,
                    box,
                    by_slot,
                    ctex_warnings,
                    link_col,
                    derived_copies,
                    switchable,
                    material_reports,
                    cond_passthrough_objects,
                    v_idx,
                    apply_overrides_fn=apply_overrides_to_material_clone,
                    material_assignment_fn=material_assignment,
                    box_to_assignment_fn=_box_to_assignment,
                )

    # Conditional native IB subset overrides (e.g. Tail_Toggle.ini ``this = KeepNativeParts.buf``):
    # clone the official LOD0 mesh into a degenerate-culled subset copy for the
    # override condition and an unmodified copy for its complement, expanding
    # any extra renderer material passes (such as hair_01 + hairt_01).
    native_ib_override_reports: list[dict[str, Any]] = []
    for nib_item in (slot_map.get('native_ib_overrides') or ()):
        off_name = str(nib_item.get('official_name') or '').strip()
        if not off_name:
            continue
        try:
            obj = find_official(off_name)
        except RuntimeError:
            continue
        if obj in occupied:
            continue
        ib_rel = str(nib_item.get('ib_path') or '').replace('\\', '/').strip()
        ib_file = (mod_root / ib_rel) if ib_rel else None
        if ib_file is None or not ib_file.is_file():
            continue
        ib_fmt = str(nib_item.get('ib_format') or 'R32_UINT').upper()
        ib_dtype = np.uint16 if ib_fmt == 'R16_UINT' else np.uint32
        raw_indices = np.fromfile(str(ib_file), dtype=ib_dtype)
        tri_count = len(raw_indices) // 3
        if tri_count <= 0:
            continue
        tris = raw_indices[: tri_count * 3].reshape(-1, 3)
        nondeg = (tris[:, 0] != tris[:, 1]) & (tris[:, 1] != tris[:, 2]) & (tris[:, 0] != tris[:, 2])
        keep_tri_set = {
            tuple(sorted((int(a), int(b), int(c))))
            for a, b, c in tris[nondeg]
        }
        if not keep_tri_set:
            continue

        n_polys = len(obj.data.polygons)
        if n_polys <= 0:
            continue
        poly_verts = np.empty(n_polys * 3, dtype=np.int32)
        obj.data.polygons.foreach_get('vertices', poly_verts)
        poly_verts = poly_verts.reshape(n_polys, 3)
        keep_mask = np.fromiter(
            (
                tuple(sorted((int(a), int(b), int(c)))) in keep_tri_set
                for a, b, c in poly_verts
            ),
            dtype=bool,
            count=n_polys,
        )
        kept_polys = int(keep_mask.sum())
        if kept_polys <= 0 or kept_polys == n_polys:
            continue

        cond_expr = combine_conditions(nib_item.get('conditions') or ())
        if use_efmi_switches and cond_expr:
            subset_boxes = disjoint_condition_boxes(
                cond_expr,
                switch_domains,
                defaults=efmi_defaults,
                dynamic=dynamic_variables,
                toggle_aliases=toggle_aliases,
                persist_variables=persist_variables,
                float_switch_domains=float_switch_domains,
                time_variables=time_variables,
            )
            if subset_boxes is None:
                subset_boxes = [{}]
            full_boxes = subtract_condition_boxes([{}], subset_boxes, switch_domains)
        else:
            subset_boxes = [{}]
            full_boxes = []

        if not subset_boxes:
            continue

        from studio.pipeline.blender.export.materials import renderer_material_pass_slots

        submesh_count = len(nib_item.get('official_submeshes') or [])
        pass_slots = renderer_material_pass_slots(
            submesh_count, len(obj.material_slots), 0
        )

        def _append_with_passes(base_obj: Any, box: Box) -> list[str]:
            names: list[str] = []
            if box:
                switchable[base_obj.name] = _box_to_assignment(box)
            cond_passthrough_objects.append(base_obj)
            names.append(base_obj.name)
            for p_slot in pass_slots[1:]:
                if p_slot >= len(base_obj.data.materials) or base_obj.data.materials[p_slot] is None:
                    continue
                p_dup = base_obj.copy()
                p_dup.data = base_obj.data.copy()
                p_dup.name = material_pass_name(base_obj.name, p_slot)
                derived_copies.append(
                    {'kind': 'mpass', 'source': base_obj.name, 'index': p_slot, 'object': p_dup.name}
                )
                p_dup.data.polygons.foreach_set(
                    'material_index',
                    np.full(len(p_dup.data.polygons), p_slot, dtype=np.int32),
                )
                link_col = (
                    base_obj.users_collection[0]
                    if base_obj.users_collection
                    else bpy.context.scene.collection
                )
                link_col.objects.link(p_dup)
                p_dup.hide_render = False
                try:
                    p_dup.hide_set(False)
                except RuntimeError:
                    pass
                if box:
                    switchable[p_dup.name] = _box_to_assignment(box)
                cond_passthrough_objects.append(p_dup)
                names.append(p_dup.name)
            return names

        occupied.add(obj)
        created_objs: list[str] = []
        v_counter = 0
        for box in subset_boxes:
            sub_name = native_ib_variant_name(obj.name, v_counter)
            v_counter += 1
            sub_obj = build_culled_blender_object(bpy, obj, keep_mask, sub_name)
            derived_copies.append(
                {'kind': 'nib', 'source': obj.name, 'index': v_counter - 1, 'object': sub_obj.name}
            )
            sub_obj['efmi_conditional_passthrough'] = True
            created_objs.extend(_append_with_passes(sub_obj, box))
        for box in full_boxes:
            full_name = native_ib_variant_name(obj.name, v_counter)
            v_counter += 1
            full_obj = obj.copy()
            full_obj.data = obj.data.copy()
            full_obj.name = full_name
            derived_copies.append(
                {'kind': 'nib', 'source': obj.name, 'index': v_counter - 1, 'object': full_obj.name}
            )
            full_obj['efmi_conditional_passthrough'] = True
            link_col = (
                obj.users_collection[0]
                if obj.users_collection
                else bpy.context.scene.collection
            )
            link_col.objects.link(full_obj)
            full_obj.hide_render = False
            try:
                full_obj.hide_set(False)
            except RuntimeError:
                pass
            created_objs.extend(_append_with_passes(full_obj, box))
        native_ib_override_reports.append({
            'section': nib_item.get('section'),
            'official_name': off_name,
            'condition': cond_expr,
            'total_polys': n_polys,
            'kept_polys': kept_polys,
            'objects': created_objs,
        })
        print(
            'NATIVE_IB_OVERRIDE',
            off_name,
            f'kept={kept_polys}/{n_polys}',
            f'objects={len(created_objs)}',
            cond_expr,
        )

    # A saved profile can still use the pre-normalization spelling. A direct
    # setting always wins over one addressed through a unique alias.
    aliases = _parse_json_scene_prop(scene, 'efmi_switch_aliases_json', {})
    if isinstance(switch_overrides, dict) and aliases:
        explicit = {name.casefold() for name in switch_overrides}
        for name, settings in list(switch_overrides.items()):
            owner = aliases.get(name.casefold())
            if owner and owner.casefold() not in explicit:
                switch_overrides[owner] = settings

    switch_objects = bound + cond_passthrough_objects
    switch_info = (
        create_efmi_switch_collections(
            switch_objects,
            switchable,
            use_efmi_color_switches,
            key_swaps,
            efmi_defaults_int,
            switch_overrides,
            addon.validate_switch_key,
            mod_root.name,
        )
        if use_efmi_switches
        else []
    )

    switch_variables = {
        str(item.get('variable'))
        for item in switch_info
        if isinstance(item, dict)
    }
    used_switch_variables: set[str] = set()
    for component_entry in components.values():
        used_switch_variables.update(
            component_entry.get('switch_variables') or []
        )
    consumed_switch_vars: set[str] = set(endpoint_controls)
    meta_control_switches = slot_map.get('meta_control_switches') or {}
    if isinstance(meta_control_switches, dict):
        consumed_switch_vars.update(str(v) for v in meta_control_switches if v)
    for spec_key, spec_val in shape_specs.items():
        if isinstance(spec_key, str) and spec_key.startswith('$'):
            consumed_switch_vars.add(spec_key)
        if isinstance(spec_val, dict):
            driver_var = str(spec_val.get('driver_var') or '').strip()
            if driver_var:
                consumed_switch_vars.add(driver_var)
    switches_unmapped = collect_unmapped_switches(
        key_swaps,
        switch_variables,
        used_switch_variables,
        consumed_variables=consumed_switch_vars,
        use_efmi_switches=use_efmi_switches,
    )
    if switches_unmapped:
        print(
            'SWITCHES_UNMAPPED',
            switches_unmapped,
            '(components draw native geometry only, were filtered, or had unresolved toggle links)',
        )

    skin_sanitized_reports = sanitize_vertex_groups(bound, arm, official_by_component)
    degenerate_triangle_reports = repair_degenerate_triangles(bound)

    passthrough_objects: list[Any] = list(cond_passthrough_objects)
    if use_efmi_materials and (
        slot_map.get('texture_sections')
        or (not use_efmi_switches and cond_tex_sections)
    ):
        for obj in sorted(bpy.context.scene.objects, key=lambda item: item.name):
            if obj.type != 'MESH' or obj in occupied or 'efmi_component' in obj:
                continue
            if not re.search(
                r'_lod0(?:_|$)', str(obj.data.get('eiem_asset', '')), re.I
            ):
                continue
            modified = False
            for index, source in enumerate(
                tuple(slot.material for slot in obj.material_slots)
            ):
                if source is None:
                    continue
                overrides: dict[str, str] = {}
                warnings: list[str] = []
                apply_section_textures(source, overrides, warnings)
                if not overrides and not warnings:
                    continue
                if overrides:
                    clone = source.copy()
                    clone.name = source.name + '_EFMI'
                    apply_overrides_to_material_clone(clone, overrides)
                    if not modified and obj.data.users > 1:
                        obj.data = obj.data.copy()
                    obj.data.materials[index] = clone
                    modified = True
                material_reports.append(material_assignment(
                    obj, index, source, texture_overrides=overrides, warnings=warnings, passthrough=True,
                ))
            if modified:
                passthrough_objects.append(obj)

    if use_efmi_materials:
        passthrough_seen = set(passthrough_objects)
        # A component that keeps the official mesh (texture-only override or a
        # CPU-posed ``draw = from_caller``) carries its textures onto that mesh.
        for cid, comp_entry in sorted(components.items()):
            if (
                cid in recon_cids
                or not (
                    comp_entry.get('texture_only_passthrough')
                    or comp_entry.get('cpu_posed')
                )
                or not comp_entry.get('textures')
            ):
                continue
            obj = official_by_component.get(cid)
            if obj is None or obj in occupied or obj in passthrough_seen:
                continue
            slot_idx = int(comp_entry.get('material_slot', 0))
            if (
                slot_idx >= len(obj.material_slots)
                or obj.material_slots[slot_idx].material is None
            ):
                continue
            source = obj.material_slots[slot_idx].material
            overrides, warnings = material_texture_overrides(
                comp_entry, source, mod_root, out
            )
            if not overrides:
                continue
            clone = source.copy()
            clone.name = (source.name + '_EFMI_C' + str(cid))[:60]
            apply_overrides_to_material_clone(clone, overrides)
            if obj.data.users > 1:
                obj.data = obj.data.copy()
            obj.data.materials[slot_idx] = clone
            passthrough_objects.append(obj)
            passthrough_seen.add(obj)
            material_reports.append(material_assignment(
                obj, slot_idx, source, component=cid, texture_overrides=overrides,
                warnings=warnings, passthrough=True,
            ))

        # Switch-conditional textures of a component drawn on the official
        # mesh: one official-mesh copy per switch state, same partitioning and
        # slot resolution as the colour variants of reconstructed meshes.
        if use_efmi_switches:
            for cid, comp_entry in sorted(components.items()):
                arms = _prune_redundant_color_complements(
                    _normalize_color_binding_arms(comp_entry.get('color_bindings')),
                    switch_domains,
                )
                off = official_by_component.get(cid)
                if not arms or cid in recon_cids or off is None or off in occupied:
                    continue
                cells = _reset_uncovered_color_cells(
                    [
                        (box, cell)
                        for boxes, cell in _refine_state_partition(
                            [{}],
                            arms,
                            switch_domains,
                            efmi_defaults,
                            dynamic_variables,
                            toggle_aliases,
                            persist_variables,
                            float_switch_domains,
                            time_variables,
                        )
                        for box in boxes
                    ],
                    arms,
                    efmi_defaults,
                )
                slot_idx = int(comp_entry.get('material_slot', 0))
                source = (
                    off.data.materials[slot_idx]
                    if slot_idx < len(off.data.materials)
                    else None
                )
                if source is None or not cells or len(cells) == 1 and not cells[0][0]:
                    continue
                for index, (box, kind_map) in enumerate(cells):
                    target = off
                    if index:
                        target = off.copy()
                        target.data = off.data.copy()
                        target.name = colour_cell_name(off.name, index)
                        derived_copies.append({
                            'kind': 'cvar', 'source': off.name, 'index': index,
                            'object': target.name,
                        })
                        target['efmi_conditional_passthrough'] = True
                        link_col = (
                            off.users_collection[0]
                            if off.users_collection
                            else bpy.context.scene.collection
                        )
                        link_col.objects.link(target)
                    target['efmi_colour_conditions_json'] = json.dumps(
                        _box_conditions(box), sort_keys=True
                    )
                    if box:
                        switchable[target.name] = _box_to_assignment(box)
                    prop_overrides, cell_warnings = color_cell_overrides(
                        kind_map, source
                    )
                    if prop_overrides:
                        if target is off and off.data.users > 1:
                            off.data = off.data.copy()
                        clone = source.copy()
                        clone.name = f'{source.name[:46]}_CV{index}'
                        apply_overrides_to_material_clone(clone, prop_overrides)
                        target.data.materials[slot_idx] = clone
                    colour_variant_reports.append({
                        'object': target.name,
                        'source_object': off.name,
                        'conditions': _box_conditions(box),
                        'textures': dict(prop_overrides),
                        'warnings': cell_warnings,
                    })
                    if index:
                        passthrough_objects.append(target)

    export_objects = bound + hidden_targets + passthrough_objects
    if shape_probe and not bake_shapes:
        nudged_shape_objects = nudge_shape_meshes(bound + passthrough_objects)
        if nudged_shape_objects:
            print(
                f'SHAPE_PROBE objects={len(nudged_shape_objects)} '
                f'names={nudged_shape_objects[:5]}'
            )
    if bake_shapes:
        baked_shape_objects = bake_shape_defaults_into_geometry(
            bound + passthrough_objects,
            shape_specs,
            efmi_defaults,
            efmi_user_state,
        )
        if baked_shape_objects:
            print(
                f'SHAPE_BAKED objects={len(baked_shape_objects)} '
                f'names={baked_shape_objects[:5]}'
            )
    driven_shape_channels: dict[str, dict[str, Any]] = {}
    for obj in bound:
        if not obj.data.shape_keys:
            continue
        addon.sync_new_shape_controls(obj)
        key_blocks = obj.data.shape_keys.key_blocks
        # The addon excludes keys with native frame metadata from auto-discovery.
        # Single-frame authored normals/tangents still need the regular slider.
        for channel in json_prop(obj.data, 'eiem_blend_shapes_json', []):
            frames = channel.get('frames', [])
            if len(frames) != 1:
                continue
            key = frames[0]['key']
            if (frames[0].get('normal_attribute') or frames[0].get('tangent_attribute')) and (
                obj.get(f'efmi_shapekey_{key}_variable') and key in key_blocks
            ):
                addon.add_shape_control(obj, key)
        for control in obj.data.eiem_shape_controls:
            variable = obj.get('efmi_shapekey_' + control.shape + '_variable')
            short_var = (
                str(variable or '').strip().lstrip('$').rsplit('\\', 1)[-1]
            )
            spec = shape_specs.get(short_var) if short_var else None
            if (
                use_efmi_switches
                and isinstance(spec, dict)
                and spec.get('driver_var')
                and spec.get('driver_values')
            ):
                control.enabled = False
                key_blk = key_blocks.get(control.shape)
                ch_name = (
                    addon.shape_channel_name(obj, key_blk)
                    if key_blk is not None
                    else str(control.shape)
                )
                driven_shape_channels[ch_name] = spec
                continue

            if isinstance(spec, dict):
                min_v = spec.get('min_value')
                max_v = spec.get('max_value')
                if isinstance(min_v, (int, float)) and math.isfinite(float(min_v)):
                    control.minimum = float(min_v)
                if isinstance(max_v, (int, float)) and math.isfinite(float(max_v)):
                    control.maximum = max(
                        float(control.minimum) + 1e-4, float(max_v)
                    )

            if variable and re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', variable):
                control.variable = '$efmi_shape_' + variable.lower()
                control.label = variable
                raw_default = None
                if efmi_user_state and short_var:
                    folded = short_var.casefold()
                    for state_key, state_value in efmi_user_state.items():
                        if str(state_key).casefold() == folded:
                            raw_default = state_value
                            break
                if raw_default is None:
                    raw_default = (
                        spec.get('default_value') if isinstance(spec, dict) else None
                    )
                if raw_default is None:
                    cand = efmi_defaults.get('$' + variable)
                    if (
                        isinstance(cand, (int, float))
                        and math.isfinite(float(cand))
                        and abs(float(cand) - (-9999.0)) > 1e-3
                    ):
                        raw_default = float(cand)
                if raw_default is not None and math.isfinite(float(raw_default)):
                    control.default = max(
                        float(control.minimum),
                        min(float(control.maximum), float(raw_default)),
                    )
                    control.automatic = False
                elif isinstance(spec, dict):
                    control.default = max(
                        float(control.minimum),
                        min(float(control.maximum), float(control.default)),
                    )
                    control.automatic = False

            key_blk = key_blocks.get(control.shape)
            if key_blk is not None and not control.automatic:
                key_blk.slider_min = max(-10.0, float(control.minimum))
                key_blk.slider_max = min(10.0, float(control.maximum))
                key_blk.value = float(control.default)

    if not export_objects:
        raise RuntimeError(
            f'no exportable EFMI objects: every reconstructed component was '
            f'unmapped ({skipped_unmapped_components}), duplicate LOD ({filtered_lods}) or filtered as '
            f'unmodified ({[x["target_token"] for x in skipped_unmodified_targets]})'
        )
    print(
        f'EXPORT_START objects={len(export_objects)} '
        f'visible={sum(not o.hide_render for o in export_objects)} '
        f'hidden={sum(o.hide_render for o in export_objects)} '
        f'hidden_targets={len(hidden_targets)} lods={lod_levels}'
    )
    check_output_dir(
        out, out_mod_root, ROOT, force=force_out, installed_roots=installed_roots
    )
    if out.exists():
        from studio.core.fs_utils import safe_rmtree
        safe_rmtree(out)
    # Mark the emptied directory as an interrupted export until the export
    # manifest replaces this marker, so a rerun is allowed to replace it.
    try:
        write_export_partial(out)
    except OSError as exc:
        print(f'EXPORT_WARNING failed to write the partial export marker: {exc}')
    out.parent.mkdir(parents=True, exist_ok=True)

    current_source_object: Any = None
    original_shared_candidates = addon.shared_bone_source_candidates
    original_export_skin_binding = addon.export_skin_binding
    original_inherited_material_slot = getattr(
        addon.native_export, 'inherited_source_material_slot', None
    )

    def scoped_shared_candidates(armature: Any) -> Any:
        if current_source_object is not None and arm is not None:
            return object_bone_source_catalog(
                current_source_object, arm, addon, slot_donors
            )
        return original_shared_candidates(armature)

    skin_rows = {}

    def scoped_export_skin_binding(
        obj: Any,
        armature: Any,
        source_vertices: Any,
        skin_cache: Any = None,
        *,
        independent: bool = False,
    ) -> Any:
        nonlocal current_source_object
        if armature is not None:
            context = addon._skin_export_context(armature, skin_cache)
            context.pop('candidates', None)
        current_source_object = obj
        try:
            kwargs: dict[str, Any] = {}
            if (
                'independent'
                in inspect.signature(original_export_skin_binding).parameters
            ):
                kwargs['independent'] = independent
            return bind_skin(
                original_export_skin_binding, obj, armature, source_vertices, skin_cache,
                skin_rows.pop(obj.name, None), **kwargs
            )
        finally:
            current_source_object = None

    glow.collect(export_objects, derived_copies, switch_info, texture_inputs,
                 _TRANSCODED_REPORT, efmi_resource_raw_path, use_efmi_materials)
    material_ids = assign_stable_material_ids(export_objects)
    print('MATERIAL_IDS', len(material_ids))
    # Decisions live on the reconstructed objects; colour/cutout copies may
    # swap the material datablock, so collect the final material links here.
    final_material_decisions: list[dict[str, Any]] = []
    exported_textures: PartTextures = {}
    origins = part_origins(expected, derived_copies, switch_info)
    if origins or endpoint_controls:
        texture_inputs.update({row['output']: row['source'] for row in _TRANSCODED_REPORT})
    for _obj in export_objects:
        if _obj.name in origins and _obj.data.polygons:
            origin, box = origins[_obj.name]
            slot = _obj.data.polygons[0].material_index
            material = _obj.material_slots[slot].material
            by_kind = exported_textures.setdefault(origin, {})
            for kind in expected[origin]:
                path = bound_texture(material, kind, texture_inputs)
                by_kind.setdefault(kind, []).append((box, path))
        _raw_dec = _obj.get('efmi_material_decision_json')
        if not _raw_dec:
            continue
        for _slot in _obj.material_slots:
            _mat = _slot.material
            if _mat is not None:
                final_material_decisions.append({
                    'exported_material': _mat.name,
                    'material_decision': _raw_dec,
                    'glow_target': glow.target(_obj, _mat),
                })
    addon.shared_bone_source_candidates = scoped_shared_candidates
    addon.export_skin_binding = scoped_export_skin_binding
    material_slot_patch = (
        _official_material_slot_patch(addon.native_export, export_objects)
        if original_inherited_material_slot is not None
        else contextlib.nullcontext()
    )
    from studio.pipeline.blender.export.colour_snapshots import reuse_colour_snapshots
    from studio.pipeline.blender.export.writer_fastpaths import (
        bind_skin,
        compact_templates,
        export_tangents_fast,
    )

    original_mesh_export_tangents = getattr(addon, 'mesh_export_tangents', None)
    if original_mesh_export_tangents is not None:
        def scoped_mesh_export_tangents(mesh, source_normals, normal_corners, preserve_normals):
            return export_tangents_fast(
                original_mesh_export_tangents, mesh, source_normals, normal_corners, preserve_normals
            )
        addon.mesh_export_tangents = scoped_mesh_export_tangents

    try:
        with (material_slot_patch, least_texture_template_patch(addon.native_export),
              preload_texture_template_patch(addon.native_export),
              compact_templates(addon.native_export),
              reuse_colour_snapshots(addon.native_export, export_objects, derived_copies, skin_rows)):
            result = addon.export_package(
                out,
                mesh_objects=export_objects,
                armatures=[],
                physics_objects=[],
                lod_levels=lod_levels,
                include_switches=use_efmi_switches,
                effect_roots=[],
            )
    finally:
        if original_mesh_export_tangents is not None:
            addon.mesh_export_tangents = original_mesh_export_tangents
        addon.shared_bone_source_candidates = original_shared_candidates
        addon.export_skin_binding = original_export_skin_binding
    print(
        'EXPORT_RESULT',
        {
            k: result.get(k)
            for k in (
                'meshes',
                'materials',
                'textures',
                'effects',
                'exportSeconds',
            )
        },
    )
    resolved_branches = reconcile_texture_parts(
        material_reports, expected, exported_textures,
        {item['variable']: item['values'] for item in switch_info}, effect_diagnostics,
    )
    from EFF_Blender import eiem_format
    from studio.pipeline.blender.export.endpoint_controls import rewrite_endpoint_controls
    from studio.pipeline.efmi.packed_shapes import bind_interpolated_channels

    read_mesh = eiem_format.read_format3_mesh_resource
    endpoint_variables = rewrite_endpoint_controls(out / 'mod.ini', mod_root.name, endpoint_controls)
    endpoint_channels = {endpoint_controls[driver] for driver in endpoint_variables}
    switch_info = [item for item in switch_info if item['variable'] not in endpoint_variables]
    interpolated = {
        name
        for obj in bound
        for name in json_prop(obj, 'efmi_interpolated_channels', [])
    }
    shape_defaults = {name: resolve_shape_default(name, shape_specs, efmi_defaults, efmi_user_state)
                      for name in interpolated | endpoint_channels}
    failures: list[dict[str, str]] = []

    def _stage(name: str, action: Callable[[], Any], default: Any) -> Any:
        return run_post_export_stage(name, action, default, failures)

    texture_variant_reports: list[Any] = []
    if use_efmi_switches and slot_map.get('texture_variants'):
        def _texture_variants() -> list[Any]:
            from studio.pipeline.efmi.texture_variants import apply_texture_variants

            return apply_texture_variants(
                Path(out), slot_map['texture_variants'],
                Path(slot_map.get('source_package') or ''), mod_root)

        texture_variant_reports = _stage('texture_variants', _texture_variants, [])
        print('TEXTURE_VARIANTS', len(texture_variant_reports))

    def _material_repairs() -> dict[str, Any]:
        from studio.pipeline.efmi.texture_variants import repair_package_materials

        return repair_package_materials(Path(out))

    material_repairs = _stage(
        'material_repairs', _material_repairs,
        {'clone_files': 0, 'hair_materials': {'sections': 0, 'materials': 0}},
    )
    print('MATERIAL_REPAIRS', material_repairs)
    # Post-export adapters.  ``--adapters JSON`` carries the switches resolved
    # on the host (``--adapter NAME=on|off`` merged with the legacy flags) and
    # wins over ``--no-body-base``; without it that flag still applies on its
    # own.  Every adapter is reported, including the ones that do not run.
    adapter_switches: dict[str, bool] = {}
    for i, arg in enumerate(args):
        if arg == '--adapters' and i + 1 < len(args):
            try:
                adapter_switches = {
                    str(k): bool(v) for k, v in json.loads(args[i + 1]).items()
                }
            except (TypeError, ValueError) as exc:
                print('ADAPTER_SWITCHES_INVALID', exc)
    adapter_switches.setdefault('body_base', add_body_base)
    adapter_reasons: dict[str, str] = {}
    if not adapter_switches['body_base'] and '--adapters' not in args:
        adapter_reasons['body_base'] = 'disabled by --no-body-base'
    local_palettes = slot_map.get('local_bone_palettes')
    if local_palettes:
        # Part-local bone palettes cannot be reproduced on a cloned mesh, so
        # the base Part is never added for such a package.
        adapter_reasons['body_base'] = (
            f'{len(local_palettes)} parts use local bone palettes'
        )
        if adapter_switches['body_base']:
            print('BODY_BASE_SKIPPED_LOCAL_PALETTE', len(local_palettes))

    # The CS adapter runs before material dedupe; only the later INI writer
    # knows which of its draw-specific slider rules reached the package.
    cs_slider_candidates = {}
    emitted_cs_sliders = {}
    dense_shape_keys = {
        obj.name: obj['efmi_shape_keys'].split(',') for obj in export_objects
        if obj.get('efmi_dense_morph') and obj.get('efmi_shape_keys')
    }

    def _adapters() -> list[dict[str, Any]]:
        from EFF_Blender import eiem_format as _mesh_format
        from studio.pipeline.adapters import AdapterContext, apply_adapters

        shader_cache = {}
        if '--shader-analysis' in args:
            from studio.pipeline.efmi.shader_prefetch import read_prefetch

            shader_cache = read_prefetch(Path(args[args.index('--shader-analysis') + 1]))
            print('[shader] prefetched', len(shader_cache), flush=True)
        return apply_adapters(
            AdapterContext(
                mod_root=mod_root,
                package=out,
                official_package=Path(slot_map.get('source_package') or ''),
                profile=export_profile,
                adapter_switches=adapter_switches or None,
                extras={
                    'shader_analysis_cache': shader_cache,
                    'mesh_reader': _mesh_format.read_format3_mesh_resource,
                    # Whether the export may bake one diffuse per switch state;
                    # the TTL adapter's report is written for this export.
                    'stepped_allowed': use_efmi_color_switches,
                    'resolved_texture_branches': resolved_branches,
                    'dense_shape_keys': dense_shape_keys,
                    'cutout_plane_cache': cutout_plane_cache,
                    'export_objects': export_objects,
                    'cs_slider_candidates': cs_slider_candidates,
                },
            ),
            adapter_switches,
            adapter_reasons,
        )

    adapter_reports: list[dict[str, Any]] = []
    adapter_reports = _stage('adapters', _adapters, []) or []
    for adapter_report in adapter_reports:
        if adapter_report['name'] == 'body_base':
            print('BODY_BASE', adapter_report)

    def _resource_dedupe() -> dict[str, Any]:
        from studio.pipeline.efmi.resource_dedupe import dedupe_resource_package

        return dedupe_resource_package(Path(out))

    dedupe_reports = _stage('resource_dedupe', _resource_dedupe, {})
    if any(dedupe_reports.get(key) for key in ('meshes', 'materials', 'parts')):
        print('RESOURCE_DEDUPE', dedupe_reports)
    if endpoint_channels:
        bind_interpolated_channels(out, interpolated, read_mesh, defaults=shape_defaults,
                                   endpoint_channels=endpoint_channels)

    def _interactions() -> dict[str, Any]:
        from studio.pipeline.efmi.interactions import scan_interactions

        return scan_interactions(mod_root)

    interaction_report = _stage('interactions', _interactions, {})

    parsed_source = None

    def _ini_rules() -> dict[str, Any]:
        import io as _io
        from studio.pipeline.efmi.ini_rules import (
            SurfaceRuleSpec,
            apply_ini_rules,
            detect_surface_rules,
        )
        from studio.pipeline.efmi.parser import parse_mod

        nonlocal parsed_source
        try:
            with contextlib.redirect_stdout(_io.StringIO()):
                parsed_source = parse_mod(
                    mod_root,
                    profile=export_profile,
                    adapter_switches=adapter_switches or None,
                )
        except Exception as exc:  # noqa: BLE001 - rules are optional post-export
            print('INI_RULES_PARSE_FAILED', exc)
        surface_rules = detect_surface_rules(parsed_source) if parsed_source else []
        if (
            '--synthesize-rain-controls' in args
            and parsed_source is not None
            and not any(spec.channel == 'rain' for spec in surface_rules)
        ):
            has_rain_map = any(
                'RainMap' in (draw.texture_refs or {})
                or any(item[3] == 'RainMap' for item in (draw.handoffs or ()))
                for comp in parsed_source.components.values()
                for draw in comp.draws
            )
            if has_rain_map:
                surface_rules.append(SurfaceRuleSpec(
                    channel='rain', variable='$efmi_rain',
                    default=0.0, min_val=0.0, max_val=1.0,
                ))
        dissolve_transitions = '--dissolve-transitions' in args
        if not dissolve_transitions and parsed_source is not None:
            dissolve_transitions = any(
                'DissolveMap' in (draw.texture_refs or {})
                or any(
                    'dissolve' in (resource or '').casefold()
                    for resource in (draw.texture_refs or {}).values()
                )
                for comp in parsed_source.components.values()
                for draw in comp.draws
            )
        return apply_ini_rules(
            Path(out),
            mod_root=mod_root,
            material_reports=material_reports + final_material_decisions,
            emitted_cs_sliders=emitted_cs_sliders,
            cs_slider_candidates=cs_slider_candidates,
            official_package=Path(slot_map.get('source_package') or ''),
            material_ids=material_ids,
            dedupe_reports=dedupe_reports,
            parsed=parsed_source,
            switch_info=switch_info,
            source_controls=endpoint_variables,
            surface_rules=surface_rules,
            synthesize_rain_controls='--synthesize-rain-controls' in args,
            dissolve_transitions=dissolve_transitions,
            interaction_report=interaction_report,
            official_bone_paths=slot_map.get('official_bone_paths') or [],
        )

    ini_rules_report = _stage('ini_rules', _ini_rules, {})
    glow.reconcile(material_reports, adapter_reports, effect_diagnostics, final_material_decisions, ini_rules_report)
    if cs_slider_candidates:
        from studio.pipeline.adapters.effect_diagnostics import reconcile_cs_sliders

        reconcile_cs_sliders(
            adapter_reports, effect_diagnostics, cs_slider_candidates,
            emitted_cs_sliders if ini_rules_report.get('script_version', 0) >= 2 else {},
        )
    print('INI_RULES', ini_rules_report)

    def _shape_controls() -> Any:
        from studio.pipeline.efmi.package_ini import promote_shape_control_sections

        return promote_shape_control_sections(Path(out))

    print('SHAPE_CONTROLS', _stage('shape_controls', _shape_controls, None))

    def _inherit(action: Any) -> Any:
        from studio.paths import data_root as _package_data_root

        return action(
            Path(out),
            Path(_package_data_root()) / 'inputs' / 'eff-character-sources',
        )

    def _transparency() -> Any:
        from studio.pipeline.efmi.package_ini import inherit_official_transparency

        return _inherit(inherit_official_transparency)

    print(
        'TRANSPARENCY_INHERIT',
        _stage('transparency_inherit', _transparency, None),
    )

    def _material_params() -> Any:
        from studio.pipeline.efmi.package_ini import inherit_official_material_params

        return _inherit(inherit_official_material_params)

    print(
        'MATERIAL_PARAMS_INHERIT',
        _stage('material_params_inherit', _material_params, None),
    )

    def _texture_colorspace() -> Any:
        from studio.pipeline.efmi.package_ini import align_texture_colorspace

        return align_texture_colorspace(Path(out))

    texture_colorspace_report = _stage(
        'texture_colorspace', _texture_colorspace, {'changed': []}
    )
    print('TEXTURE_COLORSPACE', len(texture_colorspace_report.get('changed', [])))

    def _normalize_ini() -> Any:
        from studio.pipeline.efmi.package_ini import normalize_package_ini

        return normalize_package_ini(Path(out))

    print('INI_NORMALIZED', _stage('ini_normalize', _normalize_ini, None))

    if not endpoint_channels:
        bind_interpolated_channels(out, interpolated, read_mesh, defaults=shape_defaults)
    driven_shape_reports = (
        bind_switch_driven_shapes_in_ini(
            out,
            driven_shape_channels,
            switch_info,
            eiem_format.read_format3_mesh_resource,
        )
        if driven_shape_channels and switch_info
        else []
    )
    if (interpolated or endpoint_channels) and parsed_source is not None:
        from studio.pipeline.blender.export.morph_proof import reconcile_interpolated_morphs
        from studio.pipeline.efmi.morph_endpoints import discover_morph_endpoints

        endpoint_paths = {
            parsed_source.resources[name].normalized_filename
            for endpoint in discover_morph_endpoints(parsed_source)
            if endpoint.driver in endpoint_variables
            for name in set(endpoint.full.values())
        } if use_efmi_materials and endpoint_variables else set()
        endpoint_textures = {}
        if endpoint_paths:
            for obj in export_objects:
                if not obj.get('efmi_morph_endpoint_changes_json'):
                    continue
                table, _ = decided_texture_overrides(
                    json_prop(obj, 'efmi_texture_overrides_json', {}),
                    obj.get('efmi_material_decision_json'), efmi_resources,
                )
                paths = {kind: row['path'] for kind, row in (table or {}).items()
                         if row.get('path') in endpoint_paths}
                if paths:
                    endpoint_textures[obj.name] = paths
        _stage('interpolated_morphs', lambda: reconcile_interpolated_morphs(
            adapter_reports, effect_diagnostics, Path(out), parsed_source, read_mesh,
            export_objects, addon.native_export.mesh_part_id, defaults=shape_defaults,
            endpoint_controls=endpoint_variables, endpoint_textures=endpoint_textures,
            texture_inputs=texture_inputs, materials_enabled=use_efmi_materials,
        ), None)

    packed_shapes = []
    indexed_shapes = []
    if parsed_source is not None:
        from studio.pipeline.adapters.effect_diagnostics import reconcile_shape_exports
        from studio.pipeline.blender.export.indexed_shape_proof import indexed_shape_evidence
        from studio.pipeline.efmi.packed_shapes import export_packed_shapes

        packed_shapes = _stage('packed_shapes', lambda: export_packed_shapes(
            parsed_source, Path(out), read_mesh, export_objects, addon.native_export.mesh_part_id,
        ), [])
        indexed_shapes = _stage('indexed_shapes', lambda: indexed_shape_evidence(
            parsed_source, Path(out), read_mesh, driven_shape_reports, export_objects, addon.native_export.mesh_part_id,
        ), [])
        reconcile_shape_exports(adapter_reports, packed_shapes, indexed_shapes)

    print('INTERACTIONS', len(interaction_report.get('interactions') or []))

    def _panel() -> dict[str, Any]:
        from studio.pipeline.adapters.effect_diagnostics import reconcile_studio_panel

        if '--no-studio-panel' in args:
            panel = {'disabled': True}
        else:
            from studio.pipeline.blender.export.studio_panel import export_studio_panel

            has_ui = any(
                diag.get('capability') == 'ui_panel'
                for adapter in adapter_reports for diag in adapter.get('diagnostics', [])
            )
            panel = export_studio_panel(
                out, mod_root, switch_info, ini_rules_report.get('variables', {}), detected=has_ui,
            )
        reconcile_studio_panel(adapter_reports, effect_diagnostics, panel)
        return panel

    studio_panel = _stage('studio_panel', _panel, {})
    report = {
        'bone_slot_map': str(map_path),
        'interactions': interaction_report,
        'native_ib_overrides': native_ib_override_reports,
        'ini_rules': ini_rules_report,
        'studio_panel': studio_panel,
        'bindings': bindings,
        'material_assignments': material_reports,
        'material_highlights': highlight_report,
        'effect_diagnostics': effect_diagnostics,
        'transcoded_dds': _TRANSCODED_REPORT,
        'texture_colorspace': texture_colorspace_report,
        'channel_transfers': channel_transfer_reports,
        'texcoord_channel_moves': texcoord_move_reports,
        'resource_dedupe': dedupe_reports,
        'renderer_material_passes': renderer_material_pass_reports,
        'cutout_variants': cutout_reports,
        'derived_copies': derived_copies,
        'material_ids': material_ids,
        'driven_shape_bindings': driven_shape_reports,
        'packed_shapes': packed_shapes,
        'indexed_shapes': indexed_shapes,
        'dense_shape_keys': dense_shape_keys,
        'auto_ttl_donor': auto_ttl_donor_info,
        'skipped_unmodified_targets': skipped_unmodified_targets,
        'skipped_unmapped_components': skipped_unmapped_components,
        'filtered_lod_components': filtered_lods,
        'skipped_global_textures': slot_map.get('skipped_global_textures', []),
        'skin_sanitized': skin_sanitized_reports,
        'degenerate_triangles_repaired': degenerate_triangle_reports,
        'hidden_targets': [o.name for o in hidden_targets],
        'switches': switch_info,
        'switches_unmapped': switches_unmapped,
        **(
            {'meta_control_switches': meta_control_switches}
            if meta_control_switches
            else {}
        ),
        'texture_variants': texture_variant_reports,
        'material_repairs': material_repairs,
        'adapters': adapter_reports,
        'post_export_failures': list(failures),
        'export': {
            k: result.get(k)
            for k in (
                'meshes',
                'materials',
                'textures',
                'effects',
                'exportSeconds',
            )
        },
        'lod_levels': lod_levels,
        'efmi_materials': use_efmi_materials,
        'efmi_switches': use_efmi_switches,
        'output': str(out),
    }

    def _guard_variants_report() -> dict[str, Any]:
        import contextlib
        import io

        from studio.pipeline.efmi.draw_plan import build_draw_plan
        from studio.pipeline.efmi.guard_variants import export_report_section
        from studio.pipeline.efmi.guard_variants import solved_visibility
        from studio.pipeline.efmi.parser import parse_mod

        # The slot map names the mod directory the scene was built from.
        with contextlib.redirect_stdout(io.StringIO()):
            parsed = parse_mod(
                mod_root,
                profile=export_profile,
                adapter_switches=adapter_switches or None,
            )
            solved = solved_visibility(build_draw_plan(parsed), parsed.components)
        return export_report_section(parsed, solved)

    guard_variants_report: dict[str, Any] = _stage(
        'guard_variants_report', _guard_variants_report, {})
    print('GUARD_VARIANTS', len(guard_variants_report.get('guard_variants') or []))
    report.update(guard_variants_report)

    def _actionable_gaps_report() -> dict[str, Any]:
        import contextlib
        import io

        from studio.pipeline.diagnostics import build_actionable_gaps
        from studio.pipeline.efmi.parser import parse_mod

        with contextlib.redirect_stdout(io.StringIO()):
            parsed_for_gaps = parse_mod(
                mod_root,
                profile=export_profile,
                adapter_switches=adapter_switches or None,
            )
        return build_actionable_gaps(
            mod_root,
            parsed=parsed_for_gaps,
            slot_map=slot_map,
            official_package=Path(slot_map.get('source_package') or '') or None,
            skipped_unmapped_components=skipped_unmapped_components,
            skipped_unmodified_targets=skipped_unmodified_targets,
            adapter_reports=adapter_reports,
            skin_sanitized=skin_sanitized_reports,
            hidden_targets=[o.name for o in hidden_targets],
        )

    report['actionable_gaps'] = _stage(
        'actionable_gaps', _actionable_gaps_report, {}
    )
    if report_path:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8'
        )
    exit_code = post_export_exit_code(failures)
    if exit_code:
        print('POST_EXPORT_FAILED', exit_code, json.dumps(failures, ensure_ascii=False))
    print('DONE')
    return exit_code


if __name__ == '__main__':
    raise SystemExit(main())
