import { describe, expect, it } from 'vitest';
import type { LibraryConflicts } from '../../rpc/schema';
import type { LibraryItem } from './libraryTypes';
import {
  remapConflictsForDisplay,
  type ConflictDisplayTarget,
} from './libraryConflicts';

const OTHER = '其他 / 未分组';

function item(id: string, charDisplay: string, charId = 'char'): LibraryItem {
  return {
    ecosystem: 'eff', path: id, id, name: id,
    enabled: true, inActiveDir: true, managed: true, charId, charDisplay,
    sizeMb: 0, switchCount: 0, preview: null, previewFull: null, meta: {},
  };
}

function group(id: string, label: string): ConflictDisplayTarget {
  return { key: `group:${id}`, label, groupId: id };
}

function char(label: string, id = label): ConflictDisplayTarget {
  return { key: `char:${id}`, label, charLabel: label };
}

function rawConflict(mods: string[], character = mods[0]): LibraryConflicts {
  return {
    byCharacter: {
      [character]: {
        character,
        sameEcosystem: true,
        activeCount: mods.length,
        mods,
      },
    },
    byModId: {},
    totalConflicts: 1,
  };
}

function targets(map: Record<string, ConflictDisplayTarget | null>) {
  return (entry: LibraryItem) => map[entry.id] ?? null;
}

describe('remapConflictsForDisplay', () => {
  it('remaps every mod to its shared custom group and counts one conflict', () => {
    const entries = [item('A', OTHER, 'other'), item('B', OTHER, 'other')];
    const mapped = remapConflictsForDisplay(
      rawConflict(['A', 'B'], 'Katsu'),
      entries,
      targets({ A: group('g1', 'katsu'), B: group('g1', 'katsu') }),
      OTHER,
    );
    const conflicts = Object.values(mapped?.byCharacter ?? {});
    expect(conflicts).toHaveLength(1);
    expect(conflicts[0]).toMatchObject({
      character: 'katsu',
      groupId: 'g1',
      mods: ['A', 'B'],
      activeCount: 2,
    });
    expect(mapped?.byModId.A).toMatchObject({ character: 'katsu', otherMods: ['B'] });
    expect(mapped?.totalConflicts).toBe(1);
  });

  it('keeps a conflict whose mods split across different display groups', () => {
    const entries = [item('A', 'Katsu'), item('B', 'Katsu')];
    const mapped = remapConflictsForDisplay(
      rawConflict(['A', 'B'], 'Katsu'),
      entries,
      targets({
        A: group('g1', 'katsu'),
        B: group('g2', 'katsu-alt'),
      }),
      OTHER,
    );
    const conflicts = Object.values(mapped?.byCharacter ?? {});
    expect(conflicts).toHaveLength(1);
    expect(conflicts[0].character).toBe('katsu / katsu-alt');
    expect(conflicts[0].mods).toEqual(['A', 'B']);
    // Split targets cannot be navigated by one group/char: only the IDs work.
    expect(conflicts[0].groupId).toBeUndefined();
    expect(conflicts[0].charLabel).toBeUndefined();
    expect(mapped?.totalConflicts).toBe(1);
  });

  it('treats a mod in the ungrouped bucket as a split, not a shared group', () => {
    const entries = [item('A', 'Katsu'), item('B', 'Katsu', 'other')];
    const mapped = remapConflictsForDisplay(
      rawConflict(['A', 'B'], 'Katsu'),
      entries,
      targets({ A: group('g1', 'katsu'), B: null }),
      OTHER,
    );
    const conflict = Object.values(mapped?.byCharacter ?? {})[0];
    expect(conflict.mods).toEqual(['A', 'B']);
    expect(conflict.groupId).toBeUndefined();
    expect(mapped?.totalConflicts).toBe(1);
  });

  it('keeps a real conflict whose mods were all manually ungrouped', () => {
    const entries = [item('A', 'Katsu'), item('B', 'Katsu')];
    const mapped = remapConflictsForDisplay(
      rawConflict(['A', 'B'], 'Katsu'),
      entries,
      targets({ A: null, B: null }),
      OTHER,
    );
    const conflict = Object.values(mapped?.byCharacter ?? {})[0];
    expect(conflict.character).toBe('Katsu');
    expect(conflict.mods).toEqual(['A', 'B']);
    expect(conflict.groupId).toBeUndefined();
    expect(conflict.charLabel).toBeUndefined();
    expect(mapped?.totalConflicts).toBe(1);
  });

  it('never reports the true ungrouped bucket as a character conflict', () => {
    const entries = [item('A', OTHER, 'other'), item('B', OTHER, 'other')];
    const mapped = remapConflictsForDisplay(
      rawConflict(['A', 'B'], OTHER),
      entries,
      targets({ A: null, B: null }),
      OTHER,
    );
    expect(mapped?.totalConflicts).toBe(0);
    expect(Object.keys(mapped?.byCharacter ?? {})).toEqual([]);
  });

  it('keeps distinct character conflicts that resolve to the same-named group', () => {
    const entries = [
      item('A1', 'Katsu'),
      item('A2', 'Katsu'),
      item('B1', 'Katsu (Alt)'),
      item('B2', 'Katsu (Alt)'),
    ];
    const raw: LibraryConflicts = {
      byCharacter: {
        Katsu: { character: 'Katsu', sameEcosystem: true, activeCount: 2, mods: ['A1', 'A2'] },
        'Katsu (Alt)': {
          character: 'Katsu (Alt)',
          sameEcosystem: true,
          activeCount: 2,
          mods: ['B1', 'B2'],
        },
      },
      byModId: {},
      totalConflicts: 2,
    };
    const mapped = remapConflictsForDisplay(
      raw,
      entries,
      targets({
        A1: group('g1', 'katsu'),
        A2: group('g1', 'katsu'),
        B1: group('g2', 'katsu'),
        B2: group('g2', 'katsu'),
      }),
      OTHER,
    );
    const conflicts = Object.values(mapped?.byCharacter ?? {});
    expect(conflicts).toHaveLength(2);
    expect(conflicts.map((c) => c.character)).toEqual(['katsu', 'katsu']);
    expect(conflicts.map((c) => c.groupId)).toEqual(['g1', 'g2']);
    expect(new Set(conflicts.map((c) => c.key)).size).toBe(2);
    expect(mapped?.totalConflicts).toBe(2);
  });

  it('keeps multiple character conflicts that share one group instead of merging', () => {
    const entries = [
      item('A1', 'Alpha'),
      item('A2', 'Alpha'),
      item('B1', 'Beta'),
      item('B2', 'Beta'),
    ];
    const raw: LibraryConflicts = {
      byCharacter: {
        Alpha: { character: 'Alpha', sameEcosystem: true, activeCount: 2, mods: ['A1', 'A2'] },
        Beta: { character: 'Beta', sameEcosystem: true, activeCount: 2, mods: ['B1', 'B2'] },
      },
      byModId: {},
      totalConflicts: 2,
    };
    const mapped = remapConflictsForDisplay(
      raw,
      entries,
      targets({
        A1: group('g1', 'shared'),
        A2: group('g1', 'shared'),
        B1: group('g1', 'shared'),
        B2: group('g1', 'shared'),
      }),
      OTHER,
    );
    const conflicts = Object.values(mapped?.byCharacter ?? {});
    expect(conflicts).toHaveLength(2);
    expect(conflicts.every((c) => c.groupId === 'g1')).toBe(true);
    expect(mapped?.byModId.A1.character).toBe('shared');
    expect(mapped?.byModId.B2.character).toBe('shared');
    expect(mapped?.totalConflicts).toBe(2);
  });

  it('navigates a shared character target by its effective label', () => {
    const entries = [item('A', '埃特拉'), item('B', '埃特拉')];
    const mapped = remapConflictsForDisplay(
      rawConflict(['A', 'B'], '埃特拉'),
      entries,
      targets({ A: char('埃特拉'), B: char('埃特拉', 'estella_alt') }),
      OTHER,
    );
    const conflict = Object.values(mapped?.byCharacter ?? {})[0];
    expect(conflict.charLabel).toBe('埃特拉');
    expect(conflict.groupId).toBeUndefined();
  });
});
