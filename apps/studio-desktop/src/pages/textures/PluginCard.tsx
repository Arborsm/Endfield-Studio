/** Texture plugin status notice bar (for TexturesPage) and Settings card (for DepsPage). */
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from '@tanstack/react-router';
import { Button, Spinner, Text } from '@fluentui/react-components';
import {
  ChevronDownIcon,
  ExternalLinkIcon,
  ImageIcon,
  RefreshIcon,
  TrashIcon,
} from '../../components/Icons';
import {
  StatusPill,
  StudioCard,
  type CardTone,
  type PillTone,
} from '../../components/StudioPrimitives';
import { call } from '../../rpc/client';
import type { TextureStatus } from '../../rpc/schema';
import { ConfirmDialog, type ConfirmDialogState } from './TextureDialogs';
import './textures.css';

function usePluginStrings() {
  const { t } = useTranslation();
  const labels: Record<string, string> = {
    checking: t('textures.plugin.checking', '正在检测贴图插件…'),
    error: t('textures.plugin.error', '插件状态检测失败'),
    unconfigured: t(
      'textures.plugin.unconfigured',
      '选择游戏目录后，才能检测贴图插件和读取本地游戏资源。',
    ),
    missing: t(
      'textures.plugin.missing',
      '未安装贴图插件。仍可编辑和导出贴图包；游戏内拾取、替换和轮播需要安装插件。',
    ),
    interrupted: t(
      'textures.plugin.interrupted',
      '上次安装或卸载中断，请先恢复到操作前的状态。',
    ),
    broken: t('textures.plugin.broken', '贴图插件不完整，修复后才能在游戏内使用。'),
    incompatible: t('textures.plugin.incompatible', '请先安装 EFF 运行时框架后再安装贴图插件。'),
    update: t('textures.plugin.update', '贴图插件有新版本，当前版本仍可使用。'),
    offline: t(
      'textures.plugin.offline',
      '贴图插件已安装。已启用的贴图包将在下次启动游戏时加载。',
    ),
    disconnected: t(
      'textures.plugin.disconnected',
      '暂未收到插件响应，无法确认游戏内效果。',
    ),
    connected: t('textures.plugin.connected', '已连接游戏内贴图插件'),
  };

  const badges: Record<string, { text: string; pill: PillTone; card: CardTone }> = {
    checking: { text: t('textures.plugin.badgeChecking', '检测中'), pill: 'neutral', card: 'default' },
    error: { text: t('textures.plugin.badgeError', '检测异常'), pill: 'error', card: 'warn' },
    unconfigured: { text: t('textures.plugin.badgeUnconfigured', '未选目录'), pill: 'warning', card: 'warn' },
    missing: { text: t('textures.plugin.badgeMissing', '未安装'), pill: 'neutral', card: 'info' },
    interrupted: { text: t('textures.plugin.badgeInterrupted', '操作中断'), pill: 'error', card: 'warn' },
    broken: { text: t('textures.plugin.badgeBroken', '需修复'), pill: 'error', card: 'warn' },
    incompatible: { text: t('textures.plugin.badgeIncompatible', '版本不兼容'), pill: 'error', card: 'warn' },
    update: { text: t('textures.plugin.badgeUpdate', '可更新'), pill: 'info', card: 'info' },
    offline: { text: t('textures.plugin.badgeOffline', '离线就绪'), pill: 'success', card: 'default' },
    disconnected: { text: t('textures.plugin.badgeDisconnected', '未响应'), pill: 'warning', card: 'warn' },
    connected: { text: t('textures.plugin.badgeConnected', '已连接'), pill: 'success', card: 'ok' },
  };

  const actions: Record<string, string> = {
    missing: t('textures.plugin.goInstall', '前往安装插件'),
    interrupted: t('textures.plugin.goRecover', '前往恢复'),
    broken: t('textures.plugin.goRepair', '前往修复'),
    incompatible: t('textures.plugin.goCompat', '查看兼容说明'),
    update: t('textures.plugin.goUpdate', '查看更新'),
    unconfigured: t('textures.plugin.goGameDir', '选择游戏目录'),
  };

  return { t, labels, badges, actions };
}

export function usePlugin() {
  const [status, set] = useState<TextureStatus>({ state: 'checking', game: '', bundled: '' });
  const [error, fail] = useState('');
  const [tick, retry] = useState(0);
  useEffect(() => {
    let disposed = false;
    const refresh = async () => {
      try {
        const next = await call('textures.status');
        if (!disposed) {
          set(next);
          fail('');
        }
      } catch (e) {
        if (!disposed) {
          fail(String(e));
          set((s) => ({ ...s, state: 'error' }));
        }
      }
    };
    void refresh();
    const timer = setInterval(refresh, 10000);
    return () => {
      disposed = true;
      clearInterval(timer);
    };
  }, [tick]);
  return { status, error, recheck: () => retry((v) => v + 1) };
}

export function PluginNotice({ plugin }: { plugin: ReturnType<typeof usePlugin> }) {
  const { status: s, error, recheck } = plugin;
  const { t, labels, badges, actions } = usePluginStrings();
  const nav = useNavigate();
  const [hidden, hide] = useState(false);
  const [showTelemetry, setShowTelemetry] = useState(false);

  useEffect(() => hide(false), [s.game, s.state]);

  const meta = badges[s.state] ?? badges.checking;
  const manage = () =>
    nav({
      to: '/deps',
      search: { tab: 'eco' },
      hash: s.state === 'unconfigured' ? 'game-dir' : 'texture-plugin',
    });

  if (hidden) {
    return (
      <div className="tx-row">
        <StatusPill
          tone={meta.pill}
          onClick={() => hide(false)}
          title={t('textures.plugin.expandTip', '点击展开插件状态详情')}
        >
          <span>
            {t('textures.plugin.shortName', '贴图插件')} · {meta.text}
          </span>
          <ChevronDownIcon size={11} />
        </StatusPill>
      </div>
    );
  }

  return (
    <StudioCard tone={meta.card} padding="9px 12px">
      <div className="tx-notice-row" role="status">
        {s.state === 'checking' ? (
          <Spinner size="extra-small" />
        ) : (
          <StatusPill tone={meta.pill}>{meta.text}</StatusPill>
        )}
        <StatusPill tone="warning">{t('nav.betaBadge', '测试中')}</StatusPill>
        {s.installed ? <StatusPill tone="neutral">v{s.installed}</StatusPill> : null}
        <span className="tx-notice-text">
          {labels[s.state] ?? s.state}
          {error ? ` · ${error}` : ''}
          {s.live?.instance ? (
            <span className="tx-muted tx-tabular" style={{ marginLeft: 8 }}>
              {t('textures.live.hits', '命中')} {s.live.hits} · {t('textures.live.pictures', '常驻')}{' '}
              {s.live.pictures} · {((s.live.bytes || 0) / 1048576).toFixed(1)} MiB
            </span>
          ) : null}
        </span>
        <div className="tx-notice-actions">
          {s.live?.instance ? (
            <Button
              size="small"
              appearance="subtle"
              onClick={() => setShowTelemetry((v) => !v)}
            >
              {showTelemetry
                ? t('textures.live.hideMetrics', '收起详情')
                : t('textures.live.showMetrics', '遥测详情')}
            </Button>
          ) : null}
          {s.busy && actions[s.state] ? (
            <StatusPill tone="warning">
              {t('textures.plugin.exitGameFirst', '请退出游戏后安装或更新')}
            </StatusPill>
          ) : !['checking', 'error', 'offline'].includes(s.state) ? (
            <Button
              size="small"
              appearance={actions[s.state] ? 'primary' : 'secondary'}
              onClick={manage}
            >
              {actions[s.state] ?? t('textures.plugin.manage', '管理插件')}
            </Button>
          ) : null}
          {['error', 'disconnected'].includes(s.state) ? (
            <Button size="small" icon={<RefreshIcon size={13} />} onClick={recheck}>
              {t('textures.plugin.recheck', '重新检测')}
            </Button>
          ) : null}
          {s.state === 'disconnected' ? (
            <Button
              size="small"
              appearance="subtle"
              icon={<ExternalLinkIcon size={13} />}
              onClick={() => call('app.openPath', { path: s.game + '/eff_ui_textures.log' })}
            >
              {t('textures.plugin.viewLog', '查看日志')}
            </Button>
          ) : null}
          {(actions[s.state] || s.state === 'offline' || s.state === 'connected') ? (
            <Button size="small" appearance="subtle" onClick={() => hide(true)}>
              {t('textures.plugin.collapse', '收起')}
            </Button>
          ) : null}
        </div>
      </div>

      {s.live?.instance &&
      (showTelemetry ||
        (s.live.conflicts ?? 0) > 0 ||
        (s.live.failed ?? 0) > 0 ||
        s.live.visibilityLimited) ? (
        <div className="tx-telemetry-strip">
          <span className="tx-metric-chip">
            {t('textures.live.hits', '命中')} <strong>{s.live.hits}</strong>
          </span>
          <span className="tx-metric-chip">
            {t('textures.live.pictures', '常驻')} <strong>{s.live.pictures}</strong>
          </span>
          <span className="tx-metric-chip">
            {t('textures.live.memory', '占用')}{' '}
            <strong>{((s.live.bytes || 0) / 1048576).toFixed(1)} MiB</strong>
          </span>
          <span className="tx-metric-chip">
            {t('textures.live.queue', '预读')} <strong>{s.live.queue}</strong>
          </span>
          <span className="tx-metric-chip">
            {t('textures.live.duration', '耗时')} <strong>{s.live.durationMs} ms</strong>
          </span>
          {s.live.filtered !== undefined ? (
            <span
              className="tx-metric-chip"
              title={t(
                'textures.live.filteredTip',
                '完整扫描 {{discoveries}} 次，加载中复查 {{revisits}} 次',
                {
                  discoveries: s.live.discoveries ?? 0,
                  revisits: s.live.revisits ?? 0,
                },
              )}
            >
              {t('textures.live.filtered', '不可见')} <strong>{s.live.filtered}</strong>
            </span>
          ) : null}
          {s.live.decodes !== undefined ? (
            <span
              className="tx-metric-chip"
              title={t('textures.live.decodesTip', '累计因解码预算延后 {{deferred}} 项', {
                deferred: s.live.totalDeferred ?? 0,
              })}
            >
              {t('textures.live.decodes', '本次解码')} <strong>{s.live.decodes}</strong> (
              {t('textures.live.peak', '峰值')} {s.live.peakDecodes ?? 0})
            </span>
          ) : null}
          {(s.live.conflicts ?? 0) > 0 ? (
            <StatusPill tone="warning">
              {t('textures.live.conflicts', '冲突 {{count}}', { count: s.live.conflicts ?? 0 })}
            </StatusPill>
          ) : null}
          {(s.live.failed ?? 0) > 0 ? (
            <StatusPill tone="error">
              {t('textures.live.failed', '失败 {{count}}', { count: s.live.failed ?? 0 })}
            </StatusPill>
          ) : null}
          {s.live.visibilityLimited ? (
            <StatusPill tone="warning">
              {t('textures.live.visibilityLimited', '部分控件无法确认可见范围，请在游戏中核对')}
            </StatusPill>
          ) : null}
        </div>
      ) : null}
    </StudioCard>
  );
}

export function PluginCard() {
  const { status: s, error, recheck } = usePlugin();
  const { t, labels, badges } = usePluginStrings();
  const [message, setMessage] = useState('');
  const [messageTone, setMessageTone] = useState<'info' | 'error'>('info');
  const [busy, setBusy] = useState(false);
  const [confirmState, setConfirmState] = useState<ConfirmDialogState | null>(null);
  const navigate = useNavigate();

  useEffect(() => {
    if (location.hash === '#texture-plugin') {
      document.getElementById('texture-plugin')?.scrollIntoView({ block: 'center' });
    }
  }, []);

  async function executeChange(remove: boolean, recover = false) {
    if (!s.preview) return;
    setBusy(true);
    setMessage('');
    try {
      await call('textures.plugin', {
        preview: s.preview,
        recover,
        remove,
        confirmHost: s.replaceHost,
      });
      setMessageTone('info');
      setMessage(
        recover
          ? t('textures.plugin.recovered', '已恢复到操作前的状态')
          : remove
            ? t('textures.plugin.removed', '已卸载受管理的插件文件')
            : t('textures.plugin.installed', '贴图插件已安装'),
      );
    } catch (e) {
      setMessageTone('error');
      setMessage(String(e));
    } finally {
      recheck();
      setBusy(false);
    }
  }

  function requestChange(remove: boolean, recover = false) {
    if (!s.preview) return;
    if (!remove && !recover && s.replaceHost) {
      setConfirmState({
        title: t('textures.plugin.replaceHostTitle', '确认替换 EFF 宿主桥接'),
        description: t(
          'textures.plugin.replaceHostDesc',
          '将自动备份并替换 {{game}}/eff.dll，同时安装 eff_ui_textures.dll。卸载插件时可自动恢复原备份。',
          { game: s.game },
        ),
        confirmLabel: t('textures.plugin.replaceHostConfirm', '备份并继续安装'),
        tone: 'warn',
        onConfirm: () => executeChange(false, false),
      });
      return;
    }
    void executeChange(remove, recover);
  }

  const meta = badges[s.state] ?? badges.checking;

  return (
    <div id="texture-plugin" className="tx-anchor-card">
      <StudioCard padding="12px 16px">
        <div className="tx-row" style={{ gap: 8 }}>
          <Text weight="semibold" size={300}>
            {t('textures.plugin.cardTitle', 'UI 贴图插件')}
          </Text>
          <StatusPill tone="warning">{t('nav.betaBadge', '测试中')}</StatusPill>
          {s.state === 'checking' ? (
            <Spinner size="extra-small" />
          ) : (
            <StatusPill tone={meta.pill}>{meta.text}</StatusPill>
          )}
          <StatusPill tone="neutral">{t('textures.plugin.optional', '内置 · 可选')}</StatusPill>
          {s.installed || s.bundled ? (
            <StatusPill tone={s.state === 'update' ? 'info' : 'neutral'}>
              {s.installed && s.bundled && s.installed !== s.bundled
                ? `${s.installed} → ${s.bundled}`
                : s.installed || s.bundled}
            </StatusPill>
          ) : null}
          <div className="tx-spacer" />

          <div className="tx-row" style={{ gap: 6 }}>
            <Button
              size="small"
              appearance="subtle"
              icon={<RefreshIcon size={13} />}
              disabled={busy}
              onClick={recheck}
            >
              {t('textures.plugin.recheck', '重新检测')}
            </Button>
            <Button
              size="small"
              appearance="subtle"
              icon={<ImageIcon size={13} />}
              onClick={() => void navigate({ to: '/textures' })}
            >
              {t('textures.plugin.backToTextures', '打开贴图工坊')}
            </Button>
            {s.busy ? (
              <StatusPill tone="warning">
                {t('textures.plugin.exitGameFirst', '请退出游戏后安装或更新')}
              </StatusPill>
            ) : (
              <>
                {['missing', 'broken', 'update'].includes(s.state) ? (
                  <Button
                    size="small"
                    appearance="primary"
                    disabled={busy || !s.bundled}
                    onClick={() => requestChange(false)}
                  >
                    {s.state === 'broken'
                      ? t('textures.plugin.repair', '修复')
                      : s.state === 'update'
                        ? t('textures.plugin.updateBtn', '更新')
                        : t('textures.plugin.install', '安装')}
                  </Button>
                ) : null}
                {s.state === 'interrupted' ? (
                  <Button
                    size="small"
                    appearance="primary"
                    disabled={busy}
                    onClick={() => requestChange(false, true)}
                  >
                    {t('textures.plugin.recover', '恢复上次操作')}
                  </Button>
                ) : null}
                {s.managed && !['interrupted', 'error'].includes(s.state) ? (
                  <Button
                    size="small"
                    appearance="secondary"
                    icon={<TrashIcon size={13} />}
                    disabled={busy}
                    onClick={() => requestChange(true)}
                  >
                    {t('textures.plugin.uninstall', '卸载')}
                  </Button>
                ) : null}
              </>
            )}
          </div>
        </div>

        <div className="tx-stack-sm" style={{ marginTop: 8 }}>
          <Text size={200} style={{ color: 'var(--studio-text-muted)' }}>
            {labels[s.state] ?? s.state}
            {error ? ` · ${error}` : ''}
          </Text>
          <div className="tx-row tx-muted" style={{ gap: 12 }}>
            <span>
              {t('textures.plugin.bundledVer', '内置版本')}：{s.bundled || '—'}
            </span>
            <span>
              {t('textures.plugin.installedVer', '已装版本')}：{s.installed || '—'}
            </span>
            <span>
              EFF：{s.tag || '—'} · {t('textures.plugin.effReq', '独立插件（不替换 eff.dll · 游戏内按 Home 呼出面板）')}
            </span>
          </div>
          {s.game ? <div className="tx-mono tx-muted">{s.game}</div> : null}
          {message ? (
            <Text
              size={200}
              className={messageTone === 'error' ? 'tx-error-text' : undefined}
              style={messageTone === 'info' ? { color: 'var(--pill-ok-fg)' } : undefined}
            >
              {message}
            </Text>
          ) : null}
        </div>
      </StudioCard>

      <ConfirmDialog state={confirmState} onClose={() => setConfirmState(null)} />
    </div>
  );
}
