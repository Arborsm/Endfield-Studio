import { describe, expect, it } from 'vitest';
import { sampleCyclicGradient } from '../../viewer/workshopOverlay';
import {
  countWorkshopEffects,
  createEmptyWorkshopSpec,
  mergePresetIntoSpec,
  normalizeWorkshopSpec,
} from './types';
import { formatKeyEventToEffHotkey } from './HotkeyRecorder';
import {
  clearWorkshopDraft,
  loadWorkshopDraft,
  normalizeDraftKey,
  saveWorkshopDraft,
} from './workshopDraft';
import {
  canRedoHistory,
  canUndoHistory,
  createInitialHistory,
  getCurrentSnapshot,
  jumpHistory,
  pushHistoryEntry,
  redoHistory,
  undoHistory,
} from './workshopHistory';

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

    // Merging material presets binds selectedPartId and merges staticEdits/liveControls cleanly
    const withSheer = mergePresetIntoSpec(
      remerged,
      {
        materialOverrides: [
          {
            partId: '',
            staticEdits: { 'float._EnableDither': '1', 'float._DitherTransparentAlpha': '0.48' },
            liveControls: [
              { id: 'SheerAlpha', property: '_DitherTransparentAlpha', kind: 'float', label: 'Opacity', min: 0.05, max: 1, default: 0.48 },
            ],
          },
        ],
      },
      'PartBody',
    );
    expect(withSheer.materialOverrides).toHaveLength(1);
    expect(withSheer.materialOverrides[0].partId).toBe('PartBody');
    expect(withSheer.materialOverrides[0].staticEdits['float._DitherTransparentAlpha']).toBe('0.48');
  });
});

describe('workshop full-coverage history engine', () => {
  it('tracks both spec mutations and part visibility toggles across undo, redo, and jump', () => {
    const baseSpec = createEmptyWorkshopSpec();
    let h = createInitialHistory({ spec: baseSpec, partVisibility: {} }, 'Init');
    expect(canUndoHistory(h)).toBe(false);
    expect(canRedoHistory(h)).toBe(false);

    // 1. Toggle a part off (visibility mutation)
    h = pushHistoryEntry(
      h,
      { spec: baseSpec, partVisibility: { Cloth01: false } },
      'Hide Cloth01',
      'visibility',
      undefined,
      1000,
    );
    expect(canUndoHistory(h)).toBe(true);
    expect(getCurrentSnapshot(h).partVisibility.Cloth01).toBe(false);

    // 2. Edit material spec while keeping visibility override intact
    const matSpec = normalizeWorkshopSpec({
      materialOverrides: [{ partId: 'PartCloth01', staticEdits: { 'float._Metallic': '0.8' }, liveControls: [] }],
    });
    h = pushHistoryEntry(
      h,
      { spec: matSpec, partVisibility: { Cloth01: false } },
      'Edit Cloth01 metallic',
      'material',
      'mat:PartCloth01',
      2000,
    );
    expect(h.entries).toHaveLength(3);

    // 3. Undo reverts material edit while preserving hidden Cloth01
    h = undoHistory(h);
    expect(getCurrentSnapshot(h).spec.materialOverrides).toHaveLength(0);
    expect(getCurrentSnapshot(h).partVisibility.Cloth01).toBe(false);
    expect(canRedoHistory(h)).toBe(true);

    // 4. Undo again reverts visibility back to initial state
    h = undoHistory(h);
    expect(getCurrentSnapshot(h).partVisibility).toEqual({});
    expect(canUndoHistory(h)).toBe(false);

    // 5. Redo and direct jump work cleanly
    h = redoHistory(h);
    expect(getCurrentSnapshot(h).partVisibility.Cloth01).toBe(false);
    h = jumpHistory(h, 2);
    expect(getCurrentSnapshot(h).spec.materialOverrides).toHaveLength(1);
    expect(canRedoHistory(h)).toBe(false);

    // 6. Branching after undo discards future entries
    h = undoHistory(h);
    h = pushHistoryEntry(
      h,
      { spec: baseSpec, partVisibility: { Cloth01: true } },
      'Show Cloth01',
      'visibility',
      undefined,
      3000,
    );
    expect(h.entries).toHaveLength(3);
    expect(canRedoHistory(h)).toBe(false);
    expect(getCurrentSnapshot(h).partVisibility.Cloth01).toBe(true);
  });

  it('coalesces rapid slider edits on the same control within the coalesce window', () => {
    const empty = createEmptyWorkshopSpec();
    let h = createInitialHistory({ spec: empty, partVisibility: {} }, 'Init');

    const s1 = normalizeWorkshopSpec({ dissolve: { ...empty.dissolve, enabled: true, seconds: 0.4 } });
    const s2 = normalizeWorkshopSpec({ dissolve: { ...empty.dissolve, enabled: true, seconds: 0.9 } });
    const s3 = normalizeWorkshopSpec({ dissolve: { ...empty.dissolve, enabled: true, seconds: 1.5 } });

    h = pushHistoryEntry(h, { spec: s1, partVisibility: {} }, 'Surface 0.4', 'surface', 'surface:edit', 1000);
    h = pushHistoryEntry(h, { spec: s2, partVisibility: {} }, 'Surface 0.9', 'surface', 'surface:edit', 1300);
    expect(h.entries).toHaveLength(2);
    expect(getCurrentSnapshot(h).spec.dissolve.seconds).toBeCloseTo(0.9, 5);

    // Outside the 650ms window -> creates a new history entry
    h = pushHistoryEntry(h, { spec: s3, partVisibility: {} }, 'Surface 1.5', 'surface', 'surface:edit', 2200);
    expect(h.entries).toHaveLength(3);
    expect(getCurrentSnapshot(h).spec.dissolve.seconds).toBeCloseTo(1.5, 5);
  });
});

describe('workshop hotkey recorder & draft persistence', () => {
  it('formats keyboard events into EFF hotkey strings', () => {
    expect(formatKeyEventToEffHotkey({ key: '9', code: 'Digit9', ctrlKey: true, shiftKey: true })).toBe(
      'CTRL+SHIFT+9',
    );
    expect(formatKeyEventToEffHotkey({ key: 'F8', code: 'F8' })).toBe('F8');
    expect(formatKeyEventToEffHotkey({ key: 'g', code: 'KeyG', altKey: true })).toBe('ALT+G');
    expect(formatKeyEventToEffHotkey({ key: 'Control', ctrlKey: true })).toBeNull();
    expect(formatKeyEventToEffHotkey({ key: 'Escape' })).toBe('__CANCEL__');
  });

  it('normalizes package paths and roundtrips draft persistence cleanly', () => {
    expect(normalizeDraftKey('C:\\Mods\\Demo\\')).toBe('c:/mods/demo');

    // Provide minimal in-memory localStorage mock in node vitest env
    const store = new Map<string, string>();
    const prevWindow = globalThis.window;
    Object.defineProperty(globalThis, 'window', {
      configurable: true,
      value: {
        localStorage: {
          getItem: (k: string) => store.get(k) ?? null,
          setItem: (k: string, v: string) => {
            store.set(k, v);
          },
          removeItem: (k: string) => {
            store.delete(k);
          },
        },
      },
    });
    try {
      const spec = normalizeWorkshopSpec({ dissolve: { ...createEmptyWorkshopSpec().dissolve, enabled: true } });
      expect(
        saveWorkshopDraft({
          packageDir: '/mods/Last_Rite/',
          spec,
          partVisibility: { base_hair_01: false },
          selectedPartId: 'base_hair_01',
          inspectorTab: 'glow',
          savedAt: 123456,
        }),
      ).toBe(true);

      const loaded = loadWorkshopDraft('/mods/Last_Rite');
      expect(loaded).not.toBeNull();
      expect(loaded!.spec.dissolve.enabled).toBe(true);
      expect(loaded!.partVisibility.base_hair_01).toBe(false);
      expect(loaded!.selectedPartId).toBe('base_hair_01');
      expect(loaded!.inspectorTab).toBe('glow');

      clearWorkshopDraft('/mods/Last_Rite');
      expect(loadWorkshopDraft('/mods/Last_Rite')).toBeNull();
    } finally {
      Object.defineProperty(globalThis, 'window', { configurable: true, value: prevWindow });
    }
  });
});
