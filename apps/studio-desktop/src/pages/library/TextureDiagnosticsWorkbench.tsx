import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button, Checkbox, ProgressBar, Switch } from '@fluentui/react-components';
import {
  ActivityIcon,
  ChevronDownIcon,
  ChevronRightIcon,
  CloseIcon,
  RefreshIcon,
  RotateCcwIcon,
  SearchIcon,
} from '../../components/Icons';
import {
  buildCharVisualList,
  CharacterThumb,
  findCharVisual,
  type ResolvedCharVisual,
} from '../../components/CharacterAvatarPicker';
import { StatusPill, StudioSelect } from '../../components/StudioPrimitives';
import { studioFileUrl } from '../../files/studioFileUrl';
import { call } from '../../rpc/client';
import type { CharacterEntry, LibraryTextureDiagnosticsEntry, LibraryTextureDiagnosticsResult } from '../../rpc/schema';
import { useJobStore } from '../../stores/jobStore';
import {
  bytesToMb,
  DEFAULT_TEXTURE_MIP_POLICY,
  DEFAULT_TEXTURE_TIER,
  isLossyTextureTier,
  TEXTURE_MIP_POLICY_ORDER,
  TEXTURE_TIER_ORDER,
  textureMipPolicyHintKey,
  textureMipPolicyLabelKey,
  textureSkipReasonKey,
  textureTierCapDim,
  textureTierHintKey,
  textureTierIsDisabled,
  textureTierLabelKey,
  type TextureMipPolicy,
  type TextureTier,
} from './texturePolicy';
import { TexturePerfComparison } from './TexturePerfComparison';
import './texdiag.css';

type Tier = TextureTier;
type LodPreset = 'quality' | 'balanced' | 'performance';
type Scope = 'active' | 'all' | 'issues' | 'backup';
type SortKey = 'vram' | 'saving' | 'name';
type Risk = 'ok' | 'warn' | 'high';

const LOD_PRESET_HINTS: Record<LodPreset, string> = {
  quality: 'LOD1~3: 75% / 50% / 28%',
  balanced: 'LOD1~3: 55% / 30% / 15%',
  performance: 'LOD1~3: 40% / 20% / 10%',
};

const GAME_BASE_GB: Record<string, number> = {
  '1080p': 4.9,
  '2k': 7.0,
  '4k': 9.8,
};

function mbText(mb: number): string {
  if (mb >= 1024) return `${(mb / 1024).toFixed(2)} GB`;
  return `${Math.round(mb)} MB`;
}

function riskTone(risk: Risk): 'success' | 'warning' | 'error' {
  return risk === 'high' ? 'error' : risk === 'warn' ? 'warning' : 'success';
}

function entrySaving(row: LibraryTextureDiagnosticsEntry, tier: Tier): number {
  return Math.max(0, Number(row.estimates?.[tier]?.savedMb ?? 0));
}

function rowKey(row: LibraryTextureDiagnosticsEntry): string {
  return `${row.inMods ? 'mods' : 'library'}:${row.folder}`;
}

export interface TextureDiagnosticsWorkbenchProps {
  open: boolean;
  onClose: () => void;
  onLibraryChanged?: () => void;
  initialData?: LibraryTextureDiagnosticsResult | null;
  onData?: (data: LibraryTextureDiagnosticsResult) => void;
}

export function TextureDiagnosticsWorkbench({
  open,
  onClose,
  onLibraryChanged,
  initialData = null,
  onData,
}: TextureDiagnosticsWorkbenchProps) {
  const { t, i18n } = useTranslation();
  const jobs = useJobStore((s) => s.jobs);
  const upsertJob = useJobStore((s) => s.upsertJob);
  const [data, setData] = useState<LibraryTextureDiagnosticsResult | null>(initialData);
  const [characters, setCharacters] = useState<CharacterEntry[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [resolution, setResolution] = useState('2k');
  const [vramGb, setVramGb] = useState('12');
  const [scope, setScope] = useState<Scope>('all');
  const [sortKey, setSortKey] = useState<SortKey>('vram');
  const [searchQuery, setSearchQuery] = useState('');
  const [optimizeTextures, setOptimizeTextures] = useState(true);
  const [tier, setTier] = useState<Tier>(DEFAULT_TEXTURE_TIER);
  const [mipPolicy, setMipPolicy] = useState<TextureMipPolicy>(DEFAULT_TEXTURE_MIP_POLICY);
  const [compressRgba, setCompressRgba] = useState(true);
  const [lossyAcknowledged, setLossyAcknowledged] = useState(false);
  const [perfOpen, setPerfOpen] = useState(false);
  const [generateLods, setGenerateLods] = useState(true);
  const [lodPreset, setLodPreset] = useState<LodPreset>('quality');
  const [lodProtectFace, setLodProtectFace] = useState(true);
  const [lodProtectHair, setLodProtectHair] = useState(true);
  const [backup, setBackup] = useState(true);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const [jobId, setJobId] = useState('');
  const [actionBusy, setActionBusy] = useState('');
  const [actionMessage, setActionMessage] = useState('');
  const selectionInitializedRef = useRef(false);
  const onDataRef = useRef(onData);
  const onLibraryChangedRef = useRef(onLibraryChanged);
  const handledJobIdRef = useRef('');
  const scanSeqRef = useRef(0);

  useEffect(() => {
    onDataRef.current = onData;
  }, [onData]);

  useEffect(() => {
    onLibraryChangedRef.current = onLibraryChanged;
  }, [onLibraryChanged]);

  const tr = useCallback(
    (key: string, fallback: string) => t(key, fallback),
    [t],
  );

  const scan = useCallback((force = false) => {
    if (!open) return;
    const seq = ++scanSeqRef.current;
    setLoading(true);
    setError('');
    call('library.textureDiagnostics', { force, mipPolicy, compressRgba })
      .then((res) => {
        if (seq !== scanSeqRef.current) return;
        setData(res);
        onDataRef.current?.(res);
      })
      .catch((err) => {
        if (seq !== scanSeqRef.current) return;
        setError(err instanceof Error ? err.message : String(err));
      })
      .finally(() => {
        if (seq === scanSeqRef.current) setLoading(false);
      });
  }, [open, mipPolicy, compressRgba]);

  const policyRef = useRef(`${mipPolicy}:${compressRgba ? 1 : 0}`);
  useEffect(() => {
    const key = `${mipPolicy}:${compressRgba ? 1 : 0}`;
    if (policyRef.current === key) return;
    policyRef.current = key;
    if (open) scan(false);
  }, [mipPolicy, compressRgba, open, data, scan]);

  useEffect(() => {
    if (!open) {
      setLossyAcknowledged(false);
      setPerfOpen(false);
    }
  }, [open]);

  useEffect(() => {
    if (initialData && !data) setData(initialData);
  }, [initialData, data]);

  useEffect(() => {
    if (!open) return;
    if (data || initialData) return;
    scan(false);
  }, [open, data, initialData, scan]);

  useEffect(() => {
    if (!open || characters.length) return undefined;
    let cancelled = false;
    call('chars.list', {})
      .then((res) => {
        if (!cancelled) setCharacters(res.characters ?? []);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [open, characters.length]);

  useEffect(() => {
    if (!open) {
      selectionInitializedRef.current = false;
      return;
    }
    const source = data ?? initialData;
    if (!source || selectionInitializedRef.current) return;
    selectionInitializedRef.current = true;
    setSelected(new Set(
      (source.entries ?? [])
        .filter((row) => row.active)
        .map((row) => rowKey(row)),
    ));
    const first = [...(source.entries ?? [])]
      .filter((row) => row.active)
      .sort((a, b) => b.vramMb - a.vramMb)[0] ?? source.entries?.[0];
    if (first) setExpanded(new Set([rowKey(first)]));
  }, [open, data, initialData]);

  useEffect(() => {
    if (!open) return undefined;
    const onKey = (ev: KeyboardEvent) => {
      if (ev.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  const rows = useMemo(() => data?.entries ?? [], [data]);
  const charVisuals: ResolvedCharVisual[] = useMemo(
    () => buildCharVisualList(characters, i18n.language.startsWith('en')),
    [characters, i18n.language],
  );
  const filteredRows = useMemo(() => {
    let out = rows;
    if (scope === 'active') out = out.filter((r) => r.active);
    if (scope === 'issues') {
      out = out.filter((r) => r.riskLevel !== 'ok' || entrySaving(r, tier) > 0);
    }
    if (scope === 'backup') out = out.filter((r) => r.hasTextureBackup || r.hasLodBackup);
    const q = searchQuery.trim().toLowerCase();
    if (q) {
      out = out.filter(
        (r) =>
          r.folder.toLowerCase().includes(q) ||
          (r.charDisplay || '').toLowerCase().includes(q) ||
          (r.charId || '').toLowerCase().includes(q),
      );
    }
    const cmp = (a: LibraryTextureDiagnosticsEntry, b: LibraryTextureDiagnosticsEntry) => {
      if (sortKey === 'name') return a.folder.localeCompare(b.folder, i18n.language);
      if (sortKey === 'saving') return entrySaving(b, tier) - entrySaving(a, tier);
      return b.vramMb - a.vramMb;
    };
    return [...out].sort(cmp);
  }, [rows, scope, searchQuery, sortKey, tier, i18n.language]);

  const selectedRows = useMemo(
    () => rows.filter((row) => selected.has(rowKey(row))),
    [rows, selected],
  );
  const selectedSavedMb = useMemo(
    () => selectedRows.reduce((sum, row) => sum + entrySaving(row, tier), 0),
    [selectedRows, tier],
  );
  const selectedCurrentMb = useMemo(
    () => selectedRows.reduce((sum, row) => sum + row.vramMb, 0),
    [selectedRows],
  );
  const activeCount8k = data?.summary.activeCount8k ?? rows.filter((r) => r.active).reduce((s, r) => s + r.count8k, 0);
  const activeCount4k = data?.summary.activeCount4k ?? rows.filter((r) => r.active).reduce((s, r) => s + r.count4k, 0);
  const activeMip1Count = data?.summary.activeMip1Count ?? rows.filter((r) => r.active).reduce((s, r) => s + r.mip1Count, 0);
  const selectedSharedLod0Count = useMemo(
    () => selectedRows.filter((row) => !row.hasRealLods).length,
    [selectedRows],
  );
  const selectedHasBackup = useMemo(
    () => selectedRows.some((row) => row.hasTextureBackup || row.hasLodBackup),
    [selectedRows],
  );
  const scopeCounts = useMemo(
    () => ({
      active: rows.filter((r) => r.active).length,
      all: rows.length,
      issues: rows.filter((r) => r.riskLevel !== 'ok' || entrySaving(r, tier) > 0).length,
      backup: rows.filter((r) => r.hasTextureBackup || r.hasLodBackup).length,
    }),
    [rows, tier],
  );
  const allVisibleSelected =
    filteredRows.length > 0 && filteredRows.every((row) => selected.has(rowKey(row)));
  const someVisibleSelected =
    !allVisibleSelected && filteredRows.some((row) => selected.has(rowKey(row)));

  const activeRows = rows.filter((row) => row.active);
  const activeTextureMb = data?.summary.activeVramMb ?? 0;
  const baseGb = GAME_BASE_GB[resolution] ?? GAME_BASE_GB['1080p'];
  const capacityGb = Number(vramGb) || 12;
  const activeDiskMb = activeRows.reduce((sum, row) => sum + Number(row.diskMb || 0), 0);
  const sumBudget = (key: 'declaredBytes' | 'defaultBytes' | 'currentBytes' | 'worstBytes') =>
    activeRows.reduce((sum, row) => sum + (row.textureBudget?.[key] ?? row.textureMb * 1048576), 0);
  const activeBudget = activeRows.length
    ? {
        declaredBytes: sumBudget('declaredBytes'),
        defaultBytes: sumBudget('defaultBytes'),
        currentBytes: sumBudget('currentBytes'),
        worstBytes: sumBudget('worstBytes'),
        conservative: activeRows.some((row) => !row.textureBudget || row.textureBudget.conservative),
      }
    : null;
  const defaultMb = activeBudget ? bytesToMb(activeBudget.defaultBytes) : activeTextureMb;
  const currentMb = activeBudget ? bytesToMb(activeBudget.currentBytes) : activeTextureMb;
  const worstMb = activeBudget ? bytesToMb(activeBudget.worstBytes) : activeTextureMb;
  const meshMb = activeRows.reduce((sum, row) => sum + (row.meshGpuMb ?? 0), 0);
  const screenMb = (activeBudget?.conservative ? worstMb : currentMb) + meshMb;
  const activeModGb = screenMb / 1024;
  const usedGb = baseGb + activeModGb;
  const basePct = Math.min(100, (baseGb / capacityGb) * 100);
  const modPct = Math.max(0, Math.min(100 - basePct, (activeModGb / capacityGb) * 100));
  // The screen is driven by the conservative worst-case bytes (when available),
  // never by an 8K texture count alone.
  const overallRisk: Risk = usedGb >= capacityGb * 0.97
    ? 'high'
    : usedGb >= capacityGb * 0.85
      ? 'warn'
      : 'ok';
  const overallRiskLabel = overallRisk === 'high'
    ? (usedGb >= capacityGb
      ? tr('library.texdiag.riskFull', '显存顶满/超出')
      : tr('library.texdiag.riskHigh', '高风险'))
    : overallRisk === 'warn'
      ? tr('library.texdiag.riskWarn', '偏紧')
      : tr('library.texdiag.riskOk', '充足');
  const recommendedTier: TextureTier = usedGb >= capacityGb * 0.95
    ? '2k'
    : usedGb >= capacityGb * 0.85
      ? '4k'
      : 'smart';
  const job = jobId ? jobs[jobId] : undefined;
  const jobRunning = job?.status === 'running';
  const jobPct = typeof job?.progress?.percent === 'number' ? job.progress.percent : undefined;

  const jobStatus = job?.status;
  useEffect(() => {
    if (!jobId || (jobStatus !== 'done' && jobStatus !== 'error' && jobStatus !== 'cancelled')) {
      return;
    }
    if (handledJobIdRef.current === jobId) return;
    handledJobIdRef.current = jobId;
    if (jobStatus === 'done') {
      setActionMessage('');
    }
    scan(true);
    onLibraryChangedRef.current?.();
  }, [jobId, jobStatus, scan]);

  if (!open) return null;

  const toggleSelected = (row: LibraryTextureDiagnosticsEntry, next: boolean) => {
    const key = rowKey(row);
    setSelected((prev) => {
      const copy = new Set(prev);
      if (next) copy.add(key);
      else copy.delete(key);
      return copy;
    });
  };

  const toggleExpanded = (row: LibraryTextureDiagnosticsEntry) => {
    const key = rowKey(row);
    setExpanded((prev) => {
      const copy = new Set(prev);
      if (copy.has(key)) copy.delete(key);
      else copy.add(key);
      return copy;
    });
  };

  const startOptimize = async () => {
    const textureWritesEnabled = optimizeTextures && !textureTierIsDisabled(tier);
    const needsLossyAck = textureWritesEnabled && isLossyTextureTier(tier);
    if (
      !selectedRows.length ||
      (!textureWritesEnabled && !generateLods) ||
      (needsLossyAck && !lossyAcknowledged) ||
      jobRunning
    ) {
      return;
    }
    setActionMessage('');
    try {
      const cap = textureTierCapDim(tier);
      const res = await call('library.optimizeTextures', {
        folders: selectedRows.map((row) => ({ folder: row.folder, inMods: row.inMods })),
        optimizeTextures: textureWritesEnabled,
        samplingTier: tier,
        mipPolicy,
        ...(cap ? { maxDim: cap } : {}),
        backup,
        compressRgba,
        generateLods,
        lodPreset,
        lodProtectFace,
        lodProtectHair,
      });
      setJobId(res.jobId);
      upsertJob({
        jobId: res.jobId,
        kind: 'texopt',
        label:
          generateLods && !textureWritesEnabled
            ? tr('library.texdiag.lodBatchJob', '批量 LOD 生成')
            : tr('queue.texoptJob', '批量贴图优化'),
        status: 'running',
      });
      setActionMessage(tr('library.texdiag.jobStarted', '批量优化已进入后台任务，可在右上角任务中心查看进度。'));
    } catch (err) {
      setActionMessage(err instanceof Error ? err.message : String(err));
    }
  };

  const restoreRow = async (row: LibraryTextureDiagnosticsEntry) => {
    const params = { packageDir: row.path };
    if (row.hasLodBackup && row.restoreLodFirst) await call('eff.lod.revert', params);
    if (row.hasTextureBackup) await call('eff.optimize.revertTextures', params);
    if (row.hasLodBackup && !row.restoreLodFirst) await call('eff.lod.revert', params);
  };

  const revertOne = async (row: LibraryTextureDiagnosticsEntry) => {
    if (actionBusy) return;
    setActionBusy('revert');
    try {
      await restoreRow(row);
      setActionMessage(tr('library.texdiag.revertOneDone', '已还原该模组的优化备份。'));
    } catch (err) {
      setActionMessage(err instanceof Error ? err.message : String(err));
    } finally {
      setActionBusy('');
    }
    scan(true);
    onLibraryChanged?.();
  };

  const runBackupAction = async (kind: 'revert' | 'clear') => {
    const targets = selectedRows.filter((row) =>
      kind === 'revert' ? row.hasTextureBackup || row.hasLodBackup : row.hasTextureBackup,
    );
    if (!targets.length || actionBusy) return;
    setActionBusy(kind);
    setActionMessage('');
    let okCount = 0;
    let failCount = 0;
    for (const row of targets) {
      try {
        if (kind === 'revert') {
          await restoreRow(row);
        } else {
          await call('eff.optimize.clearBackup', { packageDir: row.path });
        }
        okCount += 1;
      } catch {
        failCount += 1;
      }
    }
    setActionBusy('');
    setActionMessage(
      kind === 'revert'
        ? tr('library.texdiag.revertDone', '备份还原完成：成功 {{ok}} 个，失败 {{fail}} 个。').replace('{{ok}}', String(okCount)).replace('{{fail}}', String(failCount))
        : tr('library.texdiag.clearDone', '备份清理完成：成功 {{ok}} 个，失败 {{fail}} 个。').replace('{{ok}}', String(okCount)).replace('{{fail}}', String(failCount)),
    );
    scan(true);
    onLibraryChanged?.();
  };

  const runClearAllBackups = async () => {
    const targets = rows.filter((row) => row.hasTextureBackup);
    if (!targets.length || actionBusy) return;
    setActionBusy('clear');
    let okCount = 0;
    let failCount = 0;
    for (const row of targets) {
      try {
        await call('eff.optimize.clearBackup', { packageDir: row.path });
        okCount += 1;
      } catch {
        failCount += 1;
      }
    }
    setActionBusy('');
    setActionMessage(
      tr('library.texdiag.clearDone', '备份清理完成：成功 {{ok}} 个，失败 {{fail}} 个。')
        .replace('{{ok}}', String(okCount))
        .replace('{{fail}}', String(failCount)),
    );
    scan(true);
    onLibraryChanged?.();
  };

  const scopeOptions = [
    { value: 'all', label: tr('library.texdiag.scopeAll', '全部') },
    { value: 'active', label: tr('library.texdiag.scopeActive', '已激活') },
    { value: 'issues', label: tr('library.texdiag.scopeIssues', '有问题') },
    { value: 'backup', label: tr('library.texdiag.scopeBackup', '有备份') },
  ];
  const sortOptions = [
    { value: 'vram', label: tr('library.texdiag.sortVram', '显存占用') },
    { value: 'saving', label: tr('library.texdiag.sortSaving', '可节省') },
    { value: 'name', label: tr('library.texdiag.sortName', '名称') },
  ];
  const batchTextureWrites = optimizeTextures && !textureTierIsDisabled(tier);
  const canReencode = batchTextureWrites && tier !== 'strict';
  const effectiveMips = canReencode ? mipPolicy : 'keep';
  const batchBlockedByLossyAck = batchTextureWrites && isLossyTextureTier(tier) && !lossyAcknowledged;

  return (
    <div
      className="texdiag-overlay"
      role="presentation"
      onMouseDown={(ev) => {
        if (ev.target === ev.currentTarget) onClose();
      }}
    >
      <section className="texdiag-workbench" role="dialog" aria-modal="true" aria-label={tr('library.texdiag.title', '显存诊断与批量优化')}>
        <header className="texdiag-header">
          <div className="texdiag-title-wrap">
            <span className="texdiag-title-icon"><ActivityIcon size={14} /></span>
            <h2>{tr('library.texdiag.title', '显存优化')}</h2>
            <StatusPill tone={riskTone(overallRisk)}>{overallRiskLabel}</StatusPill>
          </div>
          <div className="texdiag-header-controls">
            <div className="studio-seg-group" role="group" title={tr('library.texdiag.resolution', '游戏分辨率')}>
              {[
                ['1080p', '1080P'],
                ['2k', '2K'],
                ['4k', '4K'],
              ].map(([value, label]) => (
                <button
                  key={value}
                  type="button"
                  className={`studio-seg-btn ${resolution === value ? 'studio-seg-btn-active' : ''}`}
                  aria-pressed={resolution === value}
                  onClick={() => setResolution(value)}
                >
                  {label}
                </button>
              ))}
            </div>
            <label className="texdiag-gpu-select">
              <span>{tr('library.texdiag.vramShort', '显卡')}</span>
              <StudioSelect
                value={vramGb}
                onChange={setVramGb}
                options={['8', '10', '12', '16', '20', '24'].map((v) => ({ value: v, label: `${v} GB` }))}
                ariaLabel={tr('library.texdiag.vram', '显卡显存')}
              />
            </label>
            <Button
              size="small"
              appearance={perfOpen ? 'primary' : 'secondary'}
              data-testid="texdiag-perf-toggle"
              aria-pressed={perfOpen}
              onClick={() => setPerfOpen((open) => !open)}
            >
              {perfOpen ? tr('library.texdiag.perf.hide', '收起运行时报告对比') : tr('library.texdiag.perf.show', '打开运行时报告对比')}
            </Button>
            <Button
              size="small"
              icon={<RefreshIcon size={13} />}
              disabled={loading}
              onClick={() => scan(true)}
            >
              {tr('library.texdiag.rescan', '重新扫描')}
            </Button>
            <Button
              size="small"
              appearance="subtle"
              icon={<CloseIcon size={13} />}
              title={tr('common.close', '关闭')}
              aria-label={tr('common.close', '关闭')}
              onClick={onClose}
            />
          </div>
        </header>

        <section className="texdiag-summary-strip">
          <div className="texdiag-meter-cell">
            <div className="texdiag-meter-head">
              <div className="texdiag-meter-title">
                <strong>{tr('library.texdiag.sceneVram', '预计显存')}</strong>
                <span>{tr('library.texdiag.estimatedLoad', '估算加载（非磁盘）')}</span>
              </div>
              <span className={`texdiag-meter-value texdiag-text-${overallRisk}`}>
                {`${usedGb.toFixed(2)} / ${capacityGb.toFixed(0)} GB (${Math.round((usedGb / capacityGb) * 100)}%)`}
              </span>
            </div>
            <div className="texdiag-meter" aria-label={tr('library.texdiag.memoryBudget', '显存预算')}>
              <div className="texdiag-meter-base" style={{ width: `${basePct}%` }} />
              <div
                className={`texdiag-meter-fill texdiag-risk-${overallRisk}`}
                style={{ width: `${modPct}%` }}
              />
            </div>
            <div className="texdiag-meter-note">
              {tr('library.texdiag.meterSource', '{{base}} + Mod {{mods}}')
                .replace(
                  '{{base}}',
                  tr('library.texdiag.meterBase', '{{res}} ~{{gb}} GB')
                    .replace('{{res}}', resolution === '1080p' ? '1080P' : resolution.toUpperCase())
                    .replace('{{gb}}', baseGb.toFixed(1)),
                )
                .replace('{{mods}}', mbText(screenMb))}
            </div>
            <div className="texdiag-meter-note">
              {tr('library.texdiag.diskLoad', '磁盘 {{disk}} · 估算加载 {{load}}')
                .replace('{{disk}}', mbText(activeDiskMb))
                .replace('{{load}}', mbText(screenMb))}
            </div>
            <div className="texdiag-meter-note">
              {tr('library.texdiag.budgetScreen', '默认 {{default}} · 当前 {{current}} · 最差 {{worst}}')
                .replace('{{default}}', mbText(defaultMb))
                .replace('{{current}}', mbText(currentMb))
                .replace('{{worst}}', mbText(worstMb))}
              {activeBudget?.conservative
                ? ` ${tr('library.texdiag.budgetConservativeTag', '（按保守值评估）')}`
                : ''}
            </div>
          </div>

          <div className="texdiag-kpi-cell">
            <span>{tr('library.texdiag.largeTexturesActive', '已启用贴图')}</span>
            <strong>
              {tr('library.texdiag.largeTexturesCount', '{{c8k}} 张 8K / {{c4k}} 张 4K')
                .replace('{{c8k}}', String(activeCount8k))
                .replace('{{c4k}}', String(activeCount4k))}
            </strong>
            <small>
              {activeMip1Count > 0
                ? tr('library.texdiag.mipsMissingCount', '缺 Mip: {{count}}').replace('{{count}}', String(activeMip1Count))
                : tr('library.texdiag.mipsOk', 'Mipmap 正常')}
            </small>
          </div>

          <div className="texdiag-kpi-cell">
            <span>{tr('library.texdiag.estSaving', '预计可省')}</span>
            <strong className={selectedSavedMb > 0 ? 'texdiag-good-text' : ''}>{mbText(selectedSavedMb)}</strong>
            <small>
              {tr('library.texdiag.selectedCount', '已选 {{count}} 个').replace('{{count}}', String(selectedRows.length))}
            </small>
          </div>

          <div className="texdiag-kpi-cell">
            <span>{tr('library.texdiag.backupUsage', '备份占用')}</span>
            <div className="texdiag-backup-val-row">
              <strong>{mbText(data?.summary.backupMb ?? 0)}</strong>
              <Button
                size="small"
                appearance="subtle"
                disabled={!rows.some((r) => r.hasTextureBackup) || Boolean(actionBusy)}
                onClick={() => void runClearAllBackups()}
              >
                {actionBusy === 'clear' ? tr('library.texdiag.clearing', '清理中…') : tr('library.texdiag.clearAllBackups', '清空备份')}
              </Button>
            </div>
          </div>
        </section>

        {perfOpen && (
          <section className="texdiag-perf-pane">
            <TexturePerfComparison />
          </section>
        )}
        <main className="texdiag-main" hidden={perfOpen}>
          <section className="texdiag-list-pane">
            <div className="texdiag-list-toolbar">
              <div className="texdiag-list-left">
                <Checkbox
                  checked={allVisibleSelected ? true : someVisibleSelected ? 'mixed' : false}
                  disabled={filteredRows.length === 0}
                  title={
                    allVisibleSelected
                      ? tr('library.texdiag.unselectVisible', '取消全选')
                      : tr('library.texdiag.selectVisible', '全选当前')
                  }
                  aria-label={
                    allVisibleSelected
                      ? tr('library.texdiag.unselectVisible', '取消全选')
                      : tr('library.texdiag.selectVisible', '全选当前')
                  }
                  onChange={() => {
                    setSelected((prev) => {
                      const copy = new Set(prev);
                      if (allVisibleSelected) {
                        filteredRows.forEach((row) => copy.delete(rowKey(row)));
                      } else {
                        filteredRows.forEach((row) => copy.add(rowKey(row)));
                      }
                      return copy;
                    });
                  }}
                />
                <div className="studio-seg-group" role="group">
                  {scopeOptions.map((opt) => (
                    <button
                      key={opt.value}
                      type="button"
                      className={`studio-seg-btn ${scope === opt.value ? 'studio-seg-btn-active' : ''}`}
                      aria-pressed={scope === opt.value}
                      onClick={() => setScope(opt.value as Scope)}
                    >
                      <span>{opt.label}</span>
                      <span className="texdiag-scope-count">{scopeCounts[opt.value as Scope]}</span>
                    </button>
                  ))}
                </div>
              </div>
              <div className="texdiag-list-tools">
                <label className="texdiag-search-box">
                  <SearchIcon size={12} />
                  <input
                    type="text"
                    value={searchQuery}
                    onChange={(ev) => setSearchQuery(ev.target.value)}
                    placeholder={tr('library.texdiag.searchPlaceholder', '筛选模组…')}
                    aria-label={tr('library.texdiag.searchPlaceholder', '筛选模组…')}
                  />
                </label>
                <StudioSelect value={sortKey} onChange={(v) => setSortKey(v as SortKey)} options={sortOptions} ariaLabel={tr('library.texdiag.sort', '排序')} />
              </div>
            </div>

            <div className="texdiag-rows">
              {error ? <div className="texdiag-error">{error}</div> : null}
              {loading ? <div className="texdiag-empty">{tr('library.texdiag.scanning', '正在扫描模组库…')}</div> : null}
              {!loading && filteredRows.length === 0 ? <div className="texdiag-empty">{tr('library.texdiag.empty', '当前范围没有可显示的模组。')}</div> : null}
              {filteredRows.map((row) => {
                const key = rowKey(row);
                const isOpen = expanded.has(key);
                const saved = entrySaving(row, tier);
                const after = Math.max(0, row.vramMb - saved);
                const savePct = row.vramMb > 0 ? Math.round((saved / row.vramMb) * 100) : 0;
                const previewUrl = row.preview ? studioFileUrl(row.preview.rootId, row.preview.relativePath) : '';
                const charVisual = findCharVisual(row.charId || row.charDisplay, charVisuals);
                return (
                  <article
                    className="texdiag-row"
                    key={key}
                    data-risk={row.riskLevel}
                    data-open={isOpen ? '1' : undefined}
                  >
                    <div className="texdiag-row-main">
                      <Checkbox
                        checked={selected.has(key)}
                        onChange={(_ev, d) => toggleSelected(row, Boolean(d.checked))}
                        aria-label={row.folder}
                      />
                      {previewUrl ? (
                        <span className="texdiag-avatar" aria-hidden="true" onClick={() => toggleExpanded(row)}>
                          <span className="texdiag-avatar-fallback">{(row.charDisplay || row.folder).slice(0, 1)}</span>
                          <img
                            src={previewUrl}
                            alt=""
                            loading="lazy"
                            onError={(ev) => {
                              ev.currentTarget.remove();
                            }}
                          />
                        </span>
                      ) : (
                        <span className="texdiag-avatar-wrap" onClick={() => toggleExpanded(row)}>
                          <CharacterThumb
                            visual={charVisual}
                            fallbackText={(row.charDisplay || row.folder).slice(0, 1)}
                            size={30}
                            radius={8}
                          />
                        </span>
                      )}
                      <div className="texdiag-mod-name" onClick={() => toggleExpanded(row)}>
                        <div className="texdiag-name-line">
                          <span className={row.active ? 'texdiag-state-active' : 'texdiag-state-inactive'}>
                            {row.active ? tr('library.texdiag.active', '已激活') : tr('library.texdiag.inactive', '未激活')}
                          </span>
                          <strong title={row.path}>{row.folder}</strong>
                        </div>
                        <div className="texdiag-badge-line">
                          {row.count8k > 0 ? <span className="texdiag-issue texdiag-issue-high">8K×{row.count8k}</span> : null}
                          {row.count4k > 0 ? <span className="texdiag-issue texdiag-issue-warn">4K×{row.count4k}</span> : null}
                          {row.mip1Count > 0 ? (
                            <span className="texdiag-issue texdiag-issue-warn">
                              {tr('library.texdiag.missingMipBadge', '缺Mip×{{count}}').replace('{{count}}', String(row.mip1Count))}
                            </span>
                          ) : null}
                          {row.uncompressedCount > 0 ? (
                            <span className="texdiag-issue texdiag-issue-warn">
                              {tr('library.texdiag.uncompressedBadge', '未压缩×{{count}}').replace('{{count}}', String(row.uncompressedCount))}
                            </span>
                          ) : null}
                          {row.estimatedRenderers >= 500 ? (
                            <span className={`texdiag-issue ${row.estimatedRenderers >= 1000 ? 'texdiag-issue-high' : 'texdiag-issue-warn'}`}>
                              {tr('library.texdiag.renderersBadge', '渲染器 {{count}}').replace('{{count}}', String(row.estimatedRenderers))}
                            </span>
                          ) : null}
                          {row.uvOccupancyPct != null && row.uvOccupancyPct < 55 ? (
                            <span className="texdiag-issue texdiag-issue-info">
                              {tr('library.texdiag.uvLowBadge', 'UV仅{{pct}}%').replace('{{pct}}', row.uvOccupancyPct.toFixed(0))}
                            </span>
                          ) : null}
                          {row.wrapUnsafeCount > 0 ? (
                            <span className="texdiag-issue texdiag-issue-neutral">
                              {tr('library.texdiag.tiledUvBadge', '平铺UV')}
                            </span>
                          ) : null}
                          {row.hasRealLods ? (
                            <span className="texdiag-issue texdiag-issue-ok">
                              {row.hasAutoLod
                                ? tr('library.texdiag.autoLodBadge', 'Auto-LOD')
                                : `LOD0~${Math.max(...(row.lodLevels?.length ? row.lodLevels : [1]))}`}
                            </span>
                          ) : (
                            <span className="texdiag-issue texdiag-issue-info">
                              {tr('library.texdiag.sharedLod0Badge', '共享LOD0')}
                            </span>
                          )}
                          {row.optimizedMode ? <span className="texdiag-issue texdiag-issue-ok">{row.optimizedMode}</span> : null}
                        </div>
                      </div>
                      <div className="texdiag-row-metrics" onClick={() => toggleExpanded(row)}>
                        <strong className={`texdiag-current-${row.riskLevel}`}>{mbText(row.vramMb)}</strong>
                        {saved > 0 ? (
                          <>
                            <span className="texdiag-after-text">→ {mbText(after)}</span>
                            <em>-{mbText(saved)} ({savePct}%)</em>
                          </>
                        ) : (
                          <span className="texdiag-metric-sub">
                            {row.optimizedMode ? tr('library.texdiag.alreadyOptimized', '已优化') : '—'}
                          </span>
                        )}
                      </div>
                      <div className="texdiag-row-actions">
                        {row.hasTextureBackup || row.hasLodBackup ? (
                          <button
                            type="button"
                            className="texdiag-mini-btn"
                            disabled={Boolean(actionBusy)}
                            onClick={() => void revertOne(row)}
                            title={tr('library.texdiag.revertOne', '还原备份')}
                          >
                            <RotateCcwIcon size={13} />
                          </button>
                        ) : <span className="texdiag-mini-spacer" />}
                        <button
                          type="button"
                          className="texdiag-expander"
                          onClick={() => toggleExpanded(row)}
                          aria-expanded={isOpen}
                          aria-label={row.folder}
                        >
                          {isOpen ? <ChevronDownIcon size={13} /> : <ChevronRightIcon size={13} />}
                        </button>
                      </div>
                    </div>
                    {isOpen ? (
                      <div className="texdiag-row-detail">
                        <span>{tr('library.texdiag.texVram', '贴图显存')} <b>{mbText(row.textureMb)}</b> ({row.textureCount})</span>
                        <span>{tr('library.texdiag.meshGpu', '网格缓冲')} <b>{mbText(row.meshGpuMb ?? 0)}</b></span>
                        {row.uvOccupancyPct != null ? (
                          <span>UV <b>{`${row.uvOccupancyPct.toFixed(1)}%`}</b></span>
                        ) : row.wrapUnsafeCount > 0 ? (
                          <span>UV <b>{tr('library.texdiag.uvWrapUnsafeShort', '平铺/偏移')}</b></span>
                        ) : null}
                        <span>{tr('library.texdiag.renderers', '渲染器')} <b>{row.estimatedRenderers}</b></span>
                        <span>{tr('library.texdiag.disk', '磁盘')} <b>{mbText(row.diskMb)}</b></span>
                        <span>{tr('library.texdiag.backup', '备份')} <b>{mbText(row.textureBackupMb)}</b></span>
                        {row.textureBudget ? (
                          <span>
                            {tr('library.texdiag.budgetRow', '预算 默认 {{default}} / 当前 {{current}} / 最差 {{worst}}')
                              .replace('{{default}}', mbText(bytesToMb(row.textureBudget.defaultBytes)))
                              .replace('{{current}}', mbText(bytesToMb(row.textureBudget.currentBytes)))
                              .replace('{{worst}}', mbText(bytesToMb(row.textureBudget.worstBytes)))}
                            {row.textureBudget.conservative
                              ? ` ${tr('library.texdiag.budgetConservativeTag', '（按保守值评估）')}`
                              : ''}
                          </span>
                        ) : null}
                        {row.skipReasons?.length ? (
                          <span className="texdiag-skip-list">
                            {tr('library.texdiag.skipTitle', '跳过项')}
                            {' '}
                            {row.skipReasons.map((code) => (
                              <span key={code} className="texdiag-issue texdiag-issue-neutral">
                                {t(textureSkipReasonKey(code), { defaultValue: code, code })}
                              </span>
                            ))}
                          </span>
                        ) : null}
                        {row.error ? <span className="texdiag-warn-text">{row.error}</span> : null}
                      </div>
                    ) : null}
                  </article>
                );
              })}
            </div>
          </section>

          <aside className="texdiag-policy-pane">
            <div className="texdiag-policy-scroll">
              <div className="texdiag-policy-head">
                <h3>{tr('library.texdiag.batchPolicy', '优化设置')}</h3>
                <span className="texdiag-meta-tag">
                  {tr('library.texdiag.selectedCount', '已选 {{count}} 个').replace('{{count}}', String(selectedRows.length))}
                </span>
              </div>

              <section className="texdiag-section" data-disabled={!optimizeTextures ? '1' : undefined}>
                <div className="texdiag-section-head">
                  <strong>{tr('library.texdiag.samplingTier', '贴图策略')}</strong>
                  <div className="texdiag-section-right">
                    <span className="texdiag-meta-tag">{tr(textureTierLabelKey(tier), tier)}</span>
                    <Switch checked={optimizeTextures} onChange={(_ev, d) => setOptimizeTextures(Boolean(d.checked))} />
                  </div>
                </div>
                <div className="studio-seg-group texdiag-tier-seg" role="group" aria-label={tr('library.texdiag.samplingTier', '贴图策略')}>
                  {TEXTURE_TIER_ORDER.map((key) => (
                    <button
                      key={key}
                      type="button"
                      title={tr(textureTierHintKey(key), key)}
                      aria-pressed={tier === key}
                      data-testid={`texdiag-tier-${key}`}
                      className={`studio-seg-btn ${tier === key && optimizeTextures ? 'studio-seg-btn-active' : ''}`}
                      onClick={() => {
                        setOptimizeTextures(true);
                        if (key !== tier) setLossyAcknowledged(false);
                        setTier(key);
                      }}
                    >
                      {tr(textureTierLabelKey(key), key)}
                    </button>
                  ))}
                </div>
                <div className="texdiag-tier-hint">{tr(textureTierHintKey(tier), '')}</div>
                {textureTierIsDisabled(tier) ? (
                  <div className="texdiag-tier-hint">
                    {tr('library.texdiag.originalHint', '保持原样：不重写任何贴图文件。')}
                  </div>
                ) : null}
                {optimizeTextures && isLossyTextureTier(tier) ? (
                  <>
                    <div className="texdiag-warn-text">
                      {t('library.texdiag.lossyWarning', {
                        defaultValue: '此预设会把超过 {{cap}} 的贴图降采样；仅在明确接受画质取舍时使用。',
                        cap: textureTierCapDim(tier) === 2048 ? '2K' : textureTierCapDim(tier) === 1024 ? '1K' : '4K',
                      })}
                    </div>
                    <Checkbox
                      className="texdiag-lossy-ack"
                      data-testid="texdiag-lossy-ack"
                      checked={lossyAcknowledged}
                      label={tr('library.texdiag.lossyAck', '我了解此预设会降低分辨率')}
                      onChange={(_ev, d) => setLossyAcknowledged(Boolean(d.checked))}
                    />
                  </>
                ) : null}
                <div className="texdiag-tier-hint">
                  {tr('library.texdiag.recommendTier', '建议：{{tier}}（按保守预算）').replace(
                    '{{tier}}',
                    tr(textureTierLabelKey(recommendedTier), recommendedTier),
                  )}
                </div>
              </section>

              <section
                className="texdiag-section"
                data-disabled={!canReencode ? '1' : undefined}
              >
                <div className="texdiag-section-head">
                  <strong>{tr('library.texdiag.mipPolicy', 'Mipmap 策略')}</strong>
                  <span className="texdiag-meta-tag">{tr(textureMipPolicyLabelKey(effectiveMips), effectiveMips)}</span>
                </div>
                <div className="studio-seg-group texdiag-tier-seg" role="group" aria-label={tr('library.texdiag.mipPolicy', 'Mipmap 策略')}>
                  {TEXTURE_MIP_POLICY_ORDER.map((policy) => (
                    <button
                      key={policy}
                      type="button"
                      title={tr(textureMipPolicyHintKey(policy), policy)}
                      aria-pressed={effectiveMips === policy}
                      disabled={!canReencode}
                      data-testid={`texdiag-mip-${policy}`}
                      className={`studio-seg-btn ${effectiveMips === policy ? 'studio-seg-btn-active' : ''}`}
                      onClick={() => setMipPolicy(policy)}
                    >
                      {tr(textureMipPolicyLabelKey(policy), policy)}
                    </button>
                  ))}
                </div>
                <div className="texdiag-tier-hint">{tr(textureMipPolicyHintKey(effectiveMips), '')}</div>
              </section>

              <section className="texdiag-section" data-disabled={!generateLods ? '1' : undefined}>
                <div className="texdiag-section-head">
                  <strong>{tr('library.texdiag.lodSection', '生成 LOD1~3')}</strong>
                  <div className="texdiag-section-right">
                    <span className="texdiag-meta-tag">
                      {tr('library.texdiag.lodNeedCount', '缺 LOD: {{count}}').replace('{{count}}', String(selectedSharedLod0Count))}
                    </span>
                    <Switch checked={generateLods} onChange={(_ev, d) => setGenerateLods(Boolean(d.checked))} />
                  </div>
                </div>
                <div className="studio-seg-group texdiag-lod-seg" role="group" aria-label={tr('lod.presetTitle', '减面预设')}>
                  {(
                    [
                      ['quality', tr('lod.presetQualityShort', '质量')],
                      ['balanced', tr('lod.presetBalancedShort', '均衡')],
                      ['performance', tr('lod.presetPerformanceShort', '性能')],
                    ] as const
                  ).map(([id, label]) => (
                    <button
                      key={id}
                      type="button"
                      className={`studio-seg-btn ${lodPreset === id ? 'studio-seg-btn-active' : ''}`}
                      title={LOD_PRESET_HINTS[id]}
                      aria-pressed={lodPreset === id}
                      onClick={() => {
                        setGenerateLods(true);
                        setLodPreset(id);
                      }}
                    >
                      {label}
                    </button>
                  ))}
                </div>
                <div className="texdiag-lod-subopts">
                  <label>
                    <Checkbox
                      checked={lodProtectFace}
                      disabled={!generateLods}
                      onChange={(_ev, d) => setLodProtectFace(Boolean(d.checked))}
                    />
                    <span>{tr('library.texdiag.lodProtectFaceShort', '保护脸部')}</span>
                  </label>
                  <label>
                    <Checkbox
                      checked={lodProtectHair}
                      disabled={!generateLods}
                      onChange={(_ev, d) => setLodProtectHair(Boolean(d.checked))}
                    />
                    <span>{tr('library.texdiag.lodProtectHairShort', '保护头发')}</span>
                  </label>
                </div>
              </section>

              <section className="texdiag-section texdiag-switch-list">
                <div className="texdiag-switch-row" title={tr('library.texdiag.compressHint', '将未压缩 RGBA 转为 BC7/BC5')}>
                  <span>{tr('library.texdiag.compressBc', '压缩未压缩贴图')}</span>
                  <Switch checked={canReencode && compressRgba} disabled={!canReencode} onChange={(_ev, d) => setCompressRgba(Boolean(d.checked))} />
                </div>
                <div className="texdiag-switch-row" title=".studio-tex-backup / .auto-lod-backup.ini">
                  <span>{tr('library.texdiag.keepBackup', '优化前备份')}</span>
                  <Switch checked={backup} onChange={(_ev, d) => setBackup(Boolean(d.checked))} />
                </div>
              </section>

              <section className="texdiag-estimate-compact">
                <div>
                  <span>{tr('library.texdiag.before', '优化前')}</span>
                  <strong>{mbText(selectedCurrentMb)}</strong>
                </div>
                <div>
                  <span>{tr('library.texdiag.after', '优化后')}</span>
                  <strong className="texdiag-good-text">{mbText(Math.max(0, selectedCurrentMb - (batchTextureWrites ? selectedSavedMb : 0)))}</strong>
                </div>
                <div>
                  <span>{tr('library.texdiag.netSaved', '预计省')}</span>
                  <strong className="texdiag-good-text">{mbText(batchTextureWrites ? selectedSavedMb : 0)}</strong>
                </div>
              </section>

            </div>

            <div className="texdiag-action-zone">
              {jobRunning ? (
                <div className="texdiag-job-progress">
                  <div><span>{tr('library.texdiag.running', '优化中')}</span><b>{jobPct == null ? '' : `${Math.round(jobPct)}%`}</b></div>
                  <ProgressBar value={jobPct} max={100} />
                </div>
              ) : null}
              {actionMessage ? <div className="texdiag-action-message">{actionMessage}</div> : null}
              <Button
                appearance="primary"
                size="large"
                data-testid="texdiag-run"
                disabled={
                  !selectedRows.length ||
                  (!batchTextureWrites && !generateLods) ||
                  batchBlockedByLossyAck ||
                  jobRunning
                }
                onClick={() => void startOptimize()}
              >
                {batchTextureWrites && generateLods
                  ? tr('library.texdiag.runBatchBoth', '开始优化（贴图 + LOD）')
                  : generateLods
                    ? tr('library.texdiag.runBatchLod', '开始生成 LOD1~3')
                    : tr('library.texdiag.runBatch', '开始优化贴图')}
              </Button>
              <Button appearance="secondary" disabled={!selectedHasBackup || Boolean(actionBusy)} onClick={() => void runBackupAction('revert')} icon={<RotateCcwIcon size={14} />}>
                {actionBusy === 'revert' ? tr('library.texdiag.reverting', '还原中…') : tr('library.texdiag.revertSelected', '还原备份')}
              </Button>
            </div>
          </aside>
        </main>
      </section>
    </div>
  );
}
