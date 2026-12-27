/** Pure state transitions for custom/character group assignment. */
import type { EcosystemId } from '../../ecosystems/types';
import type { LibraryCharAssignments, LibraryGroup } from '../../rpc/schema';
import type { LibraryItem } from './libraryTypes';
import { modLogicalKey } from './libraryModInfo';

export type GroupAssignTarget = {
  kind: 'char' | 'custom';
  id: string;
  label: string;
};

/** Load state of the custom-group definitions served by ``library.groups.list``. */
export type GroupsLoadState = 'pending' | 'ready' | 'error';

/**
 * Group editing is an EFF-only feature and must never run before the saved
 * groups/char assignments have loaded: saving a placeholder draft would wipe
 * the groups that are still on their way in.
 */
export function canEditGroups(ecosystem: EcosystemId, state: GroupsLoadState): boolean {
  return ecosystem === 'eff' && state === 'ready';
}

/**
 * A mod may belong to at most one custom group. Older saves could contain the
 * same logical key in several groups; the first group in order keeps it.
 */
export function normalizeGroupMemberships(groups: LibraryGroup[]): LibraryGroup[] {
  const claimed = new Set<string>();
  return groups.map((group) => {
    const members: string[] = [];
    for (const key of group.members) {
      if (claimed.has(key)) {
        continue;
      }
      claimed.add(key);
      members.push(key);
    }
    return { ...group, members };
  });
}

/**
 * Assign every item to exactly one target group.
 *
 * - Removes the items from all custom groups and cleared per-key character
 *   overrides / ungrouped flags first.
 * - Custom target: append to that group's members only (single group membership).
 * - Character target: write ``charAssignments.overrides[key] = charId``.
 */
export function applyGroupAssignment(
  items: LibraryItem[],
  target: GroupAssignTarget,
  groups: LibraryGroup[],
  charAssignments: LibraryCharAssignments,
): { groups: LibraryGroup[]; charAssignments: LibraryCharAssignments } {
  const keys = new Set(items.map((item) => modLogicalKey(item)));
  const nextGroups = normalizeGroupMemberships(groups).map((group) => ({
    ...group,
    members: group.members.filter((member) => !keys.has(member)),
  }));
  const overrides = { ...charAssignments.overrides };
  const ungrouped = new Set(charAssignments.ungrouped);
  for (const key of keys) {
    delete overrides[key];
    ungrouped.delete(key);
  }
  if (target.kind === 'custom') {
    const dest = nextGroups.find((group) => group.id === target.id);
    if (dest) {
      dest.members = [...dest.members, ...keys];
    }
  } else {
    for (const key of keys) {
      overrides[key] = target.id;
    }
  }
  return { groups: nextGroups, charAssignments: { overrides, ungrouped: [...ungrouped] } };
}
