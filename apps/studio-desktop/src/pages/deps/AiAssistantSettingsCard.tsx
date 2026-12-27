/**
 * Modern LLM Provider, Account & Model Settings Page (Cherry Studio / Cursor / Raycast UX).
 *
 * Key architectural & UX pillars:
 * - Instant non-blocking mount: reads non-secret local metadata & DeepSeek cache first,
 *   never freezing the UI on an OS keyring password prompt.
 * - Clean single-row Hero Summary Bar: active default model + inline reasoning control +
 *   clickable compact Usage/Spend chip (opens full AiUsageModal) + Params & Sync modal.
 * - Cherry Studio Master-Detail layout: grouped Left Rail (Enabled vs Directory) +
 *   spacious Right Canvas with dedicated DeepSeek SSO Account Card and family-grouped
 *   typographic Model List.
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
import {
  ChevronDownIcon,
  ChevronRightIcon,
  CloseIcon,
  ExternalLinkIcon,
  PlusIcon,
  RefreshIcon,
  SearchIcon,
} from '../../components/Icons';
import { StatusPill, StudioCard, StudioSelect } from '../../components/StudioPrimitives';
import { call, onNotification } from '../../rpc/client';
import type {
  AiCatalogProvider,
  AiCatalogState,
  AiModelRecord,
  AiThinkingLevel,
  AiUsageSummary,
  DeepSeekAccountStatus,
  DeepSeekBalanceResult,
} from '../../rpc/schema';
import {
  AiAddModelModal,
  AiAdvancedParamsModal,
  AiCustomProviderModal,
  AiProviderAdvancedModal,
} from './AiModals';
import { AiUsageModal } from './AiUsageModal';

const useStyles = makeStyles({
  root: {
    display: 'flex',
    flexDirection: 'column',
    gap: '12px',
    position: 'relative',
  },
  heroBar: {
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: '12px',
    flexWrap: 'wrap',
  },
  heroLeft: {
    display: 'flex',
    alignItems: 'center',
    gap: '10px',
    flexWrap: 'wrap',
    flex: 1,
    minWidth: '280px',
  },
  heroRight: {
    display: 'flex',
    alignItems: 'center',
    gap: '8px',
    flexWrap: 'wrap',
    flexShrink: 0,
  },
  usageChip: {
    display: 'inline-flex',
    alignItems: 'center',
    gap: '7px',
    padding: '5px 11px',
    borderRadius: '999px',
    border: '1px solid var(--studio-border)',
    backgroundColor: 'var(--studio-card-subtle)',
    color: 'inherit',
    fontFamily: 'inherit',
    fontSize: '12px',
    cursor: 'pointer',
    fontVariantNumeric: 'tabular-nums',
    transition: 'border-color 0.14s ease, background-color 0.14s ease',
    ':hover': {
      border: '1px solid var(--studio-border-strong, var(--studio-accent))',
    },
  },
  split: {
    display: 'grid',
    gridTemplateColumns: '240px minmax(0, 1fr)',
    gap: '12px',
    height: 'clamp(540px, calc(100vh - 205px), 740px)',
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
    gap: '10px',
    height: '100%',
    minHeight: 0,
  },
  providerList: {
    display: 'flex',
    flexDirection: 'column',
    gap: '2px',
    flex: 1,
    minHeight: 0,
    overflowY: 'auto',
    paddingRight: '2px',
  },
  groupTitle: {
    fontSize: '11px',
    fontWeight: 600,
    color: 'var(--studio-text-muted)',
    letterSpacing: '0.02em',
    padding: '8px 8px 4px',
    userSelect: 'none',
  },
  providerItem: {
    display: 'flex',
    alignItems: 'center',
    gap: '9px',
    width: '100%',
    height: '36px',
    padding: '0 10px',
    borderRadius: '8px',
    border: '1px solid transparent',
    backgroundColor: 'transparent',
    color: 'inherit',
    textAlign: 'left',
    cursor: 'pointer',
    fontFamily: 'inherit',
    flexShrink: 0,
    transition: 'background-color 0.12s ease, border-color 0.12s ease',
    ':hover': {
      backgroundColor: 'var(--studio-card-subtle)',
    },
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
    gap: '16px',
    height: '100%',
    minHeight: 0,
    overflow: 'hidden',
  },
  accountCard: {
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: '16px',
    flexWrap: 'wrap',
    padding: '14px 16px',
    borderRadius: '10px',
    backgroundColor: 'var(--studio-card-subtle)',
    border: '1px solid var(--studio-border)',
    flexShrink: 0,
  },
  credCard: {
    display: 'flex',
    flexDirection: 'column',
    gap: '12px',
    padding: '14px 16px',
    borderRadius: '10px',
    backgroundColor: 'var(--studio-card-subtle)',
    border: '1px solid var(--studio-border)',
    flexShrink: 0,
  },
  credGrid: {
    display: 'grid',
    gridTemplateColumns: 'minmax(0, 1.15fr) minmax(0, 1fr)',
    gap: '14px',
  },
  fieldCol: {
    display: 'flex',
    flexDirection: 'column',
    gap: '6px',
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
    gap: '10px',
    flex: 1,
    minHeight: 0,
    overflow: 'hidden',
  },
  modelList: {
    display: 'flex',
    flexDirection: 'column',
    gap: '6px',
    flex: 1,
    minHeight: 0,
    overflowY: 'auto',
    paddingRight: '2px',
  },
  modelFamilyHead: {
    fontSize: '11px',
    fontWeight: 600,
    color: 'var(--studio-text-muted)',
    padding: '6px 4px 2px',
    userSelect: 'none',
  },
  modelRow: {
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: '14px',
    padding: '10px 14px',
    borderRadius: '9px',
    border: '1px solid var(--studio-border)',
    backgroundColor: 'var(--studio-card-subtle)',
    cursor: 'pointer',
    flexShrink: 0,
    transition: 'border-color 0.14s ease, background-color 0.14s ease',
    ':hover': {
      border: '1px solid var(--studio-border-strong, var(--studio-accent))',
    },
  },
  modelRowActive: {
    border: '1px solid var(--studio-accent, var(--studio-border-strong))',
    boxShadow: 'inset 3px 0 0 var(--studio-accent, #d4a72c)',
  },
  skeletonLine: {
    height: '14px',
    borderRadius: '6px',
    backgroundColor: 'var(--studio-card-subtle)',
  },
  toastFloat: {
    position: 'fixed',
    right: '24px',
    bottom: '24px',
    zIndex: 999,
    display: 'flex',
    alignItems: 'center',
    gap: '8px',
    padding: '9px 14px',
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

function formatCompactTokens(n: number): string {
  if (!n || n <= 0) return '0';
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1000) return `${(n / 1000).toFixed(1)}K`;
  return String(n);
}

function formatPrice(inp?: number | null, out?: number | null): string {
  if (inp == null && out == null) return '';
  const i = inp != null ? `$${inp}` : '-';
  const o = out != null ? `$${out}` : '-';
  return `${i} / ${o}`;
}

function shortId(raw?: string | null): string {
  const s = String(raw || '').trim();
  if (s.length <= 12) return s;
  return `${s.slice(0, 8)}…${s.slice(-4)}`;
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
  const [selectedId, setSelectedId] = useState<string>('deepseek');
  const [providerQuery, setProviderQuery] = useState('');
  const [modelQuery, setModelQuery] = useState('');
  const [capFilter, setCapFilter] = useState<CapFilter>('all');

  // Modals
  const [usageModalOpen, setUsageModalOpen] = useState(false);
  const [paramsModalOpen, setParamsModalOpen] = useState(false);
  const [customProvModalOpen, setCustomProvModalOpen] = useState(false);
  const [provAdvModalOpen, setProvAdvModalOpen] = useState(false);
  const [addModelModalOpen, setAddModelModalOpen] = useState(false);

  // Selected provider inline drafts
  const [draftBaseUrl, setDraftBaseUrl] = useState('');
  const [draftApiKey, setDraftApiKey] = useState('');
  const [showKey, setShowKey] = useState(false);

  // Async action states
  const [saving, setSaving] = useState(false);
  const [usageSummary, setUsageSummary] = useState<AiUsageSummary | null>(null);
  const [resettingUsage, setResettingUsage] = useState(false);
  const [dsBalance, setDsBalance] = useState<DeepSeekBalanceResult | null>(null);
  const [loadingDsBalance, setLoadingDsBalance] = useState(false);
  const [dsAccount, setDsAccount] = useState<DeepSeekAccountStatus | null>(null);
  const [loadingDsAccount, setLoadingDsAccount] = useState(false);
  const [dsSigningIn, setDsSigningIn] = useState(false);
  const [dsSigningOut, setDsSigningOut] = useState(false);
  const [dsAvatarFailed, setDsAvatarFailed] = useState(false);
  const [testingModelKey, setTestingModelKey] = useState<string | null>(null);
  const [modelPingMap, setModelPingMap] = useState<Record<string, { ok: boolean; ms: number; err?: string }>>({});
  const [testWarning, setTestWarning] = useState<{ provider: string; model: string; error: string } | null>(null);
  const [showLegacyModels, setShowLegacyModels] = useState(false);
  const [showOtherModels, setShowOtherModels] = useState(false);
  const [syncingDev, setSyncingDev] = useState(false);
  const [fetchingModels, setFetchingModels] = useState(false);
  const [importingOmp, setImportingOmp] = useState(false);
  const [toast, setToast] = useState<{ tone: 'success' | 'warning' | 'error' | 'info'; text: string } | null>(null);
  const toastTimer = useRef<number | null>(null);

  const showToast = (tone: 'success' | 'warning' | 'error' | 'info', text: string) => {
    setToast({ tone, text });
    if (toastTimer.current) window.clearTimeout(toastTimer.current);
    toastTimer.current = window.setTimeout(() => setToast(null), 4200);
  };

  useEffect(() => {
    return () => {
      if (toastTimer.current) window.clearTimeout(toastTimer.current);
    };
  }, []);

  const loadCatalog = async (probeKeyring = false) => {
    try {
      const state = await call('ai.catalog', { probeKeyring });
      setCatalog(state);
      if (state.roles?.default?.provider) {
        setSelectedId((cur) =>
          state.providers.some((p) => p.id === cur) ? cur : state.roles.default.provider,
        );
      }
      return state;
    } catch {
      return null;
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

  const refreshDeepSeekAccount = async (opts?: {
    fetchDetails?: boolean;
    forceRefresh?: boolean;
    silent?: boolean;
  }) => {
    const fetchDetails = Boolean(opts?.fetchDetails);
    const forceRefresh = Boolean(opts?.forceRefresh);
    const silent = opts?.silent !== false;
    setLoadingDsAccount(true);
    try {
      const status = await call('ai.deepseekAccountStatus', {
        fetchDetails,
        forceRefresh,
      });
      setDsAccount(status);
      setDsAvatarFailed(false);
      if (status.balance) setDsBalance(status.balance);
      if (forceRefresh) void loadCatalog(false);
      if (!silent && status.sessionExpired) {
        showToast('warning', t('ai.settings.dsSessionExpired', 'DeepSeek 登录会话已过期，请重新登录'));
      }
      return status;
    } catch (err) {
      if (!silent) showToast('error', String(err));
      return null;
    } finally {
      setLoadingDsAccount(false);
    }
  };

  const handleDeepSeekAuthMode = async (mode: 'account' | 'api_key') => {
    setSaving(true);
    try {
      const res = await call('ai.saveProvider', { id: 'deepseek', authMode: mode });
      setCatalog(res.catalog);
      if (mode === 'account') {
        void refreshDeepSeekAccount({ fetchDetails: false, forceRefresh: false, silent: true });
      }
    } catch (err) {
      showToast('error', String(err));
    } finally {
      setSaving(false);
    }
  };

  const handleDeepSeekSignIn = async () => {
    setDsSigningIn(true);
    try {
      const status = await call('ai.deepseekAccountSignIn', { openBrowser: true });
      setDsAccount(status);
      if (status.attempt?.phase === 'waiting-browser') {
        showToast(
          'info',
          status.attempt.browserOpened
            ? t('ai.settings.dsBrowserOpened', '已在系统浏览器中打开 DeepSeek 授权页，请在浏览器中确认登录')
            : t('ai.settings.dsBrowserFallback', '请点击下方「打开授权页」完成 DeepSeek 登录'),
        );
      } else if (status.attempt?.phase === 'failed') {
        showToast('error', status.attempt.error || t('ai.settings.dsSignInFailed', '发起 DeepSeek 登录失败'));
      }
    } catch (err) {
      showToast('error', String(err));
    } finally {
      setDsSigningIn(false);
    }
  };

  const handleDeepSeekCancelSignIn = async () => {
    try {
      const status = await call('ai.deepseekAccountCancelSignIn', {
        attemptId: dsAccount?.attempt?.id || undefined,
      });
      setDsAccount(status);
      showToast('info', t('ai.settings.dsSignInCancelled', '已取消 DeepSeek 登录'));
    } catch (err) {
      showToast('error', String(err));
    }
  };

  const handleDeepSeekSignOut = async () => {
    setDsSigningOut(true);
    try {
      const res = await call('ai.deepseekAccountSignOut', {});
      setDsAccount(res);
      setCatalog(res.catalog);
      setDsBalance(null);
      showToast('success', t('ai.settings.dsSignedOutOk', '已退出 DeepSeek 账号并清除本地凭据'));
    } catch (err) {
      showToast('error', String(err));
    } finally {
      setDsSigningOut(false);
    }
  };

  // Non-blocking mount: reads instant local metadata & DeepSeek cache without unlocking OS keyring.
  useEffect(() => {
    let alive = true;
    void (async () => {
      const [, accSnap] = await Promise.all([
        loadCatalog(false),
        refreshDeepSeekAccount({ fetchDetails: false, forceRefresh: false, silent: true }),
        loadUsage(),
      ]);
      if (alive && accSnap && !accSnap.keyringLocked) {
        void refreshDeepSeekAccount({ fetchDetails: true, forceRefresh: false, silent: true });
      }
    })();
    return () => {
      alive = false;
    };
  }, []);

  useEffect(() => {
    return onNotification('ai.deepseekAccount', (payload) => {
      if (!payload || typeof payload !== 'object') return;
      const snap = payload as DeepSeekAccountStatus;
      setDsAccount((prev) => {
        const justSignedIn = !prev?.signedIn && snap.signedIn;
        if (justSignedIn) {
          setDsAvatarFailed(false);
          void loadCatalog(false);
          showToast('success', t('ai.settings.dsSignInSuccess', 'DeepSeek 账号登录成功，已同步头像、余额与账号模型'));
        } else if (snap.attempt?.phase === 'failed' && snap.attempt.error) {
          showToast('error', snap.attempt.error);
        } else if (snap.attempt?.phase === 'expired') {
          showToast('warning', t('ai.settings.dsSignInExpired', 'DeepSeek 授权已超时，请重试'));
        }
        return snap;
      });
      if (snap.balance) setDsBalance(snap.balance);
    });
  }, [t]);

  const dsAttemptActive =
    dsAccount?.attempt?.phase === 'initializing' ||
    dsAccount?.attempt?.phase === 'waiting-browser' ||
    dsAccount?.attempt?.phase === 'exchanging';
  useEffect(() => {
    if (!dsAttemptActive) return;
    const timer = window.setInterval(async () => {
      try {
        const snap = await call('ai.deepseekAccountStatus', { fetchDetails: false });
        setDsAccount(snap);
        if (snap.signedIn) {
          void refreshDeepSeekAccount({ fetchDetails: true, forceRefresh: true, silent: true });
          void loadCatalog(false);
        }
      } catch {
        // Ignore transient poll errors.
      }
    }, 1200);
    return () => window.clearInterval(timer);
  }, [dsAttemptActive]);

  const selectedProvider: AiCatalogProvider | undefined = useMemo(
    () => catalog?.providers.find((p) => p.id === selectedId) || catalog?.providers[0],
    [catalog, selectedId],
  );

  useEffect(() => {
    if (!selectedProvider) return;
    setDraftBaseUrl(selectedProvider.baseUrl);
    setDraftApiKey('');
    setShowKey(false);
    setCapFilter('all');
    setShowLegacyModels(false);
    setShowOtherModels(false);
  }, [selectedProvider?.id, selectedProvider?.baseUrl]);

  const { enabledProviders, directoryProviders } = useMemo(() => {
    const q = providerQuery.trim().toLowerCase();
    const list = (catalog?.providers || []).filter((p) => {
      if (!q) return true;
      return p.name.toLowerCase().includes(q) || p.id.toLowerCase().includes(q);
    });
    return {
      enabledProviders: list.filter((p) => p.configured),
      directoryProviders: list.filter((p) => !p.configured),
    };
  }, [catalog, providerQuery]);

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

  const defRole = catalog?.roles.default ?? { provider: '', model: '', effort: '' as AiThinkingLevel };
  const fastRole = catalog?.roles.fast ?? { provider: '', model: '', effort: '' as AiThinkingLevel };
  const defKey = roleKey(defRole.provider, defRole.model);
  const fastKey = roleKey(fastRole.provider, fastRole.model);

  const { recentModels, legacyModels, otherModels } = useMemo(() => {
    const pid = selectedProvider?.id || '';
    const recent: AiModelRecord[] = [];
    const legacy: AiModelRecord[] = [];
    const other: AiModelRecord[] = [];
    for (const m of filteredModels.slice(0, 180)) {
      const mk = roleKey(pid, m.id);
      if (mk === defKey || mk === fastKey || m.source === 'custom' || m.isRolling) {
        recent.push(m);
      } else if (m.isLegacy) {
        legacy.push(m);
      } else if (!m.releaseDate) {
        other.push(m);
      } else {
        recent.push(m);
      }
    }
    return { recentModels: recent, legacyModels: legacy, otherModels: other };
  }, [selectedProvider?.id, filteredModels, defKey, fastKey]);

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
      for (const m of p.models.slice(0, 25)) pushModel(p, m);
    }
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

  const persistProvider = async (opts?: {
    clearKey?: boolean;
    silent?: boolean;
    name?: string;
    protocol?: string;
    toolsEnabled?: boolean;
    headers?: Record<string, string>;
    baseUrlOverride?: string;
  }) => {
    if (!selectedProvider) return;
    const clearKey = Boolean(opts?.clearKey);
    setSaving(true);
    try {
      const res = await call('ai.saveProvider', {
        id: selectedProvider.id,
        name: opts?.name,
        protocol: opts?.protocol ?? selectedProvider.protocol,
        toolsEnabled: opts?.toolsEnabled,
        baseUrl: opts?.baseUrlOverride !== undefined ? opts.baseUrlOverride : draftBaseUrl.trim(),
        headers: opts?.headers ?? selectedProvider.headers,
        apiKey: clearKey ? undefined : draftApiKey.trim() || undefined,
        clearApiKey: clearKey,
        isCustom: selectedProvider.isCustom,
      });
      setCatalog(res.catalog);
      setDraftApiKey('');
      if (selectedProvider.id === 'deepseek') {
        if (clearKey) setDsBalance(null);
        else if (selectedProvider.authMode !== 'account') void refreshDeepSeekBalance(true);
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
        if (!clearKey) {
          const updatedProv = res.catalog.providers.find((p) => p.id === selectedProvider.id);
          const targetM =
            defRole.provider === selectedProvider.id && defRole.model
              ? defRole.model
              : updatedProv?.defaultModel || updatedProv?.models[0]?.id || '';
          if (updatedProv?.configured && targetM) {
            void handlePingModel(selectedProvider.id, targetM, false, 'auto');
          }
        }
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

  const handleCreateCustomProvider = async (payload: {
    id: string;
    name: string;
    baseUrl: string;
    protocol: string;
    toolsEnabled: boolean;
  }) => {
    const slug = payload.id.trim().toLowerCase().replace(/[^a-z0-9_-]/g, '-');
    if (!slug || !payload.baseUrl.trim()) return;
    setSaving(true);
    try {
      const res = await call('ai.saveProvider', {
        id: slug,
        name: payload.name.trim() || slug,
        protocol: payload.protocol,
        toolsEnabled: payload.toolsEnabled,
        baseUrl: payload.baseUrl.trim(),
        requiresApiKey: false,
        isCustom: true,
      });
      setCatalog(res.catalog);
      setSelectedId(slug);
      setCustomProvModalOpen(false);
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
      setProvAdvModalOpen(false);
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
      if (providerId && modelId) {
        void handlePingModel(providerId, modelId, false, 'auto');
      }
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

  const handleSaveGlobalParams = async (temperature: number, maxRetries: number) => {
    try {
      const res = await call('ai.saveRoles', { temperature, maxRetries });
      setCatalog(res.catalog);
      showToast('success', t('ai.paramsModal.saved', '已更新采样温度与重试参数'));
    } catch (err) {
      showToast('error', String(err));
    }
  };

  const handlePingModel = async (
    providerId: string,
    modelId: string,
    saveIfNewKey = false,
    trigger: 'manual' | 'auto' = 'manual',
  ) => {
    const k = roleKey(providerId, modelId);
    setTestingModelKey(k);
    try {
      const isCurrentSelected = selectedProvider?.id === providerId;
      const isDeepSeekAccount = providerId === 'deepseek' && selectedProvider?.authMode === 'account';
      const res = await call('ai.testConnection', {
        provider: providerId,
        model: modelId,
        baseUrl: isCurrentSelected && !isDeepSeekAccount ? draftBaseUrl.trim() || undefined : undefined,
        protocol: isCurrentSelected && !isDeepSeekAccount ? selectedProvider?.protocol : undefined,
        apiKey: isCurrentSelected && !isDeepSeekAccount ? draftApiKey.trim() || undefined : undefined,
        headers: isCurrentSelected && !isDeepSeekAccount ? selectedProvider?.headers : undefined,
      });
      const responded = Boolean(res.ok && String(res.reply || '').trim());
      const errMsg = responded
        ? ''
        : res.error || t('ai.settings.testNoReply', '模型测试消息无响应，请检查 API Key、Base URL 或模型名');
      setModelPingMap((prev) => ({
        ...prev,
        [k]: { ok: responded, ms: res.latencyMs, err: errMsg },
      }));
      if (responded) {
        setTestWarning((cur) =>
          cur && cur.provider === providerId && cur.model === modelId ? null : cur,
        );
        if (saveIfNewKey && isCurrentSelected && draftApiKey.trim()) {
          await persistProvider({ silent: true });
        }
        showToast(
          'success',
          `${providerId}/${modelId} · ${t('ai.settings.testOk', '连接成功 · {{ms}}ms', { ms: res.latencyMs })}`,
        );
      } else {
        setTestWarning({ provider: providerId, model: modelId, error: errMsg });
        showToast(
          'warning',
          trigger === 'auto'
            ? t('ai.settings.autoTestWarn', '模型 {{model}} 无响应：{{error}}', {
                model: `${providerId}/${modelId}`,
                error: errMsg,
              })
            : `${providerId}/${modelId}: ${errMsg}`,
        );
      }
    } catch (err) {
      const errMsg = String(err);
      setModelPingMap((prev) => ({ ...prev, [k]: { ok: false, ms: 0, err: errMsg } }));
      setTestWarning({ provider: providerId, model: modelId, error: errMsg });
      showToast(
        'warning',
        t('ai.settings.autoTestWarn', '模型 {{model}} 无响应：{{error}}', {
          model: `${providerId}/${modelId}`,
          error: errMsg,
        }),
      );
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
      const isDeepSeekAcc = selectedProvider.id === 'deepseek' && selectedProvider.authMode === 'account';
      const res = await call('ai.fetchModels', {
        id: selectedProvider.id,
        baseUrl: isDeepSeekAcc ? undefined : draftBaseUrl.trim() || undefined,
        protocol: isDeepSeekAcc ? undefined : selectedProvider.protocol,
        apiKey: isDeepSeekAcc ? undefined : draftApiKey.trim() || undefined,
        headers: isDeepSeekAcc ? undefined : selectedProvider.headers,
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

  const handleAddManualModel = async (modelId: string, displayName: string) => {
    if (!selectedProvider || !modelId.trim()) return;
    const cleanId = modelId.trim();
    const existingCustom: AiModelRecord[] = selectedProvider.models.filter((m) => m.source === 'custom');
    const nextCustom: AiModelRecord[] = [
      ...existingCustom,
      { id: cleanId, name: displayName.trim() || cleanId, toolCall: true, source: 'custom' },
    ];
    const res = await call('ai.saveProvider', { id: selectedProvider.id, customModels: nextCustom });
    setCatalog(res.catalog);
    setAddModelModalOpen(false);
    showToast('success', `${selectedProvider.name}: +${cleanId}`);
    void handlePingModel(selectedProvider.id, cleanId, false, 'auto');
  };

  const defProvider = catalog?.providers.find((p) => p.id === defRole.provider);
  const defModel = defProvider?.models.find((m) => m.id === defRole.model);
  const defThinking = defModel?.thinking ?? {
    mode: 'none' as const,
    options: [] as AiThinkingLevel[],
    default: '' as AiThinkingLevel,
  };
  const activeEffort: AiThinkingLevel = defThinking.options.includes(
    (defRole.effort || catalog?.reasoningEffort || '') as AiThinkingLevel,
  )
    ? ((defRole.effort || catalog?.reasoningEffort || '') as AiThinkingLevel)
    : defThinking.default;

  const labelEffort = (lvl: AiThinkingLevel): string => {
    if (lvl === 'off') return t('ai.settings.effortOff', '关闭');
    if (lvl === 'on') return t('ai.settings.effortOn', '开启思考');
    return lvl;
  };

  const dsPrimaryBalance = dsAccount?.balance?.balances?.[0];
  const isDeepSeekAccountMode = selectedProvider?.id === 'deepseek' && selectedProvider.authMode === 'account';

  const renderProviderRow = (prov: AiCatalogProvider) => {
    const active = selectedProvider?.id === prov.id;
    const tag =
      prov.id === 'deepseek' && prov.authMode === 'account' && prov.accountSignedIn
        ? 'SSO'
        : prov.configured && !prov.requiresApiKey
          ? 'Local'
          : '';
    return (
      <button
        key={prov.id}
        type="button"
        className={`${styles.providerItem} ${active ? styles.providerItemActive : ''}`}
        onClick={() => setSelectedId(prov.id)}
      >
        <AiProviderIcon icon={prov.icon} name={prov.name} size={18} />
        <span
          style={{
            flex: 1,
            minWidth: 0,
            fontSize: 13,
            fontWeight: active ? 600 : prov.configured ? 500 : 400,
            color: prov.configured || active ? 'inherit' : 'var(--studio-text-muted)',
            overflow: 'hidden',
            textOverflow: 'ellipsis',
            whiteSpace: 'nowrap',
          }}
        >
          {prov.name}
        </span>
        {tag ? (
          <span style={{ fontSize: 10.5, color: 'var(--studio-text-muted)', fontWeight: 500 }}>
            {tag}
          </span>
        ) : null}
        {prov.configured ? (
          <span className={styles.dot} style={{ backgroundColor: 'var(--studio-success, #22c55e)' }} />
        ) : null}
      </button>
    );
  };

  const renderModelRow = (m: AiModelRecord) => {
    if (!selectedProvider) return null;
    const mk = roleKey(selectedProvider.id, m.id);
    const isDef = defKey === mk;
    const isFast = fastKey === mk;
    const ping = modelPingMap[mk];
    const pinging = testingModelKey === mk;
    const ctxStr = formatCtx(m.contextWindow);
    const priceStr = formatPrice(m.inputCost, m.outputCost);
    const metaParts: string[] = [];
    if (m.releaseDate) metaParts.push(m.releaseDate.slice(0, 7));
    if (ctxStr) metaParts.push(t('ai.settings.contextShort', '{{ctx}} 上下文', { ctx: ctxStr }));
    if (m.thinking?.mode === 'effort') {
      metaParts.push(t('ai.settings.capEffort', '推理 {{n}}档', { n: m.thinking.options.length }));
    } else if (m.thinking?.mode === 'toggle') {
      metaParts.push(t('ai.settings.capToggleThink', '可切换思考'));
    } else if (m.thinking?.mode === 'always_on') {
      metaParts.push(t('ai.settings.capReasoning', '推理'));
    }
    if (m.vision) metaParts.push(t('ai.settings.capVision', '视觉'));
    if (priceStr) metaParts.push(`${priceStr} / 1M`);

    return (
      <div
        key={m.id}
        className={`${styles.modelRow} ${isDef ? styles.modelRowActive : ''}`}
        onClick={() => void handleAssignRole('default', selectedProvider.id, m.id)}
        title={t('ai.settings.clickToDefault', '点击设为默认诊断模型')}
      >
        <div style={{ flex: 1, minWidth: 0 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            <Text weight="semibold" size={300}>
              {m.name}
            </Text>
            {m.name !== m.id ? (
              <Text
                size={200}
                style={{ fontFamily: 'Consolas, monospace', color: 'var(--studio-text-muted)' }}
              >
                {m.id}
              </Text>
            ) : null}
            {isDef ? <StatusPill tone="accent">{t('ai.settings.isDefault', '默认')}</StatusPill> : null}
            {isFast ? <StatusPill tone="info">{t('ai.settings.isFast', '快速')}</StatusPill> : null}
            {pinging ? (
              <StatusPill tone="info">
                {t('ai.settings.testingPill', '测试中…')}
              </StatusPill>
            ) : ping ? (
              <StatusPill tone={ping.ok ? 'success' : 'warning'}>
                {ping.ok ? `${ping.ms}ms` : t('ai.settings.noReplyPill', '无响应')}
              </StatusPill>
            ) : null}
          </div>
          {metaParts.length > 0 ? (
            <div
              style={{
                marginTop: 3,
                fontSize: 11.5,
                color: 'var(--studio-text-muted)',
                overflow: 'hidden',
                textOverflow: 'ellipsis',
                whiteSpace: 'nowrap',
              }}
            >
              {metaParts.join(' · ')}
            </div>
          ) : null}
        </div>

        <div
          style={{ display: 'flex', alignItems: 'center', gap: 4, flexShrink: 0 }}
          onClick={(e) => e.stopPropagation()}
        >
          <Button
            size="small"
            appearance="subtle"
            disabled={pinging}
            onClick={() => void handlePingModel(selectedProvider.id, m.id)}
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
            {isFast ? t('ai.settings.unsetFast', '取消快速') : t('ai.settings.fastShort', '快速')}
          </Button>
        </div>
      </div>
    );
  };

  return (
    <div className={styles.root}>
      {/* Single Clean Hero Summary Bar (Cherry Studio / Cursor style) */}
      <StudioCard padding="12px 16px">
        <div className={styles.heroBar}>
          <div className={styles.heroLeft}>
            {defProvider ? (
              <AiProviderIcon icon={defProvider.icon} name={defProvider.name} size={22} />
            ) : null}
            <div style={{ width: 'min(320px, 100%)', minWidth: 200 }}>
              <StudioSelect
                value={defKey}
                disabled={!catalog}
                onChange={(val) => {
                  const parsed = parseRoleKey(val);
                  if (parsed.provider && parsed.model) {
                    void handleAssignRole('default', parsed.provider, parsed.model);
                  }
                }}
                options={roleSelectOptions}
              />
            </div>

            {defThinking.mode === 'effort' || defThinking.mode === 'toggle' ? (
              <div className="studio-seg-group" title={t('ai.settings.reasoningEffort', '推理强度')}>
                {defThinking.options.map((lvl) => (
                  <button
                    key={lvl}
                    type="button"
                    className={
                      activeEffort === lvl ? 'studio-seg-btn studio-seg-btn-active' : 'studio-seg-btn'
                    }
                    style={{ padding: '4px 10px', fontSize: 11.5 }}
                    onClick={() => void handleEffortChange(lvl)}
                  >
                    {labelEffort(lvl)}
                  </button>
                ))}
              </div>
            ) : defThinking.mode === 'always_on' ? (
              <Text size={200} style={{ color: 'var(--studio-text-muted)' }}>
                {t('ai.settings.thinkingAlwaysOn', '深度推理')}
              </Text>
            ) : null}
          </div>

          <div className={styles.heroRight}>
            {/* Compact Clickable Spend/Usage Chip → Opens Full Analytics Modal */}
            <button
              type="button"
              className={styles.usageChip}
              onClick={() => {
                void loadUsage();
                setUsageModalOpen(true);
              }}
              title={t('ai.usageModal.openHint', '点击查看完整用量统计与调用账单')}
            >
              <span
                className={styles.dot}
                style={{
                  backgroundColor:
                    usageSummary && usageSummary.runs > 0
                      ? 'var(--studio-accent, #4d6bfe)'
                      : 'var(--studio-text-muted)',
                }}
              />
              <span>
                {usageSummary && usageSummary.runs > 0
                  ? `${t('ai.settings.usageBtn', '用量')} ¥${usageSummary.costCny.toFixed(3)} · ${formatCompactTokens(usageSummary.totalTokens)}`
                  : `${t('ai.settings.usageBtn', '用量')} · ¥0.00`}
              </span>
            </button>

            <Button size="small" appearance="subtle" onClick={() => setParamsModalOpen(true)}>
              {t('ai.settings.paramsAndSync', '参数与同步')}
            </Button>

            <Button
              size="small"
              appearance="primary"
              disabled={testingModelKey !== null || !defKey}
              onClick={() => void handlePingModel(defRole.provider, defRole.model)}
            >
              {testingModelKey === defKey
                ? t('ai.settings.testing', '测试中…')
                : t('ai.settings.testActive', '测试连接')}
            </Button>
          </div>
        </div>
      </StudioCard>

      {/* Cherry Studio / Cursor Master-Detail Provider Workspace */}
      <div className={styles.split}>
        {/* Left Grouped Provider Rail */}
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

            <div className={styles.providerList}>
              {!catalog ? (
                Array.from({ length: 8 }).map((_, idx) => (
                  <div
                    key={idx}
                    className={styles.skeletonLine}
                    style={{ height: 34, marginBottom: 4, opacity: 0.65 - idx * 0.05 }}
                  />
                ))
              ) : (
                <>
                  {enabledProviders.length > 0 ? (
                    <>
                      <div className={styles.groupTitle}>
                        {t('ai.settings.groupEnabled', '已启用 ({{n}})', { n: enabledProviders.length })}
                      </div>
                      {enabledProviders.map(renderProviderRow)}
                    </>
                  ) : null}

                  {directoryProviders.length > 0 ? (
                    <>
                      <div className={styles.groupTitle}>
                        {t('ai.settings.groupDirectory', '更多提供方 ({{n}})', { n: directoryProviders.length })}
                      </div>
                      {directoryProviders.map(renderProviderRow)}
                    </>
                  ) : null}
                </>
              )}
            </div>

            <Button
              size="small"
              appearance="secondary"
              style={{ flexShrink: 0 }}
              icon={<PlusIcon size={12} />}
              onClick={() => setCustomProvModalOpen(true)}
            >
              {t('ai.settings.addCustomProvider', '添加自定义提供方')}
            </Button>
          </div>
        </StudioCard>

        {/* Right Spacious Provider Detail Canvas */}
        <StudioCard padding="18px 20px" className={styles.paneCard}>
          {!catalog ? (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
              <div className={styles.skeletonLine} style={{ width: '32%', height: 24 }} />
              <div className={styles.skeletonLine} style={{ width: '100%', height: 76 }} />
              <div className={styles.skeletonLine} style={{ width: '100%', height: 54 }} />
              <div className={styles.skeletonLine} style={{ width: '100%', height: 54 }} />
            </div>
          ) : selectedProvider ? (
            <div className={styles.detailWrap}>
              {/* Provider Title Header */}
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12, flexShrink: 0 }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 12, minWidth: 0 }}>
                  <AiProviderIcon icon={selectedProvider.icon} name={selectedProvider.name} size={26} />
                  <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
                    <Text size={500} weight="semibold">
                      {selectedProvider.name}
                    </Text>
                    {selectedProvider.id === 'deepseek' ? (
                      <div className="studio-seg-group">
                        <button
                          type="button"
                          className={
                            isDeepSeekAccountMode
                              ? 'studio-seg-btn studio-seg-btn-active'
                              : 'studio-seg-btn'
                          }
                          style={{ padding: '3px 10px', fontSize: 11.5 }}
                          disabled={saving}
                          onClick={() => void handleDeepSeekAuthMode('account')}
                        >
                          {t('ai.settings.dsModeAccount', '账号登录 (SSO)')}
                        </button>
                        <button
                          type="button"
                          className={
                            !isDeepSeekAccountMode
                              ? 'studio-seg-btn studio-seg-btn-active'
                              : 'studio-seg-btn'
                          }
                          style={{ padding: '3px 10px', fontSize: 11.5 }}
                          disabled={saving}
                          onClick={() => void handleDeepSeekAuthMode('api_key')}
                        >
                          {t('ai.settings.dsModeApiKey', 'API Key')}
                        </button>
                      </div>
                    ) : (
                      <Text size={200} style={{ color: 'var(--studio-text-muted)' }}>
                        {selectedProvider.configured
                          ? t('ai.settings.configured', '已就绪')
                          : t('ai.settings.unconfigured', '未配置')}
                      </Text>
                    )}
                  </div>
                </div>

                <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexShrink: 0 }}>
                  {!isDeepSeekAccountMode ? (
                    <Button size="small" appearance="subtle" onClick={() => setProvAdvModalOpen(true)}>
                      {t('ai.settings.providerAdvanced', '高级设置')}
                    </Button>
                  ) : null}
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
                </div>
              </div>

              {/* Connection / Account Card */}
              {isDeepSeekAccountMode ? (
                <div className={styles.accountCard}>
                  {dsAccount?.signedIn ? (
                    <>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 14, minWidth: 0, flex: 1 }}>
                        {dsAccount.profile?.avatarUrl && !dsAvatarFailed ? (
                          <img
                            src={dsAccount.profile.avatarUrl}
                            alt={dsAccount.profile.name || 'DeepSeek'}
                            referrerPolicy="no-referrer"
                            onError={() => setDsAvatarFailed(true)}
                            style={{
                              width: 44,
                              height: 44,
                              borderRadius: '50%',
                              objectFit: 'cover',
                              border: '2px solid var(--studio-border)',
                              flexShrink: 0,
                            }}
                          />
                        ) : (
                          <div
                            style={{
                              width: 44,
                              height: 44,
                              borderRadius: '50%',
                              backgroundColor: 'var(--studio-accent, #4d6bfe)',
                              color: '#fff',
                              display: 'flex',
                              alignItems: 'center',
                              justifyContent: 'center',
                              fontWeight: 700,
                              fontSize: 17,
                              flexShrink: 0,
                            }}
                          >
                            {(dsAccount.profile?.name || dsAccount.profile?.contact || 'D').slice(0, 1).toUpperCase()}
                          </div>
                        )}

                        <div style={{ display: 'flex', flexDirection: 'column', gap: 3, minWidth: 0 }}>
                          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                            <Text weight="semibold" size={400}>
                              {dsAccount.profile?.name || dsAccount.profile?.contact || 'DeepSeek Account'}
                            </Text>
                            <StatusPill tone="success">
                              {t('ai.settings.dsSignedInPill', '已登录')}
                            </StatusPill>
                          </div>
                          <div
                            style={{
                              display: 'flex',
                              alignItems: 'center',
                              gap: 8,
                              fontSize: 12,
                              color: 'var(--studio-text-muted)',
                            }}
                          >
                            {dsAccount.profile?.contact ? <span>{dsAccount.profile.contact}</span> : null}
                            {dsAccount.profile?.contact && dsAccount.profile?.id ? <span>·</span> : null}
                            {dsAccount.profile?.id ? (
                              <button
                                type="button"
                                title={dsAccount.profile.id}
                                onClick={() => {
                                  void navigator.clipboard?.writeText(dsAccount.profile!.id);
                                  showToast('info', t('ai.settings.dsCopiedId', '已复制账号 ID'));
                                }}
                                style={{
                                  border: 'none',
                                  background: 'transparent',
                                  color: 'inherit',
                                  padding: 0,
                                  cursor: 'pointer',
                                  fontFamily: 'Consolas, monospace',
                                  fontSize: 11.5,
                                }}
                              >
                                ID {shortId(dsAccount.profile.id)}
                              </button>
                            ) : null}
                          </div>
                        </div>
                      </div>

                      <div style={{ display: 'flex', alignItems: 'center', gap: 16, flexShrink: 0 }}>
                        {dsPrimaryBalance ? (
                          <div style={{ textAlign: 'right', lineHeight: 1.3 }}>
                            <div style={{ fontSize: 19, fontWeight: 700, fontVariantNumeric: 'tabular-nums' }}>
                              {`${dsPrimaryBalance.currency === 'CNY' ? '¥' : dsPrimaryBalance.currency === 'USD' ? '$' : `${dsPrimaryBalance.currency} `}${dsPrimaryBalance.totalBalance}`}
                            </div>
                            <div style={{ fontSize: 11, color: 'var(--studio-text-muted)' }}>
                              {`${t('ai.settings.deepseekTopUp', '充值')} ${dsPrimaryBalance.toppedUpBalance} · ${t('ai.settings.deepseekGranted', '赠金')} ${dsPrimaryBalance.grantedBalance}`}
                            </div>
                          </div>
                        ) : loadingDsAccount ? (
                          <Spinner size="tiny" />
                        ) : null}

                        <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
                          <Button
                            size="small"
                            appearance="subtle"
                            icon={loadingDsAccount ? <Spinner size="extra-tiny" /> : <RefreshIcon size={12} />}
                            disabled={loadingDsAccount}
                            onClick={() => void refreshDeepSeekAccount({ fetchDetails: true, forceRefresh: true, silent: false })}
                          >
                            {t('common.refresh', '刷新')}
                          </Button>
                          <Button
                            size="small"
                            appearance="subtle"
                            icon={<ExternalLinkIcon size={11} />}
                            onClick={() => window.open(dsAccount.links?.topUpUrl || 'https://platform.deepseek.com/top_up', '_blank')}
                          >
                            {t('ai.settings.deepseekTopUpLink', '充值')}
                          </Button>
                          <Button
                            size="small"
                            appearance="subtle"
                            disabled={dsSigningOut}
                            onClick={() => void handleDeepSeekSignOut()}
                          >
                            {t('ai.settings.dsSignOut', '退出')}
                          </Button>
                        </div>
                      </div>
                    </>
                  ) : dsAttemptActive ? (
                    <>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                        <Spinner size="tiny" />
                        <Text size={200}>
                          {dsAccount?.attempt?.phase === 'exchanging'
                            ? t('ai.settings.dsPhaseExchanging', '正在交换登录凭据并同步资料…')
                            : t('ai.settings.dsPhaseWaiting', '等待系统浏览器完成 DeepSeek 账号授权…')}
                        </Text>
                      </div>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                        {dsAccount?.attempt?.authorizeUrl ? (
                          <>
                            <Button
                              size="small"
                              appearance="secondary"
                              icon={<ExternalLinkIcon size={11} />}
                              onClick={() => window.open(dsAccount.attempt!.authorizeUrl, '_blank')}
                            >
                              {t('ai.settings.dsOpenAuthPage', '打开授权页')}
                            </Button>
                            <Button
                              size="small"
                              appearance="subtle"
                              onClick={() => {
                                void navigator.clipboard?.writeText(dsAccount.attempt!.authorizeUrl);
                                showToast('info', t('ai.settings.dsCopiedUrl', '已复制授权链接'));
                              }}
                            >
                              {t('ai.settings.dsCopyUrl', '复制链接')}
                            </Button>
                          </>
                        ) : null}
                        <Button size="small" appearance="subtle" onClick={() => void handleDeepSeekCancelSignIn()}>
                          {t('common.cancel', '取消')}
                        </Button>
                      </div>
                    </>
                  ) : (
                    <>
                      <div style={{ display: 'flex', flexDirection: 'column', gap: 4, flex: 1, minWidth: 200 }}>
                        <Text size={200} style={{ color: 'var(--studio-text-muted)' }}>
                          {dsAccount?.keyringLocked
                            ? t('ai.settings.dsUnlockHint', '系统密钥库当前已锁定，点击下方按钮解锁并同步 DeepSeek 账号，或重新登录。')
                            : t('ai.settings.dsSsoHint', '通过系统浏览器登录 DeepSeek 官方账号（DSH PKCE 协议），免填 API Key，自动显示头像、账号 ID 与充值/赠金余额。')}
                        </Text>
                        {dsAccount?.sessionExpired ? (
                          <Text size={200} style={{ color: 'var(--studio-warning, #d97706)' }}>
                            {t('ai.settings.dsSessionExpired', 'DeepSeek 登录会话已过期，请重新登录')}
                          </Text>
                        ) : null}
                        {dsAccount?.attempt?.phase === 'failed' && dsAccount.attempt.error ? (
                          <Text size={200} style={{ color: 'var(--studio-danger, #ef4444)' }}>
                            {dsAccount.attempt.error}
                          </Text>
                        ) : null}
                      </div>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexShrink: 0 }}>
                        {dsAccount?.keyringLocked ? (
                          <Button
                            size="small"
                            appearance="secondary"
                            disabled={loadingDsAccount}
                            onClick={() => void refreshDeepSeekAccount({ fetchDetails: true, forceRefresh: true, silent: false })}
                          >
                            {t('ai.settings.dsUnlockBtn', '解锁并同步')}
                          </Button>
                        ) : null}
                        <Button
                          size="small"
                          appearance="primary"
                          disabled={dsSigningIn}
                          onClick={() => void handleDeepSeekSignIn()}
                        >
                          {dsSigningIn
                            ? t('ai.settings.dsSigningInBtn', '正在打开浏览器…')
                            : t('ai.settings.dsSignInBtn', '使用 DeepSeek 账号登录')}
                        </Button>
                      </div>
                    </>
                  )}
                </div>
              ) : (
                <div className={styles.credCard}>
                  <div className={styles.credGrid}>
                    <div className={styles.fieldCol}>
                      <div className={styles.fieldHead}>
                        <span style={{ fontWeight: 600 }}>{t('ai.settings.apiKey', 'API Key')}</span>
                        {selectedProvider.hasApiKey ? (
                          <span style={{ fontSize: 11.5, color: 'var(--studio-success, #22c55e)' }}>
                            {selectedProvider.apiKeyMasked}
                          </span>
                        ) : (
                          <span style={{ fontSize: 11.5, color: 'var(--studio-text-muted)' }}>
                            {selectedProvider.requiresApiKey
                              ? t('ai.settings.unconfigured', '未填写')
                              : t('ai.settings.apiKeyOptional', '可选')}
                          </span>
                        )}
                      </div>
                      <div style={{ display: 'flex', gap: 6 }}>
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
                            if (e.key === 'Enter' && draftApiKey.trim()) void persistProvider();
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
                        <span style={{ fontWeight: 600 }}>{t('ai.settings.baseUrl', 'API Base URL')}</span>
                        <span style={{ fontSize: 11.5, color: 'var(--studio-text-muted)' }}>
                          {t('ai.settings.autoSaveHint', '失焦自动保存')}
                        </span>
                      </div>
                      <div style={{ display: 'flex', gap: 6 }}>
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

                  {selectedProvider.id === 'deepseek' ? (
                    <div
                      style={{
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'space-between',
                        gap: 10,
                        paddingTop: 8,
                        borderTop: '1px solid var(--studio-border)',
                        fontSize: 12,
                      }}
                    >
                      <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
                        <Text weight="semibold" size={200}>
                          {t('ai.settings.deepseekBalanceTitle', 'DeepSeek 官方余额')}
                        </Text>
                        {loadingDsBalance ? (
                          <Spinner size="extra-tiny" />
                        ) : !selectedProvider.hasApiKey ? (
                          <Text size={200} style={{ color: 'var(--studio-text-muted)' }}>
                            {t('ai.settings.deepseekNeedKey', '填写 API Key 后查询余额，或切换上方「账号登录 (SSO)」')}
                          </Text>
                        ) : dsBalance?.ok ? (
                          dsBalance.balances.map((b, i) => (
                            <span key={i} style={{ fontVariantNumeric: 'tabular-nums' }}>
                              <strong>
                                {`${b.currency === 'CNY' ? '¥' : b.currency === 'USD' ? '$' : `${b.currency} `}${b.totalBalance}`}
                              </strong>
                              <span style={{ color: 'var(--studio-text-muted)', marginLeft: 6 }}>
                                {`${t('ai.settings.deepseekTopUp', '充值')} ${b.toppedUpBalance} · ${t('ai.settings.deepseekGranted', '赠金')} ${b.grantedBalance}`}
                              </span>
                            </span>
                          ))
                        ) : dsBalance?.error ? (
                          <Text size={200} style={{ color: 'var(--studio-danger, #ef4444)' }}>
                            {dsBalance.error}
                          </Text>
                        ) : null}
                      </div>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
                        {selectedProvider.hasApiKey ? (
                          <Button
                            size="small"
                            appearance="subtle"
                            icon={<RefreshIcon size={11} />}
                            disabled={loadingDsBalance}
                            onClick={() => void refreshDeepSeekBalance(false)}
                          >
                            {t('common.refresh', '刷新')}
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
                </div>
              )}

              {/* Grouped Model Catalog */}
              <div className={styles.modelSection}>
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 8, flexShrink: 0 }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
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
                          style={{ padding: '2px 8px', fontSize: 11.5 }}
                          onClick={() => setCapFilter(id)}
                        >
                          {label}
                        </button>
                      ))}
                    </div>
                  </div>

                  <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                    <Input
                      size="small"
                      style={{ width: 164 }}
                      contentBefore={<SearchIcon size={12} />}
                      value={modelQuery}
                      placeholder={t('ai.settings.searchModels', '筛选模型…')}
                      onChange={(_e, d) => setModelQuery(d.value)}
                    />
                    <Button
                      size="small"
                      appearance="subtle"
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
                      onClick={() => setAddModelModalOpen(true)}
                    >
                      {t('ai.settings.addModel', '添加')}
                    </Button>
                  </div>
                </div>

                <div className={styles.modelList}>
                  {testWarning ? (
                    <div
                      style={{
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'space-between',
                        gap: 10,
                        padding: '8px 12px',
                        borderRadius: 8,
                        backgroundColor: 'color-mix(in srgb, var(--studio-warning, #d97706) 12%, var(--studio-card-bg))',
                        border: '1px solid color-mix(in srgb, var(--studio-warning, #d97706) 45%, transparent)',
                        marginBottom: 4,
                      }}
                    >
                      <div style={{ display: 'flex', flexDirection: 'column', gap: 2, flex: 1, minWidth: 0 }}>
                        <Text weight="semibold" size={200} style={{ color: 'var(--studio-warning, #d97706)' }}>
                          {t('ai.settings.testWarnTitle', '模型测试消息无响应：{{model}}', {
                            model: `${testWarning.provider}/${testWarning.model}`,
                          })}
                        </Text>
                        <Text
                          size={100}
                          style={{
                            color: 'var(--studio-text-muted)',
                            wordBreak: 'break-word',
                          }}
                        >
                          {testWarning.error}
                        </Text>
                      </div>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 4, flexShrink: 0 }}>
                        <Button
                          size="small"
                          appearance="secondary"
                          disabled={testingModelKey !== null}
                          onClick={() => void handlePingModel(testWarning.provider, testWarning.model)}
                        >
                          {t('ai.settings.retryTest', '重试')}
                        </Button>
                        <Button
                          size="small"
                          appearance="subtle"
                          icon={<CloseIcon size={12} />}
                          onClick={() => setTestWarning(null)}
                        />
                      </div>
                    </div>
                  ) : null}

                  {filteredModels.length === 0 ? (
                    <Text size={200} style={{ color: 'var(--studio-text-muted)', padding: '24px 4px', textAlign: 'center' }}>
                      {t('ai.settings.noModels', '暂无匹配模型，可点击「拉取 /models」或进入「参数与同步」同步 models.dev。')}
                    </Text>
                  ) : (
                    <>
                      {recentModels.map((m) => renderModelRow(m))}
                      {legacyModels.length > 0 ? (
                        <div style={{ display: 'flex', flexDirection: 'column', gap: 6, marginTop: recentModels.length > 0 ? 6 : 0 }}>
                          <button
                            type="button"
                            onClick={() => setShowLegacyModels((v) => !v)}
                            style={{
                              display: 'flex',
                              alignItems: 'center',
                              justifyContent: 'space-between',
                              gap: 8,
                              padding: '7px 10px',
                              borderRadius: 8,
                              border: '1px dashed var(--studio-border-strong)',
                              backgroundColor: 'var(--studio-card-subtle)',
                              color: 'var(--studio-text-muted)',
                              fontSize: 12,
                              fontWeight: 500,
                              cursor: 'pointer',
                              textAlign: 'left',
                            }}
                          >
                            <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                              {showLegacyModels || Boolean(modelQuery.trim()) ? (
                                <ChevronDownIcon size={12} />
                              ) : (
                                <ChevronRightIcon size={12} />
                              )}
                              {t('ai.settings.legacyModelsToggle', '较早模型（2026 年前 · {{count}} 个）', {
                                count: legacyModels.length,
                              })}
                            </span>
                            <span style={{ fontSize: 11 }}>
                              {showLegacyModels || Boolean(modelQuery.trim())
                                ? t('ai.settings.collapse', '收起')
                                : t('ai.settings.expand', '展开')}
                            </span>
                          </button>
                          {showLegacyModels || Boolean(modelQuery.trim())
                            ? legacyModels.map((m) => renderModelRow(m))
                            : null}
                        </div>
                      ) : null}
                      {otherModels.length > 0 ? (
                        <div style={{ display: 'flex', flexDirection: 'column', gap: 6, marginTop: recentModels.length > 0 || legacyModels.length > 0 ? 6 : 0 }}>
                          <button
                            type="button"
                            onClick={() => setShowOtherModels((v) => !v)}
                            style={{
                              display: 'flex',
                              alignItems: 'center',
                              justifyContent: 'space-between',
                              gap: 8,
                              padding: '7px 10px',
                              borderRadius: 8,
                              border: '1px dashed var(--studio-border-strong)',
                              backgroundColor: 'var(--studio-card-subtle)',
                              color: 'var(--studio-text-muted)',
                              fontSize: 12,
                              fontWeight: 500,
                              cursor: 'pointer',
                              textAlign: 'left',
                            }}
                          >
                            <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                              {showOtherModels || Boolean(modelQuery.trim()) ? (
                                <ChevronDownIcon size={12} />
                              ) : (
                                <ChevronRightIcon size={12} />
                              )}
                              {t('ai.settings.otherModelsToggle', '其他模型（无发布日期 · {{count}} 个）', {
                                count: otherModels.length,
                              })}
                            </span>
                            <span style={{ fontSize: 11 }}>
                              {showOtherModels || Boolean(modelQuery.trim())
                                ? t('ai.settings.collapse', '收起')
                                : t('ai.settings.expand', '展开')}
                            </span>
                          </button>
                          {showOtherModels || Boolean(modelQuery.trim())
                            ? otherModels.map((m) => renderModelRow(m))
                            : null}
                        </div>
                      ) : null}
                    </>
                  )}
                </div>
              </div>
            </div>
          ) : null}
        </StudioCard>
      </div>

      {/* Rich Full-Featured Usage & Billing Modal */}
      <AiUsageModal
        open={usageModalOpen}
        onClose={() => setUsageModalOpen(false)}
        usage={usageSummary}
        dsAccount={dsAccount}
        onRefresh={loadUsage}
        onReset={handleResetUsage}
        resetting={resettingUsage}
      />

      {/* Advanced Model Parameters, Fast Role & Catalog Sync Modal */}
      <AiAdvancedParamsModal
        open={paramsModalOpen}
        onClose={() => setParamsModalOpen(false)}
        catalog={catalog}
        fastKey={fastKey}
        roleSelectOptions={roleSelectOptions}
        onAssignFast={async (val) => {
          if (!val) {
            await handleAssignRole('fast', '', '');
            return;
          }
          const parsed = parseRoleKey(val);
          if (parsed.provider && parsed.model) {
            await handleAssignRole('fast', parsed.provider, parsed.model);
          }
        }}
        onSaveParams={handleSaveGlobalParams}
        onSyncModelsDev={handleSyncModelsDev}
        syncingDev={syncingDev}
        onImportOmp={handleImportOmp}
        importingOmp={importingOmp}
      />

      {/* Custom Provider Modal */}
      <AiCustomProviderModal
        open={customProvModalOpen}
        onClose={() => setCustomProvModalOpen(false)}
        saving={saving}
        onCreate={handleCreateCustomProvider}
      />

      {/* Provider Protocol & Headers Modal */}
      <AiProviderAdvancedModal
        open={provAdvModalOpen}
        onClose={() => setProvAdvModalOpen(false)}
        provider={selectedProvider}
        saving={saving}
        onSave={async (payload) => {
          await persistProvider(payload);
          setProvAdvModalOpen(false);
        }}
        onDelete={handleDeleteCustomProvider}
      />

      {/* Manual Add Model Modal */}
      <AiAddModelModal
        open={addModelModalOpen}
        onClose={() => setAddModelModalOpen(false)}
        providerName={selectedProvider?.name || ''}
        onAdd={handleAddManualModel}
      />

      {/* Floating Toast */}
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
