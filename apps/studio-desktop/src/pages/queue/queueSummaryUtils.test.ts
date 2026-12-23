import { describe, expect, it } from 'vitest';
import type { ConversionExportSummary, QueueItemRecord } from '../../rpc/schema';
import {
  aggregateBatchSummary,
  buildBatchSummaryMarkdown,
  filterFinishedItems,
  formatBytesCompact,
  formatCountCompact,
  formatDuration,
} from './queueSummaryUtils';

function makeSummary(partial: Partial<ConversionExportSummary> = {}): ConversionExportSummary {
  return {
    status: 'done',
    targetEcosystem: 'eff',
    durationSec: 45,
    exportSeconds: 40,
    reportPath: '/tmp/report.json',
    outputDir: '/tmp/out',
    installedDir: null,
    scriptVersion: 3,
    lodLevels: [0, 1, 2, 3],
    counts: {
      meshes: 20,
      materials: 30,
      textures: 10,
      effects: 0,
      bindings: 20,
      totalVertices: 100000,
      totalTriangles: 150000,
      switches: 5,
      switchesUnmapped: 0,
      shapeControls: 2,
      drivenShapes: 0,
      pixelCutouts: 3,
      geometryCutouts: 1,
      nativeIbOverrides: 0,
      boneDragInteracts: 2,
      materialSliderParams: 4,
      materialSliderRules: 4,
      repairedTriangles: 12,
      transcodedDds: 1,
      prunedSwitches: 2,
      dedupedResources: 8,
      dedupedBytes: 2 * 1024 * 1024,
      skippedUnmodified: 1,
      hiddenTargets: 0,
      unmappedComponents: 0,
      postExportFailures: 0,
      shaderVariantsCollapsed: 0,
      shaderVariantsDropped: 0,
    },
    features: [
      { id: 'eff_script_v3', tone: 'accent', detail: 'v3' },
      { id: 'bone_drag_3d', tone: 'accent', count: 2, detail: 'chest' },
    ],
    adapters: [
      {
        name: 'rabbitfx_textures',
        status: 'applied',
        enabled: true,
        appliedCount: 3,
        addedParts: 0,
        removedParts: 0,
        downgradeCount: 0,
        warningCount: 0,
        reason: 'Mapped 3 textures',
        highlights: ['Mapped 3 textures'],
      },
      {
        name: 'body_base',
        status: 'skipped',
        enabled: true,
        appliedCount: 0,
        addedParts: 0,
        removedParts: 0,
        downgradeCount: 0,
        warningCount: 0,
        reason: 'skipped',
        highlights: [],
      },
    ],
    diagnostics: [],
    warningCount: 0,
    errorCount: 0,
    skippedTargets: [],
    hiddenTargets: [],
    errorSummary: '',
    errorLines: [],
    ...partial,
  };
}

describe('queueSummaryUtils', () => {
  it('formats durations, bytes, and compact counts cleanly', () => {
    expect(formatDuration(null)).toBe('—');
    expect(formatDuration(0.4)).toBe('<1s');
    expect(formatDuration(42)).toBe('42s');
    expect(formatDuration(135)).toBe('2m 15s');
    expect(formatDuration(3720)).toBe('1h 02m');
    expect(formatBytesCompact(0)).toBe('0 B');
    expect(formatBytesCompact(1536)).toBe('1.5 KB');
    expect(formatBytesCompact(3 * 1024 * 1024)).toBe('3.0 MB');
    expect(formatCountCompact(12500)).toBe('12.5k');
  });

  it('aggregates batch counts, adapters, features, warnings, and filters finished items', () => {
    const items: QueueItemRecord[] = [
      {
        queueId: 'q1',
        name: 'Mod A',
        modDir: '/mods/a',
        status: 'done',
        summary: makeSummary({ warningCount: 2 }),
      },
      {
        queueId: 'q2',
        name: 'Mod B',
        modDir: '/mods/b',
        status: 'error',
        error: 'Blender exited with code 1',
        summary: makeSummary({
          status: 'error',
          durationSec: 15,
          warningCount: 0,
          errorCount: 1,
          errorSummary: 'Blender exited with code 1',
          features: [],
          adapters: [
            {
              name: 'effect_diagnostics',
              status: 'warning',
              enabled: true,
              appliedCount: 0,
              addedParts: 0,
              removedParts: 0,
              downgradeCount: 1,
              warningCount: 1,
              reason: '1 unsupported shader',
              highlights: [],
            },
          ],
        }),
      },
      {
        queueId: 'q3',
        name: 'Mod C',
        modDir: '/mods/c',
        status: 'pending',
      },
    ];

    const rollup = aggregateBatchSummary(items);
    expect(rollup.total).toBe(3);
    expect(rollup.finishedCount).toBe(2);
    expect(rollup.succeededCount).toBe(1);
    expect(rollup.failedCount).toBe(1);
    expect(rollup.pendingCount).toBe(1);
    expect(rollup.warningItemCount).toBe(2);
    expect(rollup.totalWarnings).toBe(2);
    expect(rollup.totalErrors).toBe(1);
    expect(rollup.totalDurationSec).toBe(60);
    expect(rollup.totalMeshes).toBe(20);
    expect(rollup.totalDedupedBytes).toBe(2 * 1024 * 1024);
    expect(rollup.adapters.map((a) => a.name)).toEqual(['rabbitfx_textures', 'effect_diagnostics']);
    expect(rollup.features.map((f) => f.id)).toEqual(['bone_drag_3d', 'eff_script_v3']);

    expect(filterFinishedItems(items, 'all')).toHaveLength(2);
    expect(filterFinishedItems(items, 'done').map((i) => i.queueId)).toEqual(['q1']);
    expect(filterFinishedItems(items, 'error').map((i) => i.queueId)).toEqual(['q2']);
    expect(filterFinishedItems(items, 'warnings').map((i) => i.queueId)).toEqual(['q1', 'q2']);

    const md = buildBatchSummaryMarkdown(rollup, (id) => id, (n) => n);
    expect(md).toContain('1 succeeded / 1 failed');
    expect(md).toContain('| Mod A | OK |');
    expect(md).toContain('| Mod B | FAIL |');
  });
});
