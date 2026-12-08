import { invoke } from '@tauri-apps/api/core'
import { listen, type UnlistenFn } from '@tauri-apps/api/event'
import type { DiskSpaceInfo, ExistingInstallation, InstallCompletion, DependencyInstallOptions, DependencyProbeResult, InstallOptions, InstallProgress, LaunchContext } from './contracts'

export const isTauriRuntime = () => typeof window !== 'undefined' && '__TAURI_INTERNALS__' in window

const mockPath = 'C:/Users/User/AppData/Local/Programs/Endfield-Studio'

export async function rpcLaunchContext(): Promise<LaunchContext> {
  if (!isTauriRuntime()) {
    return {
      mode: 'install',
      appVersion: typeof __APP_VERSION__ !== 'undefined' ? __APP_VERSION__ : '1.2.0',
      appLanguage: 'zh-CN',
      defaultDataPath: 'C:/Users/User/AppData/Roaming/Endfield-Studio/data',
      dataPath: 'C:/Users/User/AppData/Roaming/Endfield-Studio/data',
    }
  }
  return invoke<LaunchContext>('get_launch_context')
}
export async function rpcInitialInstallPath(): Promise<string> {
  if (!isTauriRuntime()) return mockPath
  return invoke<string>('get_initial_install_path')
}
export async function rpcExistingInstallation(): Promise<ExistingInstallation> {
  if (!isTauriRuntime()) return { detected: false, mainBinaryPresent: false }
  return invoke<ExistingInstallation>('get_existing_installation')
}
export async function rpcValidateInstallPath(path: string): Promise<string> {
  if (!isTauriRuntime()) return path
  const result = await invoke<{ installPath: string }>('validate_install_path', { installPath: path })
  return result.installPath
}
export async function rpcDiskSpace(path: string): Promise<DiskSpaceInfo> {
  if (!isTauriRuntime()) return { total: 0, available: 0, required: 300 * 1024 * 1024, sufficient: true }
  return invoke<DiskSpaceInfo>('get_disk_space', { installPath: path })
}
export async function rpcStartInstallation(options: InstallOptions): Promise<void> {
  if (!isTauriRuntime()) return
  return invoke('start_installation', { options })
}
export async function rpcStartDependencyInstallation(options: DependencyInstallOptions): Promise<InstallCompletion> {
  if (!isTauriRuntime()) return { dependencyWarnings: [], dependencyActionsRun: 0, dependencyActionsReady: 0 }
  return invoke<InstallCompletion>('start_dependency_installation', { options })
}
export async function rpcUninstall(installPath: string, deleteUserData: boolean): Promise<void> {
  if (!isTauriRuntime()) return
  return invoke('uninstall', { installPath, deleteUserData })
}

export async function rpcProbeDependencies(installPath: string, gameDir?: string): Promise<DependencyProbeResult> {
  if (!isTauriRuntime()) {
    return {
      game_dir: { ok: true, path: 'C:/Games/Endfield', hint: 'detected' },
      blender: { ok: true, version: '5.2.5', path: 'C:/Deps/Blender' },
      eff_addon: { ok: true, version: '1.0.0' },
      animestudio: { ok: false },
      shared_tools: { ok: false },
      eff_runtime: { ok: false },
      eff_switcher: { ok: false },
      eff_index: { ok: false },
      xxmi_launcher: { ok: true, version: '1.7.0' },
      bem_tools: { ok: false },
      be_runtime: { ok: false },
    }
  }
  return invoke<DependencyProbeResult>('probe_dependencies', { installPath, gameDir: gameDir || null })
}

export async function rpcLaunchApplication(installPath: string): Promise<void> {
  if (!isTauriRuntime()) return
  return invoke('launch_application', { installPath })
}
export async function rpcCloseInstaller(): Promise<void> {
  if (!isTauriRuntime()) {
    window.close()
    return
  }
  return invoke('close_installer')
}
export async function rpcListenProgress(handler: (progress: InstallProgress) => void): Promise<UnlistenFn> {
  if (!isTauriRuntime()) return () => {}
  return listen<InstallProgress>('install-progress', (event) => handler(event.payload))
}
