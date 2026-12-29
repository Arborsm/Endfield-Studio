/**
 * State, probing, update checks, installer jobs, cache actions, and setting
 * mutations for the Dependencies & Preferences page.
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { getCurrentWindow } from '@tauri-apps/api/window';
import type { EcosystemId, EcosystemStatusSnapshot } from '../../ecosystems/types';
import { applyLanguage, toBackendLanguage } from '../../i18n';
import { call, onNotification } from '../../rpc/client';
import type {
  BackendJobSummary,
  CacheSummary,
  DepProbeEntry,
  ModuleUpdateInfo,
  WineStatusInfo,
} from '../../rpc/schema';
import { isUpdateModuleRelevant, useAppStore } from '../../stores/appStore';
import { useJobStore } from '../../stores/jobStore';
import {
  DEPS_TAB_KEY,
  ECO_DEP_CARDS,
  readStoredDepsTab,
  type DepCardSpec,
} from './depsSpecs';

export function useDepsController() {
  const { t } = useTranslation();
  const settings = useAppStore((s) => s.settings);
  const updateSettings = useAppStore((s) => s.updateSettings);
  const activeEcosystem = useAppStore((s) => s.activeEcosystem);
  const updateReport = useAppStore((s) => s.updateReport);
  const setUpdateReport = useAppStore((s) => s.setUpdateReport);
  const setDropToast = useAppStore((s) => s.setDropToast);
  const [tab, setTab] = useState<EcosystemId>(() =>
    location.hash === '#texture-plugin' ? 'eff' : readStoredDepsTab(activeEcosystem),
  );
  const [deps, setDeps] = useState<Record<string, DepProbeEntry> | null>(null);
  const [wine, setWine] = useState<WineStatusInfo | null>(null);
  const [runtimes, setRuntimes] = useState<EcosystemStatusSnapshot | null>(null);
  const [checkingUpdates, setCheckingUpdates] = useState(false);
  const [selfUpdateJobId, setSelfUpdateJobId] = useState<string | null>(null);
  const [installJobs, setInstallJobs] = useState<Record<string, string>>({});
  const [editingKey, setEditingKey] = useState<string | null>(null);
  const [pathDraft, setPathDraft] = useState('');
  const [cacheSummary, setCacheSummary] = useState<CacheSummary | null>(null);
  const [cacheLoading, setCacheLoading] = useState(false);
  const [clearingBucket, setClearingBucket] = useState<string | null>(null);
  const jobs = useJobStore((s) => s.jobs);

  useEffect(() => {
    try {
      window.localStorage.setItem(DEPS_TAB_KEY, tab);
    } catch {
      // Ignore storage errors.
    }
  }, [tab]);

  const refreshCache = useCallback(() => {
    setCacheLoading(true);
    call('app.cacheSummary')
      .then((result) => setCacheSummary(result))
      .catch(() => setCacheSummary(null))
      .finally(() => setCacheLoading(false));
  }, []);

  const clearCache = useCallback(
    async (buckets?: string[], key = 'safe') => {
      setClearingBucket(key);
      try {
        const res = await call('app.clearCache', buckets ? { buckets } : {});
        if (res?.summary) {
          setCacheSummary(res.summary);
        } else {
          refreshCache();
        }
      } catch {
        // Ignore clear errors.
      } finally {
        setClearingBucket(null);
      }
    },
    [refreshCache],
  );

  const probeSequence = useRef(0);
  const wineSequence = useRef(0);
  const updateSequence = useRef(0);
  const refreshWine = useCallback(() => {
    const request = ++wineSequence.current;
    call('deps.wineStatus')
      .then((result) => { if (request === wineSequence.current) setWine(result.wine); })
      .catch(() => { if (request === wineSequence.current) setWine(null); });
  }, []);

  const checkUpdates = useCallback(
    async (force: boolean, simulateUpdate = false) => {
      const request = ++updateSequence.current;
      setCheckingUpdates(true);
      try {
        const result = await call('app.checkUpdates', { force, simulateUpdate });
        if (request !== updateSequence.current) return;
        setUpdateReport(result);
        if (simulateUpdate) {
          setDropToast({
            tone: 'info',
            message: t('deps.simUpdateActive', '已进入更新流程模拟模式（不会覆盖本地程序）'),
            ts: Date.now(),
          });
        }
      } catch (err) {
        if (request === updateSequence.current && (force || simulateUpdate)) {
          setDropToast({ tone: 'error', message: String(err), ts: Date.now() });
        }
      } finally {
        if (request === updateSequence.current) setCheckingUpdates(false);
      }
    },
    [setDropToast, setUpdateReport, t],
  );

  const probe = useCallback(async (force = true, refreshUpdates = true) => {
    const request = ++probeSequence.current;
    const updates = ++updateSequence.current;
    setCheckingUpdates(false);
    refreshWine();
    call('ecosystem.status')
      .then((snap) => { if (request === probeSequence.current) setRuntimes(snap); })
      .catch(() => { if (request === probeSequence.current) setRuntimes(null); });
    try {
      const result = await call('deps.list', { force });
      if (request !== probeSequence.current) return;
      setDeps(result.deps);
      // Reuse this local snapshot and the remote release cache. Only an explicit
      // update check should force another round of GitHub requests.
      if (refreshUpdates && updates === updateSequence.current) void checkUpdates(false);
    } catch (err) {
      if (request === probeSequence.current) {
        setDropToast({ tone: 'error', message: String(err), ts: Date.now() });
      }
    }
  }, [checkUpdates, refreshWine, setDropToast]);

  const selfUpdateJob = selfUpdateJobId ? jobs[selfUpdateJobId] : undefined;

  useEffect(() => {
    if (!selfUpdateJob || selfUpdateJob.status === 'running') {
      return;
    }
    if (selfUpdateJob.status === 'done') {
      const isDry = selfUpdateJob.artifacts?.dryRun === '1';
      const launched = selfUpdateJob.artifacts?.launched === '1';
      if (isDry) {
        setDropToast({
          tone: 'success',
          message: t(
            'deps.selfUpdateDryDone',
            '自更新演练完成：下载与 SHA256 校验通过（未启动安装器）',
          ),
          ts: Date.now(),
        });
      } else if (launched) {
        setDropToast({
          tone: 'success',
          message: t('deps.selfUpdateLaunching', '安装器已启动，即将关闭当前窗口以完成覆盖升级…'),
          ts: Date.now(),
        });
        if (typeof window !== 'undefined' && '__TAURI_INTERNALS__' in window) {
          window.setTimeout(() => {
            void getCurrentWindow().close();
          }, 1200);
        }
      }
    } else if (selfUpdateJob.status === 'error') {
      setDropToast({
        tone: 'error',
        message: selfUpdateJob.error || t('deps.selfUpdateFailed', '自更新失败'),
        ts: Date.now(),
      });
    }
  }, [selfUpdateJob?.status, selfUpdateJob, setDropToast, t]);

  const startSelfUpdate = useCallback(
    async (mod: ModuleUpdateInfo) => {
      const dryRun = Boolean(mod.simulated || !mod.installer_url);
      try {
        const res = await call('app.downloadSelfUpdate', {
          url: mod.installer_url || undefined,
          name: mod.installer_name || `Endfield-Studio-Installer-${mod.remote_version}.exe`,
          sha256: mod.installer_sha256 || undefined,
          launch: !dryRun,
          dryRun,
        });
        setSelfUpdateJobId(res.jobId);
      } catch (err) {
        setDropToast({ tone: 'error', message: String(err), ts: Date.now() });
      }
    },
    [setDropToast],
  );

  const cancelSelfUpdate = useCallback(async () => {
    if (!selfUpdateJobId) return;
    await call('job.cancel', { jobId: selfUpdateJobId }).catch(() => undefined);
  }, [selfUpdateJobId]);

  useEffect(() => {
    void probe(false, !useAppStore.getState().updateReport);
    refreshCache();
    const unsubscribe = onNotification('job.done', (payload) => {
      const job = payload as BackendJobSummary;
      if (job?.kind !== 'deps' || !job.jobId) return;
      setInstallJobs((current) => Object.fromEntries(
        Object.entries(current).filter(([, id]) => id !== job.jobId),
      ));
      if (job.status === 'error' && job.error) {
        setDropToast({ tone: 'error', message: job.error, ts: Date.now() });
      }
      // A successful installer has already forced a disk probe before job.done.
      // Errors, cancellations and uninstalls also invalidate the previous snapshot.
      void probe(false);
    });
    return () => {
      unsubscribe();
      ++probeSequence.current;
      ++wineSequence.current;
      ++updateSequence.current;
    };
  }, [probe, refreshCache, setDropToast]);

  const updatesByKey: Record<string, ModuleUpdateInfo> = {};
  for (const m of updateReport?.modules ?? []) {
    updatesByKey[m.key] = m;
  }
  const studioUpdate = updatesByKey.studio;
  const totalUpdateCount = (updateReport?.modules ?? []).filter(
    (m) => m.has_update && isUpdateModuleRelevant(m.key, settings),
  ).length;

  const trackInstall = (keys: string[], jobId: string) => {
    // A fast CLI can finish before the deps.install RPC response arrives.
    const job = useJobStore.getState().jobs[jobId];
    if (job && job.status !== 'running') return;
    setInstallJobs((current) => {
      const next = { ...current };
      for (const key of keys) next[key] = jobId;
      return next;
    });
  };

  const runAction = async (cardKey: string, action: string, extra?: { winePrefix?: string }) => {
    try {
      let indexFile: string | undefined;
      if (action === 'import-index') {
        const picked = await call('app.pickFile', {
          title: t('deps.pickIndexTitle', '选择离线 .effindex / .gz 索引包'),
          filter:
            'Index Archives (*.gz;*.effindex;*.eidx)|*.gz;*.effindex;*.eidx|All files (*.*)|*.*',
        });
        if (!picked.path) {
          return;
        }
        indexFile = picked.path;
      }
      const result = await call('deps.install', {
        component: action,
        indexFile,
        winePrefix: extra?.winePrefix,
      });
      if (result.jobId) trackInstall([cardKey], result.jobId);
    } catch (error) {
      setDropToast({ tone: 'error', message: String(error), ts: Date.now() });
    }
  };

  const activeCards = ECO_DEP_CARDS[tab];
  const installAll = async () => {
    try {
      const missingCards = activeCards.filter(
        (c) => c.installAllAction && deps?.[c.key]?.ok !== true,
      );
      if (!missingCards.length) {
        return;
      }
      const actions = missingCards
        .map((c) => c.installAllAction)
        .filter((act): act is string => Boolean(act));
      const res = await call('deps.install', {
        component: 'all',
        components: actions,
      });
      if (res.jobId) trackInstall(missingCards.map((card) => card.key), res.jobId);
    } catch (error) {
      setDropToast({ tone: 'error', message: String(error), ts: Date.now() });
    }
  };

  const cancel = async (componentKey: string) => {
    const jobId = installJobs[componentKey];
    if (jobId) {
      await call('deps.cancel', { jobId }).catch(() => undefined);
    }
  };

  const browseForCard = async (card: DepCardSpec, currentPath: string) => {
    const settingKey = card.settingKey;
    if (!settingKey) {
      return;
    }
    try {
      const res =
        card.canBrowse === 'file'
          ? await call('app.pickFile', {
              title: card.fallbackTitle,
              filter: card.browseFilter,
            })
          : await call('app.pickDirectory', {
              title: card.fallbackTitle,
              initialDir: currentPath,
            });
      if (res.path) {
        updateSettings({ [settingKey]: res.path });
        await call('settings.set', { patch: { [settingKey]: res.path } }).catch(
          () => undefined,
        );
        probe();
      }
    } catch {
      setEditingKey(card.key);
      setPathDraft(currentPath);
    }
  };

  const saveCustomPath = async (settingKey: string) => {
    const clean = pathDraft.trim().replace(/^"|"$/g, '');
    updateSettings({ [settingKey]: clean });
    await call('settings.set', { patch: { [settingKey]: clean } }).catch(() => undefined);
    setEditingKey(null);
    probe();
  };

  const patchSetting = async (patch: Record<string, unknown>) => {
    updateSettings(patch);
    if (typeof patch.language === 'string') {
      applyLanguage(patch.language);
    }
    await call('settings.set', { patch }).catch(() => undefined);
    if (typeof patch.language === 'string') {
      await call('app.setLanguage', {
        language: toBackendLanguage(patch.language),
      }).catch(() => undefined);
    }
    if ('wine_prefix' in patch || 'wine_binary' in patch ||
        Object.keys(patch).some((k) => k.endsWith('_dir') || k.endsWith('_path'))) {
      void probe();
    }
  };

  const saveWinePrefix = async (value: string) => {
    const clean = value.trim().replace(/^"|"$/g, '');
    updateSettings({ wine_prefix: clean });
    await call('settings.set', { patch: { wine_prefix: clean || null } }).catch(
      () => undefined,
    );
    setEditingKey(null);
    void probe();
  };

  const browseWinePrefix = async () => {
    const current = String(settings.wine_prefix || wine?.prefix || '');
    try {
      const picked = await call('app.pickDirectory', {
        title: t('deps.wine.title', 'Wine 运行环境'),
        initialDir: current,
      });
      if (picked.path) {
        await saveWinePrefix(picked.path);
      }
    } catch {
      setEditingKey('wine_prefix');
      setPathDraft(current);
    }
  };

  const anyMissingInTab =
    deps != null &&
    activeCards.some((c) => c.installAllAction && deps[c.key]?.ok !== true);

  const ecoUpdateCount = (eco: EcosystemId): number =>
    ECO_DEP_CARDS[eco].filter(
      (c) => updatesByKey[c.key]?.has_update || deps?.[c.key]?.needs_update,
    ).length;

  return {
    settings,
    jobs,
    tab,
    setTab,
    deps,
    wine,
    runtimes,
    updateReport,
    checkingUpdates,
    selfUpdateJob,
    installJobs,
    editingKey,
    setEditingKey,
    pathDraft,
    setPathDraft,
    cacheSummary,
    cacheLoading,
    clearingBucket,
    updatesByKey,
    studioUpdate,
    totalUpdateCount,
    activeCards,
    anyMissingInTab,
    ecoUpdateCount,
    probe,
    refreshWine,
    refreshCache,
    clearCache,
    checkUpdates,
    startSelfUpdate,
    cancelSelfUpdate,
    runAction,
    installAll,
    cancel,
    browseForCard,
    saveCustomPath,
    patchSetting,
    saveWinePrefix,
    browseWinePrefix,
  };
}
