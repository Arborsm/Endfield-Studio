import { useCallback, useEffect, useMemo, useState } from 'react'
import i18n from '../core/i18n'
import {
  UI_PRESET_OPTIONS,
  type DiskSpaceInfo,
  type ExistingInstallation,
  type InstallCompletion,
  type InstallProgress,
  type DependencyProbeResult,
  type ModuleId,
  type ThemeMode,
  type UiPresetId,
} from '../core/contracts'
import {
  rpcCloseInstaller,
  rpcDiskSpace,
  rpcExistingInstallation,
  rpcInitialInstallPath,
  rpcLaunchApplication,
  rpcLaunchContext,
  rpcListenProgress,
  rpcStartDependencyInstallation,
  rpcStartInstallation,
  rpcProbeDependencies,
  rpcUninstall,
  rpcValidateInstallPath,
} from '../core/rpc'

export type InstallerStep = 'language' | 'options' | 'install' | 'modules' | 'finish' | 'uninstall'

export function useInstaller() {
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
      const launchLanguage = launch.appLanguage === 'en-US' ? 'en-US' : launch.appLanguage === 'zh-CN' ? 'zh-CN' : null
      if (launchLanguage) setLanguage(launchLanguage, false)
      if (launch.appTheme === 'light' || launch.appTheme === 'dark' || launch.appTheme === 'system') {
        setTheme(launch.appTheme, false)
      }
      if (launch.appPreset && UI_PRESET_OPTIONS.some((p) => p.id === launch.appPreset)) {
        setPreset(launch.appPreset, false)
      }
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
      }
      setExisting(detected)
      unlisten = await rpcListenProgress((event) => setProgress(event))
    })().catch((error) => setInstallError(String(error)))
    return () => {
      disposed = true
      unlisten?.()
    }
  }, [])

  const setLanguage = useCallback((next: string, persist = true) => {
    const normalized = next === 'en-US' ? 'en-US' : 'zh-CN'
    setLanguageState(normalized)
    void i18n.changeLanguage(normalized)
    document.documentElement.lang = normalized
    if (persist) localStorage.setItem('endfield.studio.installer.language', normalized)
  }, [])

  const applyThemeAttr = useCallback((next: ThemeMode) => {
    if (next === 'system') {
      document.documentElement.removeAttribute('data-theme')
    } else {
      document.documentElement.setAttribute('data-theme', next)
    }
  }, [])

  const setTheme = useCallback((next: ThemeMode, persist = true) => {
    setThemeState(next)
    applyThemeAttr(next)
    if (persist) localStorage.setItem('endfield.studio.installer.theme', next)
  }, [applyThemeAttr])

  const setPreset = useCallback((next: UiPresetId, persist = true) => {
    setPresetState(next)
    if (persist) localStorage.setItem('endfield.studio.installer.preset', next)
  }, [])

  useEffect(() => {
    applyThemeAttr(theme)
  }, [applyThemeAttr, theme])

  const toggleModule = useCallback((module: ModuleId) => {
    setModules((current) =>
      current.includes(module) ? current.filter((item) => item !== module) : [...current, module],
    )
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
  }, [autoStart, dataPath, desktopShortcut, installPath, language, migrateOldData, preset, refreshDependencyProbe, startMenu, theme])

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
    step,
    setStep,
    isUninstallMode,
    language,
    setLanguage,
    theme,
    setTheme,
    preset,
    setPreset,
    modules,
    moduleSet,
    toggleModule,
    gameDir,
    setGameDir,
    installGameRuntime,
    setInstallGameRuntime,
    installPath,
    setInstallPath,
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
