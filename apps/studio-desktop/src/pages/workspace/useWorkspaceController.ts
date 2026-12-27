/**
 * State, EFMI scanning, mod inspection, picker flows, conversion job control,
 * and profile saving for the EFMI -> EFF Conversion Workspace.
 */
import { useCallback, useEffect, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from '@tanstack/react-router';
import { invoke } from '@tauri-apps/api/core';
import { call } from '../../rpc/client';
import type { CharacterEntry } from '../../rpc/schema';
import { useAppStore } from '../../stores/appStore';
import { useJobStore } from '../../stores/jobStore';
import type { ConvertOptions, EfmiModEntry, InspectResult, ModProfile } from './types';

const isTauri = () => typeof window !== 'undefined' && '__TAURI_INTERNALS__' in window;

export async function openWorkspaceLocalPath(path: string): Promise<void> {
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

export function useWorkspaceController() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const settings = useAppStore((s) => s.settings);
  const updateSettings = useAppStore((s) => s.updateSettings);
  const setViewerTarget = useAppStore((s) => s.setViewerTarget);
  const pendingWorkspaceMod = useAppStore((s) => s.pendingWorkspaceMod);
  const setPendingWorkspaceMod = useAppStore((s) => s.setPendingWorkspaceMod);
  const jobs = useJobStore((s) => s.jobs);
  const logs = useJobStore((s) => s.logs);

  const [scanDir, setScanDir] = useState<string>('');
  const [mods, setMods] = useState<EfmiModEntry[]>([]);
  const [modFilter, setModFilter] = useState('');
  const [chars, setChars] = useState<CharacterEntry[]>([]);
  const [envReady, setEnvReady] = useState<{ ready: number; total: number } | null>(null);
  const [scanning, setScanning] = useState(true);
  const [selectedMod, setSelectedMod] = useState<string>('');
  const [modPathInput, setModPathInput] = useState<string>('');
  const [inspect, setInspect] = useState<InspectResult | null>(null);
  const [inspecting, setInspecting] = useState(false);
  const [convertJobId, setConvertJobId] = useState<string | null>(null);
  const [profileOpen, setProfileOpen] = useState(false);
  const [notice, setNotice] = useState<{
    tone: 'ok' | 'warn' | 'info';
    text: string;
  } | null>(null);
  const [options, setOptions] = useState<ConvertOptions>({
    modDir: '',
    installDir: typeof settings.install_dir === 'string' ? settings.install_dir : '',
    out: typeof settings.out_dir === 'string' && settings.out_dir ? settings.out_dir : undefined,
    lods: typeof settings.lods === 'string' && settings.lods ? settings.lods : '0,1,2,3',
    switches: settings.switches !== false,
    colors: settings.colors !== false,
    ttl: settings.ttl !== false,
    materialHighlightPolicy: 'auto',
    physics:
      settings.physics === 'inherit' || settings.physics === true ? 'inherit' : 'off',
    audit: Boolean(settings.audit),
    maxTextureSize: Number(settings.max_texture_size ?? 0),
    optimizeTextures: true,
    textureTier: 'smart',
    textureMipPolicy: 'auto',
    textureCompressRgba: true,
    autoLod: true,
    autoLodPreset: 'quality',
    autoLodProtectFace: true,
    autoLodProtectHair: true,
    autoLodLockBorder: true,
    allowDownload: settings.allow_download !== false,
  });

  const scan = useCallback((dirOverride?: string) => {
    setScanning(true);
    call('efmi.scan', dirOverride ? { dir: dirOverride } : {})
      .then((result) => {
        setMods(result.mods ?? []);
        if (result.dir) {
          setScanDir(result.dir);
        }
      })
      .catch(() => setMods([]))
      .finally(() => setScanning(false));
  }, []);

  useEffect(() => {
    scan();
  }, [scan]);

  useEffect(() => {
    call('chars.list', {})
      .then((r) => setChars(r.characters ?? []))
      .catch(() => undefined);
  }, []);

  const probeEnvironment = useCallback(
    async (fillInstallDir: boolean) => {
      try {
        const res = await call('env.probe');
        const env = res.env ?? {};
        const keys = ['blender', 'eff_addon', 'shared_tools', 'animestudio', 'game_dir'];
        const ready = keys.filter((k) => env[k]?.ok === true).length;
        setEnvReady({ ready, total: keys.length });
        const preferred = env.game_dir?.library_dir || env.game_dir?.mods_dir || '';
        if (preferred && (fillInstallDir || !options.installDir)) {
          setOptions((o) => ({ ...o, installDir: preferred }));
          updateSettings({ install_dir: preferred });
          void call('settings.set', { patch: { install_dir: preferred } }).catch(
            () => undefined,
          );
          if (fillInstallDir) {
            setNotice({
              tone: 'ok',
              text: `${t('workspace.detectedInstall', '已定位安装目录')}: ${preferred}`,
            });
          }
        }
      } catch {
        // Ignore probe errors.
      }
    },
    [options.installDir, t, updateSettings],
  );

  useEffect(() => {
    void probeEnvironment(false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const selectMod = useCallback((path: string) => {
    const clean = path.trim().replace(/^"|"$/g, '');
    if (!clean) {
      return;
    }
    setSelectedMod(clean);
    setModPathInput(clean);
    setInspect(null);
    setInspecting(true);
    setNotice(null);
    setOptions((current) => ({ ...current, modDir: clean, character: undefined }));
    call('efmi.inspect', { modDir: clean })
      .then((result) => {
        setInspect(result);
        setOptions((current) => ({
          ...current,
          modDir: clean,
          character:
            (typeof result.profile?.character === 'string' && result.profile.character) ||
            result.detected_character ||
            current.character,
          physics:
            (typeof result.profile?.physics === 'string' && result.profile.physics) ||
            current.physics,
        }));
      })
      .catch((error) => setInspect({ ok: false, error: String(error), modDir: clean }))
      .finally(() => setInspecting(false));
  }, []);

  useEffect(() => {
    if (pendingWorkspaceMod) {
      const target = pendingWorkspaceMod;
      setPendingWorkspaceMod(null);
      selectMod(target);
    }
  }, [pendingWorkspaceMod, setPendingWorkspaceMod, selectMod]);

  const handlePickedPaths = useCallback(
    async (paths: string[]) => {
      if (!paths.length) {
        return;
      }
      try {
        const res = await call('efmi.preparePaths', { paths });
        if (res.effPaths?.length) {
          await call('library.drop', { paths: res.effPaths }).catch(() => undefined);
        }
        if (res.items.length === 1) {
          selectMod(res.items[0].path);
        } else if (res.items.length > 1) {
          await call('queue.add', {
            items: res.items.map((it) => ({
              modDir: it.path,
              name: it.name,
              character: it.character || undefined,
              detectedCharacter: it.character || undefined,
              detectionReason: it.reason || undefined,
              installDir: options.installDir || undefined,
              lods: options.lods,
              switches: options.switches,
              colors: options.colors,
              ttl: options.ttl,
              materialHighlightPolicy: options.materialHighlightPolicy,
              physics: options.physics,
              audit: options.audit,
              maxTextureSize: options.maxTextureSize,
              optimizeTextures: options.optimizeTextures,
              textureTier: options.textureTier,
              textureMipPolicy: options.textureMipPolicy,
              textureCompressRgba: options.textureCompressRgba,
              autoLod: options.autoLod,
              autoLodPreset: options.autoLodPreset,
              autoLodProtectFace: options.autoLodProtectFace,
              autoLodProtectHair: options.autoLodProtectHair,
              autoLodLockBorder: options.autoLodLockBorder,
              allowDownload: options.allowDownload,
              enabled: true,
            })),
          });
          setNotice({
            tone: 'info',
            text: t('library.dropStaged', '已将 {{count}} 个 EFMI 模组加入转换队列', {
              count: res.items.length,
            }),
          });
          void navigate({ to: '/queue' });
        } else if (res.unknown?.length) {
          setNotice({
            tone: 'warn',
            text: t('workspace.unrecognizedPath', '未在所选目录或压缩包中发现 EFMI 模组'),
          });
        }
      } catch (err) {
        setNotice({ tone: 'warn', text: String(err) });
      }
    },
    [navigate, options, selectMod, t],
  );

  const pickModFolder = async () => {
    const res = await call('app.pickDirectory', {
      title: t('workspace.pickModDirTitle', '选择 EFMI 模组目录'),
      initialDir: selectedMod || scanDir || undefined,
    }).catch(() => ({ path: '' }));
    if (res.path) {
      await handlePickedPaths([res.path]);
    }
  };

  const pickModArchive = async () => {
    const res = await call('app.pickFile', {
      title: t('workspace.pickArchiveTitle', '选择 EFMI 模组压缩包'),
      filter: 'Mod archives (*.zip;*.7z;*.rar)|*.zip;*.7z;*.rar|All files (*.*)|*.*',
      initialDir: scanDir || undefined,
      multiple: true,
    }).catch(() => ({ path: '', paths: [] }));
    const picked = res.paths?.length ? res.paths : res.path ? [res.path] : [];
    if (picked.length) {
      await handlePickedPaths(picked);
    }
  };

  const pickScanRootDir = async () => {
    const res = await call('app.pickDirectory', {
      title: t('workspace.pickScanDirTitle', '选择 EFMI 模组扫描目录'),
      initialDir: scanDir || undefined,
    }).catch(() => ({ path: '' }));
    if (res.path) {
      updateSettings({ efmi_mods_dir: res.path });
      await call('settings.set', { patch: { efmi_mods_dir: res.path } }).catch(
        () => undefined,
      );
      scan(res.path);
    }
  };

  const detectScanDirs = async () => {
    const res = await call('efmi.detectDirs').catch(() => ({ dirs: [] as string[] }));
    if (!res.dirs?.length) {
      setNotice({
        tone: 'warn',
        text: t('workspace.noDetectedDir', '未自动探测到 XXMI / EFMI Mods 目录'),
      });
      return;
    }
    const curIdx = res.dirs.indexOf(scanDir);
    const nextDir = res.dirs[(curIdx + 1) % res.dirs.length];
    updateSettings({ efmi_mods_dir: nextDir });
    await call('settings.set', { patch: { efmi_mods_dir: nextDir } }).catch(
      () => undefined,
    );
    scan(nextDir);
    setNotice({
      tone: 'info',
      text: `${t('workspace.switchedScanDir', '已切换扫描目录')}: ${nextDir}`,
    });
  };

  const pickFieldDirectory = async (
    title: string,
    initialDir: string | undefined,
    onPicked: (p: string) => void,
  ) => {
    const res = await call('app.pickDirectory', { title, initialDir }).catch(() => ({
      path: '',
    }));
    if (res.path) {
      onPicked(res.path);
    }
  };

  const convertJob = convertJobId ? jobs[convertJobId] : undefined;
  const jobLogs = useMemo(
    () =>
      convertJobId
        ? logs.filter((entry) => entry.jobId === convertJobId).slice(-300)
        : [],
    [logs, convertJobId],
  );

  const activeChar = useMemo(() => {
    const cid = options.character || inspect?.detected_character || chars[0]?.id;
    return chars.find((c) => c.id === cid) ?? null;
  }, [chars, options.character, inspect?.detected_character]);

  const startConvert = async () => {
    if (!selectedMod) {
      return;
    }
    const persistPatch = {
      install_dir: options.installDir || '',
      out_dir: options.out || '',
      lods: options.lods || '0,1,2,3',
      switches: options.switches !== false,
      colors: options.colors !== false,
      ttl: options.ttl !== false,
      physics: options.physics || 'off',
      audit: Boolean(options.audit),
      max_texture_size: options.maxTextureSize ?? 0,
      allow_download: options.allowDownload !== false,
    };
    updateSettings(persistPatch);
    void call('settings.set', { patch: persistPatch }).catch(() => undefined);
    const fallbackInstallDir =
      typeof settings.install_dir === 'string' && settings.install_dir
        ? settings.install_dir
        : undefined;
    try {
      const result = await call('efmi.convert', {
        ...options,
        modDir: selectedMod,
        installDir: options.installDir || fallbackInstallDir,
        out: options.out || undefined,
        eff: options.eff || undefined,
      });
      setConvertJobId(result.jobId);
    } catch (error) {
      setNotice({ tone: 'warn', text: String(error) });
    }
  };

  const cancelConvert = async () => {
    if (convertJobId) {
      await call('job.cancel', { jobId: convertJobId }).catch(() => undefined);
    }
  };

  const addToQueue = async () => {
    if (!selectedMod) {
      return;
    }
    const res = await call('queue.add', {
      items: [
        {
          modDir: selectedMod,
          name: selectedMod.split(/[\\/]/).pop() || selectedMod,
          character: options.character || undefined,
          detectedCharacter: inspect?.detected_character || undefined,
          detectionReason: inspect?.detected_reason || undefined,
          installDir: options.installDir || undefined,
          out: options.out || undefined,
          lods: options.lods,
          switches: options.switches,
          colors: options.colors,
          ttl: options.ttl,
          materialHighlightPolicy: options.materialHighlightPolicy,
          physics: options.physics,
          audit: options.audit,
          maxTextureSize: options.maxTextureSize,
          optimizeTextures: options.optimizeTextures,
          textureTier: options.textureTier,
          textureMipPolicy: options.textureMipPolicy,
          textureCompressRgba: options.textureCompressRgba,
          autoLod: options.autoLod,
          autoLodPreset: options.autoLodPreset,
          autoLodProtectFace: options.autoLodProtectFace,
          autoLodProtectHair: options.autoLodProtectHair,
          autoLodLockBorder: options.autoLodLockBorder,
          allowDownload: options.allowDownload,
          enabled: true,
        },
      ],
    }).catch(() => ({ added: [] }));
    setNotice({
      tone: res.added.length ? 'ok' : 'info',
      text: res.added.length
        ? t('workspace.addedToQueue', '已加入批量队列')
        : t('queue.alreadyQueued', '该模组已在队列中'),
    });
  };

  const saveProfile = async (profile: ModProfile) => {
    await call('profile.save', { modDir: selectedMod, profile });
    setProfileOpen(false);
    selectMod(selectedMod);
  };

  const filteredMods = useMemo(() => {
    const q = modFilter.trim().toLowerCase();
    if (!q) {
      return mods;
    }
    return mods.filter((m) => m.name.toLowerCase().includes(q));
  }, [mods, modFilter]);

  const openViewerAt = (targetPath: string) => {
    setViewerTarget({ path: targetPath });
    void navigate({ to: '/viewer' });
  };

  return {
    settings,
    scanDir,
    scanning,
    filteredMods,
    selectedMod,
    modFilter,
    setModFilter,
    modPathInput,
    setModPathInput,
    inspect,
    inspecting,
    notice,
    chars,
    activeChar,
    envReady,
    options,
    setOptions,
    convertJob,
    jobLogs,
    profileOpen,
    setProfileOpen,
    scan,
    selectMod,
    probeEnvironment,
    handlePickedPaths,
    pickModFolder,
    pickModArchive,
    pickScanRootDir,
    detectScanDirs,
    pickFieldDirectory,
    startConvert,
    cancelConvert,
    addToQueue,
    saveProfile,
    openViewerAt,
  };
}
