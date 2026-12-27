"""Tests for structured conversion export summary extraction and SessionQueue integration."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from studio.core.conversion_summary import build_conversion_summary
from studio.paths import data_root


class ConversionSummaryTests(unittest.TestCase):
    def test_filtered_lods_are_informational_but_missing_components_and_global_overrides_warn(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = {
                'filtered_lod_components': [{'component': 7, 'family': 'body', 'lod': 2, 'kept_lod': 1}],
                'skipped_unmapped_components': [8],
                'skipped_global_textures': [{'hash': '11223344', 'path': 'rain.dds', 'warning': 'global rain skipped'}],
            }
            (Path(tmp) / 'LOD-conversion-report.json').write_text(json.dumps(report))
            summary = build_conversion_summary(status='done', artifacts={'reports': tmp})
        by_source = {item['source']: item for item in summary['diagnostics']}
        self.assertEqual(by_source['lod']['severity'], 'info')
        self.assertIn('C7 body: LOD2 → LOD1', by_source['lod']['detail'])
        self.assertEqual(by_source['components']['detail'], 'C8')
        self.assertEqual(by_source['TextureOverride 11223344']['severity'], 'warning')
        self.assertEqual(summary['warningCount'], 2)

    def test_only_applied_highlight_changes_appear_as_export_features(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'Cloth-conversion-report.json'
            for count, status, expected in ((3, 'done', [3]), (0, 'done', []), (3, 'failed', [])):
                path.write_text(json.dumps({'material_highlights': {'changed': count}}))
                summary = build_conversion_summary(status=status, artifacts={'reports': tmp})
                self.assertEqual([f['count'] for f in summary['features'] if f['id'] == 'cloth_highlights'], expected)

    def test_partial_texture_rejection_reports_affected_group(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = {'texture_optimization': {'tier': 'smart', 'validation': 'DDS_ONLY', 'optimized': 2,
                       'audit': {'rejectedGroups': [{'groupId': 'uvg_123', 'label': 'Costume',
                                                     'reason': 'normal exceeded limit'}]}}}
            (Path(tmp) / 'Suit-conversion-report.json').write_text(json.dumps(report))
            summary = build_conversion_summary(status='done', artifacts={'reports': tmp})
        self.assertEqual(next(f for f in summary['features'] if f['id'] == 'texture_opt')['tone'], 'warning')
        diag = next(d for d in summary['diagnostics'] if d['source'] == 'uvg_123')
        self.assertIn('Costume', diag['title'])
        self.assertEqual(diag['detail'], 'normal exceeded limit')

    def test_blocked_and_skipped_masks_do_not_claim_geometry_changes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            report = {
                'cutout_variants': [
                    {'mode': 'blocked_gradient_cutout'}, {'mode': 'skipped_by_decision'},
                ],
                'effect_diagnostics': [{
                    'draw_name': 'C1_Skirt', 'capability': 'alpha_test',
                    'tier': 'unsupported', 'applied_fallback': 'retain baked opacity',
                }],
            }
            (Path(tmp) / 'Mask-conversion-report.json').write_text(json.dumps(report))
            summary = build_conversion_summary(status='done', artifacts={'reports': tmp})
        self.assertEqual(summary['counts']['geometryCutouts'], 0)
        self.assertEqual(summary['counts']['pixelCutouts'], 0)
        self.assertNotIn('geometry_cutouts', [f['id'] for f in summary['features']])
        self.assertIn('retain baked opacity', summary['diagnostics'][0]['detail'])

    def test_rich_report_extraction_v3_adapters_feats_and_diagnostics(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            reports_dir = Path(tmp) / 'reports'
            reports_dir.mkdir()
            report = {
                'export': {'meshes': 40, 'materials': 65, 'textures': 16, 'effects': 1, 'exportSeconds': 53.89},
                'lod_levels': [0, 1, 2, 3],
                'bindings': [
                    {'target_asset': 'S_actor_test_body_01_lod0', 'vertices': 12000, 'triangles': 20000},
                    {'target_asset': 'S_actor_test_hair_01_lod0', 'vertices': 8000, 'triangles': 14000},
                ],
                'switches': [{'variable': '$top'}, {'variable': '$skirt'}],
                'switches_unmapped': [{'variable': '$unused_fx'}],
                'driven_shape_bindings': [{'channel': 'Heel', 'driver_var': '$heel'}],
                'cutout_variants': [
                    {'source_object': 'obj1', 'mode': 'pixel_alpha_test', 'variants': [{}]},
                    {'source_object': 'obj2', 'mode': 'geometry_cull', 'variants': [{}]},
                ],
                'native_ib_overrides': [{'target': 'Tail_Toggle'}],
                'degenerate_triangles_repaired': [
                    {'object': 'Hair', 'uv_triangles_repaired': 12, 'position_triangles_repaired': 30},
                ],
                'transcoded_dds': [{'source': 'a.dds', 'target_format': 'BC7_UNORM'}],
                'resource_dedupe': {
                    'meshes': {'removed_meshes': 2, 'removed_bytes': 102400},
                    'materials': {'removed_materials': 10, 'removed_bytes': 20480},
                    'switches': {'pruned_switches': 3},
                },
                'skipped_unmodified_targets': [
                    {'target_token': 'S_actor_test_face_01_lod0', 'coverage': 0.99},
                ],
                'hidden_targets': ['MeshS_actor_test_eyeshadow_01_lod0'],
                'skipped_unmapped_components': [7],
                'ini_rules': {
                    'script_version': 3,
                    'parameters': ['ParameterEfmi_tint_r', 'ParameterEfmi_tint_g'],
                    'rules': ['RuleEfmi_tint_r', 'RuleEfmi_tint_g'],
                    'surface': {'parameters': [], 'rules': ['RuleSurfaceWet']},
                    'dissolve': {'springs': ['SpringDissolve'], 'rules': ['RuleDissolve']},
                    'interactions': {
                        'interacts': ['InteractEfmiChestL', 'InteractEfmiChestR'],
                        'rules': ['RuleEfmiPullChestL', 'RuleEfmiPullChestR'],
                        'parameters': ['ParameterEfmi_chest_drag_enabled'],
                    },
                },
                'interactions': {
                    'interactions': [{'kind': '3d_mouse_drag_compute', 'region': 'chest'}],
                    'downgrade': ['HipDrag compute shader downgraded'],
                },
                'adapters': [
                    {
                        'name': 'rabbitfx_textures',
                        'enabled': True,
                        'applied': ['Diffuse: body.dds -> texture._BaseMap'],
                        'added_parts': [],
                        'removed_parts': [],
                        'downgrade': [
                            'CommandListSlotExit: Diffuse: staging name or vanilla dump, not a material texture',
                            'CommandListSlotEnter: Diffuse: cleared (bound to null); nothing to map',
                        ],
                        'warnings': [],
                    },
                    {
                        'name': 'cs_material_controls',
                        'enabled': True,
                        'applied': ['Mapped 2 CS tint sliders'],
                        'added_parts': [],
                        'removed_parts': [],
                        'downgrade': [],
                        'warnings': [],
                    },
                    {
                        'name': 'effect_diagnostics',
                        'enabled': True,
                        'applied': [],
                        'added_parts': [],
                        'removed_parts': [],
                        'downgrade': ['[unsupported] breast_morph.hlsl'],
                        'warnings': ['[unsupported] breast_morph.hlsl'],
                        'diagnostics': [
                            {
                                'draw_name': 'res/breast_morph.hlsl',
                                'capability': 'vertex_displacement',
                                'tier': 'unsupported',
                                'effect_summary': 'Compute UAV buffer write unsupported',
                                'why_not_exact': 'No compute pass in EFF',
                                'what_is_lost': 'Custom compute morph',
                                'applied_fallback': 'omit',
                            },
                            {
                                'draw_name': 'res/tint.hlsl',
                                'capability': 'color_transform',
                                'tier': 'baked',
                                'effect_summary': 'Static tint baked',
                            },
                        ],
                    },
                    {
                        'name': 'body_base',
                        'enabled': False,
                        'reason': 'disabled by user',
                        'applied': [],
                        'added_parts': [],
                        'removed_parts': [],
                        'downgrade': [],
                        'warnings': [],
                    },
                ],
            }
            report_file = reports_dir / 'SampleMod-conversion-report.json'
            report_file.write_text(json.dumps(report), encoding='utf-8')

            summary = build_conversion_summary(
                status='done',
                artifacts={'reports': str(reports_dir), 'out': str(Path(tmp) / 'out')},
                options={
                    'autoLod': True,
                    'autoLodPreset': 'quality',
                    'optimizeTextures': True,
                    'textureTier': '4k',
                    'physics': 'inherit',
                },
                duration_sec=61.5,
            )

            self.assertEqual(summary['status'], 'done')
            self.assertEqual(summary['scriptVersion'], 3)
            self.assertEqual(summary['durationSec'], 61.5)
            self.assertEqual(summary['counts']['meshes'], 40)
            self.assertEqual(summary['counts']['totalVertices'], 20000)
            self.assertEqual(summary['counts']['totalTriangles'], 34000)
            self.assertEqual(summary['counts']['pixelCutouts'], 1)
            self.assertEqual(summary['counts']['geometryCutouts'], 1)
            self.assertEqual(summary['counts']['repairedTriangles'], 42)
            self.assertEqual(summary['counts']['dedupedResources'], 12)
            self.assertEqual(summary['counts']['dedupedBytes'], 122880)
            self.assertEqual(summary['counts']['prunedSwitches'], 3)
            self.assertEqual(summary['counts']['nativeIbOverrides'], 1)

            feat_ids = {f['id'] for f in summary['features']}
            for expected in (
                'eff_script_v3',
                'switches',
                'bone_drag_3d',
                'cs_material_sliders',
                'driven_shapes',
                'pixel_cutouts',
                'geometry_cutouts',
                'native_ib_overrides',
                'surface_effects',
                'dissolve_transitions',
                'auto_lod',
                'texture_opt',
                'physics_inherit',
                'resource_dedupe',
                'mesh_repair',
                'dds_transcode',
            ):
                self.assertIn(expected, feat_ids)

            ad_by_name = {a['name']: a for a in summary['adapters']}
            self.assertEqual(ad_by_name['rabbitfx_textures']['status'], 'applied')
            # Benign null-clear / vanilla dump exit lines must not inflate warningCount
            self.assertEqual(ad_by_name['rabbitfx_textures']['warningCount'], 0)
            self.assertEqual(ad_by_name['cs_material_controls']['status'], 'applied')
            self.assertEqual(ad_by_name['effect_diagnostics']['status'], 'warning')
            # Only the 1 non-baked structured diagnostic counts as warning
            self.assertEqual(ad_by_name['effect_diagnostics']['warningCount'], 1)
            self.assertEqual(ad_by_name['body_base']['status'], 'disabled')

            # Diagnostics: 1 unsupported shader + 1 baked shader(info) + 1 interaction + 1 unmapped switch + 1 unmapped component
            self.assertEqual(summary['warningCount'], 4)
            self.assertEqual(summary['errorCount'], 0)
            self.assertEqual(len(summary['skippedTargets']), 1)
            self.assertEqual(len(summary['hiddenTargets']), 1)

    def test_error_summary_and_bem_fallback_without_report(self) -> None:
        err_summary = build_conversion_summary(
            status='error',
            error='exit code 1: RuntimeError: Missing official source',
            duration_sec=4.2,
            log_tail=[
                '[progress] 20% source',
                'Traceback (most recent call last):',
                'RuntimeError: Missing official source',
            ],
        )
        self.assertEqual(err_summary['status'], 'error')
        self.assertIn('Missing official source', err_summary['errorSummary'])
        self.assertTrue(any('RuntimeError' in ln for ln in err_summary['errorLines']))

        bem_summary = build_conversion_summary(
            status='done',
            target_ecosystem='bem',
            artifacts={'out': '/tmp/bem-out', 'health': json.dumps({'meshes': 5, 'textures': 3})},
            options={'deploy': True, 'staticOnly': False},
            duration_sec=9.1,
        )
        self.assertEqual(bem_summary['targetEcosystem'], 'bem')
        self.assertEqual(bem_summary['counts']['meshes'], 5)
        self.assertEqual({f['id'] for f in bem_summary['features']}, {'bem_package', 'bem_deploy'})

    def test_real_workspace_report_if_present(self) -> None:
        sample = (
            data_root()
            / 'work' / 'archive' / 'milestones' / 'm25-zfy-ink-fixed'
            / 'reports' / 'Zhuang_Fangyi_Ink_Cheongsam_full_ver_5.3-conversion-report.json'
        )
        if not sample.is_file():
            self.skipTest('local workspace report not present')
        summary = build_conversion_summary(status='done', artifacts={'reports': str(sample)})
        self.assertEqual(summary['scriptVersion'], 3)
        self.assertGreaterEqual(summary['counts']['meshes'], 35)
        self.assertGreaterEqual(summary['counts']['switches'], 10)
        self.assertTrue(any(f['id'] == 'bone_drag_3d' for f in summary['features']))

    def test_session_queue_retry_clears_summary_metadata(self) -> None:
        from types import SimpleNamespace
        from studio.server.methods.queue import SessionQueue

        with tempfile.TemporaryDirectory() as tmp:
            ctx = SimpleNamespace(
                data_root=Path(tmp),
                resource_root=Path(tmp),
                notify=lambda *_args, **_kwargs: None,
                settings=lambda: {},
            )
            q = SessionQueue(ctx)
            added = q.add([{'modDir': str(Path(tmp) / 'modA'), 'name': 'modA'}])
            qid = added[0]['queueId']
            q._set_item(
                qid,
                status='error',
                error='boom',
                durationSec=12.3,
                finishedAt=1000.0,
                summary={'status': 'error', 'errorSummary': 'boom'},
            )
            self.assertEqual(q.retry_failed(), 1)
            snap = q.snapshot()[0]
            self.assertEqual(snap['status'], 'pending')
            self.assertNotIn('summary', snap)
            self.assertNotIn('durationSec', snap)
            self.assertNotIn('finishedAt', snap)


if __name__ == '__main__':
    unittest.main()
