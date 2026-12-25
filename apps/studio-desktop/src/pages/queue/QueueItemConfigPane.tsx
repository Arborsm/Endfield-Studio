/** Per-mod detailed conversion configurator pane for EFF and BEM queue items, with live CLI preview and ProfileEditor integration. */
import { useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import {
  Button,
  Checkbox,
  Drawer,
  DrawerBody,
  DrawerHeader,
  DrawerHeaderTitle,
  Input,
  ProgressBar,
  Spinner,
  Switch,
  Text,
} from '@fluentui/react-components';
import {
  buildCharVisualList,
  CharacterAvatarPicker,
  CharacterThumb,
  findCharVisual,
} from '../../components/CharacterAvatarPicker';
import {
  CloseIcon,
  FolderIcon,
  LogsIcon,
  PlayIcon,
} from '../../components/Icons';
import { StatusPill, StudioSelect } from '../../components/StudioPrimitives';
import { call } from '../../rpc/client';
import type { CharacterEntry, QueueItemRecord } from '../../rpc/schema';
import type { JobEntry, LogLine } from '../../stores/jobStore';
import { ProfileEditor } from '../workspace/ProfileEditor';
import type { InspectResult, ModProfile } from '../workspace/types';
import { ItemExportSummaryCard } from './QueueExportSummary';

type CfgTab = 'basic' | 'switches' | 'paths' | 'engine';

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
    (item.textureTier && item.textureTier !== '4k') ||
    item.textureGenerateMips === false ||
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
    if (item.textureTier && item.textureTier !== '4k') {
      a.push(`--texture-tier ${item.textureTier}`);
    }
    if (item.textureGenerateMips === false) a.push('--no-texture-mips');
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
  onCancel: () => void;
  onOpenDir: (path: string) => void;
  onOpenViewer: (path: string, name: string) => void;
  onOpenWorkshop?: (path: string, name: string) => void;
  onOpenFullLogs: () => void;
  onToast: (msg: string) => void;
}) {
  const { t, i18n } = useTranslation();
  const isEn = i18n.language.toLowerCase().startsWith('en');
  const [tab, setTab] = useState<CfgTab>('basic');
  const [newGlob, setNewGlob] = useState('');
  const [newCollapse, setNewCollapse] = useState('');
  const [inspecting, setInspecting] = useState(false);
  const [inspectData, setInspectData] = useState<InspectResult | null>(null);
  const [profileOpen, setProfileOpen] = useState(false);
  const logBodyRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    setInspectData(null);
    setProfileOpen(false);
  }, [item.queueId]);

  useEffect(() => {
    if (!logBodyRef.current) return;
    logBodyRef.current.scrollTop = logBodyRef.current.scrollHeight;
  }, [jobLogs.length]);

  const charVisuals = useMemo(() => buildCharVisualList(chars, isEn), [chars, isEn]);
  const activeVisual = useMemo(
    () => findCharVisual(item.character || item.detectedCharacter, charVisuals),
    [item.character, item.detectedCharacter, charVisuals],
  );

  const progress = job?.progress as
    | { percent?: number; name?: string; step?: string }
    | undefined;
  const effectiveStatus = item.status === 'running' || job?.status === 'running'
    ? 'running'
    : item.status;
  const isRunning = effectiveStatus === 'running';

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

  const saveProfile = async (profile: ModProfile) => {
    try {
      await call('profile.save', { modDir: item.modDir, profile });
      setProfileOpen(false);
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

  return (
    <div style={{ display: 'flex', flexDirection: 'column', height: '100%', minHeight: 0 }}>
      {/* Identity Header with Avatar Thumb + Actions */}
      <div
        className="cfg-header"
        style={{
          padding: '12px 18px',
          borderBottom: '1px solid var(--studio-border)',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 12,
          flexWrap: 'wrap',
          flexShrink: 0,
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 11, minWidth: 0, flex: 1 }}>
          <CharacterThumb
            visual={activeVisual}
            fallbackText={item.name}
            size={44}
            radius={9}
            showFormBadge
          />
          <div style={{ minWidth: 0, flex: 1 }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 7, flexWrap: 'wrap' }}>
              <strong style={{ fontSize: 14.5, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                {item.name}
              </strong>
              {activeVisual ? (
                <StatusPill tone="neutral">{activeVisual.label}</StatusPill>
              ) : null}
              {overrides > 0 ? (
                <StatusPill tone="accent">
                  {t('queue.customCount', '已定制 {{count}} 项', { count: overrides })}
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
        <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center' }}>
          {targetEco === 'eff' ? (
            <Button
              size="small"
              appearance="secondary"
              disabled={inspecting}
              onClick={() => void openProfileDrawer()}
            >
              {inspecting ? <Spinner size="extra-small" /> : t('workspace.editProfile', '编辑 Profile')}
            </Button>
          ) : null}
          <Button size="small" appearance="secondary" disabled={isLocked} onClick={onResetDefaults}>
            {t('deps.dataRootReset', '恢复默认')}
          </Button>
          <Button size="small" appearance="secondary" disabled={isLocked} onClick={onSyncAll}>
            {t('queue.syncAll', '同步至全部')}
          </Button>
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
              icon={<PlayIcon size={12} />}
              disabled={busy || isLocked}
              onClick={onRunSingle}
            >
              {t('queue.runSingle', '仅转此项')}
            </Button>
          )}
        </div>
      </div>

      {/* 2-Column Workbench Body: Config Center | Execution & Live Logs Right */}
      <div className="studio-queue-workbench">
        <div className="studio-queue-cfg-col">
          {/* Sub-tabs for EFF */}
          {targetEco === 'eff' ? (
            <div
              className="cfg-tabs"
              style={{
                padding: '6px 18px 0',
                borderBottom: '1px solid var(--studio-border)',
                display: 'flex',
                gap: 4,
                flexShrink: 0,
              }}
            >
              {(
                [
                  ['basic', t('queue.tabBasic', '基础与网格')],
                  ['switches', t('queue.tabSwitches', '开关与剪枝')],
                  ['paths', t('queue.tabPaths', '输出路径')],
                  ['engine', t('queue.tabEngine', '引擎与调试')],
                ] as [CfgTab, string][]
              ).map(([id, label]) => (
                <button
                  key={id}
                  type="button"
                  className="studio-tab-btn"
                  data-active={tab === id ? '1' : undefined}
                  onClick={() => setTab(id)}
                >
                  {label}
                </button>
              ))}
            </div>
          ) : null}

          {/* Scrollable Config Body */}
          <div style={{ flex: 1, minHeight: 0, overflowY: 'auto', padding: '14px 18px' }}>
            <div className="studio-cfg-wrap">
              {targetEco === 'bem' ? (
                <div className="studio-cfg-card">
                  <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: 12 }}>
                    <div>
                      <Text size={200} weight="semibold" block style={{ marginBottom: 5 }}>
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
                      <Text size={200} weight="semibold" block style={{ marginBottom: 5 }}>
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
                      <Text size={200} weight="semibold" block style={{ marginBottom: 5 }}>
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
                  <div className="studio-cfg-toggle-grid">
                    <div className="studio-cfg-row">
                      <strong style={{ fontSize: 12.5 }}>{t('bem.deploy', '转换后部署至 Better Endfield (--deploy)')}</strong>
                      <Switch checked={item.deploy !== false} disabled={isLocked} onChange={(_e, d) => onPatch({ deploy: d.checked })} />
                    </div>
                    <div className="studio-cfg-row">
                      <strong style={{ fontSize: 12.5 }}>{t('bem.autoEnable', '部署后自动启用 (--auto-enable)')}</strong>
                      <Switch checked={Boolean(item.autoEnable)} disabled={isLocked} onChange={(_e, d) => onPatch({ autoEnable: d.checked })} />
                    </div>
                    <div className="studio-cfg-row">
                      <strong style={{ fontSize: 12.5 }}>{t('bem.staticOnly', '强制静态 BEM 1.0 (--static-only)')}</strong>
                      <Switch checked={Boolean(item.staticOnly)} disabled={isLocked} onChange={(_e, d) => onPatch({ staticOnly: d.checked })} />
                    </div>
                  </div>
                </div>
              ) : tab === 'basic' ? (
                <>
                  <div className="studio-cfg-card">
                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
                      <strong style={{ fontSize: 13 }}>{t('queue.sectionBasic', '基本设置')}</strong>
                      {item.detectionReason ? <StatusPill tone="neutral">{item.detectionReason}</StatusPill> : null}
                    </div>
                    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: 12, alignItems: 'end' }}>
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

                  <div className="studio-cfg-card">
                    <strong style={{ fontSize: 13 }}>{t('queue.sectionOptimize', '显存与 LOD 优化')}</strong>

                    <div className="studio-cfg-row" style={{ flexDirection: 'column', alignItems: 'stretch', gap: 9 }}>
                      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10 }}>
                        <strong style={{ fontSize: 12.5 }}>{t('library.texdiag.samplingTier', '贴图优化')}</strong>
                        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                          <div className="studio-seg-group" role="group">
                            {(
                              [
                                ['lossless', t('library.texdiag.tierLosslessShort', '无损')],
                                ['4k', '4K'],
                                ['2k', '2K'],
                                ['1k', '1K'],
                              ] as const
                            ).map(([id, label]) => {
                              const curTier = item.textureTier || '4k';
                              const active = item.optimizeTextures !== false && curTier === id;
                              return (
                                <button
                                  key={id}
                                  type="button"
                                  disabled={isLocked}
                                  className={`studio-seg-btn ${active ? 'studio-seg-btn-active' : ''}`}
                                  onClick={() => onPatch({ optimizeTextures: true, textureTier: id })}
                                >
                                  {label}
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
                                textureTier: item.textureTier || '4k',
                              })
                            }
                          />
                        </div>
                      </div>
                      {item.optimizeTextures !== false ? (
                        <div style={{ display: 'flex', alignItems: 'center', gap: 16, flexWrap: 'wrap' }}>
                          <Checkbox
                            disabled={isLocked}
                            checked={item.textureGenerateMips !== false}
                            label={t('library.texdiag.generateMips', '补全 Mipmap')}
                            onChange={(_, d) => onPatch({ textureGenerateMips: Boolean(d.checked) })}
                          />
                          <Checkbox
                            disabled={isLocked}
                            checked={item.textureCompressRgba !== false}
                            label={t('library.texdiag.compressBc', '压缩未压缩贴图')}
                            onChange={(_, d) => onPatch({ textureCompressRgba: Boolean(d.checked) })}
                          />
                        </div>
                      ) : null}
                    </div>

                    <div className="studio-cfg-row" style={{ flexDirection: 'column', alignItems: 'stretch', gap: 9 }}>
                      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10 }}>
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

                  <div className="studio-cfg-card">
                    <strong style={{ fontSize: 13 }}>{t('queue.sectionMesh', '网格与物理')}</strong>
                    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, minmax(0, 1fr))', gap: 9 }}>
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
                          style={{ padding: '9px 11px', gap: 3 }}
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
                    <div className="studio-cfg-toggle-grid">
                      <div className="studio-cfg-row">
                        <div>
                          <strong style={{ fontSize: 12.5 }}>{t('queue.noBodyBase', '禁用官方素体兜底')}</strong>
                          <div style={{ fontSize: 11, color: 'var(--studio-text-muted)', fontFamily: 'Consolas, monospace' }}>
                            --no-body-base
                          </div>
                        </div>
                        <Switch
                          checked={item.bodyBase === false}
                          disabled={isLocked}
                          onChange={(_e, d) => onPatch({ bodyBase: !d.checked })}
                        />
                      </div>
                      <div className="studio-cfg-row">
                        <div>
                          <strong style={{ fontSize: 12.5 }}>{t('workspace.physicsInherit', '继承官方物理骨骼')}</strong>
                          <div style={{ fontSize: 11, color: 'var(--studio-text-muted)', fontFamily: 'Consolas, monospace' }}>
                            --physics inherit
                          </div>
                        </div>
                        <Switch
                          checked={item.physics === 'inherit'}
                          disabled={isLocked}
                          onChange={(_e, d) => onPatch({ physics: d.checked ? 'inherit' : 'off' })}
                        />
                      </div>
                    </div>
                  </div>
                </>
              ) : tab === 'switches' ? (
                <div className="studio-cfg-card">
                  <div className="studio-cfg-toggle-grid">
                    <div className="studio-cfg-row">
                      <strong style={{ fontSize: 12.5 }}>{t('workspace.switches', '按键开关')}</strong>
                      <Switch checked={item.switches !== false} disabled={isLocked} onChange={(_e, d) => onPatch({ switches: d.checked })} />
                    </div>
                    <div className="studio-cfg-row">
                      <strong style={{ fontSize: 12.5 }}>{t('workspace.colors', '颜色变体')}</strong>
                      <Switch checked={item.colors !== false} disabled={isLocked} onChange={(_e, d) => onPatch({ colors: d.checked })} />
                    </div>
                    <div className="studio-cfg-row">
                      <strong style={{ fontSize: 12.5 }}>{t('workspace.ttl', 'TTL 透明')}</strong>
                      <Switch checked={item.ttl !== false} disabled={isLocked} onChange={(_e, d) => onPatch({ ttl: d.checked })} />
                    </div>
                    <div className="studio-cfg-row">
                      <div>
                        <strong id="queue-studio-panel-label" style={{ fontSize: 12.5 }}>
                          {t('queue.generateStudioPanel', '生成插件外观面板')}
                        </strong>
                        <div id="queue-studio-panel-hint" style={{ fontSize: 11, color: 'var(--studio-text-muted)' }}>
                          {t('queue.generateStudioPanelHint', '关闭后仅省略面板和配图，保留原生按键、滑条和形变控制。')}
                        </div>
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

                  <div className="studio-cfg-row" style={{ flexDirection: 'column', alignItems: 'stretch', gap: 8 }}>
                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10, flexWrap: 'wrap' }}>
                      <div>
                        <strong style={{ fontSize: 12.5 }}>{t('queue.cutoutMode', '裁切遮罩模式')}</strong>
                        <div style={{ fontSize: 11, color: 'var(--studio-text-muted)' }}>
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
                      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10, flexWrap: 'wrap' }}>
                        <div>
                          <strong style={{ fontSize: 12.5 }}>{t('queue.cutoutMaxDim', '裁切烘焙贴图上限')}</strong>
                          <div style={{ fontSize: 11, color: 'var(--studio-text-muted)' }}>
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

                  <div>
                    <Text size={200} style={{ color: 'var(--studio-text-muted)', display: 'block', marginBottom: 4 }}>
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
                    <Text size={200} style={{ color: 'var(--studio-text-muted)', display: 'block', marginBottom: 4 }}>
                      {t('queue.collapseSwitch', '冻结剪枝开关 (--collapse-switch LABEL=VALUE)')}
                    </Text>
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
                    <Text size={200} style={{ color: 'var(--studio-text-muted)', display: 'block', marginBottom: 4 }}>
                      {t('queue.dropParts', '丢弃部件通配符 (--drop-part GLOB)')}
                    </Text>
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
              ) : tab === 'paths' ? (
                <div className="studio-cfg-card">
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
                  <div className="studio-cfg-row">
                    <strong style={{ fontSize: 12.5 }}>{t('queue.regenerateSource', '重新生成官方 .eff 源 (--regenerate-source)')}</strong>
                    <Switch checked={Boolean(item.regenerateSource)} disabled={isLocked} onChange={(_e, d) => onPatch({ regenerateSource: d.checked })} />
                  </div>
                </div>
              ) : (
                <div className="studio-cfg-card">
                  <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))', gap: 12 }}>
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
                  <div className="studio-cfg-toggle-grid">
                    <div className="studio-cfg-row">
                      <strong style={{ fontSize: 12.5 }}>{t('workspace.audit', '导出后完整审计 (--audit)')}</strong>
                      <Switch checked={Boolean(item.audit)} disabled={isLocked} onChange={(_e, d) => onPatch({ audit: d.checked })} />
                    </div>
                    <div className="studio-cfg-row">
                      <strong style={{ fontSize: 12.5 }}>{t('queue.keepBlends', '保留中间 .blend (--keep-blends)')}</strong>
                      <Switch checked={Boolean(item.keepBlends)} disabled={isLocked} onChange={(_e, d) => onPatch({ keepBlends: d.checked })} />
                    </div>
                    <div className="studio-cfg-row">
                      <strong style={{ fontSize: 12.5 }}>{t('queue.forceOut', '强制替换已存在且非空的输出目录或 --install 安装目标，包括游戏 mods/mod_library 里的已安装包 (--force-out)')}</strong>
                      <Switch checked={Boolean(item.forceOut)} disabled={isLocked} onChange={(_e, d) => onPatch({ forceOut: d.checked })} />
                    </div>
                    <div className="studio-cfg-row">
                      <strong style={{ fontSize: 12.5 }}>{t('queue.noDownload', '禁止自动下载依赖 (--no-download)')}</strong>
                      <Switch checked={item.allowDownload === false} disabled={isLocked} onChange={(_e, d) => onPatch({ allowDownload: !d.checked })} />
                    </div>
                  </div>
                </div>
              )}
            </div>
          </div>
        </div>

        {/* Right Execution Monitor Column: 8-Stage Stepper + Full-Height Live Logs + CLI */}
        <aside className="studio-exec-panel">
          <div className="studio-exec-stages">
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
              <strong style={{ fontSize: 12.5 }}>
                {targetEco === 'eff'
                  ? t('queue.stageTimeline', '转换阶段 (8 步)')
                  : t('queue.bemExecStatus', 'BEM 转换进度')}
              </strong>
              {isRunning && typeof progress?.percent === 'number' ? (
                <StatusPill tone="accent">{Math.round(progress.percent)}%</StatusPill>
              ) : null}
            </div>

            {targetEco === 'eff' ? (
              <div className="studio-exec-stage-grid" aria-label={t('queue.stageTimeline', '转换阶段进度')}>
                {EFF_PIPELINE_STAGES.map(([key, labelKey], idx) => {
                  const st = stageStates[key] ?? 'pending';
                  return (
                    <span key={key} className="studio-stage-chip" data-state={st} title={t(labelKey)}>
                      <span className="studio-stage-dot" aria-hidden="true" />
                      <span className="studio-stage-num">{idx + 1}</span>
                      <span style={{ overflow: 'hidden', textOverflow: 'ellipsis' }}>{t(labelKey)}</span>
                    </span>
                  );
                })}
              </div>
            ) : null}

            {isRunning ? (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                <ProgressBar
                  value={typeof progress?.percent === 'number' ? progress.percent / 100 : undefined}
                />
                <Text size={100} style={{ color: 'var(--studio-text-muted)' }}>
                  {progress?.name || t('queue.runningDefault', '正在执行转换管线…')}
                </Text>
              </div>
            ) : null}

            {effectiveStatus === 'done' || effectiveStatus === 'error' || effectiveStatus === 'cancelled' ? (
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
              />
            ) : null}
          </div>

          <div className="studio-exec-log-wrap">
            <div className="studio-exec-log-head">
              <LogsIcon size={13} />
              <strong style={{ fontSize: 12, whiteSpace: 'nowrap' }}>
                {t('queue.liveLogs', '运行日志')}
              </strong>
              <StatusPill tone={isRunning ? 'accent' : effectiveStatus === 'error' ? 'error' : 'neutral'}>
                {jobLogs.length}
              </StatusPill>
              <div style={{ flex: 1 }} />
              {jobLogs.length > 0 ? (
                <Button
                  size="small"
                  appearance="secondary"
                  onClick={() => {
                    void navigator.clipboard
                      ?.writeText(jobLogs.map((l) => l.line).join('\n'))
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
            <div className="studio-exec-log-body" ref={logBodyRef}>
              {jobLogs.length === 0 ? (
                <span style={{ color: 'var(--studio-text-muted)' }}>
                  {t('workspace.miniLogEmpty', '等待启动转换任务…')}
                </span>
              ) : (
                jobLogs.map((entry, idx) => (
                  <div key={idx} style={{ color: logLineColor(entry.line) }}>
                    {entry.line}
                  </div>
                ))
              )}
            </div>
          </div>

          {/* Equivalent CLI Footer pinned inside Execution Column */}
          <div
            className="queue-left-foot"
            style={{
              padding: '8px 12px',
              borderTop: '1px solid var(--studio-border)',
              display: 'flex',
              alignItems: 'center',
              gap: 8,
              flexShrink: 0,
            }}
          >
            <span style={{ fontSize: 11, fontWeight: 700, color: 'var(--studio-text-muted)', whiteSpace: 'nowrap' }}>
              CLI
            </span>
            <code
              style={{
                flex: 1,
                minWidth: 0,
                overflow: 'hidden',
                textOverflow: 'ellipsis',
                whiteSpace: 'nowrap',
                fontFamily: 'Consolas, monospace',
                fontSize: 11,
                color: 'var(--studio-text-muted)',
              }}
              title={cli}
            >
              {cli}
            </code>
            <Button
              size="small"
              appearance="secondary"
              onClick={() => {
                void navigator.clipboard?.writeText(cli).catch(() => undefined);
                onToast(t('common.copied', '已复制'));
              }}
            >
              {t('common.copy', '复制')}
            </Button>
          </div>
        </aside>
      </div>

      {/* Real ProfileEditor Drawer */}
      <Drawer
        type="overlay"
        position="end"
        size="medium"
        open={profileOpen && inspectData !== null}
        onOpenChange={(_ev, d) => setProfileOpen(d.open)}
      >
        <DrawerHeader>
          <DrawerHeaderTitle
            action={
              <Button
                appearance="subtle"
                icon={<CloseIcon size={14} />}
                onClick={() => setProfileOpen(false)}
              />
            }
          >
            {item.name} · Profile
          </DrawerHeaderTitle>
        </DrawerHeader>
        <DrawerBody>
          {inspectData ? (
            <ProfileEditor
              inspect={inspectData}
              onSave={(profile) => void saveProfile(profile)}
              onCancel={() => setProfileOpen(false)}
            />
          ) : null}
        </DrawerBody>
      </Drawer>
    </div>
  );
}
