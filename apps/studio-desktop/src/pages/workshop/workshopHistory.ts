/**
 * Full-coverage Workshop History Engine (Undo / Redo / Jump-to-Step / Coalescing).
 * Every user mutation — material edits, glow flows, 3D interacts, look-at, springs,
 * dissolve/weather, physics/colliders, audio/switches, presets, AND part visibility toggles —
 * is captured as a named atomic snapshot so Undo/Redo is 100% deterministic and complete.
 */
import type { WorkshopSpec } from './types';

export type WorkshopHistoryCategory =
  | 'init'
  | 'visibility'
  | 'material'
  | 'glow'
  | 'interact'
  | 'surface'
  | 'physics'
  | 'audio'
  | 'preset';

export interface WorkshopSnapshot {
  spec: WorkshopSpec;
  partVisibility: Record<string, boolean>;
}

export interface WorkshopHistoryEntry {
  id: number;
  label: string;
  category: WorkshopHistoryCategory;
  timestamp: number;
  coalesceKey?: string;
  snapshot: WorkshopSnapshot;
}

export interface WorkshopHistoryState {
  entries: WorkshopHistoryEntry[];
  index: number;
}

const MAX_HISTORY_ENTRIES = 80;
const COALESCE_WINDOW_MS = 650;

function cloneSnapshot(snap: WorkshopSnapshot): WorkshopSnapshot {
  return {
    spec: JSON.parse(JSON.stringify(snap.spec)) as WorkshopSpec,
    partVisibility: { ...snap.partVisibility },
  };
}

export function createInitialHistory(
  initialSnapshot: WorkshopSnapshot,
  initLabel = 'Initial state',
): WorkshopHistoryState {
  return {
    entries: [
      {
        id: 1,
        label: initLabel,
        category: 'init',
        timestamp: Date.now(),
        snapshot: cloneSnapshot(initialSnapshot),
      },
    ],
    index: 0,
  };
}

export function getCurrentSnapshot(history: WorkshopHistoryState): WorkshopSnapshot {
  const entry = history.entries[history.index] ?? history.entries[0];
  return entry.snapshot;
}

export function canUndoHistory(history: WorkshopHistoryState): boolean {
  return history.index > 0;
}

export function canRedoHistory(history: WorkshopHistoryState): boolean {
  return history.index < history.entries.length - 1;
}

export function pushHistoryEntry(
  history: WorkshopHistoryState,
  nextSnapshot: WorkshopSnapshot,
  label: string,
  category: WorkshopHistoryCategory,
  coalesceKey?: string,
  now = Date.now(),
): WorkshopHistoryState {
  const cur = history.entries[history.index];
  // Coalesce rapid slider drags on the same control within COALESCE_WINDOW_MS
  if (
    coalesceKey &&
    cur &&
    history.index > 0 &&
    history.index === history.entries.length - 1 &&
    cur.coalesceKey === coalesceKey &&
    now - cur.timestamp <= COALESCE_WINDOW_MS
  ) {
    const updated = [...history.entries];
    updated[history.index] = {
      ...cur,
      label,
      timestamp: now,
      snapshot: cloneSnapshot(nextSnapshot),
    };
    return { entries: updated, index: history.index };
  }

  const branch = history.entries.slice(0, history.index + 1);
  const nextId = (branch[branch.length - 1]?.id ?? 0) + 1;
  branch.push({
    id: nextId,
    label,
    category,
    timestamp: now,
    coalesceKey,
    snapshot: cloneSnapshot(nextSnapshot),
  });

  if (branch.length > MAX_HISTORY_ENTRIES) {
    // Keep entry[0] (initial state) and drop oldest intermediate entry
    const trimmed = [branch[0], ...branch.slice(branch.length - (MAX_HISTORY_ENTRIES - 1))];
    return { entries: trimmed, index: trimmed.length - 1 };
  }
  return { entries: branch, index: branch.length - 1 };
}

export function undoHistory(history: WorkshopHistoryState): WorkshopHistoryState {
  if (history.index <= 0) return history;
  return { ...history, index: history.index - 1 };
}

export function redoHistory(history: WorkshopHistoryState): WorkshopHistoryState {
  if (history.index >= history.entries.length - 1) return history;
  return { ...history, index: history.index + 1 };
}

export function jumpHistory(history: WorkshopHistoryState, targetIndex: number): WorkshopHistoryState {
  const clamped = Math.max(0, Math.min(history.entries.length - 1, targetIndex));
  if (clamped === history.index) return history;
  return { ...history, index: clamped };
}
