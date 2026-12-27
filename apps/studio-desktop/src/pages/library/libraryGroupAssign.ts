/** Pure state transition for assigning selected mods to one group. */
import type { LibraryCharAssignments, LibraryGroup } from '../../rpc/schema';
import type { LibraryItem } from './libraryTypes';
import { modLogicalKey } from './libraryModInfo';

export type GroupAssignTarget = {
  kind: 'char' | 'custom';
  id: string;
  label: string;
};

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
  const nextGroups = groups.map((group) => ({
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
