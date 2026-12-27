import { describe, expect, it } from 'vitest';
import type { LibraryConflicts } from '../../rpc/schema';
import type { LibraryItem } from './libraryTypes';
import { remapConflictsForDisplay } from './libraryConflicts';

function item(id: string, charDisplay: string): LibraryItem {
  return {
    ecosystem: 'eff', path: id, id, name: id,
    enabled: true, inActiveDir: true, managed: true, charId: 'other', charDisplay,
    sizeMb: 0, switchCount: 0, preview: null, previewFull: null, meta: {},
  };
}

describe('remapConflictsForDisplay', () => {
  it('re-keys a conflict by the custom group that now owns its mods', () => {
    const entries = [item('Dance_MotionPack', '其他 / 未分组'), item('TougenRenka3P', '其他 / 未分组')];
    const raw: LibraryConflicts = {
      byCharacter: {
        '其他 / 未分组': {
          character: '其他 / 未分组', sameEcosystem: true, activeCount: 2,
          mods: ['Dance_MotionPack', 'TougenRenka3P'],
        },
      },
      byModId: {},
      totalConflicts: 1,
    };
    const mapped = remapConflictsForDisplay(raw, entries, () => 'katsu', '其他 / 未分组');
    expect(mapped?.byCharacter.katsu?.mods).toEqual(['Dance_MotionPack', 'TougenRenka3P']);
    expect(mapped?.byCharacter['其他 / 未分组']).toBeUndefined();
    expect(mapped?.totalConflicts).toBe(1);
  });

  it('never reports the ungrouped bucket as a character conflict', () => {
    const entries = [item('a', '其他 / 未分组'), item('b', '其他 / 未分组')];
    const raw: LibraryConflicts = {
      byCharacter: {
        '其他 / 未分组': { character: '其他 / 未分组', sameEcosystem: true, activeCount: 2, mods: ['a', 'b'] },
      },
      byModId: {},
      totalConflicts: 1,
    };
    const mapped = remapConflictsForDisplay(raw, entries, (e) => e.charDisplay, '其他 / 未分组');
    expect(mapped?.totalConflicts).toBe(0);
    expect(Object.keys(mapped?.byCharacter ?? {})).toEqual([]);
  });
});
