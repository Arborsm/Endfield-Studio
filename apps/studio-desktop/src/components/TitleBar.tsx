/** Minimal frameless Windows/Linux title bar: brand, 5-tab capsule, split launch control + loader popover, and window caption controls. */
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate, useRouterState } from '@tanstack/react-router';
import { getCurrentWindow } from '@tauri-apps/api/window';
import { Switch } from '@fluentui/react-components';
import type { EcosystemId } from '../ecosystems/types';
import { call } from '../rpc/client';
import {
  getEnabledEcosystems,
  isEcosystemEnabled,
  isUpdateModuleRelevant,
  useAppStore,
} from '../stores/appStore';
import { useJobStore } from '../stores/jobStore';
import { BackgroundJobsButton } from './BackgroundJobsButton';
import {
  CloseIcon,
  DepsIcon,
  GlobeIcon,
  ImageIcon,
  LibraryIcon,
  MaximizeWinIcon,
  MinimizeWinIcon,
  PlayIcon,
  QueueIcon,
  RestoreWinIcon,
  ViewerIcon,
  WorkshopIcon,
} from './Icons';

const isTauri = () => typeof window !== 'undefined' && '__TAURI_INTERNALS__' in window;

type TopTabId = 'library' | 'queue' | 'viewer' | 'textures' | 'workshop' | 'gamebanana' | 'settings';

function activeTabFromPath(pathname: string): TopTabId {
  if (pathname === '/viewer') {
    return 'viewer';
  }
  if (pathname === '/textures') return 'textures';
  if (pathname === '/workshop') {
    return 'workshop';
  }
  if (pathname === '/gamebanana' || pathname.startsWith('/gamebanana/')) {
    return 'gamebanana';
  }
  if (
    pathname === '/queue' ||
    pathname === '/workspace' ||
    pathname === '/eco/bem/convert' ||
    pathname === '/eco/bem/queue'
  ) {
    return 'queue';
  }
  if (pathname === '/deps' || pathname === '/logs' || pathname.endsWith('/overview')) {
    return 'settings';
  }
  return 'library';
}

export function TitleBar() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const pathname = useRouterState({ select: (s) => s.location.pathname });
  const settings = useAppStore((s) => s.settings);
  const updateReport = useAppStore((s) => s.updateReport);
  const backendState = useAppStore((s) => s.backendState);
  const ecosystemStatus = useAppStore((s) => s.ecosystemStatus);
  const setEcosystemStatus = useAppStore((s) => s.setEcosystemStatus);
  const updateSettings = useAppStore((s) => s.updateSettings);
  const setDropToast = useAppStore((s) => s.setDropToast);
  const runningJobs = useJobStore((s) => {
    let count = 0;
    for (const j of Object.values(s.jobs)) {
      if (j.status === 'running' && (j.kind === 'convert' || j.kind === 'bem-convert')) {
        count += 1;
      }
    }
    return count;
  });

  const [maximized, setMaximized] = useState(false);
  const [popOpen, setPopOpen] = useState(false);
  const [jobsOpen, setJobsOpen] = useState(false);
  const [busyEco, setBusyEco] = useState<string | null>(null);
  const updateCount = (updateReport?.modules ?? []).filter(
    (m) => m.has_update && isUpdateModuleRelevant(m.key, settings),
  ).length;
  const activeTab = activeTabFromPath(pathname);

  const efmiEnabled = isEcosystemEnabled(settings, 'efmi');
  const bemEnabled = isEcosystemEnabled(settings, 'bem');
  const expCount = (efmiEnabled ? 1 : 0) + (bemEnabled ? 1 : 0);

  const effRt = ecosystemStatus?.ecosystems?.eff;
  const bemRt = ecosystemStatus?.ecosystems?.bem;
  const effOn = effRt ? Boolean(effRt.installed && effRt.enabled) : true;
  const bemOn = bemRt ? Boolean(bemRt.installed && bemRt.enabled) : false;

  useEffect(() => {
    if (!isTauri()) {
      return;
    }
    const win = getCurrentWindow();
    let disposed = false;
    let unlisten: (() => void) | undefined;
    win
      .isMaximized()
      .then(setMaximized)
      .catch(() => undefined);
    win
      .onResized(() => {
        if (disposed) return;
        win
          .isMaximized()
          .then(setMaximized)
          .catch(() => undefined);
      })
      .then((fn) => {
        if (disposed) fn();
        else unlisten = fn;
      })
      .catch(() => undefined);
    return () => {
      disposed = true;
      unlisten?.();
    };
  }, []);

  const onMinimize = () => {
    if (isTauri()) {
      void getCurrentWindow().minimize();
    }
  };

  const onToggleMaximize = () => {
    if (!isTauri()) {
      setMaximized((v) => !v);
      return;
    }
    const win = getCurrentWindow();
    win
      .toggleMaximize()
      .then(() => win.isMaximized().then(setMaximized))
      .catch(() => undefined);
  };

  const onClose = () => {
    if (isTauri()) {
      void getCurrentWindow().close();
    }
  };

  const launchGame = async (mode: 'vanilla' | 'efmi' | 'bem') => {
    setPopOpen(false);
    setJobsOpen(false);
    try {
      const res = await call('ecosystem.launchGame', { mode });
      setDropToast({
        tone: 'info',
        message:
          mode === 'efmi'
            ? t('launch.startingEfmi', '正在通过 XXMI 启动游戏…')
            : res?.via === 'official_launcher'
              ? t('launch.startingLauncher', '正在打开官方启动器…')
              : t('launch.starting', '正在启动《明日方舟：终末地》…'),
        ts: Date.now(),
      });
    } catch (err) {
      setDropToast({ tone: 'error', message: String(err), ts: Date.now() });
    }
  };

  const toggleRuntime = async (eco: EcosystemId, enabled: boolean) => {
    setBusyEco(eco);
    try {
      await call('ecosystem.toggleRuntime', { ecosystem: eco, enabled });
      const snap = await call('ecosystem.status');
      setEcosystemStatus(snap);
    } catch (err) {
      setDropToast({ tone: 'error', message: String(err), ts: Date.now() });
    } finally {
      setBusyEco(null);
    }
  };

  const toggleExperimentalEco = async (eco: 'efmi' | 'bem') => {
    const cur = new Set(getEnabledEcosystems(settings));
    if (cur.has(eco)) {
      cur.delete(eco);
    } else {
      cur.add(eco);
    }
    cur.add('eff');
    const next = Array.from(cur);
    updateSettings({ enabled_ecosystems: next });
    await call('settings.set', { patch: { enabled_ecosystems: next } }).catch(() => undefined);
  };

  const navItems: ReadonlyArray<{
    id: TopTabId;
    to: '/library' | '/queue' | '/viewer' | '/textures' | '/workshop' | '/gamebanana' | '/deps';
    label: string;
    Icon: typeof LibraryIcon;
    badge?: number;
    tag?: string;
    tooltip?: string;
  }> = [
    { id: 'library', to: '/library', label: t('nav.mods', '模组'), Icon: LibraryIcon },
    {
      id: 'queue',
      to: '/queue',
      label: t('nav.convert', '转换'),
      Icon: QueueIcon,
      badge: runningJobs || undefined,
    },
    { id: 'viewer', to: '/viewer', label: t('nav.viewer', '3D 预览'), Icon: ViewerIcon },
    {
      id: 'textures',
      to: '/textures',
      label: t('nav.textures', '贴图'),
      Icon: ImageIcon,
      tag: t('nav.betaBadge', '测试中'),
      tooltip: t(
        'nav.texturesBetaTip',
        '贴图工坊（测试中）：浏览与替换游戏 UI 贴图、配置同步轮播与 EFMI 转换，功能与游戏内实机适配仍在完善',
      ),
    },
    {
      id: 'workshop',
      to: '/workshop',
      label: t('nav.workshop', '工坊'),
      Icon: WorkshopIcon,
      tag: t('nav.betaBadge', '测试中'),
      tooltip: t(
        'nav.workshopBetaTip',
        '可视化效果工坊（测试中）：功能仍在持续完善，写回模组前会自动备份原 mod.ini',
      ),
    },
    {
      id: 'gamebanana',
      to: '/gamebanana',
      label: t('nav.gamebanana', 'GameBanana'),
      Icon: GlobeIcon,
    },
    {
      id: 'settings',
      to: '/deps',
      label: t('nav.settings', '设置'),
      Icon: DepsIcon,
      badge: updateCount || undefined,
    },
  ];

  const backendDotColor =
    backendState === 'ready' ? '#22c55e' : backendState === 'degraded' ? '#ef4444' : '#f59e0b';

  return (
    <>
      <header className="studio-titlebar" data-testid="studio-titlebar">
        <div
          className="studio-tb-left"
          data-tauri-drag-region
          onDoubleClick={onToggleMaximize}
        >
          <div className="studio-tb-brand" data-tauri-drag-region title="Endfield Studio">
            <span className="studio-brand-mark">E</span>
            <strong className="studio-tb-brand-name">Endfield Studio</strong>
          </div>
          <div className="studio-tb-drag" data-tauri-drag-region />
        </div>

        <nav className="studio-nav-capsule" aria-label={t('shell.primaryNav', '主导航')}>
          {navItems.map(({ id, to, label, Icon, badge, tag, tooltip }) => {
            const active = activeTab === id;
            return (
              <button
                key={id}
                type="button"
                aria-current={active ? 'page' : undefined}
                className={active ? 'studio-nav-btn studio-nav-btn-active' : 'studio-nav-btn'}
                title={tooltip}
                onClick={() => {
                  setPopOpen(false);
                  setJobsOpen(false);
                  void navigate({ to });
                }}
              >
                <Icon size={14} />
                <span>{label}</span>
                {tag ? <span className="studio-nav-beta">{tag}</span> : null}
                {badge ? <span className="studio-nav-count">{badge}</span> : null}
              </button>
            );
          })}
        </nav>

        <div className="studio-tb-right-wrap">
          <div
            className="studio-tb-drag"
            data-tauri-drag-region
            onDoubleClick={onToggleMaximize}
          />
          <div className="studio-tb-right">
          <BackgroundJobsButton
            open={jobsOpen}
            onOpenChange={(next) => {
              setJobsOpen(next);
              if (next) setPopOpen(false);
            }}
          />
          <div
            className={
              effOn ? 'studio-split-launch' : 'studio-split-launch studio-split-launch-muted'
            }
          >
            <button
              type="button"
              className="studio-split-launch-main"
              onClick={() => void launchGame('vanilla')}
            >
              <PlayIcon size={12} />
              <span>{effOn ? t('launch.play', '启动游戏') : t('launch.vanilla', '原版启动')}</span>
            </button>
            <span className="studio-split-launch-sep" />
            <button
              type="button"
              className="studio-split-launch-menu"
              aria-label={t('launch.loadersMenu', '加载器与实验生态')}
              title={t('launch.loadersMenu', '加载器与实验生态')}
              onClick={() => {
                setJobsOpen(false);
                setPopOpen((v) => !v);
              }}
            >
              {expCount > 0 ? <span style={{ opacity: 0.9 }}>+{expCount}</span> : null}
              <svg
                width="11"
                height="11"
                viewBox="0 0 12 12"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.7"
                strokeLinecap="round"
              >
                <path d="M3 4.5l3 3 3-3" />
              </svg>
            </button>
          </div>

          <span className="studio-win-sep" aria-hidden="true" />

          <button
            type="button"
            className="studio-win-btn"
            onClick={onMinimize}
            title={t('shell.minimize', '最小化')}
            aria-label={t('shell.minimize', '最小化')}
          >
            <MinimizeWinIcon size={13} />
          </button>
          <button
            type="button"
            className="studio-win-btn"
            onClick={onToggleMaximize}
            title={maximized ? t('shell.restore', '向下还原') : t('shell.maximize', '最大化')}
            aria-label={maximized ? t('shell.restore', '向下还原') : t('shell.maximize', '最大化')}
          >
            {maximized ? <RestoreWinIcon size={12} /> : <MaximizeWinIcon size={12} />}
          </button>
          <button
            type="button"
            className="studio-win-btn studio-win-btn-close"
            onClick={onClose}
            title={t('common.close', '关闭')}
            aria-label={t('common.close', '关闭')}
          >
            <CloseIcon size={13} />
          </button>
          </div>
        </div>
      </header>

      {popOpen ? (
        <>
          <div className="studio-popover-backdrop" onClick={() => setPopOpen(false)} />
          <div className="studio-popover">
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 7 }}>
                <strong style={{ fontSize: 13.5 }}>{t('launch.loadersTitle', '加载器')}</strong>
                <span
                  title={t(`backend.${backendState}`)}
                  style={{
                    width: 7,
                    height: 7,
                    borderRadius: '50%',
                    background: backendDotColor,
                    display: 'inline-block',
                  }}
                />
              </div>
              <button
                type="button"
                className="studio-seg-btn"
                onClick={() => {
                  setPopOpen(false);
                  void navigate({ to: '/deps' });
                }}
              >
                {t('launch.manageDeps', '生态与依赖 →')}
              </button>
            </div>

            <div
              className="studio-sub-box"
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                gap: 10,
                padding: '9px 11px',
                borderRadius: 'var(--studio-r-ctl)',
                border: '1px solid var(--studio-border)',
                background: 'var(--studio-card-subtle)',
              }}
            >
              <div style={{ minWidth: 0 }}>
                <div style={{ fontWeight: 600, fontSize: 12.5 }}>EFF</div>
                <div style={{ fontSize: 11.5, color: 'var(--studio-text-muted)' }}>
                  {!effRt?.installed
                    ? t('loader.notInstalled', '未安装')
                    : effOn
                      ? 'plugin/eff.dll'
                      : t('loader.disabled', '已停用')}
                </div>
              </div>
              <Switch
                checked={effOn}
                disabled={!effRt?.installed || busyEco === 'eff'}
                onChange={(_ev, data) => void toggleRuntime('eff', data.checked)}
              />
            </div>

            {efmiEnabled ? (
              <div
                className="studio-sub-box"
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  gap: 10,
                  padding: '9px 11px',
                  borderRadius: 'var(--studio-r-ctl)',
                  border: '1px dashed rgba(168,85,247,0.4)',
                  background: 'var(--studio-card-subtle)',
                }}
              >
                <div>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontWeight: 600, fontSize: 12.5 }}>
                    <span>EFMI (XXMI)</span>
                    <span className="studio-exp-badge">{t('eco.experimental', '实验中')}</span>
                  </div>
                </div>
                <button
                  type="button"
                  className="studio-seg-btn studio-seg-btn-active"
                  style={{ height: 28, padding: '0 10px' }}
                  onClick={() => void launchGame('efmi')}
                >
                  <PlayIcon size={11} />
                  <span>{t('launch.xxmi', 'XXMI 启动')}</span>
                </button>
              </div>
            ) : null}

            {bemEnabled ? (
              <div
                className="studio-sub-box"
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  gap: 10,
                  padding: '9px 11px',
                  borderRadius: 'var(--studio-r-ctl)',
                  border: '1px dashed rgba(168,85,247,0.4)',
                  background: 'var(--studio-card-subtle)',
                }}
              >
                <div>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontWeight: 600, fontSize: 12.5 }}>
                    <span>BEM</span>
                    <span className="studio-exp-badge">{t('eco.experimental', '实验中')}</span>
                  </div>
                  <div style={{ fontSize: 11.5, color: 'var(--studio-text-muted)' }}>
                    {!bemRt?.installed
                      ? t('loader.notInstalled', '未安装')
                      : bemOn
                        ? t('loader.enabled', '已启用')
                        : t('loader.disabled', '已停用')}
                  </div>
                </div>
                <Switch
                  checked={bemOn}
                  disabled={!bemRt?.installed || busyEco === 'bem'}
                  onChange={(_ev, data) => void toggleRuntime('bem', data.checked)}
                />
              </div>
            ) : null}

            <div
              style={{
                borderTop: '1px solid var(--studio-border)',
                paddingTop: 10,
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                gap: 8,
              }}
            >
              <span style={{ fontSize: 12, color: 'var(--studio-text-muted)' }}>
                {t('eco.experimentalSwitch', '实验生态')}
              </span>
              <div style={{ display: 'flex', gap: 6 }}>
                <button
                  type="button"
                  className={efmiEnabled ? 'studio-seg-btn studio-seg-btn-active' : 'studio-seg-btn'}
                  style={{ border: '1px solid var(--studio-border)', height: 26 }}
                  onClick={() => void toggleExperimentalEco('efmi')}
                >
                  EFMI {efmiEnabled ? t('common.on', '开') : t('common.off', '关')}
                </button>
                <button
                  type="button"
                  className={bemEnabled ? 'studio-seg-btn studio-seg-btn-active' : 'studio-seg-btn'}
                  style={{ border: '1px solid var(--studio-border)', height: 26 }}
                  onClick={() => void toggleExperimentalEco('bem')}
                >
                  BEM {bemEnabled ? t('common.on', '开') : t('common.off', '关')}
                </button>
              </div>
            </div>
          </div>
        </>
      ) : null}
    </>
  );
}
