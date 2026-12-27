/** Re-key backend character-conflict groups by the library's effective display group. */
import type { LibraryConflicts } from '../../rpc/schema';
import type { LibraryItem } from './libraryTypes';

/**
 * The backend reports conflicts keyed by raw ``char_display``. Custom group
 * membership (and character-assignment overrides) changes the group a mod is
 * shown under, so remap each conflict group to its effective label.
 *
 * - A conflict whose mods now all belong to a custom group is listed under
 *   that group's name (so the conflict chip and its click target follow the
 *   cards instead of pointing at the old character group).
 * - The synthetic "其他 / 未分组" bucket is never a character conflict.
 */
export function remapConflictsForDisplay(
  raw: LibraryConflicts | undefined,
  entries: LibraryItem[],
  displayCharOf: (item: LibraryItem) => string,
  otherDisplay: string,
): LibraryConflicts | undefined {
  if (!raw) {
    return undefined;
  }
  const byId = new Map(entries.map((e) => [e.id, e]));
  const byCharacter: LibraryConflicts['byCharacter'] = {};
  for (const [character, info] of Object.entries(raw.byCharacter ?? {})) {
    const mods = info.mods ?? [];
    const labels = new Map<string, string[]>();
    for (const id of mods) {
      const item = byId.get(id);
      const label = item ? displayCharOf(item) : character;
      const bucket = labels.get(label) ?? [];
      bucket.push(id);
      labels.set(label, bucket);
    }
    for (const [label, ids] of labels) {
      if (!label || label === otherDisplay) {
        continue;
      }
      if (info.sameEcosystem && ids.length < 2) {
        continue;
      }
      byCharacter[label] = {
        ...info,
        character: label,
        sameEcosystem: Boolean(info.sameEcosystem && ids.length > 1),
        activeCount: ids.length,
        mods: ids,
      };
    }
  }
  const byModId: LibraryConflicts['byModId'] = {};
  for (const [label, info] of Object.entries(byCharacter)) {
    for (const id of info.mods ?? []) {
      byModId[id] = {
        character: label,
        sameEcosystem: Boolean(info.sameEcosystem),
        otherMods: (info.mods ?? []).filter((m) => m !== id),
        crossEcosystems: info.crossEcosystems,
        crossMods: info.crossMods,
      };
    }
  }
  return { byCharacter, byModId, totalConflicts: Object.keys(byCharacter).length };
}
