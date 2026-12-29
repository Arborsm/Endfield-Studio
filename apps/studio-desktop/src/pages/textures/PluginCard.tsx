import { useEffect, useState } from 'react';
import { useNavigate } from '@tanstack/react-router';
import { Button } from '@fluentui/react-components';
import { call } from '../../rpc/client';
import type { TextureStatus } from '../../rpc/schema';
import './textures.css';

const labels: Record<string, string> = {
  checking: '正在检测…',
  error: '检测失败',
  unconfigured: '选择游戏目录后，才能检测贴图插件和读取本地游戏资源。',
  missing: '未安装贴图插件。仍可编辑和导出贴图包；游戏内拾取、替换和轮播需要安装插件。',
  interrupted: '上次安装或卸载中断，请先恢复到操作前的状态。',
  broken: '贴图插件不完整，修复后才能在游戏内使用。',
  incompatible: '当前 EFF 与贴图插件不兼容。',
  update: '贴图插件有新版本，当前版本仍可使用。',
  offline: '贴图插件已安装。已启用的贴图包将在下次启动游戏时加载。',
  disconnected: '暂未收到插件响应，无法确认游戏内效果。',
  connected: '已连接',
};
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
  const nav = useNavigate();
  const [hidden, hide] = useState(false);
  useEffect(() => hide(false), [s.game, s.state]);
  const manage = () =>
    nav({
      to: '/deps',
      search: { tab: 'eco' },
      hash: s.state === 'unconfigured' ? 'game-dir' : 'texture-plugin',
    });
  const actions: Record<string, string> = {
    missing: '前往依赖安装',
    interrupted: '前往恢复',
    broken: '前往修复',
    incompatible: '查看兼容版本与处理方式',
    update: '查看更新',
    unconfigured: '选择游戏目录',
  };
  if (hidden)
    return (
      <div>
        <Button size="small" onClick={() => hide(false)}>
          贴图插件 · {labels[s.state].split('。')[0]}
        </Button>
      </div>
    );
  return (
    <div className="tx-line" role="status">
      {labels[s.state]} {s.installed} {error}
      {s.live?.instance && (
        <small>
          命中 {s.live.hits} · 常驻 {s.live.pictures} 张 ·{' '}
          {((s.live.bytes || 0) / 1048576).toFixed(1)} MiB · 预读 {s.live.queue} ·{' '}
          {s.live.durationMs} ms · 冲突 {s.live.conflicts} · 失败 {s.live.failed}
          {s.live.filtered !== undefined && (
            <span
              title={`完整扫描 ${s.live.discoveries ?? 0} 次，加载中复查 ${s.live.revisits ?? 0} 次`}
            >
              {' '}
              · 不可见 {s.live.filtered}
            </span>
          )}
          {s.live.decodes !== undefined && (
            <span title={`累计因解码预算延后 ${s.live.totalDeferred ?? 0} 项`}>
              {' '}
              · 本次解码 {s.live.decodes} 张（峰值 {s.live.peakDecodes ?? 0}）
            </span>
          )}
          {s.live.visibilityLimited && ' · 部分控件无法确认可见范围，请在游戏中核对'}
        </small>
      )}
      {s.busy && actions[s.state]
        ? '请退出游戏后安装或更新'
        : !['checking', 'error', 'offline'].includes(s.state) && (
            <Button size="small" onClick={manage}>
              {actions[s.state] ?? '管理插件'}
            </Button>
          )}
      {['error', 'disconnected'].includes(s.state) && <Button onClick={recheck}>重新检测</Button>}
      {s.state === 'disconnected' && (
        <Button onClick={() => call('app.openPath', { path: s.game + '/eff_ui_textures.log' })}>
          查看日志
        </Button>
      )}
      {actions[s.state] && (
        <Button appearance="subtle" onClick={() => hide(true)}>
          收起
        </Button>
      )}
    </div>
  );
}
export function PluginCard() {
  const { status: s, error, recheck } = usePlugin();
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);
  const navigate = useNavigate();
  useEffect(() => {
    if (location.hash === '#texture-plugin')
      document.getElementById('texture-plugin')?.scrollIntoView({ block: 'center' });
  }, []);
  async function change(remove: boolean, recover = false) {
    if (!s.preview) return;
    if (
      !remove &&
      !recover &&
      s.replaceHost &&
      !confirm(`将备份并替换 ${s.game}/eff.dll，安装 eff_ui_textures.dll。继续？`)
    )
      return;
    setBusy(true);
    try {
      await call('textures.plugin', {
        preview: s.preview,
        recover,
        remove,
        confirmHost: s.replaceHost,
      });
      setMessage(recover ? '已恢复到操作前的状态' : remove ? '已卸载受管理的文件' : '已安装');
    } catch (e) {
      setMessage(String(e));
    } finally {
      recheck();
      setBusy(false);
    }
  }
  return (
    <section className="tx-card" id="texture-plugin">
      <strong>贴图插件 · 内置 · 可选</strong>
      <p>
        {labels[s.state]} {error}
      </p>
      <p>
        内置 {s.bundled || '—'}　已装 {s.installed || '—'}　EFF {s.tag || '—'} · 需要 EFF 2.0.43
        与面板桥接
      </p>
      <p>{s.game}</p>
      <div className="tx-line">
        {s.busy ? (
          '请退出游戏后安装或更新'
        ) : (
          <>
            {['missing', 'broken', 'update'].includes(s.state) && (
              <Button disabled={busy || !s.bundled} onClick={() => change(false)}>
                {s.state === 'broken' ? '修复' : s.state === 'update' ? '更新' : '安装'}
              </Button>
            )}
            {s.state === 'interrupted' && (
              <Button disabled={busy} onClick={() => change(false, true)}>
                恢复上次操作
              </Button>
            )}
            {s.managed && !['interrupted', 'error'].includes(s.state) && (
              <Button disabled={busy} onClick={() => change(true)}>
                卸载
              </Button>
            )}
          </>
        )}
        <Button onClick={recheck}>重新检测</Button>
        <Button onClick={() => navigate({ to: '/textures' })}>返回贴图</Button>
        {message}
      </div>
    </section>
  );
}
