import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button, Checkbox, ProgressBar } from '@fluentui/react-components';
import {
  ActivityIcon,
  ChevronDownIcon,
  ChevronRightIcon,
  RefreshIcon,
  RotateCcwIcon,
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

type Tier = 'lossless' | '4k' | '2k' | '1k';
type Scope = 'active' | 'all' | 'issues' | 'backup';
type SortKey = 'vram' | 'saving' | 'name';
type Risk = 'ok' | 'warn' | 'high';

const GAME_BASE_GB: Record<string, number> = {
  '1080p': 4.9,
  '2k': 7.0,
  '4k': 9.8,
};

const TIER_LABELS: Record<Tier, string> = {
  lossless: '原图无损紧排',
  '4k': 'UV紧排 · 上限4K',
  '2k': 'UV紧排 · 上限2K',
  '1k': 'UV紧排 · 上限1K',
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
  const [scope, setScope] = useState<Scope>('active');
  const [sortKey, setSortKey] = useState<SortKey>('vram');
  const [tier, setTier] = useState<Tier>('4k');
  const [generateMips, setGenerateMips] = useState(true);
  const [compressRgba, setCompressRgba] = useState(true);
  const [backup, setBackup] = useState(true);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const [jobId, setJobId] = useState('');
  const [actionBusy, setActionBusy] = useState('');
  const [actionMessage, setActionMessage] = useState('');
  const selectionInitializedRef = useRef(false);

  const tr = useCallback(
    (key: string, fallback: string) => t(key, fallback),
    [t],
  );

  const scan = useCallback((force = false) => {
    if (!open) return;
    setLoading(true);
    setError('');
    call('library.textureDiagnostics', { force })
      .then((res) => {
        setData(res);
        onData?.(res);
      })
      .catch((err) => {
        setError(err instanceof Error ? err.message : String(err));
      })
      .finally(() => setLoading(false));
  }, [open, onData]);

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
    if (scope === 'backup') out = out.filter((r) => r.hasTextureBackup);
    const cmp = (a: LibraryTextureDiagnosticsEntry, b: LibraryTextureDiagnosticsEntry) => {
      if (sortKey === 'name') return a.folder.localeCompare(b.folder, i18n.language);
      if (sortKey === 'saving') return entrySaving(b, tier) - entrySaving(a, tier);
      return b.vramMb - a.vramMb;
    };
    return [...out].sort(cmp);
  }, [rows, scope, sortKey, tier, i18n.language]);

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
  const librarySavedMb = useMemo(
    () => rows.reduce((sum, row) => sum + entrySaving(row, tier), 0),
    [rows, tier],
  );

  const activeTextureMb = data?.summary.activeVramMb ?? 0;
  const baseGb = GAME_BASE_GB[resolution] ?? GAME_BASE_GB['1080p'];
  const capacityGb = Number(vramGb) || 12;
  const activeModGb = activeTextureMb / 1024;
  const usedGb = baseGb + activeModGb;
  const basePct = Math.min(100, (baseGb / capacityGb) * 100);
  const modPct = Math.max(0, Math.min(100 - basePct, (activeModGb / capacityGb) * 100));
  const activeRows = rows.filter((row) => row.active);
  const activeHas8k = activeRows.some((row) => row.count8k > 0);
  const overallRisk: Risk = usedGb >= capacityGb * 0.95 || activeHas8k
    ? 'high'
    : usedGb >= capacityGb * 0.85
      ? 'warn'
      : 'ok';
  const overallRiskLabel = overallRisk === 'high'
    ? (usedGb >= capacityGb
      ? tr('library.texdiag.riskFull', '显存顶满/超出')
      : activeHas8k
        ? tr('library.texdiag.riskHigh8k', '含 8K 贴图高风险')
        : tr('library.texdiag.riskHigh', '高风险'))
    : overallRisk === 'warn'
      ? tr('library.texdiag.riskWarn', '偏紧')
      : tr('library.texdiag.riskOk', '充足');
  const job = jobId ? jobs[jobId] : undefined;
  const jobRunning = job?.status === 'running';
  const jobPct = typeof job?.progress?.percent === 'number' ? job.progress.percent : undefined;

  useEffect(() => {
    if (!jobId || !job || (job.status !== 'done' && job.status !== 'error' && job.status !== 'cancelled')) return;
    scan(true);
    onLibraryChanged?.();
  }, [jobId, job, scan, onLibraryChanged]);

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
    if (!selectedRows.length || jobRunning) return;
    setActionMessage('');
    try {
      const cap = tier === '4k' ? 4096 : tier === '2k' ? 2048 : tier === '1k' ? 1024 : 4096;
      const res = await call('library.optimizeTextures', {
        folders: selectedRows.map((row) => ({ folder: row.folder, inMods: row.inMods })),
        samplingTier: tier,
        maxDim: cap,
        generateMips,
        backup,
        compressRgba,
      });
      setJobId(res.jobId);
      upsertJob({
        jobId: res.jobId,
        kind: 'texopt',
        label: tr('queue.texoptJob', '贴图优化'),
        status: 'running',
      });
      setActionMessage(tr('library.texdiag.jobStarted', '批量优化已进入后台任务，可关闭窗口后在转换页查看。'));
    } catch (err) {
      setActionMessage(err instanceof Error ? err.message : String(err));
    }
  };

  const revertOne = async (row: LibraryTextureDiagnosticsEntry) => {
    if (actionBusy) return;
    setActionBusy('revert');
    try {
      await call('eff.optimize.revertTextures', { packageDir: row.path });
      setActionMessage(tr('library.texdiag.revertOneDone', '已还原该模组的贴图备份。'));
    } catch (err) {
      setActionMessage(err instanceof Error ? err.message : String(err));
    } finally {
      setActionBusy('');
    }
    scan(true);
    onLibraryChanged?.();
  };

  const runBackupAction = async (kind: 'revert' | 'clear') => {
    const targets = selectedRows.filter((row) => row.hasTextureBackup);
    if (!targets.length || actionBusy) return;
    setActionBusy(kind);
    setActionMessage('');
    let okCount = 0;
    let failCount = 0;
    for (const row of targets) {
      try {
        await call(kind === 'revert' ? 'eff.optimize.revertTextures' : 'eff.optimize.clearBackup', {
          packageDir: row.path,
        });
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
    { value: 'active', label: tr('library.texdiag.scopeActive', '已激活') },
    { value: 'all', label: tr('library.texdiag.scopeAll', '全部模组') },
    { value: 'issues', label: tr('library.texdiag.scopeIssues', '有问题') },
    { value: 'backup', label: tr('library.texdiag.scopeBackup', '有备份') },
  ];
  const sortOptions = [
    { value: 'vram', label: tr('library.texdiag.sortVram', '显存占用') },
    { value: 'saving', label: tr('library.texdiag.sortSaving', '可节省') },
    { value: 'name', label: tr('library.texdiag.sortName', '名称') },
  ];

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
            <span className="texdiag-title-icon"><ActivityIcon size={16} /></span>
            <h2>{tr('library.texdiag.title', '显存诊断与批量优化')}</h2>
            <StatusPill tone={riskTone(overallRisk)}>{overallRiskLabel}</StatusPill>
          </div>
          <div className="texdiag-header-controls">
            <div className="texdiag-res-pills" title={tr('library.texdiag.resolution', '游戏分辨率')}>
              {[
                ['1080p', '1080P'],
                ['2k', '2K'],
                ['4k', '4K'],
              ].map(([value, label]) => (
                <button
                  key={value}
                  type="button"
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
            <button type="button" className="texdiag-header-btn" onClick={() => scan(true)} disabled={loading}>
              <RefreshIcon size={13} />{tr('library.texdiag.rescan', '重新扫描')}
            </button>
            <button type="button" className="texdiag-header-btn" onClick={onClose}>
              {tr('common.close', '关闭')}
            </button>
          </div>
        </header>

        <section className="texdiag-summary-strip">
          <div className="texdiag-meter-card">
            <div className="texdiag-meter-head">
              <div className="texdiag-meter-title">
                <strong>{tr('library.texdiag.sceneVram', '场景显存占用')}</strong>
                <span className="texdiag-source-pill">
                  {tr('library.texdiag.meterSource', '{{base}} + Mod {{mods}}')
                    .replace('{{base}}', `${resolution === '1080p' ? '1080P' : resolution.toUpperCase()} ~${baseGb.toFixed(1)} GB`)
                    .replace('{{mods}}', `${activeModGb.toFixed(2)} GB`)}
                </span>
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
              {tr('library.texdiag.meterDetail', '游戏基准 {{base}} GB · 激活 Mod {{mods}} · {{note}}')
                .replace('{{base}}', baseGb.toFixed(1))
                .replace('{{mods}}', mbText(activeTextureMb))
                .replace('{{note}}', overallRisk === 'high'
                  ? tr('library.texdiag.noteHighShort', '建议优先处理 8K/高风险模组')
                  : overallRisk === 'warn'
                    ? tr('library.texdiag.noteWarnShort', '预算偏紧，建议批量优化')
                    : tr('library.texdiag.noteOkShort', '预算充足'))}
            </div>
          </div>

          <div className="texdiag-kpi-grid">
            <div className="texdiag-kpi-card">
              <span>{tr('library.texdiag.largeTextures', '超大贴图')}</span>
              <strong>{`${data?.summary.count8k ?? 0}个8K / ${data?.summary.count4k ?? 0}个4K`}</strong>
              <small>{(data?.summary.mip1Count ?? 0) > 0 ? `${data?.summary.mip1Count} 个缺 Mipmap` : tr('library.texdiag.mipsOk', 'Mipmap 完整')}</small>
            </div>
            <div className="texdiag-kpi-card">
              <span>{tr('library.texdiag.estSaving', '按策略可省')}</span>
              <strong className="texdiag-good-text">{mbText(librarySavedMb)}</strong>
              <small>{tr(`library.texdiag.tier.${tier}`, TIER_LABELS[tier])}</small>
            </div>
            <div className="texdiag-kpi-card">
              <span>{tr('library.texdiag.backupUsage', '备份占用')}</span>
              <strong>{mbText(data?.summary.backupMb ?? 0)}</strong>
              <button
                type="button"
                disabled={!rows.some((r) => r.hasTextureBackup) || Boolean(actionBusy)}
                onClick={() => void runClearAllBackups()}
              >
                {actionBusy === 'clear' ? tr('library.texdiag.clearing', '清理中…') : tr('library.texdiag.clearAllBackups', '清理全部备份')}
              </button>
            </div>
          </div>
        </section>

        <main className="texdiag-main">
          <section className="texdiag-list-pane">
            <div className="texdiag-list-toolbar">
              <div className="texdiag-scope-pills">
                {scopeOptions.map((opt) => (
                  <button
                    key={opt.value}
                    type="button"
                    aria-pressed={scope === opt.value}
                    onClick={() => setScope(opt.value as Scope)}
                  >
                    {opt.label}
                  </button>
                ))}
              </div>
              <div className="texdiag-list-tools">
                <StudioSelect value={sortKey} onChange={(v) => setSortKey(v as SortKey)} options={sortOptions} ariaLabel={tr('library.texdiag.sort', '排序')} />
                <button
                  type="button"
                  className="texdiag-header-btn"
                  onClick={() => {
                    setSelected((prev) => {
                      const copy = new Set(prev);
                      filteredRows.forEach((row) => copy.add(rowKey(row)));
                      return copy;
                    });
                  }}
                >
                  {tr('library.texdiag.selectVisible', '全选当前')}
                </button>
                <span className="texdiag-toolbar-count">{filteredRows.length}/{rows.length}</span>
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
                  <article className="texdiag-row" key={key} data-risk={row.riskLevel}>
                    <div className="texdiag-row-main">
                      <Checkbox
                        checked={selected.has(key)}
                        onChange={(_ev, d) => toggleSelected(row, Boolean(d.checked))}
                        aria-label={row.folder}
                      />
                      <div className="texdiag-mod-name">
                        <div className="texdiag-name-line">
                          <button type="button" className="texdiag-expander" onClick={() => toggleExpanded(row)} aria-expanded={isOpen}>
                            {isOpen ? <ChevronDownIcon size={13} /> : <ChevronRightIcon size={13} />}
                          </button>
                          {previewUrl ? (
                            <span className="texdiag-avatar" aria-hidden="true">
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
                            <CharacterThumb
                              visual={charVisual}
                              fallbackText={(row.charDisplay || row.folder).slice(0, 1)}
                              size={24}
                              radius={999}
                            />
                          )}
                          <span className={row.active ? 'texdiag-state-active' : 'texdiag-state-inactive'}>
                            {row.active ? tr('library.texdiag.active', '已激活') : tr('library.texdiag.inactive', '未激活')}
                          </span>
                          <strong title={row.path}>{row.folder}</strong>
                        </div>
                        <div className="texdiag-badge-line">
                          {row.count8k > 0 ? <span className="texdiag-issue texdiag-issue-high">8K×{row.count8k}</span> : null}
                          {row.count4k > 0 ? <span className="texdiag-issue texdiag-issue-warn">4K×{row.count4k}</span> : null}
                          {row.mip1Count > 0 ? <span className="texdiag-issue texdiag-issue-warn">缺Mip×{row.mip1Count}</span> : null}
                          {row.uncompressedCount > 0 ? <span className="texdiag-issue texdiag-issue-warn">未压缩×{row.uncompressedCount}</span> : null}
                          {row.uvOccupancyPct != null && row.uvOccupancyPct < 55 ? <span className="texdiag-issue texdiag-issue-info">UV仅{row.uvOccupancyPct.toFixed(0)}%</span> : null}
                          {row.wrapUnsafeCount > 0 ? <span className="texdiag-issue texdiag-issue-neutral">平铺UV</span> : null}
                          {row.optimizedMode ? <span className="texdiag-issue texdiag-issue-ok">{row.optimizedMode}</span> : null}
                        </div>
                      </div>
                      <div className="texdiag-row-metrics">
                        <strong className={`texdiag-current-${row.riskLevel}`}>{mbText(row.vramMb)}</strong>
                        <span className="texdiag-after-text">→ {mbText(after)}</span>
                        <em>{saved > 0 ? `-${mbText(saved)} (${savePct}%)` : '—'}</em>
                      </div>
                      {row.hasTextureBackup ? (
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
                    </div>
                    {isOpen ? (
                      <div className="texdiag-row-detail">
                        <span>{tr('library.texdiag.textures', '贴图')} <b>{row.textureCount}</b></span>
                        <span>UV <b>{row.uvOccupancyPct == null ? tr('library.texdiag.uvPending', '未深扫') : `${row.uvOccupancyPct.toFixed(1)}%`}</b></span>
                        <span>{tr('library.texdiag.renderers', '渲染器')} <b>{row.estimatedRenderers}</b></span>
                        <span>{tr('library.texdiag.disk', '磁盘')} <b>{mbText(row.diskMb)}</b></span>
                        <span>{tr('library.texdiag.backup', '备份')} <b>{mbText(row.textureBackupMb)}</b></span>
                        {row.wrapUnsafeCount ? <span className="texdiag-warn-text">平铺/偏移 UV 只能安全缩放，不能无损重排。</span> : null}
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
                <h3>{tr('library.texdiag.batchPolicy', '批量优化策略')}</h3>
                <span>{tr('library.texdiag.selectedCount', '已选 {{count}} 个').replace('{{count}}', String(selectedRows.length))}</span>
              </div>

              <section className="texdiag-panel-block">
                <div className="texdiag-panel-title">
                  <strong>{tr('library.texdiag.samplingTier', '贴图采样等级')}</strong>
                  <span>{tr(`library.texdiag.tier.${tier}`, TIER_LABELS[tier])}</span>
                </div>
                <input
                  className="texdiag-tier-range"
                  type="range"
                  min={0}
                  max={3}
                  step={1}
                  value={(Object.keys(TIER_LABELS) as Tier[]).indexOf(tier)}
                  style={{
                    background: `linear-gradient(to right, var(--studio-text) 0 ${((Object.keys(TIER_LABELS) as Tier[]).indexOf(tier) / 3) * 100}%, color-mix(in srgb, var(--studio-text) 14%, transparent) ${((Object.keys(TIER_LABELS) as Tier[]).indexOf(tier) / 3) * 100}% 100%)`,
                  }}
                  onChange={(ev) => setTier((Object.keys(TIER_LABELS) as Tier[])[Number(ev.target.value)] ?? '4k')}
                  aria-label={tr('library.texdiag.samplingTier', '贴图采样等级')}
                />
                <div className="texdiag-tier-stops">
                  {(Object.keys(TIER_LABELS) as Tier[]).map((key) => (
                    <button
                      key={key}
                      type="button"
                      aria-pressed={tier === key}
                      onClick={() => setTier(key)}
                    >
                      {key === 'lossless' ? tr('library.texdiag.tierLosslessShort', '原图无损') : key.toUpperCase()}
                    </button>
                  ))}
                </div>
                <p>
                  {tier === 'lossless'
                    ? tr('library.texdiag.tierLosslessHint', '不降低分辨率；仅重排共享 UV 贴图。不可重排时不改动。')
                    : tier === '4k'
                      ? tr('library.texdiag.tier4kHint', '优先 UV 紧排；无法重排时安全缩放到 4K。')
                      : tier === '2k'
                        ? tr('library.texdiag.tier2kHint', '优先 UV 紧排；无法重排时安全缩放到 2K。')
                        : tr('library.texdiag.tier1kHint', '最大节省；无法重排时安全缩放到 1K。')}
                </p>
              </section>

              <section className="texdiag-panel-block texdiag-option-list">
                <label>
                  <span><strong>{tr('library.texdiag.generateMips', '补全 Mipmap 链')}</strong><small>{tr('library.texdiag.mipsHint', '修复 Mip=1 远景闪烁')}</small></span>
                  <Checkbox checked={generateMips} onChange={(_ev, d) => setGenerateMips(Boolean(d.checked))} />
                </label>
                <label>
                  <span><strong>{tr('library.texdiag.compressBc', '压缩未压缩贴图 (BC7/BC5)')}</strong><small>{tr('library.texdiag.compressHint', 'RGBA8888 转硬件压缩')}</small></span>
                  <Checkbox checked={compressRgba} onChange={(_ev, d) => setCompressRgba(Boolean(d.checked))} />
                </label>
                <label>
                  <span><strong>{tr('library.texdiag.keepBackup', '优化前保留原图备份')}</strong><small>.studio-tex-backup/</small></span>
                  <Checkbox checked={backup} onChange={(_ev, d) => setBackup(Boolean(d.checked))} />
                </label>
              </section>

              <section className="texdiag-panel-block texdiag-estimate-box">
                <div><span>{tr('library.texdiag.before', '优化前')}</span><strong>{mbText(selectedCurrentMb)}</strong></div>
                <div><span>{tr('library.texdiag.after', '优化后')}</span><strong className="texdiag-good-text">{mbText(Math.max(0, selectedCurrentMb - selectedSavedMb))}</strong></div>
                <div className="texdiag-estimate-total"><span>{tr('library.texdiag.netSaved', '预计净省')}</span><strong>{mbText(selectedSavedMb)} ({selectedCurrentMb > 0 ? Math.round((selectedSavedMb / selectedCurrentMb) * 100) : 0}%)</strong></div>
                <small>{tr('library.texdiag.estimateNote', '估算不含尚未完成的 UV 深分析收益；实际结果以任务日志为准。')}</small>
              </section>
            </div>

            <div className="texdiag-action-zone">
              {jobRunning ? (
                <div className="texdiag-job-progress">
                  <div><span>{tr('library.texdiag.running', '批量优化运行中')}</span><b>{jobPct == null ? '' : `${Math.round(jobPct)}%`}</b></div>
                  <ProgressBar value={jobPct} max={100} />
                </div>
              ) : null}
              {actionMessage ? <div className="texdiag-action-message">{actionMessage}</div> : null}
              <Button appearance="primary" size="large" disabled={!selectedRows.length || jobRunning} onClick={() => void startOptimize()}>
                {tr('library.texdiag.runBatch', '批量优化选中模组')}
              </Button>
              <Button appearance="secondary" disabled={!selectedRows.some((r) => r.hasTextureBackup) || Boolean(actionBusy)} onClick={() => void runBackupAction('revert')} icon={<RotateCcwIcon size={14} />}>
                {actionBusy === 'revert' ? tr('library.texdiag.reverting', '还原中…') : tr('library.texdiag.revertSelected', '还原原图备份')}
              </Button>
            </div>
          </aside>
        </main>
      </section>
    </div>
  );
}
