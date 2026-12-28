"""Unit tests for untinted and TTL diffuse texture baking."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

from studio.pipeline.blender.export import textures as export_textures
from studio.pipeline.blender.export.entry import _joint_texture_cells
from studio.pipeline.blender.export.textures import bake_ttl_diffuse, bake_untinted_diffuse
from studio.pipeline.blender.export.textures import bake_ttl_colour_variants
from studio.pipeline.blender.export.textures import ttl_variants_are_stepped
from studio.pipeline.efmi.linear_dds import rgba8_dds_parts, rgba8_unorm_dds


class DiffuseBakeTests(unittest.TestCase):
    def test_dds_rows_are_borrowed_and_noncontiguous_views_keep_row_order(self):
        pixels = np.arange(48, dtype=np.uint8).reshape(3, 4, 4)
        header, data = rgba8_dds_parts(pixels, srgb=True)
        self.assertEqual(len(header), 148)
        self.assertEqual(int.from_bytes(header[128:132], 'little'), 29)
        self.assertTrue(np.shares_memory(pixels, np.frombuffer(data, np.uint8)))
        flipped = pixels[::-1]
        self.assertEqual(b''.join(rgba8_dds_parts(flipped, srgb=True)),
                         header + flipped.tobytes())

    def test_mask_strips_preserve_interpolation_and_round_only_after_opacity(self):
        src = np.array([[0, 255], [255, 0]], dtype=np.uint8)
        # Cross the strip boundary at row 512 with a non-integral scale.
        scaled = export_textures._resize_plane_bilinear(
            src, 1025, 1024, opacity=0.7, invert=True
        )
        self.assertEqual(scaled[0, 0], 178)
        self.assertEqual(scaled[-1, 0], 0)
        self.assertTrue(np.all(scaled[512] == 89))
        self.assertTrue(np.array_equal(scaled, scaled[::-1, ::-1]))
        reduced = export_textures._resize_plane_bilinear(src, 1, 1, opacity=0.7)
        self.assertEqual(reduced.item(), 89)

    def test_opacity_bakes_keep_glow_and_reset_on_independent_switch(self):
        baked = [({'$opacity': i}, f'ttl{i}.dds') for i in (0, 1)]
        slots = [({'$glow': (0,)}, {'_EmissionMap': 'masked.dds'}),
                 ({'$glow': (1,)}, {'_EmissionMap': ''})]
        cells = list(_joint_texture_cells(baked, slots))
        self.assertEqual(
            [(c['$opacity'], c['$glow'], path, props['_EmissionMap']) for c, path, props in cells],
            [(0, 0, 'ttl0.dds', 'masked.dds'), (1, 0, 'ttl1.dds', 'masked.dds'),
             (0, 1, 'ttl0.dds', ''), (1, 1, 'ttl1.dds', '')],
        )

    def test_joint_bakes_do_not_emit_crossed_states_of_the_same_switch(self):
        baked = [({'$color': i}, f'base{i}.dds') for i in (0, 1)]
        slots = [({'$Color': (i,)}, {'_BumpMap': f'n{i}.dds'}) for i in (0, 1)]
        self.assertEqual(list(_joint_texture_cells(baked, slots)), [
            ({'$color': 0}, 'base0.dds', {'_BumpMap': 'n0.dds'}),
            ({'$color': 1}, 'base1.dds', {'_BumpMap': 'n1.dds'}),
        ])

    def test_linear_midgray_keeps_its_value_and_reuses_output(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / 'source.dds'
            pixels = np.array([[[128, 64, 32, 255]]], dtype=np.uint8)
            source.write_bytes(rgba8_unorm_dds(pixels))
            cache = root / 'cache'
            result = bake_untinted_diffuse(source, [], cache)
            with Image.open(result) as image:
                np.testing.assert_array_equal(np.asarray(image.convert('RGBA')), pixels)
            self.assertEqual(bake_untinted_diffuse(source, [None], cache), result)
            self.assertEqual(list(cache.iterdir()), [result])

    def test_diffuse_manifest_tracks_the_base_input_of_each_baked_state(self):
        from studio.ecosystems.eff.post_export import bake_diffuse_variants

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            recipes = []
            for state, value in enumerate((30, 210)):
                source = root / f'base{state}.dds'
                source.write_bytes(rgba8_unorm_dds(np.array([[[value, 0, 0, 255]]], dtype=np.uint8)))
                recipes.append({'conditions': {'$color': state}, 'inputs': [str(source)]})
            (root / 'mod.ini').write_text('[Constants]\nglobal $color = 0\n', encoding='utf-8')
            with patch('studio.pipeline.efmi.compute_diffuse.panel_diffuse_recipes',
                       return_value={'output': recipes}):
                manifest = bake_diffuse_variants(root, root)
            variants = json.loads(manifest.read_text(encoding='utf-8'))['output']
            for variant in variants:
                state = variant['conditions']['$color']
                source = root / f'base{state}.dds'
                self.assertEqual(Path(variant['base_input']), source)
                self.assertEqual(Path(variant['texture']).read_bytes(), source.read_bytes())

    def test_ttl_diffuse_bakes_straight_alpha_without_pil(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            base = root / 'diffuse.dds'
            mask = root / 'mask.dds'
            base_pixels = np.array([
                [[10, 20, 30, 255], [40, 50, 60, 255]],
                [[70, 80, 90, 255], [100, 110, 120, 255]],
            ], dtype=np.uint8)
            mask_pixels = np.array([
                [[76, 0, 0, 255], [255, 0, 0, 255]],
            ], dtype=np.uint8)
            base.write_bytes(rgba8_unorm_dds(base_pixels, srgb=True))
            mask.write_bytes(rgba8_unorm_dds(mask_pixels, srgb=False))
            cache = root / 'ttl'
            # Simulate Blender's bundled Python where PIL is unavailable.
            with patch.object(export_textures, 'load_rgba', return_value=None):
                out = bake_ttl_diffuse(base, mask, 0, 0.7 / 0.3, cache, compress_bc7=False)
                inv = bake_ttl_diffuse(base, mask, 0, 1.0, cache, invert=True, compress_bc7=False)
                flat = bake_ttl_diffuse(base, None, 0, 0.5, cache, compress_bc7=False)
            decoded = export_textures._read_uncompressed_rgba8_dds(out)
            self.assertIsNotNone(decoded)
            self.assertTrue(export_textures._dds_is_srgb(out))
            np.testing.assert_array_equal(decoded[..., :3], base_pixels[..., :3])
            np.testing.assert_array_equal(decoded[..., 3], np.array([[177, 255], [177, 255]], dtype=np.uint8))

            inv_decoded = export_textures._read_uncompressed_rgba8_dds(inv)
            np.testing.assert_array_equal(inv_decoded[..., 3], np.array([[179, 0], [179, 0]], dtype=np.uint8))

            flat_decoded = export_textures._read_uncompressed_rgba8_dds(flat)
            np.testing.assert_array_equal(flat_decoded[..., 3], np.full((2, 2), 128, dtype=np.uint8))


class TtlSteppedVariantTests(unittest.TestCase):
    """The colour-variant stage leaves the exporter's per-state TTL bakes alone.

    ``efmi_baked_diffuse_variants_json`` carries two kinds of row: the
    mod-original variants ``reconstruct.py`` binds (unmarked), which every
    colour variant has baked like any other TTL diffuse, and the exporter's
    own bake, one per state of a TTL opacity key (``source: ttl_states``),
    whose alpha that bake would overwrite with the default state's.
    """

    def _setUp(self):
        root = Path(self._tmp.name)
        base = root / 'diffuse.dds'
        mask = root / 'mask.dds'
        base_pixels = np.full((1, 4, 4), [10, 20, 30, 255], dtype=np.uint8)
        mask_pixels = np.array([[[255, 0, 0, 255], [204, 0, 0, 255],
                                 [153, 0, 0, 255], [102, 0, 0, 255]]], dtype=np.uint8)
        base.write_bytes(rgba8_unorm_dds(base_pixels, srgb=True))
        mask.write_bytes(rgba8_unorm_dds(mask_pixels, srgb=False))
        self.base, self.mask = base, mask
        self.cache = root / 'ttl'

    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self._setUp()

    def _bake(self, path, opacity):
        return bake_ttl_diffuse(path, self.mask, 0, opacity, self.cache,
                                compress_bc7=False)

    def _alpha(self, path):
        return export_textures._decode_rgba(Path(path))[..., 3][0].tolist()

    def test_ttl_hit_skips_decode_and_repairs_corrupt_output(self):
        result = self._bake(self.base, 0.5)
        expected = result.read_bytes()
        with patch.object(export_textures, '_decode_rgba', side_effect=AssertionError):
            self.assertEqual(self._bake(self.base, 0.5), result)
        result.write_bytes(expected[:-1] + bytes([expected[-1] ^ 1]))
        self.assertEqual(self._bake(self.base, 0.5).read_bytes(), expected)
        result.unlink()
        self.assertEqual(self._bake(self.base, 0.5).read_bytes(), expected)

    def test_ttl_cache_tracks_inputs_even_when_size_and_mtime_are_preserved(self):
        previous = self._bake(self.base, 0.5)
        for source in (self.base, self.mask):
            stat = source.stat()
            data = bytearray(source.read_bytes())
            data[-4] = 12
            source.write_bytes(data)
            os.utime(source, ns=(stat.st_atime_ns, stat.st_mtime_ns))
            updated = self._bake(self.base, 0.5)
            self.assertNotEqual(previous, updated)
            previous = updated
        self.assertNotEqual(previous, self._bake(self.base, 0.6))
        for channel, invert in [(1, False), (0, True)]:
            changed = bake_ttl_diffuse(self.base, self.mask, channel, 0.5, self.cache,
                                       compress_bc7=False, invert=invert)
            self.assertNotEqual(previous, changed)

    def test_ttl_retries_failed_compression_and_invalidates_updated_tool(self):
        tool = self.cache.parent / 'texconv.exe'
        tool.write_bytes(b'version 1')
        with patch.object(export_textures, '_find_texconv', return_value=tool), \
                patch.object(export_textures.pc, 'run_tool') as run:
            def compress(_, args):
                from subprocess import CompletedProcess
                if run.call_count == 1:
                    return CompletedProcess(args, 1)
                dest = Path(args[args.index('-o') + 1]) / 'src.dds'
                dest.write_bytes(b'DDS ' + tool.read_bytes())
                return CompletedProcess(args, 0)

            run.side_effect = compress
            def bake():
                return bake_ttl_diffuse(self.base, self.base, 3, 0.5, self.cache)

            fallback = bake()
            compressed = bake()
            self.assertNotEqual(fallback, compressed)
            self.assertEqual(bake(), compressed)
            self.assertEqual(run.call_count, 2)
            tool.write_bytes(b'version 2')
            self.assertNotEqual(bake(), compressed)
            self.assertEqual(run.call_count, 3)

    def _rows(self, alphas, source):
        rows = []
        for state, alpha in enumerate(alphas):
            rows.append({
                'conditions': {'$opacity': state},
                'texture': str(self._bake(self.base, alpha)),
            })
            if source is not None:
                rows[-1]['source'] = source
        return rows

    def test_only_rows_marked_ttl_states_are_the_exporters_per_state_bakes(self):
        self.assertTrue(ttl_variants_are_stepped(self._rows([0.5, 1.0], 'ttl_states')))
        # Unmarked rows, as every property written before the marker, are
        # mod originals; so are a mixed or unreadable list.
        self.assertFalse(ttl_variants_are_stepped(self._rows([0.5, 1.0], None)))
        self.assertFalse(ttl_variants_are_stepped(self._rows([0.5], 'ttl_states')
                                                  + self._rows([1.0], None)))
        for other in ([], 'not json', [{'source': 'other'}], None, {'source': 'ttl_states'},
                      [{'texture': 'a.dds'}]):
            self.assertFalse(ttl_variants_are_stepped(other))

    def test_a_stepped_draw_keeps_each_states_alpha_and_is_not_baked_again(self):
        obj = {'efmi_texture_overrides_json': json.dumps({'Mask': {'path': 'mask.dds'}}),
               'efmi_ttl_alpha': 0.5}
        rows = self._rows([0.25, 0.5, 1.0], 'ttl_states')
        textures = [row['texture'] for row in rows]
        before = [self._alpha(path) for path in textures]
        with patch.object(export_textures, 'bake_ttl_diffuse') as bake:
            result = bake_ttl_colour_variants(
                obj, textures, Path(self._tmp.name), self.cache,
                stepped=ttl_variants_are_stepped(rows))
        bake.assert_not_called()
        self.assertEqual(result, textures)
        self.assertEqual([self._alpha(path) for path in result], before)

    def test_a_mod_original_draw_is_baked_at_the_draws_alpha(self):
        obj = {'efmi_texture_overrides_json': json.dumps({'Mask': {'path': 'mask.dds'}}),
               'efmi_ttl_alpha': 0.5}
        rows = self._rows([0.25, 1.0], None)
        textures = [row['texture'] for row in rows]
        result = bake_ttl_colour_variants(
            obj, textures, Path(self._tmp.name), self.cache,
            stepped=ttl_variants_are_stepped(rows), compress_bc7=False)
        self.assertEqual(len(result), len(textures))
        for path in result:
            # mask 255, 204, 153, 102 at alpha 0.5
            np.testing.assert_array_equal(self._alpha(path), [128, 102, 76, 51])

    def test_typhoeus_and_arcane_stepped_bakes_keep_their_states(self):
        """The two sample-library packages that step TTL opacity through a key.

        The real adapter decision plans the bakes; what a colour variant then
        binds keeps each state's alpha instead of the default state's, which
        a rebake wrote before.
        """
        root = os.environ.get('EFMI_CORPUS_ROOT')
        if not root or not Path(root).is_dir():
            self.skipTest('EFMI_CORPUS_ROOT does not name an existing directory')
        from studio.cli.analyze import corpus_mod_root
        from studio.pipeline.adapters import AdapterContext, decide_materials
        from studio.pipeline.blender.export.textures import decided_ttl_bake_plan
        from studio.pipeline.efmi.material_decisions import decode_material_decision
        from studio.pipeline.efmi.material_decisions import serialize_material_decision

        for package, variable, default_state in (
            ('Typhoeus：Nya Tech & GUI_Animation_llx4', '$stocking_opacity', 2),
            ('DISABLED_Arcane：Libertas & Gui_Animation_llx4', '$gauze_op', 8),
        ):
            with self.subTest(package=package):
                if not (Path(root) / package).is_dir():
                    self.skipTest(f'{package} is not in the sample library')
                found = corpus_mod_root(Path(root) / package)
                decisions = decide_materials(AdapterContext(
                    mod_root=found['root'], package=None, official_package=None,
                    parsed=found['parsed']))
                plans = []
                for cid, component in found['parsed'].components.items():
                    for index, draw in enumerate(component.draws):
                        if not draw.ttl:
                            continue
                        plan = decided_ttl_bake_plan(
                            decode_material_decision(serialize_material_decision(
                                decisions[(cid, index)])),
                            True, dict(found['parsed'].float_key_swaps),
                            {variable: default_state}, {}, draw.ttl_alpha_expr,
                            dict(found['parsed'].defaults))
                        self.assertEqual(plan.variable, variable)
                        self.assertEqual(plan.default_state, default_state)
                        self.assertGreater(len(plan.variants), 1)
                        plans.append(plan)
                self.assertTrue(plans)
                plan = plans[0]
                rows = [{
                    'conditions': {plan.variable: state},
                    'texture': str(self._bake(self.base, alpha)),
                    'source': 'ttl_states',
                } for state, alpha in plan.variants]
                obj = {'efmi_texture_overrides_json': json.dumps({'Mask': {'path': 'mask.dds'}}),
                       'efmi_ttl_alpha': plan.alpha}
                textures = [row['texture'] for row in rows]
                before = [self._alpha(path)[3] for path in textures]
                result = bake_ttl_colour_variants(
                    obj, textures, Path(self._tmp.name), self.cache,
                    stepped=ttl_variants_are_stepped(rows))
                self.assertEqual(result, textures)
                # Distinct states bake distinct alphas and all survive.
                # 102/255 * alpha, saturating at 255.
                expected = [min(255, round(102 * alpha)) for _, alpha in plan.variants]
                self.assertEqual(before, expected)
                self.assertGreater(len(set(expected)), 1)
                # What the old rebake wrote: the default state's alpha everywhere.
                rebaked = [self._alpha(self._bake(path, plan.alpha))[3] for path in textures]
                self.assertNotEqual(rebaked, before)
                self.assertEqual(len(set(rebaked)), 1)
