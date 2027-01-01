/**
 * Progressive Weight & Skeleton Workbench for Visual Workshop:
 * - Mode 1: Cloth Auto-Rig & Weighting (auto-detect, live 3D component hover/select highlight,
 *   live waist/free height ring sliders, physics feel presets, collapsible advanced parameters,
 *   honest stale-preview detection, weight heatmap legend, motion-verified apply)
 * - Mode 2: Skeleton Weight Inspector (click any bone in 3D or jump via landmark chips to inspect
 *   real per-vertex skin weights across all visible parts)
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from '@tanstack/react-router';
import { Button, Checkbox, Input, Slider, Spinner, Switch, Text } from '@fluentui/react-components';
import { BoneIcon, HandDragIcon, MotionIcon, RefreshIcon } from '../../components/Icons';
import { StatusPill, StudioSelect } from '../../components/StudioPrimitives';
import { call, onNotification } from '../../rpc/client';
import type {
  AiRiggingStatusResult,
  AutoRigDetectResult,
  AutoRigSolveResult,
} from '../../rpc/schema';
import type {
  AutoRigComponentHighlightSpec,
  BoneWeightInspectSummary,
  SkirtPreviewOptions,
} from '../../viewer/skirtPreview';
import { normalizeScenePartKey } from '../../viewer/workshopOverlay';
import type { WorkshopInspectResult } from './types';

type GarmentKind = 'skirt' | 'long_skirt' | 'sleeve' | 'coat' | 'ribbon' | 'hair';

function boneLeaf(path: string): string {
  return path.replace(/\\/g, '/').split('/').pop() || path;
}

function connectionModeLabel(mode: string, t: ReturnType<typeof useTranslation>['t']): string {
  if (mode === 'closed_surface') return t('workshop.autorig.modeClosedShort', '闭合圆筒');
  if (mode === 'open_surface') return t('workshop.autorig.modeOpenShort', '开叉布面');
  if (mode === 'chain') return t('workshop.autorig.modeChainShort', '独立飘带');
  return t('workshop.autorig.modeAutoShort', '自动');
}

function smoothnessLabel(p95: number, t: ReturnType<typeof useTranslation>['t']): { text: string; tone: 'success' | 'warning' | 'error' } {
  if (p95 <= 0.22) return { text: t('workshop.autorig.smoothGood', '平滑'), tone: 'success' };
  if (p95 <= 0.38) return { text: t('workshop.autorig.smoothFair', '一般'), tone: 'warning' };
  return { text: t('workshop.autorig.smoothSharp', '偏硬'), tone: 'error' };
}

export function WorkshopAutoRigPanel({
  packageDir,
  selectedPartId,
  info,
  detectResult,
  solution,
  previewOptions,
  boneInspectActive,
  inspectedBone,
  boneWeightSummary,
  forceGrabActive,
  quickMotionActive,
  quickMotionLoading,
  onDetectResult,
  onSolution,
  onPreviewOptions,
  onHighlightChange,
  onBoneInspectModeChange,
  onSelectInspectedBone,
  onToggleForceGrab,
  onPulseGust,
  onToggleQuickSprint,
  onApplied,
  onToast,
}: {
  packageDir: string;
  selectedPartId: string;
  info: WorkshopInspectResult | null;
  detectResult: AutoRigDetectResult | null;
  solution: AutoRigSolveResult | null;
  previewOptions: SkirtPreviewOptions;
  boneInspectActive: boolean;
  inspectedBone: string;
  boneWeightSummary: BoneWeightInspectSummary | null;
  forceGrabActive: boolean;
  quickMotionActive: boolean;
  quickMotionLoading: boolean;
  onDetectResult: (res: AutoRigDetectResult | null) => void;
  onSolution: (res: AutoRigSolveResult | null) => void;
  onPreviewOptions: (patch: Partial<SkirtPreviewOptions>) => void;
  onHighlightChange: (spec: AutoRigComponentHighlightSpec | null) => void;
  onBoneInspectModeChange: (active: boolean) => void;
  onSelectInspectedBone: (boneName: string) => void;
  onToggleForceGrab: () => void;
  onPulseGust: () => void;
  onToggleQuickSprint: () => void;
  onApplied: () => void;
  onToast: (msg: string, tone?: 'info' | 'success' | 'warning' | 'error') => void;
}) {
  const { t } = useTranslation();
  const navigate = useNavigate();

  const [garmentType, setGarmentType] = useState<GarmentKind>('skirt');
  const [engine, setEngine] = useState<'auto' | 'ai_skinning' | 'geometry'>('auto');
  const [aiRigStatus, setAiRigStatus] = useState<AiRiggingStatusResult | null>(null);
  const [partId, setPartId] = useState<string>(selectedPartId);
  const [selectedComps, setSelectedComps] = useState<number[]>([]);
  const [hoveredComp, setHoveredComp] = useState<number | null>(null);
  const [chainCount, setChainCount] = useState<number>(12);
  const [segments, setSegments] = useState<number>(3);
  const [connectionMode, setConnectionMode] = useState<string>('auto');
  const [smoothness, setSmoothness] = useState<number>(0.65);
  const [physicsStyle, setPhysicsStyle] = useState<string>('standard_skirt');
  const [colliderMarginMm, setColliderMarginMm] = useState<number>(10);
  const [waistHeight, setWaistHeight] = useState<number | null>(null);
  const [freeHeight, setFreeHeight] = useState<number | null>(null);
  const [stripLegWeights, setStripLegWeights] = useState<boolean>(true);
  const [allowNative, setAllowNative] = useState<boolean>(true);
  const [syncInnerLining, setSyncInnerLining] = useState<boolean>(true);
  const [advancedOpen, setAdvancedOpen] = useState<boolean>(false);
  const [busy, setBusy] = useState<'detect' | 'solve' | 'apply' | ''>('');
  const [solveProgress, setSolveProgress] = useState<{ percent: number; message: string; elapsedSec: number } | null>(null);
  const [audit, setAudit] = useState<string>('');
  const [solvedKey, setSolvedKey] = useState<string>('');
  const [boneQuery, setBoneQuery] = useState<string>('');

  const autoDetectedKeyRef = useRef<string>('');
  const detectSeqRef = useRef(0);

  // Load local AI model status once
  useEffect(() => {
    let alive = true;
    void call('deps.aiRigging.status', { probeHardware: true })
      .then((res) => {
        if (alive) setAiRigStatus(res);
      })
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, []);

  // Sync detectResult into local controls whenever detect completes or arrives from AI panel
  useEffect(() => {
    if (!detectResult) return;
    setPartId(detectResult.partId);
    setSelectedComps(detectResult.recommendedComponentIds ?? []);
    setWaistHeight(detectResult.suggestedWaistHeight);
    setFreeHeight(detectResult.suggestedFreeHeight);
    if (detectResult.recommendedChainCount) setChainCount(detectResult.recommendedChainCount);
    if (detectResult.recommendedSegments) setSegments(detectResult.recommendedSegments);
    if (detectResult.recommendedPhysicsStyle) setPhysicsStyle(detectResult.recommendedPhysicsStyle);
  }, [detectResult]);

  const runDetect = useCallback(
    async (overridePart?: string, overrideGarment?: GarmentKind, silent = false) => {
      if (!packageDir) return;
      const reqId = ++detectSeqRef.current;
      const targetGarment = overrideGarment ?? garmentType;
      const targetPart = overridePart !== undefined ? overridePart : partId;
      setBusy('detect');
      try {
        const res = await call('workshop.autorig.detect', {
          packageDir,
          partId: targetPart,
          garmentType: targetGarment,
          renderContactSheet: false,
        });
        if (reqId !== detectSeqRef.current) return;
        onDetectResult(res);
        setPartId(res.partId);
        setSelectedComps(res.recommendedComponentIds ?? []);
        setWaistHeight(res.suggestedWaistHeight);
        setFreeHeight(res.suggestedFreeHeight);
        if (res.recommendedChainCount) setChainCount(res.recommendedChainCount);
        if (res.recommendedSegments) setSegments(res.recommendedSegments);
        if (res.recommendedPhysicsStyle) setPhysicsStyle(res.recommendedPhysicsStyle);
        if (!silent) {
          onToast(
            t('workshop.autorig.detected', '已识别 {{part}}（推荐 {{count}} 个片区）', {
              part: res.partId,
              count: res.recommendedComponentIds.length,
            }),
            'info',
          );
        }
      } catch (err) {
        if (!silent) onToast(String(err), 'error');
      } finally {
        if (reqId === detectSeqRef.current) setBusy('');
      }
    },
    [packageDir, garmentType, partId, onDetectResult, onToast, t],
  );

  // Auto-detect when entering cloth mode or when user clicks a different non-base part in 3D
  useEffect(() => {
    if (!packageDir || boneInspectActive) return;
    const isModPart =
      selectedPartId &&
      !selectedPartId.startsWith('base_') &&
      (info?.parts?.some((p) => p.id === selectedPartId && !p.isOfficialBase) ?? true);
    const desiredPart = isModPart ? selectedPartId : '';
    const key = `${packageDir}|${desiredPart}|${garmentType}`;
    if (autoDetectedKeyRef.current === key) return;
    if (
      detectResult &&
      detectResult.packageDir === packageDir &&
      (!desiredPart || detectResult.partId === desiredPart) &&
      detectResult.garmentType === garmentType
    ) {
      autoDetectedKeyRef.current = key;
      return;
    }
    autoDetectedKeyRef.current = key;
    void runDetect(desiredPart, garmentType, true);
  }, [packageDir, selectedPartId, garmentType, boneInspectActive, detectResult, info?.parts, runDetect]);

  // Push live 3D connected-component highlight & live waist/free height rings
  useEffect(() => {
    if (boneInspectActive || !detectResult) {
      onHighlightChange(null);
      return;
    }
    onHighlightChange({
      partId: detectResult.partId,
      vertexComponentIds: detectResult.vertexComponentIds ?? [],
      selectedIds: selectedComps,
      hoveredId: hoveredComp,
      axisCenter: detectResult.axisCenter,
      ringRadius: detectResult.ringRadius,
      upAxis: detectResult.upAxis,
      waistHeight,
      freeHeight,
      showHeightRings: previewOptions.showHeightRings,
    });
  }, [
    boneInspectActive,
    detectResult,
    selectedComps,
    hoveredComp,
    waistHeight,
    freeHeight,
    previewOptions.showHeightRings,
    onHighlightChange,
  ]);

  // Clear highlight on unmount
  useEffect(() => {
    return () => onHighlightChange(null);
  }, [onHighlightChange]);

  const paramsFingerprint = useMemo(
    () =>
      JSON.stringify([
        partId || detectResult?.partId || '',
        [...selectedComps].sort((a, b) => a - b),
        garmentType,
        engine,
        chainCount,
        segments,
        connectionMode,
        physicsStyle,
        smoothness,
        colliderMarginMm,
        waistHeight !== null ? Number(waistHeight.toFixed(4)) : null,
        freeHeight !== null ? Number(freeHeight.toFixed(4)) : null,
        stripLegWeights,
        syncInnerLining,
      ]),
    [
      partId,
      detectResult?.partId,
      selectedComps,
      garmentType,
      engine,
      chainCount,
      segments,
      connectionMode,
      physicsStyle,
      smoothness,
      colliderMarginMm,
      waistHeight,
      freeHeight,
      stripLegWeights,
      syncInnerLining,
    ],
  );

  const isPreviewStale = Boolean(solution && solvedKey && solvedKey !== paramsFingerprint);

  // Live backend progress + elapsed seconds while solving
  useEffect(() => {
    if (busy !== 'solve') {
      setSolveProgress(null);
      return;
    }
    const startedAt = Date.now();
    setSolveProgress({
      percent: 4,
      message: t('workshop.rig.solving', '正在计算骨链与权重...'),
      elapsedSec: 0,
    });
    const normPkg = packageDir.replace(/\\/g, '/').replace(/\/+$/, '').toLowerCase();
    const unsub = onNotification('workshop.autorig.progress', (raw) => {
      const ev = raw as { packageDir?: string; percent?: number; message?: string } | null;
      if (!ev) return;
      if (ev.packageDir) {
        const evPkg = ev.packageDir.replace(/\\/g, '/').replace(/\/+$/, '').toLowerCase();
        if (evPkg !== normPkg) return;
      }
      setSolveProgress((prev) => ({
        percent: typeof ev.percent === 'number' ? Math.max(prev?.percent ?? 0, Math.min(100, ev.percent)) : (prev?.percent ?? 10),
        message: ev.message || prev?.message || t('workshop.rig.solving', '正在计算骨链与权重...'),
        elapsedSec: Math.floor((Date.now() - startedAt) / 1000),
      }));
    });
    const timer = window.setInterval(() => {
      setSolveProgress((prev) =>
        prev ? { ...prev, elapsedSec: Math.floor((Date.now() - startedAt) / 1000) } : prev,
      );
    }, 1000);
    return () => {
      unsub();
      window.clearInterval(timer);
    };
  }, [busy, packageDir, t]);

  const handleSolve = async () => {
    if (!packageDir) return;
    setBusy('solve');
    setAudit('');
    const snapshotKey = paramsFingerprint;
    try {
      const res = await call('workshop.autorig.solve', {
        packageDir,
        partId: partId || detectResult?.partId || '',
        componentIds: selectedComps.length ? selectedComps : undefined,
        garmentType,
        engine,
        aiModelId: 'unirig-skin-v1',
        allowGeoFallback: true,
        chainCount,
        segments,
        connectionMode,
        waistHeight: waistHeight ?? undefined,
        freeHeight: freeHeight ?? undefined,
        smoothness,
        stripLegWeights,
        syncInnerLining,
        physicsStyle,
        colliderMargin: colliderMarginMm / 1000,
        includePelvisCollider: true,
      });
      onSolution(res);
      setSolvedKey(snapshotKey);
      if (res.engineNote) {
        onToast(res.engineNote, 'warning');
      } else {
        onToast(
          t('workshop.autorig.solved', '预览已生成：{{bones}} 根骨链 · 耗时 {{ms}}ms', {
            bones: res.rig.bones.length,
            ms: Math.round(res.elapsedMs),
          }),
          res.evaluation.grade === 'pass' ? 'success' : 'warning',
        );
      }
    } catch (err) {
      onToast(String(err), 'error');
    } finally {
      setBusy('');
    }
  };

  const handleApply = async () => {
    if (!solution?.solutionPath) return;
    setBusy('apply');
    try {
      const { auditCloth } = await import('./clothAudit');
      let current = solution;
      setAudit('');
      for (let attempt = 0; attempt < 3; attempt++) {
        const solutionPath = current.solutionPath;
        const staged = await call('workshop.autorig.apply', { solutionPath, stageOnly: true });
        const motion = await auditCloth(current.packageDir, staged.targetDir);
        const res = await call('workshop.autorig.apply', {
          solutionPath,
          candidateId: staged.candidateId,
          motion,
        });
        if (res.ok) {
          onToast(t('workshop.autorig.applied', '已自动备份并写回 Mod'), 'success');
          onApplied();
          return;
        }
        const details = res.motion?.reasons.join('\n') ?? '';
        const retry = current.retryParams ?? solution.retryParams;
        const hasOuter = current.layers.some((l) => l.role === 'outer' && l.affectedVertices > 0);
        if (!retry || attempt === 2 || (attempt === 1 && !(allowNative && hasOuter))) {
          setAudit(`${t('workshop.autorig.rejected', '动作验收未通过，原包未修改。')}\n${details}`);
          onToast(t('workshop.autorig.rejected', '动作验收未通过，原包未修改。'), 'warning');
          return;
        }
        setAudit(
          `${t(
            attempt === 1 ? 'workshop.autorig.nativeRetry' : 'workshop.autorig.retry',
            attempt === 1
              ? '正在保留原裙骨，改由新骨链带动外层下摆。'
              : '首次验收未通过，正在降低改动幅度并重试。',
          )}\n${details}`,
        );
        current = await call('workshop.autorig.solve', {
          ...retry,
          preserveNative: attempt === 1,
        });
        onSolution(current);
      }
    } catch (err) {
      const raw = String(err);
      const firstLine = raw.split(/\r?\n/)[0]?.slice(0, 180) || raw.slice(0, 180);
      setAudit(`${t('workshop.autorig.applyFailed', '写回或编包失败，原包未修改。')}\n${raw}`);
      onToast(firstLine, 'error');
    } finally {
      setBusy('');
    }
  };

  const toggleComp = (cid: number) => {
    setSelectedComps((prev) =>
      prev.includes(cid) ? prev.filter((x) => x !== cid) : [...prev, cid],
    );
  };

  const handleGarmentChange = (next: GarmentKind) => {
    setGarmentType(next);
    autoDetectedKeyRef.current = `${packageDir}|${partId}|${next}`;
    void runDetect(partId, next, true);
  };

  const readyUnirig =
    Boolean(aiRigStatus?.runtime?.installed) &&
    (aiRigStatus?.models ?? []).some((m) => m.installed && m.id === 'unirig-skin-v1');
  const gpuName = aiRigStatus?.hardware?.gpus?.[0]?.name || '';
  const hasGpu = Boolean(
    aiRigStatus?.hardware?.hasNvidia || aiRigStatus?.hardware?.directmlCandidate,
  );

  const heightMin = detectResult?.heightBounds?.[0] ?? 0.2;
  const heightMax = detectResult?.heightBounds?.[1] ?? 1.4;
  const ev = solution?.evaluation;
  const smoothInfo = ev ? smoothnessLabel(ev.weightSmoothnessP95Delta, t) : null;

  // Quick-jump landmark bones for Skeleton Weight Inspector
  const quickBones = useMemo(() => {
    const lm = info?.boneLandmarks;
    const out: Array<{ label: string; bone: string }> = [];
    const push = (label: string, bone?: string | null) => {
      if (bone && !out.some((x) => x.bone === bone)) out.push({ label, bone });
    };
    push(t('workshop.rig.lmThighL', '左大腿'), lm?.thighL);
    push(t('workshop.rig.lmThighR', '右大腿'), lm?.thighR);
    push(t('workshop.rig.lmPelvis', '骨盆'), lm?.pelvis);
    push(t('workshop.rig.lmSpine', '上身脊柱'), lm?.spine2);
    push(t('workshop.rig.lmCalfL', '左小腿'), lm?.calfL);
    push(t('workshop.rig.lmCalfR', '右小腿'), lm?.calfR);
    for (const sb of (lm?.skirt ?? []).slice(0, 3)) {
      push(boneLeaf(sb), sb);
    }
    return out;
  }, [info?.boneLandmarks, t]);

  const partLabelOf = useCallback(
    (scenePartName: string): string => {
      const norm = normalizeScenePartKey(scenePartName);
      const match = info?.parts?.find(
        (p) =>
          p.sceneName === scenePartName ||
          p.id === scenePartName ||
          normalizeScenePartKey(p.id) === norm,
      );
      return match?.displayLabel || match?.id || scenePartName;
    },
    [info?.parts],
  );

  const filteredBones = useMemo(() => {
    const list = info?.bones ?? [];
    const q = boneQuery.trim().toLowerCase();
    if (!q) return list.slice(0, 60);
    return list.filter((b) => b.toLowerCase().includes(q)).slice(0, 60);
  }, [info?.bones, boneQuery]);

  const garmentChoices: ReadonlyArray<{ id: GarmentKind; label: string }> = [
    { id: 'skirt', label: t('workshop.rig.garmentSkirt', '短裙 / 百褶') },
    { id: 'long_skirt', label: t('workshop.rig.garmentLongSkirt', '长裙 / 礼服') },
    { id: 'sleeve', label: t('workshop.rig.garmentSleeve', '宽袖 / 振袖') },
    { id: 'coat', label: t('workshop.rig.garmentCoat', '大衣 / 披风') },
    { id: 'ribbon', label: t('workshop.rig.garmentRibbon', '飘带 / 丝带') },
    { id: 'hair', label: t('workshop.rig.garmentHair', '长发 / 马尾') },
  ];

  const styleChoices: ReadonlyArray<{ id: string; label: string }> = [
    { id: 'sheer_pleated', label: t('workshop.rig.styleSheerShort', '轻盈纱裙') },
    { id: 'standard_skirt', label: t('workshop.rig.styleStandardShort', '日常裙摆') },
    { id: 'long_gown', label: t('workshop.rig.styleLongShort', '垂坠长裙') },
    { id: 'wide_sleeve', label: t('workshop.rig.styleSleeveShort', '宽袖飘逸') },
    { id: 'structured_gown', label: t('workshop.rig.styleGownShort', '挺括厚布') },
  ];

  return (
    <div className="ws-rig-root">
      {/* Top Sub-Mode Segmented Control */}
      <div className="ws-rig-seg" role="tablist">
        <button
          type="button"
          role="tab"
          aria-selected={!boneInspectActive}
          className="ws-rig-seg-btn"
          data-active={!boneInspectActive ? '1' : undefined}
          onClick={() => onBoneInspectModeChange(false)}
        >
          {t('workshop.rig.modeCloth', '布料加骨与权重')}
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={boneInspectActive}
          className="ws-rig-seg-btn"
          data-active={boneInspectActive ? '1' : undefined}
          onClick={() => onBoneInspectModeChange(true)}
        >
          <BoneIcon size={12} />
          <span>{t('workshop.rig.modeInspect', '骨骼权重检视')}</span>
        </button>
      </div>

      {/* MODE B: SKELETON WEIGHT INSPECTOR */}
      {boneInspectActive ? (
        <div className="ws-rig-body">
          <div className="ws-rig-section">
            <div className="ws-rig-section-head">
              <strong className="ws-rig-heading">
                {t('workshop.rig.inspectTitle', '点选骨骼查看权重热力图')}
              </strong>
              <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
                <button
                  type="button"
                  className="ws-rig-layer-pill"
                  data-active={forceGrabActive ? '1' : undefined}
                  onClick={onToggleForceGrab}
                  title={t('workshop.rig.dragTestTip', '开启后在 3D 视口左键按住布料或部位拖动，即可施加拉力并观察松手回弹')}
                >
                  <HandDragIcon size={11} />
                  <span>{t('workshop.rig.dragTestShort', '拖拽拉扯')}</span>
                </button>
                {inspectedBone ? (
                  <Button
                    size="small"
                    appearance="subtle"
                    onClick={() => onSelectInspectedBone('')}
                  >
                    {t('common.clear', '清除')}
                  </Button>
                ) : null}
              </div>
            </div>
            <Text size={100} style={{ color: 'var(--studio-text-muted)' }}>
              {t(
                'workshop.rig.inspectHint',
                '直接点击 3D 视口中的任意骨骼，或点下方常用骨骼，即可高亮该骨骼影响的所有顶点（排查裙摆绑腿）。',
              )}
            </Text>

            {quickBones.length > 0 ? (
              <div className="ws-rig-chip-wrap">
                {quickBones.map((qb) => {
                  const active =
                    inspectedBone &&
                    boneLeaf(inspectedBone).toLowerCase() === boneLeaf(qb.bone).toLowerCase();
                  return (
                    <button
                      key={qb.bone}
                      type="button"
                      className="ws-rig-chip"
                      data-active={active ? '1' : undefined}
                      onClick={() => onSelectInspectedBone(qb.bone)}
                      title={qb.bone}
                    >
                      {qb.label}
                    </button>
                  );
                })}
              </div>
            ) : null}

            {/* Weight Ramp Legend */}
            <div className="ws-rig-ramp-legend">
              <span className="ws-rig-ramp-bar" />
              <div className="ws-rig-ramp-labels">
                <span>0%</span>
                <span>25%</span>
                <span>55%</span>
                <span>80%</span>
                <span>100%</span>
              </div>
            </div>
          </div>

          {/* Active Inspected Bone Breakdown */}
          {inspectedBone ? (
            <div className="ws-rig-section">
              <div className="ws-rig-section-head">
                <strong className="ws-rig-heading" title={inspectedBone}>
                  {boneLeaf(inspectedBone)}
                </strong>
                <StatusPill
                  tone={
                    boneWeightSummary && boneWeightSummary.totalAffectedVertices > 0
                      ? 'info'
                      : 'neutral'
                  }
                >
                  {boneWeightSummary
                    ? t('workshop.rig.inspectVertCount', '{{count}} 顶点', {
                        count: boneWeightSummary.totalAffectedVertices,
                      })
                    : t('workshop.rig.inspectZero', '无绑定顶点')}
                </StatusPill>
              </div>

              {boneWeightSummary && boneWeightSummary.parts.length > 0 ? (
                <div className="ws-rig-part-stats">
                  {boneWeightSummary.parts.map((ps) => {
                    const pct = Math.round((ps.affectedVertices / Math.max(ps.totalVertices, 1)) * 100);
                    const friendlyName = partLabelOf(ps.partName);
                    return (
                      <div key={ps.partName} className="ws-rig-part-stat-row">
                        <div className="ws-rig-part-stat-top">
                          <span className="ws-rig-part-stat-name" title={ps.partName}>
                            {friendlyName}
                          </span>
                          <span className="ws-rig-num">
                            {ps.affectedVertices}v · {t('workshop.rig.maxW', '最高')} {Math.round(ps.maxWeight * 100)}%
                          </span>
                        </div>
                        <div className="ws-rig-bar-track">
                          <div className="ws-rig-bar-fill" style={{ width: `${Math.max(4, pct)}%` }} />
                        </div>
                      </div>
                    );
                  })}
                </div>
              ) : (
                <Text size={100} style={{ color: 'var(--studio-text-muted)' }}>
                  {t(
                    'workshop.rig.inspectEmptyBone',
                    '当前可见网格中没有顶点绑定到该骨骼，可点选其他骨骼查看。',
                  )}
                </Text>
              )}
            </div>
          ) : null}

          {/* Searchable Full Skeleton Bone List */}
          <div className="ws-rig-section">
            <Input
              size="small"
              value={boneQuery}
              placeholder={t('workshop.rig.searchBone', '搜索骨骼名称（如 Thigh / Skirt / Hair）...')}
              onChange={(_e, d) => setBoneQuery(d.value)}
            />
            <div className="ws-rig-bone-list">
              {filteredBones.map((b) => {
                const leaf = boneLeaf(b);
                const active =
                  inspectedBone &&
                  boneLeaf(inspectedBone).toLowerCase() === leaf.toLowerCase();
                return (
                  <button
                    key={b}
                    type="button"
                    className="ws-rig-bone-row"
                    data-active={active ? '1' : undefined}
                    onClick={() => onSelectInspectedBone(b)}
                    title={b}
                  >
                    <span>{leaf}</span>
                  </button>
                );
              })}
            </div>
          </div>
        </div>
      ) : (
        /* MODE A: CLOTH AUTO-RIG & WEIGHTING */
        <div className="ws-rig-body">
          {/* Section 1: Target Garment & Interactive 3D Component Selection */}
          <div className="ws-rig-section">
            <div className="ws-rig-section-head">
              <strong className="ws-rig-heading">
                {t('workshop.rig.secTarget', '目标部位与片区')}
              </strong>
              <Button
                size="small"
                appearance="subtle"
                icon={busy === 'detect' ? <Spinner size="extra-tiny" /> : <RefreshIcon size={12} />}
                disabled={Boolean(busy) || !packageDir}
                onClick={() => void runDetect(partId, garmentType, false)}
              >
                {t('workshop.rig.redetect', '重新识别')}
              </Button>
            </div>

            <div className="ws-rig-chip-grid">
              {garmentChoices.map((g) => (
                <button
                  key={g.id}
                  type="button"
                  className="ws-rig-chip"
                  data-active={garmentType === g.id ? '1' : undefined}
                  disabled={Boolean(busy)}
                  onClick={() => handleGarmentChange(g.id)}
                >
                  {g.label}
                </button>
              ))}
            </div>

            {detectResult?.partCandidates?.length ? (
              <div className="ws-rig-part-row">
                <div style={{ flex: 1, minWidth: 0 }}>
                  <StudioSelect
                    value={partId}
                    onChange={(v) => {
                      setPartId(v);
                      autoDetectedKeyRef.current = `${packageDir}|${v}|${garmentType}`;
                      void runDetect(v, garmentType, true);
                    }}
                    options={detectResult.partCandidates.map((p) => ({
                      value: p.partId,
                      label: `${p.partId} (${p.vertices.toLocaleString()}v)`,
                    }))}
                  />
                </div>
                {typeof detectResult.partLegWeightShare === 'number' &&
                detectResult.partLegWeightShare >= 0.15 ? (
                  <StatusPill tone="warning">
                    {t('workshop.rig.legBoundBadge', '绑腿 {{pct}}%', {
                      pct: Math.round(detectResult.partLegWeightShare * 100),
                    })}
                  </StatusPill>
                ) : detectResult.rigStatus === 'native_cloth_ok' ? (
                  <StatusPill tone="info">
                    {t('workshop.rig.nativeClothBadge', '已有原生裙骨')}
                  </StatusPill>
                ) : null}
              </div>
            ) : busy === 'detect' ? (
              <div className="ws-rig-loading-row">
                <Spinner size="extra-tiny" />
                <Text size={100} style={{ color: 'var(--studio-text-muted)' }}>
                  {t('workshop.rig.detecting', '正在分析网格连通片与原始权重...')}
                </Text>
              </div>
            ) : null}

            {/* Interactive Connected Components List with Live 3D Hover/Select Highlight */}
            {detectResult?.components?.length ? (
              <div className="ws-rig-comp-block">
                <div className="ws-rig-comp-head">
                  <span className="ws-field-label">
                    {t('workshop.rig.compCount', '网格片区（已选 {{sel}} 个 · 悬停高亮 3D）', {
                      sel: selectedComps.length,
                    })}
                  </span>
                  <div className="ws-rig-micro-actions">
                    <button
                      type="button"
                      className="ws-rig-link-btn"
                      onClick={() => setSelectedComps(detectResult.recommendedComponentIds ?? [])}
                    >
                      {t('workshop.rig.pickRecommended', '选推荐')}
                    </button>
                    <button
                      type="button"
                      className="ws-rig-link-btn"
                      onClick={() => setSelectedComps([])}
                    >
                      {t('common.clear', '清空')}
                    </button>
                  </div>
                </div>
                <div className="ws-rig-comp-list" onMouseLeave={() => setHoveredComp(null)}>
                  {detectResult.components.slice(0, 14).map((c) => {
                    const checked = selectedComps.includes(c.id);
                    const hovered = hoveredComp === c.id;
                    return (
                      <div
                        key={c.id}
                        className="ws-rig-comp-row"
                        data-checked={checked ? '1' : undefined}
                        data-hovered={hovered ? '1' : undefined}
                        onMouseEnter={() => setHoveredComp(c.id)}
                      >
                        <Checkbox
                          checked={checked}
                          onChange={() => toggleComp(c.id)}
                          label={t('workshop.rig.compLabel', '片区 #{{id}} · {{v}} 顶点', {
                            id: c.id + 1,
                            v: c.weldedVertices,
                          })}
                        />
                        <div className="ws-rig-comp-tags">
                          {c.isInnerLining ? (
                            <StatusPill tone="neutral">{t('workshop.rig.innerTag', '内衬')}</StatusPill>
                          ) : null}
                          {c.legWeightShare >= 0.2 ? (
                            <StatusPill tone="warning">
                              {t('workshop.autorig.legBound', '绑腿')} {Math.round(c.legWeightShare * 100)}%
                            </StatusPill>
                          ) : (
                            <StatusPill tone="neutral">
                              {connectionModeLabel(c.suggestedConnectionMode, t)}
                            </StatusPill>
                          )}
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>
            ) : null}
          </div>

          {/* Section 2: Feel Preset & Live Waist/Hem Height Rings */}
          <div className="ws-rig-section">
            <div className="ws-rig-section-head">
              <strong className="ws-rig-heading">
                {t('workshop.rig.secStyle', '摆动手感与腰线范围')}
              </strong>
              {readyUnirig ? (
                <StatusPill tone="success">
                  {t('workshop.rig.aiActiveShort', 'UniRig GPU')}
                </StatusPill>
              ) : (
                <StatusPill tone="neutral">
                  {t('workshop.rig.geoActiveShort', '几何引擎')}
                </StatusPill>
              )}
            </div>

            <div className="ws-rig-chip-wrap">
              {styleChoices.map((st) => (
                <button
                  key={st.id}
                  type="button"
                  className="ws-rig-chip"
                  data-active={physicsStyle === st.id ? '1' : undefined}
                  onClick={() => setPhysicsStyle(st.id)}
                >
                  {st.label}
                </button>
              ))}
            </div>

            {/* Live Waist & Free Hem Height Sliders (syncs 3D yellow/green rings at 60fps) */}
            {waistHeight !== null && freeHeight !== null ? (
              <div className="ws-rig-heights">
                <div className="ws-slider-block">
                  <div className="ws-field-row">
                    <span className="ws-rig-ring-label">
                      <span className="ws-rig-dot ws-rig-dot-amber" />
                      {t('workshop.rig.waistHeight', '腰线固定高度')}
                    </span>
                    <code className="ws-num-tag">{waistHeight.toFixed(3)} m</code>
                  </div>
                  <Slider
                    size="small"
                    min={heightMin}
                    max={heightMax}
                    step={0.005}
                    value={waistHeight}
                    onChange={(_e, d) => {
                      const nextW = d.value;
                      setWaistHeight(nextW);
                      if (freeHeight > nextW - 0.02) {
                        setFreeHeight(Math.max(heightMin, nextW - 0.02));
                      }
                    }}
                  />
                </div>
                <div className="ws-slider-block">
                  <div className="ws-field-row">
                    <span className="ws-rig-ring-label">
                      <span className="ws-rig-dot ws-rig-dot-emerald" />
                      {t('workshop.rig.freeHeight', '自由下摆起始线')}
                    </span>
                    <code className="ws-num-tag">{freeHeight.toFixed(3)} m</code>
                  </div>
                  <Slider
                    size="small"
                    min={heightMin}
                    max={heightMax}
                    step={0.005}
                    value={freeHeight}
                    onChange={(_e, d) => {
                      const nextF = Math.min(d.value, waistHeight - 0.015);
                      setFreeHeight(nextF);
                    }}
                  />
                </div>
              </div>
            ) : null}

            {/* Subtle GPU acceleration prompt when GPU present but UniRig not installed */}
            {!readyUnirig && hasGpu ? (
              <div className="ws-rig-gpu-hint">
                <Text size={100} style={{ color: 'var(--studio-text-muted)', flex: 1 }}>
                  {t(
                    'workshop.rig.gpuHintShort',
                    '检测到 {{gpu}}，安装 UniRig 后可启用本地 GPU 神经蒙皮。',
                    { gpu: gpuName || aiRigStatus?.hardware?.recommendedBackend?.toUpperCase() || 'GPU' },
                  )}
                </Text>
                <button
                  type="button"
                  className="ws-rig-link-btn"
                  onClick={() => void navigate({ to: '/deps', search: { tab: 'models' } as never })}
                >
                  {t('workshop.rig.installUnirig', '去安装 →')}
                </button>
              </div>
            ) : null}

            {/* Collapsible Advanced Parameters */}
            <div className="ws-rig-disclosure">
              <button
                type="button"
                className="ws-rig-disclosure-trigger"
                aria-expanded={advancedOpen}
                onClick={() => setAdvancedOpen((v) => !v)}
              >
                <span>{t('workshop.rig.advancedToggle', '高级参数（骨链密度 / 平滑度 / 碰撞余量）')}</span>
                <span className="ws-rig-chevron" data-open={advancedOpen ? '1' : undefined}>
                  ▾
                </span>
              </button>

              {advancedOpen ? (
                <div className="ws-rig-advanced-body">
                  <div className="ws-two-col">
                    <div>
                      <span className="ws-field-label">{t('workshop.autorig.engine', '权重引擎')}</span>
                      <StudioSelect
                        value={engine}
                        onChange={(v) => setEngine(v as 'auto' | 'ai_skinning' | 'geometry')}
                        options={[
                          { value: 'auto', label: t('workshop.autorig.engineAuto', '自动优选（有本地 AI 优先用 GPU）') },
                          { value: 'ai_skinning', label: t('workshop.autorig.engineAiSkin', '本地 UniRig AI 权重') },
                          { value: 'geometry', label: t('workshop.autorig.engineGeo', '内置几何扩散（纯 CPU）') },
                        ]}
                      />
                    </div>
                    <div>
                      <span className="ws-field-label">{t('workshop.autorig.connectionMode', '布面结构')}</span>
                      <StudioSelect
                        value={connectionMode}
                        onChange={setConnectionMode}
                        options={[
                          { value: 'auto', label: t('workshop.autorig.modeAuto', '自动判别') },
                          { value: 'closed_surface', label: t('workshop.autorig.modeClosed', '闭合圆筒裙') },
                          { value: 'open_surface', label: t('workshop.autorig.modeOpen', '开叉 / 前后摆') },
                          { value: 'chain', label: t('workshop.autorig.modeChain', '独立飘带骨链') },
                        ]}
                      />
                    </div>
                  </div>

                  <div className="ws-two-col">
                    <div className="ws-slider-block">
                      <div className="ws-field-row">
                        <span className="ws-field-label">{t('workshop.autorig.chains', '周向骨链数')}</span>
                        <code className="ws-num-tag">{chainCount}</code>
                      </div>
                      <Slider size="small" min={2} max={16} step={2} value={chainCount} onChange={(_e, d) => setChainCount(d.value)} />
                    </div>
                    <div className="ws-slider-block">
                      <div className="ws-field-row">
                        <span className="ws-field-label">{t('workshop.autorig.segments', '每链节数')}</span>
                        <code className="ws-num-tag">{segments}</code>
                      </div>
                      <Slider size="small" min={2} max={6} step={1} value={segments} onChange={(_e, d) => setSegments(d.value)} />
                    </div>
                  </div>

                  <div className="ws-two-col">
                    <div className="ws-slider-block">
                      <div className="ws-field-row">
                        <span className="ws-field-label">{t('workshop.autorig.smoothness', '权重平滑度')}</span>
                        <code className="ws-num-tag">{smoothness.toFixed(2)}</code>
                      </div>
                      <Slider size="small" min={0.15} max={0.95} step={0.05} value={smoothness} onChange={(_e, d) => setSmoothness(d.value)} />
                    </div>
                    <div className="ws-slider-block">
                      <div className="ws-field-row">
                        <span className="ws-field-label">{t('workshop.autorig.colliderMargin', '防穿模胶囊余量')}</span>
                        <code className="ws-num-tag">+{colliderMarginMm}mm</code>
                      </div>
                      <Slider size="small" min={0} max={24} step={1} value={colliderMarginMm} onChange={(_e, d) => setColliderMarginMm(d.value)} />
                    </div>
                  </div>

                  <div className="ws-rig-switches">
                    <div className="ws-field-row">
                      <span className="ws-field-label">{t('workshop.autorig.stripLeg', '清除大腿骨权重')}</span>
                      <Switch checked={stripLegWeights} onChange={(_e, d) => setStripLegWeights(d.checked)} />
                    </div>
                    <div className="ws-field-row">
                      <span className="ws-field-label">{t('workshop.autorig.syncInner', '同步内衬双面壳')}</span>
                      <Switch checked={syncInnerLining} onChange={(_e, d) => setSyncInnerLining(d.checked)} />
                    </div>
                    <Checkbox
                      checked={allowNative}
                      onChange={(_, d) => setAllowNative(Boolean(d.checked))}
                      label={t('workshop.autorig.allowNative', '穿插或拉伸加重时，允许保留原裙骨和部分腿骨权重')}
                    />
                  </div>
                </div>
              ) : null}
            </div>
          </div>

          {/* Section 3: Live Preview, Scorecard & Apply */}
          <div className="ws-rig-section">
            {isPreviewStale ? (
              <div className="ws-rig-stale-banner" role="status">
                <span>{t('workshop.rig.previewStale', '参数或片区已改动，请更新预览后再写回。')}</span>
              </div>
            ) : null}

            {busy === 'solve' && solveProgress ? (
              <div className="ws-rig-progress-box" role="status" aria-live="polite">
                <div className="ws-rig-progress-head">
                  <span className="ws-rig-progress-msg" title={solveProgress.message}>
                    {solveProgress.message}
                  </span>
                  <span className="ws-rig-num">
                    {solveProgress.percent}% · {solveProgress.elapsedSec}s
                  </span>
                </div>
                <div className="ws-rig-bar-track">
                  <div
                    className="ws-rig-bar-fill ws-rig-bar-animated"
                    style={{ width: `${Math.max(4, solveProgress.percent)}%` }}
                  />
                </div>
              </div>
            ) : null}

            {!solution || isPreviewStale ? (
              <Button
                size="medium"
                appearance="primary"
                style={{ width: '100%' }}
                disabled={Boolean(busy) || !packageDir || selectedComps.length === 0}
                onClick={() => void handleSolve()}
              >
                {busy === 'solve' ? (
                  <>
                    <Spinner size="extra-tiny" /> {t('workshop.rig.solving', '正在计算骨链与权重...')}
                  </>
                ) : solution ? (
                  t('workshop.rig.updatePreview', '更新 3D 预览')
                ) : (
                  t('workshop.rig.generatePreview', '生成 3D 权重预览')
                )}
              </Button>
            ) : null}

            {solution && ev ? (
              <div className="ws-rig-result-stack">
                <div className="ws-rig-section-head">
                  <strong className="ws-rig-heading">
                    {t('workshop.rig.secResult', '体检结果与 3D 图层')}
                  </strong>
                  <StatusPill
                    tone={
                      ev.grade === 'pass' ? 'success' : ev.grade === 'warn' ? 'warning' : 'error'
                    }
                  >
                    {ev.grade === 'pass'
                      ? t('workshop.rig.gradePass', '体检通过')
                      : ev.grade === 'warn'
                        ? t('workshop.rig.gradeWarn', '可微调')
                        : t('workshop.rig.gradeFail', '需调整')}
                  </StatusPill>
                </div>

                <div className="ws-rig-metrics">
                  <div className="ws-rig-metric-cell">
                    <span className="ws-rig-metric-lbl">{t('workshop.rig.metricLegPlain', '残余绑腿')}</span>
                    <strong className="ws-rig-num">{(ev.residualLegWeightMean * 100).toFixed(1)}%</strong>
                  </div>
                  <div className="ws-rig-metric-cell" title={`P95 = ${ev.weightSmoothnessP95Delta.toFixed(2)}`}>
                    <span className="ws-rig-metric-lbl">{t('workshop.rig.metricSmoothPlain', '过渡平滑')}</span>
                    <strong className="ws-rig-num">{smoothInfo?.text}</strong>
                  </div>
                  <div className="ws-rig-metric-cell">
                    <span className="ws-rig-metric-lbl">{t('workshop.rig.metricPenPlain', '跨步穿模')}</span>
                    <strong className="ws-rig-num">{ev.runningSimulation.maxPenetrationMm.toFixed(1)} mm</strong>
                  </div>
                </div>

                {/* Live 3D Physics & Motion Interactive Test Strip */}
                <div className="ws-rig-sim-card">
                  <div className="ws-rig-sim-head">
                    <span className="ws-field-label">
                      {t('workshop.rig.liveTestTitle', '实景物理试演（无需写回即刻变形）')}
                    </span>
                  </div>
                  <div className="ws-rig-sim-grid">
                    <button
                      type="button"
                      className="ws-rig-sim-btn"
                      data-active={forceGrabActive ? '1' : undefined}
                      onClick={onToggleForceGrab}
                      title={t('workshop.rig.dragTestTip', '开启后在 3D 视口左键按住布料或部位拖动，即可施加拉力并观察松手回弹')}
                    >
                      <HandDragIcon size={12} />
                      <span>{t('workshop.rig.dragTest', '鼠标拨动施力')}</span>
                    </button>
                    <button
                      type="button"
                      className="ws-rig-sim-btn"
                      data-active={previewOptions.simulatePhysics ? '1' : undefined}
                      onClick={() => onPreviewOptions({ simulatePhysics: !previewOptions.simulatePhysics })}
                    >
                      <span>{t('workshop.autorig.visSim', '微风摆动')}</span>
                    </button>
                    <button
                      type="button"
                      className="ws-rig-sim-btn"
                      onClick={onPulseGust}
                      title={t('workshop.rig.gustTip', '向整圈布料施加一阵瞬时侧风脉冲，检查回弹与穿模')}
                    >
                      <span>{t('workshop.rig.gustPulse', '阵风脉冲')}</span>
                    </button>
                    <button
                      type="button"
                      className="ws-rig-sim-btn"
                      data-active={quickMotionActive ? '1' : undefined}
                      disabled={quickMotionLoading}
                      onClick={onToggleQuickSprint}
                    >
                      {quickMotionLoading ? (
                        <Spinner size="extra-tiny" />
                      ) : (
                        <MotionIcon size={12} />
                      )}
                      <span>
                        {quickMotionActive
                          ? t('workshop.rig.stopSprint', '停止动作')
                          : t('workshop.rig.quickSprint', '小跑验收')}
                      </span>
                    </button>
                  </div>
                  {forceGrabActive ? (
                    <div className="ws-rig-grab-tip">
                      {t('workshop.rig.dragActiveHint', '左键按住 3D 裙摆/布料拖动即可施加拉力，松手按物理参数回弹；右键仍可旋转视角。')}
                    </div>
                  ) : null}
                </div>

                {/* 3D Overlay Layer Toggles */}
                <div className="ws-rig-chip-wrap">
                  {(
                    [
                      ['showHeatmap', t('workshop.autorig.visHeatmap', '权重热力图')],
                      ['showBones', t('workshop.autorig.visBones', '骨链')],
                      ['showHeightRings', t('workshop.autorig.visRings', '腰线环')],
                      ['showColliders', t('workshop.autorig.visColliders', '防穿模胶囊')],
                    ] as const
                  ).map(([key, label]) => (
                    <button
                      key={key}
                      type="button"
                      className="ws-rig-layer-pill"
                      data-active={previewOptions[key] ? '1' : undefined}
                      onClick={() => onPreviewOptions({ [key]: !previewOptions[key] })}
                    >
                      {label}
                    </button>
                  ))}
                </div>

                {/* Heatmap Color Legend */}
                {previewOptions.showHeatmap ? (
                  <div className="ws-rig-legend-row">
                    <span>
                      <i className="ws-rig-swatch" style={{ background: '#475569' }} />
                      {t('workshop.rig.legUntouched', '未改动')}
                    </span>
                    <span>
                      <i className="ws-rig-swatch" style={{ background: '#3b82f6' }} />
                      {t('workshop.rig.legAnchor', '腰部锚定')}
                    </span>
                    <span>
                      <i className="ws-rig-swatch" style={{ background: '#22c55e' }} />
                      {t('workshop.rig.legCloth', '布料跟随')}
                    </span>
                    <span>
                      <i className="ws-rig-swatch" style={{ background: '#ef4444' }} />
                      {t('workshop.rig.legWarn', '绑腿风险')}
                    </span>
                  </div>
                ) : null}

                {ev.hints.length > 0 ? (
                  <div className="ws-rig-hints">
                    {ev.hints.map((h, idx) => (
                      <div key={idx} className="ws-rig-hint-line">
                        {h}
                      </div>
                    ))}
                  </div>
                ) : null}

                {audit ? (
                  <Text role="status" size={100} style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>
                    {audit}
                  </Text>
                ) : null}

                <div className="ws-rig-apply-bar">
                  <Button
                    size="medium"
                    appearance="primary"
                    style={{ flex: 1 }}
                    disabled={Boolean(busy) || isPreviewStale}
                    onClick={() => void handleApply()}
                  >
                    {busy === 'apply' ? (
                      <>
                        <Spinner size="extra-tiny" /> {t('workshop.autorig.applying', '正在校验动作并写回...')}
                      </>
                    ) : (
                      t('workshop.rig.applyPrimary', '检验动作并写回 Mod')
                    )}
                  </Button>
                  {!isPreviewStale ? (
                    <Button
                      size="medium"
                      appearance="secondary"
                      disabled={Boolean(busy)}
                      onClick={() => void handleSolve()}
                    >
                      {t('workshop.rig.reSolve', '重算')}
                    </Button>
                  ) : null}
                </div>

                <Text size={100} style={{ color: 'var(--studio-text-muted)' }}>
                  {t(
                    'workshop.rig.applySafeNote',
                    '写回前自动备份原文件，冲刺与展示动作体检不通过将自动回滚（联动 {{count}} 个网格，{{vertices}} 顶点）。',
                    {
                      count: solution.layers.length,
                      vertices: solution.layers.reduce((sum, l) => sum + l.affectedVertices, 0),
                    },
                  )}
                </Text>
              </div>
            ) : null}
          </div>
        </div>
      )}
    </div>
  );
}
