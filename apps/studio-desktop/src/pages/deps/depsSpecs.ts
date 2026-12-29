/** Declarative specifications and helpers for Dependencies & Preferences cards. */
import { invoke } from '@tauri-apps/api/core';
import type { EcosystemId } from '../../ecosystems/types';
import { call } from '../../rpc/client';

const isTauri = () => typeof window !== 'undefined' && '__TAURI_INTERNALS__' in window;

// Wine only exists on non-Windows hosts; the Windows build keeps its native
// toolchain and must not show the Wine runtime card.
export const IS_WINDOWS_HOST =
  typeof navigator !== 'undefined' && /Windows/i.test(navigator.userAgent);

export interface DepActionSpec {
  action: string;
  labelKey: string;
  fallback: string;
  primary?: boolean;
  destructive?: boolean;
}

export interface DepCardSpec {
  key: string;
  ecosystem: 'shared' | EcosystemId;
  labelKey: string;
  fallbackTitle: string;
  canBrowse?: 'file' | 'dir';
  browseFilter?: string;
  settingKey?: string;
  installAllAction?: string;
  actions: DepActionSpec[];
}

export const GAME_DIR_CARD: DepCardSpec = {
  key: 'game_dir',
  ecosystem: 'shared',
  labelKey: 'deps.gameDir',
  fallbackTitle: '终末地游戏目录 (Endfield.exe)',
  canBrowse: 'dir',
  settingKey: 'game_dir',
  actions: [],
};

export const ECO_DEP_CARDS: Record<EcosystemId, DepCardSpec[]> = {
  efmi: [
    {
      key: 'xxmi_launcher',
      ecosystem: 'efmi',
      labelKey: 'deps.xxmiLauncherCard',
      fallbackTitle: 'XXMI Launcher (EFMI 启动器)',
      canBrowse: 'file',
      browseFilter:
        'XXMI Launcher (XXMI Launcher.exe)|XXMI Launcher.exe|Executables (*.exe)|*.exe|All files (*.*)|*.*',
      settingKey: 'xxmi_launcher_path',
      installAllAction: 'install-xxmi',
      actions: [
        {
          action: 'uninstall-xxmi',
          labelKey: 'deps.action.uninstall',
          fallback: '卸载',
          destructive: true,
        },
        {
          action: 'install-xxmi',
          labelKey: 'deps.action.installUpdate',
          fallback: '安装 / 更新',
          primary: true,
        },
      ],
    },
  ],
  eff: [
    {
      key: 'eff_runtime',
      ecosystem: 'eff',
      labelKey: 'deps.effRuntime',
      fallbackTitle: 'EFF 运行时框架 (eff.dll)',
      actions: [
        {
          action: 'uninstall-eff-runtime',
          labelKey: 'deps.action.uninstall',
          fallback: '卸载',
          destructive: true,
        },
        {
          action: 'install-eff-runtime',
          labelKey: 'deps.action.install',
          fallback: '安装 / 更新',
          primary: true,
        },
      ],
    },
    {
      key: 'eff_switcher',
      ecosystem: 'eff',
      labelKey: 'deps.effSwitcher',
      fallbackTitle: 'EFF Mod Switcher 游戏内切换器',
      actions: [
        {
          action: 'uninstall-switcher',
          labelKey: 'deps.action.uninstall',
          fallback: '卸载',
          destructive: true,
        },
        {
          action: 'install-switcher',
          labelKey: 'deps.action.install',
          fallback: '安装 / 更新',
          primary: true,
        },
      ],
    },
    {
      key: 'blender',
      ecosystem: 'eff',
      labelKey: 'deps.blender',
      fallbackTitle: 'Blender 5.2.5 Portable',
      canBrowse: 'file',
      browseFilter: 'Blender (blender.exe)|blender.exe|All files (*.*)|*.*',
      settingKey: 'blender_path',
      installAllAction: 'install-blender',
      actions: [
        {
          action: 'install-blender',
          labelKey: 'deps.action.downloadInstall',
          fallback: '下载安装',
          primary: true,
        },
      ],
    },
    {
      key: 'eff_addon',
      ecosystem: 'eff',
      labelKey: 'deps.addon',
      fallbackTitle: 'EFF Blender 插件',
      canBrowse: 'dir',
      settingKey: 'eff_addon_path',
      installAllAction: 'update-addon',
      actions: [
        {
          action: 'update-addon',
          labelKey: 'deps.action.installUpdate',
          fallback: '安装 / 更新',
          primary: true,
        },
      ],
    },
    {
      key: 'shared_tools',
      ecosystem: 'eff',
      labelKey: 'deps.sharedTools',
      fallbackTitle: 'EFF Shared Native Tools',
      installAllAction: 'install-shared-tools',
      actions: [
        {
          action: 'install-shared-tools',
          labelKey: 'deps.action.autoPrepare',
          fallback: '自动准备',
          primary: true,
        },
      ],
    },
    {
      key: 'animestudio',
      ecosystem: 'eff',
      labelKey: 'deps.animestudio',
      fallbackTitle: 'AnimeStudio',
      canBrowse: 'file',
      browseFilter: 'AnimeStudio (AnimeStudio.GUI.exe)|AnimeStudio.GUI.exe|All files (*.*)|*.*',
      settingKey: 'animestudio_path',
      installAllAction: 'update-animestudio',
      actions: [
        {
          action: 'update-animestudio',
          labelKey: 'deps.action.installUpdate',
          fallback: '安装 / 更新',
          primary: true,
        },
      ],
    },
    {
      key: 'eff_index',
      ecosystem: 'eff',
      labelKey: 'deps.index',
      fallbackTitle: 'Endfield 资产索引 (eidx)',
      actions: [
        { action: 'import-index', labelKey: 'deps.action.importLocal', fallback: '导入本地包' },
        {
          action: 'download-index',
          labelKey: 'deps.action.downloadPrebuilt',
          fallback: '下载预构建索引',
        },
        {
          action: 'update-index',
          labelKey: 'deps.action.updateIndex',
          fallback: '本地增量更新',
          primary: true,
        },
      ],
    },
  ],
  bem: [
    {
      key: 'be_runtime',
      ecosystem: 'bem',
      labelKey: 'deps.beRuntimeCard',
      fallbackTitle: 'Better Endfield Next (BEM 运行时 / 启动器)',
      canBrowse: 'file',
      browseFilter: 'Better Endfield (*.exe)|*.exe|All files (*.*)|*.*',
      settingKey: 'be_launcher_path',
      actions: [
        {
          action: 'install-be-runtime',
          labelKey: 'deps.action.downloadLaunchSetup',
          fallback: '下载并运行安装程序',
          primary: true,
        },
      ],
    },
    {
      key: 'bem_tools',
      ecosystem: 'bem',
      labelKey: 'deps.bemTools',
      fallbackTitle: 'BEM-Tools (BemConverter & 角色资料库)',
      installAllAction: 'install-bem-tools',
      actions: [
        {
          action: 'install-bem-tools',
          labelKey: 'deps.action.installUpdate',
          fallback: '安装 / 更新',
          primary: true,
        },
      ],
    },
  ],
};

export const ECO_CUSTOM_PATHS: Record<
  'efmi' | 'bem',
  Array<{ key: string; labelKey: string; fallback: string; kind: 'dir' | 'file' }>
> = {
  efmi: [
    {
      key: 'efmi_mods_dir',
      labelKey: 'deps.efmiModsDir',
      fallback: 'EFMI Mods 目录 (XXMI)',
      kind: 'dir',
    },
    {
      key: 'xxmi_launcher_path',
      labelKey: 'deps.xxmiLauncher',
      fallback: 'XXMI Launcher.exe 路径',
      kind: 'file',
    },
  ],
  bem: [
    {
      key: 'bem_dir',
      labelKey: 'deps.bemDir',
      fallback: 'Better Endfield custom-model 目录',
      kind: 'dir',
    },
    {
      key: 'be_launcher_path',
      labelKey: 'deps.beLauncher',
      fallback: 'Better Endfield 启动器路径',
      kind: 'file',
    },
  ],
};

export const CACHE_BUCKET_LABELS: Record<string, { key: string; fallback: string }> = {
  dropped_efmi: {
    key: 'deps.cache.droppedEfmi',
    fallback: '拖入暂存目录 (work/jobs/dropped-efmi)',
  },
  exports: { key: 'deps.cache.exports', fallback: '转换导出副本 (outputs/exports)' },
  convert_work: {
    key: 'deps.cache.convertWork',
    fallback: '转换中间文件与日志 (work/jobs/convert)',
  },
  official_blend: { key: 'deps.cache.officialBlend', fallback: '官方角色 .blend 缓存' },
  viewer_tex: { key: 'deps.cache.viewerTex', fallback: '3D 预览贴图缓存 (work/cache/textures)' },
  viewer_cache: { key: 'deps.cache.viewerCache', fallback: 'EFMI/BEM 预览网格缓存' },
  viewer_official: { key: 'deps.cache.viewerOfficial', fallback: '非角色官方预览解包缓存' },
  animestudio_bundles: {
    key: 'deps.cache.animestudioBundles',
    fallback: 'AnimeStudio 原始 .ab 包缓存',
  },
  downloads: { key: 'deps.cache.downloads', fallback: '安装包与下载缓存' },
  official_sources: {
    key: 'deps.cache.officialSources',
    fallback: '官方角色解包底座 (eff-character-sources)',
  },
  efmi_source_archive: {
    key: 'deps.cache.efmiSourceArchive',
    fallback: '原 EFMI 压缩包归档（用于一键重转）',
  },
};

export function formatCacheSize(bytes: number): string {
  if (bytes >= 1024 * 1024 * 1024) {
    return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`;
  }
  if (bytes >= 1024 * 1024) {
    return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  }
  if (bytes >= 1024) {
    return `${(bytes / 1024).toFixed(0)} KB`;
  }
  return `${bytes} B`;
}

export const DEPS_TAB_KEY = 'studio.deps.activeTab';

export function readStoredDepsTab(fallback: EcosystemId): EcosystemId {
  try {
    const raw = window.localStorage.getItem(DEPS_TAB_KEY);
    if (raw === 'efmi' || raw === 'eff' || raw === 'bem') {
      return raw;
    }
  } catch {
    // Ignore storage errors.
  }
  return fallback;
}

export async function openLocalDir(rawPath: string): Promise<void> {
  if (!rawPath) {
    return;
  }
  try {
    if (isTauri()) {
      await invoke('open_path', { path: rawPath });
    } else {
      await call('app.openPath', { path: rawPath });
    }
  } catch {
    // Ignore open errors.
  }
}
