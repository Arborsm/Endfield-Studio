/**
 * Focused secondary dialogs for the AI Settings page:
 * - AiAdvancedParamsModal: Fast role, temperature, retries, models.dev sync, ~/.omp import
 * - AiCustomProviderModal: Add custom OpenAI/Anthropic/Gemini relay gateway
 * - AiProviderAdvancedModal: Edit protocol & custom HTTP headers, delete custom provider
 * - AiAddModelModal: Manually register a model ID on the selected provider
 */
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import {
  Button,
  Checkbox,
  Dialog,
  DialogBody,
  DialogContent,
  DialogSurface,
  DialogTitle,
  Input,
  Spinner,
  Text,
} from '@fluentui/react-components';
import { CloseIcon, RefreshIcon } from '../../components/Icons';
import { StudioSelect } from '../../components/StudioPrimitives';
import type { AiCatalogProvider, AiCatalogState } from '../../rpc/schema';

const modalSurfaceStyle = (width = 520) => ({
  maxWidth: `${width}px`,
  width: `min(${width}px, 92vw)`,
  padding: 0,
  overflow: 'hidden',
  display: 'flex',
  flexDirection: 'column' as const,
  borderRadius: 'var(--studio-r-panel, 12px)',
  backgroundColor: 'var(--studio-card-bg)',
  border: '1px solid var(--studio-border-strong, var(--studio-border))',
});

const footerStyle = {
  display: 'flex',
  alignItems: 'center',
  justifyContent: 'flex-end',
  gap: '8px',
  padding: '10px 16px',
  borderTop: '1px solid var(--studio-border)',
  backgroundColor: 'var(--studio-card-subtle)',
};

export interface AiAdvancedParamsModalProps {
  open: boolean;
  onClose: () => void;
  catalog: AiCatalogState | null;
  fastKey: string;
  roleSelectOptions: Array<{ value: string; label: string }>;
  onAssignFast: (val: string) => Promise<void>;
  onSaveParams: (temperature: number, maxRetries: number) => Promise<void>;
  onSyncModelsDev: () => Promise<void>;
  syncingDev: boolean;
  onImportOmp: () => Promise<void>;
  importingOmp: boolean;
}

export function AiAdvancedParamsModal({
  open,
  onClose,
  catalog,
  fastKey,
  roleSelectOptions,
  onAssignFast,
  onSaveParams,
  onSyncModelsDev,
  syncingDev,
  onImportOmp,
  importingOmp,
}: AiAdvancedParamsModalProps) {
  const { t } = useTranslation();
  const [temp, setTemp] = useState(0.1);
  const [retries, setRetries] = useState(3);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (open && catalog) {
      setTemp(typeof catalog.temperature === 'number' ? catalog.temperature : 0.1);
      setRetries(typeof catalog.maxRetries === 'number' ? catalog.maxRetries : 3);
    }
  }, [open, catalog]);

  const handleSave = async () => {
    setSaving(true);
    try {
      await onSaveParams(temp, retries);
      onClose();
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={(_e, d) => !d.open && onClose()}>
      <DialogSurface style={modalSurfaceStyle(560)}>
        <DialogBody style={{ padding: 0, gap: 0, display: 'flex', flexDirection: 'column' }}>
          <div className="studio-ai-modal-head">
            <DialogTitle style={{ margin: 0, flex: 1 }}>
              {t('ai.paramsModal.title', '模型参数与目录维护')}
            </DialogTitle>
            <Button appearance="subtle" size="small" icon={<CloseIcon size={14} />} onClick={onClose} />
          </div>

          <DialogContent style={{ padding: '16px', display: 'flex', flexDirection: 'column', gap: '16px' }}>
            {/* Fast Model Role */}
            <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
              <Text weight="semibold" size={200}>{t('ai.settings.roleFast', '快速模型')}</Text>
              <Text size={100} style={{ color: 'var(--studio-text-muted)' }}>
                {t('ai.paramsModal.fastDesc', '用于轻量摘要或低成本任务；留空则与默认诊断模型一致。')}
              </Text>
              <StudioSelect
                value={fastKey}
                onChange={(val) => void onAssignFast(val)}
                options={[
                  { value: '', label: t('ai.settings.followDefault', '跟随默认模型') },
                  ...roleSelectOptions,
                ]}
              />
            </div>

            {/* Temperature & Retries */}
            <div style={{ display: 'grid', gridTemplateColumns: '1.2fr 0.8fr', gap: 14 }}>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                  <Text weight="semibold" size={200}>{t('ai.paramsModal.temperature', '采样温度 (Temperature)')}</Text>
                  <Text size={200} style={{ fontFamily: 'Consolas, monospace' }}>{temp.toFixed(2)}</Text>
                </div>
                <input
                  type="range"
                  min={0}
                  max={1.2}
                  step={0.05}
                  value={temp}
                  onChange={(e) => setTemp(Number(e.target.value))}
                  style={{ width: '100%', accentColor: 'var(--studio-accent, #4d6bfe)' }}
                />
                <div style={{ display: 'flex', gap: 4, flexWrap: 'wrap' }}>
                  {[
                    [0.0, t('ai.paramsModal.tempExact', '0.0 严谨')],
                    [0.1, t('ai.paramsModal.tempRecommended', '0.1 推荐')],
                    [0.4, t('ai.paramsModal.tempBalanced', '0.4 平衡')],
                    [0.8, t('ai.paramsModal.tempCreative', '0.8 发散')],
                  ].map(([v, label]) => (
                    <button
                      key={String(v)}
                      type="button"
                      className={Math.abs(temp - Number(v)) < 0.02 ? 'studio-seg-btn studio-seg-btn-active' : 'studio-seg-btn'}
                      style={{ padding: '2px 7px', fontSize: 11, borderRadius: 6 }}
                      onClick={() => setTemp(Number(v))}
                    >
                      {label}
                    </button>
                  ))}
                </div>
              </div>

              <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                <Text weight="semibold" size={200}>{t('ai.paramsModal.maxRetries', '最大重试次数')}</Text>
                <div className="studio-seg-group" style={{ display: 'flex' }}>
                  {[1, 2, 3, 4, 5, 6].map((n) => (
                    <button
                      key={n}
                      type="button"
                      className={retries === n ? 'studio-seg-btn studio-seg-btn-active' : 'studio-seg-btn'}
                      style={{ flex: 1, padding: '4px 0', fontSize: 12 }}
                      onClick={() => setRetries(n)}
                    >
                      {n}
                    </button>
                  ))}
                </div>
                <Text size={100} style={{ color: 'var(--studio-text-muted)' }}>
                  {t('ai.paramsModal.retriesHint', '网络抖动或 429 限流时自动退避重试')}
                </Text>
              </div>
            </div>

            {/* Catalog & Keyring Maintenance */}
            <div
              style={{
                display: 'flex',
                flexDirection: 'column',
                gap: 10,
                padding: '12px',
                borderRadius: 10,
                backgroundColor: 'var(--studio-card-subtle)',
                border: '1px solid var(--studio-border)',
              }}
            >
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
                <div>
                  <Text weight="semibold" size={200}>{t('ai.paramsModal.catalogSection', '模型目录与凭据库')}</Text>
                  <div style={{ fontSize: 11.5, color: 'var(--studio-text-muted)', marginTop: 2 }}>
                    {catalog
                      ? `🔒 ${catalog.keyring.backendName} · ${catalog.genaiPricesCount} genai-prices${catalog.modelsDevUpdatedAt ? ` · models.dev ${catalog.modelsDevUpdatedAt.slice(0, 10)}` : ''}`
                      : ''}
                  </div>
                </div>
              </div>
              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                <Button
                  size="small"
                  appearance="secondary"
                  icon={syncingDev ? <Spinner size="tiny" /> : <RefreshIcon size={12} />}
                  disabled={syncingDev}
                  onClick={() => void onSyncModelsDev()}
                >
                  {t('ai.settings.syncModelsDev', '同步 models.dev')}
                </Button>
                <Button
                  size="small"
                  appearance="secondary"
                  disabled={importingOmp}
                  onClick={() => void onImportOmp()}
                >
                  {importingOmp ? t('ai.settings.importing', '导入中…') : t('ai.settings.importOmp', '导入 ~/.omp / 环境')}
                </Button>
              </div>
            </div>
          </DialogContent>

          <div style={footerStyle}>
            <Button size="small" appearance="subtle" onClick={onClose}>
              {t('common.cancel', '取消')}
            </Button>
            <Button size="small" appearance="primary" disabled={saving} onClick={() => void handleSave()}>
              {t('common.save', '保存')}
            </Button>
          </div>
        </DialogBody>
      </DialogSurface>
    </Dialog>
  );
}

const protocolOptions = [
  { value: 'openai-completions', label: 'OpenAI Chat Completions' },
  { value: 'openai-responses', label: 'OpenAI Responses' },
  { value: 'anthropic-messages', label: 'Anthropic Messages' },
  { value: 'google-generative-ai', label: 'Google Gemini' },
  { value: 'deepseek', label: 'DeepSeek Native' },
];

function ProviderTools({ enabled, onChange }: { enabled: boolean; onChange: (value: boolean) => void }) {
  const { t } = useTranslation();
  return (
    <div style={{ display: 'grid', gap: 2 }}>
      <Checkbox
        checked={enabled}
        onChange={(_, data) => onChange(data.checked === true)}
        label={t('ai.settings.toolsEnabled', '允许工具调用')}
      />
      <Text size={100} style={{ color: 'var(--studio-text-muted)' }}>
        {t('ai.settings.toolsHint', '中转站不支持工具时可关闭。助手将直接分析诊断摘要，保留本地校验，不执行沙盒试转。')}
      </Text>
    </div>
  );
}

export interface AiCustomProviderModalProps {
  open: boolean;
  onClose: () => void;
  saving: boolean;
  onCreate: (payload: { id: string; name: string; baseUrl: string; protocol: string; toolsEnabled: boolean }) => Promise<void>;
}

export function AiCustomProviderModal({ open, onClose, saving, onCreate }: AiCustomProviderModalProps) {
  const { t } = useTranslation();
  const [id, setId] = useState('');
  const [name, setName] = useState('');
  const [baseUrl, setBaseUrl] = useState('');
  const [protocol, setProtocol] = useState('openai-completions');
  const [toolsEnabled, setToolsEnabled] = useState(true);

  useEffect(() => {
    if (open) {
      setId('');
      setName('');
      setBaseUrl('');
      setProtocol('openai-completions');
      setToolsEnabled(true);
    }
  }, [open]);

  return (
    <Dialog open={open} onOpenChange={(_e, d) => !d.open && onClose()}>
      <DialogSurface style={modalSurfaceStyle(520)}>
        <DialogBody style={{ padding: 0, gap: 0, display: 'flex', flexDirection: 'column' }}>
          <div className="studio-ai-modal-head">
            <DialogTitle style={{ margin: 0, flex: 1 }}>
              {t('ai.settings.newCustomTitle', '新增自定义提供方 / API 网关')}
            </DialogTitle>
            <Button appearance="subtle" size="small" icon={<CloseIcon size={14} />} onClick={onClose} />
          </div>

          <DialogContent style={{ padding: '16px', display: 'flex', flexDirection: 'column', gap: '12px' }}>
            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10 }}>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
                <Text size={200} weight="semibold">{t('ai.settings.customId', '唯一 ID（英文/数字）')}</Text>
                <Input size="small" value={id} placeholder="my-gateway" onChange={(_e, d) => setId(d.value)} />
              </div>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
                <Text size={200} weight="semibold">{t('ai.settings.customName', '显示名称')}</Text>
                <Input size="small" value={name} placeholder="My OpenAI Relay" onChange={(_e, d) => setName(d.value)} />
              </div>
            </div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
              <Text size={200} weight="semibold">{t('ai.settings.baseUrl', 'API Base URL')}</Text>
              <Input size="small" value={baseUrl} placeholder="https://api.example.com/v1" onChange={(_e, d) => setBaseUrl(d.value)} />
            </div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
              <Text size={200} weight="semibold">{t('ai.settings.protocol', '接口协议')}</Text>
              <StudioSelect
                value={protocol}
                onChange={setProtocol}
                options={protocolOptions}
              />
            </div>
            <ProviderTools enabled={toolsEnabled} onChange={setToolsEnabled} />
          </DialogContent>

          <div style={footerStyle}>
            <Button size="small" appearance="subtle" onClick={onClose}>
              {t('common.cancel', '取消')}
            </Button>
            <Button
              size="small"
              appearance="primary"
              disabled={saving || !id.trim() || !baseUrl.trim()}
              onClick={() => void onCreate({ id, name, baseUrl, protocol, toolsEnabled })}
            >
              {t('ai.settings.createProvider', '创建提供方')}
            </Button>
          </div>
        </DialogBody>
      </DialogSurface>
    </Dialog>
  );
}

export interface AiProviderAdvancedModalProps {
  open: boolean;
  onClose: () => void;
  provider: AiCatalogProvider | undefined;
  saving: boolean;
  onSave: (payload: { name?: string; protocol: string; toolsEnabled: boolean; headers: Record<string, string> }) => Promise<void>;
  onDelete: () => Promise<void>;
}

export function AiProviderAdvancedModal({
  open,
  onClose,
  provider,
  saving,
  onSave,
  onDelete,
}: AiProviderAdvancedModalProps) {
  const { t } = useTranslation();
  const [name, setName] = useState('');
  const [protocol, setProtocol] = useState('openai-completions');
  const [toolsEnabled, setToolsEnabled] = useState(true);
  const [headersText, setHeadersText] = useState('');

  useEffect(() => {
    if (open && provider) {
      setName(provider.name);
      setProtocol(provider.protocol);
      setToolsEnabled(provider.toolsEnabled ?? true);
      setHeadersText(
        Object.entries(provider.headers || {})
          .map(([k, v]) => `${k}: ${v}`)
          .join('\n'),
      );
    }
  }, [open, provider]);

  if (!provider) return null;

  const parseHeaders = (): Record<string, string> => {
    const out: Record<string, string> = {};
    for (const raw of headersText.split('\n')) {
      const idx = raw.indexOf(':');
      if (idx <= 0) continue;
      const k = raw.slice(0, idx).trim();
      const v = raw.slice(idx + 1).trim();
      if (k && v) out[k] = v;
    }
    return out;
  };

  return (
    <Dialog open={open} onOpenChange={(_e, d) => !d.open && onClose()}>
      <DialogSurface style={modalSurfaceStyle(520)}>
        <DialogBody style={{ padding: 0, gap: 0, display: 'flex', flexDirection: 'column' }}>
          <div className="studio-ai-modal-head">
            <DialogTitle style={{ margin: 0, flex: 1 }}>
              {`${provider.name} · ${t('ai.settings.showAdvanced', '协议与请求头')}`}
            </DialogTitle>
            <Button appearance="subtle" size="small" icon={<CloseIcon size={14} />} onClick={onClose} />
          </div>

          <DialogContent style={{ padding: '16px', display: 'flex', flexDirection: 'column', gap: '12px' }}>
            {provider.isCustom ? (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
                <Text size={200} weight="semibold">{t('ai.settings.customName', '显示名称')}</Text>
                <Input size="small" value={name} onChange={(_e, d) => setName(d.value)} />
              </div>
            ) : null}

            <div style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
              <Text size={200} weight="semibold">{t('ai.settings.protocol', '接口协议')}</Text>
              <StudioSelect
                value={protocol}
                onChange={setProtocol}
                options={protocolOptions}
              />
            </div>
            <ProviderTools enabled={toolsEnabled} onChange={setToolsEnabled} />

            <div style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
              <Text size={200} weight="semibold">{t('ai.settings.customHeaders', '自定义 Headers (Key: Value)')}</Text>
              <textarea
                rows={4}
                value={headersText}
                placeholder={'HTTP-Referer: https://endfield.studio\nX-Title: Endfield Studio'}
                onChange={(e) => setHeadersText(e.target.value)}
                style={{
                  width: '100%',
                  resize: 'vertical',
                  padding: '8px 10px',
                  borderRadius: 8,
                  fontSize: 12,
                  fontFamily: 'Consolas, monospace',
                  backgroundColor: 'var(--studio-card-subtle)',
                  color: 'inherit',
                  border: '1px solid var(--studio-border)',
                }}
              />
            </div>
          </DialogContent>

          <div style={{ ...footerStyle, justifyContent: 'space-between' }}>
            <div>
              {provider.isCustom ? (
                <Button
                  size="small"
                  appearance="subtle"
                  disabled={saving}
                  onClick={() => void onDelete()}
                  style={{ color: 'var(--studio-danger, #ef4444)' }}
                >
                  {t('common.delete', '删除提供方')}
                </Button>
              ) : null}
            </div>
            <div style={{ display: 'flex', gap: 8 }}>
              <Button size="small" appearance="subtle" onClick={onClose}>
                {t('common.cancel', '取消')}
              </Button>
              <Button
                size="small"
                appearance="primary"
                disabled={saving}
                onClick={() =>
                  void onSave({
                    name: provider.isCustom ? name.trim() || provider.id : undefined,
                    protocol,
                    toolsEnabled,
                    headers: parseHeaders(),
                  })
                }
              >
                {t('common.save', '保存')}
              </Button>
            </div>
          </div>
        </DialogBody>
      </DialogSurface>
    </Dialog>
  );
}

export interface AiAddModelModalProps {
  open: boolean;
  onClose: () => void;
  providerName: string;
  onAdd: (modelId: string, displayName: string) => Promise<void>;
}

export function AiAddModelModal({ open, onClose, providerName, onAdd }: AiAddModelModalProps) {
  const { t } = useTranslation();
  const [modelId, setModelId] = useState('');
  const [displayName, setDisplayName] = useState('');

  useEffect(() => {
    if (open) {
      setModelId('');
      setDisplayName('');
    }
  }, [open]);

  return (
    <Dialog open={open} onOpenChange={(_e, d) => !d.open && onClose()}>
      <DialogSurface style={modalSurfaceStyle(440)}>
        <DialogBody style={{ padding: 0, gap: 0, display: 'flex', flexDirection: 'column' }}>
          <div className="studio-ai-modal-head">
            <DialogTitle style={{ margin: 0, flex: 1 }}>
              {`${providerName} · ${t('ai.settings.addModel', '手动添加模型')}`}
            </DialogTitle>
            <Button appearance="subtle" size="small" icon={<CloseIcon size={14} />} onClick={onClose} />
          </div>

          <DialogContent style={{ padding: '16px', display: 'flex', flexDirection: 'column', gap: '12px' }}>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
              <Text size={200} weight="semibold">Model ID</Text>
              <Input
                size="small"
                value={modelId}
                placeholder="e.g. deepseek-flash"
                onChange={(_e, d) => setModelId(d.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && modelId.trim()) {
                    void onAdd(modelId.trim(), displayName.trim());
                  }
                }}
              />
            </div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
              <Text size={200} weight="semibold">{t('ai.settings.modelDisplayName', '显示名称（可选）')}</Text>
              <Input
                size="small"
                value={displayName}
                placeholder="DeepSeek V4.1 Flash"
                onChange={(_e, d) => setDisplayName(d.value)}
              />
            </div>
          </DialogContent>

          <div style={footerStyle}>
            <Button size="small" appearance="subtle" onClick={onClose}>
              {t('common.cancel', '取消')}
            </Button>
            <Button
              size="small"
              appearance="primary"
              disabled={!modelId.trim()}
              onClick={() => void onAdd(modelId.trim(), displayName.trim())}
            >
              {t('common.add', '添加')}
            </Button>
          </div>
        </DialogBody>
      </DialogSurface>
    </Dialog>
  );
}
