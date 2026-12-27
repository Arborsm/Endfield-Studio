"""EFF v2.0.41 performance report import and comparison tests."""
from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from pathlib import Path

from tests import _bootstrap  # noqa: F401
from studio.ecosystems.eff.performance_report import (
    PerformanceReportError,
    compare_performance_files,
    import_performance_file,
    parse_eff_log,
    parse_json_report,
    parse_text_report,
)
from studio.server.context import ServerContext
from studio.server.methods import texture_perf
from studio.server.rpc import JsonRpcError


def _report(**overrides):
    report = {
        'effVersion': '2.0.41',
        'modsHidden': False,
        'inLoading': False,
        'verdict': {
            'kind': 0,
            'headlineZh': '运行健康',
            'headlineEn': 'Healthy',
            'detailZh': '帧时与显存均在安全区间',
            'detailEn': 'Frame time and VRAM are within safe limits',
        },
        'metrics': {
            'fps': 60.0,
            'avgFrameMs': 16.67,
            'p95FrameMs': 17.0,
            'p99FrameMs': 18.0,
            'p1LowFps': 55.0,
            'maxFrameMs': 20.0,
            'effAvgMs': 0.1,
            'effPeakMs': 0.2,
            'effSharePct': 0.6,
            'ramWorkingSetMb': 1000.0,
            'ramPrivateMb': 900.0,
            'vramAvailable': True,
            'vramUsedMb': 5000.0,
            'vramBudgetMb': 8000.0,
            'texStreamAvailable': True,
            'texStreamActive': True,
            'texCurrentMb': 1000.0,
            'texNonStreamMb': 100.0,
            'texDesiredMb': 1100.0,
            'texTargetMb': 1000.0,
            'texBudgetMb': 2000.0,
        },
        'buckets': [
            {'name': name, 'avgMs': 0.1, 'peakMs': 0.2}
            for name in (
                'Reload / Scene', 'Input / 3D Inter', 'Animation / Rig', 'Shapes / Parts',
                'Cloth / Physics', 'Surface / Mat', 'Stage / Audio', 'Mod Demand Load',
            )
        ],
        'mods': [{
            'id': 'demo',
            'label': 'Demo Mod',
            'activeInScene': True,
            'estimatedVramBytes': 104857600,
            'maxTextureDim': 4096,
            'totalMeshVertices': 1234,
            'totalBlendShapes': 2,
            'boundRenderers': 4,
            'recentPrepMs': 1.5,
            'recentHeaderMs': 0.5,
            'recentMaterialMs': 0.2,
            'recentTextureMs': 0.1,
        }],
        'demandLoads': [{
            'bundleHash': 2882343476,
            'mods': 'Demo Mod',
            'prepareMs': 10.5,
            'headerReadMs': 1.0,
            'materialBuildMs': 2.0,
            'texturePrepMs': 3.0,
            'openedHeaders': 2,
            'materials': 1,
        }],
    }
    for key, value in overrides.items():
        if key == 'metrics':
            report['metrics'].update(value)
        else:
            report[key] = value
    return report


def _text_report(*, fps='60.0', extra_mods='', include_fps=True):
    lines = [
        '=== EFF Performance & Stutter Diagnostic Report ===',
        'EFF Version: 2.0.41',
        'Mods Hidden: no | In Loading: no',
        'Verdict: 运行健康 (Healthy)',
        'Detail:  帧时与显存均在安全区间',
        '',
    ]
    if include_fps:
        lines.append(
            f'FPS: {fps} | Avg: 16.67 ms | P95: 17.00 ms | P99: 18.00 ms | 1% Low: 55.0 FPS | Max: 20.00 ms'
        )
    lines.extend([
        'EFF CPU: avg 0.100 ms (0.6% of frame) | peak 0.200 ms | Hitches (recent/total): 1 / 2',
        'Process RAM: WorkingSet 1000.0 MB | Private 900.0 MB',
        'DXGI Local VRAM: 5000.0 / 8000.0 MB (62.5%) | Active Mod Est: 100.0 MB | Installed Est: 200.0 MB',
        'Unity Texture Streaming (all game textures): active=1 | current 1000.0 MB | nonStream 100.0 MB '
        '| desired 1100.0 MB | target 1000.0 MB | budget 2000.0 MB | starved=0',
        '',
        '--- EFF Subsystem Breakdown (Avg / Peak ms) ---',
    ])
    for name in (
        'Reload / Scene', 'Input / 3D Inter', 'Animation / Rig', 'Shapes / Parts',
        'Cloth / Physics', 'Surface / Mat', 'Stage / Audio', 'Mod Demand Load',
    ):
        lines.append(f'  {name:<20} : avg  0.100 ms | peak  0.200 ms')
    lines.extend([
        '',
        '--- Runtime Resource Counters ---',
        '  boundRenderers=1 lazy=2 compositorRecords=3 pooledClones=4 hooks(vis=5 mat=6 blk=7 pd=8)',
        '  materialBound=9 dissolveTex=10 globalClothRoots=11 globalClothBindings=12 pointerRoots=13',
        '  liveParts=14 liveUI=15 liveClones=16',
        '',
        '--- Top Mods (Resource & Rule Ledger) ---',
        '  #01 Demo Mod                         | IN-SCENE | VRAM ~  100.0 MB (max 4096px, 8K:0 4K:1) '
        '| verts 1234 | shapes 2 | ren 4 | rules(cloth:1 pose:0 ren:1 int:0) | prep 1.5ms',
        extra_mods,
        '',
        '--- Recent Hitch Snapshots ---',
        '  frame=1 frameMs=20.0 effMs=0.2 topBucket=Shapes / Parts loading=0 hidden=0 demand=0 topMod=Demo Mod',
        '',
        '--- Recent Mod Demand Loads (Total / Headers / Materials / Textures ms) ---',
        '  bundle=ABCD1234 total=10.5ms (hdr=1.0 mat=2.0 tex=3.0) headers=2 mats=1 mods=Demo Mod',
    ])
    return '\n'.join(lines) + '\n'


def _log_report():
    return '\n'.join([
        '[12:00:00.000] [pid=100 tid=1] [BUILD] resource-directory-entry v2.0.41 pid=100 '
        'effVersion=2.0.41 package-contract=structures',
        '[12:00:05.000] [pid=100 tid=1] [EFF-FRAME-PERF] frame=1 modsHidden=0 frames=300 '
        'avgFps=60.0 p95Ms=17.00 p99Ms=18.00 maxMs=20.00 effMs=0.100 '
        '(reload=0.010 input=0.020 anim=0.030 shapes=0.040 surface=0.050 post=0.060) '
        'bound=4 lazy=1 hooks(vis=1 mat=0 blk=0 pd=0) pooledClones=0',
        '[12:00:06.000] [pid=100 tid=1] [STAGE-PERF] slots=2 spawned=2 clothChains=1 clothBones=10 '
        'syncMs=0.100 poseMs=0.200 clothMs=0.300 pinMs=0.400 gizmoMs=0.500 totalMs=1.500 maxMs=2.000',
        '[12:00:07.000] [pid=100 tid=1] [STAGE-SCENE-ACTORS] squad=3 visible=2 '
        'actors=game:npc_a,game:npc_b',
    ]) + '\n'


def _runtime_stats_log():
    return '\n'.join([
        '[12:00:00.000] [pid=100 tid=1] [BUILD] resource-directory-entry v2.0.41 pid=100 effVersion=2.0.41',
        '[12:00:01.000] [pid=100 tid=1] [MOD-DDS] root=C:\\Games\\Endfield\\plugin\\mods\\My Mod file=textures\\a.dds '
        'original=8192x8192 effective=2048x2048 format=4 mips=1 encodedBytes=16777216 originalBytes=268435456 '
        'cap=2048 capUnmet=1 vramHint=uncompressed-rgba32-4x-vram',
        '[12:00:02.000] [pid=100 tid=1] [MOD-DDS] root=C:\\Games\\Endfield\\plugin\\mods\\My Mod file=textures\\a.dds '
        'original=8192x8192 effective=2048x2048 format=4 mips=1 encodedBytes=16777216 originalBytes=268435456 '
        'cap=2048 capUnmet=1 vramHint=uncompressed-rgba32-4x-vram',
        '[12:00:03.000] [pid=100 tid=1] [MOD-DDS] root=C:\\Games\\Endfield\\plugin\\mods\\My Mod file=textures\\b.dds '
        'original=2048x2048 effective=2048x2048 format=4 mips=1 encodedBytes=1048576 originalBytes=1048576 '
        'cap=2048 capUnmet=0 vramHint=ok',
        '[12:00:04.000] [pid=100 tid=1] [MOD-DDS-SOURCE-FALLBACK] root=C:\\Games\\Endfield\\plugin\\mods\\My Mod '
        'file=textures\\c.dds size=4096x4096 format=10 mips=1 encodedBytes=8388608 cap=2048 '
        'source=assets/x.dds reason=no-usable-capped-mip action=reexport-with-mips',
        '[12:00:05.000] [pid=100 tid=1] [DEMAND-MATERIAL-SWITCH] bundle=My Mod merged=2 lazyParts=3 '
        'outgoing=4 eagerMaterialUses=5',
        '[12:00:06.000] [pid=100 tid=1] [DEMAND-LIFETIME-RECLAIM] scope=1 key=0123456789ABCDEF retired=2 '
        'authoredInput=3 preparedRoot=4 activeProxy=1 liveRoots=2 graphInputs=5->3 evictedViews=6 '
        'evictedViewBytes=8192 evictedDependencyNodes=7 releasedMods=1 catalogMeshes=8 catalogTextures=9 '
        'catalogMaterials=10 catalogPhysics=0 materialVariants=11 logicalDependencies=12',
        '[12:00:07.000] [pid=100 tid=1] [NPC-MOD-OVERLAY-REQ] scope=stage char=chr_1 origMeshes=2 plans=1 '
        'parts=3 skips=0',
        '[12:00:08.000] [pid=100 tid=1] [NPC-MOD-OVERLAY-APPLIED] scope=stage char=chr_1 targets=2 parts=3 '
        'skips=0 matchedBones=4/5 matCustom=1 matVanilla=1 shapesBound=2',
        '[12:00:09.000] [pid=100 tid=1] [NPC-MOD-OVERLAY-GAP] scope=stage char=chr_1 mod=x part=p '
        'reason=part disk worker unavailable',
        '[12:00:10.000] [pid=100 tid=1] [GAME-TEXTURE-MEMORY] frame=10 streamingActive=1 budgetMB=2048.5 '
        'currentBytes=1073741824 desiredBytes=1200000000 targetBytes=1100000000 hasDesired=1 hasTarget=1 '
        'scope=allGameTextures',
        '[12:00:11.000] [pid=100 tid=1] [GAME-TEXTURE-MEMORY] frame=20 streamingActive=1 budgetMB=2048.5 '
        'currentBytes=1610612736 desiredBytes=1200000000 targetBytes=1100000000 hasDesired=1 hasTarget=1 '
        'scope=allGameTextures',
        '[12:00:12.000] [pid=100 tid=1] [GAME-TEXTURE-MEMORY] disabled=1 reason=not ready',
        '[12:00:13.000] [pid=100 tid=1] [CONTROL-STATE-GAP] load=mod-id reason=bad state',
        '[12:00:14.000] [pid=100 tid=1] [CONTROL-STATE-ERROR] save=mod-id reason=bad write',
        '[12:00:15.000] [pid=100 tid=1] [CONTROL-STATE-REJECT] stageCapture=mod-id reason=bad request',
    ]) + '\n'


class PerformanceReportParserTests(unittest.TestCase):
    def test_json_report_preserves_measured_fields_and_marks_missing_window_metadata(self):
        report, warnings = parse_json_report(json.dumps(_report()))
        self.assertEqual(report['format'], 'json')
        self.assertEqual(report['effVersion'], '2.0.41')
        self.assertEqual(report['metrics']['fps'], 60.0)
        self.assertEqual(report['metrics']['vramUsedMb'], 5000.0)
        self.assertEqual(len(report['buckets']), 8)
        self.assertEqual(report['mods'][0]['id'], 'demo')
        self.assertEqual(report['demandLoads'][0]['bundleHash'], 2882343476)
        self.assertIn('report-no-window-metadata', [w['code'] for w in warnings])

    def test_json_report_missing_metric_is_rejected_instead_of_zero_filled(self):
        broken = _report()
        del broken['metrics']['p99FrameMs']
        with self.assertRaisesRegex(PerformanceReportError, 'p99FrameMs'):
            parse_json_report(json.dumps(broken))

    def test_json_report_non_finite_metric_is_rejected(self):
        raw = json.dumps(_report()).replace('"p99FrameMs": 18.0', '"p99FrameMs": NaN')
        with self.assertRaisesRegex(PerformanceReportError, 'not finite'):
            parse_json_report(raw)

    def test_json_report_missing_visibility_booleans_is_rejected(self):
        broken = _report()
        del broken['modsHidden']
        with self.assertRaisesRegex(PerformanceReportError, 'modsHidden'):
            parse_json_report(json.dumps(broken))

    def test_text_report_parses_metrics_buckets_mods_demand_and_counters(self):
        report, warnings = parse_text_report(_text_report())
        self.assertEqual(report['format'], 'text')
        self.assertEqual(report['metrics']['fps'], 60.0)
        self.assertEqual(report['metrics']['p1LowFps'], 55.0)
        self.assertTrue(report['metrics']['vramAvailable'])
        self.assertTrue(report['metrics']['texStreamActive'])
        self.assertEqual(len(report['buckets']), 8)
        self.assertEqual(report['mods'][0]['label'], 'Demo Mod')
        self.assertTrue(report['mods'][0]['activeInScene'])
        self.assertEqual(report['demandLoads'][0]['mods'], 'Demo Mod')
        self.assertEqual(report['extras']['counters']['boundRenderers'], 1)
        self.assertEqual(report['extras']['activeModVramEstMb'], 100.0)
        self.assertIn('report-no-window-metadata', [w['code'] for w in warnings])

    def test_text_report_without_fps_metrics_is_rejected(self):
        with self.assertRaisesRegex(PerformanceReportError, 'FPS'):
            parse_text_report(_text_report(include_fps=False))

    def test_text_report_missing_hidden_or_loading_state_is_rejected(self):
        broken = _text_report().replace('Mods Hidden: no | In Loading: no\n', '')
        with self.assertRaisesRegex(PerformanceReportError, 'Mods Hidden'):
            parse_text_report(broken)

    def test_text_mod_breakdown_absent_from_txt_uses_sentinel_not_zero(self):
        report, _warnings = parse_text_report(_text_report())
        self.assertEqual(report['mods'][0]['recentHeaderMs'], -1.0)
        self.assertEqual(report['mods'][0]['recentMaterialMs'], -1.0)
        self.assertEqual(report['verdict']['kind'], -1)

    def test_log_parser_extracts_windows_and_actor_aggregate_caveats(self):
        summary, warnings = parse_eff_log(_log_report())
        self.assertEqual(summary['activePid'], 100)
        self.assertEqual(summary['sessions'][0]['effVersion'], '2.0.41')
        self.assertEqual(summary['frameWindows'][0]['avgFps'], 60.0)
        self.assertEqual(summary['frameWindows'][0]['buckets']['shapes'], 0.04)
        self.assertEqual(summary['stagePerf'][0]['totalMs'], 1.5)
        self.assertEqual(summary['sceneActors'][0]['actors'], ['game:npc_a', 'game:npc_b'])
        codes = [warning['code'] for warning in warnings]
        self.assertIn('log-actor-aggregate', codes)
        self.assertIn('log-time-of-day', codes)
        self.assertIn('log-sampled-window', codes)
        self.assertIn('log-actor-no-attribution', codes)

    def test_runtime_log_stats_dedup_paths_and_sampling_caveats(self):
        summary, warnings = parse_eff_log(_runtime_stats_log())
        self.assertEqual(summary['modDds']['rows'], 3)
        self.assertEqual(summary['modDds']['uniqueFiles'], 2)
        self.assertEqual(summary['modDds']['duplicateRows'], 1)
        roots = summary['modDds']['roots']
        self.assertEqual(len(roots), 1)
        self.assertEqual(roots[0]['root'], 'My Mod')
        self.assertEqual(roots[0]['files'], 2)
        self.assertEqual(roots[0]['encodedBytes'], 17825792)
        self.assertEqual(roots[0]['originalBytes'], 269484032)
        self.assertEqual(roots[0]['capUnmetFiles'], 1)
        self.assertEqual(roots[0]['vramHints']['uncompressed-rgba32-4x-vram'], 1)
        self.assertEqual(roots[0]['vramHints']['ok'], 1)
        self.assertNotIn('C:\\Games', json.dumps(summary))

        fallback = summary['modDdsFallbacks']
        self.assertEqual(fallback['total'], 1)
        self.assertEqual(fallback['rows'][0]['file'], 'c.dds')
        self.assertEqual(fallback['rows'][0]['width'], 4096)
        self.assertEqual(fallback['rows'][0]['encodedBytes'], 8388608)
        self.assertEqual(fallback['rows'][0]['reason'], 'no-usable-capped-mip')

        switches = summary['demandMaterialSwitches']
        self.assertEqual(switches['total'], 1)
        self.assertEqual(switches['totalMerged'], 2)
        self.assertEqual(switches['totalLazyParts'], 3)
        self.assertEqual(switches['rows'][0]['bundle'], 'My Mod')

        reclaim = summary['demandLifetimeReclaim']
        self.assertEqual(reclaim['count'], 1)
        self.assertEqual(reclaim['latest']['graphInputsBefore'], 5)
        self.assertEqual(reclaim['latest']['graphInputsAfter'], 3)
        self.assertEqual(reclaim['latest']['evictedViewBytes'], 8192)

        npc = summary['npcModOverlay']
        self.assertEqual(npc['total'], 3)
        self.assertEqual(npc['counts']['req'], 1)
        self.assertEqual(npc['counts']['applied'], 1)
        self.assertEqual(npc['counts']['gap'], 1)
        self.assertEqual(npc['lastApplied']['matchedBones'], 4)
        self.assertEqual(npc['lastApplied']['matchedBonesTotal'], 5)
        self.assertEqual(npc['recentGaps'][0]['reason'], 'part disk worker unavailable')

        memory = summary['gameTextureMemory']
        self.assertEqual(memory['samples'], 2)
        self.assertEqual(memory['disabled'], 1)
        self.assertEqual(memory['peakCurrentBytes'], 1610612736)
        self.assertEqual(memory['peakBudgetMb'], 2048.5)
        self.assertEqual(memory['latestCurrentBytes'], 1610612736)

        control = summary['controlState']
        self.assertEqual(control['gap'], 1)
        self.assertEqual(control['error'], 1)
        self.assertEqual(control['reject'], 1)
        self.assertEqual(control['total'], 3)
        self.assertEqual(control['byKind']['load'], 1)
        self.assertEqual(control['byKind']['save'], 1)
        self.assertEqual(control['byKind']['stageCapture'], 1)

        codes = [warning['code'] for warning in warnings]
        self.assertIn('log-mod-dds-selective', codes)
        self.assertIn('log-game-texture-sampled', codes)
        self.assertIn('log-paths-basename', codes)
        self.assertIn('log-npc-overlay-events', codes)
        self.assertIn('log-control-state-events', codes)

    def test_log_parser_reports_production_log_without_perf_windows(self):
        summary, warnings = parse_eff_log(
            '[12:00:00.000] [pid=7 tid=1] [BUILD] resource-directory-entry v2.0.41 pid=7 effVersion=2.0.41\n'
            '[12:00:01.000] [pid=7 tid=1] [ENTRY-STARTUP-COST] compiledSetMs=1.0\n'
        )
        self.assertEqual(summary['frameWindows'], [])
        self.assertIn('log-no-perf-windows', [warning['code'] for warning in warnings])

    def test_import_detects_eff_log_txt_without_report_header(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'eff_log.txt'
            path.write_text(_log_report(), encoding='utf-8')
            result = import_performance_file(path)
        self.assertEqual(result['file']['kind'], 'log')
        self.assertIsNone(result['report'])
        self.assertEqual(result['log']['activePid'], 100)

    def test_import_detects_txt_report_by_header(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'eff_perf_report_20261227_120000.txt'
            path.write_text(_text_report(), encoding='utf-8')
            result = import_performance_file(path)
        self.assertEqual(result['file']['kind'], 'text')
        self.assertIsNone(result['log'])
        self.assertEqual(result['report']['metrics']['fps'], 60.0)


class PerformanceComparisonTests(unittest.TestCase):
    def _write(self, root: Path, name: str, data: dict) -> Path:
        path = root / name
        path.write_text(json.dumps(data), encoding='utf-8')
        return path

    def _compare(self, baseline: Path, optimized: Path, **context):
        values = {
            'scene': 'S01 hub',
            'party': 'Endministrator / Chen',
            'view': 'third-person, same camera',
            'variable': 'texture tier smart -> 4k',
            'confirmed_single_variable': True,
        }
        values.update(context)
        return compare_performance_files(baseline, optimized, **values)

    def test_comparison_produces_only_measured_deltas(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            baseline = self._write(root, 'baseline.json', _report())
            optimized = self._write(
                root, 'optimized.json',
                _report(metrics={'fps': 66.0, 'vramUsedMb': 4500.0, 'avgFrameMs': 15.15}),
            )
            result = self._compare(baseline, optimized)
        self.assertTrue(result['comparable'])
        rows = {row['key']: row for row in result['metrics']}
        self.assertEqual(rows['fps']['baseline'], 60.0)
        self.assertEqual(rows['fps']['optimized'], 66.0)
        self.assertAlmostEqual(rows['fps']['delta'], 6.0)
        self.assertAlmostEqual(rows['fps']['deltaPct'], 10.0)
        self.assertAlmostEqual(rows['vramUsedMb']['delta'], -500.0)
        self.assertEqual(rows['fps']['direction'], 'higher-better')
        self.assertIn('comparison-potentially-partial', [w['code'] for w in result['warnings']])
        self.assertIn('comparison-context-user-attested', [w['code'] for w in result['warnings']])

    def test_unconfirmed_single_variable_blocks_deltas(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            baseline = self._write(root, 'baseline.json', _report())
            optimized = self._write(root, 'optimized.json', _report(metrics={'fps': 66.0}))
            result = self._compare(baseline, optimized, confirmed_single_variable=False)
        self.assertFalse(result['comparable'])
        self.assertEqual(result['metrics'], [])
        self.assertIn(
            'comparison-single-variable-not-confirmed',
            [w['code'] for w in result['warnings']],
        )

    def test_missing_context_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            baseline = self._write(root, 'baseline.json', _report())
            optimized = self._write(root, 'optimized.json', _report())
            with self.assertRaisesRegex(PerformanceReportError, 'scene'):
                self._compare(baseline, optimized, scene='   ')

    def test_hidden_mods_block_comparison(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            baseline = self._write(root, 'baseline.json', _report(modsHidden=True))
            optimized = self._write(root, 'optimized.json', _report())
            result = self._compare(baseline, optimized)
        self.assertFalse(result['comparable'])
        self.assertIn('comparison-mods-hidden', [w['code'] for w in result['warnings']])

    def test_zero_frame_measurements_block_comparison(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            baseline = self._write(
                root, 'baseline.json',
                _report(metrics={'fps': 0.0, 'avgFrameMs': 0.0}),
            )
            optimized = self._write(root, 'optimized.json', _report())
            result = self._compare(baseline, optimized)
        self.assertFalse(result['comparable'])
        self.assertIn('comparison-no-frame-measurements', [w['code'] for w in result['warnings']])

    def test_log_input_cannot_be_compared_as_a_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            baseline = root / 'eff_log.txt'
            baseline.write_text(_log_report(), encoding='utf-8')
            optimized = self._write(root, 'optimized.json', _report())
            result = self._compare(baseline, optimized)
        self.assertFalse(result['comparable'])
        self.assertIn('comparison-requires-reports', [w['code'] for w in result['warnings']])
        self.assertEqual(result['metrics'], [])

    def test_unavailable_vram_is_null_not_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            baseline = self._write(
                root, 'baseline.json',
                _report(metrics={'vramAvailable': False, 'vramUsedMb': 0.0, 'vramBudgetMb': 0.0}),
            )
            optimized = self._write(root, 'optimized.json', _report())
            result = self._compare(baseline, optimized)
        rows = {row['key']: row for row in result['metrics']}
        self.assertIsNone(rows['vramUsedMb']['baseline'])
        self.assertIsNone(rows['vramUsedMb']['optimized'])
        self.assertIsNone(rows['vramUsedMb']['delta'])
        self.assertIn('vram-unavailable', [w['code'] for w in result['warnings']])

    def test_same_file_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            baseline = self._write(root, 'baseline.json', _report())
            with self.assertRaisesRegex(PerformanceReportError, 'different files'):
                self._compare(baseline, baseline)

    def test_version_difference_is_warned_but_measured(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            baseline = self._write(root, 'baseline.json', _report())
            optimized = self._write(root, 'optimized.json', _report(effVersion='2.0.42'))
            result = self._compare(baseline, optimized)
            warnings = import_performance_file(optimized)['warnings']
        self.assertTrue(result['comparable'])
        codes = [w['code'] for w in result['warnings']]
        self.assertIn('comparison-version-differs', codes)
        self.assertIn('report-version-differs', codes)
        self.assertIn('report-version-differs', [w['code'] for w in warnings])


class TexturePerfRpcTests(unittest.TestCase):
    def _ctx(self, root: Path) -> ServerContext:
        sink = io.BytesIO()
        self.addCleanup(sink.close)
        return ServerContext(root, root, sink)

    def _write(self, root: Path, name: str, text: str) -> Path:
        path = root / name
        path.write_text(text, encoding='utf-8')
        return path

    def test_registers_import_and_compare_methods(self):
        registry: dict = {}
        texture_perf.register(registry)
        self.assertEqual(set(registry), {'texturePerf.import', 'texturePerf.compare'})

    def test_import_reads_local_report_without_disclosing_absolute_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            report = self._write(root, 'eff_perf_report_1.json', json.dumps(_report()))
            ctx = self._ctx(root)
            registry: dict = {}
            texture_perf.register(registry)
            result = registry['texturePerf.import'](ctx, {'path': str(report)})
        self.assertEqual(result['file']['fileName'], 'eff_perf_report_1.json')
        self.assertEqual(result['report']['metrics']['fps'], 60.0)
        self.assertNotIn(str(root), json.dumps(result))

    def test_import_rejects_relative_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write(root, 'eff_perf_report_1.json', json.dumps(_report()))
            ctx = self._ctx(root)
            registry: dict = {}
            texture_perf.register(registry)
            with self.assertRaises(JsonRpcError) as raised:
                registry['texturePerf.import'](ctx, {'path': 'eff_perf_report_1.json'})
        self.assertIn('absolute', raised.exception.message)

    def test_import_rejects_unsupported_extension_and_non_report_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ctx = self._ctx(root)
            registry: dict = {}
            texture_perf.register(registry)
            binary = self._write(root, 'payload.bin', 'nope')
            with self.assertRaises(JsonRpcError):
                registry['texturePerf.import'](ctx, {'path': str(binary)})
            text = self._write(root, 'notes.txt', 'not an EFF report\n')
            with self.assertRaises(JsonRpcError) as raised:
                registry['texturePerf.import'](ctx, {'path': str(text)})
        self.assertIn('log', raised.exception.message.lower())

    def test_compare_rpc_returns_guards_and_measured_metrics(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            baseline = self._write(root, 'baseline.json', json.dumps(_report()))
            optimized = self._write(
                root, 'optimized.json',
                json.dumps(_report(metrics={'fps': 66.0})),
            )
            ctx = self._ctx(root)
            registry: dict = {}
            texture_perf.register(registry)
            result = registry['texturePerf.compare'](ctx, {
                'baselinePath': str(baseline),
                'optimizedPath': str(optimized),
                'context': {
                    'scene': 'S01 hub',
                    'party': 'Endministrator',
                    'view': 'same camera',
                    'variable': 'texture optimization',
                    'confirmedSingleVariable': True,
                },
            })
        self.assertTrue(result['comparable'])
        self.assertAlmostEqual(
            {row['key']: row for row in result['metrics']}['fps']['delta'],
            6.0,
        )


if __name__ == '__main__':
    unittest.main()
