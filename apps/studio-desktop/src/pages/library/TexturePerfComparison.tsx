import { useEffect, useMemo, useState, type CSSProperties } from 'react';
import { useTranslation } from 'react-i18next';
import { Button, Checkbox, Field, Input, Spinner } from '@fluentui/react-components';
import { call } from '../../rpc/client';
import type {
  TexturePerfComparison as TexturePerfComparisonResult,
  TexturePerfFileInfo,
  TexturePerfImportResult,
  TexturePerfLogSummary,
  TexturePerfMetricDelta,
  TexturePerfReport,
  TexturePerfSeverity,
  TexturePerfWarning,
} from '../../rpc/schema';

const WARNING_FALLBACKS: Record<string, string> = {
  'report-no-window-metadata':
    'The EFF 2.0.41 report snapshot has no sampling window or scene identifier; comparability depends on your attestation.',
  'report-version-differs': 'The report was written by a different EFF version than 2.0.41.',
  'report-rows-truncated': 'Some report rows were omitted to keep the response bounded.',
  'bucket-count-unexpected': 'The report does not contain the expected eight subsystem buckets.',
  'log-tail-partial': 'Only the tail of the runtime log was read; earlier windows are missing.',
  'log-sampled-window': 'Frame rows are sampled log windows, not a full-session average.',
  'log-actor-aggregate':
    'Stage timings are aggregated across all stage slots and scene actors; the log has no per-actor timing.',
  'log-time-of-day': 'Runtime-log timestamps contain only time of day, not a date or scene identifier.',
  'log-scene-context-unverified': 'The log cannot verify scene, party, camera or view; those are user inputs.',
  'log-actor-no-attribution':
    'Scene-actor rows list names and counts only; the log cannot attribute frame cost to a specific actor.',
  'log-mod-dds-selective':
    'MOD-DDS rows are selective samples of capped, oversized, uncompressed or single-mip textures; encodedBytes is not total VRAM or residency.',
  'log-game-texture-sampled':
    'GAME-TEXTURE-MEMORY peaks come from periodic log samples, not a continuous frame-by-frame maximum.',
  'log-npc-overlay-events':
    'NPC-MOD-OVERLAY rows count log events, not distinct actors or final scene state.',
  'log-control-state-events':
    'CONTROL-STATE rows count log events; they do not describe the current control state.',
  'log-paths-basename': 'Logged roots and file names are reduced to sanitized basenames; parent paths are omitted.',
  'log-no-perf-windows':
    'No performance windows were found. A production build may not emit detailed perf logging.',
  'log-rows-truncated': 'Some log rows were omitted to keep the response bounded.',
  'comparison-single-variable-not-confirmed':
    'Confirm that only the selected variable changed; otherwise no comparison is produced.',
  'comparison-context-user-attested':
    'Scene, party and view are user attestations; EFF reports do not embed scene identifiers.',
  'comparison-requires-reports':
    'Comparison requires two structured EFF report exports; a runtime log cannot be compared as a report.',
  'comparison-mods-hidden': 'Mods were hidden in at least one report; the pair is not comparable.',
  'comparison-in-loading': 'At least one report was captured while loading; the pair is not comparable.',
  'comparison-version-differs': 'The two reports were produced by different EFF versions.',
  'comparison-mixed-formats': 'One report is JSON and the other is TXT; values are still read as exported.',
  'comparison-vram-budget-changed': 'The DXGI VRAM budget differs between reports; VRAM usage is not directly comparable.',
  'comparison-no-frame-measurements': 'At least one report has no frame measurements; no deltas are produced.',
  'comparison-potentially-partial':
    'The exports carry no sampling-window metadata. Treat the comparison as potentially partial.',
  'vram-unavailable': 'VRAM telemetry is unavailable in at least one report; those rows stay blank.',
  'texture-stream-unavailable':
    'Unity texture-streaming telemetry is unavailable in at least one report; those rows stay blank.',
};

const SEVERITY_COLOR: Record<TexturePerfSeverity, string> = {
  info: 'var(--pill-info-fg)',
  warn: 'var(--pill-warn-fg)',
  block: 'var(--pill-err-fg)',
};

const SEVERITY_BG: Record<TexturePerfSeverity, string> = {
  info: 'var(--pill-info-bg)',
  warn: 'var(--pill-warn-bg)',
  block: 'var(--pill-err-bg)',
};

const METRIC_LABELS: Record<string, string> = {
  fps: 'FPS',
  avgFrameMs: 'Average frame time',
  p95FrameMs: 'P95 frame time',
  p99FrameMs: 'P99 frame time',
  p1LowFps: '1% low FPS',
  maxFrameMs: 'Max frame time',
  effAvgMs: 'EFF average CPU',
  effPeakMs: 'EFF peak CPU',
  effSharePct: 'EFF share of frame',
  ramWorkingSetMb: 'Process working set',
  ramPrivateMb: 'Process private RAM',
  vramUsedMb: 'DXGI VRAM used',
  vramBudgetMb: 'DXGI VRAM budget',
  texCurrentMb: 'Unity texture current',
  texNonStreamMb: 'Unity texture non-stream',
  texDesiredMb: 'Unity texture desired',
  texTargetMb: 'Unity texture target',
  texBudgetMb: 'Unity texture budget',
};

const METRIC_UNITS: Record<string, string> = {
  fps: 'FPS',
  p1LowFps: 'FPS',
  effSharePct: '%',
  maxFrameMs: 'ms',
  avgFrameMs: 'ms',
  p95FrameMs: 'ms',
  p99FrameMs: 'ms',
  effAvgMs: 'ms',
  effPeakMs: 'ms',
  ramWorkingSetMb: 'MB',
  ramPrivateMb: 'MB',
  vramUsedMb: 'MB',
  vramBudgetMb: 'MB',
  texCurrentMb: 'MB',
  texNonStreamMb: 'MB',
  texDesiredMb: 'MB',
  texTargetMb: 'MB',
  texBudgetMb: 'MB',
};

const CARD_STYLE: CSSProperties = {
  border: '1px solid var(--studio-border)',
  borderRadius: 'var(--studio-r-card, 12px)',
  background: 'var(--studio-card-bg)',
  padding: '12px 14px',
  display: 'flex',
  flexDirection: 'column',
  gap: 8,
  minWidth: 0,
};

function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return '0 B';
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  if (bytes >= 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${bytes} B`;
}

function formatMetric(key: string, value: number | null): string {
  if (value == null || !Number.isFinite(value)) return '—';
  const digits = key === 'effSharePct' || key === 'effAvgMs' || key === 'effPeakMs' ? 3 : 2;
  const body = key === 'fps' || key === 'p1LowFps' ? value.toFixed(1) : value.toFixed(digits);
  const unit = METRIC_UNITS[key];
  return unit ? `${body} ${unit}` : body;
}

function formatDelta(row: TexturePerfMetricDelta): string {
  if (row.delta == null || !Number.isFinite(row.delta)) return '—';
  const digits = row.key === 'effAvgMs' || row.key === 'effPeakMs' || row.key === 'effSharePct' ? 3 : 2;
  const sign = row.delta > 0 ? '+' : '';
  const value = row.key === 'fps' || row.key === 'p1LowFps'
    ? row.delta.toFixed(1)
    : row.delta.toFixed(digits);
  const unit = METRIC_UNITS[row.key];
  return unit ? `${sign}${value} ${unit}` : `${sign}${value}`;
}

function formatDeltaPct(row: TexturePerfMetricDelta): string {
  if (row.deltaPct == null || !Number.isFinite(row.deltaPct)) return '—';
  const sign = row.deltaPct > 0 ? '+' : '';
  return `${sign}${row.deltaPct.toFixed(2)}%`;
}

function deltaColor(row: TexturePerfMetricDelta): string | undefined {
  if (row.delta == null || row.direction === 'neutral') return undefined;
  const improved = row.direction === 'higher-better' ? row.delta > 0 : row.delta < 0;
  if (row.delta === 0) return undefined;
  return improved ? 'var(--pill-ok-fg)' : 'var(--pill-err-fg)';
}

interface FileCardProps {
  role: 'baseline' | 'optimized';
  path: string;
  imported: TexturePerfImportResult | null;
  busy: boolean;
  onPick: () => void;
  onClear: () => void;
}

function FileCard({ role, path, imported, busy, onPick, onClear }: FileCardProps) {
  const { t } = useTranslation();
  const title = role === 'baseline'
    ? t('library.texdiag.perf.baseline', 'Baseline report')
    : t('library.texdiag.perf.optimized', 'Optimized report');
  const report = imported?.report ?? null;
  const log = imported?.log ?? null;
  return (
    <section style={CARD_STYLE} aria-label={title}>
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
        <strong style={{ fontSize: 13 }}>{title}</strong>
        <div style={{ display: 'inline-flex', gap: 6 }}>
          <Button size="small" appearance="primary" onClick={onPick} disabled={busy}>
            {busy ? <Spinner size="tiny" /> : t('library.texdiag.perf.import', 'Import file')}
          </Button>
          {path ? (
            <Button size="small" appearance="subtle" onClick={onClear}>
              {t('library.texdiag.perf.clear', 'Clear')}
            </Button>
          ) : null}
        </div>
      </div>
      {!path ? (
        <span style={{ color: 'var(--studio-text-muted)', fontSize: 11.5, lineHeight: 1.45 }}>
          {t(
            'library.texdiag.perf.importHint',
            'Choose an eff_perf_report_*.json, eff_perf_report_*.txt or eff_log*.txt file.',
          )}
        </span>
      ) : (
        <>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, alignItems: 'center' }}>
            <span className="texdiag-meta-tag">
              {t(`library.texdiag.perf.kind.${imported?.file.kind ?? 'text'}`, imported?.file.kind ?? '—')}
            </span>
            <span style={{ fontSize: 12, fontWeight: 600, overflowWrap: 'anywhere' }}>
              {imported?.file.fileName ?? path}
            </span>
            <span style={{ color: 'var(--studio-text-muted)', fontSize: 11 }}>
              {imported ? formatBytes(imported.file.bytes) : ''}
            </span>
          </div>
          {report ? <ReportSummary report={report} /> : null}
          {log ? <LogSummary summary={log} /> : null}
          {imported && imported.warnings.length > 0 ? (
            <WarningList warnings={imported.warnings} max={imported.file.kind === 'log' ? 10 : 3} />
          ) : null}
        </>
      )}
    </section>
  );
}

function ReportSummary({ report }: { report: TexturePerfReport }) {
  const { t, i18n } = useTranslation();
  const headline = i18n.language.toLowerCase().startsWith('zh')
    ? report.verdict.headlineZh || report.verdict.headlineEn
    : report.verdict.headlineEn || report.verdict.headlineZh;
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, alignItems: 'center' }}>
        <span className="texdiag-meta-tag">EFF {report.effVersion}</span>
        <span className="texdiag-meta-tag">{report.format.toUpperCase()}</span>
        {report.modsHidden ? (
          <span className="texdiag-meta-tag" style={{ color: 'var(--pill-warn-fg)' }}>
            {t('library.texdiag.perf.modsHidden', 'Mods hidden')}
          </span>
        ) : null}
        {report.inLoading ? (
          <span className="texdiag-meta-tag" style={{ color: 'var(--pill-warn-fg)' }}>
            {t('library.texdiag.perf.inLoading', 'In loading')}
          </span>
        ) : null}
      </div>
      <div style={{ fontSize: 12, lineHeight: 1.5 }}>
        {headline || '—'}
      </div>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(90px, 1fr))', gap: 6 }}>
        <Kpi label={t('library.texdiag.perf.metric.fps', 'FPS')} value={formatMetric('fps', report.metrics.fps)} />
        <Kpi
          label={t('library.texdiag.perf.metric.avgFrameMs', 'Average frame')}
          value={formatMetric('avgFrameMs', report.metrics.avgFrameMs)}
        />
        <Kpi
          label={t('library.texdiag.perf.metric.vramUsedMb', 'VRAM used')}
          value={report.metrics.vramAvailable ? formatMetric('vramUsedMb', report.metrics.vramUsedMb) : '—'}
        />
      </div>
      <span style={{ color: 'var(--studio-text-muted)', fontSize: 11 }}>
        {t('library.texdiag.perf.modsCount', '{{count}} mod rows', { count: report.mods.length })}
        {report.demandLoads.length
          ? ` · ${t('library.texdiag.perf.demandCount', '{{count}} demand loads', { count: report.demandLoads.length })}`
          : ''}
      </span>
    </div>
  );
}

function Kpi({ label, value }: { label: string; value: string }) {
  return (
    <div
      style={{
        display: 'flex',
        flexDirection: 'column',
        gap: 1,
        padding: '5px 7px',
        border: '1px solid var(--studio-border)',
        borderRadius: 'var(--studio-r-ctl, 8px)',
        minWidth: 0,
      }}
    >
      <span style={{ color: 'var(--studio-text-muted)', fontSize: 10.5 }}>{label}</span>
      <strong style={{ fontSize: 12.5, fontVariantNumeric: 'tabular-nums' }}>{value}</strong>
    </div>
  );
}

function RuntimeLogStats({ summary }: { summary: TexturePerfLogSummary }) {
  const { t } = useTranslation();
  const dds = summary.modDds;
  const fallbacks = summary.modDdsFallbacks;
  const switches = summary.demandMaterialSwitches;
  const reclaim = summary.demandLifetimeReclaim;
  const npc = summary.npcModOverlay;
  const memory = summary.gameTextureMemory;
  const control = summary.controlState;
  const totalEncoded = dds.roots.reduce((sum, root) => sum + root.encodedBytes, 0);
  const hasStats = Boolean(
    dds.rows
    || fallbacks.total
    || switches.total
    || reclaim.count
    || npc.total
    || memory.samples
    || memory.disabled
    || control.total,
  );
  if (!hasStats) return null;
  return (
    <div
      style={{
        display: 'flex',
        flexDirection: 'column',
        gap: 6,
        paddingTop: 5,
        borderTop: '1px solid var(--studio-border)',
      }}
    >
      <strong style={{ fontSize: 11.5 }}>{t('library.texdiag.perf.runtimeLogStats', 'Runtime log stats')}</strong>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 5 }}>
        {dds.rows ? (
          <span className="texdiag-meta-tag">
            MOD-DDS {t('library.texdiag.perf.modDdsFiles', '{{count}} files', { count: dds.uniqueFiles })} ·{' '}
            {formatBytes(totalEncoded)}
          </span>
        ) : null}
        {fallbacks.total ? (
          <span className="texdiag-meta-tag">
            {t('library.texdiag.perf.sourceFallbacks', 'MOD-DDS source fallbacks')} {fallbacks.total}
          </span>
        ) : null}
        {switches.total ? (
          <span className="texdiag-meta-tag">
            {t('library.texdiag.perf.merged', 'merged {{count}}', { count: switches.totalMerged })} ·{' '}
            {t('library.texdiag.perf.lazyParts', 'lazy parts {{count}}', { count: switches.totalLazyParts })}
          </span>
        ) : null}
        {reclaim.count ? (
          <span className="texdiag-meta-tag">
            {t('library.texdiag.perf.demandLifetimeReclaim', 'DEMAND-LIFETIME-RECLAIM')} {reclaim.count}
          </span>
        ) : null}
        {npc.total ? (
          <span className="texdiag-meta-tag">
            {t('library.texdiag.perf.npcModOverlay', 'NPC-MOD-OVERLAY events')} {npc.total}
          </span>
        ) : null}
        {memory.samples ? (
          <span className="texdiag-meta-tag">
            {t('library.texdiag.perf.gameTextureMemory', 'GAME-TEXTURE-MEMORY')} ·{' '}
            {t('library.texdiag.perf.peakCurrent', 'Peak current {{mb}} MB', {
              mb: memory.peakCurrentMb.toFixed(1),
            })}{' '}
            / {t('library.texdiag.perf.budget', 'Budget {{mb}} MB', { mb: memory.peakBudgetMb.toFixed(1) })}
          </span>
        ) : memory.disabled ? (
          <span className="texdiag-meta-tag">
            {t('library.texdiag.perf.gameTextureMemory', 'GAME-TEXTURE-MEMORY')} ·{' '}
            {t('library.texdiag.perf.disabledSamples', '{{count}} disabled', { count: memory.disabled })}
          </span>
        ) : null}
        {control.total ? (
          <span className="texdiag-meta-tag">
            {t('library.texdiag.perf.gapCount', 'GAP {{count}}', { count: control.gap })} ·{' '}
            {t('library.texdiag.perf.errorCount', 'ERROR {{count}}', { count: control.error })} ·{' '}
            {t('library.texdiag.perf.rejectCount', 'REJECT {{count}}', { count: control.reject })}
          </span>
        ) : null}
      </div>

      {dds.rows ? (
        <details>
          <summary style={{ cursor: 'pointer', fontSize: 11 }}>
            {t('library.texdiag.perf.modDdsRoots', 'MOD-DDS encoded bytes by root')}
          </summary>
          <div style={{ marginTop: 4, color: 'var(--studio-text-muted)', fontSize: 10.5, lineHeight: 1.45 }}>
            {t(
              'library.texdiag.perf.modDdsSelectiveNote',
              'Only textures that hit the selective MOD-DDS log conditions appear here. encodedBytes is not resident VRAM or a complete mod footprint.',
            )}
          </div>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 4, marginTop: 5 }}>
            {dds.roots.map((root) => (
              <div key={root.root} style={{ display: 'flex', flexDirection: 'column', gap: 1, fontSize: 11 }}>
                <strong style={{ overflowWrap: 'anywhere' }}>{root.root}</strong>
                <span style={{ color: 'var(--studio-text-muted)' }}>
                  {t('library.texdiag.perf.modDdsFiles', '{{count}} files', { count: root.files })} ·{' '}
                  {formatBytes(root.encodedBytes)} ·{' '}
                  {t('library.texdiag.perf.capUnmet', 'cap unmet {{count}}', { count: root.capUnmetFiles })}
                </span>
                <span style={{ color: 'var(--studio-text-muted)', overflowWrap: 'anywhere' }}>
                  {t('library.texdiag.perf.vramHints', 'vram hints')}:{' '}
                  {Object.entries(root.vramHints).map(([hint, count]) => `${hint} ${count}`).join(' · ') || '—'}
                </span>
              </div>
            ))}
          </div>
        </details>
      ) : null}

      {fallbacks.total ? (
        <details>
          <summary style={{ cursor: 'pointer', fontSize: 11 }}>
            {t('library.texdiag.perf.sourceFallbacks', 'MOD-DDS source fallbacks')} ({fallbacks.total})
          </summary>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 4, marginTop: 5, fontSize: 11 }}>
            {fallbacks.rows.map((row, index) => (
              <div key={`${row.pid}-${row.file}-${index}`} style={{ overflowWrap: 'anywhere' }}>
                <strong>{row.root}/{row.file}</strong> · {row.width}×{row.height} · {row.action}
                {row.encodedBytes != null ? ` · ${formatBytes(row.encodedBytes)}` : ''}
                {row.cap != null ? ` · cap ${row.cap}` : ''}
                {row.reason ? <span style={{ color: 'var(--studio-text-muted)' }}> · {row.reason}</span> : null}
              </div>
            ))}
          </div>
        </details>
      ) : null}

      {switches.total ? (
        <details>
          <summary style={{ cursor: 'pointer', fontSize: 11 }}>
            {t('library.texdiag.perf.demandMaterialSwitches', 'DEMAND-MATERIAL-SWITCH')} ({switches.total}) ·{' '}
            {t('library.texdiag.perf.merged', 'merged {{count}}', { count: switches.totalMerged })} ·{' '}
            {t('library.texdiag.perf.lazyParts', 'lazy parts {{count}}', { count: switches.totalLazyParts })}
          </summary>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 4, marginTop: 5, fontSize: 11 }}>
            {switches.rows.map((row, index) => (
              <div key={`${row.pid}-${row.bundle}-${row.time}-${index}`}>
                <strong>{row.bundle}</strong> · {t('library.texdiag.perf.merged', 'merged {{count}}', {
                  count: row.merged,
                })} · {t('library.texdiag.perf.lazyParts', 'lazy parts {{count}}', { count: row.lazyParts })}
              </div>
            ))}
          </div>
        </details>
      ) : null}

      {reclaim.count ? (
        <details>
          <summary style={{ cursor: 'pointer', fontSize: 11 }}>
            {t('library.texdiag.perf.demandLifetimeReclaim', 'DEMAND-LIFETIME-RECLAIM')} ({reclaim.count})
          </summary>
          {reclaim.latest ? (
            <div style={{ marginTop: 5, fontSize: 11, lineHeight: 1.5 }}>
              <strong>{t('library.texdiag.perf.latestReclaim', 'Latest reclaim')}</strong> · {reclaim.latest.time} ·{' '}
              {reclaim.latest.key} ·{' '}
              {t('library.texdiag.perf.retired', 'retired {{count}}', { count: reclaim.latest.retired })} ·{' '}
              {t('library.texdiag.perf.liveRoots', 'live roots {{count}}', { count: reclaim.latest.liveRoots })} ·{' '}
              {t('library.texdiag.perf.evictedViews', 'evicted views {{count}} ({{bytes}})', {
                count: reclaim.latest.evictedViews,
                bytes: formatBytes(reclaim.latest.evictedViewBytes),
              })}
            </div>
          ) : null}
        </details>
      ) : null}

      {npc.total ? (
        <details>
          <summary style={{ cursor: 'pointer', fontSize: 11 }}>
            {t('library.texdiag.perf.npcModOverlay', 'NPC-MOD-OVERLAY events')} ({npc.total})
          </summary>
          <div style={{ marginTop: 5, fontSize: 11, lineHeight: 1.5 }}>
            <div>{Object.entries(npc.counts).map(([kind, count]) => `${kind} ${count}`).join(' · ') || '—'}</div>
            {npc.lastApplied ? (
              <div style={{ marginTop: 3 }}>
                <strong>{t('library.texdiag.perf.lastApplied', 'Last applied')}</strong> ·{' '}
                {npc.lastApplied.char} · targets {npc.lastApplied.targets} · parts {npc.lastApplied.parts} · skips{' '}
                {npc.lastApplied.skips} · bones {npc.lastApplied.matchedBones}/{npc.lastApplied.matchedBonesTotal}
              </div>
            ) : null}
            {npc.recentGaps.length ? (
              <div style={{ marginTop: 3 }}>
                <strong>{t('library.texdiag.perf.recentGaps', 'Recent gaps')}</strong>
                {npc.recentGaps.map((gap, index) => (
                  <div key={`${gap.pid}-${gap.time}-${index}`} style={{ color: 'var(--studio-text-muted)' }}>
                    {gap.char} · {gap.reason}
                  </div>
                ))}
              </div>
            ) : null}
          </div>
        </details>
      ) : null}

      {memory.samples || memory.disabled ? (
        <details>
          <summary style={{ cursor: 'pointer', fontSize: 11 }}>
            {t('library.texdiag.perf.gameTextureMemory', 'GAME-TEXTURE-MEMORY')}
          </summary>
          <div style={{ marginTop: 5, fontSize: 11, lineHeight: 1.5 }}>
            {t('library.texdiag.perf.samples', '{{count}} samples', { count: memory.samples })} ·{' '}
            {t('library.texdiag.perf.disabledSamples', '{{count}} disabled', { count: memory.disabled })}
            {memory.samples ? (
              <>
                {' · '}
                {t('library.texdiag.perf.peakCurrent', 'Peak current {{mb}} MB', {
                  mb: memory.peakCurrentMb.toFixed(1),
                })}
                {' / '}
                {t('library.texdiag.perf.budget', 'Budget {{mb}} MB', { mb: memory.peakBudgetMb.toFixed(1) })}
                {' · '}
                {t('library.texdiag.perf.latestCurrent', 'Latest {{mb}} MB', {
                  mb: memory.latestCurrentMb.toFixed(1),
                })}
              </>
            ) : null}
          </div>
        </details>
      ) : null}

      {control.total ? (
        <details>
          <summary style={{ cursor: 'pointer', fontSize: 11 }}>
            {t('library.texdiag.perf.controlState', 'CONTROL-STATE counts')}
          </summary>
          <div style={{ marginTop: 5, fontSize: 11, lineHeight: 1.5 }}>
            {t('library.texdiag.perf.gapCount', 'GAP {{count}}', { count: control.gap })} ·{' '}
            {t('library.texdiag.perf.errorCount', 'ERROR {{count}}', { count: control.error })} ·{' '}
            {t('library.texdiag.perf.rejectCount', 'REJECT {{count}}', { count: control.reject })}
            {Object.keys(control.byKind).length ? (
              <div style={{ color: 'var(--studio-text-muted)' }}>
                {Object.entries(control.byKind).map(([kind, count]) => `${kind} ${count}`).join(' · ')}
              </div>
            ) : null}
          </div>
        </details>
      ) : null}
    </div>
  );
}

function LogSummary({ summary }: { summary: TexturePerfLogSummary }) {
  const { t } = useTranslation();
  const activeSession = summary.sessions.find((session) => session.pid === summary.activePid) ?? null;
  const latestActors = summary.sceneActors.at(-1);
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, alignItems: 'center' }}>
        <span className="texdiag-meta-tag">
          {t('library.texdiag.perf.sessions', '{{count}} sessions', { count: summary.sessions.length })}
        </span>
        <span className="texdiag-meta-tag">
          {t('library.texdiag.perf.frameWindows', '{{count}} frame windows', { count: summary.frameWindows.length })}
        </span>
        <span className="texdiag-meta-tag">
          {t('library.texdiag.perf.stageWindows', '{{count}} stage windows', { count: summary.stagePerf.length })}
        </span>
        {activeSession?.effVersion ? (
          <span className="texdiag-meta-tag">EFF {activeSession.effVersion}</span>
        ) : null}
        {summary.activePid != null ? (
          <span className="texdiag-meta-tag">pid {summary.activePid}</span>
        ) : null}
      </div>
      {latestActors ? (
        <span style={{ color: 'var(--studio-text-muted)', fontSize: 11 }}>
          {t('library.texdiag.perf.latestActors', 'Latest scene actors')}: squad {latestActors.squad} · visible{' '}
          {latestActors.visible}
          {latestActors.actors.length ? ` · ${latestActors.actors.slice(0, 12).join(', ')}` : ''}
        </span>
      ) : null}
      <RuntimeLogStats summary={summary} />
      {summary.frameWindows.length > 0 ? (
        <details>
          <summary style={{ cursor: 'pointer', fontSize: 11.5 }}>
            {t('library.texdiag.perf.showFrameWindows', 'Show sampled frame windows')}
          </summary>
          <div style={{ overflowX: 'auto', marginTop: 6 }}>
            <table style={{ borderCollapse: 'collapse', fontSize: 11, width: '100%' }}>
              <thead>
                <tr style={{ color: 'var(--studio-text-muted)', textAlign: 'right' }}>
                  <th style={{ textAlign: 'left', padding: '2px 6px' }}>{t('library.texdiag.perf.time', 'Time')}</th>
                  <th style={{ padding: '2px 6px' }}>FPS</th>
                  <th style={{ padding: '2px 6px' }}>P99</th>
                  <th style={{ padding: '2px 6px' }}>Max</th>
                  <th style={{ padding: '2px 6px' }}>EFF</th>
                  <th style={{ padding: '2px 6px' }}>Frames</th>
                </tr>
              </thead>
              <tbody>
                {summary.frameWindows.slice(-12).map((window, index) => (
                  <tr key={`${window.pid}-${window.time}-${index}`} style={{ textAlign: 'right' }}>
                    <td style={{ textAlign: 'left', padding: '2px 6px' }}>{window.time}</td>
                    <td style={{ padding: '2px 6px' }}>{window.avgFps.toFixed(1)}</td>
                    <td style={{ padding: '2px 6px' }}>{window.p99Ms.toFixed(2)}</td>
                    <td style={{ padding: '2px 6px' }}>{window.maxMs.toFixed(2)}</td>
                    <td style={{ padding: '2px 6px' }}>{window.effMs.toFixed(3)}</td>
                    <td style={{ padding: '2px 6px' }}>{window.frames}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      ) : null}
      {summary.stagePerf.length > 0 ? (
        <details>
          <summary style={{ cursor: 'pointer', fontSize: 11.5 }}>
            {t('library.texdiag.perf.showStageWindows', 'Show aggregated stage windows')}
          </summary>
          <div style={{ overflowX: 'auto', marginTop: 6 }}>
            <table style={{ borderCollapse: 'collapse', fontSize: 11, width: '100%' }}>
              <thead>
                <tr style={{ color: 'var(--studio-text-muted)', textAlign: 'right' }}>
                  <th style={{ textAlign: 'left', padding: '2px 6px' }}>{t('library.texdiag.perf.time', 'Time')}</th>
                  <th style={{ padding: '2px 6px' }}>Sync</th>
                  <th style={{ padding: '2px 6px' }}>Pose</th>
                  <th style={{ padding: '2px 6px' }}>Cloth</th>
                  <th style={{ padding: '2px 6px' }}>Total</th>
                  <th style={{ padding: '2px 6px' }}>Slots</th>
                </tr>
              </thead>
              <tbody>
                {summary.stagePerf.slice(-8).map((window, index) => (
                  <tr key={`${window.pid}-${window.time}-${index}`} style={{ textAlign: 'right' }}>
                    <td style={{ textAlign: 'left', padding: '2px 6px' }}>{window.time}</td>
                    <td style={{ padding: '2px 6px' }}>{window.syncMs.toFixed(3)}</td>
                    <td style={{ padding: '2px 6px' }}>{window.poseMs.toFixed(3)}</td>
                    <td style={{ padding: '2px 6px' }}>{window.clothMs.toFixed(3)}</td>
                    <td style={{ padding: '2px 6px' }}>{window.totalMs.toFixed(3)}</td>
                    <td style={{ padding: '2px 6px' }}>{window.slots}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      ) : null}
    </div>
  );
}

function ComparisonFileLine({
  report,
  file,
}: {
  report: TexturePerfReport | null;
  file: TexturePerfFileInfo;
}) {
  const { t } = useTranslation();
  if (!report) return null;
  return (
    <div style={{ fontSize: 11.5, lineHeight: 1.45, color: 'var(--studio-text-muted)' }}>
      <strong style={{ color: 'var(--studio-text)' }}>{file.fileName}</strong>
      {' · '}EFF {report.effVersion}
      {report.modsHidden ? (
        <>
          {' · '}
          {t('library.texdiag.perf.modsHidden', 'mods hidden')}
        </>
      ) : null}
      {report.inLoading ? (
        <>
          {' · '}
          {t('library.texdiag.perf.inLoading', 'loading')}
        </>
      ) : null}
    </div>
  );
}

function WarningList({ warnings, max }: { warnings: TexturePerfWarning[]; max?: number }) {
  const { t } = useTranslation();
  const shown = max ? warnings.slice(0, max) : warnings;
  if (shown.length === 0) return null;
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
      {shown.map((warning, index) => (
        <div
          key={`${warning.code}-${index}`}
          style={{
            border: `1px solid ${SEVERITY_COLOR[warning.severity]}`,
            background: SEVERITY_BG[warning.severity],
            color: SEVERITY_COLOR[warning.severity],
            borderRadius: 'var(--studio-r-ctl, 8px)',
            padding: '5px 7px',
            fontSize: 11,
            lineHeight: 1.4,
          }}
        >
          {t(`library.texdiag.perf.warning.${warning.code}`, WARNING_FALLBACKS[warning.code] ?? warning.code)}
        </div>
      ))}
      {max && warnings.length > max ? (
        <span style={{ color: 'var(--studio-text-muted)', fontSize: 10.5 }}>
          {t('library.texdiag.perf.moreWarnings', '+{{count}} more warnings', {
            count: warnings.length - max,
          })}
        </span>
      ) : null}
    </div>
  );
}

export function TexturePerfComparison() {
  const { t } = useTranslation();
  const [baselinePath, setBaselinePath] = useState('');
  const [optimizedPath, setOptimizedPath] = useState('');
  const [baseline, setBaseline] = useState<TexturePerfImportResult | null>(null);
  const [optimized, setOptimized] = useState<TexturePerfImportResult | null>(null);
  const [importing, setImporting] = useState<'baseline' | 'optimized' | null>(null);
  const [scene, setScene] = useState('');
  const [party, setParty] = useState('');
  const [view, setView] = useState('');
  const [variable, setVariable] = useState('');
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [comparison, setComparison] = useState<TexturePerfComparisonResult | null>(null);

  useEffect(() => {
    setComparison(null);
    setError('');
  }, [baselinePath, optimizedPath, scene, party, view, variable, confirmed]);

  const contextReady = useMemo(
    () => Boolean(scene.trim() && party.trim() && view.trim() && variable.trim() && confirmed),
    [scene, party, view, variable, confirmed],
  );
  const canCompare = Boolean(baselinePath && optimizedPath && contextReady && !busy);

  async function pick(role: 'baseline' | 'optimized') {
    setImporting(role);
    setError('');
    try {
      const picked = await call('app.pickFile', {
        title: role === 'baseline'
          ? t('library.texdiag.perf.pickBaseline', 'Select baseline EFF report')
          : t('library.texdiag.perf.pickOptimized', 'Select optimized EFF report'),
        filter:
          'EFF performance report (*.json;*.txt)|*.json;*.txt|EFF runtime log (eff_log*.txt)|*.txt;*.log|All files (*.*)|*.*',
      });
      if (!picked.path) return;
      const imported = await call('texturePerf.import', { path: picked.path });
      if (role === 'baseline') {
        setBaseline(imported);
        setBaselinePath(picked.path);
      } else {
        setOptimized(imported);
        setOptimizedPath(picked.path);
      }
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : String(caught));
    } finally {
      setImporting(null);
    }
  }

  async function compare() {
    if (!canCompare) return;
    setBusy(true);
    setError('');
    try {
      const result = await call('texturePerf.compare', {
        baselinePath,
        optimizedPath,
        context: {
          scene: scene.trim(),
          party: party.trim(),
          view: view.trim(),
          variable: variable.trim(),
          confirmedSingleVariable: confirmed,
        },
      });
      setComparison(result);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : String(caught));
      setComparison(null);
    } finally {
      setBusy(false);
    }
  }

  function clear(role: 'baseline' | 'optimized') {
    if (role === 'baseline') {
      setBaselinePath('');
      setBaseline(null);
    } else {
      setOptimizedPath('');
      setOptimized(null);
    }
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      <div>
        <div style={{ fontSize: 13, fontWeight: 700 }}>
          {t('library.texdiag.perf.title', 'Measured performance comparison')}
        </div>
        <div style={{ color: 'var(--studio-text-muted)', fontSize: 11.5, marginTop: 3, lineHeight: 1.45 }}>
          {t(
            'library.texdiag.perf.subtitle',
            'Import real EFF 2.0.41 report exports. No values are estimated or synthesized: missing telemetry stays blank.',
          )}
        </div>
      </div>

      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))', gap: 10 }}>
        <FileCard
          role="baseline"
          path={baselinePath}
          imported={baseline}
          busy={importing === 'baseline'}
          onPick={() => void pick('baseline')}
          onClear={() => clear('baseline')}
        />
        <FileCard
          role="optimized"
          path={optimizedPath}
          imported={optimized}
          busy={importing === 'optimized'}
          onPick={() => void pick('optimized')}
          onClear={() => clear('optimized')}
        />
      </div>

      <div style={{ ...CARD_STYLE, gap: 10 }}>
        <strong style={{ fontSize: 12.5 }}>
          {t('library.texdiag.perf.conditions', 'Comparison conditions')}
        </strong>
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))', gap: 8 }}>
          <Field label={t('library.texdiag.perf.scene', 'Scene')}>
            <Input
              value={scene}
              onChange={(_, data) => setScene(data.value)}
              placeholder={t('library.texdiag.perf.scenePlaceholder', 'e.g. S01 hub, same entrance')}
            />
          </Field>
          <Field label={t('library.texdiag.perf.party', 'Party')}>
            <Input
              value={party}
              onChange={(_, data) => setParty(data.value)}
              placeholder={t('library.texdiag.perf.partyPlaceholder', 'e.g. same four operators')}
            />
          </Field>
          <Field label={t('library.texdiag.perf.view', 'Camera / view')}>
            <Input
              value={view}
              onChange={(_, data) => setView(data.value)}
              placeholder={t('library.texdiag.perf.viewPlaceholder', 'e.g. third-person, same angle')}
            />
          </Field>
          <Field label={t('library.texdiag.perf.variable', 'Single variable')}>
            <Input
              value={variable}
              onChange={(_, data) => setVariable(data.value)}
              placeholder={t('library.texdiag.perf.variablePlaceholder', 'e.g. smart texture tier')}
            />
          </Field>
        </div>
        <Checkbox
          checked={confirmed}
          onChange={(_, data) => setConfirmed(Boolean(data.checked))}
          label={t(
            'library.texdiag.perf.singleVariable',
            'Only this variable changed; scene, party and view are identical in both runs',
          )}
        />
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <Button appearance="primary" onClick={() => void compare()} disabled={!canCompare}>
            {busy ? <Spinner size="tiny" /> : t('library.texdiag.perf.compare', 'Compare measured reports')}
          </Button>
          {!contextReady ? (
            <span style={{ color: 'var(--studio-text-muted)', fontSize: 11 }}>
              {t(
                'library.texdiag.perf.conditionsRequired',
                'Fill every condition and confirm the single-variable guard.',
              )}
            </span>
          ) : null}
        </div>
        {error ? <div className="texdiag-action-message">{error}</div> : null}
      </div>

      {comparison ? (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
          <div
            style={{
              ...CARD_STYLE,
              borderColor: comparison.comparable ? 'var(--pill-ok-fg)' : 'var(--pill-warn-fg)',
            }}
          >
            <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 8 }}>
              <strong style={{ fontSize: 12.5 }}>
                {comparison.comparable
                  ? t('library.texdiag.perf.comparable', 'Measured comparison')
                  : t('library.texdiag.perf.incomparable', 'Not comparable')}
              </strong>
              <span className="texdiag-meta-tag">
                {t('library.texdiag.perf.sceneValue', 'Scene')}: {comparison.context.scene}
              </span>
              <span className="texdiag-meta-tag">
                {t('library.texdiag.perf.partyValue', 'Party')}: {comparison.context.party}
              </span>
              <span className="texdiag-meta-tag">
                {t('library.texdiag.perf.variableValue', 'Variable')}: {comparison.context.variable}
              </span>
            </div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
              <ComparisonFileLine report={comparison.baselineReport} file={comparison.baseline} />
              <ComparisonFileLine report={comparison.optimizedReport} file={comparison.optimized} />
            </div>
            <WarningList warnings={comparison.warnings} />
          </div>

          {comparison.comparable && comparison.metrics.length > 0 ? (
            <div style={{ ...CARD_STYLE, overflowX: 'auto' }}>
              <table style={{ borderCollapse: 'collapse', width: '100%', fontSize: 11.5 }}>
                <thead>
                  <tr style={{ color: 'var(--studio-text-muted)', textAlign: 'right' }}>
                    <th style={{ textAlign: 'left', padding: '4px 8px' }}>
                      {t('library.texdiag.perf.metricColumn', 'Metric')}
                    </th>
                    <th style={{ padding: '4px 8px' }}>{t('library.texdiag.perf.baselineShort', 'Baseline')}</th>
                    <th style={{ padding: '4px 8px' }}>{t('library.texdiag.perf.optimizedShort', 'Optimized')}</th>
                    <th style={{ padding: '4px 8px' }}>{t('library.texdiag.perf.delta', 'Delta')}</th>
                    <th style={{ padding: '4px 8px' }}>{t('library.texdiag.perf.deltaPct', 'Delta %')}</th>
                  </tr>
                </thead>
                <tbody>
                  {comparison.metrics.map((row) => (
                    <tr key={row.key} style={{ borderTop: '1px solid var(--studio-border)' }}>
                      <td style={{ textAlign: 'left', padding: '5px 8px', fontWeight: 600 }}>
                        {t(`library.texdiag.perf.metric.${row.key}`, METRIC_LABELS[row.key] ?? row.key)}
                      </td>
                      <td style={{ textAlign: 'right', padding: '5px 8px', fontVariantNumeric: 'tabular-nums' }}>
                        {formatMetric(row.key, row.baseline)}
                      </td>
                      <td style={{ textAlign: 'right', padding: '5px 8px', fontVariantNumeric: 'tabular-nums' }}>
                        {formatMetric(row.key, row.optimized)}
                      </td>
                      <td
                        style={{
                          textAlign: 'right',
                          padding: '5px 8px',
                          fontVariantNumeric: 'tabular-nums',
                          color: deltaColor(row),
                          fontWeight: deltaColor(row) ? 700 : 400,
                        }}
                      >
                        {formatDelta(row)}
                      </td>
                      <td
                        style={{
                          textAlign: 'right',
                          padding: '5px 8px',
                          fontVariantNumeric: 'tabular-nums',
                          color: deltaColor(row),
                        }}
                      >
                        {formatDeltaPct(row)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
