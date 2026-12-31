/**
 * Unified Settings Hub (设置): 4 sub-tabs:
 * 1. 生态与依赖 (EFF Core + optional experimental EFMI/BEM toggles, game dir, toolchain deps, Wine)
 * 2. 外观 (Full Theme & Wallpaper Studio + Language + Interface preferences)
 * 3. 存储 (Cache buckets + User Data Root migration + App version & allow_download)
 * 4. 日志 (Full live job & diagnostic log viewer)
 */
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useSearch } from '@tanstack/react-router';
import { Button, makeStyles, ProgressBar, Spinner, Switch, Text } from '@fluentui/react-components';
import { DownloadIcon, ExternalLinkIcon, HistoryIcon, RefreshIcon } from '../../components/Icons';
import { MarkdownView } from '../../components/MarkdownView';
import { StatusPill, StudioCard } from '../../components/StudioPrimitives';
import { PluginCard } from '../textures/PluginCard';
import { ECOSYSTEM_SPECS } from '../../ecosystems/registry';
import type { EcosystemId } from '../../ecosystems/types';
import { call } from '../../rpc/client';
import {
  getEnabledEcosystems,
  isEcosystemEnabled,
  useAppStore,
} from '../../stores/appStore';
import { MigrationBanner } from '../home/MigrationBanner';
import { LogsPage } from '../logs/LogsPage';
import { AiAssistantSettingsCard } from './AiAssistantSettingsCard';
import { AiRiggingSettingsCard } from './AiRiggingSettingsCard';
import { AppearanceTab } from './AppearanceTab';
import { ChangelogModal } from './ChangelogModal';
import { buildSimulatedPostUpdatePrompt } from './postUpdateChangelog';
import { DepComponentCard, EcoRuntimePathsCard } from './DepComponentCard';
import {
  ECO_DEP_CARDS,
  GAME_DIR_CARD,
  IS_WINDOWS_HOST,
  type DepCardSpec,
} from './depsSpecs';
import {
  CacheStorageCard,
  StudioPreferencesCard,
  WineRuntimeCard,
} from './DepsStoragePrefsCards';
import { useDepsController } from './useDepsController';

type SettingsSubTab = 'eco' | 'models' | 'ai' | 'theme' | 'storage' | 'logs';

const useStyles = makeStyles({
  outer: {
    width: '100%',
    maxWidth: '1120px',
    margin: '0 auto',
    display: 'flex',
    flexDirection: 'column',
    gap: '12px',
    paddingBottom: '24px',
  },
  header: {
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: '12px',
    flexWrap: 'wrap',
  },
  stack: {
    display: 'flex',
    flexDirection: 'column',
    gap: '10px',
  },
  ecoCardsGrid: {
    display: 'grid',
    gridTemplateColumns: 'repeat(auto-fit, minmax(260px, 1fr))',
    gap: '10px',
  },
  tabBar: {
    display: 'flex',
    gap: '6px',
    padding: '4px',
    borderRadius: 'var(--studio-r-panel, 10px)',
    backgroundColor: 'var(--studio-card-subtle)',
    border: '1px solid var(--studio-border)',
  },
  tabBtn: {
    flex: 1,
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    gap: '8px',
    padding: '7px 12px',
    borderRadius: 'var(--studio-r-ctl, 8px)',
    border: '1px solid transparent',
    background: 'transparent',
    color: 'var(--studio-text-muted)',
    fontWeight: 600,
    fontSize: '12.5px',
    fontFamily: 'inherit',
    cursor: 'pointer',
    transition: 'background-color 0.14s ease, color 0.14s ease, border-color 0.14s ease',
  },
});

export function DepsPage() {
  const styles = useStyles();
  const { t } = useTranslation();
  const ctl = useDepsController();
  const appInfo = useAppStore((s) => s.info);
  const setPostUpdatePrompt = useAppStore((s) => s.setPostUpdatePrompt);
  const setDropToast = useAppStore((s) => s.setDropToast);
  const search = useSearch({ strict: false }) as { tab?: string };

  const initialTab: SettingsSubTab =
    search?.tab === 'models' ||
    search?.tab === 'ai' ||
    search?.tab === 'theme' ||
    search?.tab === 'storage' ||
    search?.tab === 'logs'
      ? search.tab
      : 'eco';
  const [subTab, setSubTab] = useState<SettingsSubTab>(initialTab);
  const [showNotes, setShowNotes] = useState(false);
  const [changelogOpen, setChangelogOpen] = useState(false);

  const openPostUpdatePreview = async () => {
    try {
      const res = await call('app.changelog');
      const prompt = buildSimulatedPostUpdatePrompt(
        res.sections ?? [],
        res.currentVersion || appInfo?.version || '',
      );
      if (prompt) {
        setPostUpdatePrompt(prompt);
      } else {
        setDropToast({
          tone: 'warning',
          message: t('deps.changelogEmpty', '未找到本地更新日志。'),
          ts: Date.now(),
        });
      }
    } catch (err) {
      setDropToast({ tone: 'error', message: String(err), ts: Date.now() });
    }
  };

  useEffect(() => {
    if (
      search?.tab === 'eco' ||
      search?.tab === 'models' ||
      search?.tab === 'ai' ||
      search?.tab === 'theme' ||
      search?.tab === 'storage' ||
      search?.tab === 'logs'
    ) {
      setSubTab(search.tab);
    }
  }, [search?.tab]);

  const efmiEnabled = isEcosystemEnabled(ctl.settings, 'efmi');
  const bemEnabled = isEcosystemEnabled(ctl.settings, 'bem');
  const visibleEcos: EcosystemId[] = [
    'eff',
    ...(efmiEnabled ? (['efmi'] as const) : []),
    ...(bemEnabled ? (['bem'] as const) : []),
  ];

  useEffect(() => {
    if (!visibleEcos.includes(ctl.tab)) {
      ctl.setTab('eff');
    }
  }, [efmiEnabled, bemEnabled, ctl]);

  const toggleExperimentalEco = (eco: 'efmi' | 'bem', enabled: boolean) => {
    const set = new Set<EcosystemId>(getEnabledEcosystems(ctl.settings));
    set.add('eff');
    if (enabled) {
      set.add(eco);
    } else {
      set.delete(eco);
    }
    void ctl.patchSetting({ enabled_ecosystems: Array.from(set) });
  };

  const renderCard = (card: DepCardSpec) => {
    const jobId = ctl.installJobs[card.key];
    return (
      <DepComponentCard
        key={card.key}
        card={card}
        depsLoaded={ctl.deps != null}
        entry={ctl.deps?.[card.key]}
        modUpdate={ctl.updatesByKey[card.key]}
        checkingUpdates={ctl.checkingUpdates}
        job={jobId ? ctl.jobs[jobId] : undefined}
        settings={ctl.settings}
        isEditing={ctl.editingKey === card.key}
        pathDraft={ctl.pathDraft}
        onChangePathDraft={ctl.setPathDraft}
        onStartEditing={(initial) => {
          ctl.setEditingKey(card.key);
          ctl.setPathDraft(initial);
        }}
        onCancelEditing={() => ctl.setEditingKey(null)}
        onSaveCustomPath={(settingKey) => void ctl.saveCustomPath(settingKey)}
        onBrowseForCard={(c, cur) => void ctl.browseForCard(c, cur)}
        onRunAction={(cardKey, action) => void ctl.runAction(cardKey, action)}
        onCancelJob={(cardKey) => void ctl.cancel(cardKey)}
      />
    );
  };

  return (
    <div className={styles.outer}>
      <div className={styles.header}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
          <Text as="h1" size={600} weight="semibold" style={{ margin: 0 }}>
            {t('nav.settings', '设置')}
          </Text>
          {subTab === 'eco' && ctl.totalUpdateCount > 0 ? (
            <StatusPill tone="info">
              {t('home.updatesAvailable', '{{count}} 个可用更新', {
                count: ctl.totalUpdateCount,
              })}
            </StatusPill>
          ) : null}
        </div>
        <div className="studio-seg-group">
          {(
            [
              ['eco', t('settings.tabEco', '生态与依赖')],
              ['models', t('settings.tabLocalModels', '本地模型')],
              ['ai', t('settings.tabAi', 'AI 助手')],
              ['theme', t('settings.tabAppearance', '外观')],
              ['storage', t('settings.tabStorage', '存储')],
              ['logs', t('settings.tabLogs', '日志')],
            ] as [SettingsSubTab, string][]
          ).map(([id, label]) => (
            <button
              key={id}
              type="button"
              className={subTab === id ? 'studio-seg-btn studio-seg-btn-active' : 'studio-seg-btn'}
              onClick={() => setSubTab(id)}
            >
              {label}
            </button>
          ))}
        </div>
      </div>

      {subTab === 'eco' ? (
        <div className={styles.stack}>
          <MigrationBanner />

          {ctl.studioUpdate?.has_update ? (
            <StudioCard tone="info" padding="12px 14px" style={{ display: 'flex', flexDirection: 'column', gap: 9 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                <Text size={300} weight="semibold">
                  {ctl.studioUpdate.name}: {ctl.studioUpdate.local_version} →{' '}
                  {ctl.studioUpdate.remote_version}
                </Text>
                <StatusPill tone="info">{ctl.studioUpdate.status_text}</StatusPill>
                {ctl.studioUpdate.simulated ? (
                  <span className="studio-exp-badge">{t('deps.simulatedBadge', '模拟演练')}</span>
                ) : null}
                {ctl.studioUpdate.installer_size ? (
                  <Text size={200} style={{ color: 'var(--studio-text-muted)' }}>
                    {(ctl.studioUpdate.installer_size / (1024 * 1024)).toFixed(1)} MB
                  </Text>
                ) : null}
                <div style={{ flex: 1 }} />
                {ctl.studioUpdate.notes ? (
                  <Button size="small" appearance="subtle" onClick={() => setShowNotes((v) => !v)}>
                    {showNotes
                      ? t('deps.hideNotes', '收起说明')
                      : t('deps.showNotes', '更新说明')}
                  </Button>
                ) : null}
                {ctl.selfUpdateJob?.status === 'running' ? (
                  <Button size="small" onClick={() => void ctl.cancelSelfUpdate()}>
                    {t('common.cancel', '取消')}
                  </Button>
                ) : ctl.studioUpdate.can_in_app_update ? (
                  <Button
                    size="small"
                    appearance="primary"
                    icon={<DownloadIcon size={13} />}
                    onClick={() => ctl.studioUpdate && void ctl.startSelfUpdate(ctl.studioUpdate)}
                  >
                    {ctl.studioUpdate.simulated
                      ? t('deps.dryRunSelfUpdate', '演练自更新')
                      : t('deps.oneClickSelfUpdate', '一键下载并更新')}
                  </Button>
                ) : null}
                {ctl.studioUpdate.url ? (
                  <Button
                    size="small"
                    appearance={ctl.studioUpdate.can_in_app_update ? 'secondary' : 'primary'}
                    icon={<ExternalLinkIcon size={13} />}
                    onClick={() => window.open(ctl.studioUpdate?.url, '_blank', 'noopener')}
                  >
                    {t('deps.openRelease', '前往下载')}
                  </Button>
                ) : null}
              </div>

              {ctl.selfUpdateJob ? (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', fontSize: 12 }}>
                    <span style={{ color: 'var(--studio-text-muted)' }}>
                      {ctl.selfUpdateJob.status === 'running'
                        ? ctl.selfUpdateJob.progress?.stage === 'verify'
                          ? t('deps.selfUpdateVerifying', '正在校验 SHA256…')
                          : t('deps.selfUpdateDownloading', '正在下载安装包… {{pct}}%', {
                              pct:
                                typeof ctl.selfUpdateJob.progress?.percent === 'number'
                                  ? ctl.selfUpdateJob.progress.percent
                                  : 0,
                            })
                        : ctl.selfUpdateJob.status === 'done'
                          ? ctl.selfUpdateJob.artifacts?.dryRun === '1'
                            ? t('deps.selfUpdateDryDoneShort', '演练完成 · SHA256 校验通过（未修改本地程序）')
                            : t('deps.selfUpdateReady', '安装包已就绪并已启动')
                          : ctl.selfUpdateJob.status === 'cancelled'
                            ? t('deps.selfUpdateCancelled', '已取消下载')
                            : ctl.selfUpdateJob.error || t('deps.selfUpdateFailed', '自更新失败')}
                    </span>
                    {typeof ctl.selfUpdateJob.progress?.speed_mbps === 'number' &&
                    ctl.selfUpdateJob.status === 'running' ? (
                      <span style={{ fontFamily: 'Consolas, monospace', color: 'var(--studio-text-muted)' }}>
                        {ctl.selfUpdateJob.progress.speed_mbps.toFixed(1)} MB/s
                      </span>
                    ) : null}
                  </div>
                  <ProgressBar
                    value={
                      ctl.selfUpdateJob.status === 'done'
                        ? 1
                        : typeof ctl.selfUpdateJob.progress?.percent === 'number'
                          ? ctl.selfUpdateJob.progress.percent / 100
                          : undefined
                    }
                  />
                </div>
              ) : null}

              {showNotes && ctl.studioUpdate.notes ? (
                <div className="studio-notes-box">
                  <MarkdownView markdown={ctl.studioUpdate.notes} compact />
                  <div style={{ display: 'flex', justifyContent: 'flex-end', marginTop: 8, paddingTop: 6, borderTop: '1px dashed var(--studio-border)' }}>
                    <Button
                      size="small"
                      appearance="subtle"
                      icon={<HistoryIcon size={12} />}
                      onClick={() => setChangelogOpen(true)}
                    >
                      {t('deps.viewFullChangelog', '查看全部历史版本日志')}
                    </Button>
                  </div>
                </div>
              ) : null}
            </StudioCard>
          ) : null}

          {/* Core + Optional Experimental Ecosystems */}
          <div className={styles.ecoCardsGrid}>
            <StudioCard
              padding="12px 14px"
              style={{
                borderColor: 'var(--studio-gold-border)',
                display: 'flex',
                flexDirection: 'column',
                gap: 6,
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 7 }}>
                  <strong style={{ fontSize: 13 }}>EFF</strong>
                  <StatusPill tone="accent">{t('eco.core', '核心')}</StatusPill>
                </div>
                <Switch checked disabled />
              </div>
              <Text size={200} style={{ color: 'var(--studio-text-muted)' }}>
                {t('eco.effShort', '默认模组格式，支持键位切换与 3D 预览。')}
              </Text>
            </StudioCard>

            <StudioCard
              padding="12px 14px"
              style={{
                borderStyle: efmiEnabled ? 'solid' : 'dashed',
                borderColor: efmiEnabled ? 'rgba(168,85,247,0.45)' : 'var(--studio-border-strong)',
                display: 'flex',
                flexDirection: 'column',
                gap: 6,
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 7 }}>
                  <strong style={{ fontSize: 13 }}>EFMI (XXMI)</strong>
                  <span className="studio-exp-badge">{t('eco.experimental', '实验中')}</span>
                </div>
                <Switch
                  checked={efmiEnabled}
                  onChange={(_ev, d) => toggleExperimentalEco('efmi', d.checked)}
                />
              </div>
              <Text size={200} style={{ color: 'var(--studio-text-muted)' }}>
                {t('eco.efmiShort', '开启后显示 XXMI 模组管理与注入启动入口。')}
              </Text>
            </StudioCard>

            <StudioCard
              padding="12px 14px"
              style={{
                borderStyle: bemEnabled ? 'solid' : 'dashed',
                borderColor: bemEnabled ? 'rgba(168,85,247,0.45)' : 'var(--studio-border-strong)',
                display: 'flex',
                flexDirection: 'column',
                gap: 6,
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 7 }}>
                  <strong style={{ fontSize: 13 }}>BEM (Better Endfield)</strong>
                  <span className="studio-exp-badge">{t('eco.experimental', '实验中')}</span>
                </div>
                <Switch
                  checked={bemEnabled}
                  onChange={(_ev, d) => toggleExperimentalEco('bem', d.checked)}
                />
              </div>
              <Text size={200} style={{ color: 'var(--studio-text-muted)' }}>
                {t('eco.bemShort', '开启后支持转换 .bem 与管理 Better Endfield 模组。')}
              </Text>
            </StudioCard>
          </div>

          {/* Toolchain actions bar */}
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', marginTop: 4 }}>
            <Text weight="semibold" size={400}>
              {t('deps.toolchainHeading', '游戏目录与依赖')}
            </Text>
            {ctl.updateReport?.checked_at && ctl.totalUpdateCount === 0 ? (
              <StatusPill tone="success">
                {t('deps.allUpToDate', '组件均为最新')} · {ctl.updateReport.checked_at}
              </StatusPill>
            ) : null}
            <div style={{ flex: 1 }} />
            <Button
              size="small"
              appearance="subtle"
              icon={<HistoryIcon size={13} />}
              title={t('deps.changelogBtnTip', '查看更新日志（按住 Shift 点击可测试更新后弹窗）')}
              onClick={(e) => {
                if (e.shiftKey) {
                  void openPostUpdatePreview();
                  return;
                }
                setChangelogOpen(true);
              }}
            >
              {t('deps.changelogBtn', '更新日志')}
            </Button>
            <Button
              size="small"
              icon={
                ctl.checkingUpdates ? <Spinner size="extra-small" /> : <RefreshIcon size={13} />
              }
              disabled={ctl.checkingUpdates}
              onClick={(e) => {
                if (e.shiftKey) {
                  if (ctl.updateReport?.simulated) {
                    ctl.checkUpdates(false);
                  } else {
                    void ctl.checkUpdates(false, true);
                  }
                  return;
                }
                ctl.checkUpdates(true);
              }}
            >
              {t('home.checkUpdates', '检查更新')}
            </Button>
            {ctl.updateReport?.simulated ? (
              <Button
                size="small"
                appearance="secondary"
                disabled={ctl.checkingUpdates}
                onClick={() => ctl.checkUpdates(false)}
              >
                {t('deps.exitSimUpdate', '退出模拟')}
              </Button>
            ) : null}
            <Button size="small" icon={<RefreshIcon size={13} />} onClick={() => void ctl.probe()}>
              {t('deps.probe')}
            </Button>
            {ctl.activeCards.some((c) => c.installAllAction) ? (
              <Button
                size="small"
                appearance="primary"
                icon={<DownloadIcon size={13} />}
                disabled={!ctl.anyMissingInTab}
                onClick={() => void ctl.installAll()}
              >
                {t('deps.installAll')}
              </Button>
            ) : null}
          </div>

          <div id="game-dir">{renderCard(GAME_DIR_CARD)}</div>

          {visibleEcos.length > 1 ? (
            <div
              className={styles.tabBar}
              role="tablist"
              aria-label={t('deps.ecoTabsLabel', '按生态查看依赖')}
            >
              {visibleEcos.map((eco) => {
                const spec = ECOSYSTEM_SPECS[eco];
                const active = ctl.tab === eco;
                const upd = ctl.ecoUpdateCount(eco);
                const rt = ctl.runtimes?.ecosystems?.[eco];
                return (
                  <button
                    key={eco}
                    type="button"
                    role="tab"
                    aria-selected={active}
                    className={styles.tabBtn}
                    onClick={() => ctl.setTab(eco)}
                    style={
                      active
                        ? {
                            backgroundColor: 'var(--studio-card-bg)',
                            color: 'var(--studio-text)',
                            borderColor: `${spec.accentColor}88`,
                            boxShadow: '0 1px 3px rgba(0,0,0,0.08)',
                          }
                        : undefined
                    }
                  >
                    <span
                      style={{
                        width: 7,
                        height: 7,
                        borderRadius: '50%',
                        background: rt?.installed ? spec.accentColor : 'var(--studio-text-muted)',
                        opacity: rt?.installed ? 1 : 0.45,
                      }}
                    />
                    <span>{spec.shortLabel}</span>
                    {eco !== 'eff' ? (
                      <span className="studio-exp-badge">{t('eco.experimental', '实验中')}</span>
                    ) : null}
                    {upd > 0 ? <StatusPill tone="info">{upd}</StatusPill> : null}
                  </button>
                );
              })}
            </div>
          ) : null}

          {ctl.tab === 'efmi' && efmiEnabled ? (
            <>
              {ECO_DEP_CARDS.efmi.map(renderCard)}
              <EcoRuntimePathsCard
                eco="efmi"
                runtimeStatus={ctl.runtimes?.ecosystems?.efmi}
                settings={ctl.settings}
                onPatchSetting={(patch) => void ctl.patchSetting(patch)}
              />
            </>
          ) : ctl.tab === 'bem' && bemEnabled ? (
            <>
              {ECO_DEP_CARDS.bem.map(renderCard)}
              <EcoRuntimePathsCard
                eco="bem"
                runtimeStatus={ctl.runtimes?.ecosystems?.bem}
                settings={ctl.settings}
                onPatchSetting={(patch) => void ctl.patchSetting(patch)}
              />
            </>
          ) : (
            <>{ECO_DEP_CARDS.eff.map(renderCard)}<PluginCard /></>
          )}

          {!IS_WINDOWS_HOST ? (
            <WineRuntimeCard
              wine={ctl.wine}
              settings={ctl.settings}
              wineDotnetJob={ctl.installJobs.wine_dotnet ? ctl.jobs[ctl.installJobs.wine_dotnet] : undefined}
              hostDotnetJob={ctl.installJobs.host_dotnet ? ctl.jobs[ctl.installJobs.host_dotnet] : undefined}
              isEditing={ctl.editingKey === 'wine_prefix'}
              pathDraft={ctl.pathDraft}
              onChangePathDraft={ctl.setPathDraft}
              onToggleEdit={(initial) => {
                ctl.setEditingKey(ctl.editingKey === 'wine_prefix' ? null : 'wine_prefix');
                ctl.setPathDraft(initial);
              }}
              onCancelEdit={() => ctl.setEditingKey(null)}
              onBrowsePrefix={() => void ctl.browseWinePrefix()}
              onSavePrefix={(val) => void ctl.saveWinePrefix(val)}
              onUseAuto={() => void ctl.patchSetting({ wine_prefix: null })}
              onRefresh={ctl.refreshWine}
              onInstallWineDotnet={() =>
                void ctl.runAction('wine_dotnet', 'install-wine-dotnet', {
                  winePrefix: ctl.wine?.prefix || undefined,
                })
              }
              onInstallHostDotnet={() => void ctl.runAction('host_dotnet', 'install-host-dotnet')}
              onCancelJob={(cardKey) => void ctl.cancel(cardKey)}
            />
          ) : null}
        </div>
      ) : null}

      {subTab === 'models' ? (
        <div className={styles.stack}>
          <AiRiggingSettingsCard />
        </div>
      ) : null}

      {subTab === 'ai' ? (
        <div className={styles.stack}>
          <AiAssistantSettingsCard />
        </div>
      ) : null}

      {subTab === 'theme' ? (
        <AppearanceTab onPatchSetting={(patch) => ctl.patchSetting(patch)} />
      ) : null}

      {subTab === 'storage' ? (
        <div className={styles.stack}>
          <CacheStorageCard
            cacheSummary={ctl.cacheSummary}
            cacheLoading={ctl.cacheLoading}
            clearingBucket={ctl.clearingBucket}
            onRefresh={ctl.refreshCache}
            onClearCache={(buckets, key) => void ctl.clearCache(buckets, key)}
          />
          <StudioPreferencesCard
            settings={ctl.settings}
            onPatchSetting={(patch) => void ctl.patchSetting(patch)}
          />
          {appInfo ? (
            <StudioCard padding="12px 16px">
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 8 }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                  <Text size={200} style={{ color: 'var(--studio-text-muted)' }}>
                    {appInfo.name} v{appInfo.version} · Python {appInfo.python}
                  </Text>
                  <Button
                    size="small"
                    appearance="subtle"
                    icon={<HistoryIcon size={12} />}
                    title={t('deps.changelogBtnTip', '查看更新日志（按住 Shift 点击可测试更新后弹窗）')}
                    onClick={(e) => {
                      if (e.shiftKey) {
                        void openPostUpdatePreview();
                        return;
                      }
                      setChangelogOpen(true);
                    }}
                  >
                    {t('deps.changelogBtn', '更新日志')}
                  </Button>
                </div>
                <Text size={200} style={{ color: 'var(--studio-text-muted)', fontFamily: 'Consolas, monospace' }}>
                  {appInfo.dataRoot}
                </Text>
              </div>
            </StudioCard>
          ) : null}
        </div>
      ) : null}

      {subTab === 'logs' ? <LogsPage /> : null}

      <ChangelogModal
        open={changelogOpen}
        onClose={() => setChangelogOpen(false)}
        incomingUpdate={ctl.studioUpdate}
      />
    </div>
  );
}
