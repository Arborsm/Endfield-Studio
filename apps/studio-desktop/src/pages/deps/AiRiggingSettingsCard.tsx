/** Optional Local AI Auto-Rigging & Auto-Skinning (UniRig / MagicArticulate) runtime and model manager card. */
import { useCallback, useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button, Spinner, Text } from '@fluentui/react-components';
import { DownloadIcon, FolderIcon, RefreshIcon, TrashIcon } from '../../components/Icons';
import { StatusPill, StudioCard, StudioSelect } from '../../components/StudioPrimitives';
import { call } from '../../rpc/client';
import type { AiRiggingStatusResult } from '../../rpc/schema';

export function AiRiggingSettingsCard() {
  const { t } = useTranslation();
  const [status, setStatus] = useState<AiRiggingStatusResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [busyKey, setBusyKey] = useState<string>('');
  const [mirror, setMirror] = useState<string>('auto');
  const [backend, setBackend] = useState<string>('auto');
  const [notice, setNotice] = useState<string>('');
  const [error, setError] = useState<string>('');

  const refresh = useCallback(async (probeHardware = true) => {
    setLoading(true);
    setError('');
    try {
      const res = await call('deps.aiRigging.status', { probeHardware });
      setStatus(res);
    } catch (err) {
      setError(String(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refresh(true);
  }, [refresh]);

  const handleInstallRuntime = async () => {
    setBusyKey('runtime');
    setError('');
    setNotice('');
    try {
      const res = await call('deps.aiRigging.installRuntime', { backend, mirror });
      setStatus(res);
      setNotice(t('deps.aiRigging.runtimeReady', '隔离推理运行时已安装就绪。'));
    } catch (err) {
      setError(String(err));
    } finally {
      setBusyKey('');
    }
  };

  const handleDownloadModel = async (modelId: string) => {
    setBusyKey(`dl:${modelId}`);
    setError('');
    setNotice('');
    try {
      const res = await call('deps.aiRigging.downloadModel', { modelId, mirror });
      setStatus(res);
      setNotice(t('deps.aiRigging.modelDownloaded', '模型 {{id}} 已下载并完成校验。', { id: modelId }));
    } catch (err) {
      setError(String(err));
    } finally {
      setBusyKey('');
    }
  };

  const handleImportModel = async (modelId: string) => {
    setError('');
    setNotice('');
    try {
      const picked = await call('app.pickFile', {
        title: t('deps.aiRigging.pickModelFile', '选择本地模型权重文件（.safetensors / .ckpt / .onnx / .zip）'),
        filter: 'Model Weights (*.safetensors;*.ckpt;*.pt;*.onnx;*.zip)|*.safetensors;*.ckpt;*.pt;*.onnx;*.zip|All files (*.*)|*.*',
      });
      if (!picked?.path) return;
      setBusyKey(`imp:${modelId}`);
      const res = await call('deps.aiRigging.importModel', { modelId, sourcePath: picked.path });
      setStatus(res);
      setNotice(t('deps.aiRigging.modelImported', '已离线导入模型 {{id}}。', { id: modelId }));
    } catch (err) {
      setError(String(err));
    } finally {
      setBusyKey('');
    }
  };

  const handleRemove = async (target: string) => {
    setBusyKey(`rm:${target}`);
    setError('');
    setNotice('');
    try {
      const res = await call('deps.aiRigging.remove', { target });
      setStatus(res);
      setNotice(t('deps.aiRigging.removed', '已清理 {{target}} 并释放磁盘空间。', { target }));
    } catch (err) {
      setError(String(err));
    } finally {
      setBusyKey('');
    }
  };

  return (
    <StudioCard padding="14px 16px" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
          <strong style={{ fontSize: 13.5 }}>
            {t('deps.aiRigging.title', '本地 AI 自动骨骼与权重模型（UniRig / MagicArticulate）')}
          </strong>
          <StatusPill tone="info">{t('deps.aiRigging.optional', '可选增强')}</StatusPill>
          {status?.totalSizeMb ? (
            <StatusPill tone="neutral">{status.totalSizeMb.toFixed(0)} MB</StatusPill>
          ) : null}
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          {status?.baseDir ? (
            <Button
              size="small"
              appearance="subtle"
              icon={<FolderIcon size={13} />}
              onClick={() => void call('app.openPath', { path: status.baseDir })}
            >
              {t('common.openFolder', '打开目录')}
            </Button>
          ) : null}
          <Button
            size="small"
            icon={loading ? <Spinner size="extra-small" /> : <RefreshIcon size={13} />}
            disabled={loading || Boolean(busyKey)}
            onClick={() => void refresh(true)}
          >
            {t('common.refresh', '刷新')}
          </Button>
        </div>
      </div>

      <Text size={200} style={{ color: 'var(--studio-text-muted)' }}>
        {t(
          'deps.aiRigging.subtitle',
          '工坊默认内置毫秒级纯 CPU 几何拉普拉斯权重引擎（0 下载）。安装独立推理运行时与 UniRig 权重后，可在复杂多层裙摆、大衣下摆和飘带上启用本地 AI 蒙皮加速。',
        )}
      </Text>

      {/* Hardware & Runtime row */}
      {status ? (
        <div
          style={{
            padding: '10px 12px',
            borderRadius: 8,
            border: '1px solid var(--studio-border)',
            background: 'var(--studio-card-subtle)',
            display: 'flex',
            flexDirection: 'column',
            gap: 8,
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
              <StatusPill tone={status.hardware.hasNvidia ? 'success' : status.hardware.directmlCandidate ? 'info' : 'neutral'}>
                {status.hardware.recommendedBackend.toUpperCase()}
              </StatusPill>
              <Text size={200}>{status.hardware.summary}</Text>
            </div>
            <StatusPill tone={status.runtime.installed ? 'success' : 'warning'}>
              {status.runtime.installed
                ? `${t('deps.aiRigging.runtimeInstalled', '运行时已就绪')} (${status.runtime.backend || 'auto'})`
                : t('deps.aiRigging.runtimeMissing', '运行时未安装')}
            </StatusPill>
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            <StudioSelect
              value={mirror}
              onChange={setMirror}
              options={(status.mirrors ?? []).map((m) => ({ value: m.id, label: m.label }))}
            />
            <StudioSelect
              value={backend}
              onChange={setBackend}
              options={[
                { value: 'auto', label: t('deps.aiRigging.backendAuto', '自动匹配显卡') },
                { value: 'cuda128', label: 'NVIDIA CUDA 12.8 (RTX 50 / Blackwell)' },
                { value: 'cuda124', label: 'NVIDIA CUDA 12.4' },
                { value: 'directml', label: 'DirectML (AMD/Intel)' },
                { value: 'cpu', label: 'CPU' },
              ]}
            />
            <Button
              size="small"
              appearance="primary"
              icon={busyKey === 'runtime' ? <Spinner size="extra-small" /> : <DownloadIcon size={13} />}
              disabled={Boolean(busyKey)}
              onClick={() => void handleInstallRuntime()}
            >
              {status.runtime.installed
                ? t('deps.aiRigging.reinstallRuntime', '重装/更新运行时')
                : t('deps.aiRigging.installRuntime', '一键安装隔离运行时')}
            </Button>
            {status.runtime.installed ? (
              <Button
                size="small"
                appearance="subtle"
                icon={<TrashIcon size={13} />}
                disabled={Boolean(busyKey)}
                onClick={() => void handleRemove('runtime')}
              >
                {t('deps.aiRigging.removeRuntime', '卸载运行时')}
              </Button>
            ) : null}
          </div>
        </div>
      ) : null}

      {/* Model catalog */}
      <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
        {(status?.models ?? []).map((m) => {
          const isBusy = busyKey === `dl:${m.id}` || busyKey === `imp:${m.id}` || busyKey === `rm:${m.id}`;
          return (
            <div
              key={m.id}
              style={{
                padding: '10px 12px',
                borderRadius: 8,
                border: '1px solid var(--studio-border)',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                gap: 10,
                flexWrap: 'wrap',
              }}
            >
              <div style={{ display: 'flex', flexDirection: 'column', gap: 3, flex: 1, minWidth: 240 }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                  <strong style={{ fontSize: 12.5 }}>{m.name}</strong>
                  <StatusPill tone={m.installed ? 'success' : 'neutral'}>
                    {m.installed
                      ? `${t('deps.installed', '已安装')} · ${m.sizeMb.toFixed(0)} MB`
                      : `~${m.approxSizeMb} MB · ≥${m.minVramGb}GB VRAM`}
                  </StatusPill>
                  <StatusPill tone="neutral">{m.license}</StatusPill>
                </div>
                <Text size={100} style={{ color: 'var(--studio-text-muted)' }}>
                  {m.description}
                </Text>
                <Text size={100} style={{ color: 'var(--studio-text-muted)', opacity: 0.78 }}>
                  {m.paper} · {m.repo}
                </Text>
              </div>
              <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                <Button
                  size="small"
                  appearance={m.installed ? 'secondary' : 'primary'}
                  icon={busyKey === `dl:${m.id}` ? <Spinner size="extra-small" /> : <DownloadIcon size={13} />}
                  disabled={Boolean(busyKey)}
                  onClick={() => void handleDownloadModel(m.id)}
                >
                  {m.installed ? t('deps.redownload', '重新下载') : t('deps.download', '下载模型')}
                </Button>
                <Button
                  size="small"
                  appearance="subtle"
                  disabled={Boolean(busyKey)}
                  onClick={() => void handleImportModel(m.id)}
                >
                  {t('deps.aiRigging.importOffline', '离线导入')}
                </Button>
                {m.installed ? (
                  <Button
                    size="small"
                    appearance="subtle"
                    icon={isBusy ? <Spinner size="extra-small" /> : <TrashIcon size={13} />}
                    disabled={Boolean(busyKey)}
                    onClick={() => void handleRemove(m.id)}
                  >
                    {t('common.delete', '删除')}
                  </Button>
                ) : null}
              </div>
            </div>
          );
        })}
      </div>

      {notice ? (
        <Text size={200} style={{ color: 'var(--studio-success, #22c55e)' }}>
          {notice}
        </Text>
      ) : null}
      {error ? (
        <Text size={200} style={{ color: 'var(--studio-danger, #ef4444)' }}>
          {error}
        </Text>
      ) : null}
    </StudioCard>
  );
}
