/**
 * Unified Convert & Batch Queue page (2-pane frosted layout):
 * - Left frosted column: queue list, Add Folder/Archives/Scan EFMI, Retry/Clear, installDir, Start/Cancel batch.
 * - Right frosted pane: Per-mod detailed CLI configuration + frosted 8-stage execution timeline + live log dock + ProfileEditor + live CLI preview.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from '@tanstack/react-router';
import { invoke } from '@tauri-apps/api/core';
import {
  Button,
  Checkbox,
  Input,
  ProgressBar,
  Text,
} from '@fluentui/react-components';
import {
  buildCharVisualList,
  CharacterThumb,
  findCharVisual,
} from '../../components/CharacterAvatarPicker';
import {
  ExternalLinkIcon,
  FolderIcon,
  PlayIcon,
  PlusIcon,
  RefreshIcon,
  SearchIcon,
  TrashIcon,
  ViewerIcon,
} from '../../components/Icons';
import {
  GoldButton,
  StatusPill,
  type PillTone,
} from '../../components/StudioPrimitives';
import {
  dropDuplicateSummary,
  dropUnknownSummary,
  type DropTrFn,
  type DropUnknownEntry,
} from '../../files/dropFeedback';
import { pickDirectoriesMulti } from '../../native/pickers';
import { call, onNotification } from '../../rpc/client';
import type { QueueItemRecord } from '../../rpc/schema';
import { useAppStore } from '../../stores/appStore';
import { useJobStore } from '../../stores/jobStore';
import { countItemOverrides, QueueItemConfigPane } from './QueueItemConfigPane';
import {
  BatchExportSummaryBar,
  BatchExportSummaryView,
} from './QueueExportSummary';
import { aggregateBatchSummary, formatDuration } from './queueSummaryUtils';
import { QueueScanDialog } from './QueueScanDialog';

const isTauri = () => typeof window !== 'undefined' && '__TAURI_INTERNALS__' in window;

const STATUS_TONES: Record<string, PillTone> = {
  pending: 'info',
  running: 'accent',
  done: 'success',
  error: 'error',
  cancelled: 'warning',
};

async function openLocalPath(path: string): Promise<void> {
  if (!path.trim()) return;
  if (isTauri()) {
    try {
      await invoke('open_path', { path });
      return;
    } catch {
      // Fall through to RPC.
    }
  }
  await call('app.openPath', { path }).catch(() => undefined);
}

export function QueuePage({
  targetEcosystem = 'eff',
}: { targetEcosystem?: 'eff' | 'bem' } = {}) {
  const { t, i18n } = useTranslation();
  const navigate = useNavigate();
  const settings = useAppStore((s) => s.settings);
  const updateSettings = useAppStore((s) => s.updateSettings);
  const chars = useAppStore((s) => s.catalogChars);
  const setCatalogChars = useAppStore((s) => s.setCatalogChars);
  const setViewerTarget = useAppStore((s) => s.setViewerTarget);
  const setWorkshopTarget = useAppStore((s) => s.setWorkshopTarget);
  const setDropToast = useAppStore((s) => s.setDropToast);
  const jobs = useJobStore((s) => s.jobs);
  const allLogs = useJobStore((s) => s.logs);

  const isEn = i18n.language.toLowerCase().startsWith('en');
  const charVisuals = useMemo(() => buildCharVisualList(chars, isEn), [chars, isEn]);

  const activeTargetEco: 'eff' | 'bem' = targetEcosystem === 'bem' ? 'bem' : 'eff';

  const [items, setItems] = useState<QueueItemRecord[]>([]);
  const [selectedId, setSelectedId] = useState<string>('');
  const [running, setRunning] = useState(false);
  const [singleBusy, setSingleBusy] = useState(false);
  const [scanOpen, setScanOpen] = useState(false);
  const [summaryViewOpen, setSummaryViewOpen] = useState(false);
  const [lastScanDir, setLastScanDir] = useState<string>(
    (settings.efmi_mods_dir as string) || '',
  );
  const [installDir, setInstallDir] = useState<string>(
    (settings.install_dir as string) || '',
  );
  const lastRunningQidRef = useRef<string>('');
  const prevRunningRef = useRef<boolean>(false);

  const batchSummary = useMemo(() => aggregateBatchSummary(items), [items]);

  useEffect(() => {
    if (prevRunningRef.current && !running && batchSummary.finishedCount >= 2) {
      setSummaryViewOpen(true);
    }
    if (batchSummary.finishedCount === 0 && summaryViewOpen) {
      setSummaryViewOpen(false);
    }
    prevRunningRef.current = running;
  }, [running, batchSummary.finishedCount, summaryViewOpen]);

  const toast = useCallback(
    (message: string, tone: 'info' | 'success' | 'warning' | 'error' = 'info') => {
      setDropToast({ tone, message, ts: Date.now() });
    },
    [setDropToast],
  );

  const refresh = useCallback(() => {
    call('queue.list')
      .then((result) => {
        const list = result.items ?? [];
        setItems(list);
        setRunning(result.running);
        setSelectedId((prev) =>
          prev && list.some((i) => i.queueId === prev) ? prev : list[0]?.queueId || '',
        );
      })
      .catch(() => undefined);
  }, []);

  useEffect(() => {
    refresh();
    return onNotification('queue.changed', (params) => {
      const p = params as { items?: QueueItemRecord[]; running?: boolean };
      const list = p.items ?? [];
      setItems(list);
      setRunning(p.running ?? false);
      const nowRunning = list.find((i) => i.status === 'running');
      if (nowRunning && nowRunning.queueId !== lastRunningQidRef.current) {
        lastRunningQidRef.current = nowRunning.queueId;
        setSelectedId(nowRunning.queueId);
      } else {
        setSelectedId((prev) =>
          prev && list.some((i) => i.queueId === prev) ? prev : list[0]?.queueId || '',
        );
      }
    });
  }, [refresh]);

  useEffect(() => {
    if (chars.length > 0) return;
    call('chars.list', {})
      .then((r) => {
        if (Array.isArray(r.characters)) {
          setCatalogChars(r.characters, i18n.language);
        }
      })
      .catch(() => undefined);
  }, [chars.length, setCatalogChars, i18n.language]);

  useEffect(() => {
    if (installDir) return;
    call('env.probe')
      .then((res) => {
        const preferred = res.env?.game_dir?.library_dir || res.env?.game_dir?.mods_dir || '';
        if (preferred) {
          setInstallDir(preferred);
          updateSettings({ install_dir: preferred });
          void call('settings.set', { patch: { install_dir: preferred } }).catch(() => undefined);
        }
      })
      .catch(() => undefined);
  }, [installDir, updateSettings]);

  const saveInstallDir = (next: string) => {
    setInstallDir(next);
    updateSettings({ install_dir: next });
    void call('settings.set', { patch: { install_dir: next } }).catch(() => undefined);
  };

  const pickInstallDir = async () => {
    const res = await call('app.pickDirectory', {
      title: t('workspace.pickInstallTitle', '选择安装目标目录'),
      initialDir: installDir || undefined,
    }).catch(() => ({ path: '' }));
    if (res.path) saveInstallDir(res.path);
  };

  const switchQueueTarget = async (nextEco: 'eff' | 'bem') => {
    const editableTargets = items.filter(
      (it) => it.status !== 'running' && (it.targetEcosystem || 'eff') !== nextEco,
    );
    if (editableTargets.length > 0) {
      setItems((prev) =>
        prev.map((it) =>
          it.status !== 'running' ? { ...it, targetEcosystem: nextEco } : it,
        ),
      );
      await Promise.all(
        editableTargets.map((it) =>
          call('queue.update', {
            queueId: it.queueId,
            patch: { targetEcosystem: nextEco },
          }).catch(() => undefined),
        ),
      );
    }
    void navigate({ to: nextEco === 'bem' ? '/eco/bem/queue' : '/queue' });
  };

  const ingestPaths = async (paths: string[]) => {
    if (!paths.length) return;
    const res = await call('queue.ingest', {
      paths,
      targetEcosystem: activeTargetEco,
      deploy: activeTargetEco === 'bem' ? true : undefined,
      installDir: activeTargetEco === 'eff' ? installDir || undefined : undefined,
      lods: (settings.lods as string) || '0,1,2,3',
      switches: settings.switches !== false,
      generateStudioPanel: activeTargetEco === 'eff' ? true : undefined,
      colors: settings.colors !== false,
      ttl: settings.ttl !== false,
      physics:
        (settings.physics as string) === 'inherit' || settings.physics === true ? 'inherit' : 'off',
      audit: Boolean(settings.audit),
      maxTextureSize: Number(settings.max_texture_size ?? 0),
      optimizeTextures: true,
      textureTier: 'smart',
      textureMipPolicy: 'auto',
      materialHighlightPolicy: activeTargetEco === 'eff' ? 'auto' : undefined,
      textureCompressRgba: true,
      autoLod: true,
      autoLodPreset: 'quality',
      autoLodProtectFace: true,
      autoLodProtectHair: true,
      autoLodLockBorder: true,
      allowDownload: settings.allow_download !== false,
    }).catch(() => ({
      added: [] as QueueItemRecord[],
      effPaths: [] as string[],
      unknown: [] as DropUnknownEntry[],
      duplicates: [] as DropUnknownEntry[],
    }));
    if (res.effPaths?.length) {
      await call('library.drop', { paths: res.effPaths }).catch(() => undefined);
    }
    const parts: string[] = [];
    if (res.added.length) {
      parts.push(t('library.batchAdded', '已入队 {{count}} 个模组', { count: res.added.length }));
      setSelectedId(res.added[0].queueId);
    }
    if (res.duplicates?.length) parts.push(dropDuplicateSummary(t as DropTrFn, res.duplicates));
    if (res.effPaths?.length) {
      parts.push(t('library.dropImported', '已导入 {{count}} 个 EFF 包', { count: res.effPaths.length }));
    }
    if (res.unknown?.length) parts.push(dropUnknownSummary(t as DropTrFn, res.unknown));
    if (parts.length) toast(parts.join(' · '), res.added.length ? 'success' : 'warning');
  };

  const addFolder = async () => {
    const pickedMulti = await pickDirectoriesMulti({
      title: t('queue.pickFolders', '选择 EFMI 模组目录（支持按 Ctrl/Shift 多选）'),
      initialDir: lastScanDir || undefined,
    });
    if (pickedMulti.length > 0) {
      await ingestPaths(pickedMulti);
      return;
    }
    const res = await call('app.pickDirectory', {
      title: t('queue.pickFolder', '选择 EFMI 模组目录'),
      initialDir: lastScanDir || undefined,
    }).catch(() => ({ path: '' }));
    if (res.path) await ingestPaths([res.path]);
  };

  const addArchives = async () => {
    const res = await call('app.pickFile', {
      title: t('queue.pickArchives', '选择模组压缩包（支持多选）'),
      multiple: true,
      filter: 'Archives (*.zip;*.7z;*.rar)|*.zip;*.7z;*.rar|All files (*.*)|*.*',
    }).catch(() => ({ path: '', paths: [] as string[] }));
    const list = res.paths?.length ? res.paths : res.path ? [res.path] : [];
    if (list.length) await ingestPaths(list);
  };

  const queuedPathSet = useMemo(() => {
    const set = new Set<string>();
    for (const it of items) {
      if ((it.status === 'pending' || it.status === 'running') && it.modDir) {
        set.add(it.modDir.replace(/\\/g, '/').replace(/\/+$/, '').toLowerCase());
      }
    }
    return set;
  }, [items]);

  const patchItem = async (queueId: string, patch: Record<string, unknown>) => {
    setItems((prev) =>
      prev.map((it) => (it.queueId === queueId ? { ...it, ...patch } : it)),
    );
    await call('queue.update', { queueId, patch }).catch(() => undefined);
  };

  const selectedItem = items.find((i) => i.queueId === selectedId) ?? items[0] ?? null;

  const selectedJob = selectedItem?.jobId ? jobs[selectedItem.jobId] : undefined;
  const selectedLogs = useMemo(() => {
    const jid = selectedItem?.jobId;
    if (!jid) return [];
    return allLogs.filter((l) => l.jobId === jid);
  }, [allLogs, selectedItem?.jobId]);

  const effectiveTargetFor = (item: QueueItemRecord): 'eff' | 'bem' => {
    if (item.targetEcosystem === 'bem') return 'bem';
    if (item.targetEcosystem === 'eff') return 'eff';
    return activeTargetEco;
  };

  const resetItemDefaults = async (item: QueueItemRecord) => {
    await patchItem(item.queueId, {
      lods: '0,1,2,3',
      maxTextureSize: 0,
      optimizeTextures: true,
      textureTier: 'smart',
      textureMipPolicy: 'auto',
      textureCompressRgba: true,
      autoLod: true,
      autoLodPreset: 'quality',
      autoLodProtectFace: true,
      autoLodProtectHair: true,
      autoLodLockBorder: true,
      bodyBase: true,
      bakeShapes: false,
      shapeProbe: false,
      physics: 'off',
      switches: true,
      ...(effectiveTargetFor(item) === 'eff'
        ? {
          generateStudioPanel: true,
          cutoutMode: 'auto',
          cutoutMaxDim: 0,
          materialHighlightPolicy: 'auto',
        }
        : {}),
      colors: true,
      ttl: true,
      ttlMaterialToken: '',
      dropParts: [],
      collapseSwitches: [],
      switchKeys: [],
      switchLabels: [],
      out: '',
      eff: '',
      installDir: '',
      regenerateSource: false,
      backend: 'blender-exe',
      legacyMultiprocess: false,
      audit: false,
      keepBlends: false,
      forceOut: false,
      allowDownload: true,
      staticOnly: false,
      bemName: '',
      bemAuthor: '',
    });
    toast(t('deps.dataRootReset', '已恢复默认'), 'info');
  };

  const syncSelectedToAll = async (source: QueueItemRecord) => {
    const targetEcosystem = effectiveTargetFor(source);
    const sharedPatch: Record<string, unknown> = {
      lods: source.lods || '0,1,2,3',
      maxTextureSize: Number(source.maxTextureSize ?? 0),
      optimizeTextures: source.optimizeTextures !== false,
      textureTier: source.textureTier || 'smart',
      textureMipPolicy: source.textureMipPolicy || 'auto',
      textureCompressRgba: source.textureCompressRgba !== false,
      autoLod: source.autoLod !== false,
      autoLodPreset: source.autoLodPreset || 'quality',
      autoLodProtectFace: source.autoLodProtectFace !== false,
      autoLodProtectHair: source.autoLodProtectHair !== false,
      autoLodLockBorder: source.autoLodLockBorder !== false,
      bodyBase: source.bodyBase !== false,
      bakeShapes: Boolean(source.bakeShapes),
      shapeProbe: Boolean(source.shapeProbe),
      physics: source.physics || 'off',
      switches: source.switches !== false,
      ...(targetEcosystem === 'eff'
        ? {
          generateStudioPanel: source.generateStudioPanel !== false,
          cutoutMode: source.cutoutMode || 'auto',
          cutoutMaxDim: Number(source.cutoutMaxDim ?? 0),
          materialHighlightPolicy: source.materialHighlightPolicy || 'auto',
        }
        : {}),
      colors: source.colors !== false,
      ttl: source.ttl !== false,
      regenerateSource: Boolean(source.regenerateSource),
      backend: source.backend || 'blender-exe',
      legacyMultiprocess: Boolean(source.legacyMultiprocess),
      audit: Boolean(source.audit),
      keepBlends: Boolean(source.keepBlends),
      forceOut: Boolean(source.forceOut),
      allowDownload: source.allowDownload !== false,
      deploy: source.deploy !== false,
      autoEnable: Boolean(source.autoEnable),
      staticOnly: Boolean(source.staticOnly),
      targetEcosystem,
    };
    const targets = items.filter((i) => i.queueId !== source.queueId && i.status !== 'running');
    await Promise.all(targets.map((it) => patchItem(it.queueId, sharedPatch)));
    toast(t('queue.syncedAll', '已同步参数到其余 {{count}} 项', { count: targets.length }), 'success');
  };

  const runSingleItem = async (item: QueueItemRecord, opts?: { forceOut?: boolean }) => {
    setSingleBusy(true);
    try {
      const target = effectiveTargetFor(item);
      if ((item.targetEcosystem || 'eff') !== target) {
        await patchItem(item.queueId, { targetEcosystem: target });
      }
      const isReconvert =
        Boolean(opts?.forceOut) ||
        item.status === 'done' ||
        item.status === 'error' ||
        item.status === 'cancelled';
      await call('queue.start', { queueId: item.queueId, forceOut: isReconvert });
      setSelectedId(item.queueId);
      toast(t('queue.startedSingle', '已启动转换：{{name}}', { name: item.name }), 'success');
    } catch (err) {
      toast(String(err), 'error');
    } finally {
      setSingleBusy(false);
    }
  };

  const enabledPendingCount = items.filter(
    (i) => i.status === 'pending' && i.enabled !== false,
  ).length;
  const hasFailed = items.some((i) => i.status === 'error' || i.status === 'cancelled');
  const hasFinished = items.some((i) => i.status === 'done' || i.status === 'error' || i.status === 'cancelled');

  return (
    <div className="studio-queue-shell">
      {/* Left Frosted Queue Column */}
      <aside
        className="studio-queue-left"
        style={{
          borderRight: '1px solid var(--studio-border)',
          background: 'var(--studio-nav-bg)',
          display: 'flex',
          flexDirection: 'column',
          minHeight: 0,
        }}
      >
        <div
          style={{
            padding: '12px 14px',
            borderBottom: '1px solid var(--studio-border)',
            display: 'flex',
            flexDirection: 'column',
            gap: 9,
            flexShrink: 0,
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6 }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 7 }}>
              <strong style={{ fontSize: 14.5 }}>{t('queue.title', '转换队列')}</strong>
              <StatusPill tone="neutral">{items.length}</StatusPill>
            </div>
            <div className="studio-seg-group" role="group" aria-label={t('queue.targetFormat', '目标格式')}>
              <button
                type="button"
                className={`studio-seg-btn ${activeTargetEco === 'eff' ? 'studio-seg-btn-active' : ''}`}
                onClick={() => void switchQueueTarget('eff')}
              >
                EFF
              </button>
              <button
                type="button"
                className={`studio-seg-btn ${activeTargetEco === 'bem' ? 'studio-seg-btn-active' : ''}`}
                onClick={() => void switchQueueTarget('bem')}
              >
                BEM
              </button>
            </div>
          </div>

          <div className="studio-queue-add-row">
            <button
              type="button"
              className="studio-queue-tool-btn"
              title={t('queue.pickFolders', '选择 EFMI 模组目录（支持多选）')}
              onClick={() => void addFolder()}
            >
              <PlusIcon size={12} />
              <span>{t('queue.addFolderShort', '目录')}</span>
            </button>
            <button
              type="button"
              className="studio-queue-tool-btn"
              title={t('queue.pickArchives', '选择模组压缩包（支持多选）')}
              onClick={() => void addArchives()}
            >
              <PlusIcon size={12} />
              <span>{t('queue.addArchives', '压缩包')}</span>
            </button>
            <button
              type="button"
              className="studio-queue-tool-btn"
              title={t('queue.scanDialogTitle', '扫描目录并勾选要导入的模组')}
              onClick={() => setScanOpen(true)}
            >
              <SearchIcon size={12} />
              <span>{t('queue.scanSelect', '扫描选择')}</span>
            </button>
          </div>

          {hasFailed || hasFinished ? (
            <div style={{ display: 'flex', gap: 6 }}>
              {hasFailed ? (
                <button
                  type="button"
                  className="studio-queue-tool-btn studio-queue-tool-btn-subtle"
                  style={{ flex: 1 }}
                  onClick={() => void call('queue.retryFailed').catch(() => undefined)}
                >
                  <RefreshIcon size={12} />
                  <span>{t('queue.retryFailed', '重试失败')}</span>
                </button>
              ) : null}
              {hasFinished ? (
                <button
                  type="button"
                  className="studio-queue-tool-btn studio-queue-tool-btn-subtle"
                  style={{ flex: 1 }}
                  onClick={() => void call('queue.clear', { onlyFinished: true }).catch(() => undefined)}
                >
                  <span>{t('queue.clearFinished', '清除已完成')}</span>
                </button>
              ) : null}
            </div>
          ) : null}
        </div>

        <div style={{ flex: 1, minHeight: 0, overflowY: 'auto', padding: '10px 12px', display: 'flex', flexDirection: 'column', gap: 7 }}>
          {items.length === 0 ? (
            <div style={{ padding: '36px 12px', textAlign: 'center', color: 'var(--studio-text-muted)', fontSize: 12.5 }}>
              {t('queue.emptyHint', '拖入 EFMI 模组目录或压缩包至此即可开始')}
            </div>
          ) : (
            items.map((item) => {
              const selected = selectedItem?.queueId === item.queueId;
              const job = item.jobId ? jobs[item.jobId] : undefined;
              const pct =
                typeof job?.progress?.percent === 'number' ? job.progress.percent : undefined;
              const stepName =
                typeof job?.progress?.name === 'string' ? job.progress.name : '';
              const itemEco = effectiveTargetFor(item);
              const ov = countItemOverrides(item, itemEco);
              const outDir = item.artifacts?.installed || item.artifacts?.out;

              const statusLabelMap: Record<string, string> = {
                pending: t('jobs.pending', '等待中'),
                running: t('jobs.running', '运行中'),
                done: t('jobs.done', '完成'),
                error: t('jobs.error', '失败'),
                cancelled: t('jobs.cancelled', '已取消'),
              };
              const targetKey = item.character || item.detectedCharacter || '';
              const visual = findCharVisual(targetKey, charVisuals);
              const visualLabel = visual
                ? `${visual.shortName}${visual.formBadge ? `·${visual.formBadge}` : ''}`
                : '';

              return (
                <div
                  key={item.queueId}
                  className="studio-queue-card studio-sub-box"
                  data-selected={selected && !summaryViewOpen ? '1' : undefined}
                  onClick={() => {
                    setSelectedId(item.queueId);
                    setSummaryViewOpen(false);
                  }}
                >
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                    <div onClick={(e) => e.stopPropagation()} style={{ flexShrink: 0 }}>
                      <Checkbox
                        checked={item.enabled !== false}
                        disabled={item.status === 'running'}
                        onChange={(_e, d) =>
                          void patchItem(item.queueId, { enabled: Boolean(d.checked) })
                        }
                      />
                    </div>
                    <CharacterThumb
                      visual={visual}
                      fallbackText={item.name}
                      size={36}
                      radius={8}
                    />
                    <div style={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column', gap: 3 }}>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                        <strong
                          style={{
                            flex: 1,
                            minWidth: 0,
                            fontSize: 12.5,
                            overflow: 'hidden',
                            textOverflow: 'ellipsis',
                            whiteSpace: 'nowrap',
                          }}
                          title={item.name}
                        >
                          {item.name}
                        </strong>
                        <StatusPill tone={STATUS_TONES[item.status] ?? 'neutral'}>
                          {statusLabelMap[item.status] ?? item.status}
                        </StatusPill>
                      </div>
                    </div>
                  </div>

                  <div className="studio-queue-meta-row">
                    <StatusPill tone={itemEco === 'bem' ? 'info' : 'accent'} style={{ flexShrink: 0 }}>
                      {itemEco.toUpperCase()}
                    </StatusPill>
                    {visual ? (
                      <StatusPill
                        tone="neutral"
                        title={visualLabel}
                        style={{ flexShrink: 1, minWidth: 0, maxWidth: 118, overflow: 'hidden' }}
                      >
                        <span className="studio-queue-pill-text">{visualLabel}</span>
                      </StatusPill>
                    ) : targetKey ? (
                      <StatusPill
                        tone="neutral"
                        title={targetKey}
                        style={{ flexShrink: 1, minWidth: 0, maxWidth: 118, overflow: 'hidden' }}
                      >
                        <span className="studio-queue-pill-text">{targetKey}</span>
                      </StatusPill>
                    ) : null}
                    {ov > 0 ? (
                      <StatusPill tone="neutral" style={{ flexShrink: 0 }}>
                        {t('queue.customShort', '定制 {{count}}', { count: ov })}
                      </StatusPill>
                    ) : null}
                    {item.status !== 'running' ? (
                      <div className="studio-queue-card-actions" onClick={(e) => e.stopPropagation()}>
                        {item.status === 'done' && outDir ? (
                          <>
                            <button
                              type="button"
                              className="studio-queue-icon-btn"
                              title={t('workspace.openInViewer', '在 3D 查看器中预览')}
                              aria-label={t('workspace.openInViewer', '在 3D 查看器中预览')}
                              onClick={() => {
                                setViewerTarget({ path: outDir, name: item.name });
                                void navigate({ to: '/viewer' });
                              }}
                            >
                              <ViewerIcon size={12} />
                            </button>
                            <button
                              type="button"
                              className="studio-queue-icon-btn"
                              title={t('library.openDir', '打开目录')}
                              aria-label={t('library.openDir', '打开目录')}
                              onClick={() => void openLocalPath(outDir)}
                            >
                              <ExternalLinkIcon size={12} />
                            </button>
                          </>
                        ) : null}
                        <button
                          type="button"
                          className="studio-queue-icon-btn studio-queue-icon-btn-danger"
                          title={t('queue.remove', '移除')}
                          aria-label={t('queue.remove', '移除')}
                          onClick={() =>
                            void call('queue.remove', { queueId: item.queueId }).catch(() => undefined)
                          }
                        >
                          <TrashIcon size={12} />
                        </button>
                      </div>
                    ) : null}
                  </div>

                  {item.status === 'running' ? (
                    <div style={{ paddingLeft: 28, display: 'flex', flexDirection: 'column', gap: 3 }}>
                      <ProgressBar value={pct != null ? pct / 100 : undefined} />
                      {stepName ? (
                        <Text
                          size={100}
                          style={{
                            color: 'var(--studio-text-muted)',
                            overflow: 'hidden',
                            textOverflow: 'ellipsis',
                            whiteSpace: 'nowrap',
                          }}
                        >
                          {stepName}
                          {pct != null ? ` (${Math.round(pct)}%)` : ''}
                        </Text>
                      ) : null}
                    </div>
                  ) : null}
                  {item.status === 'done' && item.summary ? (
                    <div className="studio-queue-card-summary">
                      <span>
                        {t('queue.summary.cardMini', '{{meshes}} 网格 · {{switches}} 开关', {
                          meshes: item.summary.counts.meshes,
                          switches: item.summary.counts.switches,
                        })}
                        {item.summary.durationSec != null
                          ? ` · ${formatDuration(item.summary.durationSec)}`
                          : ''}
                      </span>
                      {item.summary.warningCount > 0 ? (
                        <StatusPill
                          tone="warning"
                          style={{ height: 17, fontSize: 10, padding: '0 6px' }}
                        >
                          ⚠ {item.summary.warningCount}
                        </StatusPill>
                      ) : null}
                    </div>
                  ) : null}
                  {item.error ? (
                    <Text size={100} style={{ color: '#f87171', paddingLeft: 28 }}>
                      {(item.summary?.errorSummary || item.error).slice(0, 120)}
                    </Text>
                  ) : null}
                </div>
              );
            })
          )}
        </div>

        {/* Left Footer: Install Dir + Batch Start */}
        <div
          className="queue-left-foot"
          style={{
            padding: '10px 12px',
            borderTop: '1px solid var(--studio-border)',
            display: 'flex',
            flexDirection: 'column',
            gap: 8,
            flexShrink: 0,
          }}
        >
          {activeTargetEco === 'eff' ? (
            <div style={{ display: 'flex', gap: 5 }}>
              <Input
                size="small"
                style={{ flex: 1 }}
                value={installDir}
                placeholder={t('workspace.installDirPlaceholder', '安装目标目录 (plugin/mod_library)')}
                onChange={(_e, d) => saveInstallDir(d.value)}
              />
              <Button size="small" icon={<FolderIcon size={13} />} onClick={() => void pickInstallDir()} />
            </div>
          ) : null}
          {running ? (
            <GoldButton danger onClick={() => void call('queue.cancel').catch(() => undefined)}>
              {t('queue.cancelBatch', '取消批量转换')}
            </GoldButton>
          ) : (
            <GoldButton
              disabled={enabledPendingCount === 0}
              icon={<PlayIcon size={13} />}
              onClick={() => void call('queue.start').catch(() => undefined)}
            >
              {t('queue.startBatch', '开始批量转换 ({{count}})', { count: enabledPendingCount })}
            </GoldButton>
          )}
        </div>
      </aside>

      {/* Right Frosted Per-Mod Configurator + Execution Timeline & Log Dock */}
      <section
        className="studio-queue-right"
        style={{
          background: 'var(--studio-card-bg)',
          display: 'flex',
          flexDirection: 'column',
          minHeight: 0,
          minWidth: 0,
        }}
      >
        <BatchExportSummaryBar
          batch={batchSummary}
          expanded={summaryViewOpen}
          running={running}
          onToggle={() => setSummaryViewOpen((v) => !v)}
          onRetryFailed={() => void call('queue.retryFailed').catch(() => undefined)}
        />
        {summaryViewOpen && batchSummary.finishedCount > 0 ? (
          <BatchExportSummaryView
            items={items}
            batch={batchSummary}
            charVisuals={charVisuals}
            running={running}
            onSelectItem={(qid) => {
              setSelectedId(qid);
              setSummaryViewOpen(false);
            }}
            onOpenViewer={(p, name) => {
              setViewerTarget({ path: p, name });
              void navigate({ to: '/viewer' });
            }}
            onOpenWorkshop={(p, name) => {
              setWorkshopTarget({ path: p, name });
              void navigate({ to: '/workshop' });
            }}
            onOpenPath={(p) => void openLocalPath(p)}
            onRetryFailed={() => void call('queue.retryFailed').catch(() => undefined)}
            onClose={() => setSummaryViewOpen(false)}
            onToast={(m) => toast(m, 'info')}
          />
        ) : selectedItem ? (
          <QueueItemConfigPane
            item={selectedItem}
            targetEco={effectiveTargetFor(selectedItem)}
            chars={chars}
            globalInstallDir={installDir}
            job={selectedJob}
            jobLogs={selectedLogs}
            busy={running || singleBusy}
            onPatch={(patch) => void patchItem(selectedItem.queueId, patch)}
            onResetDefaults={() => void resetItemDefaults(selectedItem)}
            onSyncAll={() => void syncSelectedToAll(selectedItem)}
            onRunSingle={() => void runSingleItem(selectedItem)}
            onForceRunSingle={() => void runSingleItem(selectedItem, { forceOut: true })}
            onCancel={() => void call('queue.cancel').catch(() => undefined)}
            onOpenDir={(p) => void openLocalPath(p)}
            onOpenViewer={(p, name) => {
              setViewerTarget({ path: p, name });
              void navigate({ to: '/viewer' });
            }}
            onOpenWorkshop={(p, name) => {
              setWorkshopTarget({ path: p, name });
              void navigate({ to: '/workshop' });
            }}
            onOpenFullLogs={() => void navigate({ to: '/logs' })}
            onToast={(m) => toast(m, 'info')}
          />
        ) : (
          <div
            style={{
              flex: 1,
              display: 'flex',
              flexDirection: 'column',
              alignItems: 'center',
              justifyContent: 'center',
              gap: 12,
              padding: 28,
              textAlign: 'center',
            }}
          >
            <Text size={400} weight="semibold">
              {t('queue.emptyTitle', '添加模组即可逐项配置转换参数')}
            </Text>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', justifyContent: 'center' }}>
              <Button appearance="primary" icon={<PlusIcon size={14} />} onClick={() => void addFolder()}>
                {t('queue.addFolder', '添加目录')}
              </Button>
              <Button icon={<PlusIcon size={14} />} onClick={() => void addArchives()}>
                {t('queue.addArchives', '添加压缩包')}
              </Button>
              <Button icon={<SearchIcon size={14} />} onClick={() => setScanOpen(true)}>
                {t('queue.scanSelect', '扫描目录勾选')}
              </Button>
            </div>
          </div>
        )}
      </section>

      <QueueScanDialog
        open={scanOpen}
        initialDir={lastScanDir}
        queuedPaths={queuedPathSet}
        targetEco={activeTargetEco}
        onClose={() => setScanOpen(false)}
        onConfirm={async (paths, dir) => {
          if (dir) {
            setLastScanDir(dir);
            updateSettings({ efmi_mods_dir: dir });
            void call('settings.set', { patch: { efmi_mods_dir: dir } }).catch(() => undefined);
          }
          await ingestPaths(paths);
        }}
      />
    </div>
  );
}
