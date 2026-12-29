/** Shared types, normalizers, and helpers for the unified EFF / EFMI / BEM Mod Library. */
import { invoke } from '@tauri-apps/api/core';
import type { EcosystemId, UnifiedModEntry } from '../../ecosystems/types';
import { call } from '../../rpc/client';
import type {
  EcosystemLibraryScanResult,
  EffLibraryScanResult,
  EffModEntry,
  LibraryConflicts,
} from '../../rpc/schema';

export type StatusFilter = 'all' | 'active' | 'archived';
export type SortMode = 'active' | 'imported_desc' | 'imported_asc' | 'name' | 'size' | 'switches';

export interface LibraryItem {
  ambiguousPath?: boolean;
  info?: import('./libraryModInfo').ModInfo;
  id: string;
  ecosystem: EcosystemId;
  name: string;
  path: string;
  enabled: boolean;
  inActiveDir: boolean;
  managed: boolean;
  charId: string;
  charDisplay: string;
  sizeMb: number;
  switchCount: number;
  importedAt?: number;
  importedAtIso?: string;
  origin?: string;
  note?: string;
  tags?: string[];
  canReconvert?: boolean;
  missedMilestonesCount?: number;
  sourceStatus?: string;
  preview: { rootId: string; relativePath: string } | null;
  previewFull: { rootId: string; relativePath: string } | null;
  meta: Record<string, unknown>;
}

export interface NormalizedLibraryScan {
  ecosystem: EcosystemId;
  dir?: string;
  isLiveBeDir?: boolean;
  entries: LibraryItem[];
  activeCount: number;
  libraryCount: number;
  conflictChars: string[];
  conflicts?: LibraryConflicts;
  ignoredFolders: string[];
}

export interface AppearanceOption {
  id: string;
  name: string;
}

export interface BemOptionGroup {
  id: string;
  name: string;
  default: string;
  choices: Array<{ id: string; name: string }>;
}

export interface BemDriverMeta {
  id: string;
  name: string;
  default_hotkey?: string;
}

const isTauri = () => typeof window !== 'undefined' && '__TAURI_INTERNALS__' in window;

export async function openLocalPath(path: string): Promise<void> {
  if (!path.trim()) {
    return;
  }
  if (isTauri()) {
    try {
      await invoke('open_path', { path });
      return;
    } catch {
      // Fall back to backend RPC.
    }
  }
  await call('app.openPath', { path }).catch(() => undefined);
}

export function formatShortImportDate(ts: number, iso?: string): string {
  if (iso && iso.length >= 10) {
    return iso.slice(0, 10);
  }
  if (!ts || ts <= 0) {
    return '';
  }
  const d = new Date(ts * 1000);
  if (Number.isNaN(d.getTime())) {
    return '';
  }
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${y}-${m}-${day}`;
}

export function normalizeEffEntry(entry: EffModEntry): LibraryItem {
  const importedAt = typeof entry.imported_at === 'number' ? entry.imported_at : 0;
  const importedAtIso = typeof entry.imported_at_iso === 'string' ? entry.imported_at_iso : '';
  return {
    id: entry.folder_name,
    ecosystem: 'eff',
    name: entry.folder_name,
    path: entry.path || '',
    enabled: entry.active,
    inActiveDir: entry.in_mods,
    managed: entry.managed,
    charId: entry.char_id || '',
    charDisplay: entry.char_display,
    sizeMb: entry.size_mb,
    switchCount: entry.switch_count,
    importedAt,
    importedAtIso,
    origin: typeof entry.origin === 'string' ? entry.origin : '',
    note: typeof entry.note === 'string' ? entry.note : '',
    tags: Array.isArray(entry.tags) ? entry.tags : [],
    canReconvert: Boolean(entry.can_reconvert),
    missedMilestonesCount: typeof entry.missed_milestones_count === 'number' ? entry.missed_milestones_count : 0,
    sourceStatus: typeof entry.source_status === 'string' ? entry.source_status : '',
    preview: entry.preview,
    previewFull: entry.previewFull ?? null,
    meta: {
      folder_name: entry.folder_name,
      in_mods: entry.in_mods,
      export_state: entry.export_state,
      export_stale_reason: entry.export_stale_reason,
      export_severity: entry.export_severity,
      export_studio_version: entry.export_studio_version,
      exported_at: entry.exported_at,
      converter_rev: entry.converter_rev,
      missed_milestones_count: entry.missed_milestones_count,
      source_status: entry.source_status,
      can_reconvert: entry.can_reconvert,
    },
  };
}

export function normalizeEffScan(raw: EffLibraryScanResult): NormalizedLibraryScan {
  return {
    ecosystem: 'eff',
    entries: (raw.entries ?? []).map(normalizeEffEntry),
    activeCount: raw.active_count ?? 0,
    libraryCount: raw.library_count ?? 0,
    conflictChars: raw.conflict_chars ?? [],
    conflicts: raw.conflicts,
    ignoredFolders: raw.ignored_folders ?? [],
  };
}

export function normalizeUnifiedEntry(entry: UnifiedModEntry): LibraryItem {
  const meta = entry.meta ?? {};
  const importedAt =
    typeof entry.imported_at === 'number'
      ? entry.imported_at
      : typeof meta.imported_at === 'number'
        ? meta.imported_at
        : 0;
  const importedAtIso = typeof meta.imported_at_iso === 'string' ? meta.imported_at_iso : '';
  return {
    id: entry.id,
    ecosystem: entry.ecosystem,
    name: entry.name,
    path: entry.path,
    enabled: entry.enabled,
    inActiveDir: entry.in_active_dir,
    managed: entry.managed,
    charId: entry.char_id,
    charDisplay: entry.char_display,
    sizeMb: entry.size_mb,
    switchCount: entry.switch_count,
    importedAt,
    importedAtIso,
    origin: typeof meta.origin === 'string' ? meta.origin : '',
    note: typeof meta.note === 'string' ? meta.note : '',
    tags: Array.isArray(meta.tags) ? (meta.tags as string[]) : [],
    canReconvert: Boolean(meta.can_reconvert),
    missedMilestonesCount:
      typeof meta.missed_milestones_count === 'number' ? meta.missed_milestones_count : 0,
    sourceStatus: typeof meta.source_status === 'string' ? meta.source_status : '',
    preview: entry.preview,
    previewFull: entry.preview_full,
    meta,
  };
}

export function normalizeEcoScan(raw: EcosystemLibraryScanResult): NormalizedLibraryScan {
  return {
    ecosystem: raw.ecosystem,
    dir: raw.dir,
    isLiveBeDir: raw.isLiveBeDir,
    entries: (raw.entries ?? []).map(normalizeUnifiedEntry),
    activeCount: raw.active_count ?? 0,
    libraryCount: raw.library_count ?? 0,
    conflictChars: raw.conflict_chars ?? [],
    conflicts: raw.conflicts,
    ignoredFolders: raw.ignored_folders ?? [],
  };
}

export function recomputeOptimisticScan(
  base: NormalizedLibraryScan,
  entries: LibraryItem[],
): NormalizedLibraryScan {
  const activeByChar = new Map<string, number>();
  let activeCount = 0;
  let libraryCount = 0;
  for (const e of entries) {
    if (e.enabled) {
      activeCount++;
      if (e.charId && e.charId !== 'other') {
        activeByChar.set(e.charId, (activeByChar.get(e.charId) ?? 0) + 1);
      }
    }
    if (!e.inActiveDir) {
      libraryCount++;
    }
  }
  const conflictChars = [...activeByChar.entries()]
    .filter(([, cnt]) => cnt > 1)
    .map(([cid]) => cid);
  return {
    ...base,
    entries,
    activeCount,
    libraryCount,
    conflictChars,
  };
}

export function hasBemPresetOptions(item: LibraryItem): boolean {
  const appearances = item.meta.appearances as AppearanceOption[] | undefined;
  const groups = item.meta.option_groups as BemOptionGroup[] | undefined;
  const drivers = item.meta.drivers as BemDriverMeta[] | undefined;
  return (
    (appearances?.length ?? 0) > 1 ||
    (groups?.length ?? 0) > 0 ||
    (drivers?.length ?? 0) > 0
  );
}
