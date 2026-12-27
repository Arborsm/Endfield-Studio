/**
 * Multi-provider AI Model & Credential Workbench (Cherry Studio / Cursor / omp UX).
 *
 * UX highlights:
 * - Interactive top Role Bar: pick Default & Fast models directly from configured
 *   providers + per-model adaptive reasoning control (zero dead pills)
 * - Strictly fixed-height 2-column split (600px) with zero layout jumping
 * - Compact inline credential bar: API Key stored in OS native keyring with inline
 *   show/clear/save actions & Enter-to-save; Base URL auto-saves on blur/Enter
 * - Click any model row to set as Default; per-model instant ping test with latency
 *   badge; capability filter chips (All / Reasoning / Vision / Custom)
 */
import { useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import {
  Button,
  Input,
  makeStyles,
  Spinner,
  Text,
} from '@fluentui/react-components';
import { AiProviderIcon } from '../../components/AiProviderIcon';
import { CloseIcon, ExternalLinkIcon, PlusIcon, RefreshIcon, SearchIcon } from '../../components/Icons';
import { StatusPill, StudioCard, StudioSelect } from '../../components/StudioPrimitives';
import { call } from '../../rpc/client';
import type {
  AiCatalogProvider,
  AiCatalogState,
  AiModelRecord,
  AiThinkingLevel,
  AiUsageSummary,
  DeepSeekBalanceResult,
} from '../../rpc/schema';

const useStyles = makeStyles({
  root: {
    display: 'flex',
    flexDirection: 'column',
    gap: '10px',
    position: 'relative',
  },
  topCard: {
    display: 'flex',
    flexDirection: 'column',
    gap: '10px',
  },
  topRow: {
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: '10px',
    flexWrap: 'wrap',
  },
  roleBar: {
    display: 'grid',
    gridTemplateColumns: 'minmax(220px, 1.3fr) auto minmax(180px, 1fr)',
    gap: '10px',
    alignItems: 'center',
    padding: '8px 10px',
    borderRadius: '8px',
    backgroundColor: 'var(--studio-card-subtle)',
    border: '1px solid var(--studio-border)',
  },
  roleCell: {
    display: 'flex',
    alignItems: 'center',
    gap: '8px',
    minWidth: 0,
  },
  roleLabel: {
    fontSize: '12px',
    color: 'var(--studio-text-muted)',
    whiteSpace: 'nowrap',
    flexShrink: 0,
  },
  split: {
    display: 'grid',
    gridTemplateColumns: '256px minmax(0, 1fr)',
    gap: '10px',
    height: '600px',
    alignItems: 'stretch',
  },
  paneCard: {
    height: '100%',
    minHeight: 0,
    display: 'flex',
    flexDirection: 'column',
    overflow: 'hidden',
  },
  sidebar: {
    display: 'flex',
    flexDirection: 'column',
    gap: '8px',
    height: '100%',
    minHeight: 0,
  },
  providerList: {
    display: 'flex',
    flexDirection: 'column',
    gap: '3px',
    flex: 1,
    minHeight: 0,
    overflowY: 'auto',
    paddingRight: '2px',
  },
  providerItem: {
    display: 'flex',
    alignItems: 'center',
    gap: '8px',
    width: '100%',
    padding: '6px 8px',
    borderRadius: '8px',
    border: '1px solid transparent',
    backgroundColor: 'transparent',
    color: 'inherit',
    textAlign: 'left',
    cursor: 'pointer',
    fontFamily: 'inherit',
    flexShrink: 0,
    transition: 'background-color 0.12s ease, border-color 0.12s ease',
  },
  providerItemActive: {
    backgroundColor: 'var(--studio-card-subtle)',
    border: '1px solid var(--studio-border-strong, var(--studio-border))',
  },
  dot: {
    width: '7px',
    height: '7px',
    borderRadius: '50%',
    flexShrink: 0,
  },
  detailWrap: {
    display: 'flex',
    flexDirection: 'column',
    gap: '10px',
    height: '100%',
    minHeight: 0,
    overflow: 'hidden',
  },
  credGrid: {
    display: 'grid',
    gridTemplateColumns: 'minmax(0, 1.15fr) minmax(0, 1fr)',
    gap: '10px',
    flexShrink: 0,
  },
  fieldCol: {
    display: 'flex',
    flexDirection: 'column',
    gap: '4px',
    minWidth: 0,
  },
  fieldHead: {
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: '6px',
    fontSize: '12px',
  },
  modelSection: {
    display: 'flex',
    flexDirection: 'column',
    gap: '8px',
    paddingTop: '10px',
    borderTop: '1px solid var(--studio-border)',
    flex: 1,
    minHeight: 0,
    overflow: 'hidden',
  },
  modelList: {
    display: 'flex',
    flexDirection: 'column',
    gap: '5px',
    flex: 1,
    minHeight: 0,
    overflowY: 'auto',
    paddingRight: '2px',
  },
  modelRow: {
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: '10px',
    padding: '7px 10px',
    borderRadius: '8px',
    border: '1px solid var(--studio-border)',
    backgroundColor: 'var(--studio-card-subtle)',
    cursor: 'pointer',
    flexShrink: 0,
    transition: 'border-color 0.12s ease, background-color 0.12s ease',
  },
  modelRowActive: {
    border: '1px solid var(--studio-accent, var(--studio-border-strong))',
    boxShadow: 'inset 3px 0 0 var(--studio-accent, #d4a72c)',
  },
  toastFloat: {
    position: 'fixed',
    right: '24px',
    bottom: '24px',
    zIndex: 999,
    display: 'flex',
    alignItems: 'center',
    gap: '8px',
    padding: '8px 12px',
    borderRadius: '10px',
    backgroundColor: 'var(--studio-card-bg)',
    border: '1px solid var(--studio-border-strong, var(--studio-border))',
    boxShadow: '0 8px 24px rgba(0, 0, 0, 0.22)',
    maxWidth: '460px',
  },
});

type CapFilter = 'all' | 'reasoning' | 'vision' | 'custom';

function formatCtx(ctx?: number | null): string {
  if (!ctx || ctx <= 0) return '';
  if (ctx >= 1_000_000) return `${(ctx / 1_000_000).toFixed(ctx % 1_000_000 === 0 ? 0 : 1)}M`;
  if (ctx >= 1000) return `${Math.round(ctx / 1000)}K`;
  return String(ctx);
}

function formatPrice(inp?: number | null, out?: number | null): string {
  if (inp == null && out == null) return '';
  const i = inp != null ? `$${inp}` : '-';
  const o = out != null ? `$${out}` : '-';
  return `${i} / ${o}`;
}

function roleKey(provider: string, model: string): string {
  return provider && model ? `${provider}::${model}` : '';
}

function parseRoleKey(val: string): { provider: string; model: string } {
  const idx = val.indexOf('::');
  if (idx <= 0) return { provider: '', model: '' };
  return { provider: val.slice(0, idx), model: val.slice(idx + 2) };
}

export function AiAssistantSettingsCard() {
  const styles = useStyles();
  const { t } = useTranslation();

  const [catalog, setCatalog] = useState<AiCatalogState | null>(null);
  const [loading, setLoading] = useState(true);
  const [selectedId, setSelectedId] = useState<string>('deepseek');
  const [providerQuery, setProviderQuery] = useState('');
  const [providerFilter, setProviderFilter] = useState<'all' | 'configured'>('all');
  const [modelQuery, setModelQuery] = useState('');
  const [capFilter, setCapFilter] = useState<CapFilter>('all');

  // Selected provider drafts
  const [draftName, setDraftName] = useState('');
  const [draftProtocol, setDraftProtocol] = useState('openai-completions');
  const [draftBaseUrl, setDraftBaseUrl] = useState('');
  const [draftApiKey, setDraftApiKey] = useState('');
  const [showKey, setShowKey] = useState(false);
  const [headersOpen, setHeadersOpen] = useState(false);
  const [draftHeadersText, setDraftHeadersText] = useState('');

  // Inline create forms
  const [addingProvider, setAddingProvider] = useState(false);
  const [newProvId, setNewProvId] = useState('');
  const [newProvName, setNewProvName] = useState('');
  const [newProvUrl, setNewProvUrl] = useState('');
  const [newProvProto, setNewProvProto] = useState('openai-completions');
  const [addingModel, setAddingModel] = useState(false);
  const [newModelId, setNewModelId] = useState('');
  const [newModelName, setNewModelName] = useState('');

  // Async action states
  const [saving, setSaving] = useState(false);
  const [usageSummary, setUsageSummary] = useState<AiUsageSummary | null>(null);
  const [resettingUsage, setResettingUsage] = useState(false);
  const [dsBalance, setDsBalance] = useState<DeepSeekBalanceResult | null>(null);
  const [loadingDsBalance, setLoadingDsBalance] = useState(false);
  const [testingModelKey, setTestingModelKey] = useState<string | null>(null);
  const [modelPingMap, setModelPingMap] = useState<Record<string, { ok: boolean; ms: number; err?: string }>>({});
  const [syncingDev, setSyncingDev] = useState(false);
  const [fetchingModels, setFetchingModels] = useState(false);
  const [importingOmp, setImportingOmp] = useState(false);
  const [toast, setToast] = useState<{ tone: 'success' | 'warning' | 'error' | 'info'; text: string } | null>(null);
  const toastTimer = useRef<number | null>(null);

  const showToast = (tone: 'success' | 'warning' | 'error' | 'info', text: string) => {
    setToast({ tone, text });
    if (toastTimer.current) window.clearTimeout(toastTimer.current);
    toastTimer.current = window.setTimeout(() => setToast(null), 4500);
  };

  useEffect(() => {
    return () => {
      if (toastTimer.current) window.clearTimeout(toastTimer.current);
    };
  }, []);

  const loadCatalog = async () => {
    setLoading(true);
    try {
      const state = await call('ai.catalog');
      setCatalog(state);
      if (state.roles?.default?.provider) {
        setSelectedId((cur) =>
          state.providers.some((p) => p.id === cur) ? cur : state.roles.default.provider,
        );
      }
    } finally {
      setLoading(false);
    }
  };

  const loadUsage = async () => {
    try {
      const summary = await call('ai.usage');
      setUsageSummary(summary);
    } catch {
      // Ignore usage load failure cleanly.
    }
  };

  const handleResetUsage = async () => {
    setResettingUsage(true);
    try {
      const summary = await call('ai.resetUsage');
      setUsageSummary(summary);
      showToast('success', t('ai.settings.usageResetOk', '已重置本地 AI 用量与费用统计'));
    } finally {
      setResettingUsage(false);
    }
  };

  const refreshDeepSeekBalance = async (silent = false) => {
    setLoadingDsBalance(true);
    try {
      const res = await call('ai.deepseekBalance', {});
      setDsBalance(res);
      if (!silent && !res.ok && res.error) {
        showToast('warning', res.error);
      }
    } catch (err) {
      if (!silent) showToast('error', String(err));
    } finally {
      setLoadingDsBalance(false);
    }
  };

  useEffect(() => {
    void loadCatalog();
    void loadUsage();
  }, []);

  const selectedProvider: AiCatalogProvider | undefined = useMemo(
    () => catalog?.providers.find((p) => p.id === selectedId) || catalog?.providers[0],
    [catalog, selectedId],
  );

  useEffect(() => {
    if (!selectedProvider) return;
    setDraftName(selectedProvider.name);
    setDraftProtocol(selectedProvider.protocol);
    setDraftBaseUrl(selectedProvider.baseUrl);
    setDraftApiKey('');
    setShowKey(false);
    setHeadersOpen(false);
    if (selectedProvider.id === 'deepseek' && selectedProvider.configured) {
      void refreshDeepSeekBalance(true);
    }
    setAddingModel(false);
    setCapFilter('all');
    const headerLines = Object.entries(selectedProvider.headers || {})
      .map(([k, v]) => `${k}: ${v}`)
      .join('\n');
    setDraftHeadersText(headerLines);
  }, [selectedProvider?.id, selectedProvider?.baseUrl, selectedProvider?.protocol]);

  // Sort configured providers first so ready ones are always effortless to reach.
  const filteredProviders = useMemo(() => {
    const q = providerQuery.trim().toLowerCase();
    const list = (catalog?.providers || []).filter((p) => {
      if (providerFilter === 'configured' && !p.configured) return false;
      if (!q) return true;
      return p.name.toLowerCase().includes(q) || p.id.toLowerCase().includes(q);
    });
    return [...list].sort((a, b) => {
      if (a.configured !== b.configured) return a.configured ? -1 : 1;
      return 0;
    });
  }, [catalog, providerQuery, providerFilter]);

  const filteredModels = useMemo(() => {
    const q = modelQuery.trim().toLowerCase();
    return (selectedProvider?.models || []).filter((m) => {
      if (capFilter === 'reasoning' && !m.reasoning) return false;
      if (capFilter === 'vision' && !m.vision) return false;
      if (capFilter === 'custom' && m.source !== 'custom' && m.source !== 'omp' && m.source !== 'remote') return false;
      if (!q) return true;
      return m.id.toLowerCase().includes(q) || m.name.toLowerCase().includes(q);
    });
  }, [selectedProvider, modelQuery, capFilter]);

  // Build interactive role dropdown options from all configured providers (+ current role fallback).
  const roleSelectOptions = useMemo(() => {
    if (!catalog) return [];
    const seen = new Set<string>();
    const opts: Array<{ value: string; label: string }> = [];
    const pushModel = (p: AiCatalogProvider, m: AiModelRecord) => {
      const k = roleKey(p.id, m.id);
      if (seen.has(k)) return;
      seen.add(k);
      const labelName = m.name && m.name !== m.id ? `${m.name} (${m.id})` : m.id;
      opts.push({ value: k, label: `${p.name} · ${labelName}` });
    };
    const configured = catalog.providers.filter((p) => p.configured);
    const pool = configured.length > 0 ? configured : catalog.providers.slice(0, 4);
    for (const p of pool) {
      for (const m of p.models.slice(0, 25)) {
        pushModel(p, m);
      }
    }
    // Guarantee currently assigned roles remain selectable even if their provider isn't configured yet.
    for (const r of [catalog.roles.default, catalog.roles.fast]) {
      if (r.provider && r.model) {
        const k = roleKey(r.provider, r.model);
        if (!seen.has(k)) {
          seen.add(k);
          opts.unshift({ value: k, label: `${r.provider} · ${r.model}` });
        }
      }
    }
    return opts;
  }, [catalog]);

  const parseHeaders = (): Record<string, string> => {
    const out: Record<string, string> = {};
    for (const raw of draftHeadersText.split('\n')) {
      const idx = raw.indexOf(':');
      if (idx <= 0) continue;
      const k = raw.slice(0, idx).trim();
      const v = raw.slice(idx + 1).trim();
      if (k && v) out[k] = v;
    }
    return out;
  };

  const persistProvider = async (opts?: { clearKey?: boolean; silent?: boolean; protocolOverride?: string }) => {
    if (!selectedProvider) return;
    const clearKey = Boolean(opts?.clearKey);
    const proto = opts?.protocolOverride || draftProtocol;
    setSaving(true);
    try {
      const res = await call('ai.saveProvider', {
        id: selectedProvider.id,
        name: selectedProvider.isCustom ? draftName.trim() || selectedProvider.id : undefined,
        protocol: proto,
        baseUrl: draftBaseUrl.trim(),
        headers: parseHeaders(),
        apiKey: clearKey ? undefined : draftApiKey.trim() || undefined,
        clearApiKey: clearKey,
        isCustom: selectedProvider.isCustom,
      });
      setCatalog(res.catalog);
      setDraftApiKey('');
      if (selectedProvider.id === 'deepseek') {
        if (clearKey) setDsBalance(null);
        else void refreshDeepSeekBalance(true);
      }
      if (!opts?.silent) {
        showToast(
          'success',
          clearKey
            ? t('ai.settings.keyCleared', '已从系统凭据库清除 API Key')
            : t('ai.settings.providerSaved', '已保存 {{name}} 配置（{{backend}}）', {
                name: selectedProvider.name,
                backend: res.catalog.keyring.backendName,
              }),
        );
      }
    } catch (err) {
      showToast('error', String(err));
    } finally {
      setSaving(false);
    }
  };

  const handleBaseUrlBlur = () => {
    if (!selectedProvider) return;
    if (draftBaseUrl.trim() !== selectedProvider.baseUrl.trim()) {
      void persistProvider({ silent: false });
    }
  };

  const handleCreateCustomProvider = async () => {
    const slug = newProvId
      .trim()
      .toLowerCase()
      .replace(/[^a-z0-9_-]/g, '-');
    if (!slug || !newProvUrl.trim()) return;
    setSaving(true);
    try {
      const res = await call('ai.saveProvider', {
        id: slug,
        name: newProvName.trim() || slug,
        protocol: newProvProto,
        baseUrl: newProvUrl.trim(),
        requiresApiKey: false,
        isCustom: true,
      });
      setCatalog(res.catalog);
      setSelectedId(slug);
      setAddingProvider(false);
      setNewProvId('');
      setNewProvName('');
      setNewProvUrl('');
      showToast('success', t('ai.settings.customAdded', '已添加自定义提供方 {{id}}', { id: slug }));
    } catch (err) {
      showToast('error', String(err));
    } finally {
      setSaving(false);
    }
  };

  const handleDeleteCustomProvider = async () => {
    if (!selectedProvider?.isCustom) return;
    setSaving(true);
    try {
      const res = await call('ai.deleteProvider', { id: selectedProvider.id });
      setCatalog(res.catalog);
      setSelectedId('deepseek');
      showToast('info', t('ai.settings.customDeleted', '已删除自定义提供方并清除密钥'));
    } finally {
      setSaving(false);
    }
  };

  const handleAssignRole = async (role: 'default' | 'fast', providerId: string, modelId: string) => {
    try {
      const targetProv = catalog?.providers.find((p) => p.id === providerId);
      const targetModel = targetProv?.models.find((m) => m.id === modelId);
      const defaultEffort: AiThinkingLevel = targetModel?.thinking?.default ?? '';
      const roleEntry = { provider: providerId, model: modelId, effort: defaultEffort };
      const res = await call('ai.saveRoles', {
        roles: role === 'default' ? { default: roleEntry } : { fast: roleEntry },
        ...(role === 'default' ? { reasoningEffort: defaultEffort } : {}),
      });
      setCatalog(res.catalog);
    } catch (err) {
      showToast('error', String(err));
    }
  };

  const handleEffortChange = async (effort: AiThinkingLevel) => {
    try {
      const res = await call('ai.saveRoles', { reasoningEffort: effort });
      setCatalog(res.catalog);
    } catch (err) {
      showToast('error', String(err));
    }
  };

  const handlePingModel = async (providerId: string, modelId: string, saveIfNewKey = false) => {
    const k = roleKey(providerId, modelId);
    setTestingModelKey(k);
    try {
      const isCurrentSelected = selectedProvider?.id === providerId;
      const res = await call('ai.testConnection', {
        provider: providerId,
        model: modelId,
        baseUrl: isCurrentSelected ? draftBaseUrl.trim() || undefined : undefined,
        protocol: isCurrentSelected ? draftProtocol : undefined,
        apiKey: isCurrentSelected ? draftApiKey.trim() || undefined : undefined,
        headers: isCurrentSelected ? parseHeaders() : undefined,
      });
      setModelPingMap((prev) => ({
        ...prev,
        [k]: { ok: res.ok, ms: res.latencyMs, err: res.error },
      }));
      if (res.ok) {
        if (saveIfNewKey && isCurrentSelected && draftApiKey.trim()) {
          await persistProvider({ silent: true });
        }
        showToast(
          'success',
          `${providerId}/${modelId} · ${t('ai.settings.testOk', '连接成功 · {{ms}}ms', { ms: res.latencyMs })}`,
        );
      } else {
        showToast('error', `${providerId}/${modelId}: ${res.error}`);
      }
    } catch (err) {
      setModelPingMap((prev) => ({
        ...prev,
        [k]: { ok: false, ms: 0, err: String(err) },
      }));
      showToast('error', String(err));
    } finally {
      setTestingModelKey(null);
    }
  };

  const handleSyncModelsDev = async () => {
    setSyncingDev(true);
    try {
      const res = await call('ai.syncModelsDev');
      setCatalog(res.catalog);
      showToast(
        res.ok ? 'success' : 'error',
        res.ok
          ? t('ai.settings.syncOk', '已同步 models.dev：{{providers}} 家提供方 · {{models}} 个模型 ({{ms}}ms)', {
              providers: res.providerCount,
              models: res.modelCount,
              ms: res.latencyMs,
            })
          : res.error,
      );
    } finally {
      setSyncingDev(false);
    }
  };

  const handleImportOmp = async () => {
    setImportingOmp(true);
    try {
      const res = await call('ai.importOmp');
      setCatalog(res.catalog);
      if (res.ok) {
        const parts: string[] = [];
        if (res.importedProviders.length > 0) parts.push(`${res.importedProviders.length} 提供方 / ${res.importedModels} 模型`);
        if (res.detectedEnvs.length > 0) parts.push(`${res.detectedEnvs.length} 环境变量`);
        if (res.importedRole) parts.push(`默认 ${res.importedRole}`);
        showToast(
          parts.length > 0 ? 'success' : 'info',
          parts.length > 0
            ? `omp 导入完成：${parts.join(' · ')}`
            : t('ai.settings.ompNothing', '未在 ~/.omp/agent/ 找到 models.yml 且未检测到已知环境变量'),
        );
      } else {
        showToast('error', res.error);
      }
    } finally {
      setImportingOmp(false);
    }
  };

  const handleFetchRemoteModels = async () => {
    if (!selectedProvider) return;
    setFetchingModels(true);
    try {
      const res = await call('ai.fetchModels', {
        id: selectedProvider.id,
        baseUrl: draftBaseUrl.trim() || undefined,
        protocol: draftProtocol,
        apiKey: draftApiKey.trim() || undefined,
        headers: parseHeaders(),
      });
      setCatalog(res.catalog);
      showToast(
        res.ok ? 'success' : 'error',
        res.ok
          ? t('ai.settings.fetchModelsOk', '从远端 /models 拉取到 {{count}} 个模型', { count: res.count })
          : res.error,
      );
    } finally {
      setFetchingModels(false);
    }
  };

  const handleAddManualModel = async () => {
    if (!selectedProvider || !newModelId.trim()) return;
    const existingCustom: AiModelRecord[] = selectedProvider.models.filter((m) => m.source === 'custom');
    const nextCustom: AiModelRecord[] = [
      ...existingCustom,
      {
        id: newModelId.trim(),
        name: newModelName.trim() || newModelId.trim(),
        toolCall: true,
        source: 'custom',
      },
    ];
    const res = await call('ai.saveProvider', {
      id: selectedProvider.id,
      customModels: nextCustom,
    });
    setCatalog(res.catalog);
    setNewModelId('');
    setNewModelName('');
    setAddingModel(false);
    showToast('success', `${selectedProvider.name}: +${newModelId.trim()}`);
  };

  if (loading || !catalog) {
    return (
      <StudioCard padding="24px">
        <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
          <Spinner size="tiny" />
          <Text size={300}>{t('ai.settings.loadingCatalog', '正在加载模型目录与系统凭据库…')}</Text>
        </div>
      </StudioCard>
    );
  }

  const defRole = catalog.roles.default;
  const fastRole = catalog.roles.fast;
  const defProvider = catalog.providers.find((p) => p.id === defRole.provider);
  const defModel = defProvider?.models.find((m) => m.id === defRole.model);
  const defThinking = defModel?.thinking ?? {
    mode: 'none' as const,
    options: [] as AiThinkingLevel[],
    default: '' as AiThinkingLevel,
  };
  const activeEffort: AiThinkingLevel = defThinking.options.includes(
    (defRole.effort || catalog.reasoningEffort) as AiThinkingLevel,
  )
    ? ((defRole.effort || catalog.reasoningEffort) as AiThinkingLevel)
    : defThinking.default;

  const labelEffort = (lvl: AiThinkingLevel): string => {
    if (lvl === 'off') return t('ai.settings.effortOff', '关闭');
    if (lvl === 'on') return t('ai.settings.effortOn', '开启思考');
    return lvl;
  };

  const defKey = roleKey(defRole.provider, defRole.model);
  const fastKey = roleKey(fastRole.provider, fastRole.model);

  return (
    <div className={styles.root}>
      {/* Compact Header + Interactive Role & Reasoning Bar (zero height jump) */}
      <StudioCard padding="12px 14px">
        <div className={styles.topCard}>
          <div className={styles.topRow}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
              {defProvider ? (
                <AiProviderIcon icon={defProvider.icon} name={defProvider.name} size={20} />
              ) : null}
              <Text weight="semibold" size={400}>
                {t('ai.settings.title', 'AI 模型与凭据工作台')}
              </Text>
              <StatusPill tone={catalog.keyring.isOsNative ? 'success' : 'info'}>
                🔒 {catalog.keyring.backendName}
              </StatusPill>
              <Text size={100} style={{ color: 'var(--studio-text-muted)' }}>
                {catalog.genaiPricesCount} catalog
              </Text>
            </div>

            <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
              <Button
                size="small"
                appearance="subtle"
                icon={syncingDev ? <Spinner size="tiny" /> : <RefreshIcon size={12} />}
                disabled={syncingDev}
                onClick={() => void handleSyncModelsDev()}
              >
                {t('ai.settings.syncModelsDev', '同步 models.dev')}
              </Button>
              <Button
                size="small"
                appearance="subtle"
                disabled={importingOmp}
                onClick={() => void handleImportOmp()}
              >
                {importingOmp ? t('ai.settings.importing', '导入中…') : t('ai.settings.importOmp', '导入 ~/.omp')}
              </Button>
              <Button
                size="small"
                appearance="primary"
                disabled={testingModelKey !== null || !defKey}
                onClick={() => void handlePingModel(defRole.provider, defRole.model)}
              >
                {testingModelKey === defKey
                  ? t('ai.settings.testing', '测试中…')
                  : t('ai.settings.testActive', '测试默认模型')}
              </Button>
            </div>
          </div>

          {/* Interactive Role Selectors + Adaptive Per-Model Reasoning Control */}
          <div className={styles.roleBar}>
            <div className={styles.roleCell}>
              <span className={styles.roleLabel}>{t('ai.settings.roleDefault', '默认诊断')}</span>
              <div style={{ flex: 1, minWidth: 0 }}>
                <StudioSelect
                  value={defKey}
                  onChange={(val) => {
                    const parsed = parseRoleKey(val);
                    if (parsed.provider && parsed.model) {
                      void handleAssignRole('default', parsed.provider, parsed.model);
                    }
                  }}
                  options={roleSelectOptions}
                />
              </div>
            </div>

            <div className={styles.roleCell}>
              <span className={styles.roleLabel}>{t('ai.settings.reasoningEffort', '推理')}</span>
              {defThinking.mode === 'none' || defThinking.options.length === 0 ? (
                <StatusPill tone="neutral">
                  {t('ai.settings.thinkingNone', '无档位')}
                </StatusPill>
              ) : defThinking.mode === 'always_on' ? (
                <StatusPill tone="accent">
                  {t('ai.settings.thinkingAlwaysOn', '固定深度推理')}
                </StatusPill>
              ) : (
                <div className="studio-seg-group">
                  {defThinking.options.map((lvl) => (
                    <button
                      key={lvl}
                      type="button"
                      className={
                        activeEffort === lvl
                          ? 'studio-seg-btn studio-seg-btn-active'
                          : 'studio-seg-btn'
                      }
                      style={{ padding: '3px 8px', fontSize: 11.5 }}
                      onClick={() => void handleEffortChange(lvl)}
                    >
                      {labelEffort(lvl)}
                    </button>
                  ))}
                </div>
              )}
            </div>

            <div className={styles.roleCell}>
              <span className={styles.roleLabel}>{t('ai.settings.roleFast', '快速模型')}</span>
              <div style={{ flex: 1, minWidth: 0 }}>
                <StudioSelect
                  value={fastKey}
                  onChange={(val) => {
                    if (!val) {
                      void handleAssignRole('fast', '', '');
                      return;
                    }
                    const parsed = parseRoleKey(val);
                    if (parsed.provider && parsed.model) {
                      void handleAssignRole('fast', parsed.provider, parsed.model);
                    }
                  }}
                  options={[
                    { value: '', label: t('ai.settings.followDefault', '跟随默认模型') },
                    ...roleSelectOptions,
                  ]}
                />
              </div>
            </div>
          </div>

          {/* Local Usage & Cost Estimation Strip */}
          {usageSummary ? (
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                gap: 10,
                flexWrap: 'wrap',
                padding: '7px 10px',
                borderRadius: 8,
                backgroundColor: 'var(--studio-card-subtle)',
                border: '1px solid var(--studio-border)',
                fontSize: 12,
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
                <Text weight="semibold" size={200}>
                  {t('ai.settings.usageTitle', '本地用量与计费估算')}
                </Text>
                <span style={{ color: 'var(--studio-text-muted)' }}>
                  {t('ai.settings.usageSummaryLine', '诊断 {{runs}} 次 · 请求 {{reqs}} 次 · 输入 {{in}} / 输出 {{out}} (合计 {{total}} tokens)', {
                    runs: usageSummary.runs,
                    reqs: usageSummary.requests,
                    in: usageSummary.inputTokens.toLocaleString(),
                    out: usageSummary.outputTokens.toLocaleString(),
                    total: usageSummary.totalTokens.toLocaleString(),
                  })}
                </span>
                <StatusPill tone={usageSummary.costUsd > 0 ? 'info' : 'neutral'}>
                  {`≈ $${usageSummary.costUsd.toFixed(4)} (¥${usageSummary.costCny.toFixed(3)})`}
                </StatusPill>
                {usageSummary.byModel.slice(0, 3).map((m) => (
                  <StatusPill key={`${m.provider}::${m.model}`} tone="neutral">
                    {`${m.model || m.provider}: ${formatCtx(m.totalTokens) || m.totalTokens} · ¥${m.costCny.toFixed(3)}`}
                  </StatusPill>
                ))}
              </div>
              <div style={{ display: 'flex', alignItems: 'center', gap: 4, flexShrink: 0 }}>
                <Button size="small" appearance="subtle" onClick={() => void loadUsage()}>
                  {t('common.refresh', '刷新')}
                </Button>
                {usageSummary.runs > 0 ? (
                  <Button
                    size="small"
                    appearance="subtle"
                    disabled={resettingUsage}
                    onClick={() => void handleResetUsage()}
                  >
                    {t('ai.settings.resetUsage', '重置统计')}
                  </Button>
                ) : null}
              </div>
            </div>
          ) : null}
        </div>
      </StudioCard>

      {/* Main 2-Column Strictly Fixed-Height Workbench */}
      <div className={styles.split}>
        {/* Left Fixed-Height Provider Directory */}
        <StudioCard padding="10px" className={styles.paneCard}>
          <div className={styles.sidebar}>
            <Input
              size="small"
              contentBefore={<SearchIcon size={12} />}
              contentAfter={
                providerQuery ? (
                  <Button
                    size="small"
                    appearance="transparent"
                    icon={<CloseIcon size={11} />}
                    onClick={() => setProviderQuery('')}
                  />
                ) : undefined
              }
              value={providerQuery}
              placeholder={t('ai.settings.searchProviders', '搜索提供方…')}
              onChange={(_e, d) => setProviderQuery(d.value)}
            />
            <div className="studio-seg-group" style={{ width: '100%', flexShrink: 0, display: 'flex' }}>
              <button
                type="button"
                className={providerFilter === 'all' ? 'studio-seg-btn studio-seg-btn-active' : 'studio-seg-btn'}
                style={{
                  flex: 1,
                  fontSize: 11.5,
                  padding: '4px 6px',
                  display: 'inline-flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                  textAlign: 'center',
                }}
                onClick={() => setProviderFilter('all')}
              >
                {t('ai.settings.filterAll', '全部 ({{n}})', { n: catalog.providers.length })}
              </button>
              <button
                type="button"
                className={providerFilter === 'configured' ? 'studio-seg-btn studio-seg-btn-active' : 'studio-seg-btn'}
                style={{
                  flex: 1,
                  fontSize: 11.5,
                  padding: '4px 6px',
                  display: 'inline-flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                  textAlign: 'center',
                }}
                onClick={() => setProviderFilter('configured')}
              >
                {t('ai.settings.filterConfigured', '已配置 ({{n}})', {
                  n: catalog.providers.filter((p) => p.configured).length,
                })}
              </button>
            </div>

            <div className={styles.providerList}>
              {filteredProviders.map((prov) => {
                const active = !addingProvider && selectedProvider?.id === prov.id;
                return (
                  <button
                    key={prov.id}
                    type="button"
                    className={`${styles.providerItem} ${active ? styles.providerItemActive : ''}`}
                    onClick={() => {
                      setAddingProvider(false);
                      setSelectedId(prov.id);
                    }}
                  >
                    <AiProviderIcon icon={prov.icon} name={prov.name} size={18} />
                    <div style={{ flex: 1, minWidth: 0 }}>
                      <div
                        style={{
                          fontSize: 12.5,
                          fontWeight: active ? 600 : 500,
                          overflow: 'hidden',
                          textOverflow: 'ellipsis',
                          whiteSpace: 'nowrap',
                        }}
                      >
                        {prov.name}
                      </div>
                      <div style={{ fontSize: 10.5, color: 'var(--studio-text-muted)', display: 'flex', gap: 4 }}>
                        <span>{prov.modelCount}</span>
                        {prov.apiKeySource === 'env' ? <span>· ENV</span> : null}
                        {prov.isCustom ? <span>· Custom</span> : null}
                      </div>
                    </div>
                    <span
                      className={styles.dot}
                      style={{
                        backgroundColor: prov.configured
                          ? 'var(--studio-success, #22c55e)'
                          : 'var(--studio-border-strong, rgba(128,128,128,0.35))',
                      }}
                    />
                  </button>
                );
              })}
            </div>

            <Button
              size="small"
              appearance="secondary"
              style={{ flexShrink: 0 }}
              icon={<PlusIcon size={12} />}
              onClick={() => setAddingProvider(true)}
            >
              {t('ai.settings.addCustomProvider', '添加自定义提供方 / 中转站')}
            </Button>
          </div>
        </StudioCard>

        {/* Right Fixed-Height Provider Detail + Rich Model List */}
        <StudioCard padding="12px 14px" className={styles.paneCard}>
          {addingProvider ? (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 12, overflowY: 'auto' }}>
              <Text size={400} weight="semibold">
                {t('ai.settings.newCustomTitle', '新增自定义提供方 / API 网关')}
              </Text>
              <div className={styles.credGrid}>
                <div className={styles.fieldCol}>
                  <span className={styles.fieldHead}>{t('ai.settings.customId', '唯一 ID（英文/数字）')}</span>
                  <Input size="small" value={newProvId} placeholder="my-gateway" onChange={(_e, d) => setNewProvId(d.value)} />
                </div>
                <div className={styles.fieldCol}>
                  <span className={styles.fieldHead}>{t('ai.settings.customName', '显示名称')}</span>
                  <Input size="small" value={newProvName} placeholder="My OpenAI Relay" onChange={(_e, d) => setNewProvName(d.value)} />
                </div>
              </div>
              <div className={styles.credGrid}>
                <div className={styles.fieldCol}>
                  <span className={styles.fieldHead}>{t('ai.settings.baseUrl', 'API Base URL')}</span>
                  <Input size="small" value={newProvUrl} placeholder="https://api.example.com/v1" onChange={(_e, d) => setNewProvUrl(d.value)} />
                </div>
                <div className={styles.fieldCol}>
                  <span className={styles.fieldHead}>{t('ai.settings.protocol', '接口协议')}</span>
                  <StudioSelect
                    value={newProvProto}
                    onChange={setNewProvProto}
                    options={[
                      { value: 'openai-completions', label: 'OpenAI Completions' },
                      { value: 'anthropic-messages', label: 'Anthropic Messages' },
                      { value: 'google-generative-ai', label: 'Google Gemini' },
                      { value: 'deepseek', label: 'DeepSeek Native' },
                    ]}
                  />
                </div>
              </div>
              <div style={{ display: 'flex', gap: 8 }}>
                <Button
                  size="small"
                  appearance="primary"
                  disabled={saving || !newProvId.trim() || !newProvUrl.trim()}
                  onClick={() => void handleCreateCustomProvider()}
                >
                  {t('ai.settings.createProvider', '创建提供方')}
                </Button>
                <Button size="small" appearance="subtle" onClick={() => setAddingProvider(false)}>
                  {t('common.cancel', '取消')}
                </Button>
              </div>
            </div>
          ) : selectedProvider ? (
            <div className={styles.detailWrap}>
              {/* Compact Provider Header */}
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexShrink: 0 }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
                  <AiProviderIcon icon={selectedProvider.icon} name={selectedProvider.name} size={22} />
                  <Text size={400} weight="semibold" style={{ whiteSpace: 'nowrap' }}>
                    {selectedProvider.name}
                  </Text>
                  <StatusPill tone="neutral">{selectedProvider.protocol}</StatusPill>
                  {selectedProvider.envVar ? (
                    <Text size={100} style={{ color: 'var(--studio-text-muted)', fontFamily: 'Consolas, monospace' }}>
                      ${selectedProvider.envVar}
                    </Text>
                  ) : null}
                </div>
                <div style={{ display: 'flex', alignItems: 'center', gap: 4, flexShrink: 0 }}>
                  <Button size="small" appearance="subtle" onClick={() => setHeadersOpen((v) => !v)}>
                    {headersOpen ? t('ai.settings.hideAdvanced', '收起高级') : t('ai.settings.showAdvanced', '协议/Headers')}
                  </Button>
                  {selectedProvider.docsUrl ? (
                    <Button
                      size="small"
                      appearance="subtle"
                      icon={<ExternalLinkIcon size={12} />}
                      onClick={() => window.open(selectedProvider.docsUrl, '_blank')}
                    >
                      Docs
                    </Button>
                  ) : null}
                  {selectedProvider.isCustom ? (
                    <Button size="small" appearance="subtle" onClick={() => void handleDeleteCustomProvider()}>
                      {t('common.delete', '删除')}
                    </Button>
                  ) : null}
                </div>
              </div>

              {/* Ultra-Compact Credential & Base URL Row (Enter or blur saves directly) */}
              <div className={styles.credGrid}>
                <div className={styles.fieldCol}>
                  <div className={styles.fieldHead}>
                    <span style={{ fontWeight: 500 }}>{t('ai.settings.apiKey', 'API Key')}</span>
                    {selectedProvider.hasApiKey ? (
                      <span style={{ fontSize: 11, color: 'var(--studio-success, #22c55e)' }}>
                        🔒 {selectedProvider.apiKeyMasked} ({selectedProvider.apiKeyDetail || selectedProvider.apiKeySource})
                      </span>
                    ) : (
                      <span style={{ fontSize: 11, color: 'var(--studio-text-muted)' }}>
                        {selectedProvider.requiresApiKey
                          ? t('ai.settings.unconfigured', '未填写')
                          : t('ai.settings.apiKeyOptional', '可选')}
                      </span>
                    )}
                  </div>
                  <div style={{ display: 'flex', gap: 4 }}>
                    <Input
                      size="small"
                      style={{ flex: 1, minWidth: 0 }}
                      type={showKey ? 'text' : 'password'}
                      value={draftApiKey}
                      placeholder={
                        selectedProvider.hasApiKey
                          ? t('ai.settings.replaceKeyPlaceholder', '输入新 Key 替换，回车保存…')
                          : selectedProvider.envVar
                            ? `sk-... / $${selectedProvider.envVar}`
                            : 'sk-...'
                      }
                      onChange={(_e, d) => setDraftApiKey(d.value)}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' && draftApiKey.trim()) {
                          void persistProvider();
                        }
                      }}
                      contentAfter={
                        <button
                          type="button"
                          onClick={() => setShowKey((v) => !v)}
                          style={{
                            border: 'none',
                            background: 'transparent',
                            color: 'var(--studio-text-muted)',
                            cursor: 'pointer',
                            fontSize: 11,
                            padding: '0 2px',
                          }}
                        >
                          {showKey ? t('ai.settings.hide', '隐藏') : t('ai.settings.show', '显示')}
                        </button>
                      }
                    />
                    <Button
                      size="small"
                      appearance={draftApiKey.trim() ? 'primary' : 'secondary'}
                      disabled={saving || !draftApiKey.trim()}
                      onClick={() => void persistProvider()}
                    >
                      {t('common.save', '保存')}
                    </Button>
                    {selectedProvider.apiKeySource === 'keyring' || selectedProvider.apiKeySource === 'vault' ? (
                      <Button
                        size="small"
                        appearance="subtle"
                        disabled={saving}
                        onClick={() => void persistProvider({ clearKey: true })}
                      >
                        {t('ai.settings.clearKey', '清除')}
                      </Button>
                    ) : null}
                  </div>
                </div>

                <div className={styles.fieldCol}>
                  <div className={styles.fieldHead}>
                    <span style={{ fontWeight: 500 }}>{t('ai.settings.baseUrl', 'API Base URL')}</span>
                    <span style={{ fontSize: 11, color: 'var(--studio-text-muted)' }}>
                      {t('ai.settings.autoSaveHint', '回车或失焦自动保存')}
                    </span>
                  </div>
                  <div style={{ display: 'flex', gap: 4 }}>
                    <Input
                      size="small"
                      style={{ flex: 1, minWidth: 0 }}
                      value={draftBaseUrl}
                      placeholder={selectedProvider.defaultBaseUrl || 'https://api.example.com/v1'}
                      onChange={(_e, d) => setDraftBaseUrl(d.value)}
                      onBlur={handleBaseUrlBlur}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter') handleBaseUrlBlur();
                      }}
                    />
                    <Button
                      size="small"
                      appearance="secondary"
                      disabled={testingModelKey !== null}
                      onClick={() => {
                        const targetM =
                          defRole.provider === selectedProvider.id
                            ? defRole.model
                            : selectedProvider.defaultModel || selectedProvider.models[0]?.id || '';
                        if (targetM) void handlePingModel(selectedProvider.id, targetM, true);
                      }}
                    >
                      {t('ai.settings.testBtn', '检测')}
                    </Button>
                  </div>
                </div>
              </div>

              {/* DeepSeek Official Account Balance & Console Quick Actions */}
              {selectedProvider.id === 'deepseek' ? (
                <div
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    gap: 8,
                    flexWrap: 'wrap',
                    padding: '7px 10px',
                    borderRadius: 8,
                    backgroundColor: 'var(--studio-card-subtle)',
                    border: '1px solid var(--studio-border)',
                    fontSize: 12,
                    flexShrink: 0,
                  }}
                >
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                    <Text weight="semibold" size={200}>
                      {t('ai.settings.deepseekBalanceTitle', 'DeepSeek 官方账户余额')}
                    </Text>
                    {loadingDsBalance ? (
                      <Spinner size="extra-tiny" />
                    ) : !selectedProvider.configured ? (
                      <Text size={200} style={{ color: 'var(--studio-text-muted)' }}>
                        {t('ai.settings.deepseekNeedKey', '填写 API Key 后自动查询官方余额（DeepSeek 开放平台仅支持 API Key 鉴权）')}
                      </Text>
                    ) : dsBalance?.ok ? (
                      <>
                        <StatusPill tone={dsBalance.isAvailable ? 'success' : 'warning'}>
                          {dsBalance.isAvailable
                            ? t('ai.settings.deepseekAvailable', '余额可用')
                            : t('ai.settings.deepseekUnavailable', '余额不足')}
                        </StatusPill>
                        {dsBalance.balances.map((b, i) => (
                          <StatusPill key={i} tone="info">
                            {`${b.currency === 'CNY' ? '¥' : b.currency === 'USD' ? '$' : `${b.currency} `}${b.totalBalance}`}
                            {` (${t('ai.settings.deepseekTopUp', '充值')} ${b.toppedUpBalance} + ${t('ai.settings.deepseekGranted', '赠金')} ${b.grantedBalance})`}
                          </StatusPill>
                        ))}
                      </>
                    ) : dsBalance?.error ? (
                      <Text size={200} style={{ color: 'var(--studio-danger, #ef4444)' }}>
                        {dsBalance.error}
                      </Text>
                    ) : null}
                  </div>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 4, flexShrink: 0 }}>
                    {selectedProvider.configured ? (
                      <Button
                        size="small"
                        appearance="subtle"
                        icon={<RefreshIcon size={11} />}
                        disabled={loadingDsBalance}
                        onClick={() => void refreshDeepSeekBalance(false)}
                      >
                        {t('ai.settings.refreshBalance', '刷新余额')}
                      </Button>
                    ) : null}
                    <Button
                      size="small"
                      appearance="subtle"
                      icon={<ExternalLinkIcon size={11} />}
                      onClick={() => window.open('https://platform.deepseek.com/api_keys', '_blank')}
                    >
                      {t('ai.settings.deepseekKeysLink', '获取 Key')}
                    </Button>
                    <Button
                      size="small"
                      appearance="subtle"
                      icon={<ExternalLinkIcon size={11} />}
                      onClick={() => window.open('https://platform.deepseek.com/top_up', '_blank')}
                    >
                      {t('ai.settings.deepseekTopUpLink', '充值')}
                    </Button>
                  </div>
                </div>
              ) : null}

              {/* Collapsible Protocol & Custom Headers */}
              {headersOpen ? (
                <div
                  style={{
                    display: 'grid',
                    gridTemplateColumns: '190px 1fr auto',
                    gap: 8,
                    alignItems: 'end',
                    padding: 8,
                    borderRadius: 8,
                    backgroundColor: 'var(--studio-card-subtle)',
                    border: '1px solid var(--studio-border)',
                    flexShrink: 0,
                  }}
                >
                  <div className={styles.fieldCol}>
                    <span className={styles.fieldHead}>{t('ai.settings.protocol', '接口协议')}</span>
                    <StudioSelect
                      value={draftProtocol}
                      onChange={(nextProto) => {
                        setDraftProtocol(nextProto);
                        void persistProvider({ protocolOverride: nextProto });
                      }}
                      options={[
                        { value: 'deepseek', label: 'DeepSeek Native' },
                        { value: 'openai-completions', label: 'OpenAI Completions' },
                        { value: 'anthropic-messages', label: 'Anthropic Messages' },
                        { value: 'google-generative-ai', label: 'Google Gemini' },
                      ]}
                    />
                  </div>
                  <div className={styles.fieldCol}>
                    <span className={styles.fieldHead}>{t('ai.settings.customHeaders', '自定义 Headers (Key: Value)')}</span>
                    <textarea
                      rows={2}
                      value={draftHeadersText}
                      placeholder="HTTP-Referer: https://endfield.studio"
                      onChange={(e) => setDraftHeadersText(e.target.value)}
                      style={{
                        width: '100%',
                        resize: 'none',
                        padding: '4px 8px',
                        borderRadius: 6,
                        fontSize: 11.5,
                        fontFamily: 'Consolas, monospace',
                        backgroundColor: 'var(--studio-card-bg)',
                        color: 'inherit',
                        border: '1px solid var(--studio-border)',
                      }}
                    />
                  </div>
                  <Button size="small" appearance="primary" disabled={saving} onClick={() => void persistProvider()}>
                    {t('common.save', '保存')}
                  </Button>
                </div>
              ) : null}

              {/* Rich Model Directory (takes all remaining height cleanly) */}
              <div className={styles.modelSection}>
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 6, flexShrink: 0 }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                    <Text weight="semibold" size={300}>
                      {t('ai.settings.modelsTitle', '模型 ({{count}})', { count: filteredModels.length })}
                    </Text>
                    <div className="studio-seg-group">
                      {(
                        [
                          ['all', t('ai.settings.capAll', '全部')],
                          ['reasoning', t('ai.settings.capReasoning', '推理')],
                          ['vision', t('ai.settings.capVision', '视觉')],
                          ['custom', t('ai.settings.capCustom', '远端/自定义')],
                        ] as [CapFilter, string][]
                      ).map(([id, label]) => (
                        <button
                          key={id}
                          type="button"
                          className={capFilter === id ? 'studio-seg-btn studio-seg-btn-active' : 'studio-seg-btn'}
                          style={{ padding: '2px 7px', fontSize: 11 }}
                          onClick={() => setCapFilter(id)}
                        >
                          {label}
                        </button>
                      ))}
                    </div>
                  </div>

                  <div style={{ display: 'flex', alignItems: 'center', gap: 5, flexWrap: 'wrap' }}>
                    <Input
                      size="small"
                      style={{ width: 150 }}
                      contentBefore={<SearchIcon size={12} />}
                      value={modelQuery}
                      placeholder={t('ai.settings.searchModels', '筛选模型…')}
                      onChange={(_e, d) => setModelQuery(d.value)}
                    />
                    <Button
                      size="small"
                      appearance="secondary"
                      icon={fetchingModels ? <Spinner size="tiny" /> : <RefreshIcon size={12} />}
                      disabled={fetchingModels}
                      onClick={() => void handleFetchRemoteModels()}
                    >
                      {t('ai.settings.fetchModels', '拉取 /models')}
                    </Button>
                    <Button
                      size="small"
                      appearance="subtle"
                      icon={<PlusIcon size={12} />}
                      onClick={() => setAddingModel((v) => !v)}
                    >
                      {t('ai.settings.addModel', '添加')}
                    </Button>
                  </div>
                </div>

                {addingModel ? (
                  <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexShrink: 0 }}>
                    <Input
                      size="small"
                      style={{ flex: 1 }}
                      value={newModelId}
                      placeholder="model-id (e.g. deepseek-flash)"
                      onChange={(_e, d) => setNewModelId(d.value)}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' && newModelId.trim()) void handleAddManualModel();
                      }}
                    />
                    <Input
                      size="small"
                      style={{ flex: 1 }}
                      value={newModelName}
                      placeholder={t('ai.settings.modelDisplayName', '显示名（可选）')}
                      onChange={(_e, d) => setNewModelName(d.value)}
                    />
                    <Button size="small" appearance="primary" disabled={!newModelId.trim()} onClick={() => void handleAddManualModel()}>
                      {t('common.add', '添加')}
                    </Button>
                  </div>
                ) : null}

                <div className={styles.modelList}>
                  {filteredModels.length === 0 ? (
                    <Text size={200} style={{ color: 'var(--studio-text-muted)', padding: '16px 4px' }}>
                      {t('ai.settings.noModels', '暂无匹配模型，可点击「拉取 /models」或「同步 models.dev」。')}
                    </Text>
                  ) : (
                    filteredModels.slice(0, 100).map((m) => {
                      const mk = roleKey(selectedProvider.id, m.id);
                      const isDef = defKey === mk;
                      const isFast = fastKey === mk;
                      const ping = modelPingMap[mk];
                      const pinging = testingModelKey === mk;
                      const ctxStr = formatCtx(m.contextWindow);
                      const priceStr = formatPrice(m.inputCost, m.outputCost);
                      return (
                        <div
                          key={m.id}
                          className={`${styles.modelRow} ${isDef ? styles.modelRowActive : ''}`}
                          onClick={() => void handleAssignRole('default', selectedProvider.id, m.id)}
                          title={t('ai.settings.clickToDefault', '点击设为默认诊断模型')}
                        >
                          <div style={{ flex: 1, minWidth: 0 }}>
                            <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                              <Text weight="semibold" size={200}>
                                {m.name}
                              </Text>
                              <Text
                                size={100}
                                style={{ fontFamily: 'Consolas, monospace', color: 'var(--studio-text-muted)' }}
                              >
                                {m.id}
                              </Text>
                              {isDef ? <StatusPill tone="accent">{t('ai.settings.isDefault', '默认')}</StatusPill> : null}
                              {isFast ? <StatusPill tone="info">{t('ai.settings.isFast', '快速')}</StatusPill> : null}
                              {ping ? (
                                <StatusPill tone={ping.ok ? 'success' : 'error'}>
                                  {ping.ok ? `${ping.ms}ms` : 'ERR'}
                                </StatusPill>
                              ) : null}
                            </div>
                            <div style={{ display: 'flex', alignItems: 'center', gap: 5, flexWrap: 'wrap', marginTop: 3 }}>
                              {ctxStr ? <StatusPill tone="neutral">{ctxStr}</StatusPill> : null}
                              {m.thinking?.mode === 'toggle' ? (
                                <StatusPill tone="accent">{t('ai.settings.capToggleThink', '可切换思考')}</StatusPill>
                              ) : m.thinking?.mode === 'effort' ? (
                                <StatusPill tone="accent">
                                  {t('ai.settings.capEffort', '推理 {{n}}档', { n: m.thinking.options.length })}
                                </StatusPill>
                              ) : m.thinking?.mode === 'always_on' ? (
                                <StatusPill tone="accent">{t('ai.settings.capReasoning', '推理')}</StatusPill>
                              ) : null}
                              {m.toolCall ? <StatusPill tone="info">{t('ai.settings.capTools', '工具')}</StatusPill> : null}
                              {m.vision ? <StatusPill tone="success">{t('ai.settings.capVision', '视觉')}</StatusPill> : null}
                              {priceStr ? (
                                <Text size={100} style={{ color: 'var(--studio-text-muted)', fontFamily: 'Consolas, monospace' }}>
                                  {priceStr} / 1M
                                </Text>
                              ) : null}
                            </div>
                          </div>

                          <div
                            style={{ display: 'flex', gap: 4, flexShrink: 0 }}
                            onClick={(e) => e.stopPropagation()}
                          >
                            <Button
                              size="small"
                              appearance="subtle"
                              disabled={pinging}
                              onClick={() => void handlePingModel(selectedProvider.id, m.id)}
                              title={t('ai.settings.pingModel', '测试此模型连通性')}
                            >
                              {pinging ? <Spinner size="tiny" /> : t('ai.settings.pingShort', '测通')}
                            </Button>
                            <Button
                              size="small"
                              appearance={isFast ? 'secondary' : 'subtle'}
                              onClick={() =>
                                void handleAssignRole(
                                  'fast',
                                  isFast ? '' : selectedProvider.id,
                                  isFast ? '' : m.id,
                                )
                              }
                            >
                              {isFast ? t('ai.settings.unsetFast', '取消快速') : t('ai.settings.setFast', '设为快速')}
                            </Button>
                          </div>
                        </div>
                      );
                    })
                  )}
                </div>
              </div>
            </div>
          ) : null}
        </StudioCard>
      </div>

      {/* Non-intrusive floating toast (never shifts page height) */}
      {toast ? (
        <div className={styles.toastFloat}>
          <StatusPill tone={toast.tone}>{toast.tone.toUpperCase()}</StatusPill>
          <Text size={200} style={{ flex: 1 }}>
            {toast.text}
          </Text>
          <Button
            size="small"
            appearance="transparent"
            icon={<CloseIcon size={12} />}
            onClick={() => setToast(null)}
          />
        </div>
      ) : null}
    </div>
  );
}
