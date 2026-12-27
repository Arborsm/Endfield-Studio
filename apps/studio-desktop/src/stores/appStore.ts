/** Backend session state: info, settings, fs roots, active ecosystem, connection health, viewer handoff. */
import { create } from 'zustand';
import { isEcosystemId } from '../ecosystems/registry';
import type { EcosystemId, EcosystemStatusSnapshot } from '../ecosystems/types';
import type { PostUpdatePrompt } from '../pages/deps/postUpdateChangelog';
import type { CharacterEntry, UpdateCheckReport } from '../rpc/schema';

export interface FsRoot {
  id: string;
  path: string;
}

export interface WallpaperRef {
  rootId: string;
  relativePath: string;
}

export function getEnabledEcosystems(settings: Record<string, unknown>): EcosystemId[] {
  const raw = settings.enabled_ecosystems;
  const set = new Set<EcosystemId>(['eff']);
  if (Array.isArray(raw)) {
    for (const item of raw) {
      if (isEcosystemId(item)) {
        set.add(item);
      }
    }
  }
  return Array.from(set);
}

export function isEcosystemEnabled(
  settings: Record<string, unknown>,
  eco: EcosystemId,
): boolean {
  if (eco === 'eff') {
    return true;
  }
  return getEnabledEcosystems(settings).includes(eco);
}

const BEM_ONLY_UPDATE_KEYS = new Set(['bem_tools', 'be_runtime']);
const EFMI_ONLY_UPDATE_KEYS = new Set(['xxmi_launcher', 'efmi_package']);

/** Only count/show update badges for modules belonging to currently enabled ecosystems. */
export function isUpdateModuleRelevant(
  moduleKey: string,
  settings: Record<string, unknown>,
): boolean {
  if (BEM_ONLY_UPDATE_KEYS.has(moduleKey)) {
    return isEcosystemEnabled(settings, 'bem');
  }
  if (EFMI_ONLY_UPDATE_KEYS.has(moduleKey)) {
    return isEcosystemEnabled(settings, 'efmi');
  }
  return true;
}

export interface AppInfo {
  name: string;
  version: string;
  protocolVersion: number;
  resourceRoot: string;
  dataRoot: string;
  python: string;
  frozen: boolean;
}

export interface ViewerTarget {
  path?: string;
  folder?: string;
  inMods?: boolean;
  name?: string;
  ecosystem?: EcosystemId | 'official';
  initialTab?: string;
}

export interface CoverBatchItem {
  folder?: string;
  inMods?: boolean;
  path?: string;
  ecosystem?: string;
  name: string;
}

export interface CoverBatchRequest {
  items: CoverBatchItem[];
  returnTo: string;
  nonce: number;
}

export interface DropToast {
  tone: 'success' | 'info' | 'warning' | 'error';
  message: string;
  ts: number;
}

export interface DropProgress {
  phase: string;
  name: string;
  index: number;
  total: number;
  bytesDone: number;
  bytesTotal: number;
}

interface AppState {
  backendState: 'connecting' | 'ready' | 'degraded';
  activeEcosystem: EcosystemId;
  ecosystemStatus: EcosystemStatusSnapshot | null;
  info: AppInfo | null;
  settings: Record<string, unknown>;
  wallpaperRef: WallpaperRef | null;
  updateReport: UpdateCheckReport | null;
  catalogChars: CharacterEntry[];
  catalogLanguage: string;
  roots: FsRoot[];
  viewerTarget: ViewerTarget | null;
  workshopTarget: ViewerTarget | null;
  viewerFullscreen: boolean;
  coverBatchRequest: CoverBatchRequest | null;
  pendingWorkspaceMod: string | null;
  pendingBemMod: string | null;
  dropToast: DropToast | null;
  dropProgress: DropProgress | null;
  postUpdatePrompt: PostUpdatePrompt | null;
  setBackendState: (s: AppState['backendState']) => void;
  setActiveEcosystem: (eco: EcosystemId) => void;
  setEcosystemStatus: (status: EcosystemStatusSnapshot | null) => void;
  setInfo: (info: AppInfo) => void;
  setSettings: (settings: Record<string, unknown>) => void;
  updateSettings: (patch: Record<string, unknown>) => void;
  setWallpaperRef: (ref: WallpaperRef | null) => void;
  setUpdateReport: (report: UpdateCheckReport | null) => void;
  setCatalogChars: (chars: CharacterEntry[], language?: string) => void;
  setRoots: (roots: FsRoot[]) => void;
  setViewerTarget: (target: ViewerTarget | null) => void;
  setWorkshopTarget: (target: ViewerTarget | null) => void;
  setViewerFullscreen: (full: boolean) => void;
  setCoverBatchRequest: (request: CoverBatchRequest | null) => void;
  setPendingWorkspaceMod: (path: string | null) => void;
  setPendingBemMod: (path: string | null) => void;
  setDropToast: (toast: DropToast | null) => void;
  setDropProgress: (progress: DropProgress | null) => void;
  setPostUpdatePrompt: (prompt: PostUpdatePrompt | null) => void;
}

function resolveActiveEcosystem(
  settings: Record<string, unknown>,
  candidate: unknown,
  fallback: EcosystemId,
): EcosystemId {
  const chosen: EcosystemId = isEcosystemId(candidate) ? candidate : fallback;
  return isEcosystemEnabled(settings, chosen) ? chosen : 'eff';
}

function readBootEcosystem(bootSettings: Record<string, unknown>): EcosystemId {
  try {
    const saved = window.localStorage.getItem('studio.activeEcosystem');
    if (isEcosystemId(saved) && isEcosystemEnabled(bootSettings, saved)) {
      return saved;
    }
  } catch {
    // Ignore storage errors.
  }
  return 'eff';
}

function readBootSettings(): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  try {
    const theme = window.localStorage.getItem('studio.theme');
    if (theme) {
      out.theme = theme;
    }
    const lang = window.localStorage.getItem('studio.language');
    if (lang) {
      out.language = lang;
    }
    const uiJson = window.localStorage.getItem('studio.uiPrefs');
    if (uiJson) {
      const parsed = JSON.parse(uiJson);
      if (parsed && typeof parsed === 'object') {
        Object.assign(out, parsed);
      }
    }
  } catch {
    // Ignore storage errors.
  }
  return out;
}

const BOOT_UI_KEYS = [
  'ui_preset',
  'ui_accent',
  'ui_radius',
  'ui_density',
  'ui_font_size',
  'ui_tri_strip',
  'ui_reduced_motion',
  'ui_wallpaper_id',
  'ui_wp_fit',
  'ui_wp_pos_x',
  'ui_wp_pos_y',
  'ui_wp_scale',
  'ui_wp_blur',
  'ui_wp_bright',
  'ui_wp_sat',
  'ui_wp_scrim',
  'ui_wp_alpha',
  'ui_wp_glass',
  'enabled_ecosystems',
] as const;

function persistBootPrefs(settings: Record<string, unknown>): void {
  try {
    if (typeof settings.theme === 'string' && settings.theme) {
      window.localStorage.setItem('studio.theme', settings.theme);
    }
    if (typeof settings.language === 'string' && settings.language) {
      window.localStorage.setItem('studio.language', settings.language);
    }
    if (isEcosystemId(settings.active_ecosystem)) {
      window.localStorage.setItem('studio.activeEcosystem', settings.active_ecosystem);
    }
    const uiSnap: Record<string, unknown> = {};
    for (const k of BOOT_UI_KEYS) {
      if (settings[k] !== undefined) {
        uiSnap[k] = settings[k];
      }
    }
    window.localStorage.setItem('studio.uiPrefs', JSON.stringify(uiSnap));
  } catch {
    // Ignore storage errors.
  }
}

const initialBootSettings = readBootSettings();

export const useAppStore = create<AppState>((set) => ({
  backendState: 'connecting',
  activeEcosystem: readBootEcosystem(initialBootSettings),
  ecosystemStatus: null,
  info: null,
  settings: initialBootSettings,
  wallpaperRef: null,
  updateReport: null,
  catalogChars: [],
  catalogLanguage: '',
  roots: [],
  viewerTarget: null,
  workshopTarget: null,
  viewerFullscreen: false,
  coverBatchRequest: null,
  pendingWorkspaceMod: null,
  pendingBemMod: null,
  dropToast: null,
  dropProgress: null,
  postUpdatePrompt: null,
  setBackendState: (backendState) => set({ backendState }),
  setActiveEcosystem: (activeEcosystem) => {
    try {
      window.localStorage.setItem('studio.activeEcosystem', activeEcosystem);
    } catch {
      // Ignore storage errors.
    }
    set({ activeEcosystem });
  },
  setEcosystemStatus: (ecosystemStatus) => set({ ecosystemStatus }),
  setInfo: (info) => set({ info }),
  setSettings: (settings) => {
    persistBootPrefs(settings);
    set((state) => ({
      settings,
      activeEcosystem: resolveActiveEcosystem(
        settings,
        settings.active_ecosystem,
        state.activeEcosystem,
      ),
    }));
  },
  updateSettings: (patch) =>
    set((state) => {
      const next = { ...state.settings, ...patch };
      persistBootPrefs(next);
      return {
        settings: next,
        activeEcosystem: resolveActiveEcosystem(
          next,
          next.active_ecosystem,
          state.activeEcosystem,
        ),
      };
    }),
  setWallpaperRef: (wallpaperRef) => set({ wallpaperRef }),
  setUpdateReport: (updateReport) => set({ updateReport }),
  setCatalogChars: (catalogChars, language) =>
    set((state) => ({
      catalogChars,
      catalogLanguage: language ?? state.catalogLanguage,
    })),
  setRoots: (roots) => set({ roots }),
  setViewerTarget: (viewerTarget) => set({ viewerTarget }),
  setWorkshopTarget: (workshopTarget) => set({ workshopTarget }),
  setViewerFullscreen: (viewerFullscreen) => set({ viewerFullscreen }),
  setCoverBatchRequest: (coverBatchRequest) => set({ coverBatchRequest }),
  setPendingWorkspaceMod: (pendingWorkspaceMod) => set({ pendingWorkspaceMod }),
  setPendingBemMod: (pendingBemMod) => set({ pendingBemMod }),
  setDropToast: (dropToast) => set({ dropToast }),
  setDropProgress: (dropProgress) => set({ dropProgress }),
  setPostUpdatePrompt: (postUpdatePrompt) => set({ postUpdatePrompt }),
}));
