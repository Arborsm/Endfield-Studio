export type ModuleId = 'eff' | 'efmi' | 'bem'
export type ThemeMode = 'light' | 'dark' | 'system'

export interface InstallOptions {
  installPath: string
  desktopShortcut: boolean
  startMenu: boolean
  autoStart: boolean
  appLanguage: string
  appTheme?: ThemeMode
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
  uninstallPath?: string | null
  appLanguage?: string | null
  appTheme?: ThemeMode | null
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
