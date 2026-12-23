/**
 * Automatic Workshop Draft Persistence (操作暂存):
 * Saves unsaved Workshop edits (spec + partVisibility + selection) per packageDir
 * in localStorage so switching tabs, refreshing, or restarting the app never loses work.
 */
import { normalizeWorkshopSpec, type WorkshopInspectorTab, type WorkshopSpec } from './types';

export interface WorkshopDraftPayload {
  version: 1;
  packageDir: string;
  spec: WorkshopSpec;
  partVisibility: Record<string, boolean>;
  selectedPartId?: string;
  inspectorTab?: WorkshopInspectorTab;
  savedAt: number;
}

const LEGACY_DRAFT_PREFIX = 'studio.workshop.draft.v1:';
const DRAFT_PREFIX = 'studio.workshop.draft.v2:';
const LAST_PACKAGE_KEY = 'studio.workshop.lastPackageDir.v2';

let legacyPurged = false;
function purgeLegacyDraftsOnce(): void {
  if (legacyPurged) return;
  legacyPurged = true;
  try {
    const ls = window.localStorage;
    if (!ls || typeof ls.length !== 'number' || typeof ls.key !== 'function') return;
    const toRemove: string[] = [];
    for (let i = 0; i < ls.length; i++) {
      const k = ls.key(i);
      if (k && (k.startsWith(LEGACY_DRAFT_PREFIX) || k === 'studio.workshop.lastPackageDir.v1')) {
        toRemove.push(k);
      }
    }
    for (const k of toRemove) ls.removeItem(k);
  } catch {
    // Ignore storage errors
  }
}

export function normalizeDraftKey(packageDir: string): string {
  return packageDir.trim().replace(/\\/g, '/').replace(/\/+$/, '').toLowerCase();
}

export function loadWorkshopDraft(packageDir: string): WorkshopDraftPayload | null {
  purgeLegacyDraftsOnce();
  const key = normalizeDraftKey(packageDir);
  if (!key) return null;
  try {
    const raw = window.localStorage.getItem(`${DRAFT_PREFIX}${key}`);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<WorkshopDraftPayload> | null;
    if (!parsed || typeof parsed !== 'object' || !parsed.spec) return null;
    return {
      version: 1,
      packageDir: parsed.packageDir || packageDir,
      spec: normalizeWorkshopSpec(parsed.spec),
      partVisibility:
        parsed.partVisibility && typeof parsed.partVisibility === 'object'
          ? { ...parsed.partVisibility }
          : {},
      selectedPartId: typeof parsed.selectedPartId === 'string' ? parsed.selectedPartId : undefined,
      inspectorTab: parsed.inspectorTab,
      savedAt: typeof parsed.savedAt === 'number' ? parsed.savedAt : Date.now(),
    };
  } catch {
    return null;
  }
}

export function saveWorkshopDraft(payload: Omit<WorkshopDraftPayload, 'version'>): boolean {
  const key = normalizeDraftKey(payload.packageDir);
  if (!key) return false;
  try {
    const record: WorkshopDraftPayload = {
      version: 1,
      ...payload,
    };
    window.localStorage.setItem(`${DRAFT_PREFIX}${key}`, JSON.stringify(record));
    return true;
  } catch {
    return false;
  }
}

export function clearWorkshopDraft(packageDir: string): void {
  const key = normalizeDraftKey(packageDir);
  if (!key) return;
  try {
    window.localStorage.removeItem(`${DRAFT_PREFIX}${key}`);
  } catch {
    // Ignore storage errors
  }
}

export function loadLastWorkshopPackage(): { dir: string; name?: string } | null {
  try {
    const raw = window.localStorage.getItem(LAST_PACKAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as { dir?: string; name?: string } | null;
    if (parsed?.dir && typeof parsed.dir === 'string') {
      return { dir: parsed.dir, name: typeof parsed.name === 'string' ? parsed.name : undefined };
    }
  } catch {
    // Ignore
  }
  return null;
}

export function saveLastWorkshopPackage(dir: string, name?: string): void {
  if (!dir.trim()) return;
  try {
    window.localStorage.setItem(LAST_PACKAGE_KEY, JSON.stringify({ dir: dir.trim(), name }));
  } catch {
    // Ignore
  }
}
