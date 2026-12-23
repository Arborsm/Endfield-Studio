/** Pure helpers for aggregating and formatting batch & per-item conversion export summaries. */
import type {
  ConversionExportSummary,
  QueueItemRecord,
  SummaryFeatureBadge,
} from '../../rpc/schema';

export type BatchSummaryFilter = 'all' | 'done' | 'error' | 'warnings';

export interface BatchAdapterRollup {
  name: string;
  appliedCount: number;
  warningCount: number;
  totalCount: number;
}

export interface BatchFeatureRollup {
  id: string;
  tone: SummaryFeatureBadge['tone'];
  itemCount: number;
  totalCount: number;
}

export interface BatchExportRollup {
  total: number;
  finishedCount: number;
  succeededCount: number;
  failedCount: number;
  cancelledCount: number;
  pendingCount: number;
  runningCount: number;
  warningItemCount: number;
  totalWarnings: number;
  totalErrors: number;
  totalDurationSec: number;
  totalMeshes: number;
  totalMaterials: number;
  totalTextures: number;
  totalSwitches: number;
  totalRepairedTriangles: number;
  totalDedupedResources: number;
  totalDedupedBytes: number;
  totalPrunedSwitches: number;
  adapters: BatchAdapterRollup[];
  features: BatchFeatureRollup[];
  finishedItems: QueueItemRecord[];
}

export function formatDuration(sec?: number | null): string {
  if (sec == null || !Number.isFinite(sec) || sec < 0) return '—';
  if (sec < 1) return '<1s';
  const rounded = Math.round(sec);
  if (rounded < 60) return `${rounded}s`;
  const mins = Math.floor(rounded / 60);
  const remSec = rounded % 60;
  if (mins < 60) return remSec > 0 ? `${mins}m ${remSec}s` : `${mins}m`;
  const hrs = Math.floor(mins / 60);
  const remMin = mins % 60;
  return `${hrs}h ${String(remMin).padStart(2, '0')}m`;
}

export function formatBytesCompact(bytes?: number | null): string {
  if (!bytes || !Number.isFinite(bytes) || bytes <= 0) return '0 B';
  if (bytes < 1024) return `${Math.round(bytes)} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

export function formatCountCompact(n?: number | null): string {
  if (!n || !Number.isFinite(n)) return '0';
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 10_000) return `${(n / 1_000).toFixed(1)}k`;
  return String(Math.round(n));
}

export function itemHasWarnings(item: QueueItemRecord): boolean {
  const s = item.summary;
  if (!s) return item.status === 'error';
  return s.warningCount > 0 || s.errorCount > 0;
}

export function filterFinishedItems(
  items: QueueItemRecord[],
  filter: BatchSummaryFilter,
): QueueItemRecord[] {
  const finished = items.filter(
    (i) => i.status === 'done' || i.status === 'error' || i.status === 'cancelled',
  );
  if (filter === 'done') return finished.filter((i) => i.status === 'done');
  if (filter === 'error') return finished.filter((i) => i.status === 'error' || i.status === 'cancelled');
  if (filter === 'warnings') return finished.filter((i) => itemHasWarnings(i));
  return finished;
}

export function aggregateBatchSummary(items: QueueItemRecord[]): BatchExportRollup {
  let succeededCount = 0;
  let failedCount = 0;
  let cancelledCount = 0;
  let pendingCount = 0;
  let runningCount = 0;
  let warningItemCount = 0;
  let totalWarnings = 0;
  let totalErrors = 0;
  let totalDurationSec = 0;
  let totalMeshes = 0;
  let totalMaterials = 0;
  let totalTextures = 0;
  let totalSwitches = 0;
  let totalRepairedTriangles = 0;
  let totalDedupedResources = 0;
  let totalDedupedBytes = 0;
  let totalPrunedSwitches = 0;

  const adapterMap = new Map<string, BatchAdapterRollup>();
  const featureMap = new Map<string, BatchFeatureRollup>();
  const finishedItems: QueueItemRecord[] = [];

  for (const item of items) {
    if (item.status === 'done') {
      succeededCount++;
      finishedItems.push(item);
    } else if (item.status === 'error') {
      failedCount++;
      finishedItems.push(item);
    } else if (item.status === 'cancelled') {
      cancelledCount++;
      finishedItems.push(item);
    } else if (item.status === 'running') {
      runningCount++;
    } else {
      pendingCount++;
    }

    const s: ConversionExportSummary | undefined = item.summary;
    const dur = s?.durationSec ?? item.durationSec;
    if (typeof dur === 'number' && Number.isFinite(dur) && dur > 0) {
      totalDurationSec += dur;
    }
    if (!s) {
      if (item.status === 'error') {
        warningItemCount++;
        totalErrors++;
      }
      continue;
    }

    if (s.warningCount > 0 || s.errorCount > 0) {
      warningItemCount++;
    }
    totalWarnings += s.warningCount || 0;
    totalErrors += s.errorCount || 0;

    if (item.status === 'done' && s.counts) {
      totalMeshes += s.counts.meshes || 0;
      totalMaterials += s.counts.materials || 0;
      totalTextures += s.counts.textures || 0;
      totalSwitches += s.counts.switches || 0;
      totalRepairedTriangles += s.counts.repairedTriangles || 0;
      totalDedupedResources += s.counts.dedupedResources || 0;
      totalDedupedBytes += s.counts.dedupedBytes || 0;
      totalPrunedSwitches += s.counts.prunedSwitches || 0;
    }

    for (const ad of s.adapters ?? []) {
      if (ad.status !== 'applied' && ad.status !== 'warning') continue;
      const cur = adapterMap.get(ad.name) ?? {
        name: ad.name,
        appliedCount: 0,
        warningCount: 0,
        totalCount: 0,
      };
      cur.totalCount++;
      if (ad.status === 'applied') cur.appliedCount++;
      if (ad.status === 'warning') cur.warningCount++;
      adapterMap.set(ad.name, cur);
    }

    for (const feat of s.features ?? []) {
      const cur = featureMap.get(feat.id) ?? {
        id: feat.id,
        tone: feat.tone,
        itemCount: 0,
        totalCount: 0,
      };
      cur.itemCount++;
      cur.totalCount += feat.count ?? 1;
      featureMap.set(feat.id, cur);
    }
  }

  const adapters = Array.from(adapterMap.values()).sort(
    (a, b) => b.appliedCount - a.appliedCount || b.totalCount - a.totalCount || a.name.localeCompare(b.name),
  );
  const features = Array.from(featureMap.values()).sort(
    (a, b) => b.itemCount - a.itemCount || a.id.localeCompare(b.id),
  );

  return {
    total: items.length,
    finishedCount: finishedItems.length,
    succeededCount,
    failedCount,
    cancelledCount,
    pendingCount,
    runningCount,
    warningItemCount,
    totalWarnings,
    totalErrors,
    totalDurationSec: Math.round(totalDurationSec * 100) / 100,
    totalMeshes,
    totalMaterials,
    totalTextures,
    totalSwitches,
    totalRepairedTriangles,
    totalDedupedResources,
    totalDedupedBytes,
    totalPrunedSwitches,
    adapters,
    features,
    finishedItems,
  };
}

export function buildBatchSummaryMarkdown(
  batch: BatchExportRollup,
  labelFeature: (id: string) => string,
  labelAdapter: (name: string) => string,
): string {
  const lines: string[] = [
    `# Conversion Export Summary`,
    ``,
    `- **Completed**: ${batch.succeededCount} succeeded / ${batch.failedCount} failed / ${batch.cancelledCount} cancelled (Total ${batch.finishedCount})`,
    `- **Duration**: ${formatDuration(batch.totalDurationSec)}`,
    `- **Assets**: ${batch.totalMeshes} meshes, ${batch.totalMaterials} materials, ${batch.totalTextures} textures, ${batch.totalSwitches} switches`,
  ];
  if (batch.totalDedupedBytes > 0) {
    lines.push(`- **Dedupe Saved**: ${formatBytesCompact(batch.totalDedupedBytes)} (${batch.totalDedupedResources} resources)`);
  }
  if (batch.adapters.length > 0) {
    lines.push(
      `- **Adapters**: ${batch.adapters.map((a) => `${labelAdapter(a.name)} (×${a.totalCount})`).join(', ')}`,
    );
  }
  if (batch.features.length > 0) {
    lines.push(
      `- **Features**: ${batch.features.map((f) => `${labelFeature(f.id)} (×${f.itemCount})`).join(', ')}`,
    );
  }
  lines.push('', '| Mod | Status | Duration | Meshes | Textures | Switches | Warnings | Notes |');
  lines.push('| --- | --- | --- | ---: | ---: | ---: | ---: | --- |');
  for (const item of batch.finishedItems) {
    const s = item.summary;
    const statusStr = item.status === 'done' ? 'OK' : item.status === 'error' ? 'FAIL' : 'CANCELLED';
    const dur = formatDuration(s?.durationSec ?? item.durationSec);
    const meshes = s?.counts?.meshes ?? 0;
    const textures = s?.counts?.textures ?? 0;
    const switches = s?.counts?.switches ?? 0;
    const warns = (s?.warningCount ?? 0) + (s?.errorCount ?? 0);
    const note =
      item.status === 'error'
        ? (s?.errorSummary || item.error || '').replace(/\|/g, '/')
        : (s?.features ?? [])
            .slice(0, 4)
            .map((f) => labelFeature(f.id))
            .join(', ');
    lines.push(`| ${item.name.replace(/\|/g, '/')} | ${statusStr} | ${dur} | ${meshes} | ${textures} | ${switches} | ${warns} | ${note} |`);
  }
  return lines.join('\n');
}
