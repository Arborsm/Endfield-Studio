/** Per-mod detailed conversion configurator pane for EFF and BEM queue items, with live CLI preview and ProfileEditor integration. */
import { useEffect, useMemo, useRef, useState } from 'react';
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
  ProgressBar,
  Spinner,
  Switch,
  Text,
} from '@fluentui/react-components';
import { AiDiagnoseDialog } from '../../components/AiDiagnoseDrawer';
import {
  buildCharVisualList,
  CharacterAvatarPicker,
  CharacterThumb,
  findCharVisual,
} from '../../components/CharacterAvatarPicker';
import {
  CloseIcon,
  CopyIcon,
  FolderIcon,
  LogsIcon,
  PlayIcon,
  RefreshIcon,
  SlidersIcon,
  SparklesIcon,
} from '../../components/Icons';
import { StatusPill, StudioSelect, type PillTone } from '../../components/StudioPrimitives';
import { call } from '../../rpc/client';
import type { CharacterEntry, QueueItemRecord } from '../../rpc/schema';
import type { JobEntry, LogLine } from '../../stores/jobStore';
import {
  DEFAULT_TEXTURE_MIP_POLICY,
  DEFAULT_TEXTURE_TIER,
  isLossyTextureTier,
  normalizeTextureMipPolicy,
  normalizeTextureTier,
  TEXTURE_MIP_POLICY_ORDER,
  TEXTURE_TIER_ORDER,
  textureMipPolicyHintKey,
  textureMipPolicyLabelKey,
  textureTierCapDim,
  textureTierHintKey,
  textureTierIsDisabled,
  textureTierLabelKey,
} from '../library/texturePolicy';
import {
  MATERIAL_HIGHLIGHT_POLICY_ORDER,
  materialHighlightLabelKey,
  normalizeMaterialHighlightPolicy,
} from '../workspace/materialPolicy';
import { ProfileEditor } from '../workspace/ProfileEditor';
import type { InspectResult, ModProfile } from '../workspace/types';
import { ItemExportSummaryCard } from './QueueExportSummary';
import { extractSupplementRules, SupplementRulesCard } from './SupplementSummaryCard';

type CfgTab = 'all' | 'basic' | 'switches' | 'engine';
type WorkspaceView = 'config' | 'report' | 'logs';
type LogFilter = 'all' | 'issues';

function defaultViewForStatus(status: string): WorkspaceView {
  if (status === 'running') return 'logs';
  if (status === 'done' || status === 'error' || status === 'cancelled') return 'report';
  return 'config';
}

function isLogIssueLine(line: string): boolean {
  const up = line.toUpperCase();
  return (
    up.includes('[ERROR]') ||
    up.includes('TRACEBACK') ||
    up.includes('EXCEPTION') ||
    up.includes('EXIT CODE') ||
    up.includes('[WARN') ||
    up.includes('WARNING:') ||
    up.includes('SKIPPED_')
  );
}

const ITEM_STATUS_TONES: Record<string, PillTone> = {
  pending: 'info',
  running: 'accent',
  done: 'success',
  error: 'error',
  cancelled: 'warning',
};

const EFF_PIPELINE_STAGES: ReadonlyArray<[string, string]> = [
  ['source', 'workspace.stage.source'],
  ['slotmap', 'workspace.stage.slotmap'],
  ['reconstruct', 'workspace.stage.reconstruct'],
  ['bones', 'workspace.stage.bones'],
  ['attach', 'workspace.stage.attach'],
  ['physics', 'workspace.stage.physics'],
  ['export', 'workspace.stage.export'],
  ['install', 'workspace.stage.install'],
];

function logLineColor(line: string): string | undefined {
  const up = line.toUpperCase();
  if (
    up.includes('[ERROR]') ||
    up.includes('TRACEBACK') ||
    up.includes('EXCEPTION') ||
    up.includes('EXIT CODE')
  ) {
    return '#DC2626';
  }
  if (up.includes('[WARN') || up.includes('WARNING:')) {
    return '#D97706';
  }
  if (
    line.startsWith('DONE ') ||
    line.startsWith('INSTALLED ') ||
    line.startsWith('EXPORT_RESULT') ||
    line.startsWith('[FAST-TOTAL]') ||
    line.startsWith('[autolod]')
  ) {
    return '#16A34A';
  }
  if (
    line.startsWith('[progress]') ||
    line.startsWith('[FAST-STAGE]') ||
    line.startsWith('[FAST-CACHE]') ||
    line.startsWith('[FAST-RECONSTRUCT]') ||
    line.startsWith('[EXPORT]') ||
    line.startsWith('[texopt]')
  ) {
    return '#0284C7';
  }
  if (line.startsWith('+ ') || line.startsWith('> ') || line.startsWith('$ ')) {
    return '#64748B';
  }
  return undefined;
}

export function countItemOverrides(item: QueueItemRecord, targetEco = item.targetEcosystem ?? 'eff'): number {
  let n = 0;
  if ((item.lods || '0,1,2,3') !== '0,1,2,3') n++;
  if (item.optimizeTextures === false) n++;
  else if (
    normalizeTextureTier(item.textureTier) !== DEFAULT_TEXTURE_TIER ||
    normalizeTextureMipPolicy(item.textureMipPolicy) !== DEFAULT_TEXTURE_MIP_POLICY ||
    item.textureCompressRgba === false
  ) {
    n++;
  }
  if (item.autoLod === false) n++;
  else if (
    (item.autoLodPreset && item.autoLodPreset !== 'quality') ||
    item.autoLodProtectFace === false ||
    item.autoLodProtectHair === false ||
    item.autoLodLockBorder === false
  ) {
    n++;
  }
  if (item.optimizeTextures === false && Number(item.maxTextureSize || 0) !== 0) n++;
  if (item.bodyBase === false) n++;
  if (Object.values(item.adapters ?? {}).some((on) => on === false)) n++;
  if (item.bakeShapes || item.shapeProbe) n++;
  if (item.physics === 'inherit') n++;
  if (item.switches === false) n++;
  if (targetEco === 'eff' && item.generateStudioPanel === false) n++;
  if (targetEco === 'eff' && item.cutoutMode && item.cutoutMode !== 'auto') n++;
  if (targetEco === 'eff' && item.cutoutMaxDim && item.cutoutMaxDim !== 0) n++;
  if (targetEco === 'eff' && normalizeMaterialHighlightPolicy(item.materialHighlightPolicy) !== 'auto') n++;
  if (item.colors === false) n++;
  if (item.ttl === false) n++;
  if (item.ttlMaterialToken?.trim()) n++;
  if (item.dropParts?.length) n += item.dropParts.length;
  if (item.collapseSwitches?.length) n += item.collapseSwitches.length;
  if (item.switchKeys?.length) n += item.switchKeys.length;
  if (item.switchLabels?.length) n += item.switchLabels.length;
  if (item.out?.trim()) n++;
  if (item.eff?.trim()) n++;
  if (item.regenerateSource) n++;
  if (item.backend && item.backend !== 'blender-exe') n++;
  if (item.legacyMultiprocess) n++;
  if (item.audit) n++;
  if (item.keepBlends) n++;
  if (item.forceOut) n++;
  if (item.allowDownload === false) n++;
  if (item.staticOnly) n++;
  if (item.bemName?.trim()) n++;
  if (item.bemAuthor?.trim()) n++;
  return n;
}

export function buildCliPreview(item: QueueItemRecord, targetEco: 'eff' | 'bem'): string {
  if (targetEco === 'bem') {
    const a = ['convert-bem', `--mod "${item.modDir || item.name}"`];
    if (item.character) a.push(`--character ${item.character}`);
    if (item.bemName?.trim()) a.push(`--name "${item.bemName.trim()}"`);
    if (item.bemAuthor?.trim()) a.push(`--author "${item.bemAuthor.trim()}"`);
    if (item.deploy !== false) a.push('--deploy');
    if (item.autoEnable) a.push('--auto-enable');
    if (item.staticOnly) a.push('--static-only');
    if (item.out?.trim()) a.push(`--out "${item.out.trim()}"`);
    if (item.bemDir?.trim()) a.push(`--bem-dir "${item.bemDir.trim()}"`);
    if (item.allowDownload === false) a.push('--no-download');
    return a.join(' ');
  }
  const a = ['efmi2eff-cli', `--mod "${item.modDir || item.name}"`];
  if (item.character) a.push(`--character ${item.character}`);
  if ((item.lods || '0,1,2,3') !== '0,1,2,3') a.push(`--lods ${item.lods}`);
  if (item.optimizeTextures !== false) {
    a.push('--optimize-textures');
    const tier = normalizeTextureTier(item.textureTier);
    if (tier !== DEFAULT_TEXTURE_TIER) a.push(`--texture-tier ${tier}`);
    const mipPolicy = normalizeTextureMipPolicy(item.textureMipPolicy);
    if (mipPolicy !== DEFAULT_TEXTURE_MIP_POLICY) a.push(`--texture-mips ${mipPolicy}`);
    if (item.textureCompressRgba === false) a.push('--no-texture-compress');
  } else if (Number(item.maxTextureSize || 0) !== 0) {
    a.push(`--max-texture-size ${item.maxTextureSize}`);
  }
  if (item.autoLod !== false) {
    a.push('--auto-lod');
    if (item.autoLodPreset && item.autoLodPreset !== 'quality') {
      a.push(`--auto-lod-preset ${item.autoLodPreset}`);
    }
    if (item.autoLodProtectFace === false) {
      a.push('--auto-lod-no-protect-face');
    }
    if (item.autoLodProtectHair === false) {
      a.push('--auto-lod-no-protect-hair');
    }
    if (item.autoLodLockBorder === false) {
      a.push('--auto-lod-no-lock-border');
    }
  }
  if (item.bodyBase === false) a.push('--no-body-base');
  // Same order and spelling as the backend's command builder.
  for (const name of Object.keys(item.adapters ?? {}).sort()) {
    a.push(`--adapter ${name}=${item.adapters?.[name] ? 'on' : 'off'}`);
  }
  if (item.bakeShapes) a.push('--bake-shapes');
  if (item.shapeProbe) a.push('--shape-probe');
  if (item.physics === 'inherit') a.push('--physics inherit');
  if (item.switches === false) a.push('--no-switches');
  if (item.generateStudioPanel === false) a.push('--no-studio-panel');
  if (item.cutoutMode === 'pixel' || item.cutoutMode === 'geometry') {
    a.push(`--cutout-mode ${item.cutoutMode}`);
  }
  if (typeof item.cutoutMaxDim === 'number' && item.cutoutMaxDim !== 0) {
    a.push(`--cutout-max-dim ${item.cutoutMaxDim}`);
  }
  const materialPolicy = normalizeMaterialHighlightPolicy(item.materialHighlightPolicy);
  if (materialPolicy !== 'auto') {
    a.push(`--material-highlight-policy ${materialPolicy}`);
  }
  if (item.colors === false) a.push('--no-colors');
  if (item.ttl === false) a.push('--no-ttl');
  if (item.ttlMaterialToken?.trim()) a.push(`--ttl-material-token ${item.ttlMaterialToken.trim()}`);
  for (const s of item.collapseSwitches ?? []) a.push(`--collapse-switch ${s}`);
  for (const s of item.switchKeys ?? []) a.push(`--switch-key ${s}`);
  for (const s of item.switchLabels ?? []) a.push(`--switch-label "${s}"`);
  for (const g of item.dropParts ?? []) a.push(`--drop-part "${g}"`);
  if (item.installDir?.trim()) a.push(`--install "${item.installDir.trim()}"`);
  if (item.out?.trim()) a.push(`--out "${item.out.trim()}"`);
  if (item.eff?.trim()) a.push(`--eff "${item.eff.trim()}"`);
  if (item.regenerateSource) a.push('--regenerate-source');
  if (item.backend && item.backend !== 'blender-exe') a.push(`--backend ${item.backend}`);
  if (item.legacyMultiprocess) a.push('--legacy-multiprocess');
  if (item.audit) a.push('--audit');
  if (item.keepBlends) a.push('--keep-blends');
  if (item.forceOut) a.push('--force-out');
  if (item.allowDownload === false) a.push('--no-download');
  return a.join(' ');
}

export function QueueItemConfigPane({
  item,
  targetEco,
  chars,
  globalInstallDir,
  job,
  jobLogs,
  busy,
  onPatch,
  onResetDefaults,
  onSyncAll,
  onRunSingle,
  onForceRunSingle,
  onCancel,
  onOpenDir,
  onOpenViewer,
  onOpenWorkshop,
  onOpenFullLogs,
  onToast,
}: {
  item: QueueItemRecord;
  targetEco: 'eff' | 'bem';
  chars: CharacterEntry[];
  globalInstallDir: string;
  job?: JobEntry;
  jobLogs: LogLine[];
  busy: boolean;
  onPatch: (patch: Record<string, unknown>) => void;
  onResetDefaults: () => void;
  onSyncAll: () => void;
  onRunSingle: () => void;
  onForceRunSingle?: () => void;
  onCancel: () => void;
  onOpenDir: (path: string) => void;
  onOpenViewer: (path: string, name: string) => void;
  onOpenWorkshop?: (path: string, name: string) => void;
  onOpenFullLogs: () => void;
  onToast: (msg: string) => void;
}) {
  const { t, i18n } = useTranslation();
  const isEn = i18n.language.toLowerCase().startsWith('en');
  const progress = job?.progress as
    | { percent?: number; name?: string; step?: string }
    | undefined;
  const effectiveStatus = item.status === 'running' || job?.status === 'running'
    ? 'running'
    : item.status;
  const isRunning = effectiveStatus === 'running';
  const isFinished =
    effectiveStatus === 'done' || effectiveStatus === 'error' || effectiveStatus === 'cancelled';

  const [view, setView] = useState<WorkspaceView>(() => defaultViewForStatus(effectiveStatus));
  const [tab, setTab] = useState<CfgTab>('all');
  const [logFilter, setLogFilter] = useState<LogFilter>('all');
  const [isWideSplit, setIsWideSplit] = useState<boolean>(false);
  const [newGlob, setNewGlob] = useState('');
  const [newCollapse, setNewCollapse] = useState('');
  const [inspecting, setInspecting] = useState(false);
  const [inspectData, setInspectData] = useState<InspectResult | null>(null);
  const [profileOpen, setProfileOpen] = useState(false);
  const [aiDiagnoseOpen, setAiDiagnoseOpen] = useState(false);
  const [modProfile, setModProfile] = useState<Record<string, unknown>>({});
  const [modProfilePath, setModProfilePath] = useState('');
  const [profileRev, setProfileRev] = useState(0);
  const rootRef = useRef<HTMLDivElement>(null);
  const logBodyRef = useRef<HTMLDivElement>(null);
  const stickLogsRef = useRef<boolean>(true);
  const prevItemRef = useRef<string>(item.queueId);
  const prevStatusRef = useRef<string>(effectiveStatus);

  useEffect(() => {
    const el = rootRef.current;
    if (!el) return;
    const syncWidth = (w: number) => setIsWideSplit(w >= 1280);
    syncWidth(el.clientWidth);
    if (typeof ResizeObserver === 'undefined') return;
    const obs = new ResizeObserver((entries) => {
      for (const entry of entries) {
        syncWidth(entry.contentRect.width);
      }
    });
    obs.observe(el);
    return () => obs.disconnect();
  }, []);

  useEffect(() => {
    if (prevItemRef.current !== item.queueId) {
      prevItemRef.current = item.queueId;
      prevStatusRef.current = effectiveStatus;
      setView(defaultViewForStatus(effectiveStatus));
      setLogFilter('all');
      setInspectData(null);
      setProfileOpen(false);
      setAiDiagnoseOpen(false);
      return;
    }
    const prevStatus = prevStatusRef.current;
    if (prevStatus !== effectiveStatus) {
      prevStatusRef.current = effectiveStatus;
      if (effectiveStatus === 'running') {
        setView('logs');
      } else if (
        prevStatus === 'running' &&
        (effectiveStatus === 'done' || effectiveStatus === 'error' || effectiveStatus === 'cancelled')
      ) {
        setView('report');
      }
    }
  }, [item.queueId, effectiveStatus]);

  const filteredLogs = useMemo(
    () => (logFilter === 'issues' ? jobLogs.filter((l) => isLogIssueLine(l.line)) : jobLogs),
    [jobLogs, logFilter],
  );
  const issueLogCount = useMemo(
    () => jobLogs.reduce((acc, l) => acc + (isLogIssueLine(l.line) ? 1 : 0), 0),
    [jobLogs],
  );

  useEffect(() => {
    const logsVisible = view === 'logs';
    if (!logsVisible || !logBodyRef.current || !stickLogsRef.current) return;
    const el = logBodyRef.current;
    const id = requestAnimationFrame(() => {
      el.scrollTop = el.scrollHeight;
    });
    return () => cancelAnimationFrame(id);
  }, [filteredLogs.length, view, isWideSplit]);

  const charVisuals = useMemo(() => buildCharVisualList(chars, isEn), [chars, isEn]);
  const activeVisual = useMemo(
    () => findCharVisual(item.character || item.detectedCharacter, charVisuals),
    [item.character, item.detectedCharacter, charVisuals],
  );

  const stageStates = useMemo(() => {
    const order = EFF_PIPELINE_STAGES.map(([k]) => k);
    const currentStep = typeof progress?.step === 'string' ? progress.step : '';
    const currentIdx = currentStep ? order.indexOf(currentStep) : -1;
    const states: Record<string, 'pending' | 'active' | 'done' | 'error' | 'skipped'> = {};
    for (let i = 0; i < order.length; i++) {
      const key = order[i];
      if (effectiveStatus === 'done') {
        states[key] = key === 'physics' && item.physics !== 'inherit' ? 'skipped' : 'done';
      } else if (isRunning) {
        if (currentIdx >= 0) {
          if (i < currentIdx) {
            states[key] = key === 'physics' && item.physics !== 'inherit' ? 'skipped' : 'done';
          } else if (i === currentIdx) {
            states[key] = 'active';
          } else {
            states[key] = 'pending';
          }
        } else {
          states[key] = i === 0 ? 'active' : 'pending';
        }
      } else if (effectiveStatus === 'error') {
        if (currentIdx >= 0) {
          if (i < currentIdx) states[key] = 'done';
          else if (i === currentIdx) states[key] = 'error';
          else states[key] = 'pending';
        } else {
          states[key] = i === 0 ? 'error' : 'pending';
        }
      } else {
        states[key] = key === 'physics' && item.physics !== 'inherit' ? 'skipped' : 'pending';
      }
    }
    return states;
  }, [effectiveStatus, isRunning, progress?.step, item.physics]);

  const previewTarget =
    item.summary?.outputDir ||
    item.artifacts?.installed ||
    item.artifacts?.out ||
    job?.artifacts?.installed ||
    job?.artifacts?.out;
  const outDir = item.summary?.outputDir || item.artifacts?.out || job?.artifacts?.out || previewTarget;

  const lodList = useMemo(
    () =>
      (item.lods || '0,1,2,3')
        .split(',')
        .map((s) => s.trim())
        .filter(Boolean),
    [item.lods],
  );
  const isLocked = item.status === 'running';
  const overrides = countItemOverrides(item, targetEco);
  const cli = useMemo(() => buildCliPreview(item, targetEco), [item, targetEco]);

  const toggleLod = (lod: string) => {
    const next = lodList.includes(lod)
      ? lodList.filter((x) => x !== lod)
      : [...lodList, lod].sort();
    if (next.length > 0) {
      onPatch({ lods: next.join(',') });
    }
  };

  const openProfileDrawer = async () => {
    setInspecting(true);
    try {
      const res = await call('efmi.inspect', { modDir: item.modDir });
      setInspectData(res as unknown as InspectResult);
      setProfileOpen(true);
    } catch (err) {
      onToast(String(err));
    } finally {
      setInspecting(false);
    }
  };

  useEffect(() => {
    if (targetEco !== 'eff' || !item.modDir) {
      setModProfile({});
      setModProfilePath('');
      return;
    }
    let alive = true;
    void call('profile.get', { modDir: item.modDir })
      .then((res) => {
        if (!alive) return;
        setModProfile((res.profile || {}) as Record<string, unknown>);
        setModProfilePath(res.sourcePath || '');
      })
      .catch(() => {
        if (!alive) return;
        setModProfile({});
        setModProfilePath('');
      });
    return () => {
      alive = false;
    };
  }, [item.modDir, targetEco, profileRev]);

  const supplementRules = useMemo(() => extractSupplementRules(modProfile), [modProfile]);

  const saveProfile = async (profile: ModProfile) => {
    try {
      await call('profile.save', { modDir: item.modDir, profile });
      setProfileOpen(false);
      setProfileRev((v) => v + 1);
      onToast(t('workspace.profileSaved', '已保存 .efmi-profile.json'));
    } catch (err) {
      onToast(String(err));
    }
  };

  const pickDirFor = async (field: 'installDir' | 'out' | 'eff' | 'bemDir', cur: string) => {
    const picked = await call('app.pickDirectory', {
      title: t('common.browse', '选择目录'),
      initialDir: cur || undefined,
    }).catch(() => ({ path: '' }));
    if (picked.path) {
      onPatch({ [field]: picked.path });
    }
  };

  const shapeMode = item.bakeShapes ? 'bake' : item.shapeProbe ? 'probe' : 'auto';
  const statusLabelMap: Record<string, string> = {
    pending: t('jobs.pending', '等待中'),
    running: t('jobs.running', '运行中'),
    done: t('jobs.done', '完成'),
    error: t('jobs.error', '失败'),
    cancelled: t('jobs.cancelled', '已取消'),
  };
  const warningCount = item.summary?.warningCount ?? 0;
  const skippedCount = item.summary?.skippedTargets?.length ?? 0;
  const hasReportAttention =
    warningCount > 0 || effectiveStatus === 'error' || skippedCount > 0;
  const rightPaneMode: 'report' | 'logs' = view === 'logs' ? 'logs' : 'report';
  const showPipelineStrip =
    isRunning || (rightPaneMode === 'logs' && (isFinished || jobLogs.length > 0));

  const configSubPills =
    targetEco === 'eff' ? (
      <div className="studio-seg-group" role="group" aria-label={t('queue.modeConfig', '转换配置')}>
        {(
          [
            ['all', t('queue.summary.filterAll', '全部')],
            ['basic', t('queue.tabBasic', '基础与网格')],
            ['switches', t('queue.tabSwitches', '开关与剪枝')],
            ['engine', t('queue.tabPathsEngine', '路径与引擎')],
          ] as [CfgTab, string][]
        ).map(([id, label]) => (
          <button
            key={id}
            type="button"
            className={`studio-seg-btn ${tab === id ? 'studio-seg-btn-active' : ''}`}
            onClick={() => setTab(id)}
          >
            {label}
          </button>
        ))}
      </div>
    ) : null;

  const basicCard = (
    <div className="studio-cfg-card">
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
        <strong style={{ fontSize: 13 }}>{t('queue.sectionBasic', '基本设置')}</strong>
        {item.detectionReason ? <StatusPill tone="neutral">{item.detectionReason}</StatusPill> : null}
      </div>
      <div className="studio-cfg-2col" style={{ alignItems: 'end' }}>
        <div>
          <Text size={200} style={{ color: 'var(--studio-text-muted)', display: 'block', marginBottom: 5 }}>
            {t('queue.character', '目标角色 / 武器 (--character)')}
          </Text>
          <CharacterAvatarPicker
            value={item.character || ''}
            detectedId={item.detectedCharacter}
            chars={chars}
            disabled={isLocked}
            onChange={(v) => onPatch({ character: v })}
          />
        </div>
        <div>
          <Text size={200} style={{ color: 'var(--studio-text-muted)', display: 'block', marginBottom: 6 }}>
            {t('workspace.lods', '目标 LOD (--lods)')}
          </Text>
          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center', minHeight: 38 }}>
            {['0', '1', '2', '3'].map((l) => (
              <button
                key={l}
                type="button"
                disabled={isLocked}
                className="studio-lod-chip"
                data-active={lodList.includes(l) ? '1' : undefined}
                onClick={() => toggleLod(l)}
              >
                LOD{l}
              </button>
            ))}
          </div>
        </div>
      </div>
    </div>
  );

  const meshCard = (
    <div className="studio-cfg-card">
      <strong style={{ fontSize: 13 }}>{t('queue.sectionMesh', '网格与物理')}</strong>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, minmax(0, 1fr))', gap: 8 }}>
        {(
          [
            ['auto', t('queue.shapeAuto', '自动'), t('queue.shapeAutoHint', '保留默认形变通道')],
            ['bake', t('queue.shapeBake', '烘焙形变'), '--bake-shapes'],
            ['probe', t('queue.shapeProbe', '形变探测'), '--shape-probe'],
          ] as const
        ).map(([m, label, sub]) => (
          <button
            key={m}
            type="button"
            disabled={isLocked}
            className={
              shapeMode === m
                ? 'studio-preset-card studio-preset-card-active studio-sub-box'
                : 'studio-preset-card studio-sub-box'
            }
            style={{ padding: '9px 11px', gap: 3, minHeight: 56 }}
            onClick={() =>
              onPatch({
                bakeShapes: m === 'bake',
                shapeProbe: m === 'probe',
              })
            }
          >
            <strong style={{ fontSize: 12.5 }}>{label}</strong>
            <span
              style={{
                fontSize: 11,
                fontFamily: sub.startsWith('--') ? 'Consolas, monospace' : 'inherit',
                color: 'var(--studio-text-muted)',
              }}
            >
              {sub}
            </span>
          </button>
        ))}
      </div>
      <div className="studio-cfg-tile-grid">
        <div className="studio-cfg-tile">
          <div className="studio-cfg-tile-text">
            <strong>{t('queue.noBodyBase', '禁用官方素体兜底')}</strong>
            <span className="studio-cfg-tile-mono">--no-body-base</span>
          </div>
          <Switch
            checked={item.bodyBase === false}
            disabled={isLocked}
            onChange={(_e, d) => onPatch({ bodyBase: !d.checked })}
          />
        </div>
        <div className="studio-cfg-tile">
          <div className="studio-cfg-tile-text">
            <strong>{t('workspace.physicsInherit', '继承官方物理骨骼')}</strong>
            <span className="studio-cfg-tile-mono">--physics inherit</span>
          </div>
          <Switch
            checked={item.physics === 'inherit'}
            disabled={isLocked}
            onChange={(_e, d) => onPatch({ physics: d.checked ? 'inherit' : 'off' })}
          />
        </div>
      </div>
    </div>
  );

  const textureTier = normalizeTextureTier(item.textureTier);
  const textureMipPolicy = normalizeTextureMipPolicy(item.textureMipPolicy);
  const textureCapLabel =
    textureTierCapDim(textureTier) === 2048
      ? '2K'
      : textureTierCapDim(textureTier) === 1024
        ? '1K'
        : '4K';

  const optimizeCard = (
    <div className="studio-cfg-card">
      <strong style={{ fontSize: 13 }}>{t('queue.sectionOptimize', '显存与 LOD 优化')}</strong>

      <div className="studio-cfg-row" style={{ flexDirection: 'column', alignItems: 'stretch', gap: 9 }}>
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10, flexWrap: 'wrap' }}>
          <strong style={{ fontSize: 12.5 }}>{t('library.texdiag.samplingTier', '贴图策略')}</strong>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <div className="studio-seg-group" role="group" aria-label={t('library.texdiag.samplingTier', '贴图策略')}>
              {TEXTURE_TIER_ORDER.map((id) => {
                const active = item.optimizeTextures !== false && textureTier === id;
                return (
                  <button
                    key={id}
                    type="button"
                    disabled={isLocked}
                    title={t(textureTierHintKey(id), id)}
                    data-testid={`queue-tex-tier-${id}`}
                    aria-pressed={active}
                    className={`studio-seg-btn ${active ? 'studio-seg-btn-active' : ''}`}
                    onClick={() => onPatch({ optimizeTextures: true, textureTier: id })}
                  >
                    {t(textureTierLabelKey(id), id)}
                  </button>
                );
              })}
            </div>
            <Switch
              disabled={isLocked}
              checked={item.optimizeTextures !== false}
              onChange={(_, d) =>
                onPatch({
                  optimizeTextures: d.checked,
                  textureTier,
                  textureMipPolicy,
                })
              }
            />
          </div>
        </div>
        {item.optimizeTextures !== false && textureTier !== 'strict' && !textureTierIsDisabled(textureTier) ? (
          <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
            <span style={{ fontSize: 11.5, color: 'var(--studio-text-muted)' }}>
              {t('library.texdiag.mipPolicy', 'Mipmap 策略')}
            </span>
            <div className="studio-seg-group" role="group" aria-label={t('library.texdiag.mipPolicy', 'Mipmap 策略')}>
              {TEXTURE_MIP_POLICY_ORDER.map((policy) => (
                <button
                  key={policy}
                  type="button"
                  disabled={isLocked}
                  title={t(textureMipPolicyHintKey(policy), policy)}
                  data-testid={`queue-tex-mip-${policy}`}
                  className={`studio-seg-btn ${textureMipPolicy === policy ? 'studio-seg-btn-active' : ''}`}
                  aria-pressed={textureMipPolicy === policy}
                  onClick={() => onPatch({ optimizeTextures: true, textureMipPolicy: policy })}
                >
                  {t(textureMipPolicyLabelKey(policy), policy)}
                </button>
              ))}
            </div>
            <Checkbox
              disabled={isLocked}
              checked={item.textureCompressRgba !== false}
              label={t('library.texdiag.compressBc', '压缩未压缩贴图')}
              onChange={(_, d) => onPatch({ textureCompressRgba: Boolean(d.checked) })}
            />
          </div>
        ) : null}
        {item.optimizeTextures !== false && textureTierIsDisabled(textureTier) ? (
          <span style={{ fontSize: 11, color: 'var(--studio-text-muted)' }}>
            {t('library.texdiag.originalHint', '保持原样：不重写任何贴图文件。')}
          </span>
        ) : null}
        {item.optimizeTextures !== false && isLossyTextureTier(textureTier) ? (
          <span style={{ fontSize: 11, color: 'var(--studio-warning-text, #B45309)' }}>
            {t('library.texdiag.lossyWarning', {
              defaultValue: '此预设会把超过 {{cap}} 的贴图降采样；仅在明确接受画质取舍时使用。',
              cap: textureCapLabel,
            })}
          </span>
        ) : null}
      </div>

      <div className="studio-cfg-row" style={{ flexDirection: 'column', alignItems: 'stretch', gap: 9 }}>
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10, flexWrap: 'wrap' }}>
          <strong style={{ fontSize: 12.5 }}>{t('library.texdiag.lodSection', '生成 LOD1~3')}</strong>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <div className="studio-seg-group" role="group">
              {(
                [
                  ['quality', t('lod.presetQualityShort', '质量'), '75% / 50% / 28%'],
                  ['balanced', t('lod.presetBalancedShort', '均衡'), '55% / 30% / 15%'],
                  ['performance', t('lod.presetPerformanceShort', '性能'), '40% / 20% / 10%'],
                ] as const
              ).map(([id, label, tip]) => {
                const curPreset = item.autoLodPreset || 'quality';
                const active = item.autoLod !== false && curPreset === id;
                return (
                  <button
                    key={id}
                    type="button"
                    disabled={isLocked}
                    title={tip}
                    className={`studio-seg-btn ${active ? 'studio-seg-btn-active' : ''}`}
                    onClick={() => onPatch({ autoLod: true, autoLodPreset: id })}
                  >
                    {label}
                  </button>
                );
              })}
            </div>
            <Switch
              disabled={isLocked}
              checked={item.autoLod !== false}
              onChange={(_, d) =>
                onPatch({
                  autoLod: d.checked,
                  autoLodPreset: item.autoLodPreset || 'quality',
                })
              }
            />
          </div>
        </div>
        {item.autoLod !== false ? (
          <div style={{ display: 'flex', alignItems: 'center', gap: 16, flexWrap: 'wrap' }}>
            <Checkbox
              disabled={isLocked}
              checked={item.autoLodProtectFace !== false}
              label={t('library.texdiag.lodProtectFaceShort', '保护脸部')}
              onChange={(_, d) => onPatch({ autoLodProtectFace: Boolean(d.checked) })}
            />
            <Checkbox
              disabled={isLocked}
              checked={item.autoLodProtectHair !== false}
              label={t('library.texdiag.lodProtectHairShort', '保护头发')}
              onChange={(_, d) => onPatch({ autoLodProtectHair: Boolean(d.checked) })}
            />
            <Checkbox
              disabled={isLocked}
              checked={item.autoLodLockBorder !== false}
              label={t('queue.autoLodLockBorder', '锁定接缝')}
              onChange={(_, d) => onPatch({ autoLodLockBorder: Boolean(d.checked) })}
            />
          </div>
        ) : null}
      </div>
    </div>
  );

  const switchTogglesCard = (
    <div className="studio-cfg-card">
      <strong style={{ fontSize: 13 }}>{t('queue.sectionSwitchToggles', '交互与材质开关')}</strong>
      <div className="studio-cfg-tile-grid">
        <div className="studio-cfg-tile">
          <div className="studio-cfg-tile-text">
            <strong>{t('workspace.switches', '按键开关')}</strong>
            <span className="studio-cfg-tile-mono">--switches</span>
          </div>
          <Switch checked={item.switches !== false} disabled={isLocked} onChange={(_e, d) => onPatch({ switches: d.checked })} />
        </div>
        <div className="studio-cfg-tile">
          <div className="studio-cfg-tile-text">
            <strong>{t('workspace.colors', '颜色变体')}</strong>
            <span className="studio-cfg-tile-mono">--colors</span>
          </div>
          <Switch checked={item.colors !== false} disabled={isLocked} onChange={(_e, d) => onPatch({ colors: d.checked })} />
        </div>
        <div className="studio-cfg-tile">
          <div className="studio-cfg-tile-text">
            <strong>{t('workspace.ttl', 'TTL 透明')}</strong>
            <span className="studio-cfg-tile-mono">--ttl</span>
          </div>
          <Switch checked={item.ttl !== false} disabled={isLocked} onChange={(_e, d) => onPatch({ ttl: d.checked })} />
        </div>
        <div
          className="studio-cfg-tile"
          title={t('queue.generateStudioPanelHint', '关闭后仅省略面板和配图，保留原生按键、滑条和形变控制。')}
        >
          <div className="studio-cfg-tile-text">
            <strong id="queue-studio-panel-label">
              {t('queue.generateStudioPanel', '生成插件外观面板')}
            </strong>
            <span id="queue-studio-panel-hint" className="studio-cfg-tile-sub">
              {t('queue.generateStudioPanelShort', '保留原生按键与滑条')}
            </span>
          </div>
          <Switch
            aria-labelledby="queue-studio-panel-label"
            aria-describedby="queue-studio-panel-hint"
            checked={item.generateStudioPanel !== false}
            disabled={isLocked}
            onChange={(_e, d) => onPatch({ generateStudioPanel: d.checked })}
          />
        </div>
      </div>
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 10,
          flexWrap: 'wrap',
          paddingTop: 9,
          borderTop: '1px solid var(--studio-border)',
        }}
      >
        <div style={{ flex: 1, minWidth: 170 }}>
          <strong style={{ fontSize: 12.5 }}>{t('queue.materialHighlight', '材质高光策略')}</strong>
          <div style={{ fontSize: 11, color: 'var(--studio-text-muted)', marginTop: 2 }}>
            {t(
              'queue.materialHighlightHint',
              '自动：仅处理已确认会继承高光的风险组合；原版保留源效果；关闭虹彩移除替换服装继承的高光色带、虹彩模式与清漆，不关闭普通高光；普通布料额外去除金属感与强镜面。皮肤、头发与明确自带相应特效的材质始终保护。',
            )}
          </div>
        </div>
        <div
          className="studio-seg-group"
          role="group"
          aria-label={t('queue.materialHighlight', '材质高光策略')}
        >
          {MATERIAL_HIGHLIGHT_POLICY_ORDER.map((policy) => {
            const active =
              normalizeMaterialHighlightPolicy(item.materialHighlightPolicy) === policy;
            return (
              <button
                key={policy}
                type="button"
                disabled={isLocked}
                aria-pressed={active}
                data-testid={`queue-material-highlight-${policy}`}
                className={`studio-seg-btn ${active ? 'studio-seg-btn-active' : ''}`}
                onClick={() => onPatch({ materialHighlightPolicy: policy })}
              >
                {t(materialHighlightLabelKey(policy), policy)}
              </button>
            );
          })}
        </div>
      </div>
    </div>
  );

  const cutoutCard = (
    <div className="studio-cfg-card">
      <strong style={{ fontSize: 13 }}>{t('queue.cutoutMode', '裁切遮罩模式')}</strong>
      <div className="studio-cfg-row" style={{ flexDirection: 'column', alignItems: 'stretch', gap: 10 }}>
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10, flexWrap: 'wrap' }}>
          <div style={{ flex: 1, minWidth: 150 }}>
            <strong style={{ fontSize: 12.5 }}>{t('queue.cutoutMode', '裁切遮罩模式')}</strong>
            <div style={{ fontSize: 11, color: 'var(--studio-text-muted)', marginTop: 2 }}>
              {t('queue.cutoutModeHint', '自动：无跨边遮罩零损剔除三角形，其余像素烘焙；几何模式 0 额外贴图最省显存。')}
            </div>
          </div>
          <div className="studio-seg-group" role="group">
            {(
              [
                ['auto', t('queue.cutoutModeAuto', '自动')],
                ['pixel', t('queue.cutoutModePixel', '像素精准')],
                ['geometry', t('queue.cutoutModeGeometry', '几何省显存')],
              ] as const
            ).map(([id, label]) => {
              const active = (item.cutoutMode || 'auto') === id;
              return (
                <button
                  key={id}
                  type="button"
                  disabled={isLocked}
                  className={`studio-seg-btn ${active ? 'studio-seg-btn-active' : ''}`}
                  onClick={() => onPatch({ cutoutMode: id })}
                >
                  {label}
                </button>
              );
            })}
          </div>
        </div>

        {(item.cutoutMode || 'auto') !== 'geometry' ? (
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              gap: 10,
              flexWrap: 'wrap',
              paddingTop: 8,
              borderTop: '1px solid var(--studio-border)',
            }}
          >
            <div style={{ flex: 1, minWidth: 150 }}>
              <strong style={{ fontSize: 12.5 }}>{t('queue.cutoutMaxDim', '裁切烘焙贴图上限')}</strong>
              <div style={{ fontSize: 11, color: 'var(--studio-text-muted)', marginTop: 2 }}>
                {t('queue.cutoutMaxDimHint', '自动：单底图衍生 ≥4 个变体时压至 2K BC7，减少多组合身体遮罩体积。')}
              </div>
            </div>
            <div className="studio-seg-group" role="group">
              {(
                [
                  [0, t('queue.cutoutMaxDimAuto', '自动 2K')],
                  [2048, '2K'],
                  [4096, '4K'],
                  [-1, t('queue.cutoutMaxDimOrig', '原图')],
                ] as const
              ).map(([val, label]) => {
                const active = Number(item.cutoutMaxDim ?? 0) === val;
                return (
                  <button
                    key={val}
                    type="button"
                    disabled={isLocked}
                    className={`studio-seg-btn ${active ? 'studio-seg-btn-active' : ''}`}
                    onClick={() => onPatch({ cutoutMaxDim: val })}
                  >
                    {label}
                  </button>
                );
              })}
            </div>
          </div>
        ) : null}
      </div>
    </div>
  );

  const pruningCard = (
    <div className="studio-cfg-card">
      <strong style={{ fontSize: 13 }}>{t('queue.sectionPruningRules', '剪枝与自定义规则')}</strong>

      <div>
        <Text size={200} style={{ color: 'var(--studio-text-muted)', display: 'block', marginBottom: 5 }}>
          {t('queue.ttlToken', '显式 TTL 材质 Token (--ttl-material-token)')}
        </Text>
        <Input
          size="small"
          style={{ width: '100%' }}
          disabled={isLocked}
          value={item.ttlMaterialToken || ''}
          placeholder={t('queue.autoDetect', '留空自动探测')}
          onChange={(_e, d) => onPatch({ ttlMaterialToken: d.value })}
        />
      </div>

      <div>
        <Text size={200} style={{ color: 'var(--studio-text-muted)', display: 'block', marginBottom: 5 }}>
          {t('queue.collapseSwitch', '冻结剪枝开关 (--collapse-switch LABEL=VALUE)')}
        </Text>
        {(item.collapseSwitches ?? []).length > 0 ? (
          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginBottom: 6 }}>
            {(item.collapseSwitches ?? []).map((spec, idx) => (
              <StatusPill
                key={`${spec}-${idx}`}
                tone="accent"
                onClick={() =>
                  !isLocked &&
                  onPatch({
                    collapseSwitches: (item.collapseSwitches ?? []).filter((_, i) => i !== idx),
                  })
                }
              >
                {spec} ×
              </StatusPill>
            ))}
          </div>
        ) : null}
        <div style={{ display: 'flex', gap: 6 }}>
          <Input
            size="small"
            style={{ flex: 1 }}
            disabled={isLocked}
            value={newCollapse}
            placeholder="$swapkey0=1"
            onChange={(_e, d) => setNewCollapse(d.value)}
          />
          <Button
            size="small"
            disabled={isLocked || !newCollapse.trim()}
            onClick={() => {
              onPatch({
                collapseSwitches: [...(item.collapseSwitches ?? []), newCollapse.trim()],
              });
              setNewCollapse('');
            }}
          >
            + {t('common.add', '添加')}
          </Button>
        </div>
      </div>

      <div>
        <Text size={200} style={{ color: 'var(--studio-text-muted)', display: 'block', marginBottom: 5 }}>
          {t('queue.dropParts', '丢弃部件通配符 (--drop-part GLOB)')}
        </Text>
        {(item.dropParts ?? []).length > 0 ? (
          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginBottom: 6 }}>
            {(item.dropParts ?? []).map((g, idx) => (
              <StatusPill
                key={`${g}-${idx}`}
                tone="neutral"
                onClick={() =>
                  !isLocked &&
                  onPatch({ dropParts: (item.dropParts ?? []).filter((_, i) => i !== idx) })
                }
              >
                {g} ×
              </StatusPill>
            ))}
          </div>
        ) : null}
        <div style={{ display: 'flex', gap: 6 }}>
          <Input
            size="small"
            style={{ flex: 1 }}
            disabled={isLocked}
            value={newGlob}
            placeholder="*_vfx*"
            onChange={(_e, d) => setNewGlob(d.value)}
          />
          <Button
            size="small"
            disabled={isLocked || !newGlob.trim()}
            onClick={() => {
              onPatch({ dropParts: [...(item.dropParts ?? []), newGlob.trim()] });
              setNewGlob('');
            }}
          >
            + {t('common.add', '添加')}
          </Button>
        </div>
      </div>
    </div>
  );

  const pathsCard = (
    <div className="studio-cfg-card">
      <strong style={{ fontSize: 13 }}>{t('queue.tabPaths', '输出路径')}</strong>
      {(
        [
          ['installDir', t('queue.installDir', '独立安装目录 (--install)'), globalInstallDir || t('queue.inheritDefault', '继承默认')],
          ['out', t('queue.outDir', '自定义输出目录 (--out)'), 'outputs/exports'],
          ['eff', t('queue.effSource', '自定义官方 .eff 源 (--eff)'), t('queue.autoDetect', '留空自动解析')],
        ] as const
      ).map(([field, label, ph]) => (
        <div key={field}>
          <Text size={200} style={{ color: 'var(--studio-text-muted)', display: 'block', marginBottom: 4 }}>
            {label}
          </Text>
          <div style={{ display: 'flex', gap: 6 }}>
            <Input
              size="small"
              style={{ flex: 1 }}
              disabled={isLocked}
              value={String(item[field] || '')}
              placeholder={ph}
              onChange={(_e, d) => onPatch({ [field]: d.value })}
            />
            <Button
              size="small"
              icon={<FolderIcon size={13} />}
              disabled={isLocked}
              onClick={() => void pickDirFor(field, String(item[field] || ''))}
            />
          </div>
        </div>
      ))}
      <div className="studio-cfg-tile">
        <div className="studio-cfg-tile-text">
          <strong>{t('queue.regenerateSourceShort', '重新生成官方 .eff 源')}</strong>
          <span className="studio-cfg-tile-mono">--regenerate-source</span>
        </div>
        <Switch checked={Boolean(item.regenerateSource)} disabled={isLocked} onChange={(_e, d) => onPatch({ regenerateSource: d.checked })} />
      </div>
    </div>
  );

  const engineCard = (
    <div className="studio-cfg-card">
      <strong style={{ fontSize: 13 }}>{t('queue.tabEngine', '引擎与调试')}</strong>
      <div className="studio-cfg-2col">
        <div>
          <Text size={200} style={{ color: 'var(--studio-text-muted)', display: 'block', marginBottom: 4 }}>
            {t('queue.backend', '执行引擎 (--backend)')}
          </Text>
          <StudioSelect
            value={item.backend || 'blender-exe'}
            disabled={isLocked}
            onChange={(v) => onPatch({ backend: v })}
            options={[
              { value: 'blender-exe', label: 'Blender 5.2 (blender-exe)' },
              { value: 'bpy-module', label: 'bpy (bpy-module)' },
            ]}
          />
        </div>
        <div>
          <Text size={200} style={{ color: 'var(--studio-text-muted)', display: 'block', marginBottom: 4 }}>
            {t('queue.sessionMode', '会话模式')}
          </Text>
          <StudioSelect
            value={item.legacyMultiprocess ? '1' : '0'}
            disabled={isLocked}
            onChange={(v) => onPatch({ legacyMultiprocess: v === '1' })}
            options={[
              { value: '0', label: t('queue.singleSession', '单会话快速管线') },
              { value: '1', label: t('queue.legacyMp', '传统多进程 (--legacy-multiprocess)') },
            ]}
          />
        </div>
      </div>
      <div className="studio-cfg-tile-grid">
        <div className="studio-cfg-tile">
          <div className="studio-cfg-tile-text">
            <strong>{t('queue.auditShort', '导出后完整审计')}</strong>
            <span className="studio-cfg-tile-mono">--audit</span>
          </div>
          <Switch checked={Boolean(item.audit)} disabled={isLocked} onChange={(_e, d) => onPatch({ audit: d.checked })} />
        </div>
        <div className="studio-cfg-tile">
          <div className="studio-cfg-tile-text">
            <strong>{t('queue.keepBlendsShort', '保留中间 .blend')}</strong>
            <span className="studio-cfg-tile-mono">--keep-blends</span>
          </div>
          <Switch checked={Boolean(item.keepBlends)} disabled={isLocked} onChange={(_e, d) => onPatch({ keepBlends: d.checked })} />
        </div>
        <div
          className="studio-cfg-tile"
          title={t('queue.forceOut', '强制替换已存在且非空的输出目录或 --install 安装目标，包括游戏 mods/mod_library 里的已安装包 (--force-out)')}
        >
          <div className="studio-cfg-tile-text">
            <strong>{t('queue.forceOutShort', '强制覆盖已有输出')}</strong>
            <span className="studio-cfg-tile-mono">--force-out</span>
          </div>
          <Switch checked={Boolean(item.forceOut)} disabled={isLocked} onChange={(_e, d) => onPatch({ forceOut: d.checked })} />
        </div>
        <div className="studio-cfg-tile">
          <div className="studio-cfg-tile-text">
            <strong>{t('queue.noDownloadShort', '禁止自动下载依赖')}</strong>
            <span className="studio-cfg-tile-mono">--no-download</span>
          </div>
          <Switch checked={item.allowDownload === false} disabled={isLocked} onChange={(_e, d) => onPatch({ allowDownload: !d.checked })} />
        </div>
      </div>
    </div>
  );

  const configPaneNode = (
    <div className="studio-qitem-view-col studio-cfg-container">
      <div className="studio-qitem-scroll">
        <div className="studio-cfg-wrap">
          {targetEco === 'eff' && supplementRules.length > 0 ? (
            <SupplementRulesCard
              modDir={item.modDir}
              character={item.character || item.detectedCharacter || undefined}
              profile={modProfile}
              sourcePath={modProfilePath}
              disabled={isLocked}
              onProfileUpdated={(next) => {
                setModProfile(next);
                setProfileRev((v) => v + 1);
              }}
              onOpenAiDiagnose={() => setAiDiagnoseOpen(true)}
              onOpenFile={onOpenDir}
              onToast={onToast}
            />
          ) : null}
          {targetEco === 'bem' ? (
            <div className="studio-cfg-bento">
              <div className="studio-cfg-card">
                <strong style={{ fontSize: 13 }}>{t('queue.sectionBasic', '基本设置')}</strong>
                <div className="studio-cfg-field-stack">
                  <div>
                    <Text size={200} style={{ color: 'var(--studio-text-muted)', display: 'block', marginBottom: 5 }}>
                      {t('queue.character', '目标角色 / 武器 (--character)')}
                    </Text>
                    <CharacterAvatarPicker
                      value={item.character || ''}
                      detectedId={item.detectedCharacter}
                      chars={chars}
                      disabled={isLocked}
                      onChange={(v) => onPatch({ character: v })}
                    />
                  </div>
                  <div className="studio-cfg-2col">
                    <div>
                      <Text size={200} style={{ color: 'var(--studio-text-muted)', display: 'block', marginBottom: 5 }}>
                        {t('bem.displayName', '显示名称 (--name)')}
                      </Text>
                      <Input
                        size="small"
                        style={{ width: '100%' }}
                        disabled={isLocked}
                        value={item.bemName || ''}
                        placeholder={item.name}
                        onChange={(_e, d) => onPatch({ bemName: d.value })}
                      />
                    </div>
                    <div>
                      <Text size={200} style={{ color: 'var(--studio-text-muted)', display: 'block', marginBottom: 5 }}>
                        {t('bem.author', '作者 (--author)')}
                      </Text>
                      <Input
                        size="small"
                        style={{ width: '100%' }}
                        disabled={isLocked}
                        value={item.bemAuthor || ''}
                        onChange={(_e, d) => onPatch({ bemAuthor: d.value })}
                      />
                    </div>
                  </div>
                </div>
              </div>

              <div className="studio-cfg-card">
                <strong style={{ fontSize: 13 }}>{t('queue.bemOptions', 'BEM 部署与导出选项')}</strong>
                <div className="studio-cfg-field-stack">
                  <div className="studio-cfg-tile">
                    <div className="studio-cfg-tile-text">
                      <strong>{t('bem.deploy', '转换后部署至 Better Endfield (--deploy)')}</strong>
                    </div>
                    <Switch checked={item.deploy !== false} disabled={isLocked} onChange={(_e, d) => onPatch({ deploy: d.checked })} />
                  </div>
                  <div className="studio-cfg-tile">
                    <div className="studio-cfg-tile-text">
                      <strong>{t('bem.autoEnable', '部署后自动启用 (--auto-enable)')}</strong>
                    </div>
                    <Switch checked={Boolean(item.autoEnable)} disabled={isLocked} onChange={(_e, d) => onPatch({ autoEnable: d.checked })} />
                  </div>
                  <div className="studio-cfg-tile">
                    <div className="studio-cfg-tile-text">
                      <strong>{t('bem.staticOnly', '强制静态 BEM 1.0 (--static-only)')}</strong>
                    </div>
                    <Switch checked={Boolean(item.staticOnly)} disabled={isLocked} onChange={(_e, d) => onPatch({ staticOnly: d.checked })} />
                  </div>
                </div>
              </div>
            </div>
          ) : tab === 'all' ? (
            <div className="studio-cfg-bento">
              <div className="studio-cfg-bento-col">
                {basicCard}
                {optimizeCard}
                {pathsCard}
                {engineCard}
              </div>
              <div className="studio-cfg-bento-col">
                {meshCard}
                {switchTogglesCard}
                {cutoutCard}
                {pruningCard}
              </div>
            </div>
          ) : tab === 'basic' ? (
            <div className="studio-cfg-bento">
              <div className="studio-cfg-bento-col">
                {basicCard}
                {meshCard}
              </div>
              <div className="studio-cfg-bento-col">{optimizeCard}</div>
            </div>
          ) : tab === 'switches' ? (
            <div className="studio-cfg-bento">
              <div className="studio-cfg-bento-col">
                {switchTogglesCard}
                {cutoutCard}
              </div>
              <div className="studio-cfg-bento-col">{pruningCard}</div>
            </div>
          ) : (
            <div className="studio-cfg-bento">
              <div className="studio-cfg-bento-col">{pathsCard}</div>
              <div className="studio-cfg-bento-col">{engineCard}</div>
            </div>
          )}
        </div>
      </div>

      {/* Slim CLI Command Footer pinned at bottom of Config View */}
      <div className="studio-qitem-cli-bar">
        <span className="studio-qitem-cli-tag">CLI</span>
        <code className="studio-qitem-cli-code" title={cli}>
          {cli}
        </code>
        <Button
          size="small"
          appearance="subtle"
          icon={<CopyIcon size={12} />}
          onClick={() => {
            void navigator.clipboard?.writeText(cli).catch(() => undefined);
            onToast(t('common.copied', '已复制'));
          }}
        >
          {t('common.copy', '复制')}
        </Button>
      </div>
    </div>
  );

  const pipelineStripNode = showPipelineStrip ? (
    <div className="studio-qitem-pipeline">
      {targetEco === 'eff' ? (
        <div className="studio-qitem-stage-rail" aria-label={t('queue.stageTimeline', '转换阶段进度')}>
          {EFF_PIPELINE_STAGES.map(([key, labelKey], idx) => {
            const st = stageStates[key] ?? 'pending';
            return (
              <span key={key} className="studio-stage-chip studio-stage-chip-slim" data-state={st} title={t(labelKey)}>
                <span className="studio-stage-dot" aria-hidden="true" />
                <span className="studio-stage-num">{idx + 1}</span>
                <span style={{ overflow: 'hidden', textOverflow: 'ellipsis' }}>{t(labelKey)}</span>
              </span>
            );
          })}
        </div>
      ) : null}
      {isRunning ? (
        <div className="studio-qitem-progress-row">
          <ProgressBar
            style={{ flex: 1 }}
            value={typeof progress?.percent === 'number' ? progress.percent / 100 : undefined}
          />
          <Text size={100} style={{ color: 'var(--studio-text-muted)', whiteSpace: 'nowrap' }}>
            {progress?.name || t('queue.runningDefault', '正在执行转换管线…')}
          </Text>
          {typeof progress?.percent === 'number' ? (
            <StatusPill tone="accent" style={{ height: 19, fontSize: 10.5, padding: '0 7px' }}>
              {Math.round(progress.percent)}%
            </StatusPill>
          ) : null}
        </div>
      ) : null}
    </div>
  ) : null;

  const reportPaneNode = (
    <div className="studio-qitem-scroll studio-report-container">
      <div className="studio-cfg-wrap">
        {isFinished ? (
          <ItemExportSummaryCard
            item={item}
            summary={item.summary}
            previewTarget={previewTarget}
            outDir={outDir}
            errorText={item.error || job?.error}
            onOpenViewer={onOpenViewer}
            onOpenWorkshop={onOpenWorkshop}
            onOpenPath={onOpenDir}
            onRunSingle={onRunSingle}
            onOpenFullLogs={onOpenFullLogs}
            onSwitchToLogs={() => setView('logs')}
            onOpenAiDiagnose={() => setAiDiagnoseOpen(true)}
          />
        ) : isRunning ? (
          <div className="studio-report-empty-card">
            <Spinner size="medium" />
            <strong style={{ fontSize: 14 }}>
              {progress?.name || t('queue.runningDefault', '正在执行转换管线…')}
            </strong>
            <Text size={200} style={{ color: 'var(--studio-text-muted)' }}>
              {t('queue.reportRunningHint', '转换完成后将自动生成完整的导出指标、适配器明细与诊断报告。')}
            </Text>
            <Button
              size="small"
              appearance="secondary"
              icon={<LogsIcon size={12} />}
              onClick={() => setView('logs')}
            >
              {t('queue.viewLiveLogs', '查看实时日志')}
            </Button>
          </div>
        ) : (
          <div className="studio-report-empty-card">
            <strong style={{ fontSize: 14 }}>
              {t('queue.reportPendingTitle', '此模组尚未执行转换')}
            </strong>
            <Text size={200} style={{ color: 'var(--studio-text-muted)', maxWidth: 420 }}>
              {t(
                'queue.reportPendingHint',
                '执行转换后，这里将展示产出网格/贴图指标、生效特性、适配器明细以及着色器/部件诊断。',
              )}
            </Text>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', justifyContent: 'center', marginTop: 4 }}>
              <Button
                size="small"
                appearance="primary"
                icon={<PlayIcon size={12} />}
                disabled={busy || isLocked}
                onClick={onRunSingle}
              >
                {t('queue.runSingle', '仅转此项')}
              </Button>
              {targetEco === 'eff' ? (
                <Button
                  size="small"
                  appearance="secondary"
                  icon={<SparklesIcon size={12} />}
                  onClick={() => setAiDiagnoseOpen(true)}
                >
                  {t('queue.aiPrecheckBtn', 'AI 预检与补充解析')}
                </Button>
              ) : null}
              {!isWideSplit ? (
                <Button size="small" appearance="subtle" onClick={() => setView('config')}>
                  {t('queue.backToConfigShort', '调整转换配置')}
                </Button>
              ) : null}
            </div>
          </div>
        )}
      </div>
    </div>
  );

  const logsPaneNode = (
    <div className="studio-qitem-log-view">
      <div className="studio-exec-log-head">
        <div className="studio-seg-group" role="group">
          <button
            type="button"
            className={`studio-seg-btn ${logFilter === 'all' ? 'studio-seg-btn-active' : ''}`}
            onClick={() => setLogFilter('all')}
          >
            {t('queue.summary.filterAll', '全部')} ({jobLogs.length})
          </button>
          <button
            type="button"
            className={`studio-seg-btn ${logFilter === 'issues' ? 'studio-seg-btn-active' : ''}`}
            onClick={() => setLogFilter('issues')}
          >
            {t('queue.logFilterIssues', '警告与错误')} ({issueLogCount})
          </button>
        </div>
        <div style={{ flex: 1 }} />
        {filteredLogs.length > 0 ? (
          <Button
            size="small"
            appearance="subtle"
            icon={<CopyIcon size={12} />}
            onClick={() => {
              void navigator.clipboard
                ?.writeText(filteredLogs.map((l) => l.line).join('\n'))
                .catch(() => undefined);
              onToast(t('common.copied', '已复制'));
            }}
          >
            {t('common.copy', '复制')}
          </Button>
        ) : null}
        <Button size="small" appearance="secondary" onClick={onOpenFullLogs}>
          {t('queue.fullLogs', '完整日志')}
        </Button>
      </div>
      <div
        className="studio-exec-log-body"
        ref={logBodyRef}
        onScroll={(e) => {
          const el = e.currentTarget;
          stickLogsRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < 36;
        }}
      >
        {filteredLogs.length === 0 ? (
          <span style={{ color: 'var(--studio-text-muted)' }}>
            {logFilter === 'issues' && jobLogs.length > 0
              ? t('queue.logNoIssues', '当前运行日志中未发现警告或错误条目。')
              : t('workspace.miniLogEmpty', '等待启动转换任务…')}
          </span>
        ) : (
          filteredLogs.map((entry, idx) => (
            <div key={idx} style={{ color: logLineColor(entry.line) }}>
              {entry.line}
            </div>
          ))
        )}
      </div>
    </div>
  );

  const reportTabBadge =
    effectiveStatus === 'done' ? (
      warningCount > 0 ? (
        <span className="studio-qitem-tab-badge" data-tone="warning">
          ⚠ {warningCount}
        </span>
      ) : (
        <span className="studio-qitem-tab-badge" data-tone="success">
          ✓
        </span>
      )
    ) : effectiveStatus === 'error' ? (
      <span className="studio-qitem-tab-badge" data-tone="error">
        ✗
      </span>
    ) : effectiveStatus === 'cancelled' ? (
      <span className="studio-qitem-tab-badge" data-tone="warning">
        !
      </span>
    ) : null;

  return (
    <div ref={rootRef} style={{ display: 'flex', flexDirection: 'column', height: '100%', minHeight: 0 }}>
      {/* 1. Identity Header */}
      <div className="studio-qitem-header">
        <div style={{ display: 'flex', alignItems: 'center', gap: 11, minWidth: 0, flex: 1 }}>
          <CharacterThumb
            visual={activeVisual}
            fallbackText={item.name}
            size={42}
            radius={10}
            showFormBadge
          />
          <div style={{ minWidth: 0, flex: 1 }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 7, flexWrap: 'wrap' }}>
              <strong style={{ fontSize: 14.5, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                {item.name}
              </strong>
              <StatusPill tone={ITEM_STATUS_TONES[effectiveStatus] ?? 'neutral'}>
                {statusLabelMap[effectiveStatus] ?? effectiveStatus}
              </StatusPill>
              {activeVisual ? (
                <StatusPill tone="neutral">{activeVisual.label}</StatusPill>
              ) : null}
              {overrides > 0 ? (
                <StatusPill tone="accent">
                  {t('queue.customCount', '已定制 {{count}} 项', { count: overrides })}
                </StatusPill>
              ) : null}
              {targetEco === 'eff' && supplementRules.length > 0 ? (
                <StatusPill
                  tone="accent"
                  title={t('queue.supplement.headerPillHint', '点击查看或管理此模组生效的 AI / 自定义补充解析参数')}
                  onClick={() => setView('config')}
                >
                  ✦ {t('queue.supplement.headerPill', '补充解析 {{count}}', { count: supplementRules.length })}
                </StatusPill>
              ) : null}
            </div>
            <div
              style={{
                fontFamily: 'Consolas, monospace',
                fontSize: 11.5,
                color: 'var(--studio-text-muted)',
                overflow: 'hidden',
                textOverflow: 'ellipsis',
                whiteSpace: 'nowrap',
                marginTop: 2,
              }}
              title={item.modDir}
            >
              {item.modDir}
            </div>
          </div>
        </div>

        <div className="studio-qitem-header-actions">
          {targetEco === 'eff' ? (
            <>
              <Button
                size="small"
                appearance="subtle"
                className={hasReportAttention ? 'studio-ai-accent-btn' : undefined}
                icon={<SparklesIcon size={12} />}
                onClick={() => setAiDiagnoseOpen(true)}
              >
                {t('queue.aiDiagnoseBtn', 'AI 诊断')}
              </Button>
              <Button
                size="small"
                appearance="subtle"
                disabled={inspecting}
                onClick={() => void openProfileDrawer()}
              >
                {inspecting ? <Spinner size="extra-small" /> : t('workspace.editProfile', '编辑 Profile')}
              </Button>
            </>
          ) : null}
          <Button size="small" appearance="subtle" disabled={isLocked} onClick={onResetDefaults}>
            {t('deps.dataRootReset', '恢复默认')}
          </Button>
          <Button size="small" appearance="subtle" disabled={isLocked} onClick={onSyncAll}>
            {t('queue.syncAll', '同步至全部')}
          </Button>
          <span className="studio-report-action-sep" aria-hidden="true" />
          {isRunning ? (
            <Button
              size="small"
              appearance="secondary"
              icon={<CloseIcon size={12} />}
              onClick={onCancel}
            >
              {t('deps.cancel', '取消')}
            </Button>
          ) : (
            <Button
              size="small"
              appearance="primary"
              icon={isFinished ? <RefreshIcon size={12} /> : <PlayIcon size={12} />}
              disabled={busy || isLocked}
              onClick={onRunSingle}
            >
              {isFinished
                ? t('queue.summary.retryItem', '重新转换')
                : t('queue.runSingle', '仅转此项')}
            </Button>
          )}
        </div>
      </div>

      {/* 2. Adaptive Body: Wide Dual-Pane Split (>= 1280px) OR Compact 3-Tab Single Pane */}
      {isWideSplit ? (
        <div className="studio-qitem-split">
          {/* Left Split Pane: Full Config Workbench */}
          <div className="studio-qitem-split-col">
            <div className="studio-qitem-modebar">
              <div className="studio-qitem-pane-title">
                <SlidersIcon size={13} />
                <strong>{t('queue.modeConfig', '转换配置')}</strong>
                {overrides > 0 ? (
                  <span className="studio-qitem-tab-badge" data-tone="accent">
                    {overrides}
                  </span>
                ) : null}
              </div>
              {configSubPills ? (
                <div className="studio-qitem-subtabs">
                  <span className="studio-report-action-sep" aria-hidden="true" />
                  {configSubPills}
                </div>
              ) : null}
            </div>
            {configPaneNode}
          </div>

          {/* Right Split Pane: Export Report & Live Logs side-by-side with Config */}
          <div className="studio-qitem-split-col studio-qitem-split-right">
            <div className="studio-qitem-modebar">
              <div className="studio-qitem-mode-tabs" role="tablist">
                <button
                  type="button"
                  role="tab"
                  aria-selected={rightPaneMode === 'report'}
                  className="studio-tab-btn studio-qitem-mode-tab"
                  data-active={rightPaneMode === 'report' ? '1' : undefined}
                  onClick={() => setView('report')}
                >
                  <span>{t('queue.modeReport', '导出报告')}</span>
                  {reportTabBadge}
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={rightPaneMode === 'logs'}
                  className="studio-tab-btn studio-qitem-mode-tab"
                  data-active={rightPaneMode === 'logs' ? '1' : undefined}
                  onClick={() => setView('logs')}
                >
                  <LogsIcon size={13} />
                  <span>{t('queue.liveLogs', '运行日志')}</span>
                  {jobLogs.length > 0 || isRunning ? (
                    <span
                      className="studio-qitem-tab-badge"
                      data-tone={isRunning ? 'accent' : effectiveStatus === 'error' ? 'error' : 'neutral'}
                    >
                      {jobLogs.length}
                    </span>
                  ) : null}
                </button>
              </div>
            </div>
            {pipelineStripNode}
            <div className="studio-qitem-body">
              {rightPaneMode === 'report' ? reportPaneNode : logsPaneNode}
            </div>
          </div>
        </div>
      ) : (
        <>
          <div className="studio-qitem-modebar">
            <div className="studio-qitem-mode-tabs" role="tablist">
              <button
                type="button"
                role="tab"
                aria-selected={view === 'config'}
                className="studio-tab-btn studio-qitem-mode-tab"
                data-active={view === 'config' ? '1' : undefined}
                onClick={() => setView('config')}
              >
                <SlidersIcon size={13} />
                <span>{t('queue.modeConfig', '转换配置')}</span>
                {overrides > 0 ? (
                  <span className="studio-qitem-tab-badge" data-tone="accent">
                    {overrides}
                  </span>
                ) : null}
              </button>

              <button
                type="button"
                role="tab"
                aria-selected={view === 'report'}
                className="studio-tab-btn studio-qitem-mode-tab"
                data-active={view === 'report' ? '1' : undefined}
                onClick={() => setView('report')}
              >
                <span>{t('queue.modeReport', '导出报告')}</span>
                {reportTabBadge}
              </button>

              <button
                type="button"
                role="tab"
                aria-selected={view === 'logs'}
                className="studio-tab-btn studio-qitem-mode-tab"
                data-active={view === 'logs' ? '1' : undefined}
                onClick={() => setView('logs')}
              >
                <LogsIcon size={13} />
                <span>{t('queue.liveLogs', '运行日志')}</span>
                {jobLogs.length > 0 || isRunning ? (
                  <span
                    className="studio-qitem-tab-badge"
                    data-tone={isRunning ? 'accent' : effectiveStatus === 'error' ? 'error' : 'neutral'}
                  >
                    {jobLogs.length}
                  </span>
                ) : null}
              </button>
            </div>

            {view === 'config' && configSubPills ? (
              <div className="studio-qitem-subtabs">
                <span className="studio-report-action-sep" aria-hidden="true" />
                {configSubPills}
              </div>
            ) : null}
          </div>

          {pipelineStripNode}

          <div className="studio-qitem-body">
            {view === 'config'
              ? configPaneNode
              : view === 'report'
                ? reportPaneNode
                : logsPaneNode}
          </div>
        </>
      )}

      {/* Floating Dialog for ProfileEditor (fixed height, single top-right Close button) */}
      <Dialog
        open={profileOpen && inspectData !== null}
        onOpenChange={(_ev, d) => {
          if (!d.open) setProfileOpen(false);
        }}
      >
        <DialogSurface
          style={{
            maxWidth: 780,
            width: 'min(780px, 92vw)',
            height: 'min(760px, 86vh)',
            maxHeight: '86vh',
            padding: 0,
            overflow: 'hidden',
            display: 'flex',
            flexDirection: 'column',
            borderRadius: 14,
          }}
        >
          <DialogBody style={{ display: 'flex', flexDirection: 'column', minHeight: 0, height: '100%', flex: 1, padding: 0, gap: 0, overflow: 'hidden' }}>
            <div className="studio-ai-modal-head">
              <DialogTitle style={{ margin: 0, flex: 1, minWidth: 0 }}>
                {item.name} · Profile
              </DialogTitle>
              <Button
                appearance="subtle"
                size="small"
                icon={<CloseIcon size={14} />}
                onClick={() => setProfileOpen(false)}
                aria-label={t('common.close', '关闭')}
              />
            </div>
            <DialogContent style={{ overflowY: 'auto', padding: '16px 18px', flex: 1, minHeight: 0 }}>
              {inspectData ? (
                <ProfileEditor
                  inspect={inspectData}
                  onSave={(profile) => void saveProfile(profile)}
                  onCancel={() => setProfileOpen(false)}
                />
              ) : null}
            </DialogContent>
          </DialogBody>
        </DialogSurface>
      </Dialog>

      <AiDiagnoseDialog
        open={aiDiagnoseOpen}
        onClose={() => setAiDiagnoseOpen(false)}
        modDir={item.modDir}
        modName={item.name}
        character={item.character || item.detectedCharacter || undefined}
        reportPath={item.summary?.reportPath || undefined}
        onSavedAndRetry={onForceRunSingle ?? onRunSingle}
        onProfileChanged={() => setProfileRev((v) => v + 1)}
        onUpdateModDir={(nextDir) => onPatch({ modDir: nextDir })}
      />
    </div>
  );
}
