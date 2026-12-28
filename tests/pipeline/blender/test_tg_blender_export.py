"""Unit tests for Subsystem C Blender reconstruction, visibility, cutouts, materials, shapes, and static exports."""
from __future__ import annotations

import configparser
import itertools
import json
from pathlib import Path
import struct
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

from tests import _bootstrap  # noqa: F401
import numpy as np

from studio.deps.resolver import DependencyResolver
from studio.paths import data_root
from studio.pipeline.blender.audits.exported_bone_sources import _find_official
from studio.pipeline.blender.export.conditions import FALSE
from studio.pipeline.blender.export.conditions import condition_alternatives
from studio.pipeline.blender.export.conditions import disjoint_condition_boxes
from studio.pipeline.blender.export.conditions import eval_scalar_expression
from studio.pipeline.blender.export.conditions import switch_condition_alternatives
from studio.pipeline.blender.export.cutouts import build_culled_blender_object
from studio.pipeline.blender.export.cutouts import compute_kept_triangle_mask
from studio.pipeline.blender.export.cutouts import cutout_mask_touches_mesh
from studio.pipeline.blender.export.cutouts import extract_cutout_plane
from studio.pipeline.blender.export.cutouts import parse_object_cutout_refs
from studio.pipeline.blender.export.cutouts import partition_cutout_states
from studio.pipeline.blender.export.cutouts import partition_pixel_cutout_states
from studio.pipeline.blender.export import naming
from studio.pipeline.blender.export.naming import cutout_variant_name
from studio.pipeline.blender.export.entry import _normalize_color_binding_arms
from studio.pipeline.blender.export.entry import _official_material_slot_patch
from studio.pipeline.blender.export.entry import _prune_redundant_color_complements
from studio.pipeline.blender.export.entry import _reset_uncovered_color_cells
from studio.pipeline.blender.export.entry import _refine_state_partition
from studio.pipeline.blender.export.entry import apply_material_slot_overrides
from studio.pipeline.blender.export.entry import snapshot_material_donor_state
from studio.pipeline.blender.export.shape_bindings import bind_switch_driven_shapes_in_ini
from studio.pipeline.blender.export.shape_bindings import build_switch_driven_value_expr
from studio.pipeline.blender.export.shape_bindings import extract_shape_control_specs
from studio.pipeline.blender.export.switches import _infer_mesh_switch_label
from studio.pipeline.blender.export.switches import object_switch_membership
from studio.pipeline.blender.export.textures import _decode_rgba
from studio.pipeline.blender.export.textures import _texture_dimensions
from studio.pipeline.blender.export.textures import activate_material_alpha_cutout
from studio.pipeline.blender.export.textures import activate_material_emission
from studio.pipeline.blender.export.textures import bake_cutout_diffuse
from studio.pipeline.blender.export.textures import bake_ttl_diffuse
from studio.pipeline.blender.export.textures import emissive_texture_is_nonblack
from studio.pipeline.blender.export.textures import material_supports_pixel_cutout
from studio.pipeline.blender.export.textures import material_texture_overrides
from studio.pipeline.blender.export.textures import resolve_material_slot_for_kind
from studio.pipeline.blender.export.transfer import collect_hidden_targets
from studio.pipeline.blender.export.transfer import filter_unmodified_targets
from studio.pipeline.blender.export.transfer import sanitize_vertex_groups
from studio.pipeline.blender.reconstruct import coalesce_emissive_overlay_draws
from studio.pipeline.blender.reconstruct import effective_draw_resources
from studio.pipeline.blender.reconstruct import extract_float_key_swaps
from studio.pipeline.blender.reconstruct import extract_persist_variables
from studio.pipeline.blender.reconstruct import genuine_component_texture_refs
from studio.pipeline.blender.reconstruct import load_draw_buffers_safe
from studio.pipeline.blender.reconstruct import resolve_draw_texture_overrides
from studio.pipeline.efmi.buffers import decode_texcoords
from studio.pipeline.efmi.linear_dds import rgba8_unorm_dds
from studio.pipeline.efmi.model import IniSection
from studio.pipeline.efmi.model import ResourceDef


def _expand_boxes_to_states(
    boxes: list[dict[str, tuple[int, ...]]],
    domains: dict[str, list[int]],
) -> list[tuple[tuple[str, int], ...]]:
    """Expand Cartesian boxes into concrete state tuples for overlap checking."""
    vars_sorted = sorted(domains)
    hits: list[tuple[tuple[str, int], ...]] = []
    for box in boxes:
        axes = [box.get(v, tuple(domains[v])) for v in vars_sorted]
        for combo in itertools.product(*axes):
            hits.append(tuple(zip(vars_sorted, combo)))
    return hits


class FiniteDomainBooleanSolverTests(unittest.TestCase):
    """Verify exact, non-overlapping Boolean visibility over finite switch domains."""

    def test_if_elif_or_else_mutual_exclusion_with_two_switches(self) -> None:
        domains = {'$a': [0, 1, 2], '$b': [0, 1]}
        branch_if = '$a == 0'
        branch_elif = '!($a == 0) && ($a == 1 || $b == 1)'
        branch_else = '!($a == 0) && !($a == 1 || $b == 1)'

        b0 = disjoint_condition_boxes(branch_if, domains)
        b1 = disjoint_condition_boxes(branch_elif, domains)
        b2 = disjoint_condition_boxes(branch_else, domains)
        self.assertIsNotNone(b0)
        self.assertIsNotNone(b1)
        self.assertIsNotNone(b2)
        assert b0 is not None and b1 is not None and b2 is not None

        s0 = _expand_boxes_to_states(b0, domains)
        s1 = _expand_boxes_to_states(b1, domains)
        s2 = _expand_boxes_to_states(b2, domains)
        # No duplicates inside any single branch cover.
        self.assertEqual(len(s0), len(set(s0)))
        self.assertEqual(len(s1), len(set(s1)))
        self.assertEqual(len(s2), len(set(s2)))
        # Pairwise disjoint and union equals all 6 states in {0,1,2} x {0,1}.
        self.assertEqual(set(s0) & set(s1), set())
        self.assertEqual(set(s0) & set(s2), set())
        self.assertEqual(set(s1) & set(s2), set())
        self.assertEqual(len(set(s0) | set(s1) | set(s2)), 6)

    def test_unmapped_persist_variable_evaluates_at_default_without_dropping_else(
        self,
    ) -> None:
        domains = {'$primary': [0, 1, 2]}
        defaults = {'$primary': 0, '$secondary': 0}
        persist = {'$primary', '$secondary'}
        dynamic = {'$secondary'}  # Even if written somewhere, persist stays static when unmapped.

        elif_alts = condition_alternatives(
            '!($primary == 0) && ($primary == 1 || $secondary == 1)',
            domains,
            defaults=defaults,
            dynamic=dynamic,
            persist_variables=persist,
        )
        else_alts = condition_alternatives(
            '!($primary == 0) && !($primary == 1 || $secondary == 1)',
            domains,
            defaults=defaults,
            dynamic=dynamic,
            persist_variables=persist,
        )
        self.assertEqual(elif_alts, [[('$primary', 1)]])
        self.assertEqual(else_alts, [[('$primary', 2)]])

    def test_relational_inequalities_and_float_switch_domains(self) -> None:
        domains = {'$tier': [0, 1, 2, 3], '$opacity': [0, 1, 2, 3, 4]}
        float_domains = {'$opacity': [1.0, 0.85, 0.7, 0.55, 0.4]}
        defaults = {'$static_op': 0.8}

        self.assertEqual(
            condition_alternatives('$tier < 2', domains),
            [[('$tier', 0)], [('$tier', 1)]],
        )
        # Static float `< 1` is tautologically true (`None`), `>= 1` is `FALSE`.
        self.assertIsNone(
            condition_alternatives(
                '$static_op < 1', domains, defaults=defaults
            )
        )
        self.assertEqual(
            condition_alternatives(
                '$static_op >= 1', domains, defaults=defaults
            ),
            FALSE,
        )
        # Float cycle switch `$opacity < 1` selects indices 1..4 (`0.85..0.4`),
        # while `!($opacity < 1)` selects index 0 (`1.0`).
        self.assertEqual(
            condition_alternatives(
                '$opacity < 1',
                domains,
                float_switch_domains=float_domains,
                compact_boxes=True,
            ),
            [[('$opacity', (1, 2, 3, 4))]],
        )
        self.assertEqual(
            condition_alternatives(
                '!($opacity < 1)',
                domains,
                float_switch_domains=float_domains,
                compact_boxes=True,
            ),
            [[('$opacity', 0)]],
        )

    def test_compound_negation_and_lod_tier_pinning(self) -> None:
        domains = {'$outfit': [0, 1, 2, 3], '$inner': [0, 1]}
        alts = condition_alternatives(
            '!($outfit == 1 || $outfit == 2) && ($inner == 1)',
            domains,
            compact_boxes=True,
        )
        self.assertEqual(
            alts,
            [[('$inner', 1), ('$outfit', (0, 3))]],
        )
        # `$mesh_lod` is pinned to LOD0 (`0`), hiding lower LOD1/LOD2 draws.
        self.assertIsNone(
            switch_condition_alternatives(
                {'efmi_conditions': '$mesh_lod == 0'},
                {},
                domains,
                dynamic={'$mesh_lod'},
            )
        )
        self.assertEqual(
            switch_condition_alternatives(
                {'efmi_conditions': '$mesh_lod == 1'},
                {},
                domains,
                dynamic={'$mesh_lod'},
            ),
            FALSE,
        )

    def test_runtime_dhash_and_scalar_arithmetic_evaluator(self) -> None:
        expr = (
            'DRAW_TYPE % 2 == 0 && ps-t14->Format == DXGI_FORMAT_BC7_UNORM_SRGB '
            '&& ps-t14->HammingDistance(Filter_Diffuse) <= 6'
        )
        self.assertIsNone(condition_alternatives(expr, {'$a': [0, 1]}))
        val = eval_scalar_expression(
            '$stocking_opacity / 0.3', {'$stocking_opacity': 0.15}
        )
        self.assertAlmostEqual(val or 0.0, 0.5, places=6)


def _create_in_blender(sources, rule, copies: int) -> dict[tuple[str, int], str]:
    """Copy ``sources`` in this order; return the name Blender stores for each copy.

    Blender keeps a requested name that is free and otherwise appends the
    lowest free ``.001``, ``.002``, ...
    """
    taken = set(sources)
    stored = {}
    for source in sources:
        for index in range(1, copies + 1):
            name = requested = rule(source, index)
            repeat = 0
            while name in taken:
                repeat += 1
                name = f'{requested}.{repeat:03d}'
            taken.add(name)
            stored[(source, index)] = name
    return stored


class DerivedCopyNameTests(unittest.TestCase):
    """Every copy kind is named after its source, never after what Blender already holds."""

    #: Sources the corpora copy whose names share a long prefix: Si-Dragon
    #: C5's colour cells (two draws and a disjunction box of the same
    #: ``Legbelt`` condition), Endministrator Chromium C0's ``_swapkey7``
    #: pair, and 庄方宜墨韵's cutout sources.
    SOURCES = (
        'C5_Component5__(Legbelt=0__Legbelt=1)&&Legbelt=0_dress=1',
        'C5_Component5__(Legbelt=0__Legbelt=1)&&Legbelt=0_dress=0',
        'C5_Component5__(Legbelt=0__Legbelt=1)&&Legbelt=0_dr__alt1',
        'C0_Component0__draw_component_0_swapkey3=1_swapkey7=0',
        'C0_Component0__draw_component_0_swapkey3=1_swapkey7=1',
        'C0_Component0__draw_component_0_0f9e1087_peishi1',
        'C0_Component0__draw_component_0_0f9e1087_peishi_s',
        'C4_Component4__!(stockings_mode=0&&cheongsam_mode=-1&&swap',
        'C4_Component4__!(stockings_mode=0&&cheongsam_mode=-1&&__alt1',
    )
    RULES = (
        naming.disjunction_box_name,
        naming.material_pass_name,
        naming.diffuse_variant_name,
        naming.colour_cell_name,
        naming.cutout_variant_name,
        naming.conditional_texture_name,
    )

    def test_copy_names_do_not_depend_on_creation_order(self) -> None:
        for rule in self.RULES:
            with self.subTest(rule=rule.__name__):
                expected = _create_in_blender(self.SOURCES, rule, 3)
                self.assertFalse([n for n in expected.values() if '.0' in n[-4:]])
                self.assertEqual(len(set(expected.values())), len(expected))
                for order in (self.SOURCES[::-1], self.SOURCES[1:] + self.SOURCES[:1]):
                    self.assertEqual(_create_in_blender(order, rule, 3), expected)

    def test_copy_names_keep_their_suffix_within_the_limit(self) -> None:
        for source in self.SOURCES:
            name = naming.colour_cell_name(source, 12)
            self.assertLessEqual(len(name), naming.DERIVED_NAME_LIMIT)
            self.assertTrue(name.endswith('__cvar12'))
            self.assertTrue(name.startswith(source[:40]))
        short = 'C0_Component0__coat=1'
        self.assertEqual(naming.colour_cell_name(short, 1), short + '__cvar1')
        self.assertEqual(naming.material_pass_name(short, 3), short + '__mpass3')

    def test_fallback_copies_of_long_official_names_stay_apart(self) -> None:
        names = {
            naming.vanilla_fallback_name(12, index, f'MeshS_actor_endminf_cloth_01_lod0_{part}')
            for index in (0, 1) for part in ('cloth_01_12', 'cloth_01_13')
        }
        self.assertEqual(len(names), 4)
        self.assertTrue(all(len(name) <= naming.DERIVED_NAME_LIMIT for name in names))


class DynamicUvCutoutTests(unittest.TestCase):
    """Verify DirectX UV cutout sampling, last-write-wins partitioning, and coalescing."""

    #: 庄方宜墨韵 cutout sources: two C0 draws and a C4 draw with its
    #: disjunction box, each pair sharing its first 46 characters.
    MOYUN_SOURCES = (
        'C0_Component0__draw_component_0_0f9e1087_peishi1',
        'C0_Component0__draw_component_0_0f9e1087_peishi_s',
        'C4_Component4__!(stockings_mode=0&&cheongsam_mode=-1&&swap',
        'C4_Component4__!(stockings_mode=0&&cheongsam_mode=-1&&__alt1',
    )

    def test_cutout_variant_names_do_not_depend_on_creation_order(self) -> None:
        expected = _create_in_blender(self.MOYUN_SOURCES, cutout_variant_name, 5)
        self.assertEqual(len(set(expected.values())), len(expected))
        for order in itertools.permutations(self.MOYUN_SOURCES):
            self.assertEqual(_create_in_blender(order, cutout_variant_name, 5), expected)

    def test_cutout_variant_name_keeps_its_suffix_within_the_limit(self) -> None:
        self.assertEqual(
            cutout_variant_name(self.MOYUN_SOURCES[0], 1),
            self.MOYUN_SOURCES[0] + '__cut1',
        )
        for source in self.MOYUN_SOURCES[2:]:
            name = cutout_variant_name(source, 12)
            self.assertEqual(len(name), 60)
            self.assertTrue(name.endswith('__cut12'))
            self.assertTrue(name.startswith(source[:42]))

    def test_extract_cutout_plane_handles_alpha_and_bc7_quantized_zeros(self) -> None:
        rgba = np.zeros((4, 4, 4), dtype=np.uint8)
        rgba[:2, :, 3] = 4  # BC7 quantized near-zero alpha
        rgba[2:, :, 3] = 253
        plane = extract_cutout_plane(rgba)
        self.assertTrue(np.array_equal(plane, rgba[..., 3]))

        gray_rgba = np.full((4, 4, 4), 255, dtype=np.uint8)
        gray_rgba[:, :2, :3] = 0
        plane_gray = extract_cutout_plane(gray_rgba)
        self.assertTrue(np.array_equal(plane_gray, gray_rgba[..., 0]))

    def test_decode_texcoords_preserves_native_unity_d3d11_uv(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            vb1 = Path(tmp) / 'vb1.buf'
            vb1.write_bytes(struct.pack('<4f', 0.125, 0.25, 0.75, 0.875))
            uv, extra = decode_texcoords(vb1, 8)
            self.assertEqual(extra, {})
            np.testing.assert_allclose(
                uv, [[0.125, 0.25], [0.75, 0.875]], atol=1e-6
            )

    def test_compute_kept_triangle_mask_uses_native_d3d11_uv_convention(
        self,
    ) -> None:
        # Rows 0..3 of the DDS cutout plane (native v in [0, 0.5)) are discarded (0);
        # rows 4..7 (native v in [0.5, 1.0]) are kept (255).
        plane = np.zeros((8, 8), dtype=np.uint8)
        plane[4:, :] = 255
        tri_uv_native = np.array(
            [
                # Triangle 0 at native v ~ 0.2 -> rows 0..3 (culled!)
                [[0.1, 0.2], [0.3, 0.2], [0.2, 0.1]],
                # Triangle 1 at native v ~ 0.8 -> rows 4..7 (kept!)
                [[0.1, 0.8], [0.3, 0.8], [0.2, 0.9]],
            ],
            dtype=np.float32,
        )
        keep_native = compute_kept_triangle_mask(tri_uv_native, plane)
        self.assertEqual(keep_native.tolist(), [False, True])

        # Explicit `flip_v=True` handles meshes authored in Blender UV space.
        keep_blender = compute_kept_triangle_mask(
            tri_uv_native, plane, flip_v=True
        )
        self.assertEqual(keep_blender.tolist(), [True, False])

    def test_cutout_mask_touches_mesh_sat_and_interior_detection(self) -> None:
        # Top half (rows 0..31, v in [0, 0.5)) fully opaque (like Liino C7 skin);
        # bottom half (rows 32..63, v in [0.5, 1.0]) has a 2x2 masked cutout hole.
        plane = np.full((64, 64), 255, dtype=np.uint8)
        plane[40:42, 20:22] = 0
        sat_cache: dict[tuple[int, int], np.ndarray] = {}

        skin_tris = np.array(
            [[[0.05, 0.05], [0.45, 0.05], [0.25, 0.45]]],
            dtype=np.float32,
        )
        self.assertFalse(
            cutout_mask_touches_mesh(skin_tris, plane, sat_cache=sat_cache)
        )

        # Large cloth triangle whose vertices and 10 probe points are all opaque
        # (255), yet strictly encloses the 2x2 hole at (px=20..21, py=40..41).
        cloth_tri = np.array(
            [[[0.10, 0.55], [0.90, 0.55], [0.10, 0.95]]],
            dtype=np.float32,
        )
        self.assertTrue(
            cutout_mask_touches_mesh(cloth_tri, plane, sat_cache=sat_cache)
        )

    def test_partition_pixel_cutout_states_preserves_geometry_and_drops_all_masked(
        self,
    ) -> None:
        domains = {'$outfit': [0, 1, 2]}
        # Rows 0..3 opaque (v in [0, 0.5)), rows 4..7 half-masked.
        partial_mask = np.full((8, 8), 255, dtype=np.uint8)
        partial_mask[4:, 4:] = 0
        untouched_mask = np.full((8, 8), 255, dtype=np.uint8)
        untouched_mask[:4, :] = 0
        zero_mask = np.zeros((8, 8), dtype=np.uint8)

        # Triangle sits in rows 4..7 spanning both opaque and masked pixels.
        tri_uv = np.array(
            [[[0.2, 0.6], [0.8, 0.6], [0.5, 0.9]]],
            dtype=np.float32,
        )
        masks = {
            'ResPartial': partial_mask,
            'ResUntouched': untouched_mask,
            'ResZero': zero_mask,
        }
        cutout_refs = [
            ([], 'ResPartial'),
            (['$outfit == 1'], 'ResUntouched'),
            (['$outfit == 2'], 'ResZero'),
        ]
        groups = partition_pixel_cutout_states(
            [{}],
            cutout_refs,
            tri_uv,
            lambda r: masks.get(r),
            domains,
        )
        # State 0 -> pixel cutout (`ResPartial`), state 1 -> untouched (`''`),
        # state 2 -> 100% masked (dropped completely).
        self.assertEqual(
            groups,
            [
                ([{'$outfit': (0,)}], 'ResPartial'),
                ([{'$outfit': (1,)}], ''),
            ],
        )

    def test_pixel_cutout_material_support_bake_and_activation(self) -> None:
        cloth_mat = {
            'eiem_float._EnableAlphaTest': '0',
            'eiem_float._SurfaceType': '0',
            'eiem_float._SilkStockings': '0',
            'eiem_float._Pantyhose': '0',
            'eiem_texture._BaseMap': 'base.dds',
            'eiem_texture._MetallicGlossMap': 'light.dds',
        }
        skin_mat = {
            'eiem_float._EnableAlphaTest': '0',
            'eiem_float._SkinRimOff': '1',
            'eiem_texture._BaseMap': 'body.dds',
        }
        stocking_mat = dict(cloth_mat, **{'eiem_float._SilkStockings': '1'})
        self.assertTrue(material_supports_pixel_cutout(cloth_mat))
        self.assertFalse(material_supports_pixel_cutout(skin_mat))
        self.assertFalse(material_supports_pixel_cutout(stocking_mat))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base_px = np.zeros((4, 4, 4), dtype=np.uint8)
            base_px[..., 0] = 200
            base_px[..., 1] = 150
            base_px[..., 2] = 100
            base_px[..., 3] = 64  # unrelated alpha on opaque base
            base_dds = root / 'base.dds'
            base_dds.write_bytes(rgba8_unorm_dds(base_px, srgb=True))

            mask_plane = np.full((4, 4), 255, dtype=np.uint8)
            mask_plane[2:, :] = 0

            baked_opaque = bake_cutout_diffuse(
                base_dds,
                mask_plane,
                root / 'cache',
                preserve_base_alpha=False,
                compress_bc7=False,
            )
            dec_opaque = _decode_rgba(baked_opaque)
            assert dec_opaque is not None
            np.testing.assert_array_equal(dec_opaque[..., :3], base_px[..., :3])
            np.testing.assert_array_equal(dec_opaque[..., 3], mask_plane)

            baked_preserve = bake_cutout_diffuse(
                base_dds,
                mask_plane,
                root / 'cache',
                preserve_base_alpha=True,
                compress_bc7=False,
            )
            dec_preserve = _decode_rgba(baked_preserve)
            assert dec_preserve is not None
            self.assertEqual(int(dec_preserve[0, 0, 3]), 64)
            self.assertEqual(int(dec_preserve[3, 0, 3]), 0)

            activate_material_alpha_cutout(cloth_mat, baked_opaque)
            self.assertEqual(cloth_mat['eiem_texture._BaseMap'], str(baked_opaque))
            # linear.* is not a runtime-supported EFFMAT edit kind; writing it
            # onto the material poisons the whole prefab group at runtime.
            self.assertNotIn('eiem_linear._BaseMap', cloth_mat)
            self.assertEqual(cloth_mat['eiem_float._EnableAlphaTest'], '1')
            self.assertEqual(cloth_mat['eiem_keyword._ALPHATEST_ON'], '1')
            self.assertEqual(cloth_mat['eiem_float._AlphaClipThreshold'], '0.5')
            self.assertEqual(cloth_mat['eiem_render_queue'], '2450')

            # Transparent material with an unused high official threshold (e.g.
            # zhuangfy_cloth_02's 0.423) must lower the threshold to 0.1 when
            # alpha-test is newly activated so sheer cloth alpha survives, while
            # keeping transparent render_queue/RenderType intact.
            sheer_mat = {
                'eiem_float._SurfaceType': '1',
                'eiem_float._DstBlend': '10',
                'eiem_float._EnableAlphaTest': '0',
                'eiem_float._AlphaClipThreshold': '0.423',
                'eiem_render_queue': '3000',
            }
            activate_material_alpha_cutout(sheer_mat, baked_preserve)
            self.assertEqual(sheer_mat['eiem_float._EnableAlphaTest'], '1')
            self.assertEqual(sheer_mat['eiem_keyword._ALPHATEST_ON'], '1')
            self.assertEqual(sheer_mat['eiem_float._AlphaClipThreshold'], '0.1')
            self.assertEqual(sheer_mat['eiem_render_queue'], '3000')
            self.assertNotIn('eiem_tag.RenderType', sheer_mat)

    def test_partition_cutout_states_last_write_wins_and_drops_fully_culled(
        self,
    ) -> None:
        domains = {'$dress': [0, 1, 2]}
        tri_uv = np.array(
            [
                # Triangle 0 at native v ~ 0.2 -> rows 0..3 (masked!)
                [[0.2, 0.2], [0.3, 0.2], [0.25, 0.1]],
                # Triangle 1 at native v ~ 0.8 -> rows 4..7 (kept!)
                [[0.2, 0.8], [0.3, 0.8], [0.25, 0.9]],
            ],
            dtype=np.float32,
        )
        half_mask = np.zeros((8, 8), dtype=np.uint8)
        half_mask[4:, :] = 255
        zero_mask = np.zeros((8, 8), dtype=np.uint8)
        masks = {
            'ResHalfA': half_mask,
            'ResHalfB': half_mask.copy(),
            'ResZero': zero_mask,
        }
        # Sequential assignments without clearing:
        # 1. unconditional `ResHalfA`
        # 2. `if $dress == 1`: `ResHalfB` (identical bitmask -> coalesced with state 0!)
        # 3. `if $dress == 2`: `ResZero` (100% culled -> state 2 dropped!)
        cutout_refs = [
            ([], 'ResHalfA'),
            (['$dress == 1'], 'ResHalfB'),
            (['$dress == 2'], 'ResZero'),
        ]
        groups = partition_cutout_states(
            [{}],
            cutout_refs,
            tri_uv,
            lambda r: masks.get(r),
            domains,
        )
        self.assertEqual(len(groups), 1)
        boxes, keep_mask, res_names = groups[0]
        self.assertEqual(boxes, [{'$dress': (0, 1)}])
        assert keep_mask is not None
        self.assertEqual(keep_mask.tolist(), [False, True])
        self.assertEqual(set(res_names), {'ResHalfA', 'ResHalfB'})

        obj_props = {
            'efmi_texture_overrides_json': json.dumps(
                {'FXMap': {'resource': 'ResHalfA', 'path': 'Textures/fx.dds'}}
            )
        }
        self.assertEqual(parse_object_cutout_refs(obj_props), [([], 'ResHalfA')])


class MultiSlotMaterialAndEmissionTests(unittest.TestCase):
    """Verify multi-slot resolution, emission activation, and state refinement."""

    def test_emissive_slot_resolves_from_scale_prop_and_activates_emission(
        self,
    ) -> None:
        # Official weapon/character donor materials often omit `eiem_texture._EmissionMap`
        # while retaining `eiem_texture_scale._EmissionMap` and `_UseEmission=0`.
        mat = {
            'eiem_texture._BaseMap': 'base.dds',
            'eiem_texture_scale._EmissionMap': '1,1',
            'eiem_float._UseEmission': '0',
            'eiem_keyword._NORMALMAP': '1',
            'eiem_value4._EmissionColor': '0,0,0,1',
        }
        prop, warn = resolve_material_slot_for_kind(
            'Emissive', mat, Path('glow.dds')
        )
        self.assertEqual(prop, '_EmissionMap')
        self.assertIsNone(warn)

        activate_material_emission(mat)
        self.assertEqual(mat['eiem_float._UseEmission'], '1')
        self.assertEqual(mat['eiem_keyword._EMISSION'], '1')
        self.assertEqual(mat['eiem_value4._EmissionColor'], '1,1,1,1')

    def test_black_vanilla_emissive_dump_is_ignored_while_nonblack_binds(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tex_dir = root / 'Textures'
            tex_dir.mkdir()
            black_dds = tex_dir / 'c=0 f=BC7 t=38ca4c71.dds'
            glow_dds = tex_dir / 'c=0 f=BC7 t=d581b19d.dds'
            black_dds.write_bytes(
                rgba8_unorm_dds(np.zeros((4, 4, 4), dtype=np.uint8), srgb=True)
            )
            glow_px = np.zeros((4, 4, 4), dtype=np.uint8)
            glow_px[..., 0] = 200
            glow_px[..., 3] = 255
            glow_dds.write_bytes(rgba8_unorm_dds(glow_px, srgb=True))

            self.assertFalse(emissive_texture_is_nonblack(black_dds))
            self.assertTrue(emissive_texture_is_nonblack(glow_dds))

            donor = {
                'eiem_texture._BaseMap': 'textures/base.png',
                'eiem_texture_scale._EmissionMap': '1,1',
                'eiem_float._UseEmission': '0',
            }
            spec_black, _ = material_texture_overrides(
                {
                    'textures': {
                        'Emissive': {'path': f'Textures/{black_dds.name}'}
                    }
                },
                donor,
                root,
                root / 'out',
            )
            self.assertNotIn('_EmissionMap', spec_black)

            spec_glow, _ = material_texture_overrides(
                {
                    'textures': {
                        'Emissive': {'path': f'Textures/{glow_dds.name}'}
                    }
                },
                donor,
                root,
                root / 'out',
            )
            self.assertIn('_EmissionMap', spec_glow)

    def _normal_map_case(self, names: list[str], referenced: str):
        """A donor with a bump slot and ``names`` next to one another on disk."""
        with tempfile.TemporaryDirectory() as tmp:
            tex_dir = Path(tmp) / 'Textures'
            tex_dir.mkdir()
            for name in names:
                (tex_dir / name).write_bytes(
                    rgba8_unorm_dds(np.zeros((4, 4, 4), dtype=np.uint8), srgb=False)
                )
            donor = {'eiem_texture._BumpMap': 'textures/bump.png'}

            def overrides():
                return material_texture_overrides(
                    {'textures': {'NormalMap': {'path': f'Textures/{referenced}'}}},
                    donor,
                    Path(tmp),
                    Path(tmp) / 'out',
                )

            if not (tex_dir / referenced).is_file():
                return overrides()
            # A case-insensitive volume aliases the requested name and cannot
            # store both siblings. Model only this directory as case-sensitive.
            class CaseSensitivePath(type(tex_dir)):
                def resolve(self, strict=False):
                    return self if self.parent == tex_dir else super().resolve(strict=strict)

                def is_file(self, **kwargs):
                    return self.name in names if self.parent == tex_dir else super().is_file(**kwargs)

                def iterdir(self):
                    return (self / name for name in names) if self == tex_dir else super().iterdir()

            with (mock.patch('studio.pipeline.blender.export.textures.Path', CaseSensitivePath),
                  mock.patch('studio.pipeline.efmi.dds_files.Path', CaseSensitivePath)):
                return overrides()

    def test_a_texture_whose_name_differs_only_in_case_is_used(self) -> None:
        # The INI spells the file `_n.dds`, the disk has `_N.dds`: one name
        # folds to the INI's, so the texture is bound and the guess is named.
        spec, warnings = self._normal_map_case(['hair_N.dds'], 'hair_n.dds')
        self.assertEqual([Path(path).name for path in spec.values()], ['hair_N.dds'])
        self.assertEqual(warnings, [
            'NormalMap: no file named hair_n.dds; using hair_N.dds '
            '(differs only in letter case)'
        ])

    def test_two_names_that_differ_only_in_case_keep_the_texture_missing(self) -> None:
        # Both `hair_n.dds` and `hair_N.dds` fold to what the INI names; which
        # one is meant cannot be known, so the binding stays missing.
        spec, warnings = self._normal_map_case(
            ['hair_n.dds', 'hair_N.dds'], 'HAIR_n.dds'
        )
        self.assertEqual(spec, {})
        self.assertEqual(len(warnings), 1)
        self.assertTrue(warnings[0].startswith('NormalMap: missing texture file '))
        self.assertTrue(warnings[0].endswith('HAIR_n.dds'))

    def test_a_texture_that_is_missing_keeps_its_missing_warning(self) -> None:
        spec, warnings = self._normal_map_case(['other.dds'], 'hair_n.dds')
        self.assertEqual(spec, {})
        self.assertEqual(len(warnings), 1)
        self.assertTrue(warnings[0].startswith('NormalMap: missing texture file '))

    def test_2d_highlight_map_never_clobbers_1d_spec_ramp_lut(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            hl_2d = root / 'hl_2d.dds'
            hl_1d = root / 'hl_1d.dds'
            hl_2d.write_bytes(
                rgba8_unorm_dds(np.zeros((64, 64, 4), dtype=np.uint8))
            )
            hl_1d.write_bytes(
                rgba8_unorm_dds(np.zeros((4, 128, 4), dtype=np.uint8))
            )
            cloth_mat = {'eiem_texture._SpecRampMap': 'lut.png'}
            face_mat = {'eiem_texture._HighlightMap': 'face_hl.png'}

            prop_cloth, warn_cloth = resolve_material_slot_for_kind(
                'HighLightMap', cloth_mat, hl_2d
            )
            self.assertIsNone(prop_cloth)
            self.assertIsNotNone(warn_cloth)

            prop_ramp, warn_ramp = resolve_material_slot_for_kind(
                'HighLightMap', cloth_mat, hl_1d
            )
            self.assertEqual(prop_ramp, '_SpecRampMap')
            self.assertIsNone(warn_ramp)

            prop_face, warn_face = resolve_material_slot_for_kind(
                'HighLightMap', face_mat, hl_2d
            )
            self.assertEqual(prop_face, '_HighlightMap')
            self.assertIsNone(warn_face)

    def test_emotion_map_slot_filters_by_material_declaration(self) -> None:
        face_mat = {
            'eiem_texture._BaseMap': 'face_d.png',
            'eiem_texture._EmotionMap': 'emotion.png',
        }
        iris_mat = {'eiem_texture._BaseMap': 'iris_d.png'}
        fake_path = Path('Components-6-9 t=2a79e0a2 BC7-sRGB.dds')

        prop_face, warn_face = resolve_material_slot_for_kind(
            'EmotionMap', face_mat, fake_path
        )
        self.assertEqual(prop_face, '_EmotionMap')
        self.assertIsNone(warn_face)

        prop_iris, warn_iris = resolve_material_slot_for_kind(
            'EmotionMap', iris_mat, fake_path
        )
        self.assertIsNone(prop_iris)
        self.assertIsNone(warn_iris)

        prop_decal, warn_decal = resolve_material_slot_for_kind(
            'DecalOverlay', face_mat, fake_path
        )
        self.assertIsNone(prop_decal)
        self.assertIsNone(warn_decal)

    def test_empty_string_slot_reset_disables_emission_and_reverts_donor_texture(
        self,
    ) -> None:
        raw_arms = {
            '$glowToggle == 0': {'Emissive': 'Resource_TextureA'},
            '$glowToggle == 1': {'Emissive': ''},
        }
        arms = _normalize_color_binding_arms(raw_arms)
        self.assertEqual(
            arms,
            [
                ('$glowToggle == 0', {'Emissive': 'Resource_TextureA'}),
                ('$glowToggle == 1', {'Emissive': ''}),
            ],
        )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            glow_dds = root / 'glow.dds'
            glow_px = np.zeros((4, 4, 4), dtype=np.uint8)
            glow_px[..., 1] = 220
            glow_px[..., 3] = 255
            glow_dds.write_bytes(rgba8_unorm_dds(glow_px, srgb=True))

            # Case A: donor originally had vanilla emission active (`M_actor_aglina_cloth_01`).
            clone_with_donor_em = {
                'eiem_texture._BaseMap': 'cloth_d.dds',
                'eiem_texture._EmissionMap': 'vanilla_cloth_e.png',
                'eiem_texture_scale._EmissionMap': '1,1',
                'eiem_float._UseEmission': '1',
                'eiem_keyword._EMISSION': '1',
                'eiem_value4._EmissionColor': '0,1.2,1.0,1',
            }
            snapshot_material_donor_state(clone_with_donor_em)
            apply_material_slot_overrides(
                clone_with_donor_em, {'_EmissionMap': str(glow_dds)}
            )
            self.assertEqual(
                clone_with_donor_em['eiem_texture._EmissionMap'],
                str(glow_dds),
            )
            self.assertEqual(clone_with_donor_em['eiem_float._UseEmission'], '1')

            variant_off = dict(clone_with_donor_em)
            apply_material_slot_overrides(variant_off, {'_EmissionMap': ''})
            self.assertEqual(
                variant_off['eiem_texture._EmissionMap'], 'vanilla_cloth_e.png'
            )
            self.assertEqual(variant_off['eiem_float._UseEmission'], '0')
            self.assertEqual(variant_off['eiem_keyword._EMISSION'], '0')

            # Case B: donor originally had no `_EmissionMap` and `_UseEmission == 0`.
            clone_no_donor_em = {
                'eiem_texture._BaseMap': 'body_d.dds',
                'eiem_texture_scale._EmissionMap': '1,1',
                'eiem_float._UseEmission': '0',
                'eiem_keyword._NORMALMAP': '1',
            }
            snapshot_material_donor_state(clone_no_donor_em)
            apply_material_slot_overrides(
                clone_no_donor_em, {'_EmissionMap': str(glow_dds)}
            )
            self.assertIn('eiem_texture._EmissionMap', clone_no_donor_em)
            self.assertEqual(clone_no_donor_em['eiem_float._UseEmission'], '1')

            variant_off_b = dict(clone_no_donor_em)
            apply_material_slot_overrides(variant_off_b, {'_EmissionMap': ''})
            self.assertNotIn('eiem_texture._EmissionMap', variant_off_b)
            self.assertEqual(variant_off_b['eiem_float._UseEmission'], '0')
            self.assertEqual(variant_off_b['eiem_keyword._EMISSION'], '0')
            self.assertNotIn('eiem_value4._EmissionColor', variant_off_b)

    def test_texture_scale_without_any_texture_binding_is_not_a_slot(self) -> None:
        mat = {
            'eiem_texture_scale._BaseMap': '1,1',
            'eiem_texture_offset._BaseMap': '0,0',
        }
        prop, warn = resolve_material_slot_for_kind('Diffuse', mat, Path('custom.dds'))
        self.assertIsNone(prop)
        self.assertIn('no _BaseMap', warn)

    def test_normal_override_enables_bump_mapping(self) -> None:
        mat = {
            'eiem_texture._BaseMap': 'body_d.dds',
            'eiem_texture_scale._BumpMap': '1,1',
            'eiem_float._UseBumpMap': '0',
        }
        apply_material_slot_overrides(mat, {'_BumpMap': 'custom_body_n.dds'})
        self.assertEqual(mat['eiem_texture._BumpMap'], 'custom_body_n.dds')
        self.assertEqual(mat['eiem_float._UseBumpMap'], '1')

    def test_texture_dimensions_reads_dds_png_and_jpeg_sof(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dds_path = root / 'sample.dds'
            dds_path.write_bytes(
                rgba8_unorm_dds(np.zeros((24, 48, 4), dtype=np.uint8))
            )
            self.assertEqual(_texture_dimensions(dds_path), (48, 24))

            png_path = root / 'sample.png'
            png_path.write_bytes(
                b'\x89PNG\r\n\x1a\n'
                + struct.pack('>I4sII5B', 13, b'IHDR', 64, 32, 8, 6, 0, 0, 0)
                + b'\x00\x00\x00\x00'
            )
            self.assertEqual(_texture_dimensions(png_path), (64, 32))

            # Multi-segment JPEG: SOI + APP0 + DHT (`0xFFC4`, NOT SOF!) + SOF0 (`0xFFC0`, 320x180) + EOI.
            jpg_path = root / 'sample.jpg'
            app0 = b'\xff\xe0' + struct.pack('>H', 16) + b'JFIF\x00' + (b'\x00' * 9)
            dht = b'\xff\xc4' + struct.pack('>H', 6) + b'\x00\x01\x02\x03'
            sof0 = (
                b'\xff\xff\xc0'
                + struct.pack('>HBHHB', 11, 8, 180, 320, 1)
                + b'\x01\x11\x00'
            )
            jpg_path.write_bytes(b'\xff\xd8' + app0 + dht + sof0 + b'\xff\xd9')
            self.assertEqual(_texture_dimensions(jpg_path), (320, 180))

    def test_ttl_alpha_above_one_preserves_presaturation_multiplier(
        self,
    ) -> None:
        # Verify EFMITTL `saturate(mask_channel * opacity)` with `opacity > 1.0`
        # (`2.333` vs `1.333` on `R = 77` sheer fabric and `R = 255` opaque lace).
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base_px = np.full((2, 2, 4), 200, dtype=np.uint8)
            base_dds = root / 'base.dds'
            base_dds.write_bytes(rgba8_unorm_dds(base_px, srgb=True))

            mask_px = np.zeros((2, 2, 4), dtype=np.uint8)
            mask_px[0, :, 0] = 77   # ~0.302 sheer fabric
            mask_px[1, :, 0] = 255  # 1.000 opaque lace
            mask_px[..., 3] = 255
            mask_dds = root / 'mask.dds'
            mask_dds.write_bytes(rgba8_unorm_dds(mask_px, srgb=False))

            op_high = max(
                0.0,
                float(
                    eval_scalar_expression(
                        '$stocking_opacity / 0.3', {'$stocking_opacity': 0.7}
                    )
                    or 0.0
                ),
            )
            op_low = max(
                0.0,
                float(
                    eval_scalar_expression(
                        '$stocking_opacity / 0.3', {'$stocking_opacity': 0.4}
                    )
                    or 0.0
                ),
            )
            self.assertGreater(op_high, 2.3)
            self.assertGreater(op_low, 1.3)

            baked_high = bake_ttl_diffuse(
                base_dds, mask_dds, 0, op_high, root / 'cache',
                compress_bc7=False,
            )
            baked_low = bake_ttl_diffuse(
                base_dds, mask_dds, 0, op_low, root / 'cache',
                compress_bc7=False,
            )
            self.assertNotEqual(baked_high, baked_low)

            dec_high = _decode_rgba(baked_high)
            dec_low = _decode_rgba(baked_low)
            assert dec_high is not None and dec_low is not None
            self.assertEqual(int(dec_high[0, 0, 3]), round(77 * op_high))
            self.assertEqual(int(dec_low[0, 0, 3]), round(77 * op_low))
            self.assertEqual(int(dec_high[1, 0, 3]), 255)
            self.assertEqual(int(dec_low[1, 0, 3]), 255)

    def test_state_refinement_handles_compound_and_partial_colour_variants(
        self,
    ) -> None:
        domains = {'$color': [0, 1], '$glow': [0, 1]}
        raw = {
            '$color == 1': {'Diffuse': 'ResCol1', 'LightMap': 'ResLight1'},
            '$glow == 0': {'Emissive': 'ResGlow'},
        }
        arms = _normalize_color_binding_arms(raw)
        part = _refine_state_partition(
            [{}], arms, domains, {}, set(), {}, set(), {}
        )
        by_state: dict[tuple[int, int], dict[str, str]] = {}
        for boxes, slot_map in part:
            for st in _expand_boxes_to_states(boxes, domains):
                key = (dict(st)['$color'], dict(st)['$glow'])
                self.assertNotIn(key, by_state)
                by_state[key] = slot_map
        self.assertEqual(
            by_state,
            {
                (0, 0): {'Emissive': 'ResGlow'},
                (0, 1): {},
                (1, 0): {
                    'Diffuse': 'ResCol1',
                    'LightMap': 'ResLight1',
                    'Emissive': 'ResGlow',
                },
                (1, 1): {'Diffuse': 'ResCol1', 'LightMap': 'ResLight1'},
            },
        )

        class DummyObj(dict):
            name = 'part'

        obj = DummyObj(
            efmi_colour_conditions_json=json.dumps(
                {'$color': [0, 1], '$glow': 0}
            ),
        )
        membership = object_switch_membership(
            obj, {'part': [('$color', 1)]}, use_colors=True
        )
        self.assertEqual(membership, {'$color': (1,), '$glow': (0,)})


    def test_redundant_colour_complements_keep_repeated_texture_values(self) -> None:
        domains = {'$F': list(range(8))}
        raw = {
            '$F == 0': {'Diffuse': 'ResF1'},
            '!($F == 0)': {'Diffuse': ''},
            '$F == 1': {'Diffuse': 'ResF2'},
            '!($F == 1)': {'Diffuse': ''},
            '$F == 2': {'Diffuse': 'ResF3'},
            '!($F == 2)': {'Diffuse': ''},
            '$F == 3': {'Diffuse': 'ResF4'},
            '!($F == 3)': {'Diffuse': ''},
            '$F == 4': {'Diffuse': 'ResF1'},
            '!($F == 4)': {'Diffuse': ''},
            '$F == 5': {'Diffuse': 'ResF2'},
            '!($F == 5)': {'Diffuse': ''},
            '$F == 6': {'Diffuse': 'ResF3'},
            '!($F == 6)': {'Diffuse': ''},
            '$F == 7': {'Diffuse': 'ResF4'},
            '!($F == 7)': {'Diffuse': 'ResF3'},
        }
        arms = _prune_redundant_color_complements(
            _normalize_color_binding_arms(raw), domains
        )
        self.assertEqual(len(arms), 8)
        part = _refine_state_partition(
            [{}], arms, domains, {'$F': 6}, set(), {}, set(), {}
        )
        by_state: dict[int, dict[str, str]] = {}
        for boxes, slot_map in part:
            for st in _expand_boxes_to_states(boxes, domains):
                by_state[int(dict(st)['$F'])] = slot_map
        self.assertEqual(
            {value: cell.get('Diffuse') for value, cell in by_state.items()},
            {
                0: 'ResF1',
                1: 'ResF2',
                2: 'ResF3',
                3: 'ResF4',
                4: 'ResF1',
                5: 'ResF2',
                6: 'ResF3',
                7: 'ResF4',
            },
        )

    def test_incomplete_coverage_keeps_the_complement_arm(self) -> None:
        domains = {'$color': [0, 1]}
        raw = {
            '$color == 0': {'Diffuse': 'ResA'},
            '!($color == 0)': {'Diffuse': 'ResB'},
        }
        arms = _prune_redundant_color_complements(
            _normalize_color_binding_arms(raw), domains
        )
        self.assertEqual(len(arms), 2)


    def test_uncovered_colour_states_reset_when_default_is_an_arm(self) -> None:
        domains = {'$F': list(range(8))}
        arms = [
            ('$F == 4', {'Diffuse': 'ResY2'}),
            ('$F == 5', {'Diffuse': 'ResY2'}),
            ('$F == 6', {'Diffuse': 'ResY2'}),
            ('$F == 7', {'Diffuse': 'ResY2'}),
        ]
        part = _refine_state_partition(
            [{}], arms, domains, {'$F': 6}, set(), {}, set(), {}
        )
        cells = [(box, cell) for boxes, cell in part for box in boxes]
        cells = _reset_uncovered_color_cells(cells, arms, {'$F': 6})
        by_state: dict[int, dict[str, str]] = {}
        for box, cell in cells:
            for st in _expand_boxes_to_states([box], domains):
                by_state[int(dict(st)['$F'])] = cell
        self.assertEqual(by_state[0], {'Diffuse': ''})
        self.assertEqual(by_state[3], {'Diffuse': ''})
        self.assertEqual(by_state[4], {'Diffuse': 'ResY2'})
        self.assertEqual(by_state[7], {'Diffuse': 'ResY2'})

    def test_uncovered_colour_states_keep_the_base_when_default_has_no_arm(self) -> None:
        domains = {'$color': [0, 1, 2]}
        arms = [('$color == 1', {'Diffuse': 'ResAlt'})]
        part = _refine_state_partition(
            [{}], arms, domains, {'$color': 0}, set(), {}, set(), {}
        )
        cells = [(box, cell) for boxes, cell in part for box in boxes]
        cells = _reset_uncovered_color_cells(cells, arms, {'$color': 0})
        by_state: dict[int, dict[str, str]] = {}
        for box, cell in cells:
            for st in _expand_boxes_to_states([box], domains):
                by_state[int(dict(st)['$color'])] = cell
        self.assertEqual(by_state[1], {'Diffuse': 'ResAlt'})
        self.assertEqual(by_state[0], {})
        self.assertEqual(by_state[2], {})

    def test_empty_complements_are_dropped_but_textured_ones_are_kept(self) -> None:
        arms = _normalize_color_binding_arms({
            '$F == 4': {'Diffuse': 'ResY2'},
            '!($F == 4)': {'Diffuse': ''},
        })
        pruned = _prune_redundant_color_complements(
            arms, {'$F': [0, 1, 2, 3, 4]}
        )
        self.assertEqual(pruned, [('$F == 4', {'Diffuse': 'ResY2'})])
        kept = _prune_redundant_color_complements(
            _normalize_color_binding_arms({
                '$color == 0': {'Diffuse': 'ResA'},
                '!($color == 0)': {'Diffuse': 'ResB'},
            }),
            {'$color': [0, 1]},
        )
        self.assertEqual(len(kept), 2)


class DrawTextureMergeTests(unittest.TestCase):
    """What a draw's merged material textures are: the parser's bindings over
    the component's, with vanilla dumps and staged slot copies left out."""

    @staticmethod
    def _parsed(*names: str):
        return SimpleNamespace(resources={
            name: ResourceDef(name=name, filename=f'{name}.dds') for name in names
        })

    @staticmethod
    def _draw(**texture_refs: str):
        return SimpleNamespace(texture_refs=dict(texture_refs))

    def test_texture_named_after_its_slot_is_kept(self) -> None:
        # ``ResourceTexture_ps-t13_Body_D`` is the body diffuse a mod extracted
        # from ps-t13; the slot number in its name is not a staging marker.
        parsed = self._parsed('ResourceTexture_ps-t13_Body_D')
        merged = resolve_draw_texture_overrides(
            self._draw(Diffuse='ResourceTexture_ps-t13_Body_D'), {}, parsed,
        )
        self.assertEqual(
            merged, {'Diffuse': {
                'resource': 'ResourceTexture_ps-t13_Body_D',
                'path': 'ResourceTexture_ps-t13_Body_D.dds',
            }},
        )

    def test_staged_slot_copy_never_reaches_the_material(self) -> None:
        # The mod parks ps-t0 in ``*Backup*`` while it borrows the slot; the
        # draw binds the staging copy, the component the clean texture.
        parsed = self._parsed('ResourceDressBackupDiffuse', 'Resource_Dress_D')
        merged = resolve_draw_texture_overrides(
            self._draw(Diffuse='ResourceDressBackupDiffuse'),
            {'Diffuse': 'Resource_Dress_D'}, parsed,
        )
        self.assertEqual(merged['Diffuse']['resource'], 'Resource_Dress_D')

    def test_draw_texture_survives_a_staged_component_fallback(self) -> None:
        parsed = self._parsed('ResourceSlotEntryBodyD', 'Resource_Body_D')
        merged = resolve_draw_texture_overrides(
            self._draw(Diffuse='Resource_Body_D'),
            {'Diffuse': 'ResourceSlotEntryBodyD'}, parsed,
        )
        self.assertEqual(merged['Diffuse']['resource'], 'Resource_Body_D')


class ShapeBindingsAndCompilerTests(unittest.TestCase):
    """Verify shape control specs (`max_value > 1.0`) and Format-3 `[Binding*]` emission."""

    def test_extract_shape_control_specs_sentinel_scale_and_switch_driver(
        self,
    ) -> None:
        parsed = SimpleNamespace(
            defaults={
                '$morph_big_weight': -9999,
                '$Freq_Morph_Big': 0.65,
                '$jacket_mode': 0,
            },
            key_swaps={
                '$jacket_mode': {'key': 'VK_F1', 'values': [0, 1, 2]},
            },
            all_sections=[
                IniSection(
                    name='CommandListWatchSlider',
                    lines=[
                        'if $morph_big_weight == -9999',
                        '$morph_big_weight = $Freq_Morph_Big',
                        'endif',
                        '$morph_big_weight = $watchSelectedValue * 2',
                        'post $Freq_Morph_Big = $morph_big_weight',
                    ],
                ),
                IniSection(
                    name='Present',
                    lines=[
                        'if $jacket_mode == 0',
                        '$anti_clip_weight = 0',
                        'elif $jacket_mode == 1',
                        '$anti_clip_weight = 1',
                        'else',
                        '$anti_clip_weight = 0.5',
                        'endif',
                        'post $Freq_Anti_Clip = $anti_clip_weight',
                    ],
                ),
            ],
        )
        specs = extract_shape_control_specs(parsed)
        self.assertAlmostEqual(specs['Freq_Morph_Big']['max_value'], 2.0)
        self.assertAlmostEqual(specs['Freq_Morph_Big']['default_value'], 0.65)
        self.assertEqual(specs['Freq_Anti_Clip']['driver_var'], '$jacket_mode')
        self.assertEqual(
            specs['Freq_Anti_Clip']['driver_values'],
            {'0': 0.0, '1': 1.0, '2': 0.5},
        )
        self.assertEqual(
            build_switch_driven_value_expr(
                '$switch_abc', {0: 0.0, 1: 1.0, 2: 0.5}
            ),
            '($switch_abc == 1) + (($switch_abc == 2) * 0.5)',
        )

    def test_bind_switch_driven_shapes_in_ini_compiles_with_upstream_format3(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pkg = Path(tmp)
            (pkg / 'meshes').mkdir()
            mesh_file = pkg / 'meshes' / 'body.effres'
            mesh_file.write_bytes(b'stub')
            ini_path = pkg / 'mod.ini'
            ini_path.write_text(
                '[Mod]\n'
                'format=3\n'
                'id=test_pkg\n'
                'controls=ini\n'
                'key_switch_enabled=1\n\n'
                '[Constants]\n'
                'persist $switch_1111111111111111=0\n\n'
                '[KeySwitch0]\n'
                'label=Jacket\n'
                'key=CTRL+SHIFT+1\n'
                'type=cycle\n'
                '$switch_1111111111111111=0,1\n\n'
                '[MeshBody]\n'
                'path=meshes/body.effres\n\n'
                '[PartBody]\n'
                'mesh=MeshBody\n'
                'visible=1\n',
                encoding='utf-8',
            )
            reports = bind_switch_driven_shapes_in_ini(
                pkg,
                {
                    'No_Suit': {
                        'variable': 'Freq_No_Suit',
                        'driver_var': '$jacket_mode',
                        'driver_values': {'0': 0.0, '1': 1.0},
                    }
                },
                [
                    {
                        'variable': '$jacket_mode',
                        'label': 'Jacket',
                        'values': [0, 1],
                    }
                ],
                lambda _p: {'blend_channels': [('No_Suit', 0, 0, 1)]},
            )
            self.assertEqual(len(reports), 1)
            text = ini_path.read_text(encoding='utf-8')
            self.assertIn('[ParameterEfmiDriven_Freq_No_Suit]', text)
            self.assertIn('[BindingEfmiDriven0]', text)
            self.assertIn('target=shape.weight', text)
            self.assertIn('value=$efmi_driven_freq_no_suit', text)

            # Verify directly against installed EFF_Blender `author_format3` +
            # `eff_author_assets.dll` when present on the machine.
            addon_root = Path(
                r'C:\Users\26537\AppData\Roaming\Blender Foundation\Blender\5.2\scripts\addons\EFF_Blender'
            )
            if (addon_root / 'nativepack' / 'control_program.py').is_file():
                import sys

                if str(addon_root) not in sys.path:
                    sys.path.insert(0, str(addon_root))
                from nativepack import author_format3
                from nativepack import control_program

                tools_dir = DependencyResolver(
                    data_root(),
                    interactive=False,
                    assume_yes=False,
                    allow_download=False,
                ).find_eff_native_tools()
                candidates = []
                if tools_dir is not None:
                    candidates.append(
                        Path(tools_dir) / 'nativepack' / 'eff_author_assets.dll'
                    )
                candidates.extend([
                    data_root()
                    / 'dependencies' / 'eff-native-tools' / 'nativepack' / 'eff_author_assets.dll',
                    addon_root.parent.parent / 'EFF_NativeTools' / 'eff_author_assets.dll',
                ])
                dll = next((p for p in candidates if p.is_file()), None)
                if dll is not None:
                    described = control_program.describe(text, library=dll)
                    params = {
                        p['variable']: p for p in described.get('parameters', ())
                    }
                    self.assertTrue(
                        params['$efmi_driven_freq_no_suit']['computed']
                    )
                    self.assertEqual(len(described['bindings']), 1)
                    self.assertEqual(
                        described['bindings'][0]['channel'], 'No_Suit'
                    )
                    cp = configparser.ConfigParser(
                        interpolation=None, delimiters=('=',), strict=False
                    )
                    cp.optionxform = str  # type: ignore[assignment]
                    cp.read(ini_path, encoding='utf-8-sig')
                    controls = author_format3.read_controls_ini(
                        pkg, cp, native_library=dll
                    )
                    self.assertEqual(
                        controls['parts']['PartBody']['shapes']['No_Suit'],
                        '$binding_BindingEfmiDriven0',
                    )


class StaticWeaponAndComponentIsolationTests(unittest.TestCase):
    """Verify static 0-armature decoding, texture isolation, and target helpers."""

    def test_genuine_component_texture_refs_blocks_single_draw_bleed(self) -> None:
        comp = SimpleNamespace(
            texture_refs={'Diffuse': 'ResourceBodySkin'},
            draws=[
                SimpleNamespace(texture_refs={'Diffuse': 'ResourceBodySkin'}),
                SimpleNamespace(texture_refs={}),
            ],
        )
        parsed = SimpleNamespace(
            all_sections=[
                IniSection(
                    name='CommandListDrawBody',
                    lines=['ps-t0 = ResourceBodySkin'],
                ),
            ]
        )
        self.assertEqual(genuine_component_texture_refs(comp, parsed), {})

        # Genuine hash-based `[TextureOverride_Texture*]` is preserved.
        parsed_genuine = SimpleNamespace(
            all_sections=[
                IniSection(
                    name='TextureOverride_BodyDiffuse',
                    kv={'hash': '1234abcd'},
                    lines=['this = ref ResourceBodySkin'],
                ),
            ]
        )
        self.assertEqual(
            genuine_component_texture_refs(comp, parsed_genuine),
            {'Diffuse': 'ResourceBodySkin'},
        )

    def test_static_zero_bone_buffers_and_emissive_overlay_coalescing(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ib_file = root / 'ib.buf'
            vb0_file = root / 'vb0.buf'
            vb1_file = root / 'vb1.buf'
            ib_file.write_bytes(struct.pack('<3H', 0, 1, 2))
            verts = [
                (0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 1.0, 0.0, 0.0, 1.0),
                (1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 1.0, 0.0, 0.0, 1.0),
                (0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 1.0, 0.0, 0.0, 1.0),
            ]
            vb0_file.write_bytes(b''.join(struct.pack('<10f', *v) for v in verts))
            vb1_file.write_bytes(
                b''.join(struct.pack('<2f', 0.25, 0.75) for _ in range(3))
            )

            parsed = SimpleNamespace(
                defaults={'$bones_count': 0},
                dynamic_variables=set(),
                resources={
                    'ResIB': ResourceDef(
                        name='ResIB',
                        filename='ib.buf',
                        format='DXGI_FORMAT_R16_UINT',
                        stride=6,
                    ),
                    'ResVB0': ResourceDef(
                        name='ResVB0', filename='vb0.buf', stride=40
                    ),
                    'ResVB1': ResourceDef(
                        name='ResVB1', filename='vb1.buf', stride=8
                    ),
                },
                all_sections=[
                    IniSection(
                        name='CustomShader_WeaponEmissive',
                        lines=['ps-t62 = ref ResGlow'],
                    )
                ],
            )
            comp = SimpleNamespace(
                component_id=0,
                resources={
                    'ib': 'ResIB',
                    'vb0': 'ResVB0',
                    'vb1': 'ResVB1',
                    'vb2': 'ResVB0',
                },
                draws=[
                    SimpleNamespace(
                        first=0,
                        count=3,
                        mesh_name='Component0',
                        conditions=[],
                        resources={},
                        texture_refs={'Diffuse': 'ResDiff'},
                    ),
                    SimpleNamespace(
                        first=0,
                        count=3,
                        mesh_name='CustomShader_WeaponEmissive',
                        conditions=[],
                        resources={},
                        texture_refs={},
                    ),
                ],
            )
            eff_res = effective_draw_resources(root, parsed, comp, comp.draws[0])
            self.assertNotIn('vb2', eff_res)
            decoded = load_draw_buffers_safe(root, parsed, eff_res)
            self.assertEqual(decoded['blend_mode'], 'static')
            self.assertEqual(len(decoded['positions']), 3)

            kept, extra_emissive = coalesce_emissive_overlay_draws(comp, parsed)
            self.assertEqual(len(kept), 1)
            self.assertEqual(extra_emissive, {0: {'Emissive': 'ResGlow'}})

    def test_zero_global_bones_count_does_not_drop_independent_component_skinning(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'ib.buf').write_bytes(struct.pack('<3H', 0, 1, 2))
            verts = [
                (0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 1.0, 0.0, 0.0, 1.0),
                (1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 1.0, 0.0, 0.0, 1.0),
                (0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 1.0, 0.0, 0.0, 1.0),
            ]
            (root / 'vb0.buf').write_bytes(
                b''.join(struct.pack('<10f', *v) for v in verts)
            )
            (root / 'vb1.buf').write_bytes(
                b''.join(struct.pack('<2f', 0.25, 0.75) for _ in range(3))
            )
            (root / 'vb2.buf').write_bytes(
                b''.join(
                    struct.pack('<4H4B', 65535, 0, 0, 0, 2, 0, 0, 0)
                    for _ in range(3)
                )
            )

            parsed = SimpleNamespace(
                defaults={'$bones_count': 0},
                dynamic_variables=set(),
                resources={
                    'ResIB': ResourceDef(
                        name='ResIB',
                        filename='ib.buf',
                        format='DXGI_FORMAT_R16_UINT',
                        stride=6,
                    ),
                    'ResVB0': ResourceDef(
                        name='ResVB0', filename='vb0.buf', stride=40
                    ),
                    'ResVB1': ResourceDef(
                        name='ResVB1', filename='vb1.buf', stride=8
                    ),
                    'ResVB2': ResourceDef(
                        name='ResVB2', filename='vb2.buf', stride=12
                    ),
                },
                all_sections=[],
            )
            comp = SimpleNamespace(
                component_id=3,
                resources={
                    'ib': 'ResIB',
                    'vb0': 'ResVB0',
                    'vb1': 'ResVB1',
                    'vb2': 'ResVB2',
                },
                draws=[
                    SimpleNamespace(
                        first=0,
                        count=3,
                        mesh_name='Component3',
                        conditions=[],
                        resources={},
                        texture_refs={},
                    )
                ],
            )

            eff_res = effective_draw_resources(root, parsed, comp, comp.draws[0])
            self.assertEqual(eff_res.get('vb2'), 'ResVB2')
            decoded = load_draw_buffers_safe(root, parsed, eff_res)
            self.assertEqual(decoded['blend_mode'], 'u16norm4+u8index4')
            self.assertEqual(decoded['weights'].shape, (3, 4))
            self.assertTrue(np.all(decoded['weights'][:, 0] == 1.0))
            self.assertTrue(np.all(decoded['blend_indices'][:, 0] == 2))

    def test_runtime_copy_resource_falls_back_to_file_backed_source(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'ib.buf').write_bytes(struct.pack('<3H', 0, 1, 2))
            parsed = SimpleNamespace(
                defaults={},
                resources={
                    'ResIB': ResourceDef(
                        name='ResIB',
                        filename='ib.buf',
                        format='DXGI_FORMAT_R16_UINT',
                        stride=6,
                    ),
                    'ResRuntimeBlend': ResourceDef(
                        name='ResRuntimeBlend', stride=16, type='RWBuffer'
                    ),
                    'ResSourceBlend': ResourceDef(
                        name='ResSourceBlend', filename='blend.buf', stride=16
                    ),
                },
                all_sections=[
                    IniSection(
                        name='CommandList_Draw_Component5',
                        lines=['ResRuntimeBlend = copy ResSourceBlend'],
                    )
                ],
            )
            comp = SimpleNamespace(
                component_id=5,
                resources={'ib': 'ResIB', 'vb2': 'ResRuntimeBlend'},
                draws=[
                    SimpleNamespace(
                        first=0,
                        count=3,
                        resources={},
                    )
                ],
            )

            eff_res = effective_draw_resources(root, parsed, comp, comp.draws[0])
            self.assertEqual(eff_res['vb2'], 'ResSourceBlend')
            self.assertEqual(eff_res['ib'], 'ResIB')

    def test_zero_armature_sanitize_and_hidden_target_deduplication(self) -> None:
        groups = [SimpleNamespace(name='vg_0')]

        class DummyVertexGroups(list):
            pass

        vgs = DummyVertexGroups(groups)
        obj = SimpleNamespace(name='static_wpn', vertex_groups=vgs)
        reports = sanitize_vertex_groups([obj], None, {})
        self.assertEqual(len(obj.vertex_groups), 0)
        self.assertEqual(reports[0]['removed_groups'], ['vg_0'])

        off_sight = SimpleNamespace(name='S_wpn_02_lod0', hide_render=False)
        off_multi = SimpleNamespace(name='S_chr_body_lod0', hide_render=False)
        components = {
            0: {'mesh': 'S_chr_body_lod0.mesh', 'ib_skip_only': False},
            1: {'mesh': 'S_chr_body_lod0.mesh', 'ib_skip_only': False},
            1000: {'mesh': 'S_wpn_02_lod0.mesh', 'ib_skip_only': True},
        }
        lookup = {
            'S_wpn_02_lod0': off_sight,
            'S_chr_body_lod0': off_multi,
        }
        # Component 0 is reconstructed, Component 1 shares `S_chr_body_lod0` ->
        # `off_multi` must NOT be added to `hidden_targets`, while `off_sight` is!
        hidden = collect_hidden_targets(
            {0, 1, 1000}, {0}, components, set(), lambda tok: lookup[tok]
        )
        self.assertEqual(hidden, [off_sight])
        self.assertTrue(off_sight.hide_render)
        self.assertFalse(off_multi.hide_render)

    def test_cutout_applied_object_preserved_and_float_persist_extractors(
        self,
    ) -> None:
        class CutoutObj(dict):
            name = 'body_cut'
            hide_render = False
            data = SimpleNamespace(polygons=[1, 2])

        cut_obj = CutoutObj(efmi_cutout_applied=True)
        off = SimpleNamespace(name='body_lod0', data=cut_obj.data)
        kept, skipped = filter_unmodified_targets(
            [cut_obj],
            lambda o: o.name,
            lambda _t: off,
            {},
            {'body_cut': 1.0},
            {},
        )
        self.assertEqual(kept, [cut_obj])
        self.assertEqual(skipped, [])

        parsed = SimpleNamespace(
            persist_variables=set(),
            float_key_swaps={},
            key_swaps={},
            all_sections=[
                IniSection(
                    name='Constants',
                    lines=['global persist $flag_a = 1', 'global $temp_b = 0'],
                ),
                IniSection(
                    name='KeyOpacity',
                    kv={'key': 'VK_F2'},
                    lines=['$opacity_cycle = 1.0, 0.7, 0.4'],
                ),
            ],
        )
        self.assertEqual(extract_persist_variables(parsed), ['$flag_a'])
        self.assertEqual(
            extract_float_key_swaps(parsed),
            {'$opacity_cycle': [1.0, 0.7, 0.4]},
        )
        self.assertEqual(
            _infer_mesh_switch_label(
                {0: [{'efmi_mesh_name': '89abcdef-JacketCoat'}]}
            ),
            'JacketCoat',
        )

    def test_find_official_skips_conditional_passthrough_clones(self) -> None:
        class DummyObj(dict):
            def __init__(self, name: str, **props: object) -> None:
                super().__init__(props)
                self.name = name
                self.type = 'MESH'

        off = DummyObj('MeshS_actor_endminf_hair_01_lod0_9')
        ctex0 = DummyObj(
            'MeshS_actor_endminf_hair_01_lod0_9__ctex_0',
            efmi_conditional_passthrough=True,
        )
        ctex1 = DummyObj('MeshS_actor_endminf_hair_01_lod0_9__ctex_1')
        cvar1 = DummyObj(
            naming.colour_cell_name('MeshS_actor_endminf_hair_01_lod0_9', 1),
            efmi_conditional_passthrough=True,
        )
        fake_bpy = SimpleNamespace(
            data=SimpleNamespace(objects=[off, ctex0, ctex1, cvar1])
        )
        self.assertIs(
            _find_official(fake_bpy, 'S_actor_endminf_hair_01_lod0'),
            off,
        )

    def test_build_culled_blender_object_restores_mesh_bound_vertex_groups(
        self,
    ) -> None:
        # Simulate Blender 4.0+/5.2 where vertex_group_names live on Mesh
        # (`obj.data`), so assigning a fresh `new_me` clears `obj.vertex_groups`.
        class ForeachSeq:
            def __init__(self, flat: np.ndarray, *, length: int) -> None:
                self._flat = np.asarray(flat)
                self._len = length

            def __len__(self) -> int:
                return self._len

            def foreach_get(self, _attr: str, out: np.ndarray) -> None:
                out[:] = self._flat

            def foreach_set(self, _attr: str, val: np.ndarray) -> None:
                self._flat = np.asarray(val).copy()

        class DummyGroup:
            def __init__(self, index: int, name: str) -> None:
                self.index = index
                self.name = name
                self.assigned: list[tuple[list[int], float, str]] = []

            def add(self, v_ids: list[int], weight: float, mode: str) -> None:
                self.assigned.append((list(v_ids), float(weight), mode))

        class MeshBoundVGroups:
            def __init__(self, groups: list[DummyGroup] | None = None) -> None:
                self._groups = list(groups or [])

            def __iter__(self):
                return iter(self._groups)

            def __len__(self) -> int:
                return len(self._groups)

            def __bool__(self) -> bool:
                return bool(self._groups)

            def new(self, *, name: str) -> DummyGroup:
                grp = DummyGroup(len(self._groups), name)
                self._groups.append(grp)
                return grp

        class DummyMesh(dict):
            def __init__(self, name: str) -> None:
                super().__init__()
                self.name = name
                self.vgroups = MeshBoundVGroups()
                self.polygons = ForeachSeq(np.zeros(0, dtype=np.int32), length=0)
                self.vertices: list[SimpleNamespace] = []
                self.loops = ForeachSeq(np.zeros(0, dtype=np.int32), length=0)
                self.materials: list[object] = []
                self.uv_layers: list[object] = []
                self.attributes: dict[str, object] = {}
                self.corner_normals = ForeachSeq(
                    np.zeros(0, dtype=np.float32), length=0
                )
                self.shape_keys = None

            def from_pydata(
                self,
                verts: list[list[float]],
                _edges: list[object],
                faces: list[list[int]],
            ) -> None:
                self.vertices = [
                    SimpleNamespace(co=v, groups=[]) for v in verts
                ]
                self.polygons = ForeachSeq(
                    np.asarray(faces, dtype=np.int32).ravel(), length=len(faces)
                )
                self.loops = ForeachSeq(
                    np.zeros(len(faces) * 3, dtype=np.int32),
                    length=len(faces) * 3,
                )

            def validate(self, verbose: bool = False) -> None:
                del verbose

            def update(self) -> None:
                pass

        class SrcPolygons:
            def __len__(self) -> int:
                return 2

            def foreach_get(self, attr: str, out: np.ndarray) -> None:
                if attr == 'vertices':
                    out[:] = np.array([0, 1, 2, 1, 3, 2], dtype=np.int32)
                elif attr == 'loop_start':
                    out[:] = np.array([0, 3], dtype=np.int32)
                elif attr == 'material_index':
                    out[:] = np.array([0, 0], dtype=np.int32)

        class SrcVertices:
            def __init__(self) -> None:
                self._items = [
                    SimpleNamespace(
                        groups=[SimpleNamespace(group=0, weight=1.0)]
                    ),
                    SimpleNamespace(
                        groups=[
                            SimpleNamespace(group=0, weight=0.25),
                            SimpleNamespace(group=1, weight=0.75),
                        ]
                    ),
                    SimpleNamespace(
                        groups=[SimpleNamespace(group=1, weight=1.0)]
                    ),
                    SimpleNamespace(
                        groups=[SimpleNamespace(group=1, weight=1.0)]
                    ),
                ]

            def __len__(self) -> int:
                return 4

            def __getitem__(self, idx: int) -> SimpleNamespace:
                return self._items[idx]

            def foreach_get(self, _attr: str, out: np.ndarray) -> None:
                out[:] = np.zeros(12, dtype=np.float32)

        src_me = DummyMesh('src_me')
        src_me.vgroups = MeshBoundVGroups(
            [DummyGroup(0, 'Bip001_Spine'), DummyGroup(1, 'Bip001_Pelvis')]
        )
        src_me.polygons = SrcPolygons()  # type: ignore[assignment]
        src_me.vertices = SrcVertices()  # type: ignore[assignment]
        src_me.loops = [None] * 6  # type: ignore[assignment]

        linked: list[object] = []
        col = SimpleNamespace(
            objects=SimpleNamespace(link=lambda o: linked.append(o))
        )

        class DummyBlenderObj(dict):
            def __init__(self, name: str, data: DummyMesh) -> None:
                super().__init__()
                self.name = name
                self.data = data
                self.material_slots = []
                self.users_collection = [col]
                self.hide_render = False

            @property
            def vertex_groups(self) -> MeshBoundVGroups:
                return self.data.vgroups

            def copy(self) -> DummyBlenderObj:
                dup = DummyBlenderObj(self.name, self.data)
                dup.update(self)
                return dup

            def hide_set(self, _val: bool) -> None:
                pass

        src_obj = DummyBlenderObj('body_src', src_me)
        fake_bpy = SimpleNamespace(
            data=SimpleNamespace(meshes=SimpleNamespace(new=DummyMesh)),
            context=SimpleNamespace(scene=SimpleNamespace(collection=col)),
        )

        # Keep only triangle 1 (original vertices 1, 3, 2 -> compacted 0, 1, 2).
        culled = build_culled_blender_object(
            fake_bpy,
            src_obj,
            np.array([False, True], dtype=bool),
            'body_cut1',
        )
        self.assertEqual(
            [g.name for g in culled.vertex_groups],
            ['Bip001_Spine', 'Bip001_Pelvis'],
        )
        g0, g1 = list(culled.vertex_groups)
        self.assertEqual(g0.assigned, [([0], 0.25, 'REPLACE')])
        self.assertEqual(
            sorted(g1.assigned),
            [([0], 0.75, 'REPLACE'), ([1, 2], 1.0, 'REPLACE')],
        )


if __name__ == '__main__':
    unittest.main()


class _FakeBlenderObject:
    """Minimal stand-in for a Blender Object custom-property dict."""

    def __init__(self, **props):
        self._props = dict(props)

    def keys(self):
        self._check()
        return self._props.keys()

    def __contains__(self, key):
        return key in self._props

    def __getitem__(self, key):
        self._check()
        return self._props[key]

    def __delitem__(self, key):
        del self._props[key]

    def __setitem__(self, key, value):
        self._check()
        self._props[key] = value

    def get(self, key, default=None):
        return self._props.get(key, default)

    def expunge(self):
        """Behave like a Blender object removed from the file: every access raises."""
        self._expunged = True

    def _check(self):
        if getattr(self, '_expunged', False):
            raise ReferenceError('StructRNA of type Object has been removed')


class OfficialMaterialSlotPatchTests(unittest.TestCase):
    """EFMI reconstructions keep official submesh indices as Renderer slots."""

    def _native_export(self):
        return SimpleNamespace(
            inherited_source_material_slot=lambda slot, matched_slot=None: (
                matched_slot if isinstance(matched_slot, int) and matched_slot >= 0 else 0
            )
        )

    def test_both_plugin_call_shapes_yield_the_official_slot(self):
        native_export = self._native_export()
        upstream = native_export.inherited_source_material_slot
        objects = [_FakeBlenderObject(eiem_material_slot=0), _FakeBlenderObject(eiem_material_slot=3),
                   _FakeBlenderObject()]
        with _official_material_slot_patch(native_export, objects):
            for obj, slot in zip(objects, (2, 5, 7)):
                # 0.50.43 call shape: object key first, 1-arg function second.
                self.assertNotIn('eiem_material_slot', obj)
                self.assertEqual(
                    obj.get('eiem_material_slot', native_export.inherited_source_material_slot(slot)),
                    slot,
                )
                # 0.50.44 (44973f79+) call shape: 2-arg function with optional matched_slot.
                self.assertEqual(
                    obj.get(
                        'eiem_material_slot',
                        native_export.inherited_source_material_slot(slot, None),
                    ),
                    slot,
                )
                self.assertEqual(
                    native_export.inherited_source_material_slot(slot, 0),
                    slot,
                )
                self.assertEqual(
                    native_export.inherited_source_material_slot(slot, matched_slot=1),
                    slot,
                )
                # 0.50.42 call shape: function only.
                self.assertEqual(native_export.inherited_source_material_slot(slot), slot)
        # The objects and the plugin function are restored after the export.
        self.assertIs(native_export.inherited_source_material_slot, upstream)
        self.assertEqual([o.get('eiem_material_slot') for o in objects], [0, 3, None])
        self.assertEqual(upstream(9), 0)
        self.assertEqual(upstream(9, 4), 4)

    def test_invalid_author_slot_is_rejected_and_everything_is_restored(self):
        native_export = self._native_export()
        upstream = native_export.inherited_source_material_slot
        obj = _FakeBlenderObject(eiem_material_slot=1)
        with self.assertRaises(ValueError):
            with _official_material_slot_patch(native_export, [obj]):
                native_export.inherited_source_material_slot(-1, 0)
        self.assertIs(native_export.inherited_source_material_slot, upstream)
        self.assertEqual(obj['eiem_material_slot'], 1)

    def test_deleted_object_does_not_block_restoring_the_others(self):
        native_export = self._native_export()
        upstream = native_export.inherited_source_material_slot
        first = _FakeBlenderObject(eiem_material_slot=0)
        doomed = _FakeBlenderObject(eiem_material_slot=3)
        last = _FakeBlenderObject(eiem_material_slot=5)
        with _official_material_slot_patch(native_export, [first, doomed, last]):
            doomed.expunge()
            with self.assertRaises(ValueError):
                native_export.inherited_source_material_slot(-1)
        self.assertIs(native_export.inherited_source_material_slot, upstream)
        self.assertEqual(first['eiem_material_slot'], 0)
        self.assertEqual(last['eiem_material_slot'], 5)
        self.assertNotIn('eiem_material_slot', doomed)

