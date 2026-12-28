/** Batch-level and per-mod structured conversion export summary components for the Queue page. */
import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button, Text } from '@fluentui/react-components';
import {
  CharacterThumb,
  findCharVisual,
  type ResolvedCharVisual,
} from '../../components/CharacterAvatarPicker';
import {
  ChevronDownIcon,
  ChevronRightIcon,
  ExternalLinkIcon,
  LogsIcon,
  RefreshIcon,
  SparklesIcon,
  ViewerIcon,
  WorkshopIcon,
} from '../../components/Icons';
import { StatusPill, type PillTone } from '../../components/StudioPrimitives';
import type {
  ConversionExportSummary,
  QueueItemRecord,
  SummaryAdapterEntry,
  SummaryFeatureBadge,
} from '../../rpc/schema';
import {
  buildBatchSummaryMarkdown,
  filterFinishedItems,
  formatBytesCompact,
  formatCountCompact,
  formatDuration,
  itemHasWarnings,
  type BatchExportRollup,
  type BatchSummaryFilter,
} from './queueSummaryUtils';

function useSummaryLabels() {
  const { t } = useTranslation();

  const labelFeature = (id: string): string => {
    const map: Record<string, string> = {
      eff_script_v3: t('queue.summary.feat.eff_script_v3', 'EFF v3 脚本'),
      eff_script_v2: t('queue.summary.feat.eff_script_v2', 'EFF v2 脚本'),
      switches: t('queue.summary.feat.switches', '按键开关'),
      bone_drag_3d: t('queue.summary.feat.bone_drag_3d', '3D 骨骼拖拽'),
      cs_material_sliders: t('queue.summary.feat.cs_material_sliders', 'CS 实时滑条'),
      studio_panel: t('queue.summary.feat.studio_panel', '交互面板'),
      driven_shapes: t('queue.summary.feat.driven_shapes', '联动形态键'),
      shape_controls: t('queue.summary.feat.shape_controls', '形态滑条'),
      cloth_highlights: t('queue.summary.feat.cloth_highlights', '服装高光调整'),
      pixel_cutouts: t('queue.summary.feat.pixel_cutouts', '像素裁剪遮罩'),
      geometry_cutouts: t('queue.summary.feat.geometry_cutouts', '几何裁剪变体'),
      native_ib_overrides: t('queue.summary.feat.native_ib_overrides', '原生 IB 子集替换'),
      surface_effects: t('queue.summary.feat.surface_effects', '表面雨雪/湿润'),
      dissolve_transitions: t('queue.summary.feat.dissolve_transitions', '溶解过渡'),
      ttl_translucency: t('queue.summary.feat.ttl_translucency', 'TTL 半透明'),
      texture_variants: t('queue.summary.feat.texture_variants', '贴图变体'),
      auto_lod: t('queue.summary.feat.auto_lod', '自动 LOD'),
      texture_opt: t('queue.summary.feat.texture_opt', '贴图优化'),
      physics_inherit: t('queue.summary.feat.physics_inherit', '物理继承'),
      resource_dedupe: t('queue.summary.feat.resource_dedupe', '资源去重'),
      mesh_repair: t('queue.summary.feat.mesh_repair', '退化面修复'),
      dds_transcode: t('queue.summary.feat.dds_transcode', 'DDS 转码'),
      bem_package: t('queue.summary.feat.bem_package', 'BEM 模组包'),
      bem_deploy: t('queue.summary.feat.bem_deploy', '已部署 BEM'),
    };
    return map[id] || id;
  };

  const labelAdapter = (name: string): string => {
    const map: Record<string, string> = {
      body_base: t('queue.summary.adapter.body_base', '素体兜底 (body_base)'),
      rabbitfx_textures: t('queue.summary.adapter.rabbitfx_textures', 'RabbitFX 贴图'),
      efmittl_translucency: t('queue.summary.adapter.efmittl_translucency', 'EFMITTL 半透明'),
      zenkashiki_overlay: t('queue.summary.adapter.zenkashiki_overlay', '叠加特效层'),
      cs_material_controls: t('queue.summary.adapter.cs_material_controls', 'CS 材质滑条'),
      effect_diagnostics: t('queue.summary.adapter.effect_diagnostics', '着色器效果诊断'),
      profile_supplement: t('queue.summary.adapter.profile_supplement', '补充解析补丁'),
    };
    return map[name] || name;
  };

  const formatFeatText = (badge: SummaryFeatureBadge): string => {
    const base = labelFeature(badge.id);
    if (badge.count != null && badge.detail) {
      return `${base} ${badge.count} · ${badge.detail}`;
    }
    if (badge.count != null) {
      return `${base} (${badge.count})`;
    }
    if (badge.detail) {
      return `${base} · ${badge.detail}`;
    }
    return base;
  };

  const adapterTone = (ad: SummaryAdapterEntry): PillTone => {
    if (ad.status === 'applied') return 'success';
    if (ad.status === 'warning') return 'warning';
    return 'neutral';
  };

  return { labelFeature, labelAdapter, formatFeatText, adapterTone };
}

/** Persistent slim strip at top of the right queue pane once at least one item finishes. */
export function BatchExportSummaryBar({
  batch,
  expanded,
  running,
  onToggle,
  onRetryFailed,
}: {
  batch: BatchExportRollup;
  expanded: boolean;
  running: boolean;
  onToggle: () => void;
  onRetryFailed: () => void;
}) {
  const { t } = useTranslation();
  if (batch.finishedCount === 0 || (batch.total <= 1 && !expanded)) return null;

  return (
    <div className="studio-queue-summary-bar" data-open={expanded ? '1' : undefined}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 7, flexWrap: 'wrap', minWidth: 0 }}>
        <strong style={{ fontSize: 12.5 }}>
          {t('queue.summary.batchBarTitle', '批量导出总结')}
        </strong>
        {batch.succeededCount > 0 ? (
          <StatusPill tone="success">
            ✓ {t('queue.summary.succeeded', '{{count}} 成功', { count: batch.succeededCount })}
          </StatusPill>
        ) : null}
        {batch.failedCount > 0 ? (
          <StatusPill tone="error">
            ✗ {t('queue.summary.failed', '{{count}} 失败', { count: batch.failedCount })}
          </StatusPill>
        ) : null}
        {batch.cancelledCount > 0 ? (
          <StatusPill tone="warning">
            {t('queue.summary.cancelled', '{{count}} 取消', { count: batch.cancelledCount })}
          </StatusPill>
        ) : null}
        {batch.totalWarnings > 0 ? (
          <StatusPill tone="warning">
            ⚠ {t('queue.summary.warningsShort', '{{count}} 警告/降级', { count: batch.totalWarnings })}
          </StatusPill>
        ) : null}
        <Text size={200} style={{ color: 'var(--studio-text-muted)' }}>
          {formatDuration(batch.totalDurationSec)}
          {batch.totalMeshes > 0
            ? ` · ${t('queue.summary.assetsInline', '{{meshes}} 网格 / {{textures}} 贴图', {
                meshes: batch.totalMeshes,
                textures: batch.totalTextures,
              })}`
            : ''}
        </Text>
      </div>
      <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexShrink: 0 }}>
        {batch.failedCount > 0 && !running ? (
          <Button
            size="small"
            appearance="secondary"
            icon={<RefreshIcon size={12} />}
            onClick={onRetryFailed}
          >
            {t('queue.retryFailed', '重试失败')}
          </Button>
        ) : null}
        <Button size="small" appearance={expanded ? 'primary' : 'secondary'} onClick={onToggle}>
          {expanded
            ? t('queue.summary.backToConfig', '返回单项配置')
            : t('queue.summary.openBatchReport', '展开总结面板')}
        </Button>
      </div>
    </div>
  );
}

/** Full-pane batch export report showing batch KPIs, active adapters, feats, and filterable per-mod rows. */
export function BatchExportSummaryView({
  items,
  batch,
  charVisuals,
  running,
  onSelectItem,
  onOpenViewer,
  onOpenWorkshop,
  onOpenPath,
  onRetryFailed,
  onClose,
  onToast,
}: {
  items: QueueItemRecord[];
  batch: BatchExportRollup;
  charVisuals: ResolvedCharVisual[];
  running: boolean;
  onSelectItem: (queueId: string) => void;
  onOpenViewer: (path: string, name: string) => void;
  onOpenWorkshop?: (path: string, name: string) => void;
  onOpenPath: (path: string) => void;
  onRetryFailed: () => void;
  onClose: () => void;
  onToast: (msg: string) => void;
}) {
  const { t } = useTranslation();
  const { labelFeature, labelAdapter, formatFeatText, adapterTone } = useSummaryLabels();
  const [filter, setFilter] = useState<BatchSummaryFilter>('all');

  const visibleItems = useMemo(() => filterFinishedItems(items, filter), [items, filter]);
  const successRate =
    batch.finishedCount > 0 ? Math.round((batch.succeededCount / batch.finishedCount) * 100) : 0;

  const copyMarkdown = () => {
    const md = buildBatchSummaryMarkdown(batch, labelFeature, labelAdapter);
    void navigator.clipboard?.writeText(md).catch(() => undefined);
    onToast(t('queue.summary.copiedMarkdown', '已复制 Markdown 导出总结'));
  };

  return (
    <div className="studio-batch-summary-page">
      {/* Header */}
      <div className="studio-batch-summary-head">
        <div>
          <strong style={{ fontSize: 15 }}>
            {t('queue.summary.batchTitle', '批量转换导出总结')}
          </strong>
          <div style={{ fontSize: 12, color: 'var(--studio-text-muted)', marginTop: 2 }}>
            {t('queue.summary.batchSub', '已完成 {{done}} / {{total}} 项 · 成功率 {{rate}}% · 总耗时 {{dur}}', {
              done: batch.finishedCount,
              total: batch.total,
              rate: successRate,
              dur: formatDuration(batch.totalDurationSec),
            })}
          </div>
        </div>
        <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
          <Button size="small" appearance="secondary" onClick={copyMarkdown}>
            {t('queue.summary.copyMarkdown', '复制 Markdown')}
          </Button>
          {batch.failedCount > 0 && !running ? (
            <Button
              size="small"
              appearance="secondary"
              icon={<RefreshIcon size={12} />}
              onClick={onRetryFailed}
            >
              {t('queue.retryFailed', '重试失败')}
            </Button>
          ) : null}
          <Button size="small" appearance="primary" onClick={onClose}>
            {t('queue.summary.backToConfig', '返回单项配置')}
          </Button>
        </div>
      </div>

      {/* KPI Cards */}
      <div className="studio-summary-kpi-grid">
        <div className="studio-summary-kpi" data-tone="success">
          <span className="studio-summary-kpi-label">{t('queue.summary.kpiSucceeded', '成功')}</span>
          <strong className="studio-summary-kpi-val">{batch.succeededCount}</strong>
        </div>
        <div className="studio-summary-kpi" data-tone={batch.failedCount > 0 ? 'error' : 'neutral'}>
          <span className="studio-summary-kpi-label">{t('queue.summary.kpiFailed', '失败')}</span>
          <strong className="studio-summary-kpi-val">{batch.failedCount}</strong>
        </div>
        <div className="studio-summary-kpi" data-tone={batch.totalWarnings > 0 ? 'warning' : 'neutral'}>
          <span className="studio-summary-kpi-label">{t('queue.summary.kpiWarnings', '警告 / 降级')}</span>
          <strong className="studio-summary-kpi-val">{batch.totalWarnings}</strong>
        </div>
        <div className="studio-summary-kpi">
          <span className="studio-summary-kpi-label">{t('queue.summary.kpiAssets', '产出网格 / 贴图')}</span>
          <strong className="studio-summary-kpi-val">
            {batch.totalMeshes} / {batch.totalTextures}
          </strong>
        </div>
        <div className="studio-summary-kpi">
          <span className="studio-summary-kpi-label">{t('queue.summary.kpiSwitches', '映射开关')}</span>
          <strong className="studio-summary-kpi-val">{batch.totalSwitches}</strong>
        </div>
        <div className="studio-summary-kpi">
          <span className="studio-summary-kpi-label">{t('queue.summary.kpiDuration', '总耗时')}</span>
          <strong className="studio-summary-kpi-val">{formatDuration(batch.totalDurationSec)}</strong>
        </div>
      </div>

      {/* Aggregated Adapters & Feats Overview */}
      {(batch.adapters.length > 0 || batch.features.length > 0) ? (
        <div className="studio-batch-rollup-cards">
          {batch.adapters.length > 0 ? (
            <div className="studio-cfg-card" style={{ padding: '10px 12px', gap: 7 }}>
              <strong style={{ fontSize: 12 }}>
                {t('queue.summary.activeAdapters', '触发适配器汇总')}
              </strong>
              <div style={{ display: 'flex', gap: 5, flexWrap: 'wrap' }}>
                {batch.adapters.map((ad) => (
                  <StatusPill
                    key={ad.name}
                    tone={ad.appliedCount > 0 ? 'success' : 'warning'}
                  >
                    {labelAdapter(ad.name)} ×{ad.totalCount}
                  </StatusPill>
                ))}
              </div>
            </div>
          ) : null}
          {batch.features.length > 0 ? (
            <div className="studio-cfg-card" style={{ padding: '10px 12px', gap: 7 }}>
              <strong style={{ fontSize: 12 }}>
                {t('queue.summary.exportedFeats', '导出特性 (Feat) 汇总')}
              </strong>
              <div style={{ display: 'flex', gap: 5, flexWrap: 'wrap' }}>
                {batch.features.map((f) => (
                  <StatusPill key={f.id} tone={f.tone}>
                    {labelFeature(f.id)} ×{f.itemCount}
                  </StatusPill>
                ))}
              </div>
            </div>
          ) : null}
        </div>
      ) : null}

      {/* Filter Tabs */}
      <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
        {(
          [
            ['all', `${t('queue.summary.filterAll', '全部')} (${batch.finishedCount})`],
            ['done', `${t('jobs.done', '完成')} (${batch.succeededCount})`],
            ['error', `${t('jobs.error', '失败')} (${batch.failedCount + batch.cancelledCount})`],
            ['warnings', `${t('queue.summary.filterWarnings', '含警告/降级')} (${batch.warningItemCount})`],
          ] as [BatchSummaryFilter, string][]
        ).map(([id, label]) => (
          <button
            key={id}
            type="button"
            className="studio-lod-chip"
            data-active={filter === id ? '1' : undefined}
            onClick={() => setFilter(id)}
          >
            {label}
          </button>
        ))}
        {batch.totalDedupedBytes > 0 ? (
          <Text size={200} style={{ marginLeft: 'auto', color: 'var(--studio-text-muted)' }}>
            {t('queue.summary.dedupeSaved', '资源去重节省 {{size}} ({{count}} 项)', {
              size: formatBytesCompact(batch.totalDedupedBytes),
              count: batch.totalDedupedResources,
            })}
          </Text>
        ) : null}
      </div>

      {/* Per-Mod Finished Rows */}
      <div className="studio-batch-row-list">
        {visibleItems.length === 0 ? (
          <div style={{ padding: 24, textAlign: 'center', color: 'var(--studio-text-muted)', fontSize: 12.5 }}>
            {t('queue.summary.noMatchFilter', '当前筛选条件下没有已完成的任务')}
          </div>
        ) : (
          visibleItems.map((item) => {
            const s = item.summary;
            const visual = findCharVisual(item.character || item.detectedCharacter, charVisuals);
            const outDir = s?.outputDir || item.artifacts?.installed || item.artifacts?.out;
            const activeAdapters = (s?.adapters ?? []).filter(
              (a) => a.status === 'applied' || a.status === 'warning',
            );
            return (
              <div
                key={item.queueId}
                className="studio-batch-row"
                data-status={item.status}
                onClick={() => onSelectItem(item.queueId)}
              >
                <div style={{ display: 'flex', alignItems: 'center', gap: 10, minWidth: 0 }}>
                  <CharacterThumb visual={visual} fallbackText={item.name} size={36} radius={8} />
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                      <strong style={{ fontSize: 13 }}>{item.name}</strong>
                      <StatusPill
                        tone={
                          item.status === 'done'
                            ? 'success'
                            : item.status === 'error'
                              ? 'error'
                              : 'warning'
                        }
                      >
                        {item.status === 'done'
                          ? t('jobs.done', '完成')
                          : item.status === 'error'
                            ? t('jobs.error', '失败')
                            : t('jobs.cancelled', '已取消')}
                      </StatusPill>
                      {s?.scriptVersion && s.scriptVersion >= 2 ? (
                        <StatusPill tone="accent">EFF v{s.scriptVersion}</StatusPill>
                      ) : null}
                      {itemHasWarnings(item) && item.status === 'done' ? (
                        <StatusPill tone="warning">
                          ⚠ {s?.warningCount || 0}
                        </StatusPill>
                      ) : null}
                      <Text size={200} style={{ color: 'var(--studio-text-muted)' }}>
                        {formatDuration(s?.durationSec ?? item.durationSec)}
                      </Text>
                    </div>

                    {item.status === 'error' ? (
                      <div style={{ fontSize: 12, color: '#F87171', marginTop: 3, wordBreak: 'break-word' }}>
                        {s?.errorSummary || item.error || t('queue.summary.unknownError', '转换失败')}
                      </div>
                    ) : s ? (
                      <div style={{ fontSize: 11.5, color: 'var(--studio-text-muted)', marginTop: 2 }}>
                        {t('queue.summary.rowMetrics', '{{meshes}} 网格 · {{mats}} 材质 · {{tex}} 贴图 · {{sw}} 开关', {
                          meshes: s.counts.meshes,
                          mats: s.counts.materials,
                          tex: s.counts.textures,
                          sw: s.counts.switches,
                        })}
                        {s.counts.totalTriangles > 0
                          ? ` · ${formatCountCompact(s.counts.totalTriangles)} tris`
                          : ''}
                      </div>
                    ) : null}
                  </div>

                  <div
                    style={{ display: 'flex', gap: 5, flexShrink: 0 }}
                    onClick={(e) => e.stopPropagation()}
                  >
                    {item.status === 'done' && outDir ? (
                      <>
                        <Button
                          size="small"
                          appearance="primary"
                          icon={<ViewerIcon size={12} />}
                          onClick={() => onOpenViewer(outDir, item.name)}
                        >
                          {t('workspace.openInViewer', '3D 预览')}
                        </Button>
                        {onOpenWorkshop && (item.targetEcosystem || 'eff') === 'eff' ? (
                          <Button
                            size="small"
                            appearance="secondary"
                            icon={<WorkshopIcon size={12} />}
                            onClick={() => onOpenWorkshop(outDir, item.name)}
                          >
                            {t('nav.workshop', '工坊')}
                          </Button>
                        ) : null}
                        <Button
                          size="small"
                          appearance="secondary"
                          icon={<ExternalLinkIcon size={12} />}
                          onClick={() => onOpenPath(outDir)}
                        />
                      </>
                    ) : null}
                    {s?.reportPath ? (
                      <Button
                        size="small"
                        appearance="secondary"
                        title={t('queue.summary.openReport', '打开转换报告 JSON')}
                        onClick={() => onOpenPath(s.reportPath!)}
                      >
                        JSON
                      </Button>
                    ) : null}
                  </div>
                </div>

                {/* Row Feats & Active Adapters */}
                {(activeAdapters.length > 0 || (s?.features?.length ?? 0) > 0) ? (
                  <div style={{ display: 'flex', gap: 5, flexWrap: 'wrap', paddingLeft: 46 }}>
                    {activeAdapters.map((ad) => (
                      <StatusPill key={`ad-${ad.name}`} tone={adapterTone(ad)} title={ad.reason}>
                        {labelAdapter(ad.name)}
                        {ad.appliedCount > 0 ? ` (${ad.appliedCount})` : ''}
                      </StatusPill>
                    ))}
                    {(s?.features ?? []).slice(0, 8).map((f) => (
                      <StatusPill key={`ft-${f.id}`} tone={f.tone}>
                        {formatFeatText(f)}
                      </StatusPill>
                    ))}
                  </div>
                ) : null}
              </div>
            );
          })
        )}
      </div>
    </div>
  );
}

/** Structured full-width per-item export report panel for QueueItemConfigPane's Report tab. */
export function ItemExportSummaryCard({
  item,
  summary,
  previewTarget,
  outDir,
  errorText,
  onOpenViewer,
  onOpenWorkshop,
  onOpenPath,
  onRunSingle,
  onOpenFullLogs,
  onSwitchToLogs,
  onOpenAiDiagnose,
}: {
  item: QueueItemRecord;
  summary?: ConversionExportSummary;
  previewTarget?: string;
  outDir?: string;
  errorText?: string;
  onOpenViewer: (path: string, name: string) => void;
  onOpenWorkshop?: (path: string, name: string) => void;
  onOpenPath: (path: string) => void;
  onRunSingle: () => void;
  onOpenFullLogs: () => void;
  onSwitchToLogs?: () => void;
  onOpenAiDiagnose?: () => void;
}) {
  const { t } = useTranslation();
  const { labelAdapter, formatFeatText, adapterTone } = useSummaryLabels();
  const [showSkippedAdapters, setShowSkippedAdapters] = useState(false);
  const [expandedAdapter, setExpandedAdapter] = useState<string>('');

  const status = summary?.status ?? item.status;
  if (status !== 'done' && status !== 'error' && status !== 'cancelled') return null;

  const isEff = (item.targetEcosystem || 'eff') === 'eff';
  const counts = summary?.counts;
  const adapters = summary?.adapters ?? [];
  const activeAdapters = adapters.filter((a) => a.status === 'applied' || a.status === 'warning');
  const inactiveAdapters = adapters.filter((a) => a.status === 'skipped' || a.status === 'disabled');
  const visibleAdapters = showSkippedAdapters ? adapters : activeAdapters;
  const diagnostics = summary?.diagnostics ?? [];
  const skippedTargets = summary?.skippedTargets ?? [];
  const hiddenTargets = summary?.hiddenTargets ?? [];
  const features = summary?.features ?? [];
  const duration = summary?.durationSec ?? item.durationSec;
  const warningCount = summary?.warningCount ?? 0;
  const hasAttention =
    warningCount > 0 || status === 'error' || skippedTargets.length > 0 || diagnostics.some((d) => d.severity !== 'info');
  const rawErr = `${summary?.errorSummary || ''} ${errorText || ''}`;
  const isTargetNotEmptyError =
    status === 'error' &&
    (rawErr.includes('--force-out') || rawErr.toLowerCase().includes('not empty'));
  const hasLeftCol = features.length > 0 || adapters.length > 0;

  return (
    <div className="studio-report-root" data-status={status}>
      {/* 1. Hero Outcome & Tiered Action Bar */}
      <div className="studio-report-hero" data-status={status}>
        <div className="studio-report-hero-main">
          <div className="studio-report-hero-badges">
            <StatusPill
              tone={status === 'done' ? 'success' : status === 'error' ? 'error' : 'warning'}
            >
              {status === 'done'
                ? t('queue.summary.outcomeDone', '✓ 导出成功')
                : status === 'error'
                  ? t('queue.summary.outcomeError', '✗ 导出失败')
                  : t('queue.summary.outcomeCancelled', '已取消')}
            </StatusPill>
            {summary?.scriptVersion && summary.scriptVersion >= 2 ? (
              <StatusPill tone="accent">EFF v{summary.scriptVersion}</StatusPill>
            ) : null}
            {warningCount > 0 ? (
              <StatusPill tone="warning">
                ⚠ {t('queue.summary.warningsShort', '{{count}} 警告/降级', { count: warningCount })}
              </StatusPill>
            ) : null}
            {duration != null ? (
              <span className="studio-report-meta-chip">{formatDuration(duration)}</span>
            ) : null}
          </div>
          {outDir ? (
            <button
              type="button"
              className="studio-report-path-btn"
              title={outDir}
              onClick={() => onOpenPath(outDir)}
            >
              <ExternalLinkIcon size={11} />
              <span>{outDir}</span>
            </button>
          ) : null}
        </div>

        <div className="studio-report-actions">
          {/* Primary Tier (concise labels, no duplicate AI button) */}
          {status === 'done' && previewTarget ? (
            <Button
              size="small"
              appearance="primary"
              icon={<ViewerIcon size={13} />}
              onClick={() => onOpenViewer(previewTarget, item.name)}
            >
              {t('queue.summary.preview3d', '3D 预览')}
            </Button>
          ) : null}
          {status === 'done' && previewTarget && onOpenWorkshop && isEff ? (
            <Button
              size="small"
              appearance="secondary"
              icon={<WorkshopIcon size={13} />}
              onClick={() => onOpenWorkshop(previewTarget, item.name)}
            >
              {t('nav.workshop', '工坊')}
            </Button>
          ) : null}
          {status === 'error' || status === 'cancelled' ? (
            <Button
              size="small"
              appearance="primary"
              icon={<RefreshIcon size={13} />}
              onClick={onRunSingle}
            >
              {t('queue.summary.retryItem', '重新转换')}
            </Button>
          ) : null}

          <span className="studio-report-action-sep" aria-hidden="true" />

          {/* Secondary Utility Tier */}
          {outDir ? (
            <Button
              size="small"
              appearance="subtle"
              icon={<ExternalLinkIcon size={13} />}
              onClick={() => onOpenPath(outDir)}
            >
              {t('queue.summary.openDirShort', '打开目录')}
            </Button>
          ) : null}
          {summary?.reportPath ? (
            <Button
              size="small"
              appearance="subtle"
              onClick={() => onOpenPath(summary.reportPath!)}
            >
              {t('queue.summary.reportBtn', '报告 JSON')}
            </Button>
          ) : null}
          <Button
            size="small"
            appearance="subtle"
            icon={<LogsIcon size={13} />}
            onClick={onSwitchToLogs ?? onOpenFullLogs}
          >
            {t('queue.liveLogs', '运行日志')}
          </Button>
        </div>
      </div>

      {/* 2. Error Banner */}
      {status === 'error' ? (
        <div className="studio-summary-error-box">
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
            <div style={{ fontWeight: 600, fontSize: 12.5, color: '#F87171', wordBreak: 'break-word', flex: 1, minWidth: 200 }}>
              {summary?.errorSummary || errorText || t('queue.summary.unknownError', '转换失败')}
            </div>
            <div style={{ display: 'flex', gap: 6, flexShrink: 0 }}>
              {isTargetNotEmptyError ? (
                <Button
                  size="small"
                  appearance="primary"
                  icon={<RefreshIcon size={12} />}
                  onClick={onRunSingle}
                >
                  {t('queue.summary.forceRetryBtn', '覆盖已有输出并重转')}
                </Button>
              ) : null}
              <Button size="small" appearance="subtle" onClick={onOpenFullLogs}>
                {t('queue.fullLogs', '完整日志')}
              </Button>
            </div>
          </div>
          {(summary?.errorLines?.length ?? 0) > 1 ? (
            <div className="studio-summary-error-lines">
              {summary!.errorLines.slice(-6).map((ln, idx) => (
                <div key={idx}>{ln}</div>
              ))}
            </div>
          ) : null}
        </div>
      ) : null}

      {/* 3. Metrics KPI Band */}
      {counts && status === 'done' ? (
        <div className="studio-report-kpi-grid">
          <div className="studio-report-kpi">
            <span>{t('queue.summary.mMeshes', '网格')}</span>
            <strong>{counts.meshes}</strong>
          </div>
          <div className="studio-report-kpi">
            <span>{t('queue.summary.mMaterials', '材质')}</span>
            <strong>{counts.materials}</strong>
          </div>
          <div className="studio-report-kpi">
            <span>{t('queue.summary.mTextures', '贴图')}</span>
            <strong>{counts.textures}</strong>
          </div>
          <div className="studio-report-kpi">
            <span>{t('queue.summary.mSwitches', '开关')}</span>
            <strong>{counts.switches}</strong>
          </div>
          {counts.shapeControls > 0 ? (
            <div className="studio-report-kpi">
              <span>{t('queue.summary.mControls', '滑条')}</span>
              <strong>{counts.shapeControls}</strong>
            </div>
          ) : null}
          {counts.totalTriangles > 0 ? (
            <div className="studio-report-kpi">
              <span>{t('queue.summary.mTris', '三角面')}</span>
              <strong>{formatCountCompact(counts.totalTriangles)}</strong>
            </div>
          ) : null}
        </div>
      ) : null}

      {/* 4. 2-Column Balanced Bento Detail Area (collapses to full-width single column when left is empty) */}
      <div className="studio-report-bento" data-single={!hasLeftCol ? '1' : undefined}>
        {/* Left Column: Exported Features + Adapters Table */}
        {hasLeftCol ? (
        <div className="studio-report-col">
          {features.length > 0 ? (
            <section className="studio-report-card">
              <div className="studio-report-card-head">
                <strong>{t('queue.summary.featsTitle', '导出特性 (Feat)')}</strong>
                <StatusPill tone="neutral">{features.length}</StatusPill>
              </div>
              <div className="studio-report-pill-cloud">
                {features.map((f) => (
                  <StatusPill key={f.id} tone={f.tone}>
                    {formatFeatText(f)}
                  </StatusPill>
                ))}
              </div>
            </section>
          ) : null}

          {adapters.length > 0 ? (
            <section className="studio-report-card">
              <div className="studio-report-card-head">
                <div style={{ display: 'flex', alignItems: 'center', gap: 7 }}>
                  <strong>
                    {t('queue.summary.adaptersTitle', '适配器 ({{active}}/{{total}})', {
                      active: activeAdapters.length,
                      total: adapters.length,
                    })}
                  </strong>
                </div>
                {inactiveAdapters.length > 0 ? (
                  <button
                    type="button"
                    className="studio-summary-link-btn"
                    onClick={() => setShowSkippedAdapters((v) => !v)}
                  >
                    {showSkippedAdapters
                      ? t('queue.summary.hideSkipped', '收起未触发')
                      : t('queue.summary.showSkipped', '显示未触发 ({{count}})', {
                          count: inactiveAdapters.length,
                        })}
                  </button>
                ) : null}
              </div>

              <div className="studio-report-adapter-list">
                {visibleAdapters.length === 0 ? (
                  <div className="studio-report-muted-empty">
                    {t(
                      'queue.summary.noActiveAdapters',
                      '本次转换未触发额外后处理适配器（点击右上角可展开全部 {{count}} 项）',
                      { count: inactiveAdapters.length },
                    )}
                  </div>
                ) : visibleAdapters.map((ad) => {
                  const isOpen = expandedAdapter === ad.name;
                  const hasDetail = ad.highlights.length > 0 || Boolean(ad.reason);
                  const tone = adapterTone(ad);
                  return (
                    <div
                      key={ad.name}
                      className="studio-report-adapter-row"
                      data-status={ad.status}
                      data-open={isOpen ? '1' : undefined}
                    >
                      <button
                        type="button"
                        className="studio-report-adapter-btn"
                        disabled={!hasDetail}
                        onClick={() =>
                          setExpandedAdapter((prev) => (prev === ad.name ? '' : ad.name))
                        }
                      >
                        <span className="studio-report-adapter-dot" data-tone={tone} />
                        <span className="studio-report-adapter-name">
                          {labelAdapter(ad.name)}
                        </span>
                        <span className="studio-report-adapter-right">
                          <StatusPill tone={tone} style={{ height: 19, fontSize: 10.5, padding: '0 7px' }}>
                            {ad.status === 'applied'
                              ? ad.appliedCount > 0
                                ? `${t('queue.summary.adapterApplied', '已生效')} · ${ad.appliedCount}`
                                : t('queue.summary.adapterApplied', '已生效')
                              : ad.status === 'warning'
                                ? `⚠ ${ad.warningCount || 1}`
                                : ad.status === 'disabled'
                                  ? t('queue.summary.disabledShort', '已禁用')
                                  : t('queue.summary.adapterSkipped', '未触发')}
                          </StatusPill>
                          {hasDetail ? (
                            <span style={{ color: 'var(--studio-text-muted)', display: 'inline-flex' }}>
                              {isOpen ? <ChevronDownIcon size={12} /> : <ChevronRightIcon size={12} />}
                            </span>
                          ) : null}
                        </span>
                      </button>
                      {isOpen && hasDetail ? (
                        <div className="studio-report-adapter-detail">
                          {ad.highlights.length > 0 ? (
                            ad.highlights.map((h, i) => (
                              <div key={i} className="studio-summary-detail-line">
                                • {h}
                              </div>
                            ))
                          ) : (
                            <div className="studio-summary-detail-line">{ad.reason || '—'}</div>
                          )}
                        </div>
                      ) : null}
                    </div>
                  );
                })}
              </div>
            </section>
          ) : null}
        </div>
        ) : null}

        {/* Right Column: Diagnostics, Downgrades & Vanilla Retention */}
        <div className="studio-report-col">
          <section className="studio-report-card">
            <div className="studio-report-card-head">
              <strong>{t('queue.summary.diagCardTitle', '诊断与原版保留')}</strong>
              {diagnostics.length === 0 && skippedTargets.length === 0 && hiddenTargets.length === 0 ? (
                <StatusPill tone={status === 'done' ? 'success' : 'neutral'}>
                  {status === 'done'
                    ? t('queue.summary.diagCleanBadge', '✓ 无异常')
                    : t('queue.summary.diagNoneBadge', '0 项')}
                </StatusPill>
              ) : (
                <StatusPill tone={warningCount > 0 || status === 'error' ? 'warning' : 'info'}>
                  {diagnostics.length + skippedTargets.length + hiddenTargets.length}
                </StatusPill>
              )}
            </div>

            {diagnostics.length === 0 && skippedTargets.length === 0 && hiddenTargets.length === 0 ? (
              <div className="studio-report-clean-box">
                {status === 'done'
                  ? t(
                      'queue.summary.diagCleanHint',
                      '导出干净，未检测到着色器降级、未映射部件或原版部件回退。',
                    )
                  : t('queue.summary.diagEmptyOnFail', '暂无结构化诊断条目，请查看上方错误详情或运行日志。')}
              </div>
            ) : (
              <div className="studio-report-diag-stack">
                {diagnostics.map((d, idx) => (
                  <div key={idx} className="studio-summary-diag-item" data-sev={d.severity}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                      <StatusPill
                        tone={d.severity === 'error' ? 'error' : d.severity === 'warning' ? 'warning' : 'info'}
                        style={{ height: 18, fontSize: 10, padding: '0 6px' }}
                      >
                        {d.tier || d.category}
                      </StatusPill>
                      <span
                        style={{
                          fontFamily: 'Consolas, monospace',
                          fontSize: 10.5,
                          color: 'var(--studio-text-muted)',
                        }}
                      >
                        {d.source}
                      </span>
                    </div>
                    <div style={{ fontSize: 12, fontWeight: 500, marginTop: 3 }}>{d.title}</div>
                    {d.detail ? (
                      <div style={{ fontSize: 11, color: 'var(--studio-text-muted)', marginTop: 2, lineHeight: 1.45 }}>
                        {d.detail}
                      </div>
                    ) : null}
                  </div>
                ))}

                {skippedTargets.length > 0 ? (
                  <div className="studio-report-vanilla-block">
                    <span className="studio-summary-section-title">
                      {t('queue.summary.skippedVanillaTitle', '保留官方原版部件 ({{count}})', {
                        count: skippedTargets.length,
                      })}
                    </span>
                    <div className="studio-report-pill-cloud">
                      {skippedTargets.map((s) => (
                        <StatusPill key={s.target} tone="neutral">
                          {s.target} · {Math.round(s.coverage * 100)}%
                        </StatusPill>
                      ))}
                    </div>
                  </div>
                ) : null}

                {hiddenTargets.length > 0 ? (
                  <div className="studio-report-vanilla-block">
                    <span className="studio-summary-section-title">
                      {t('queue.summary.hiddenVanillaTitle', '隐藏官方部件 ({{count}})', {
                        count: hiddenTargets.length,
                      })}
                    </span>
                    <div className="studio-report-pill-cloud">
                      {hiddenTargets.map((h) => (
                        <StatusPill key={h} tone="neutral">
                          {h}
                        </StatusPill>
                      ))}
                    </div>
                  </div>
                ) : null}
              </div>
            )}

            {isEff && onOpenAiDiagnose && hasAttention ? (
              <div className="studio-report-ai-callout" data-warn="1">
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div style={{ fontSize: 12, fontWeight: 600 }}>
                    {t('queue.summary.aiCalloutWarnTitle', '检测到可进一步修复的缺口或降级')}
                  </div>
                  <div style={{ fontSize: 11, color: 'var(--studio-text-muted)', marginTop: 2 }}>
                    {t(
                      'queue.summary.aiCalloutHint',
                      'AI 助手可读取 INI 与转换日志，生成经过校验的 efmi2eff.json 补充解析。',
                    )}
                  </div>
                </div>
                <Button
                  size="small"
                  appearance="primary"
                  icon={<SparklesIcon size={12} />}
                  onClick={onOpenAiDiagnose}
                >
                  {t('queue.summary.aiDiagnoseShort', 'AI 诊断修复')}
                </Button>
              </div>
            ) : null}
          </section>
        </div>
      </div>
    </div>
  );
}
