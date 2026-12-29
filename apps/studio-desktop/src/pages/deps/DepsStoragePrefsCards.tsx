/** Wine runtime card (Linux/macOS), disk cache management card, and Studio preferences card. */
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import {
  Button,
  Input,
  makeStyles,
  ProgressBar,
  Spinner,
  Switch,
  Text,
} from '@fluentui/react-components';
import { DownloadIcon, FolderIcon, RefreshIcon, TrashIcon } from '../../components/Icons';
import {
  StatusPill,
  StudioCard,
  StudioSelect,
} from '../../components/StudioPrimitives';
import { pickDirectory } from '../../native/pickers';
import { call } from '../../rpc/client';
import type { CacheSummary, SourceArchiveSummary, WineStatusInfo } from '../../rpc/schema';
import type { JobEntry } from '../../stores/jobStore';
import { CACHE_BUCKET_LABELS, formatCacheSize } from './depsSpecs';

const useStyles = makeStyles({
  cardTop: {
    display: 'flex',
    alignItems: 'center',
    gap: '8px',
    flexWrap: 'wrap',
  },
  prefRow: {
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'space-between',
    padding: '8px 0',
    gap: '12px',
  },
});

export function WineRuntimeCard({
  wine,
  settings,
  wineDotnetJob,
  hostDotnetJob,
  isEditing,
  pathDraft,
  onChangePathDraft,
  onToggleEdit,
  onCancelEdit,
  onBrowsePrefix,
  onSavePrefix,
  onUseAuto,
  onRefresh,
  onInstallWineDotnet,
  onInstallHostDotnet,
  onCancelJob,
}: {
  wine: WineStatusInfo | null;
  settings: Record<string, unknown>;
  wineDotnetJob?: JobEntry;
  hostDotnetJob?: JobEntry;
  isEditing: boolean;
  pathDraft: string;
  onChangePathDraft: (next: string) => void;
  onToggleEdit: (initial: string) => void;
  onCancelEdit: () => void;
  onBrowsePrefix: () => void;
  onSavePrefix: (value: string) => void;
  onUseAuto: () => void;
  onRefresh: () => void;
  onInstallWineDotnet: () => void;
  onInstallHostDotnet: () => void;
  onCancelJob: (cardKey: string) => void;
}) {
  const styles = useStyles();
  const { t } = useTranslation();

  const wineDotnetRunning = wineDotnetJob?.status === 'running';
  const hostDotnetRunning = hostDotnetJob?.status === 'running';
  const renderJobBar = (job: JobEntry | undefined) => {
    if (!job || (job.status !== 'running' && job.status !== 'error')) {
      return null;
    }
    const pct =
      typeof job.progress?.percent === 'number' && job.progress.percent >= 0
        ? Math.min(1, Math.max(0, job.progress.percent / 100))
        : undefined;
    return (
      <div style={{ marginTop: 6, display: 'flex', flexDirection: 'column', gap: 4 }}>
        <Text
          size={200}
          style={{
            color: job.status === 'error' ? 'var(--studio-danger-text, #f87171)' : 'var(--studio-text-muted)',
          }}
        >
          {job.status === 'error'
            ? job.error || t('deps.wine.installFailed', '.NET 10 安装失败')
            : job.progress?.name || t('deps.wine.installingDotnet10', '正在下载并安装 .NET 10…')}
        </Text>
        {job.status === 'running' ? <ProgressBar value={pct} /> : null}
      </div>
    );
  };

  return (
    <StudioCard padding="14px 16px" style={{ marginTop: 4 }}>
      <div className={styles.cardTop}>
        <Text weight="semibold" size={400}>
          {t('deps.wine.title', 'Wine 运行环境')}
        </Text>
        {wine == null ? (
          <Spinner size="extra-small" />
        ) : !wine.valid ? (
          <StatusPill tone="warning">{t('deps.wine.badge.invalid', '前缀无效')}</StatusPill>
        ) : wine.dotnet10 ? (
          <StatusPill tone="success">{t('deps.wine.badge.ready', '前缀就绪')}</StatusPill>
        ) : (
          <StatusPill tone="warning">
            {t('deps.wine.badge.noDotnet10', '缺少 .NET 10')}
          </StatusPill>
        )}
        <div style={{ flex: 1 }} />
        {wine && wine.valid && !wine.dotnet10 ? (
          wineDotnetRunning ? (
            <Button size="small" onClick={() => onCancelJob('wine_dotnet')}>
              {t('common.cancel', '取消')}
            </Button>
          ) : (
            <Button
              size="small"
              appearance="primary"
              icon={<DownloadIcon size={13} />}
              onClick={onInstallWineDotnet}
            >
              {t('deps.wine.installDotnet10', '一键安装 .NET 10')}
            </Button>
          )
        ) : null}
        <Button
          size="small"
          appearance="subtle"
          icon={<FolderIcon size={13} />}
          onClick={onBrowsePrefix}
        >
          {t('deps.browse', '浏览…')}
        </Button>
        <Button
          size="small"
          appearance="subtle"
          onClick={() => onToggleEdit(String(settings.wine_prefix || wine?.prefix || ''))}
        >
          {t('deps.customPath', '自定义路径')}
        </Button>
        <Button size="small" appearance="subtle" onClick={onUseAuto}>
          {t('deps.wine.useAuto', '自动检测')}
        </Button>
        <Button
          size="small"
          appearance="subtle"
          icon={<RefreshIcon size={13} />}
          onClick={onRefresh}
        >
          {t('deps.wine.refresh', '重新检测')}
        </Button>
      </div>
      <Text
        size={200}
        style={{
          color: 'var(--studio-text-muted)',
          wordBreak: 'break-all',
          display: 'block',
          marginTop: 5,
        }}
      >
        {wine
          ? `${wine.prefix || '—'}${
              wine.configured
                ? '  (' + t('deps.wine.source.settings', '来自设置') + ')'
                : wine.source === 'auto'
                  ? '  (' + t('deps.wine.source.auto', '自动探测') + ')'
                  : '  (' +
                    t('deps.wine.source.env', '环境变量 {{key}}', { key: wine.source }) +
                    ')'
            }`
          : '—'}
      </Text>
      <Text
        size={200}
        style={{ color: 'var(--studio-text-muted)', display: 'block', marginTop: 3 }}
      >
        {wine?.dotnet10
          ? t('deps.wine.dotnet10Ready', '已检测到 .NET {{version}}（Windows Desktop 运行时）', {
              version: wine.dotnet10Version,
            })
          : wine?.dotnetVersions?.length
            ? t('deps.wine.dotnet10Other', '未检测到 .NET 10（当前运行时：{{versions}}）', {
                versions: wine.dotnetVersions.join(', '),
              })
            : wine?.dotnetFramework
              ? t(
                  'deps.wine.dotnetFrameworkOnly',
                  '未检测到 .NET 10（仅有 .NET Framework {{version}}）',
                  { version: wine.dotnetFramework },
                )
              : wine?.dotnetMono
                ? t('deps.wine.dotnetMono10', '仅检测到 Wine Mono，未检测到 .NET 10')
                : t(
                    'deps.wine.dotnet10Missing',
                    '未检测到 .NET 10 — AnimeStudio 需要 .NET 10 桌面运行时',
                  )}
      </Text>
      {wine && wine.valid && !wine.dotnet10 ? (
        <Text
          size={200}
          style={{ color: 'var(--studio-text-muted)', display: 'block', marginTop: 3 }}
        >
          {t(
            'deps.wine.hint10',
            'AnimeStudio 基于 net10.0-windows，需要 .NET 10 桌面运行时：可直接点击“一键安装 .NET 10”部署到当前前缀，或切换到已安装 .NET 10 的游戏前缀。',
          )}
        </Text>
      ) : null}
      {renderJobBar(wineDotnetJob)}
      {wine?.wine ? (
        <Text
          size={200}
          style={{
            color: 'var(--studio-text-muted)',
            wordBreak: 'break-all',
            display: 'block',
            marginTop: 3,
          }}
        >
          {t('deps.wine.binary', 'Wine 命令')}: {wine.wine}
        </Text>
      ) : null}

      {wine ? (
        <div
          style={{
            marginTop: 10,
            paddingTop: 10,
            borderTop: '1px solid var(--studio-border)',
            display: 'flex',
            flexDirection: 'column',
            gap: 4,
          }}
        >
          <div className={styles.cardTop}>
            <Text weight="semibold" size={300}>
              {t('deps.wine.hostDotnetTitle', '本机 .NET 10 运行时（3D 预览离线动画）')}
            </Text>
            {wine.localAnimReady ? (
              <StatusPill tone="success">
                {t('deps.wine.badge.localAnimReady', '本地动画就绪')}
              </StatusPill>
            ) : !wine.hostDotnet10 ? (
              <StatusPill tone="warning">
                {t('deps.wine.badge.noHostDotnet10', '缺少本机 .NET 10')}
              </StatusPill>
            ) : (
              <StatusPill tone="warning">
                {t('deps.wine.badge.noNativeAcl', '缺少本机 ACL 库')}
              </StatusPill>
            )}
            <div style={{ flex: 1 }} />
            {!wine.hostDotnet10 ? (
              hostDotnetRunning ? (
                <Button size="small" onClick={() => onCancelJob('host_dotnet')}>
                  {t('common.cancel', '取消')}
                </Button>
              ) : (
                <Button
                  size="small"
                  appearance="primary"
                  icon={<DownloadIcon size={13} />}
                  onClick={onInstallHostDotnet}
                >
                  {t('deps.wine.installHostDotnet10', '一键安装本机 .NET 10')}
                </Button>
              )
            ) : null}
          </div>
          <Text
            size={200}
            style={{ color: 'var(--studio-text-muted)', wordBreak: 'break-all' }}
          >
            {wine.localAnimReady
              ? t(
                  'deps.wine.hostDotnetReady',
                  '已检测到本机 .NET {{version}}（{{root}}）· 离线动画本地解码已就绪',
                  {
                    version: wine.hostDotnet10Version,
                    root: wine.hostDotnetRoot,
                  },
                )
              : !wine.hostDotnet10
                ? t(
                    'deps.wine.hostDotnetMissing',
                    '未检测到 Linux 本机 .NET 10 运行时 — 安装后 3D 预览可直接全本地解析角色动画与面部绑定，无需在线下载',
                  )
                : t(
                    'deps.wine.nativeAclMissing',
                    '已检测到本机 .NET {{version}}，但缺少 Linux 本机 ACL 解码库 (studio/native/libAnimeStudio.ACL.DB.so)',
                    { version: wine.hostDotnet10Version },
                  )}
          </Text>
          {renderJobBar(hostDotnetJob)}
        </div>
      ) : null}

      {isEditing ? (
        <div style={{ display: 'flex', gap: 8, marginTop: 10, alignItems: 'center' }}>
          <Input
            size="small"
            style={{ flex: 1 }}
            value={pathDraft}
            placeholder="/home/user/Games/endfield"
            onChange={(e) => onChangePathDraft(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') {
                onSavePrefix(pathDraft);
              }
            }}
          />
          <Button
            size="small"
            appearance="primary"
            onClick={() => onSavePrefix(pathDraft)}
          >
            {t('common.confirm')}
          </Button>
          <Button size="small" onClick={onCancelEdit}>
            {t('common.cancel')}
          </Button>
        </div>
      ) : null}
    </StudioCard>
  );
}

export function CacheStorageCard({
  cacheSummary,
  cacheLoading,
  clearingBucket,
  onRefresh,
  onClearCache,
}: {
  cacheSummary: CacheSummary | null;
  cacheLoading: boolean;
  clearingBucket: string | null;
  onRefresh: () => void;
  onClearCache: (buckets?: string[], key?: string) => void;
}) {
  const styles = useStyles();
  const { t } = useTranslation();

  return (
    <StudioCard padding="14px 16px" style={{ marginTop: 4 }}>
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 10,
          flexWrap: 'wrap',
          marginBottom: 8,
        }}
      >
        <div>
          <Text weight="semibold" size={400} style={{ display: 'block' }}>
            {t('deps.cacheTitle', '缓存与存储管理')}
          </Text>
          <Text size={200} style={{ color: 'var(--studio-text-muted)' }}>
            {cacheSummary
              ? t('deps.cacheSummaryLine', '总计 {{total}} · 可安全清理 {{reclaimable}}', {
                  total: formatCacheSize(cacheSummary.totalBytes),
                  reclaimable: formatCacheSize(cacheSummary.reclaimableBytes),
                })
              : t(
                  'deps.cacheHint',
                  '查看并清理临时解压、贴图缓存、AnimeStudio 包缓存等磁盘占用。',
                )}
          </Text>
        </div>
        <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
          <Button
            size="small"
            icon={cacheLoading ? <Spinner size="extra-small" /> : <RefreshIcon size={14} />}
            disabled={cacheLoading || clearingBucket !== null}
            onClick={onRefresh}
          >
            {t('common.refresh', '刷新')}
          </Button>
          <Button
            size="small"
            appearance="primary"
            icon={
              clearingBucket === 'safe' ? (
                <Spinner size="extra-small" />
              ) : (
                <TrashIcon size={14} />
              )
            }
            disabled={
              clearingBucket !== null ||
              !cacheSummary ||
              cacheSummary.reclaimableBytes <= 0
            }
            onClick={() => onClearCache(undefined, 'safe')}
          >
            {t('deps.cacheCleanSafe', '一键清理安全缓存')}
          </Button>
        </div>
      </div>

      {cacheSummary ? (
        <div style={{ display: 'flex', flexDirection: 'column' }}>
          {cacheSummary.buckets
            .filter((b) => b.bytes > 0 || b.safeDefault)
            .map((bucket, idx) => {
              const meta = CACHE_BUCKET_LABELS[bucket.id];
              const label = meta ? t(meta.key, meta.fallback) : bucket.id;
              return (
                <div key={bucket.id}>
                  {idx > 0 ? (
                    <div style={{ height: 1, backgroundColor: 'var(--studio-border)' }} />
                  ) : null}
                  <div className={styles.prefRow} style={{ padding: '7px 0', gap: 10 }}>
                    <div style={{ minWidth: 0, flex: 1 }}>
                      <Text size={300} style={{ display: 'block' }}>
                        {label}
                      </Text>
                      <Text size={200} style={{ color: 'var(--studio-text-muted)' }}>
                        {formatCacheSize(bucket.bytes)} · {bucket.files}{' '}
                        {t('deps.cacheFiles', '个文件')}
                      </Text>
                    </div>
                    <Button
                      size="small"
                      appearance="subtle"
                      icon={
                        clearingBucket === bucket.id ? (
                          <Spinner size="extra-small" />
                        ) : (
                          <TrashIcon size={13} />
                        )
                      }
                      disabled={bucket.bytes <= 0 || clearingBucket !== null}
                      onClick={() => onClearCache([bucket.id], bucket.id)}
                    >
                      {t('deps.cacheClearOne', '清理')}
                    </Button>
                  </div>
                </div>
              );
            })}
        </div>
      ) : null}
    </StudioCard>
  );
}

export function StudioPreferencesCard({
  settings,
  onPatchSetting,
}: {
  settings: Record<string, unknown>;
  onPatchSetting: (patch: Record<string, unknown>) => void;
}) {
  const styles = useStyles();
  const { t } = useTranslation();

  const [dataRootDraft, setDataRootDraft] = useState('');
  const [defaultDataRoot, setDefaultDataRoot] = useState('');
  const [legacyDataRoot, setLegacyDataRoot] = useState('');
  const [legacyDetected, setLegacyDetected] = useState(false);
  const [migrateOldData, setMigrateOldData] = useState(true);
  const [savingDataRoot, setSavingDataRoot] = useState(false);
  const [dataRootMsg, setDataRootMsg] = useState('');
  const [archiveInfo, setArchiveInfo] = useState<SourceArchiveSummary | null>(null);
  const [clearingArchive, setClearingArchive] = useState(false);

  const archiveMaxGbValue =
    typeof settings.efmi_source_archive_max_gb === 'number'
      ? String(settings.efmi_source_archive_max_gb)
      : '8';

  const loadArchiveSummary = () => {
    void call('library.sourceArchive.summary')
      .then((res) => setArchiveInfo(res))
      .catch(() => undefined);
  };

  useEffect(() => {
    loadArchiveSummary();
  }, [archiveMaxGbValue]);

  useEffect(() => {
    let active = true;
    void call('settings.getDataRoot')
      .then((res) => {
        if (!active) return;
        setDefaultDataRoot(res.default || '');
        setDataRootDraft(res.configured || res.current || res.default || '');
        setLegacyDataRoot(res.legacy || '');
        setLegacyDetected(Boolean(res.legacyDetected));
      })
      .catch(() => {
        // Ignore in offline/mock test renders.
      });
    return () => {
      active = false;
    };
  }, []);

  const handleBrowseDataRoot = async () => {
    const picked = await pickDirectory({
      title: t('deps.dataRootPickTitle', '选择默认数据目录'),
      initialDir: dataRootDraft || defaultDataRoot || undefined,
    });
    if (picked?.path) {
      setDataRootDraft(picked.path);
    }
  };

  const handleSaveDataRoot = async (overridePath?: string) => {
    setSavingDataRoot(true);
    setDataRootMsg('');
    try {
      const target = (overridePath !== undefined ? overridePath : dataRootDraft).trim();
      const res = await call('settings.setDataRoot', {
        path: target,
        migrate: migrateOldData,
        migrateLegacy: migrateOldData,
      });
      setDataRootDraft(res.configured || res.effective || res.default);
      const copied = (res.migrations || []).reduce((acc, m) => acc + (m.copiedFiles || 0), 0);
      if (res.restartRequired) {
        setDataRootMsg(
          copied > 0
            ? t(
                'deps.dataRootSavedMigratedRestart',
                '已保存数据目录并迁移 {{count}} 个文件，重启 Endfield Studio 后生效。',
                { count: copied },
              )
            : t('deps.dataRootSavedRestart', '已保存数据目录，重启 Endfield Studio 后生效。'),
        );
      } else {
        setDataRootMsg(
          copied > 0
            ? t('deps.dataRootMigrated', '已同步旧版数据（共复制 {{count}} 个文件）。', {
                count: copied,
              })
            : t('deps.dataRootSaved', '数据目录设置已保存。'),
        );
      }
    } catch (err) {
      setDataRootMsg(String(err));
    } finally {
      setSavingDataRoot(false);
    }
  };

  return (
    <StudioCard padding="14px 16px" style={{ marginTop: 4 }}>
      <Text weight="semibold" size={400} style={{ display: 'block', marginBottom: 6 }}>
        {t('deps.dataRootSection', '数据目录与下载')}
      </Text>
      <div className={styles.prefRow}>
        <Text size={300}>{t('deps.allowDownload', '缺少工具时自动下载')}</Text>
        <Switch
          checked={settings.allow_download !== false}
          onChange={(_ev, d) => onPatchSetting({ allow_download: d.checked })}
        />
      </div>
      <div style={{ height: 1, backgroundColor: 'var(--studio-border)' }} />
      <div className={styles.prefRow} style={{ alignItems: 'center', flexWrap: 'wrap' }}>
        <div style={{ minWidth: 0, flex: '1 1 240px' }}>
          <Text size={300} style={{ display: 'block' }}>
            {t('deps.efmiArchiveTitle', '原 EFMI 压缩包归档上限（用于后续一键重转）')}
          </Text>
          <Text size={200} style={{ color: 'var(--studio-text-muted)' }}>
            {archiveInfo
              ? t(
                  'deps.efmiArchiveUsage',
                  '当前已归档 {{count}} 个压缩包（{{used}}）；仅保存拖拽或下载的原始压缩包，本地目录不复制。',
                  {
                    count: archiveInfo.count,
                    used: formatCacheSize(archiveInfo.totalBytes),
                  },
                )
              : t(
                  'deps.efmiArchiveDesc',
                  '仅保留拖拽或 GameBanana 下载的原始压缩包，超上限自动淘汰最旧条目。',
                )}
          </Text>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexShrink: 0 }}>
          <StudioSelect
            size="small"
            value={archiveMaxGbValue}
            style={{ width: 132 }}
            onChange={(val) => {
              const num = Number(val);
              if (!Number.isNaN(num)) {
                onPatchSetting({ efmi_source_archive_max_gb: num });
              }
            }}
            options={[
              { value: '0', label: t('deps.efmiArchiveOff', '关闭（不保留）') },
              { value: '2', label: '2 GB' },
              { value: '5', label: '5 GB' },
              { value: '8', label: t('deps.efmiArchiveDefault', '8 GB（推荐）') },
              { value: '15', label: '15 GB' },
              { value: '30', label: '30 GB' },
              { value: '-1', label: t('deps.efmiArchiveUnlimited', '不限容量') },
            ]}
          />
          {archiveInfo && archiveInfo.totalBytes > 0 ? (
            <Button
              size="small"
              appearance="subtle"
              icon={clearingArchive ? <Spinner size="extra-small" /> : <TrashIcon size={13} />}
              disabled={clearingArchive}
              onClick={() => {
                setClearingArchive(true);
                void call('library.sourceArchive.clear')
                  .then((res) => setArchiveInfo(res.summary))
                  .finally(() => setClearingArchive(false));
              }}
            >
              {t('deps.cacheClearOne', '清理')}
            </Button>
          ) : null}
        </div>
      </div>
      <div style={{ height: 1, backgroundColor: 'var(--studio-border)' }} />
      <div style={{ paddingTop: 10, display: 'flex', flexDirection: 'column', gap: 8 }}>
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
          <div>
            <Text size={300} weight="semibold" style={{ display: 'block' }}>
              {t('deps.dataRootTitle', '默认数据目录')}
            </Text>
            <Text size={200} style={{ color: 'var(--studio-text-muted)' }}>
              {t(
                'deps.dataRootDesc',
                '存放下载的工具链、缓存、输入输出与设置；修改后可自动迁移旧数据。',
              )}
            </Text>
          </div>
          {defaultDataRoot && dataRootDraft && dataRootDraft !== defaultDataRoot ? (
            <Button
              size="small"
              appearance="subtle"
              disabled={savingDataRoot}
              onClick={() => void handleSaveDataRoot('')}
            >
              {t('deps.dataRootReset', '恢复默认')}
            </Button>
          ) : null}
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          <Input
            size="small"
            style={{ flex: 1 }}
            value={dataRootDraft}
            onChange={(_ev, d) => setDataRootDraft(d.value)}
            placeholder={defaultDataRoot || '%APPDATA%\\Endfield-Studio\\data'}
          />
          <Button
            size="small"
            appearance="outline"
            icon={<FolderIcon size={13} />}
            disabled={savingDataRoot}
            onClick={() => void handleBrowseDataRoot()}
          >
            {t('common.browse', '浏览')}
          </Button>
          <Button
            size="small"
            appearance="primary"
            disabled={savingDataRoot || !dataRootDraft.trim()}
            onClick={() => void handleSaveDataRoot()}
          >
            {savingDataRoot ? <Spinner size="extra-small" /> : t('common.save', '保存')}
          </Button>
        </div>
        <div className={styles.prefRow} style={{ padding: '2px 0 0' }}>
          <Text size={200} style={{ color: 'var(--studio-text-muted)' }}>
            {legacyDetected
              ? t(
                  'deps.dataRootMigrateWithLegacy',
                  '保存时自动迁移当前及旧版数据（检测到 {{path}}）',
                  { path: legacyDataRoot },
                )
              : t('deps.dataRootMigrate', '修改目录时自动合并迁移既有数据（不覆盖已有文件）')}
          </Text>
          <Switch
            checked={migrateOldData}
            onChange={(_ev, d) => setMigrateOldData(d.checked)}
          />
        </div>
        {dataRootMsg ? (
          <Text size={200} style={{ color: 'var(--studio-accent-text, var(--studio-text-muted))' }}>
            {dataRootMsg}
          </Text>
        ) : null}
      </div>
    </StudioCard>
  );
}
