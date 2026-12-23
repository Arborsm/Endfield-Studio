import { describe, expect, it } from 'vitest';
import { sampleCyclicGradient } from '../../viewer/workshopOverlay';
import {
  countWorkshopEffects,
  createEmptyWorkshopSpec,
  mergePresetIntoSpec,
  normalizeWorkshopSpec,
} from './types';

describe('workshop state & overlay helpers', () => {
  it('samples cyclic gradient stops seamlessly around loop boundaries', () => {
    const stops = [
      { pos: 0.0, color: '#ff0000' },
      { pos: 0.5, color: '#0000ff' },
    ];
    const [r0, g0, b0] = sampleCyclicGradient(stops, 0.0);
    expect(r0).toBeCloseTo(1, 3);
    expect(g0).toBeCloseTo(0, 3);
    expect(b0).toBeCloseTo(0, 3);

    const [r5, , b5] = sampleCyclicGradient(stops, 0.5);
    expect(r5).toBeCloseTo(0, 3);
    expect(b5).toBeCloseTo(1, 3);

    const [r75, , b75] = sampleCyclicGradient(stops, 0.75);
    expect(r75).toBeCloseTo(0.5, 2);
    expect(b75).toBeCloseTo(0.5, 2);
  });

  it('normalizes partial specs, merges presets idempotently, and counts effects', () => {
    const empty = createEmptyWorkshopSpec();
    expect(countWorkshopEffects(empty)).toBe(0);

    const norm = normalizeWorkshopSpec({ dissolve: { ...empty.dissolve, enabled: true } });
    expect(countWorkshopEffects(norm)).toBe(1);

    const merged = mergePresetIntoSpec(
      norm,
      {
        glowFlows: [
          {
            id: 'Neon',
            label: 'Neon',
            mode: 'v3_track',
            partId: '',
            duration: 3,
            steps: 24,
            sampleRate: 60,
            resolution: 1024,
            direction: 'horizontal',
            brightnessMin: 1,
            brightnessMax: 2,
            toggleKey: '',
            stops: [{ pos: 0, color: '#ff0088' }],
          },
        ],
        interacts: [
          {
            id: 'HeadPat',
            label: 'HeadPat',
            scope: 'mod',
            shape: 'sphere',
            bone: 'Bip001_Head',
            offset: [0, 0.08, 0],
            radius: 0.14,
            button: 'left',
            capture: 'drag',
            dragSpace: 'actor',
            maxDistance: 0.18,
            springStiffness: 140,
            springDamping: 16,
            strokeDecay: 1,
            pullEnabled: true,
            pullTargetBone: 'Bip001_Head',
            pullMode: 'rotate',
            pullMaxAngle: 20,
            pullMaxTranslate: 0.05,
            pullWeight: 1,
          },
        ],
      },
      'PartBody',
    );
    expect(merged.glowFlows[0].partId).toBe('PartBody');
    expect(countWorkshopEffects(merged)).toBe(3);

    // Re-applying same preset upserts rather than duplicating
    const remerged = mergePresetIntoSpec(merged, { glowFlows: merged.glowFlows }, 'PartBody');
    expect(remerged.glowFlows).toHaveLength(1);
  });
});
