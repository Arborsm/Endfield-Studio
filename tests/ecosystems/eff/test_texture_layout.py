from __future__ import annotations

import struct
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from studio.ecosystems.eff import atlas_repacker as repack
from studio.ecosystems.eff.atlas_pixels import AtlasSampleError

from studio.ecosystems.eff.atlas_bindings import bind_bins
from studio.ecosystems.eff.atlas_repacker import (
    _discover_texture_groups, _extract_uv_clusters_from_meshes, _plans,
    _texture_layout, estimate_package_plan, inspect_package_optimization, optimize_package_textures,
)
from studio.pipeline.efmi.texture_variants import _build_material_envelope, _read_material_envelope
from studio.pipeline.efmi.vanilla_base import _kv, _read_ini
from tests.ecosystems.eff.test_effmesh_v7 import _build_effmesh, _write_format3_effres
from tests.ecosystems.eff.test_texture_symmetry import _bc7_mode6, _dds


class TextureLayoutTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        self.root = root = self.data / 'sample'
        for d in ('meshes', 'textures', 'materials'):
            (root / d).mkdir(parents=True)
        self.ini = root / 'mod.ini'
        self.ini.write_text('''[Mod]
format = 3
id = Test
controls = ini
[TextureBody]
dds = textures/body.dds
[TextureNormal]
dds = textures/normal.dds
[MaterialSuit]
path = materials/Suit.effres
texture._BaseMap = TextureBody
texture._BumpMap = TextureNormal
[KeySwitch1]
$costume = 0,1
[MeshA]
path = meshes/A.effres
[MeshB]
path = meshes/B.effres
[PartA]
mesh = MeshA
material = MaterialSuit
visible = ($costume == 0)
[PartB]
mesh = MeshB
material = MaterialSuit
visible = ($costume == 1)
[Replace1]
target.asset = body_lod0
target.path = assets/body.asset
parts = PartA, PartB
''')
        (root / 'state.ini').write_text('[Values]\n$costume=1\n')
        # Nonuniform BC5 and RGBA8, 2:1 dimensions. Each mesh uses a different
        # square, too wide for both in a single 512² atlas.
        _dds(root / 'textures/body.dds', 2048, 2048, bytes(range(256)) * 65536)
        _dds(root / 'textures/normal.dds', 1024, 1024, bytes(range(256)) * 4096, fmt=83)
        self.payload = b'format=EFFMAT\nversion=1\nsource=assets/m.mat\noverrides=true\n'
        (root / 'materials/Suit.effres').write_bytes(_build_material_envelope(
            ['EFF_AUTHOR_MATERIAL_EDITS/1', 'MaterialSuit', 'materials/Suit.effres', 'assets/m.mat', 'M'],
            self.payload))
        for name, start in [('A', 0.125), ('B', 0.625)]:
            end = start + 0.19
            raw = _build_effmesh().replace(struct.pack('<6f', .1, .1, .4, .1, .1, .4),
                                            struct.pack('<6f', start, start, end, start, start, end))
            _write_format3_effres(root / f'meshes/{name}.effres', raw, part=f'Part{name}')

    def test_semantic_split_preserves_density_and_snapshots_original_material(self):
        _, sections, _ = _read_ini(self.ini)
        groups, records, summary = _discover_texture_groups(self.root, sections, detailed=True)
        self.assertEqual(len(groups), 1)
        grp = groups[0]
        self.assertEqual(grp['skipReasons'], [])
        self.assertEqual(grp['alignment'], 8)
        charts = _extract_uv_clusters_from_meshes(self.root, grp['meshRels'], None)
        plan = _plans(grp, charts, records, summary['graph'], tiers=['strict'])['strict']
        self.assertEqual([b['width'] for b in plan], [512, 512])
        for b in plan:
            self.assertEqual(b['scale'], 1)
            pl, size, target = _texture_layout(grp, b, summary['texById']['TextureNormal'])
            self.assertEqual((size, target), ((1024, 1024), (256, 256)))
            self.assertEqual((pl[0]['srcX0'] - pl[0]['dstX0']) % 4, 0)
        outputs = bind_bins(self.root, sections, plan, records, summary['texById'])
        by_id = {s.name: s for s in sections}
        for i, b in enumerate(plan):
            part = by_id[records[b['meshes'][0]]['partIds'][0]]
            material = by_id[_kv(part, 'material')]
            mat_path = _kv(material, 'path')
            fields, payload = _read_material_envelope((self.root / mat_path).read_bytes())
            self.assertEqual(fields[1:3], [material.name, mat_path])
            self.assertEqual(payload, self.payload)
            for slot, tid in [('_BaseMap', 'TextureBody'), ('_BumpMap', 'TextureNormal')]:
                texture = by_id[_kv(material, 'texture.' + slot)]
                self.assertEqual(_kv(texture, 'dds'), outputs[i][tid])
                self.assertNotEqual(outputs[0][tid], outputs[1][tid])
        self.assertEqual(_kv(by_id['PartB'], 'visible'), '($costume == 1)')
        self.assertEqual((self.root / 'state.ini').read_text(), '[Values]\n$costume=1\n')

    def test_detailed_and_cached_byte_plans_and_original_noop(self):
        detailed = inspect_package_optimization(self.root, data_root=self.data)
        quick = inspect_package_optimization(self.root, include_uv_analysis=False, data_root=self.data)
        estimates = estimate_package_plan(self.root, detailed, mip_policy='keep')
        target = detailed['textureGroups'][0]['targets']['strict']
        self.assertEqual(target['bins'][0]['sizes'], ['512×512', '256×256'])
        self.assertTrue(target['rawBlocks'])
        self.assertEqual(estimates, estimate_package_plan(self.root, quick, mip_policy='keep'))
        # Two bins, each with a 512² RGBA8 base and 256² BC5 normal.
        self.assertEqual(estimates['strict']['afterMb'], round(2 * (512**2 * 4 + 256**2 + 296) / 1048576, 2))
        self.assertEqual(estimates['original']['savedMb'], 0)
        self.assertEqual(quick['health']['textureBudget']['worstBytes'], 17 * 1048576 + 296)
        before = self.ini.read_bytes()
        result = optimize_package_textures(self.root, mode='original', mip_policy='full')
        self.assertEqual(result['optimized'], 0)
        self.assertEqual(self.ini.read_bytes(), before)
        self.assertFalse((self.root / '.studio-tex-backup').exists())

    def test_unresolved_sibling_or_nonproportional_maps_stop_the_atlas(self):
        source = self.ini.read_text()
        self.ini.write_text(source.replace('texture._BumpMap = TextureNormal', 'texture._BumpMap = TextureAbsent'))
        groups, _, _ = _discover_texture_groups(self.root, _read_ini(self.ini)[1])
        self.assertTrue(all(g['wrapUnsafe'] for g in groups))
        self.ini.write_text(source)
        _dds(self.root / 'textures/normal.dds', 512, 1024, bytes(range(256)) * 2048, fmt=83)
        groups, _, _ = _discover_texture_groups(self.root, _read_ini(self.ini)[1])
        self.assertIn('mixed-ratio', groups[0]['skipReasons'])

    def test_dense_group_only_scales_in_explicit_lossy_tier(self):
        for name in ('A', 'B'):
            raw = _build_effmesh().replace(struct.pack('<6f', .1, .1, .4, .1, .1, .4),
                                            struct.pack('<6f', .1, .1, .9, .1, .1, .9))
            _write_format3_effres(self.root / f'meshes/{name}.effres', raw, part=f'Part{name}')
        result = inspect_package_optimization(self.root, data_root=self.data, mip_policy='keep')
        targets = result['textureGroups'][0]['targets']
        self.assertNotIn('smart', targets)
        self.assertNotIn('strict', targets)
        self.assertGreater(targets['1k']['scale'], .5)
        self.assertLess(targets['1k']['scale'], 1)
        self.assertFalse(targets['1k']['rawBlocks'])

    def test_auto_keeps_streamable_raw_bins_but_full_requests_new_levels(self):
        scan = inspect_package_optimization(self.root, data_root=self.data, mip_policy='keep')
        group = scan['textureGroups'][0]
        from studio.core.texture_optimizer import read_dds_info
        inventory = {p: read_dds_info(self.root / p) for p in group['texturePaths']}
        streams = dict.fromkeys(inventory, True)
        target = group['targets']['smart']
        auto = repack._project_atlas(group, target, inventory, streams, 'smart', 'auto', True)
        full = repack._project_atlas(group, target, inventory, streams, 'smart', 'full', True)
        self.assertTrue(auto[2])
        self.assertEqual(auto[1], 2 * (512**2 * 4 + 256**2 + 296))
        self.assertFalse(full[2])
        # Each BC chain must include the separate 2x2 and 1x1 tail blocks.
        self.assertEqual(full[1], 2 * (349552 + 87408 + 296))

    def test_shared_dense_maps_prefer_existing_mip_without_rewriting_meshes(self):
        for name in ('A', 'B'):
            raw = _build_effmesh().replace(struct.pack('<6f', .1, .1, .4, .1, .1, .4),
                                            struct.pack('<6f', .1, .1, .9, .1, .1, .9))
            _write_format3_effres(self.root / f'meshes/{name}.effres', raw, part=f'Part{name}')
        path = self.root / 'textures/body.dds'
        _dds(path, 2048, 2048, *(bytes([i]) * max(16, (2048 >> i)**2) for i in range(12)), fmt=99)
        scan = inspect_package_optimization(self.root, data_root=self.data, mip_policy='keep')
        self.assertNotIn('1k', scan['textureGroups'][0]['targets'])
        estimate = estimate_package_plan(self.root, scan, mip_policy='keep')['1k']
        self.assertEqual(estimate['candidates'], 1)
        self.assertEqual(estimate['savedMb'], 4.0)

    def test_late_bin_rejection_does_not_publish_clones_or_prevent_independent_savings(self):
        self.ini.write_text(self.ini.read_text() + '[TextureFlat]\ndds=textures/flat.dds\n'
                           '[MaterialFlat]\ntexture._BaseMap=TextureFlat\n')
        flat = _dds(self.root / 'textures/flat.dds', 128, 128, b'\x15\x22\x32\xff' * 128**2)
        def snapshot():
            return {p.relative_to(self.root): p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        initial = snapshot()
        def sample_bin(root, group, bucket, *args):
            # B's chart starts at .625: a stale assignment to A must fail the raw gate.
            return [], [[.2, .2, 0]]
        with (patch.object(repack, 'resolve_official_source_for_package', return_value=(self.data, 'body')),
              patch.object(repack, '_load_eff_authoring_runtime', return_value={'eiem_format': None}),
              patch.object(repack, '_remap_meshes', side_effect=sample_bin)):
            result = optimize_package_textures(self.root, mode='smart', mip_policy='keep', data_root=self.data)
        self.assertEqual(result['validation'], 'DDS_ONLY')
        self.assertEqual(result['changedPaths'], ['textures/flat.dds'])
        self.assertIn('outside their placement', result['audit']['rejectedGroups'][0]['reason'])
        self.assertIn('unsafe-sampling', result['skipReasons'])
        self.assertEqual(flat.stat().st_size, 152)
        live = {p: content for p, content in snapshot().items() if not p.parts[0].startswith('.')}
        self.assertEqual(live, {**initial, Path('textures/flat.dds'): flat.read_bytes()})
        repack.revert_package_textures(self.root)
        self.assertEqual(initial, snapshot())

    def test_quality_rejection_is_not_a_storage_error_or_a_direct_rewrite(self):
        old = (self.root / 'textures/body.dds').read_bytes()
        with (patch.object(repack, 'resolve_official_source_for_package', return_value=(self.data, 'body')),
              patch.object(repack, '_load_eff_authoring_runtime', return_value={'eiem_format': None}),
              patch.object(repack, '_write_layout', side_effect=[AtlasSampleError('bad UV'), OSError('write failed')])):
            result = optimize_package_textures(self.root, mode='1k', mip_policy='keep', data_root=self.data)
            self.assertEqual(result['validation'], 'NOT_APPLIED')
            self.assertEqual(result['changedPaths'], [])
            with self.assertRaisesRegex(OSError, 'write failed'):
                optimize_package_textures(self.root, mode='smart', mip_policy='keep', data_root=self.data)
        self.assertEqual((self.root / 'textures/body.dds').read_bytes(), old)
        self.assertFalse((self.root / repack.TEX_BACKUP_DIR).exists())

    def test_shared_resize_never_installs_an_overbudget_or_incomplete_reference(self):
        src = self.root / 'textures/body.dds'
        dst = self.data / 'compressed.dds'
        reference = bytes([110, 24, 8, 255]) * 16

        def resize(_tool, args, **kwargs):
            _dds(Path(args[args.index('-o') + 1]) / 'image.dds', 4, 4, reference, fmt=29)
            return SimpleNamespace(returncode=0)

        with patch.object(repack.pc, 'run_tool', side_effect=resize):
            for savings, policy, size, mips, allowed in (
                (True, 'auto', 212, 1, True), (False, 'keep', 212, 1, False),
                (True, 'full', 512, 1, False), (True, 'keep', 211, 1, False),
                (True, 'auto', 512, 2, False),
            ):
                with self.subTest(savings=savings, policy=policy, size=size, mips=mips):
                    _dds(dst, 4, 4, _bc7_mode6([0] * 16), fmt=99)
                    original = dst.read_bytes()
                    item = dict(targetWidth=4, targetHeight=4, format='BC7_UNORM_SRGB', targetCodec='bc7',
                                codec='bc7', mips=mips, mipPolicy=policy, beforeBytes=size, relPath='body.dds')
                    check = repack._validate_shared_resize(item, src, dst, 'texconv', [[.5, .5, 0]],
                                                           tail_savings=savings)
                    self.assertEqual(check['ok'], allowed)
                    if allowed:
                        self.assertEqual(dst.read_bytes()[148:], reference)
                        self.assertFalse(check['rejectedEncoding']['ok'])
                    else:
                        self.assertEqual(dst.read_bytes(), original)

    def test_animated_material_is_not_cloned(self):
        self.ini.write_text(self.ini.read_text() + '[MaterialTrack1]\nmaterial = MaterialSuit\n')
        groups, _, _ = _discover_texture_groups(self.root, _read_ini(self.ini)[1])
        self.assertFalse(groups[0]['splittable'])
