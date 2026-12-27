/**
 * Full-featured AI Usage & Billing Analytics Modal.
 *
 * Opened on demand from the compact spend pill in the AI Settings header.
 * Visualizes estimated spend (CNY + USD), token composition (input / cache hit /
 * output), cache hit ratio, DeepSeek account balance context, per-model &
 * per-provider share bars, recent call history, and JSON/CSV export.
 */
import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import {
  Button,
  Dialog,
  DialogBody,
  DialogContent,
  DialogSurface,
  DialogTitle,
  makeStyles,
  Spinner,
  Text,
} from '@fluentui/react-components';
import { CloseIcon, ExternalLinkIcon, RefreshIcon } from '../../components/Icons';
import { StatusPill } from '../../components/StudioPrimitives';
import type { AiUsageSummary, DeepSeekAccountStatus } from '../../rpc/schema';

const useStyles = makeStyles({
  kpiGrid: {
    display: 'grid',
    gridTemplateColumns: 'repeat(4, minmax(0, 1fr))',
    gap: '10px',
  },
  kpiCard: {
    display: 'flex',
    flexDirection: 'column',
    gap: '4px',
    padding: '12px 14px',
    borderRadius: '10px',
    backgroundColor: 'var(--studio-card-subtle)',
    border: '1px solid var(--studio-border)',
    minWidth: 0,
  },
  kpiLabel: {
    fontSize: '11.5px',
    color: 'var(--studio-text-muted)',
  },
  kpiValue: {
    fontSize: '20px',
    fontWeight: 700,
    fontVariantNumeric: 'tabular-nums',
    lineHeight: 1.2,
  },
  kpiSub: {
    fontSize: '11px',
    color: 'var(--studio-text-muted)',
    overflow: 'hidden',
    textOverflow: 'ellipsis',
    whiteSpace: 'nowrap',
  },
  tokenBarWrap: {
    display: 'flex',
    flexDirection: 'column',
    gap: '8px',
    padding: '12px 14px',
    borderRadius: '10px',
    backgroundColor: 'var(--studio-card-subtle)',
    border: '1px solid var(--studio-border)',
  },
  stackedBar: {
    display: 'flex',
    width: '100%',
    height: '8px',
    borderRadius: '999px',
    overflow: 'hidden',
    backgroundColor: 'var(--studio-border)',
  },
  legendRow: {
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: '12px',
    flexWrap: 'wrap',
    fontSize: '11.5px',
    color: 'var(--studio-text-muted)',
  },
  legendItem: {
    display: 'inline-flex',
    alignItems: 'center',
    gap: '6px',
  },
  swatch: {
    width: '8px',
    height: '8px',
    borderRadius: '2px',
    flexShrink: 0,
  },
  sectionList: {
    display: 'flex',
    flexDirection: 'column',
    gap: '8px',
  },
  barRow: {
    display: 'flex',
    flexDirection: 'column',
    gap: '5px',
    padding: '10px 12px',
    borderRadius: '8px',
    backgroundColor: 'var(--studio-card-subtle)',
    border: '1px solid var(--studio-border)',
  },
  barTrack: {
    width: '100%',
    height: '5px',
    borderRadius: '999px',
    backgroundColor: 'var(--studio-border)',
    overflow: 'hidden',
  },
  barFill: {
    height: '100%',
    borderRadius: '999px',
    backgroundColor: 'var(--studio-accent, #4d6bfe)',
    transition: 'width 0.25s ease',
  },
  tableWrap: {
    borderRadius: '8px',
    border: '1px solid var(--studio-border)',
    overflow: 'hidden',
  },
  table: {
    width: '100%',
    borderCollapse: 'collapse',
    fontSize: '12px',
  },
  th: {
    textAlign: 'left',
    padding: '8px 10px',
    fontSize: '11px',
    fontWeight: 600,
    color: 'var(--studio-text-muted)',
    backgroundColor: 'var(--studio-card-subtle)',
    borderBottom: '1px solid var(--studio-border)',
    whiteSpace: 'nowrap',
  },
  td: {
    padding: '8px 10px',
    borderBottom: '1px solid var(--studio-border)',
    fontVariantNumeric: 'tabular-nums',
  },
  footer: {
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: '10px',
    padding: '10px 16px',
    borderTop: '1px solid var(--studio-border)',
    backgroundColor: 'var(--studio-card-subtle)',
    flexWrap: 'wrap',
  },
});

function fmtTokens(n: number): string {
  if (!n || n <= 0) return '0';
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(2)}M`;
  if (n >= 1000) return `${(n / 1000).toFixed(1)}K`;
  return n.toLocaleString();
}

function fmtTimestamp(iso: string): string {
  if (!iso) return '-';
  try {
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return iso.slice(0, 16);
    const pad = (x: number) => String(x).padStart(2, '0');
    return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  } catch {
    return iso.slice(0, 16);
  }
}

export interface AiUsageModalProps {
  open: boolean;
  onClose: () => void;
  usage: AiUsageSummary | null;
  dsAccount: DeepSeekAccountStatus | null;
  onRefresh: () => Promise<void>;
  onReset: () => Promise<void>;
  resetting: boolean;
}

export function AiUsageModal({
  open,
  onClose,
  usage,
  dsAccount,
  onRefresh,
  onReset,
  resetting,
}: AiUsageModalProps) {
  const styles = useStyles();
  const { t } = useTranslation();
  const [tab, setTab] = useState<'models' | 'providers' | 'recent'>('models');
  const [refreshing, setRefreshing] = useState(false);
  const [confirmReset, setConfirmReset] = useState(false);

  const summary = usage ?? {
    runs: 0,
    requests: 0,
    inputTokens: 0,
    outputTokens: 0,
    cacheReadTokens: 0,
    totalTokens: 0,
    costUsd: 0,
    costCny: 0,
    usdToCnyRate: 7.25,
    byProvider: [],
    byModel: [],
    recent: [],
  };

  const tokenStats = useMemo(() => {
    const cache = Math.max(0, summary.cacheReadTokens);
    const rawIn = Math.max(0, summary.inputTokens);
    const uncachedIn = Math.max(0, rawIn - cache);
    const out = Math.max(0, summary.outputTokens);
    const denom = Math.max(1, uncachedIn + cache + out);
    const cacheRate = rawIn > 0 ? Math.min(100, (cache / rawIn) * 100) : 0;
    return {
      uncachedIn,
      cache,
      out,
      uncachedPct: (uncachedIn / denom) * 100,
      cachePct: (cache / denom) * 100,
      outPct: (out / denom) * 100,
      cacheRate,
    };
  }, [summary]);

  const maxModelTokens = Math.max(1, ...summary.byModel.map((m) => m.totalTokens || 0));
  const maxProvTokens = Math.max(1, ...summary.byProvider.map((p) => p.totalTokens || 0));
  const avgCostCny = summary.runs > 0 ? summary.costCny / summary.runs : 0;
  const avgTokensPerRun = summary.runs > 0 ? Math.round(summary.totalTokens / summary.runs) : 0;
  const dsPrimary = dsAccount?.signedIn ? dsAccount.balance?.balances?.[0] : null;

  const handleExport = (format: 'json' | 'csv') => {
    let content = '';
    let mime = 'application/json';
    let ext = 'json';
    if (format === 'json') {
      content = JSON.stringify(summary, null, 2);
    } else {
      mime = 'text/csv;charset=utf-8';
      ext = 'csv';
      const header = 'timestamp,kind,modName,provider,model,inputTokens,cacheReadTokens,outputTokens,totalTokens,requests,costUsd,costCny';
      const rows = summary.recent.map((r) =>
        [
          r.timestamp,
          r.kind,
          `"${String(r.modName || '').replace(/"/g, '""')}"`,
          r.provider,
          r.model,
          r.inputTokens,
          r.cacheReadTokens,
          r.outputTokens,
          r.totalTokens,
          r.requests,
          r.costUsd,
          r.costCny,
        ].join(','),
      );
      content = `\uFEFF${header}\n${rows.join('\n')}`;
    }
    const blob = new Blob([content], { type: mime });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `endfield-studio-ai-usage.${ext}`;
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <Dialog open={open} onOpenChange={(_e, d) => !d.open && onClose()}>
      <DialogSurface
        style={{
          maxWidth: '820px',
          width: 'min(820px, 92vw)',
          height: 'min(660px, 86vh)',
          maxHeight: '86vh',
          padding: 0,
          overflow: 'hidden',
          display: 'flex',
          flexDirection: 'column',
          borderRadius: 'var(--studio-r-panel, 12px)',
          backgroundColor: 'var(--studio-card-bg)',
          border: '1px solid var(--studio-border-strong, var(--studio-border))',
        }}
      >
        <DialogBody
          style={{
            display: 'flex',
            flexDirection: 'column',
            flex: 1,
            minHeight: 0,
            height: '100%',
            padding: 0,
            gap: 0,
            overflow: 'hidden',
          }}
        >
          <div className="studio-ai-modal-head">
            <DialogTitle style={{ margin: 0, flex: 1 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                <span>{t('ai.usageModal.title', 'AI 用量与计费统计')}</span>
                <Text size={200} style={{ color: 'var(--studio-text-muted)', fontWeight: 400 }}>
                  {t('ai.usageModal.rateHint', '基于 genai-prices 离线费率 · 1 USD ≈ ¥{{rate}}', {
                    rate: summary.usdToCnyRate,
                  })}
                </Text>
              </div>
            </DialogTitle>
            <Button
              appearance="subtle"
              size="small"
              icon={<CloseIcon size={14} />}
              onClick={onClose}
              aria-label={t('common.close', '关闭')}
            />
          </div>

          <DialogContent
            style={{
              flex: 1,
              minHeight: 0,
              overflowY: 'auto',
              display: 'flex',
              flexDirection: 'column',
              gap: '14px',
              padding: '16px',
            }}
          >
            {/* 4 KPI Summary Cards */}
            <div className={styles.kpiGrid}>
              <div className={styles.kpiCard}>
                <span className={styles.kpiLabel}>{t('ai.usageModal.kpiSpend', '累计预估费用')}</span>
                <span className={styles.kpiValue}>¥{summary.costCny.toFixed(3)}</span>
                <span className={styles.kpiSub}>
                  ≈ ${summary.costUsd.toFixed(4)} · {t('ai.usageModal.avgPerRun', '均 ¥{{v}}/次', { v: avgCostCny.toFixed(3) })}
                </span>
              </div>

              <div className={styles.kpiCard}>
                <span className={styles.kpiLabel}>{t('ai.usageModal.kpiTokens', 'Token 总消耗')}</span>
                <span className={styles.kpiValue}>{fmtTokens(summary.totalTokens)}</span>
                <span className={styles.kpiSub}>
                  {t('ai.usageModal.avgTokens', '均 {{n}}/次 · 缓存命中 {{p}}%', {
                    n: fmtTokens(avgTokensPerRun),
                    p: tokenStats.cacheRate.toFixed(0),
                  })}
                </span>
              </div>

              <div className={styles.kpiCard}>
                <span className={styles.kpiLabel}>{t('ai.usageModal.kpiRuns', '诊断与追问')}</span>
                <span className={styles.kpiValue}>{summary.runs}</span>
                <span className={styles.kpiSub}>
                  {t('ai.usageModal.kpiReqs', '共 {{n}} 次模型轮次请求', { n: summary.requests })}
                </span>
              </div>

              <div className={styles.kpiCard}>
                <span className={styles.kpiLabel}>
                  {dsPrimary
                    ? t('ai.usageModal.kpiDsBalance', 'DeepSeek 账户余额')
                    : t('ai.usageModal.kpiTopModel', '主力模型')}
                </span>
                {dsPrimary ? (
                  <>
                    <span className={styles.kpiValue}>
                      {`${dsPrimary.currency === 'CNY' ? '¥' : dsPrimary.currency === 'USD' ? '$' : `${dsPrimary.currency} `}${dsPrimary.totalBalance}`}
                    </span>
                    <span className={styles.kpiSub}>
                      {`${t('ai.settings.deepseekTopUp', '充值')} ${dsPrimary.toppedUpBalance} · ${t('ai.settings.deepseekGranted', '赠金')} ${dsPrimary.grantedBalance}`}
                    </span>
                  </>
                ) : (
                  <>
                    <span className={styles.kpiValue} style={{ fontSize: 15, marginTop: 3 }}>
                      {summary.byModel[0]?.model || '-'}
                    </span>
                    <span className={styles.kpiSub}>
                      {summary.byModel[0]
                        ? `${fmtTokens(summary.byModel[0].totalTokens)} tokens`
                        : t('ai.usageModal.noRunsYet', '暂无调用记录')}
                    </span>
                  </>
                )}
              </div>
            </div>

            {/* Token Composition Visual Stacked Bar */}
            <div className={styles.tokenBarWrap}>
              <div className={styles.legendRow}>
                <Text weight="semibold" size={200} style={{ color: 'var(--studio-text)' }}>
                  {t('ai.usageModal.tokenComposition', 'Token 构成')}
                </Text>
                <div style={{ display: 'flex', alignItems: 'center', gap: 14, flexWrap: 'wrap' }}>
                  <span className={styles.legendItem}>
                    <span className={styles.swatch} style={{ backgroundColor: '#4d6bfe' }} />
                    {t('ai.usageModal.uncachedIn', '未缓存输入')} {fmtTokens(tokenStats.uncachedIn)}
                  </span>
                  <span className={styles.legendItem}>
                    <span className={styles.swatch} style={{ backgroundColor: '#22c55e' }} />
                    {t('ai.usageModal.cacheHit', '缓存命中')} {fmtTokens(tokenStats.cache)} ({tokenStats.cacheRate.toFixed(0)}%)
                  </span>
                  <span className={styles.legendItem}>
                    <span className={styles.swatch} style={{ backgroundColor: '#eab308' }} />
                    {t('ai.usageModal.outputTok', '输出生成')} {fmtTokens(tokenStats.out)}
                  </span>
                </div>
              </div>
              <div className={styles.stackedBar}>
                {summary.totalTokens > 0 ? (
                  <>
                    <div style={{ width: `${tokenStats.uncachedPct}%`, backgroundColor: '#4d6bfe' }} />
                    <div style={{ width: `${tokenStats.cachePct}%`, backgroundColor: '#22c55e' }} />
                    <div style={{ width: `${tokenStats.outPct}%`, backgroundColor: '#eab308' }} />
                  </>
                ) : null}
              </div>
            </div>

            {/* Breakdown Switcher */}
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
              <div className="studio-seg-group">
                {(
                  [
                    ['models', t('ai.usageModal.tabModels', '按模型 ({{n}})', { n: summary.byModel.length })],
                    ['providers', t('ai.usageModal.tabProviders', '按提供方 ({{n}})', { n: summary.byProvider.length })],
                    ['recent', t('ai.usageModal.tabRecent', '最近明细 ({{n}})', { n: summary.recent.length })],
                  ] as ['models' | 'providers' | 'recent', string][]
                ).map(([id, label]) => (
                  <button
                    key={id}
                    type="button"
                    className={tab === id ? 'studio-seg-btn studio-seg-btn-active' : 'studio-seg-btn'}
                    style={{ padding: '4px 12px', fontSize: 12 }}
                    onClick={() => setTab(id)}
                  >
                    {label}
                  </button>
                ))}
              </div>

              {dsAccount?.signedIn ? (
                <div style={{ display: 'flex', gap: 4 }}>
                  <Button
                    size="small"
                    appearance="subtle"
                    icon={<ExternalLinkIcon size={11} />}
                    onClick={() => window.open(dsAccount.links?.usageUrl || 'https://platform.deepseek.com/usage', '_blank')}
                  >
                    {t('ai.usageModal.openOfficialUsage', 'DeepSeek 官方账单')}
                  </Button>
                  <Button
                    size="small"
                    appearance="subtle"
                    icon={<ExternalLinkIcon size={11} />}
                    onClick={() => window.open(dsAccount.links?.topUpUrl || 'https://platform.deepseek.com/top_up', '_blank')}
                  >
                    {t('ai.settings.deepseekTopUpLink', '充值')}
                  </Button>
                </div>
              ) : null}
            </div>

            {/* Tab Content */}
            {tab === 'models' ? (
              summary.byModel.length === 0 ? (
                <Text size={200} style={{ color: 'var(--studio-text-muted)', padding: '24px 8px', textAlign: 'center' }}>
                  {t('ai.usageModal.emptyHint', '尚无 AI 诊断调用记录。在转换页使用「AI 诊断」后会自动统计每次消耗与预估费用。')}
                </Text>
              ) : (
                <div className={styles.sectionList}>
                  {summary.byModel.map((m) => {
                    const pct = Math.max(2, Math.round((m.totalTokens / maxModelTokens) * 100));
                    return (
                      <div key={`${m.provider}::${m.model}`} className={styles.barRow}>
                        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10 }}>
                          <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
                            <Text weight="semibold" size={200}>{m.model || m.provider}</Text>
                            <Text size={100} style={{ color: 'var(--studio-text-muted)' }}>{m.provider}</Text>
                          </div>
                          <div style={{ display: 'flex', alignItems: 'center', gap: 12, fontSize: 12, fontVariantNumeric: 'tabular-nums' }}>
                            <span style={{ color: 'var(--studio-text-muted)' }}>
                              {m.runs} 次 · {fmtTokens(m.totalTokens)} tokens
                            </span>
                            <Text weight="semibold" size={200}>
                              ¥{m.costCny.toFixed(3)} (${m.costUsd.toFixed(4)})
                            </Text>
                          </div>
                        </div>
                        <div className={styles.barTrack}>
                          <div className={styles.barFill} style={{ width: `${pct}%` }} />
                        </div>
                      </div>
                    );
                  })}
                </div>
              )
            ) : tab === 'providers' ? (
              summary.byProvider.length === 0 ? (
                <Text size={200} style={{ color: 'var(--studio-text-muted)', padding: '24px 8px', textAlign: 'center' }}>
                  {t('ai.usageModal.emptyHint', '尚无 AI 诊断调用记录。在转换页使用「AI 诊断」后会自动统计每次消耗与预估费用。')}
                </Text>
              ) : (
                <div className={styles.sectionList}>
                  {summary.byProvider.map((p) => {
                    const pct = Math.max(2, Math.round((p.totalTokens / maxProvTokens) * 100));
                    return (
                      <div key={p.provider} className={styles.barRow}>
                        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10 }}>
                          <Text weight="semibold" size={200}>{p.provider}</Text>
                          <div style={{ display: 'flex', alignItems: 'center', gap: 12, fontSize: 12, fontVariantNumeric: 'tabular-nums' }}>
                            <span style={{ color: 'var(--studio-text-muted)' }}>
                              {p.runs} 次 · {p.requests} reqs · {fmtTokens(p.totalTokens)}
                            </span>
                            <Text weight="semibold" size={200}>
                              ¥{p.costCny.toFixed(3)} (${p.costUsd.toFixed(4)})
                            </Text>
                          </div>
                        </div>
                        <div className={styles.barTrack}>
                          <div className={styles.barFill} style={{ width: `${pct}%` }} />
                        </div>
                      </div>
                    );
                  })}
                </div>
              )
            ) : summary.recent.length === 0 ? (
              <Text size={200} style={{ color: 'var(--studio-text-muted)', padding: '24px 8px', textAlign: 'center' }}>
                {t('ai.usageModal.emptyHint', '尚无 AI 诊断调用记录。在转换页使用「AI 诊断」后会自动统计每次消耗与预估费用。')}
              </Text>
            ) : (
              <div className={styles.tableWrap}>
                <table className={styles.table}>
                  <thead>
                    <tr>
                      <th className={styles.th}>{t('ai.usageModal.colTime', '时间')}</th>
                      <th className={styles.th}>{t('ai.usageModal.colMod', '模组 / 类型')}</th>
                      <th className={styles.th}>{t('ai.usageModal.colModel', '模型')}</th>
                      <th className={styles.th} style={{ textAlign: 'right' }}>{t('ai.usageModal.colTokens', '输入 / 缓存 / 输出')}</th>
                      <th className={styles.th} style={{ textAlign: 'right' }}>{t('ai.usageModal.colCost', '预估费用')}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {summary.recent.map((r, i) => (
                      <tr key={`${r.timestamp}-${i}`}>
                        <td className={styles.td} style={{ color: 'var(--studio-text-muted)', whiteSpace: 'nowrap' }}>
                          {fmtTimestamp(r.timestamp)}
                        </td>
                        <td className={styles.td}>
                          <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                            <StatusPill tone={r.kind === 'followup' ? 'info' : 'neutral'}>
                              {r.kind === 'followup' ? t('ai.usageModal.kindFollowup', '追问') : t('ai.usageModal.kindDiagnose', '诊断')}
                            </StatusPill>
                            <span style={{ maxWidth: 160, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                              {r.modName || '-'}
                            </span>
                          </div>
                        </td>
                        <td className={styles.td} style={{ fontFamily: 'Consolas, monospace', fontSize: 11.5 }}>
                          {r.model}
                        </td>
                        <td className={styles.td} style={{ textAlign: 'right', color: 'var(--studio-text-muted)', whiteSpace: 'nowrap' }}>
                          {`${fmtTokens(r.inputTokens)} / ${fmtTokens(r.cacheReadTokens)} / ${fmtTokens(r.outputTokens)}`}
                        </td>
                        <td className={styles.td} style={{ textAlign: 'right', fontWeight: 600, whiteSpace: 'nowrap' }}>
                          {r.priced ? `¥${r.costCny.toFixed(4)}` : '-'}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </DialogContent>

          <div className={styles.footer}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <Button
                size="small"
                appearance="subtle"
                icon={refreshing ? <Spinner size="extra-tiny" /> : <RefreshIcon size={12} />}
                disabled={refreshing}
                onClick={() => {
                  setRefreshing(true);
                  void onRefresh().finally(() => setRefreshing(false));
                }}
              >
                {t('common.refresh', '刷新')}
              </Button>
              {summary.runs > 0 ? (
                <>
                  <Button size="small" appearance="subtle" onClick={() => handleExport('csv')}>
                    {t('ai.usageModal.exportCsv', '导出 CSV')}
                  </Button>
                  <Button size="small" appearance="subtle" onClick={() => handleExport('json')}>
                    {t('ai.usageModal.exportJson', '导出 JSON')}
                  </Button>
                </>
              ) : null}
            </div>

            <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              {summary.runs > 0 ? (
                confirmReset ? (
                  <>
                    <Text size={200} style={{ color: 'var(--studio-danger, #ef4444)' }}>
                      {t('ai.usageModal.confirmResetMsg', '确认清空全部本地统计？')}
                    </Text>
                    <Button
                      size="small"
                      appearance="primary"
                      disabled={resetting}
                      onClick={() => {
                        void onReset().finally(() => setConfirmReset(false));
                      }}
                    >
                      {t('common.confirm', '确认')}
                    </Button>
                    <Button size="small" appearance="subtle" onClick={() => setConfirmReset(false)}>
                      {t('common.cancel', '取消')}
                    </Button>
                  </>
                ) : (
                  <Button size="small" appearance="subtle" onClick={() => setConfirmReset(true)}>
                    {t('ai.settings.resetUsage', '重置统计')}
                  </Button>
                )
              ) : null}
              <Button size="small" appearance="secondary" onClick={onClose}>
                {t('common.close', '关闭')}
              </Button>
            </div>
          </div>
        </DialogBody>
      </DialogSurface>
    </Dialog>
  );
}
