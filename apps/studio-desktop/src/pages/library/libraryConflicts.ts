/** Re-key backend character-conflict groups by their effective library target. */
import type { LibraryConflicts, ModConflictInfo } from '../../rpc/schema';
import type { LibraryItem } from './libraryTypes';

/** Effective library tile a mod is shown under, as seen by conflict mapping. */
export interface ConflictDisplayTarget {
  /** Stable identity (``group:<id>`` / ``char:<id>``), never a display label. */
  key: string;
  /** Display label for the tile. */
  label: string;
  /** Custom group that owns the mod, when applicable. */
  groupId?: string;
  /** Character label the mod is shown under, when applicable. */
  charLabel?: string;
}

/** Labels the backend uses for its synthetic unclassified bucket. */
const SYNTHETIC_BUCKET_KEYS: Record<string, true> = {
  '其他/未分组': true,
  '其他未分组': true,
  'other/ungrouped': true,
  '未归类': true,
  '未分组': true,
  other: true,
};

function isSyntheticBucket(label: string, otherLabel: string): boolean {
  const key = label.replace(/\s+/g, '').toLowerCase();
  return key === otherLabel.replace(/\s+/g, '').toLowerCase() || SYNTHETIC_BUCKET_KEYS[key] === true;
}

/**
 * The backend reports conflicts keyed by raw ``char_display``. Custom group
 * membership (and character-assignment overrides) changes the tile a mod is
 * shown under, so remap every conflict to its effective target.
 *
 * A backend conflict is never merged into another one or dropped because two
 * different conflicts resolve to the same label: each keeps its own stable
 * key and the total counts real conflicts. Only conflicts reported under a
 * synthetic ungrouped bucket are skipped; a real conflict whose mods were all
 * manually ungrouped keeps the source label and its full mod ID list.
 *
 * When every mod shares one custom group (``groupId``) or one character label
 * (``charLabel``) the caller can navigate there; otherwise the full mod ID
 * list is kept so navigation can select exactly the affected mods.
 */
export function remapConflictsForDisplay(
  raw: LibraryConflicts | undefined,
  entries: LibraryItem[],
  resolveTarget: (item: LibraryItem) => ConflictDisplayTarget | null,
  otherLabel: string,
): LibraryConflicts | undefined {
  if (!raw) {
    return undefined;
  }
  const byId = new Map(entries.map((e) => [e.id, e]));
  const byCharacter: LibraryConflicts['byCharacter'] = {};
  const byModId: LibraryConflicts['byModId'] = {};
  let totalConflicts = 0;

  for (const [sourceKey, info] of Object.entries(raw.byCharacter ?? {})) {
    // The synthetic "其他 / 未分组" bucket is not a character and is the only
    // conflict key suppressed here.
    if (!sourceKey || isSyntheticBucket(sourceKey, otherLabel)) {
      continue;
    }
    const mods = (info.mods ?? []).filter(Boolean);
    if (mods.length === 0) {
      continue;
    }
    const targets = new Map<string, ConflictDisplayTarget>();
    let fallbackUsed = false;
    for (const id of mods) {
      const item = byId.get(id);
      const target = item ? resolveTarget(item) : null;
      if (target) {
        targets.set(target.key, target);
      } else {
        // Missing from the scan or manually moved to the ungrouped bucket:
        // keep the real backend conflict under its source character label.
        fallbackUsed = true;
      }
    }
    if (fallbackUsed) {
      // No groupId/charLabel: navigation must select every affected mod ID,
      // because the ungrouped tile would not show them.
      targets.set(`raw:${sourceKey}`, { key: `raw:${sourceKey}`, label: sourceKey });
    }
    const labels = [...new Set([...targets.values()].map((t) => t.label))];
    // Mixed or fallback targets cannot be navigated by one group/char tile.
    const only = targets.size === 1 && !fallbackUsed ? [...targets.values()][0] : null;
    // Different character IDs can still share one display label; selecting that
    // label is accurate. Same-named custom groups are distinct, so they are
    // never treated as shared by label.
    const charLabels = new Set(
      [...targets.values()].map((t) => t.charLabel).filter((label): label is string => Boolean(label)),
    );
    const hasGroup = [...targets.values()].some((t) => t.groupId);
    const sharedCharLabel =
      !fallbackUsed && !hasGroup && charLabels.size === 1 ? [...charLabels][0] : undefined;
    const resolved: ModConflictInfo = {
      ...info,
      key: sourceKey,
      character: labels.join(' / '),
      sameEcosystem: Boolean(info.sameEcosystem),
      activeCount: mods.length,
      mods,
      ...(only?.groupId ? { groupId: only.groupId } : {}),
      ...(sharedCharLabel ? { charLabel: sharedCharLabel } : {}),
    };
    byCharacter[sourceKey] = resolved;
    totalConflicts += 1;
    for (const id of mods) {
      byModId[id] = {
        character: resolved.character,
        sameEcosystem: resolved.sameEcosystem,
        activeCount: mods.length,
        otherMods: mods.filter((m) => m !== id),
        crossEcosystems: info.crossEcosystems,
        crossMods: info.crossMods,
      };
    }
  }

  return { byCharacter, byModId, totalConflicts };
}
