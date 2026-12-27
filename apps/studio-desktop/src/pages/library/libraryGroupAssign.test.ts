import { describe, expect, it } from 'vitest';
import {
  applyGroupAssignment,
  canEditGroups,
  normalizeGroupMemberships,
} from './libraryGroupAssign';
import { modLogicalKey } from './libraryModInfo';
import type { LibraryItem } from './libraryTypes';

function item(id: string, path: string): LibraryItem {
  return {
    ecosystem: 'eff', path, id, name: id,
    enabled: true, inActiveDir: true, managed: true, charId: 'estella', charDisplay: '埃特拉',
    sizeMb: 0, switchCount: 0, preview: null, previewFull: null, meta: {},
  };
}

describe('applyGroupAssignment', () => {
  it('moves a mod into exactly one custom group (single membership)', () => {
    const a = item('ModA', 'E:/plugin/mods/ModA');
    const key = modLogicalKey(a);
    const groups = [
      { id: 'g1', name: 'katsu', members: [key] },
      { id: 'g2', name: 'mmd2', members: [key] },
      { id: 'g3', name: 'other', members: ['eff:x'] },
    ];
    const out = applyGroupAssignment([a], { kind: 'custom', id: 'g2', label: 'mmd2' }, groups, {
      overrides: { [key]: 'estella' },
      ungrouped: [key],
    });
    expect(out.groups.find((g) => g.id === 'g1')?.members).toEqual([]);
    expect(out.groups.find((g) => g.id === 'g2')?.members).toEqual([key]);
    expect(out.groups.find((g) => g.id === 'g3')?.members).toEqual(['eff:x']);
    expect(out.charAssignments.overrides[key]).toBeUndefined();
    expect(out.charAssignments.ungrouped).toEqual([]);
  });

  it('allows group editing only for EFF after the saved groups loaded', () => {
    expect(canEditGroups('eff', 'ready')).toBe(true);
    expect(canEditGroups('eff', 'pending')).toBe(false);
    expect(canEditGroups('eff', 'error')).toBe(false);
    expect(canEditGroups('efmi', 'ready')).toBe(false);
    expect(canEditGroups('bem', 'ready')).toBe(false);
  });

  it('keeps one owner for a mod that old saves list in several groups', () => {
    const groups = [
      { id: 'g1', name: 'katsu', members: ['eff:a', 'eff:b'] },
      { id: 'g2', name: 'mmd', members: ['eff:a', 'eff:c'] },
    ];
    const normalized = normalizeGroupMemberships(groups);
    expect(normalized[0].members).toEqual(['eff:a', 'eff:b']);
    expect(normalized[1].members).toEqual(['eff:c']);
  });

  it('batch assigns multiple mods to a character group', () => {
    const a = item('ModA', 'E:/plugin/mods/ModA');
    const b = item('ModB', 'E:/plugin/mods/ModB');
    const ka = modLogicalKey(a);
    const kb = modLogicalKey(b);
    const out = applyGroupAssignment(
      [a, b],
      { kind: 'char', id: 'estella', label: '埃特拉' },
      [{ id: 'g1', name: 'katsu', members: [ka, kb] }],
      { overrides: {}, ungrouped: [ka] },
    );
    expect(out.groups[0].members).toEqual([]);
    expect(out.charAssignments.overrides).toEqual({ [ka]: 'estella', [kb]: 'estella' });
    expect(out.charAssignments.ungrouped).toEqual([]);
  });
});
