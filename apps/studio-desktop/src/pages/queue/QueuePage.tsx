/**
 * Unified Convert & Batch Queue page (2-pane frosted layout):
 * - Left frosted column: queue list, Add Folder/Archives/Scan EFMI, Retry/Clear, installDir, Start/Cancel batch.
 * - Right frosted pane: Per-mod detailed CLI configuration (EFF 4-tab + BEM options + ProfileEditor + live CLI preview).
 */
import { useCallback, useEffect, useState } from 'react';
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
  ExternalLinkIcon,
  FolderIcon,
  PlayIcon,
  PlusIcon,
  RefreshIcon,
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
import { call, onNotification } from '../../rpc/client';
import type { CharacterEntry, QueueItemRecord } from '../../rpc/schema';
import { isEcosystemEnabled, useAppStore } from '../../stores/appStore';
import { useJobStore } from '../../stores/jobStore';
import { countItemOverrides, QueueItemConfigPane } from './QueueItemConfigPane';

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
  const { t } = useTranslation();
  const navigate = useNavigate();
  const settings = useAppStore((s) => s.settings);
  const updateSettings = useAppStore((s) => s.updateSettings);
  const setViewerTarget = useAppStore((s) => s.setViewerTarget);
  const setDropToast = useAppStore((s) => s.setDropToast);
  const jobs = useJobStore((s) => s.jobs);

  const bemEnabled = isEcosystemEnabled(settings, 'bem');
  const efmiEnabled = isEcosystemEnabled(settings, 'efmi');
  const activeTargetEco: 'eff' | 'bem' = targetEcosystem === 'bem' && bemEnabled ? 'bem' : 'eff';

  const [items, setItems] = useState<QueueItemRecord[]>([]);
  const [selectedId, setSelectedId] = useState<string>('');
  const [running, setRunning] = useState(false);
  const [singleBusy, setSingleBusy] = useState(false);
  const [chars, setChars] = useState<CharacterEntry[]>([]);
  const [installDir, setInstallDir] = useState<string>(
    (settings.install_dir as string) || '',
  );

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
      setSelectedId((prev) =>
        prev && list.some((i) => i.queueId === prev) ? prev : list[0]?.queueId || '',
      );
    });
  }, [refresh]);

  useEffect(() => {
    call('chars.list', {})
      .then((r) => setChars(r.characters ?? []))
      .catch(() => undefined);
  }, []);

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

  const ingestPaths = async (paths: string[]) => {
    if (!paths.length) return;
    const res = await call('queue.ingest', {
      paths,
      targetEcosystem: activeTargetEco,
      deploy: activeTargetEco === 'bem' ? true : undefined,
      installDir: activeTargetEco === 'eff' ? installDir || undefined : undefined,
      lods: (settings.lods as string) || '0,1,2,3',
      switches: settings.switches !== false,
      colors: settings.colors !== false,
      ttl: settings.ttl !== false,
      physics:
        (settings.physics as string) === 'inherit' || settings.physics === true ? 'inherit' : 'off',
      audit: Boolean(settings.audit),
      maxTextureSize: Number(settings.max_texture_size ?? 0),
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
    const res = await call('app.pickDirectory', {
      title: t('queue.pickFolder', '选择 EFMI 模组目录'),
    }).catch(() => ({ path: '' }));
    if (res.path) await ingestPaths([res.path]);
  };

  const addArchives = async () => {
    const res = await call('app.pickFile', {
      title: t('queue.pickArchives', '选择模组压缩包'),
      multiple: true,
      filter: 'Archives (*.zip;*.7z;*.rar)|*.zip;*.7z;*.rar|All files (*.*)|*.*',
    }).catch(() => ({ path: '', paths: [] as string[] }));
    const list = res.paths?.length ? res.paths : res.path ? [res.path] : [];
    if (list.length) await ingestPaths(list);
  };

  const scanEfmiAll = async () => {
    try {
      const res = await call('library.efmiBatch', { installDir: installDir || undefined });
      toast(
        t('library.batchAdded', '已入队 {{count}} 个模组', { count: res.added?.length ?? 0 }),
        res.added?.length ? 'success' : 'info',
      );
    } catch (err) {
      toast(String(err), 'error');
    }
  };

  const patchItem = async (queueId: string, patch: Record<string, unknown>) => {
    setItems((prev) =>
      prev.map((it) => (it.queueId === queueId ? { ...it, ...patch } : it)),
    );
    await call('queue.update', { queueId, patch }).catch(() => undefined);
  };

  const selectedItem = items.find((i) => i.queueId === selectedId) ?? items[0] ?? null;

  const resetItemDefaults = async (item: QueueItemRecord) => {
    await patchItem(item.queueId, {
      lods: '0,1,2,3',
      maxTextureSize: 0,
      bodyBase: true,
      bakeShapes: false,
      shapeProbe: false,
      physics: 'off',
      switches: true,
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
      allowDownload: true,
      staticOnly: false,
      bemName: '',
      bemAuthor: '',
    });
    toast(t('deps.dataRootReset', '已恢复默认'), 'info');
  };

  const syncSelectedToAll = async (source: QueueItemRecord) => {
    const sharedPatch: Record<string, unknown> = {
      lods: source.lods || '0,1,2,3',
      maxTextureSize: Number(source.maxTextureSize ?? 0),
      bodyBase: source.bodyBase !== false,
      bakeShapes: Boolean(source.bakeShapes),
      shapeProbe: Boolean(source.shapeProbe),
      physics: source.physics || 'off',
      switches: source.switches !== false,
      colors: source.colors !== false,
      ttl: source.ttl !== false,
      regenerateSource: Boolean(source.regenerateSource),
      backend: source.backend || 'blender-exe',
      legacyMultiprocess: Boolean(source.legacyMultiprocess),
      audit: Boolean(source.audit),
      keepBlends: Boolean(source.keepBlends),
      allowDownload: source.allowDownload !== false,
      deploy: source.deploy !== false,
      autoEnable: Boolean(source.autoEnable),
      staticOnly: Boolean(source.staticOnly),
    };
    const targets = items.filter((i) => i.queueId !== source.queueId && i.status !== 'running');
    await Promise.all(targets.map((it) => patchItem(it.queueId, sharedPatch)));
    toast(t('queue.syncedAll', '已同步参数到其余 {{count}} 项', { count: targets.length }), 'success');
  };

  const runSingleItem = async (item: QueueItemRecord) => {
    setSingleBusy(true);
    try {
      const target = item.targetEcosystem === 'bem' || activeTargetEco === 'bem' ? 'bem' : 'eff';
      if (target === 'bem') {
        await call('ecosystem.convert', {
          ecosystem: 'bem',
          modDir: item.modDir,
          character: item.character || undefined,
          deploy: item.deploy !== false,
          autoEnable: Boolean(item.autoEnable),
          out: item.out || undefined,
        });
      } else {
        await call('efmi.convert', {
          modDir: item.modDir,
          character: item.character || undefined,
          eff: item.eff || undefined,
          out: item.out || undefined,
          installDir: item.installDir || installDir || undefined,
          lods: item.lods || '0,1,2,3',
          switches: item.switches !== false,
          colors: item.colors !== false,
          ttl: item.ttl !== false,
          physics: item.physics || 'off',
          audit: Boolean(item.audit),
          maxTextureSize: Number(item.maxTextureSize ?? 0),
          allowDownload: item.allowDownload !== false,
        });
      }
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
    <div
      style={{
        display: 'grid',
        gridTemplateColumns: '332px minmax(0, 1fr)',
        height: '100%',
        minHeight: 0,
        overflow: 'hidden',
      }}
    >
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
            {bemEnabled ? (
              <div className="studio-seg-group">
                <button
                  type="button"
                  className={`studio-seg-btn ${activeTargetEco === 'eff' ? 'studio-seg-btn-active' : ''}`}
                  onClick={() => void navigate({ to: '/queue' })}
                >
                  EFF
                </button>
                <button
                  type="button"
                  className={`studio-seg-btn ${activeTargetEco === 'bem' ? 'studio-seg-btn-active' : ''}`}
                  onClick={() => void navigate({ to: '/eco/bem/queue' })}
                >
                  BEM
                </button>
              </div>
            ) : (
              <StatusPill tone="accent">EFF</StatusPill>
            )}
          </div>

          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
            <Button size="small" icon={<PlusIcon size={13} />} onClick={() => void addFolder()}>
              {t('queue.addFolder', '目录')}
            </Button>
            <Button size="small" onClick={() => void addArchives()}>
              {t('queue.addArchives', '压缩包')}
            </Button>
            {efmiEnabled ? (
              <Button size="small" onClick={() => void scanEfmiAll()}>
                {t('queue.scanEfmi', '扫描 EFMI')}
              </Button>
            ) : null}
            <Button
              size="small"
              appearance="subtle"
              onClick={() => void navigate({ to: activeTargetEco === 'bem' ? '/eco/bem/convert' : '/workspace' })}
            >
              {t('queue.singleWorkspace', '单模组')}
            </Button>
          </div>

          {hasFailed || hasFinished ? (
            <div style={{ display: 'flex', gap: 6 }}>
              {hasFailed ? (
                <Button
                  size="small"
                  appearance="subtle"
                  icon={<RefreshIcon size={12} />}
                  onClick={() => void call('queue.retryFailed').catch(() => undefined)}
                >
                  {t('queue.retryFailed', '重试失败')}
                </Button>
              ) : null}
              {hasFinished ? (
                <Button
                  size="small"
                  appearance="subtle"
                  onClick={() => void call('queue.clear', { onlyFinished: true }).catch(() => undefined)}
                >
                  {t('queue.clearFinished', '清已完成')}
                </Button>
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
              const ov = countItemOverrides(item);
              const outDir = item.artifacts?.installed || item.artifacts?.out;

              return (
                <div
                  key={item.queueId}
                  className={`studio-sub-box ${selected ? 'studio-preset-card-active' : ''}`}
                  onClick={() => setSelectedId(item.queueId)}
                  style={{
                    padding: '9px 10px',
                    borderRadius: 'var(--studio-r-panel)',
                    border: selected
                      ? '1px solid var(--studio-accent)'
                      : '1px solid var(--studio-border)',
                    background: selected ? 'var(--studio-card-bg)' : 'var(--studio-card-subtle)',
                    display: 'flex',
                    flexDirection: 'column',
                    gap: 6,
                    cursor: 'pointer',
                  }}
                >
                  <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                    <div onClick={(e) => e.stopPropagation()}>
                      <Checkbox
                        checked={item.enabled !== false}
                        disabled={item.status === 'running'}
                        onChange={(_e, d) =>
                          void patchItem(item.queueId, { enabled: Boolean(d.checked) })
                        }
                      />
                    </div>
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
                      {t(`queue.status.${item.status}`, item.status)}
                    </StatusPill>
                  </div>

                  <div style={{ display: 'flex', alignItems: 'center', gap: 5, flexWrap: 'wrap', paddingLeft: 28 }}>
                    {item.character || item.detectedCharacter ? (
                      <StatusPill tone="neutral">{item.character || item.detectedCharacter}</StatusPill>
                    ) : null}
                    {ov > 0 ? (
                      <StatusPill tone="accent">
                        {t('queue.customShort', '自定义 {{count}}', { count: ov })}
                      </StatusPill>
                    ) : null}
                    <div style={{ flex: 1 }} />
                    {item.status === 'done' && outDir ? (
                      <>
                        <Button
                          size="small"
                          appearance="subtle"
                          icon={<ViewerIcon size={12} />}
                          onClick={(e) => {
                            e.stopPropagation();
                            setViewerTarget({ path: outDir, name: item.name });
                            void navigate({ to: '/viewer' });
                          }}
                        />
                        <Button
                          size="small"
                          appearance="subtle"
                          icon={<ExternalLinkIcon size={12} />}
                          onClick={(e) => {
                            e.stopPropagation();
                            void openLocalPath(outDir);
                          }}
                        />
                      </>
                    ) : null}
                    {item.status !== 'running' ? (
                      <Button
                        size="small"
                        appearance="subtle"
                        icon={<TrashIcon size={12} />}
                        onClick={(e) => {
                          e.stopPropagation();
                          void call('queue.remove', { queueId: item.queueId }).catch(() => undefined);
                        }}
                      />
                    ) : null}
                  </div>

                  {item.status === 'running' ? (
                    <ProgressBar value={pct != null ? pct / 100 : undefined} />
                  ) : null}
                  {item.error ? (
                    <Text size={100} style={{ color: '#f87171', paddingLeft: 28 }}>
                      {item.error.slice(0, 120)}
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

      {/* Right Frosted Per-Mod Configurator */}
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
        {selectedItem ? (
          <QueueItemConfigPane
            item={selectedItem}
            targetEco={selectedItem.targetEcosystem === 'bem' ? 'bem' : activeTargetEco}
            chars={chars}
            globalInstallDir={installDir}
            busy={running || singleBusy}
            onPatch={(patch) => void patchItem(selectedItem.queueId, patch)}
            onResetDefaults={() => void resetItemDefaults(selectedItem)}
            onSyncAll={() => void syncSelectedToAll(selectedItem)}
            onRunSingle={() => void runSingleItem(selectedItem)}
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
            <div style={{ display: 'flex', gap: 8 }}>
              <Button appearance="primary" icon={<PlusIcon size={14} />} onClick={() => void addFolder()}>
                {t('queue.addFolder', '添加目录')}
              </Button>
              <Button onClick={() => void addArchives()}>
                {t('queue.addArchives', '添加压缩包')}
              </Button>
            </div>
          </div>
        )}
      </section>
    </div>
  );
}
