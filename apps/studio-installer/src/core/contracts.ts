export type ModuleId = 'eff' | 'efmi' | 'bem'
export type ThemeMode = 'light' | 'dark' | 'system'
export type UiPresetId =
  | 'obsidian'
  | 'tactical'
  | 'alpine'
  | 'astral'
  | 'cobalt'
  | 'wasteland'
  | 'emerald'
  | 'mono'
export type UiRadius = 'soft' | 'crisp' | 'sharp'
export type UiDensity = 'comfortable' | 'compact'
export type WallpaperId = 'none' | 'aurora' | 'amber' | 'nebula'
export type LibraryViewMode = 'grid' | 'list'
export type MaxTextureSize = 0 | 4096 | 2048

export const UI_PRESET_OPTIONS: ReadonlyArray<{ id: UiPresetId; color: string }> = [
  { id: 'obsidian', color: '#e8b949' },
  { id: 'tactical', color: '#f2d422' },
  { id: 'alpine', color: '#2dd4bf' },
  { id: 'astral', color: '#f472b6' },
  { id: 'cobalt', color: '#3b82f6' },
  { id: 'wasteland', color: '#ea580c' },
  { id: 'emerald', color: '#10b981' },
  { id: 'mono', color: '#888888' },
]

export interface InstallOptions {
  installPath: string
  desktopShortcut: boolean
  startMenu: boolean
  autoStart: boolean
  appLanguage: string
  appTheme?: ThemeMode
  appPreset?: UiPresetId
  appRadius?: UiRadius
  appDensity?: UiDensity
  appWallpaper?: WallpaperId
  appTriStrip?: boolean
  allowDownload?: boolean
  libraryViewMode?: LibraryViewMode
  maxTextureSize?: MaxTextureSize
  enabledEcosystems?: ModuleId[]
  dataPath?: string
  migrateOldData?: boolean
}

export interface DependencyInstallOptions {
  installPath: string
  modules: ModuleId[]
  gameDir: string
  installGameRuntime: boolean
}

export interface InstallProgress {
  step: string
  percent: number
  message: string
}

export interface InstallCompletion {
  dependencyWarnings: string[]
  dependencyActionsRun: number
  dependencyActionsReady: number
}

export interface DependencyProbeEntry {
  ok?: boolean
  version?: string
  path?: string
  hint?: string
  installable?: boolean
  needs_update?: boolean
  [key: string]: unknown
}

export type DependencyProbeResult = Record<string, DependencyProbeEntry>

export interface DiskSpaceInfo {
  total: number
  available: number
  required: number
  sufficient: boolean
}

export interface ExistingInstallation {
  detected: boolean
  installLocation?: string | null
  displayVersion?: string | null
  uninstallString?: string | null
  mainBinaryPresent: boolean
  source?: string | null
}

export interface LaunchContext {
  mode: 'install' | 'uninstall'
  appVersion?: string | null
  uninstallPath?: string | null
  appLanguage?: string | null
  appTheme?: ThemeMode | null
  appPreset?: UiPresetId | null
  appRadius?: UiRadius | null
  appDensity?: UiDensity | null
  appWallpaper?: WallpaperId | null
  appTriStrip?: boolean | null
  allowDownload?: boolean | null
  libraryViewMode?: LibraryViewMode | null
  maxTextureSize?: number | null
  gameDir?: string | null
  enabledEcosystems?: ModuleId[] | null
  dataPath?: string | null
  defaultDataPath?: string | null
  legacyDataPath?: string | null
}

export const MODULE_ORDER: ModuleId[] = ['eff', 'efmi', 'bem']

export const MODULE_DEPENDENCIES: Record<ModuleId, Array<{ key: string; kind: 'auto' | 'game' | 'interactive' }>> = {
  eff: [
    { key: 'blender', kind: 'auto' },
    { key: 'addon', kind: 'auto' },
    { key: 'animestudio', kind: 'auto' },
    { key: 'sharedTools', kind: 'auto' },
    { key: 'runtime', kind: 'game' },
    { key: 'switcher', kind: 'game' },
    { key: 'assetIndex', kind: 'game' },
  ],
  efmi: [{ key: 'xxmi', kind: 'auto' }],
  bem: [
    { key: 'bemTools', kind: 'auto' },
    { key: 'beRuntime', kind: 'interactive' },
  ],
}
