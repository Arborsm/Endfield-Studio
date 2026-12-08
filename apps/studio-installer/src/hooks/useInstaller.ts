import { useCallback, useEffect, useMemo, useState } from 'react'
import i18n from '../core/i18n'
import {
  UI_PRESET_OPTIONS,
  type DependencyProbeResult,
  type DiskSpaceInfo,
  type ExistingInstallation,
  type InstallCompletion,
  type InstallProgress,
  type LibraryViewMode,
  type MaxTextureSize,
  type ModuleId,
  type ThemeMode,
  type UiDensity,
  type UiPresetId,
  type UiRadius,
  type WallpaperId,
} from '../core/contracts'
import { applyInstallerAppearance } from '../core/theme'
import {
  rpcCloseInstaller,
  rpcDiskSpace,
  rpcExistingInstallation,
  rpcInitialInstallPath,
  rpcLaunchApplication,
  rpcLaunchContext,
  rpcListenProgress,
  rpcProbeDependencies,
  rpcStartDependencyInstallation,
  rpcStartInstallation,
  rpcUninstall,
  rpcValidateInstallPath,
} from '../core/rpc'

export type InstallerStep = 'language' | 'options' | 'install' | 'modules' | 'finish' | 'uninstall'

const DEFAULT_VERSION = typeof __APP_VERSION__ !== 'undefined' ? __APP_VERSION__ : '1.2.0'

const VALID_RADII = new Set<UiRadius>(['soft', 'crisp', 'sharp'])
const VALID_DENSITIES = new Set<UiDensity>(['comfortable', 'compact'])
const VALID_WPS = new Set<WallpaperId>(['none', 'aurora', 'amber', 'nebula'])

export function useInstaller() {
  const [appVersion, setAppVersion] = useState(DEFAULT_VERSION)
  const [step, setStep] = useState<InstallerStep>('language')
  const [isUninstallMode, setIsUninstallMode] = useState(false)
  const [language, setLanguageState] = useState(i18n.language === 'en-US' ? 'en-US' : 'zh-CN')
  const [theme, setThemeState] = useState<ThemeMode>(() => {
    const saved = localStorage.getItem('endfield.studio.installer.theme')
    return saved === 'dark' || saved === 'light' || saved === 'system' ? saved : 'dark'
  })
  const [preset, setPresetState] = useState<UiPresetId>(() => {
    const saved = localStorage.getItem('endfield.studio.installer.preset')
    return UI_PRESET_OPTIONS.some((p) => p.id === saved) ? (saved as UiPresetId) : 'obsidian'
  })
  const [radius, setRadiusState] = useState<UiRadius>('soft')
  const [density, setDensityState] = useState<UiDensity>('comfortable')
  const [wallpaper, setWallpaperState] = useState<WallpaperId>('none')
  const [triStrip, setTriStripState] = useState(false)
  const [allowDownload, setAllowDownload] = useState(true)
  const [libraryViewMode, setLibraryViewMode] = useState<LibraryViewMode>('grid')
  const [maxTextureSize, setMaxTextureSize] = useState<MaxTextureSize>(0)

  // EFF Core is default ON; experimental EFMI / BEM are optional (default OFF)
  const [modules, setModules] = useState<ModuleId[]>(['eff'])
  const [gameDir, setGameDir] = useState('')
  const [installGameRuntime, setInstallGameRuntime] = useState(true)
  const [installPath, setInstallPath] = useState('')
  const [dataPath, setDataPath] = useState('')
  const [defaultDataPath, setDefaultDataPath] = useState('')
  const [legacyDataPath, setLegacyDataPath] = useState('')
  const [migrateOldData, setMigrateOldData] = useState(true)
  const [desktopShortcut, setDesktopShortcut] = useState(true)
  const [startMenu, setStartMenu] = useState(true)
  const [autoStart, setAutoStart] = useState(false)
  const [existing, setExisting] = useState<ExistingInstallation>({ detected: false, mainBinaryPresent: false })
  const [disk, setDisk] = useState<DiskSpaceInfo | null>(null)
  const [pathError, setPathError] = useState('')
  const [checkingPath, setCheckingPath] = useState(false)
  const [progress, setProgress] = useState<InstallProgress>({ step: 'prepare', percent: 0, message: '' })
  const [installError, setInstallError] = useState('')
  const [coreInstalled, setCoreInstalled] = useState(false)
  const [dependencyRunning, setDependencyRunning] = useState(false)
  const [dependencyError, setDependencyError] = useState('')
  const [dependencyProbe, setDependencyProbe] = useState<DependencyProbeResult | null>(null)
  const [probeLoading, setProbeLoading] = useState(false)
  const [probeError, setProbeError] = useState('')
  const [completion, setCompletion] = useState<InstallCompletion | null>(null)
  const [launchNow, setLaunchNow] = useState(true)
  const [deleteUserData, setDeleteUserData] = useState(false)
  const [uninstallState, setUninstallState] = useState<'idle' | 'running' | 'done' | 'error'>('idle')
  const [uninstallError, setUninstallError] = useState('')

  const setLanguage = useCallback((next: string, persist = true) => {
    const normalized = next === 'en-US' ? 'en-US' : 'zh-CN'
    setLanguageState(normalized)
    void i18n.changeLanguage(normalized)
    document.documentElement.lang = normalized
    if (persist) localStorage.setItem('endfield.studio.installer.language', normalized)
  }, [])

  const setTheme = useCallback((next: ThemeMode, persist = true) => {
    setThemeState(next)
    if (persist) localStorage.setItem('endfield.studio.installer.theme', next)
  }, [])

  const setPreset = useCallback((next: UiPresetId, persist = true, syncStyle = true) => {
    setPresetState(next)
    if (persist) localStorage.setItem('endfield.studio.installer.preset', next)
    if (syncStyle) {
      setTriStripState(next === 'tactical')
      setRadiusState((cur) => (next === 'tactical' ? 'sharp' : cur === 'sharp' ? 'soft' : cur))
    }
  }, [])

  useEffect(() => {
    applyInstallerAppearance({ mode: theme, preset, radius, wallpaper, triStrip })
    if (theme !== 'system' || typeof window === 'undefined' || !window.matchMedia) return
    const mq = window.matchMedia('(prefers-color-scheme: dark)')
    const onChange = () => applyInstallerAppearance({ mode: theme, preset, radius, wallpaper, triStrip })
    mq.addEventListener?.('change', onChange)
    return () => mq.removeEventListener?.('change', onChange)
  }, [preset, radius, theme, triStrip, wallpaper])

  useEffect(() => {
    let disposed = false
    let unlisten: (() => void) | undefined
    void (async () => {
      const [launch, initialPath, detected] = await Promise.all([
        rpcLaunchContext(),
        rpcInitialInstallPath(),
        rpcExistingInstallation(),
      ])
      if (disposed) return
      if (launch.appVersion) setAppVersion(launch.appVersion)
      const launchLanguage = launch.appLanguage === 'en-US' ? 'en-US' : launch.appLanguage === 'zh-CN' ? 'zh-CN' : null
      if (launchLanguage) setLanguage(launchLanguage, false)
      if (launch.appTheme === 'light' || launch.appTheme === 'dark' || launch.appTheme === 'system') {
        setTheme(launch.appTheme, false)
      }
      if (launch.appPreset && UI_PRESET_OPTIONS.some((p) => p.id === launch.appPreset)) {
        setPreset(launch.appPreset, false, false)
      }
      if (launch.appRadius && VALID_RADII.has(launch.appRadius)) {
        setRadiusState(launch.appRadius)
      } else if (launch.appPreset === 'tactical') {
        setRadiusState('sharp')
      }
      if (launch.appDensity && VALID_DENSITIES.has(launch.appDensity)) {
        setDensityState(launch.appDensity)
      }
      if (launch.appWallpaper && VALID_WPS.has(launch.appWallpaper)) {
        setWallpaperState(launch.appWallpaper)
      }
      if (typeof launch.appTriStrip === 'boolean') {
        setTriStripState(launch.appTriStrip)
      } else if (launch.appPreset === 'tactical') {
        setTriStripState(true)
      }
      if (typeof launch.allowDownload === 'boolean') {
        setAllowDownload(launch.allowDownload)
      }
      if (launch.libraryViewMode === 'grid' || launch.libraryViewMode === 'list') {
        setLibraryViewMode(launch.libraryViewMode)
      }
      if (launch.maxTextureSize === 0 || launch.maxTextureSize === 2048 || launch.maxTextureSize === 4096) {
        setMaxTextureSize(launch.maxTextureSize)
      }
      if (launch.gameDir) setGameDir(launch.gameDir)
      if (Array.isArray(launch.enabledEcosystems) && launch.enabledEcosystems.length > 0) {
        const valid = launch.enabledEcosystems.filter(
          (m): m is ModuleId => m === 'eff' || m === 'efmi' || m === 'bem',
        )
        if (valid.length > 0) {
          setModules(valid.includes('eff') ? valid : ['eff', ...valid])
        }
      }
      if (launch.defaultDataPath) setDefaultDataPath(launch.defaultDataPath)
      if (launch.dataPath) setDataPath(launch.dataPath)
      else if (launch.defaultDataPath) setDataPath(launch.defaultDataPath)
      if (launch.legacyDataPath) setLegacyDataPath(launch.legacyDataPath)
      if (launch.mode === 'uninstall') {
        setIsUninstallMode(true)
        setInstallPath(launch.uninstallPath || detected.installLocation || initialPath)
        setStep('uninstall')
      } else {
        setInstallPath(initialPath)
        void rpcDiskSpace(initialPath).then((info) => {
          if (!disposed) setDisk(info)
        }).catch(() => undefined)
      }
      setExisting(detected)
      unlisten = await rpcListenProgress((event) => setProgress(event))
    })().catch((error) => setInstallError(String(error)))
    return () => {
      disposed = true
      unlisten?.()
    }
  }, [setLanguage, setPreset, setTheme])

  const toggleModule = useCallback((module: ModuleId) => {
    setModules((current) =>
      current.includes(module) ? current.filter((item) => item !== module) : [...current, module],
    )
  }, [])

  const toggleExperimentalEco = useCallback((eco: 'efmi' | 'bem') => {
    setModules((current) => {
      const next = current.includes(eco) ? current.filter((item) => item !== eco) : [...current, eco]
      return next.includes('eff') ? next : ['eff', ...next]
    })
  }, [])

  const validatePath = useCallback(async () => {
    setCheckingPath(true)
    setPathError('')
    try {
      const normalized = await rpcValidateInstallPath(installPath)
      setInstallPath(normalized)
      setDisk(await rpcDiskSpace(normalized))
      return true
    } catch (error) {
      setDisk(null)
      setPathError(String(error))
      return false
    } finally {
      setCheckingPath(false)
    }
  }, [installPath])

  const refreshDiskSpace = useCallback((targetPath: string) => {
    if (!targetPath.trim()) return
    void rpcDiskSpace(targetPath).then(setDisk).catch(() => undefined)
  }, [])

  const refreshDependencyProbe = useCallback(async (overrideGameDir?: string) => {
    setProbeLoading(true)
    setProbeError('')
    try {
      const effectiveGameDir = overrideGameDir ?? gameDir
      const result = await rpcProbeDependencies(installPath, effectiveGameDir || undefined)
      setDependencyProbe(result)
      const detectedGame = result.game_dir?.ok && typeof result.game_dir.path === 'string' ? result.game_dir.path : ''
      if (!effectiveGameDir.trim() && detectedGame) {
        setGameDir(detectedGame)
      }
      return result
    } catch (error) {
      setProbeError(String(error))
      return null
    } finally {
      setProbeLoading(false)
    }
  }, [gameDir, installPath])

  const beginInstall = useCallback(async () => {
    setInstallError('')
    setCoreInstalled(false)
    setCompletion(null)
    setDependencyError('')
    setProgress({ step: 'prepare', percent: 0, message: '' })
    setStep('install')
    try {
      await rpcStartInstallation({
        installPath,
        desktopShortcut,
        startMenu,
        autoStart,
        appLanguage: language,
        appTheme: theme,
        appPreset: preset,
        appRadius: radius,
        appDensity: density,
        appWallpaper: wallpaper,
        appTriStrip: triStrip,
        allowDownload,
        libraryViewMode,
        maxTextureSize,
        enabledEcosystems: modules,
        dataPath: dataPath.trim() || undefined,
        migrateOldData,
      })
      setCoreInstalled(true)
      setProgress({ step: 'complete', percent: 100, message: 'Installation complete' })
      setStep('modules')
      void refreshDependencyProbe()
    } catch (error) {
      setInstallError(String(error))
    }
  }, [
    allowDownload,
    autoStart,
    dataPath,
    density,
    desktopShortcut,
    installPath,
    language,
    libraryViewMode,
    maxTextureSize,
    migrateOldData,
    modules,
    preset,
    radius,
    refreshDependencyProbe,
    startMenu,
    theme,
    triStrip,
    wallpaper,
  ])

  const confirmOptions = useCallback(async () => {
    if (!(await validatePath())) return
    await beginInstall()
  }, [beginInstall, validatePath])

  const beginDependencies = useCallback(async () => {
    if (modules.length === 0) {
      setCompletion({ dependencyWarnings: [], dependencyActionsRun: 0, dependencyActionsReady: 0 })
      setStep('finish')
      return
    }
    setDependencyRunning(true)
    setDependencyError('')
    setProgress({ step: 'deps', percent: 0, message: '' })
    try {
      const result = await rpcStartDependencyInstallation({
        installPath,
        modules,
        gameDir,
        installGameRuntime,
      })
      setCompletion(result)
      setStep('finish')
    } catch (error) {
      setDependencyError(String(error))
    } finally {
      setDependencyRunning(false)
    }
  }, [gameDir, installGameRuntime, installPath, modules])

  const skipDependencies = useCallback(() => {
    setCompletion({ dependencyWarnings: [], dependencyActionsRun: 0, dependencyActionsReady: 0 })
    setStep('finish')
  }, [])

  const finish = useCallback(async () => {
    if (launchNow) {
      try {
        await rpcLaunchApplication(installPath)
      } catch (error) {
        setInstallError(String(error))
        return
      }
    }
    await rpcCloseInstaller()
  }, [installPath, launchNow])

  const beginUninstall = useCallback(async () => {
    setUninstallState('running')
    setUninstallError('')
    try {
      await rpcUninstall(installPath, deleteUserData)
      setUninstallState('done')
    } catch (error) {
      setUninstallError(String(error))
      setUninstallState('error')
    }
  }, [deleteUserData, installPath])

  const moduleSet = useMemo(() => new Set(modules), [modules])

  return {
    appVersion,
    step,
    setStep,
    isUninstallMode,
    language,
    setLanguage,
    theme,
    setTheme,
    preset,
    setPreset,
    radius,
    setRadius: setRadiusState,
    density,
    setDensity: setDensityState,
    wallpaper,
    setWallpaper: setWallpaperState,
    triStrip,
    setTriStrip: setTriStripState,
    allowDownload,
    setAllowDownload,
    libraryViewMode,
    setLibraryViewMode,
    maxTextureSize,
    setMaxTextureSize,
    modules,
    moduleSet,
    toggleModule,
    toggleExperimentalEco,
    gameDir,
    setGameDir,
    installGameRuntime,
    setInstallGameRuntime,
    installPath,
    setInstallPath,
    refreshDiskSpace,
    dataPath,
    setDataPath,
    defaultDataPath,
    legacyDataPath,
    migrateOldData,
    setMigrateOldData,
    desktopShortcut,
    setDesktopShortcut,
    startMenu,
    setStartMenu,
    autoStart,
    setAutoStart,
    existing,
    disk,
    pathError,
    checkingPath,
    validatePath,
    confirmOptions,
    beginInstall,
    progress,
    installError,
    coreInstalled,
    dependencyRunning,
    dependencyError,
    dependencyProbe,
    probeLoading,
    probeError,
    refreshDependencyProbe,
    beginDependencies,
    skipDependencies,
    completion,
    launchNow,
    setLaunchNow,
    finish,
    deleteUserData,
    setDeleteUserData,
    uninstallState,
    uninstallError,
    beginUninstall,
    close: rpcCloseInstaller,
  }
}

export type InstallerController = ReturnType<typeof useInstaller>
