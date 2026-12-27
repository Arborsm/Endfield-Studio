/**
 * Interactive 3D LOD Preview & Format 3 Auto-LOD Generator panel.
 *
 * Uses client-side meshoptimizer v1.3 WASM (identical algorithm to backend
 * eff_meshopt.dll) to preview LOD0/LOD1/LOD2/LOD3 live in the 3D viewport
 * without interrupting skeleton animations, plus one-click Format 3 write/revert.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Spinner } from '@fluentui/react-components';
import { call } from '../../rpc/client';
import { useJobStore } from '../../stores/jobStore';
import type {
  EffLodGenerateResult,
  EffLodInspectResult,
  EffOptimizeClearBackupResult,
  EffOptimizeInspectResult,
  EffOptimizeRevertResult,
  EffOptimizeSmartTarget,
  EffOptimizeTextureGroup,
  EffOptimizeTexturesResult,
  EffSourceGenerateResult,
  TextureMipPolicy,
  TextureOptimizeMode,
  TextureTier,
} from '../../rpc/schema';
import {
  isLossyTextureTier,
  normalizeTextureTier,
  TEXTURE_MIP_POLICY_ORDER,
  TEXTURE_TIER_ORDER,
  textureMipPolicyHintKey,
  textureMipPolicyLabelKey,
  textureSkipReasonKey,
  textureTierCapDim,
  textureTierHintKey,
  textureTierIsDisabled,
  textureTierLabelKey,
} from '../library/texturePolicy';
import type { EffSceneHandle, ScenePart } from '../../viewer/EffScene';
import {
  applyIndicesToGeometry,
  captureOriginalSnapshot,
  classifyPartCategory,
  effectivePartRatio,
  LOD_PRESETS,
  simplifyGeometryPreview,
  type LodPresetId,
  type OriginalGeometrySnapshot,
  type PartCategory,
  type SimplifiedGeometryResult,
} from '../../viewer/lodPreview';
import { mergeLodPartsWithBase } from './diskLod';
import type { PackageModel } from './types';
import { SectionTitle, SliderRow, ToggleRow } from './ViewerPanelPrimitives';

const DISTANCE_BY_LOD: Record<number, number> = {
  0: 1.0,
  1: 1.85,
  2: 3.1,
  3: 4.8,
};

function fmtTris(n: number): string {
  if (n >= 100000) return `${(n / 1000).toFixed(1)}k`;
  if (n >= 10000) return `${(n / 1000).toFixed(1)}k`;
  return n.toLocaleString();
}

function groupTargetFor(
  group: EffOptimizeTextureGroup,
  tier: TextureTier | null,
): EffOptimizeSmartTarget | null {
  if (!tier || tier === 'original') return null;
  if (group.targets) return group.targets[tier] ?? null;
  return tier === 'smart' ? group.smartTarget ?? null : null;
}

function fmtBytes(bytes: number): string {
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  if (bytes >= 1024) return `${(bytes / 1024).toFixed(0)} KB`;
  return `${bytes} B`;
}

function categoryLabel(cat: PartCategory, isEn: boolean): string {
  switch (cat) {
    case 'face':
      return isEn ? 'Face' : '脸部';
    case 'hair':
      return isEn ? 'Hair' : '头发';
    case 'body':
      return isEn ? 'Body' : '身体';
    case 'weapon':
      return isEn ? 'Weapon' : '武器';
    case 'effect':
      return isEn ? 'VFX' : '特效';
    default:
      return isEn ? 'Outfit' : '服装';
  }
}

export interface ViewerLodPanelProps {
  model: PackageModel | null;
  parts: ScenePart[];
  sceneHandle: React.RefObject<EffSceneHandle | null>;
  diskLodPending?: number | null;
  onSelectDiskLod?: (lodLevel: 0 | 1 | 2 | 3) => void;
  onReloadPackage?: () => void;
}

export function ViewerLodPanel({
  model,
  parts,
  sceneHandle,
  diskLodPending = null,
  onSelectDiskLod,
  onReloadPackage,
}: ViewerLodPanelProps) {
  const { t, i18n } = useTranslation();
  const isEn = i18n.language.toLowerCase().startsWith('en');
  const hasRealLods = Boolean(model?.lodInfo?.hasRealLods);

  const [lodViewMode, setLodViewMode] = useState<'disk' | 'sim'>(() =>
    hasRealLods ? 'disk' : 'sim',
  );
  const [activeLod, setActiveLod] = useState<0 | 1 | 2 | 3>(0);
  const [preset, setPreset] = useState<LodPresetId>('quality');
  const [ratios, setRatios] = useState<{ 1: number; 2: number; 3: number }>({
    ...LOD_PRESETS.quality.ratios,
  });
  const [targetError, setTargetError] = useState<number>(LOD_PRESETS.quality.targetError);
  const [protectFace, setProtectFace] = useState(true);
  const [protectHair, setProtectHair] = useState(true);
  const [lockBorder, setLockBorder] = useState(true);
  const [wireframe, setWireframe] = useState(false);
  const [simulateDistance, setSimulateDistance] = useState(false);
  const [computing, setComputing] = useState(false);
  const [showPartBreakdown, setShowPartBreakdown] = useState(true);
  const [subTab, setSubTab] = useState<'mesh' | 'texture'>('mesh');
  const [optQuickData, setOptQuickData] = useState<EffOptimizeInspectResult | null>(null);
  const [optDetailData, setOptDetailData] = useState<EffOptimizeInspectResult | null>(null);
  const [optQuickInspecting, setOptQuickInspecting] = useState(false);
  const [optDetailInspecting, setOptDetailInspecting] = useState(false);
  const [optQuickError, setOptQuickError] = useState<string | null>(null);
  const [optDetailError, setOptDetailError] = useState<string | null>(null);
  const [texMode, setTexMode] = useState<TextureOptimizeMode>('smart');
  const [texMipPolicy, setTexMipPolicy] = useState<TextureMipPolicy>('auto');
  const [texMaxDim, setTexMaxDim] = useState<4096 | 2048 | 1024>(4096);
  const [backupBeforeApply, setBackupBeforeApply] = useState(true);
  const [texApplying, setTexApplying] = useState(false);
  const [texReverting, setTexReverting] = useState(false);
  const [texClearing, setTexClearing] = useState(false);

  // Backend inspection + write state
  const [inspecting, setInspecting] = useState(false);
  const [inspectData, setInspectData] = useState<EffLodInspectResult | null>(null);
  const [inspectError, setInspectError] = useState<string | null>(null);
  const [generating, setGenerating] = useState(false);
  const [reverting, setReverting] = useState(false);
  const [sourceRequesting, setSourceRequesting] = useState(false);
  const [sourceJobId, setSourceJobId] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState<{ tone: 'ok' | 'err' | 'info'; text: string } | null>(
    null,
  );

  // Original LOD0 snapshots keyed by part name (captured once per loaded parts array)
  const snapshotsRef = useRef<Map<string, OriginalGeometrySnapshot>>(new Map());
  // Preview results: level -> Map<partName, SimplifiedGeometryResult>
  const resultsRef = useRef<Map<number, Map<string, SimplifiedGeometryResult>>>(new Map());
  const computeSeqRef = useRef(0);
  const lodInspectSeqRef = useRef(0);
  const optQuickSeqRef = useRef(0);
  const optDetailSeqRef = useRef(0);
  const optDetailRequestedForRef = useRef<string | null>(null);
  const [previewVersion, setPreviewVersion] = useState(0);
  const sourceJob = useJobStore((state) => (sourceJobId ? state.jobs[sourceJobId] : undefined));
  const sourceBusy = sourceRequesting || Boolean(sourceJobId);

  const primaryParts = useMemo(
    () => parts.filter((p) => !p.packageIndex),
    [parts],
  );

  // Capture pristine LOD0 index buffers whenever loaded parts change, and restore on unmount
  useEffect(() => {
    const map = new Map<string, OriginalGeometrySnapshot>();
    for (const part of primaryParts) {
      const snap = captureOriginalSnapshot(part.geometry);
      if (snap) {
        map.set(part.name, snap);
      }
    }
    snapshotsRef.current = map;
    resultsRef.current.clear();
    setActiveLod(0);
    setStatusMsg(null);
    setPreviewVersion((v) => v + 1);

    return () => {
      // Restore LOD0 geometry and disable wireframe when leaving or reloading
      for (const part of primaryParts) {
        const snap = map.get(part.name);
        if (snap) {
          applyIndicesToGeometry(part.geometry, snap.indices, snap.groups);
        }
      }
      sceneHandle.current?.setWireframeOverlay(false);
    };
  }, [primaryParts, sceneHandle]);

  useEffect(() => {
    setLodViewMode(hasRealLods ? 'disk' : 'sim');
  }, [model?.id, hasRealLods]);

  const isDiskMode = hasRealLods && lodViewMode === 'disk';
  const activeDiskLod = (model?.activeLodLevel ?? 0) as 0 | 1 | 2 | 3;
  const displayedLod: 0 | 1 | 2 | 3 = isDiskMode ? activeDiskLod : activeLod;

  const switchLodViewMode = useCallback(
    (next: 'disk' | 'sim') => {
      if (next === lodViewMode) return;
      if (next === 'sim' && activeDiskLod !== 0) {
        onSelectDiskLod?.(0);
      } else if (next === 'disk' && activeLod !== 0) {
        setActiveLod(0);
      }
      setLodViewMode(next);
    },
    [lodViewMode, activeDiskLod, activeLod, onSelectDiskLod],
  );

  // Sync wireframe overlay to EffScene
  useEffect(() => {
    sceneHandle.current?.setWireframeOverlay(wireframe);
  }, [wireframe, sceneHandle, primaryParts]);

  // Sync simulated camera distance when toggled or LOD switches
  useEffect(() => {
    if (!simulateDistance) return;
    sceneHandle.current?.setCameraDistanceScale(DISTANCE_BY_LOD[displayedLod] ?? 1.0);
  }, [simulateDistance, displayedLod, sceneHandle]);

  // Query backend EFF Format 3 LOD metadata when an EFF mod package is loaded
  const isFormat3Eff = Boolean(
    model?.packageDir &&
      model.format === '3' &&
      (!model.ecosystem || model.ecosystem === 'eff'),
  );

  const refreshLodInspect = useCallback(async () => {
    if (!isFormat3Eff || !model?.packageDir) {
      lodInspectSeqRef.current += 1;
      setInspectData(null);
      setInspectError(null);
      setInspecting(false);
      return;
    }
    const seq = ++lodInspectSeqRef.current;
    setInspecting(true);
    setInspectError(null);
    try {
      const value = await call('eff.lod.inspect', { packageDir: model.packageDir });
      if (seq !== lodInspectSeqRef.current) return;
      setInspectData(value);
    } catch (err) {
      if (seq !== lodInspectSeqRef.current) return;
      setInspectData(null);
      setInspectError(err instanceof Error ? err.message : String(err));
    } finally {
      if (seq === lodInspectSeqRef.current) {
        setInspecting(false);
      }
    }
  }, [isFormat3Eff, model?.packageDir]);

  const refreshOptimizeInspect = useCallback(
    async ({
      includeUvAnalysis = false,
      refreshUvAnalysis = false,
    }: { includeUvAnalysis?: boolean; refreshUvAnalysis?: boolean } = {}) => {
      if (!isFormat3Eff || !model?.packageDir) {
        optQuickSeqRef.current += 1;
        optDetailSeqRef.current += 1;
        setOptQuickData(null);
        setOptDetailData(null);
        setOptQuickError(null);
        setOptDetailError(null);
        setOptQuickInspecting(false);
        setOptDetailInspecting(false);
        return;
      }
      const seq = includeUvAnalysis
        ? ++optDetailSeqRef.current
        : ++optQuickSeqRef.current;
      if (includeUvAnalysis) {
        setOptDetailInspecting(true);
        setOptDetailError(null);
      } else {
        setOptQuickInspecting(true);
        setOptQuickError(null);
      }
      try {
        const value = await call('eff.optimize.inspect', {
          packageDir: model.packageDir,
          includeUvAnalysis,
          refreshUvAnalysis,
          mipPolicy: texMipPolicy,
        });
        if (includeUvAnalysis) {
          if (seq !== optDetailSeqRef.current) return;
          setOptDetailData(value);
        } else {
          if (seq !== optQuickSeqRef.current) return;
          setOptQuickData(value);
        }
      } catch (err) {
        const message = err instanceof Error ? err.message : String(err);
        if (includeUvAnalysis) {
          if (seq !== optDetailSeqRef.current) return;
          setOptDetailData(null);
          setOptDetailError(message);
        } else {
          if (seq !== optQuickSeqRef.current) return;
          setOptQuickData(null);
          setOptQuickError(message);
        }
      } finally {
        if (includeUvAnalysis) {
          if (seq === optDetailSeqRef.current) {
            setOptDetailInspecting(false);
          }
        } else if (seq === optQuickSeqRef.current) {
          setOptQuickInspecting(false);
        }
      }
    },
    [isFormat3Eff, model?.packageDir, texMipPolicy],
  );

  const refreshInspect = useCallback(
    async ({
      includeUvAnalysis = false,
      invalidateUvAnalysis = false,
    }: { includeUvAnalysis?: boolean; invalidateUvAnalysis?: boolean } = {}) => {
      if (invalidateUvAnalysis) {
        optDetailSeqRef.current += 1;
        optDetailRequestedForRef.current = null;
        setOptDetailData(null);
        setOptDetailError(null);
        setOptDetailInspecting(false);
      }
      await Promise.allSettled([
        refreshLodInspect(),
        refreshOptimizeInspect({ includeUvAnalysis }),
      ]);
    },
    [refreshLodInspect, refreshOptimizeInspect],
  );

  useEffect(() => {
    if (!sourceJobId || !sourceJob || sourceJob.status === 'running') return;
    if (sourceJob.status === 'done') {
      setStatusMsg({
        tone: 'ok',
        text: t('lod.sourceGenerated', '官方源包已生成，正在重新检查 LOD 目标槽位…'),
      });
      void refreshInspect();
    } else {
      setStatusMsg({
        tone: 'err',
        text: sourceJob.error || t('lod.sourceGenerateFailed', '官方源包生成失败，请在任务中心查看日志。'),
      });
    }
    setSourceJobId(null);
  }, [sourceJobId, sourceJob, refreshInspect, t]);

  useEffect(() => {
    optDetailSeqRef.current += 1;
    optDetailRequestedForRef.current = null;
    setOptDetailData(null);
    setOptDetailError(null);
    setOptDetailInspecting(false);
    void refreshLodInspect();
    void refreshOptimizeInspect({ includeUvAnalysis: false });
  }, [refreshLodInspect, refreshOptimizeInspect]);

  const optData = optDetailData ?? optQuickData;
  const tierMode: TextureTier | null =
    texMode === 'exact' || texMode === 'downscale' ? null : texMode;
  const targetTier = tierMode === 'original' ? null : tierMode;
  const atlasMode = tierMode !== null && !textureTierIsDisabled(tierMode);
  const tierCapDim = tierMode === null ? undefined : textureTierCapDim(tierMode);
  const gateSkipReasons = Array.from(
    new Set(
      (optData?.textureGroups ?? []).flatMap((group) => group.skipReasons ?? []),
    ),
  );
  const budget = optData?.packageBudget;
  const exactCandidates = optData?.exactTextures?.filter(
    (texture) => texture.mirrorX || texture.mirrorY || texture.eligibleBytes > 0,
  );
  const optBusy = optQuickInspecting || optDetailInspecting;

  useEffect(() => {
    if (!isFormat3Eff || subTab !== 'texture' || !model?.packageDir) return;
    if (optDetailInspecting) return;
    const detailKey = `${model.packageDir}|${texMipPolicy}`;
    if (optDetailRequestedForRef.current === detailKey) return;
    optDetailRequestedForRef.current = detailKey;
    setOptDetailData(null);
    void refreshOptimizeInspect({ includeUvAnalysis: true });
  }, [
    isFormat3Eff,
    subTab,
    model?.packageDir,
    texMipPolicy,
    optDetailInspecting,
    refreshOptimizeInspect,
  ]);

  // Compute meshoptimizer WASM previews for LOD1/2/3 whenever parameters change (debounced 90ms)
  useEffect(() => {
    if (!primaryParts.length || isDiskMode) {
      setComputing(false);
      return;
    }
    const seq = ++computeSeqRef.current;
    const timer = window.setTimeout(() => {
      void (async () => {
        setComputing(true);
        const hairBoost =
          preset === 'custom' ? 1.2 : LOD_PRESETS[preset].hairBoost;
        const nextResults = new Map<number, Map<string, SimplifiedGeometryResult>>();
        for (const lvl of [1, 2, 3] as const) {
          const perPart = new Map<string, SimplifiedGeometryResult>();
          for (const part of primaryParts) {
            if (seq !== computeSeqRef.current) return;
            const snap = snapshotsRef.current.get(part.name);
            if (!snap) continue;
            const cat = classifyPartCategory(part.targetAsset || '', part.name);
            const effRatio = effectivePartRatio(cat, ratios[lvl], {
              protectFace,
              protectHair,
              hairBoost,
            });
            const res = await simplifyGeometryPreview(part.geometry, snap, effRatio, {
              targetError,
              lockBorder,
              minTriangles: 400,
            });
            perPart.set(part.name, res);
          }
          nextResults.set(lvl, perPart);
        }
        if (seq !== computeSeqRef.current) return;
        resultsRef.current = nextResults;
        setPreviewVersion((v) => v + 1);
        setComputing(false);
      })();
    }, 90);
    return () => window.clearTimeout(timer);
  }, [primaryParts, isDiskMode, preset, ratios, targetError, protectFace, protectHair, lockBorder]);

  // Apply the selected LOD's index buffers into the live Three.js BufferGeometries
  useEffect(() => {
    if (isDiskMode) return;
    for (const part of primaryParts) {
      const snap = snapshotsRef.current.get(part.name);
      if (!snap) continue;
      if (activeLod === 0) {
        applyIndicesToGeometry(part.geometry, snap.indices, snap.groups);
      } else {
        const res = resultsRef.current.get(activeLod)?.get(part.name);
        if (res) {
          applyIndicesToGeometry(part.geometry, res.indices, res.groups);
        } else {
          applyIndicesToGeometry(part.geometry, snap.indices, snap.groups);
        }
      }
    }
  }, [activeLod, isDiskMode, primaryParts, previewVersion]);

  const diskLodTotals = useMemo(() => {
    const totals: Record<0 | 1 | 2 | 3, { tris: number; parts: number; available: boolean; pct: number }> = {
      0: { tris: 0, parts: 0, available: Boolean(model), pct: 100 },
      1: { tris: 0, parts: 0, available: false, pct: 100 },
      2: { tris: 0, parts: 0, available: false, pct: 100 },
      3: { tris: 0, parts: 0, available: false, pct: 100 },
    };
    if (!model) return totals;
    const sumParts = (entries: PackageModel['parts'] | undefined) => {
      let tris = 0;
      let count = 0;
      for (const entry of Object.values(entries ?? {})) {
        const meta = model.meshMeta?.[entry.mesh];
        if (meta && !meta.error) {
          tris += Math.floor((meta.indexCount ?? 0) / 3);
          count += 1;
        }
      }
      return { tris, parts: count };
    };
    const base = sumParts(model.lodInfo?.baseParts ?? model.parts);
    totals[0] = { ...base, available: true, pct: 100 };
    for (const lvl of [1, 2, 3] as const) {
      const hasOverride = Boolean(
        model.lodInfo?.lodParts?.[String(lvl)] &&
          Object.keys(model.lodInfo.lodParts[String(lvl)]).length > 0,
      );
      const entries = hasOverride
        ? mergeLodPartsWithBase(
          model.lodInfo?.baseParts ?? model.parts,
          model.lodInfo?.lodParts?.[String(lvl)],
        )
        : undefined;
      const sum = sumParts(entries);
      totals[lvl] = {
        ...sum,
        available: Boolean(hasOverride && sum.parts > 0),
        pct: base.tris > 0 ? Math.round((sum.tris / base.tris) * 100) : 100,
      };
    }
    return totals;
  }, [model]);

  const levelTotals = useMemo(() => {
    void previewVersion;
    let lod0Tris = 0;
    for (const part of primaryParts) {
      lod0Tris += snapshotsRef.current.get(part.name)?.origTris ?? 0;
    }
    const totals: Record<0 | 1 | 2 | 3, { tris: number; pct: number }> = {
      0: { tris: lod0Tris, pct: 100 },
      1: { tris: lod0Tris, pct: 100 },
      2: { tris: lod0Tris, pct: 100 },
      3: { tris: lod0Tris, pct: 100 },
    };
    for (const lvl of [1, 2, 3] as const) {
      const map = resultsRef.current.get(lvl);
      if (!map) continue;
      let sum = 0;
      for (const part of primaryParts) {
        sum += map.get(part.name)?.newTris ?? snapshotsRef.current.get(part.name)?.origTris ?? 0;
      }
      totals[lvl] = {
        tris: sum,
        pct: lod0Tris > 0 ? Math.round((sum / lod0Tris) * 100) : 100,
      };
    }
    return totals;
  }, [primaryParts, previewVersion]);

  const partBreakdown = useMemo(() => {
    void previewVersion;
    const activeMap = activeLod === 0 ? null : resultsRef.current.get(activeLod);
    return primaryParts
      .map((part) => {
        const snap = snapshotsRef.current.get(part.name);
        const origTris = snap?.origTris ?? 0;
        const sim = activeMap?.get(part.name);
        const curTris = activeLod === 0 ? origTris : (sim?.newTris ?? origTris);
        const category = classifyPartCategory(part.targetAsset || '', part.name);
        const cleanName = part.name
          .replace(/^C\d+_[0-9a-f]{6,10}-\d+-\d+_?/i, '')
          .replace(/_copy$/i, '') || part.name;
        return {
          name: part.name,
          displayName: cleanName,
          category,
          origTris,
          curTris,
          skipped: activeLod > 0 && sim ? !sim.simplified : false,
        };
      })
      .sort((a, b) => b.origTris - a.origTris);
  }, [primaryParts, activeLod, previewVersion]);

  const selectPreset = (next: Exclude<LodPresetId, 'custom'>) => {
    setPreset(next);
    setRatios({ ...LOD_PRESETS[next].ratios });
    setTargetError(LOD_PRESETS[next].targetError);
  };

  const updateRatio = (lvl: 1 | 2 | 3, val: number) => {
    setPreset('custom');
    setRatios((prev) => ({ ...prev, [lvl]: val }));
  };

  const handleGenerate = async () => {
    if (!model?.packageDir) return;
    setGenerating(true);
    setStatusMsg({
      tone: 'info',
      text: t('lod.generating', '正在使用 meshoptimizer 生成 Format 3 LOD1/2/3…'),
    });
    try {
      const res: EffLodGenerateResult = await call('eff.lod.generate', {
        packageDir: model.packageDir,
        levels: [1, 2, 3],
        preset,
        ratios: { '1': ratios[1], '2': ratios[2], '3': ratios[3] },
        targetError,
        protectFace,
        protectHair,
        lockBorder,
        minTriangles: 400,
        backup: backupBeforeApply,
      });
      if (res.generatedMeshes === 0) {
        setStatusMsg({
          tone: 'info',
          text: t('lod.noChanges', '所有部件均受保护或面数较低，无需生成额外 LOD 网格。'),
        });
      } else {
        const l1 = res.lodStats['1']?.new_tris ?? res.lod0Triangles;
        const l2 = res.lodStats['2']?.new_tris ?? res.lod0Triangles;
        const l3 = res.lodStats['3']?.new_tris ?? res.lod0Triangles;
        setStatusMsg({
          tone: 'ok',
          text: isEn
            ? `Generated ${res.generatedMeshes} LOD meshes (${fmtBytes(res.generatedBytes ?? 0)}) in ${Math.round(res.elapsedMs)}ms · ${fmtTris(res.lod0Triangles)} → ${fmtTris(l1)} / ${fmtTris(l2)} / ${fmtTris(l3)}`
            : `已写入 ${res.generatedMeshes} 个 LOD 网格（+${fmtBytes(res.generatedBytes ?? 0)}，耗时 ${Math.round(res.elapsedMs)} ms）· ${fmtTris(res.lod0Triangles)} → ${fmtTris(l1)} / ${fmtTris(l2)} / ${fmtTris(l3)} 面`,
        });
      }
      await refreshInspect();
      onReloadPackage?.();
    } catch (err) {
      setStatusMsg({ tone: 'err', text: String(err) });
    } finally {
      setGenerating(false);
    }
  };

  const handleGenerateOfficialSource = async () => {
    if (!model?.packageDir || sourceBusy) return;
    setSourceRequesting(true);
    setStatusMsg({
      tone: 'info',
      text: t('lod.sourcePreparing', '正在解析模组目标并准备官方源包生成任务…'),
    });
    try {
      const res: EffSourceGenerateResult = await call('eff.source.generate', {
        packageDir: model.packageDir,
      });
      if (res.alreadyExists) {
        setStatusMsg({
          tone: 'ok',
          text: t('lod.sourceAlreadyExists', '官方源包已存在，正在重新检查 LOD 目标槽位…'),
        });
        await refreshInspect();
      } else if (res.jobId) {
        setSourceJobId(res.jobId);
        setStatusMsg({
          tone: 'info',
          text: t('lod.sourceJobStarted', '官方源包生成已提交到后台任务中心；完成后会自动重新检查。'),
        });
      } else {
        throw new Error(t('lod.sourceNoJob', '后端未返回官方源包生成任务。'));
      }
    } catch (err) {
      setStatusMsg({
        tone: 'err',
        text: err instanceof Error ? err.message : String(err),
      });
    } finally {
      setSourceRequesting(false);
    }
  };

  const handleOptimizeTextures = async () => {
    if (!model?.packageDir || texApplying) return;
    setTexApplying(true);
    setStatusMsg({
      tone: 'info',
      text: t('lod.texReapplying', '正在优化贴图与重写 UV…'),
    });
    try {
      const res: EffOptimizeTexturesResult = await call('eff.optimize.textures', {
        packageDir: model.packageDir,
        mode: texMode,
        ...(texMode === 'downscale'
          ? { maxDim: texMaxDim }
          : tierCapDim
            ? { maxDim: tierCapDim }
            : {}),
        mipPolicy: texMipPolicy,
        backup: backupBeforeApply,
      });
      const saved = res.savedMb ?? res.saved_mb ?? 0;
      const texCnt = (res.repackedTextures ?? 0) + (res.optimized ?? 0);
      const meshCnt = res.repackedMeshes ?? 0;
      const skipText = res.skipReasons?.length
        ? ` · ${t('lod.texSkippedMsg', {
            defaultValue: 'Skipped: {{reasons}}',
            reasons: res.skipReasons
              .map((code) => t(textureSkipReasonKey(code), { defaultValue: code, code }))
              .join(', '),
          })}`
        : '';
      if (texCnt === 0) {
        setStatusMsg({
          tone: 'info',
          text: `${t('lod.texNoChanges', '当前模组贴图已是最优或无适用目标，未改动任何文件。')}${skipText}`,
        });
      } else {
        const auditText = res.audit
          ? t('lod.texAuditMsg', {
              defaultValue: ' · 校验 {{groups}} 组，最大误差 {{error}}',
              groups: res.audit.verifiedGroups,
              error: res.audit.maxError.toFixed(4),
            })
          : '';
        const overlayText = res.audit?.overlays?.length
          ? t('lod.texOverlayMsg', {
              defaultValue: ' · 叠加路径：{{paths}}',
              paths: res.audit.overlays.join(', '),
            })
          : '';
        const mipText = t('lod.texMipMsg', {
          defaultValue: ' · Mipmap：{{policy}}',
          policy: t(textureMipPolicyLabelKey(texMipPolicy), texMipPolicy),
        });
        const changedText = res.changedPaths?.length
          ? t('lod.texChangedMsg', {
              defaultValue: ' · {{count}} files changed',
              count: res.changedPaths.length,
            })
          : '';
        const backupText = backupBeforeApply
          ? t('lod.texBackupKept', ' · Backup kept')
          : '';
        setStatusMsg({
          tone: 'ok',
          text: `${t('lod.texAppliedMsg', {
            defaultValue: '已完成优化：处理 {{textures}} 张贴图、{{meshes}} 个网格，节省 {{saved}} MB。',
            textures: texCnt,
            meshes: meshCnt,
            saved: saved.toFixed(1),
          })}${mipText}${changedText}${auditText}${overlayText}${backupText}${skipText}`,
        });
        onReloadPackage?.();
      }
      await refreshInspect({ invalidateUvAnalysis: true });
    } catch (err) {
      setStatusMsg({
        tone: 'err',
        text: err instanceof Error ? err.message : String(err),
      });
    } finally {
      setTexApplying(false);
    }
  };

  const handleRevertTextures = async () => {
    if (!model?.packageDir || texReverting) return;
    setTexReverting(true);
    try {
      const res: EffOptimizeRevertResult = await call('eff.optimize.revertTextures', { packageDir: model.packageDir });
      setStatusMsg({
        tone: 'ok',
        text: t('lod.texRevertedMsg', {
          defaultValue: '已从备份还原 {{count}} 个原始文件。',
          count: res.restoredFiles,
        }),
      });
      await refreshInspect({ invalidateUvAnalysis: true });
      onReloadPackage?.();
    } catch (err) {
      setStatusMsg({
        tone: 'err',
        text: err instanceof Error ? err.message : String(err),
      });
    } finally {
      setTexReverting(false);
    }
  };

  const handleClearTexBackup = async () => {
    if (!model?.packageDir || texClearing) return;
    setTexClearing(true);
    try {
      const res: EffOptimizeClearBackupResult = await call('eff.optimize.clearBackup', { packageDir: model.packageDir });
      setStatusMsg({
        tone: 'ok',
        text: t('lod.texClearedMsg', {
          defaultValue: '已清理备份，释放 {{mb}} MB 磁盘空间。',
          mb: res.freedMb.toFixed(1),
        }),
      });
      await refreshInspect({ invalidateUvAnalysis: true });
    } catch (err) {
      setStatusMsg({
        tone: 'err',
        text: err instanceof Error ? err.message : String(err),
      });
    } finally {
      setTexClearing(false);
    }
  };

  const handleRevert = async () => {
    if (!model?.packageDir) return;
    setReverting(true);
    setStatusMsg(null);
    try {
      const res = await call('eff.lod.revert', { packageDir: model.packageDir });
      setStatusMsg({
        tone: 'ok',
        text: isEn
          ? `Reverted to shared LOD0 (removed ${res.removedFiles} generated files).`
          : `已还原为共享 LOD0（清理 ${res.removedFiles} 个自动 LOD 文件）。`,
      });
      await refreshInspect();
      onReloadPackage?.();
    } catch (err) {
      setStatusMsg({ tone: 'err', text: String(err) });
    } finally {
      setReverting(false);
    }
  };

  if (!model || !primaryParts.length) {
    return (
      <div style={{ padding: '16px 8px', fontSize: 12, opacity: 0.7, textAlign: 'center' }}>
        {t('lod.noModel', '请先在 3D 查看器中加载一个角色或武器模型')}
      </div>
    );
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
      {isFormat3Eff ? (
        <div
          className={`wf-opt-health-card ${
            optData?.health.riskLevel === 'high'
              ? 'wf-opt-risk-high'
              : optData?.health.riskLevel === 'warn'
                ? 'wf-opt-risk-warn'
                : ''
          }`}
        >
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 6 }}>
            <span style={{ fontSize: 11.5, fontWeight: 700 }}>
              {t('lod.healthTitle', '模组显存与渲染体检')}
            </span>
            {optData ? (
              <span
                className={`wf-opt-badge ${
                  optData.health.riskLevel === 'high'
                    ? 'wf-opt-badge-high'
                    : optData.health.riskLevel === 'warn'
                      ? 'wf-opt-badge-warn'
                      : 'wf-opt-badge-good'
                }`}
              >
                {optData.health.riskLevel === 'high'
                  ? t('lod.riskHigh', '帝江号高危')
                  : optData.health.riskLevel === 'warn'
                    ? t('lod.riskWarn', '建议优化')
                    : t('lod.riskOk', '状态良好')}
              </span>
            ) : optQuickInspecting ? (
              <span className="wf-opt-inline-loading">
                <Spinner size="extra-tiny" />
                {t('lod.healthChecking', '体检中')}
              </span>
            ) : optQuickError ? (
              <span className="wf-opt-badge wf-opt-badge-high">
                {t('lod.statusError', '检测失败')}
              </span>
            ) : null}
          </div>
          {optData ? (
            <>
              <div className="wf-opt-health-grid">
                <div className="wf-opt-metric">
                  <span className="wf-opt-metric-label">{t('lod.healthVram', '贴图显存')}</span>
                  <span className="wf-opt-metric-val">{optData.health.totalTextureMb.toFixed(1)} MB</span>
                </div>
                <div className="wf-opt-metric">
                  <span className="wf-opt-metric-label">{t('lod.healthRenderers', '渲染器负载')}</span>
                  <span className="wf-opt-metric-val">
                    {optData.health.lod0Parts} / ~{optData.health.estimatedRenderers}
                  </span>
                </div>
                <div className="wf-opt-metric">
                  <span className="wf-opt-metric-label">{t('lod.healthMesh', 'LOD0 面数')}</span>
                  <span className="wf-opt-metric-val">{fmtTris(optData.health.lod0Triangles)}</span>
                </div>
              </div>
              {optData.health.textureBudget ? (
                <div style={{ fontSize: 10.8, opacity: 0.78 }}>
                  {t('lod.healthBudget', 'Budget default {{default}} / current {{current}} / worst {{worst}}')
                    .replace('{{default}}', fmtBytes(optData.health.textureBudget.defaultBytes))
                    .replace('{{current}}', fmtBytes(optData.health.textureBudget.currentBytes))
                    .replace('{{worst}}', fmtBytes(optData.health.textureBudget.worstBytes))}
                  {optData.health.textureBudget.conservative
                    ? ` ${t('library.texdiag.budgetConservativeTag', '(screened by the conservative value)')}`
                    : ''}
                </div>
              ) : null}
              {(optData.health.count8k > 0 || optData.health.mip1Count > 0) ? (
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
                  {optData.health.count8k > 0 ? (
                    <span className="wf-opt-badge wf-opt-badge-high">
                      {t('lod.badge8k', { defaultValue: '{{count}}× 8K', count: optData.health.count8k })}
                    </span>
                  ) : null}
                  {optData.health.mip1Count > 0 ? (
                    <span className="wf-opt-badge wf-opt-badge-warn">
                      {t('lod.badgeMip1', { defaultValue: '{{count}}× 无 Mipmap', count: optData.health.mip1Count })}
                    </span>
                  ) : null}
                </div>
              ) : null}
            </>
          ) : optQuickInspecting ? (
            <div className="wf-opt-inline-loading">
              <Spinner size="extra-tiny" />
              <span>{t('lod.healthLoading', '正在读取 DDS 头与网格索引…')}</span>
            </div>
          ) : optQuickError ? (
            <div className="wf-text-error" style={{ fontSize: 11, lineHeight: 1.45 }}>
              {t('lod.healthFailed', '体检信息读取失败：')}{optQuickError}
            </div>
          ) : null}
        </div>
      ) : null}

      {isFormat3Eff ? (
        <div className="wf-opt-subtabs">
          <button
            type="button"
            className="wf-segment"
            aria-pressed={subTab === 'mesh'}
            onClick={() => setSubTab('mesh')}
          >
            {t('lod.subtabMesh', '网格 LOD')}
          </button>
          <button
            type="button"
            className="wf-segment"
            aria-pressed={subTab === 'texture'}
            onClick={() => setSubTab('texture')}
          >
            {t('lod.subtabTexture', '贴图瘦身')}
          </button>
        </div>
      ) : null}

      {subTab === 'mesh' || !isFormat3Eff ? (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
          {/* Live 4-tier LOD switcher (On-disk real meshes or simulated meshoptimizer preview) */}
      <div>
        {hasRealLods ? (
          <div className="wf-lod-source-row">
            <div className="wf-lod-source-tabs" role="tablist">
              <button
                type="button"
                role="tab"
                className="wf-lod-source-tab"
                aria-selected={isDiskMode}
                aria-pressed={isDiskMode}
                onClick={() => switchLodViewMode('disk')}
              >
                {t('lod.modeDisk', '包内真实')}
              </button>
              <button
                type="button"
                role="tab"
                className="wf-lod-source-tab"
                aria-selected={!isDiskMode}
                aria-pressed={!isDiskMode}
                onClick={() => switchLodViewMode('sim')}
              >
                {t('lod.modeSim', '模拟减面')}
              </button>
            </div>
            {!isDiskMode && computing ? <Spinner size="extra-tiny" /> : null}
          </div>
        ) : (
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 6 }}>
            <span style={{ fontSize: 11.5, fontWeight: 700, opacity: 0.78 }}>
              {t('lod.livePreview', '实时 LOD 预览 (meshoptimizer)')}
            </span>
            {computing ? <Spinner size="extra-tiny" /> : null}
          </div>
        )}
        <div className="wf-lod-tier-grid">
          {([0, 1, 2, 3] as const).map((lvl) => {
            if (isDiskMode) {
              const info = diskLodTotals[lvl];
              const reduction = lvl === 0 ? 0 : Math.max(0, 100 - info.pct);
              const active = activeDiskLod === lvl;
              const pending = diskLodPending === lvl;
              return (
                <button
                  key={lvl}
                  type="button"
                  className={`wf-lod-tier-btn ${active ? 'wf-lod-tier-btn-active' : ''} ${pending ? 'wf-lod-tier-btn-loading' : ''}`}
                  disabled={!info.available || diskLodPending !== null}
                  title={
                    info.available
                      ? `${info.tris.toLocaleString()} tris · ${info.parts} parts`
                      : t('viewer.diskLodMissing', '该 LOD 未包含在 Mod 内')
                  }
                  onClick={() => onSelectDiskLod?.(lvl)}
                >
                  <span className="wf-lod-tier-tag">LOD{lvl}</span>
                  <strong className="wf-lod-tier-tris">
                    {info.available ? fmtTris(info.tris) : '—'}
                  </strong>
                  <span className="wf-lod-tier-delta">
                    {pending ? (
                      <span className="wf-lod-tier-loading">
                        <span className="wf-lod-card-spinner" aria-hidden="true" />
                        <span>{t('lod.loadingShort', '加载中')}</span>
                      </span>
                    ) : !info.available ? (
                      t('lod.unavailableShort', '缺失')
                    ) : lvl === 0 ? (
                      isEn ? 'Base' : '原模'
                    ) : reduction > 0 ? (
                      `-${reduction}%`
                    ) : (
                      '0%'
                    )}
                  </span>
                </button>
              );
            }
            const info = levelTotals[lvl];
            const reduction = lvl === 0 ? 0 : Math.max(0, 100 - info.pct);
            const active = activeLod === lvl;
            return (
              <button
                key={lvl}
                type="button"
                className={`wf-lod-tier-btn ${active ? 'wf-lod-tier-btn-active' : ''}`}
                onClick={() => setActiveLod(lvl)}
              >
                <span className="wf-lod-tier-tag">LOD{lvl}</span>
                <strong className="wf-lod-tier-tris">{fmtTris(info.tris)}</strong>
                <span className="wf-lod-tier-delta">
                  {lvl === 0
                    ? (isEn ? 'Base' : '原模')
                    : reduction > 0
                      ? `-${reduction}%`
                      : '0%'}
                </span>
              </button>
            );
          })}
        </div>
      </div>

      {/* Visual inspection quick switches */}
      <div className="wf-lod-switches">
        <ToggleRow
          label={t('lod.wireframe', '线框叠加')}
          checked={wireframe}
          onChange={setWireframe}
        />
        <ToggleRow
          label={t('lod.simDistance', '模拟游戏视距')}
          checked={simulateDistance}
          onChange={(next) => {
            setSimulateDistance(next);
            if (!next) {
              sceneHandle.current?.fitView();
            }
          }}
        />
      </div>

      {!isDiskMode ? (
        <>
      {/* Preset selector */}
      <SectionTitle>{t('lod.presetTitle', '减面预设')}</SectionTitle>
      <div className="wf-lod-choice-grid">
        {(
          [
            ['quality', t('lod.presetQualityShort', '高质量')],
            ['balanced', t('lod.presetBalancedShort', '均衡')],
            ['performance', t('lod.presetPerformanceShort', '性能')],
          ] as const
        ).map(([id, label]) => (
          <button
            key={id}
            type="button"
            className="wf-segment"
            aria-pressed={preset === id}
            onClick={() => selectPreset(id)}
          >
            {label}
          </button>
        ))}
      </div>

      {/* Ratio sliders */}
      <div style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
        <SliderRow
          label="LOD1"
          value={Math.round(ratios[1] * 100)}
          min={15}
          max={95}
          step={1}
          suffix="%"
          onChange={(v) => updateRatio(1, v / 100)}
        />
        <SliderRow
          label="LOD2"
          value={Math.round(ratios[2] * 100)}
          min={10}
          max={80}
          step={1}
          suffix="%"
          onChange={(v) => updateRatio(2, v / 100)}
        />
        <SliderRow
          label="LOD3"
          value={Math.round(ratios[3] * 100)}
          min={5}
          max={60}
          step={1}
          suffix="%"
          onChange={(v) => updateRatio(3, v / 100)}
        />
        <SliderRow
          label={t('lod.errorLimit', '误差上限')}
          value={targetError}
          min={0.005}
          max={0.08}
          step={0.001}
          onChange={(v) => {
            setPreset('custom');
            setTargetError(v);
          }}
        />
      </div>

      {/* Protection switches */}
      <div className="wf-lod-switches">
        <ToggleRow
          label={t('lod.protectFace', '保护脸部 / 眼部拓扑')}
          checked={protectFace}
          onChange={setProtectFace}
        />
        <ToggleRow
          label={t('lod.protectHair', '头发温和减面 (+20%)')}
          checked={protectHair}
          onChange={setProtectHair}
        />
        <ToggleRow
          label={t('lod.lockBorder', '锁定开放边界防裂口')}
          checked={lockBorder}
          onChange={setLockBorder}
        />
      </div>
        </>
      ) : null}

      {/* Per-part breakdown */}
      <div>
        <button
          type="button"
          className="wf-lod-collapse-btn"
          onClick={() => setShowPartBreakdown((v) => !v)}
        >
          <span>
            {t('lod.partStats', '逐部件面数')} ({partBreakdown.length})
          </span>
          <span>{showPartBreakdown ? '▾' : '▸'}</span>
        </button>
        {showPartBreakdown ? (
          <div className="wf-lod-part-list">
            {partBreakdown.map((row) => {
              const catLabel = categoryLabel(row.category, isEn);
              const pct =
                row.origTris > 0 ? Math.round((row.curTris / row.origTris) * 100) : 100;
              return (
                <div key={row.name} className="wf-lod-part-row">
                  <span className="wf-lod-cat-pill">{catLabel}</span>
                  <span className="wf-lod-part-name" title={row.name}>
                    {row.displayName}
                  </span>
                  <span className="wf-lod-part-tris">
                    {activeLod === 0 ? (
                      fmtTris(row.origTris)
                    ) : row.skipped ? (
                      <span style={{ opacity: 0.65 }}>{fmtTris(row.origTris)}</span>
                    ) : (
                      <>
                        <strong>{fmtTris(row.curTris)}</strong>
                        <small style={{ opacity: 0.65, marginLeft: 4 }}>({pct}%)</small>
                      </>
                    )}
                  </span>
                </div>
              );
            })}
          </div>
        ) : null}
      </div>

      {/* Write to Disk / Revert section for EFF Format 3 mods */}
      <div className="wf-lod-disk-box">
        {isFormat3Eff ? (
          <>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6 }}>
              <span style={{ fontSize: 11.5, fontWeight: 700 }}>
                {t('lod.diskStatus', '模组磁盘状态')}
              </span>
              {inspecting ? (
                <Spinner size="extra-tiny" />
              ) : inspectError ? (
                <span className="wf-lod-status-tag wf-lod-status-error">
                  {t('lod.statusError', '检测失败')}
                </span>
              ) : inspectData?.hasAutoLod ? (
                <span className="wf-lod-status-tag wf-lod-status-ok">
                  {t('lod.statusApplied', '已生成自动 LOD')}
                </span>
              ) : inspectData?.currentLodStats?.['1'] &&
                !inspectData.currentLodStats['1'].sharedWithLod0 ? (
                <span className="wf-lod-status-tag wf-lod-status-ok">
                  {t('lod.statusReal', '独立 LOD')}
                </span>
              ) : (
                <span className="wf-lod-status-tag">
                  {t('lod.statusShared', '共享 LOD0')}
                </span>
              )}
            </div>

            {inspectError ? (
              <div className="wf-text-error" style={{ fontSize: 11, lineHeight: 1.45 }}>
                {/method not found|unknown method|-32601/i.test(inspectError)
                  ? t(
                      'lod.staleBackend',
                      '后端服务尚未加载 LOD 接口（请重启桌面端 / 重新启动 dev 服务），实时预览仍可正常使用。',
                    )
                  : `${t('lod.inspectFailed', '读取模组 LOD 状态失败：')}${inspectError}`}
              </div>
            ) : null}

            {inspectData && !inspectData.meshoptAvailable ? (
              <div className="wf-text-error" style={{ fontSize: 11, lineHeight: 1.4 }}>
                {t(
                  'lod.missingMeshopt',
                  '未找到原生 eff_meshopt 动态库，无法写入磁盘 LOD 网格。',
                )}
              </div>
            ) : null}

            {inspectData && !inspectData.hasOfficialSource ? (
              <div
                className="wf-text-warning"
                style={{ fontSize: 11, lineHeight: 1.4, display: 'flex', alignItems: 'center', gap: 8 }}
              >
                <span style={{ flex: 1 }}>
                  {t(
                    'lod.missingSource',
                    '未找到该角色的官方解包 .eff 源包，无法写入原生 Format 3 LOD 网格（仍可实时预览）。',
                  )}
                </span>
                <button
                  type="button"
                  className="wf-lod-secondary-btn"
                  disabled={sourceBusy}
                  onClick={() => void handleGenerateOfficialSource()}
                >
                  {sourceBusy ? <Spinner size="extra-tiny" /> : t('lod.generateSourceBtn', '生成官方源包')}
                </button>
              </div>
            ) : null}

            {inspectData &&
            inspectData.hasOfficialSource &&
            inspectData.availableLodLevels.every((lvl) => lvl === 0) ? (
              <div className="wf-text-warning" style={{ fontSize: 11, lineHeight: 1.4 }}>
                {t(
                  'lod.noTargetLods',
                  '官方源包中该模型仅包含 LOD0，无 LOD1~3 目标槽位。',
                )}
              </div>
            ) : null}

            <ToggleRow
              label={t('lod.backupBeforeApply', '优化前备份原文件（支持一键还原）')}
              checked={backupBeforeApply}
              onChange={setBackupBeforeApply}
            />

            <div style={{ display: 'flex', gap: 6, marginTop: 4 }}>
              <button
                type="button"
                className="wf-lod-primary-btn"
                disabled={
                  inspecting ||
                  generating ||
                  reverting ||
                  Boolean(inspectError) ||
                  !inspectData?.hasOfficialSource ||
                  !inspectData?.meshoptAvailable ||
                  inspectData.availableLodLevels.every((lvl) => lvl === 0)
                }
                onClick={() => void handleGenerate()}
              >
                {generating ? (
                  <Spinner size="extra-tiny" />
                ) : inspectData?.hasAutoLod ? (
                  t('lod.regenerateBtn', '重新生成并写入 LOD')
                ) : (
                  t('lod.generateBtn', '生成并写入 LOD1~3')
                )}
              </button>
              {inspectError ? (
                <button
                  type="button"
                  className="wf-lod-secondary-btn"
                  disabled={inspecting}
                  onClick={() => void refreshLodInspect()}
                >
                  {t('lod.retryInspect', '重试')}
                </button>
              ) : null}
              {inspectData?.hasBackup ? (
                <button
                  type="button"
                  className="wf-lod-secondary-btn"
                  disabled={generating || reverting}
                  onClick={() => void handleRevert()}
                >
                  {reverting ? <Spinner size="extra-tiny" /> : t('lod.revertBtn', '还原')}
                </button>
              ) : null}
            </div>
          </>
        ) : (
          <div style={{ fontSize: 11.5, opacity: 0.72, lineHeight: 1.45 }}>
            {t(
              'lod.previewOnlyHint',
              '当前为官方源包或非 EFF Format 3 模组，仅提供 3D 实时减面预览。打开任意 EFF 模组即可一键写入 LOD1~3。',
            )}
          </div>
        )}
      </div>
    </div>
      ) : (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
          <SectionTitle>
            {t('lod.texGroupsTitle', {
              defaultValue: '共享 UV 贴图组 ({{count}})',
              count: optData?.textureGroups.length ?? 0,
            })}
          </SectionTitle>

          {optDetailInspecting ? (
            <div className="wf-opt-inline-loading">
              <Spinner size="extra-tiny" />
              <span>{t('lod.texDeepAnalyzing', '正在分析 UV 占用与装箱方案（结果会按组缓存）…')}</span>
            </div>
          ) : null}

          {optDetailError ? (
            <div className="wf-text-error" style={{ fontSize: 11, lineHeight: 1.45 }}>
              <div>{t('lod.texAnalyzeFailed', 'UV 分析失败：')}{optDetailError}</div>
              <button
                type="button"
                className="wf-lod-secondary-btn"
                style={{ marginTop: 6 }}
                disabled={optDetailInspecting}
                onClick={() =>
                  void refreshOptimizeInspect({ includeUvAnalysis: true, refreshUvAnalysis: true })
                }
              >
                {t('lod.retryAnalyze', '重新分析')}
              </button>
            </div>
          ) : null}

          {optQuickInspecting && !optData ? (
            <div className="wf-opt-inline-loading">
              <Spinner size="extra-tiny" />
              <span>{t('common.loading', '加载中…')}</span>
            </div>
          ) : optQuickError && !optData ? (
            <div className="wf-text-error" style={{ fontSize: 11, lineHeight: 1.45 }}>{optQuickError}</div>
          ) : optData && optData.textureGroups.length > 0 ? (
            <div className="wf-opt-group-list">
              {optData.textureGroups.map((g) => {
                const groupTarget = groupTargetFor(g, targetTier);
                return (
                <div key={g.groupId} className="wf-opt-group-row">
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 6 }}>
                    <span style={{ fontWeight: 700, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                      {g.label}
                    </span>
                    <span style={{ opacity: 0.72, fontVariantNumeric: 'tabular-nums' }}>
                      {g.totalMb.toFixed(1)} MB
                    </span>
                  </div>
                  <div style={{ opacity: 0.78, fontSize: 10.5 }}>
                    {g.uvOccupancyPct != null
                      ? t('lod.texGroupMeta', {
                          defaultValue: '{{count}} 张 {{w}}×{{h}} ({{mb}} MB) · UV 占用 {{occ}}%',
                          count: g.textureCount,
                          w: g.width,
                          h: g.height,
                          mb: g.totalMb.toFixed(1),
                          occ: g.uvOccupancyPct.toFixed(1),
                        })
                      : t('lod.texGroupMetaPending', {
                          defaultValue: '{{count}} 张 {{w}}×{{h}} ({{mb}} MB) · UV 占用待分析',
                          count: g.textureCount,
                          w: g.width,
                          h: g.height,
                          mb: g.totalMb.toFixed(1),
                        })}
                  </div>
                  {targetTier !== null && g.analysisState === 'pending' ? (
                    <span className="wf-opt-badge">
                      {optDetailInspecting
                        ? t('lod.texGroupAnalyzing', 'UV 分析中…')
                        : t('lod.texGroupPending', '等待 UV 分析')}
                    </span>
                  ) : groupTarget ? (
                    <span className="wf-opt-badge wf-opt-badge-good">
                      {t('lod.texGroupSmart', {
                        defaultValue: '智能装箱 {{bins}} · 预计 {{est}} MB (省 {{saved}} MB)',
                        bins:
                          groupTarget.bins
                            .map((bin) => bin.sizes?.join(' / ') ?? `${bin.width}×${bin.height}`)
                            .join(' + ') || '—',
                        est: groupTarget.estMb.toFixed(1),
                        saved: groupTarget.savedMb.toFixed(1),
                      })}
                      {groupTarget.rawBlocks ? ` · ${t('lod.texGroupRawBlocks', '原始块直搬')}` : ''}
                      {groupTarget.scale < 1 ? ` · ×${groupTarget.scale.toFixed(2)}` : ''}
                    </span>
                  ) : targetTier !== null && g.analysisState === 'ready' ? (
                    <span className="wf-opt-badge">
                      {t('lod.texGroupNoGain', '暂无可确认的紧排收益')}
                    </span>
                  ) : null}
                  {g.skipReasons?.length ? (
                    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
                      {g.skipReasons.map((code) => (
                        <span key={code} className="wf-opt-badge" data-testid="texture-skip-reason">
                          {t(textureSkipReasonKey(code), { defaultValue: code, code })}
                        </span>
                      ))}
                    </div>
                  ) : null}
                </div>
                );
              })}
            </div>
          ) : (
            <div style={{ fontSize: 11.5, opacity: 0.72 }}>
              {t('lod.texNoGroups', '未检测到可分析的 DDS 贴图组。')}
            </div>
          )}

          {budget ? (
            <details className="wf-opt-group-row">
              <summary>{t('lod.packageBudget', '包体构成')} · {(budget.totalBytes / 1048576).toFixed(1)} MiB</summary>
              <div>{t('lod.meshPayloadSplit', {
                native: (budget.nativeBytes / 1048576).toFixed(2),
                author: (budget.authorBytes / 1048576).toFixed(2),
              })}</div>
              {Object.entries(budget.textureBytesByKind).filter(([, bytes]) => bytes > 0).map(([kind, bytes]) => (
                <div key={kind}>{t(`lod.textureKind.${kind}`)} · {(bytes / 1048576).toFixed(2)} MiB</div>
              ))}
              <div>{Object.entries(budget.lodBytes).filter(([, bytes]) => bytes > 0).map(([key, bytes]) => (
                `${key.startsWith('lod') ? key.toUpperCase() : t(`lod.lodBucket.${key}`)} ${(bytes / 1048576).toFixed(2)} MiB`
              )).join(' · ')}</div>
              {budget.detail ? <div>{t('lod.vertexBudget', {
                vertices: budget.detail.analyzedVertices.toLocaleString(),
                duplicates: budget.detail.duplicateBaseVerticesUpperBound.toLocaleString(),
                orphan: budget.detail.orphanVertices.toLocaleString(),
                morph: (budget.detail.sparseShapeBytes / 1048576).toFixed(2),
              })}</div> : null}
            </details>
          ) : null}
          {texMode === 'exact' && exactCandidates?.length ? (
            <details className="wf-opt-group-row" open>
              <summary>{t('lod.exactCandidates', { count: exactCandidates.length })}</summary>
              {exactCandidates.map((texture) => (
                <div key={texture.path} title={texture.path} style={{ overflowWrap: 'anywhere' }}>
                  {texture.path.split('/').at(-1)} · {texture.width}×{texture.height} · {' '}
                  {texture.eligibleBytes > 0
                    ? `${texture.targetWidth}×${texture.targetHeight} (−${(texture.eligibleBytes / 1048576).toFixed(2)} MiB)`
                    : t('lod.symmetryOnly', '对称，仅报告')}
                </div>
              ))}
            </details>
          ) : null}

          {gateSkipReasons.length ? (
            <div className="wf-opt-group-row">
              <div style={{ fontWeight: 700, marginBottom: 4 }}>
                {t('lod.texSkipTitle', '本模组跳过项')}
              </div>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
                {gateSkipReasons.map((code) => (
                  <span key={code} className="wf-opt-badge">
                    {t(textureSkipReasonKey(code), { defaultValue: code, code })}
                  </span>
                ))}
              </div>
            </div>
          ) : null}
          {optDetailInspecting && !optDetailData ? (
            <div style={{ fontSize: 11, opacity: 0.72 }}>
              {t(
                'lod.texProjectionPending',
                '数值投影仍在校验中：当前仅展示缓存分析结果，待深度分析完成后才会给出预计体积。',
              )}
            </div>
          ) : null}

          <div className="wf-divider" />
          <SectionTitle>{t('lod.texModeTitle', '贴图策略')}</SectionTitle>
          <div className="wf-lod-mode-list">
            {TEXTURE_TIER_ORDER.map((tier) => (
              <button
                key={tier}
                type="button"
                className="wf-lod-mode-option"
                aria-pressed={texMode === tier}
                data-testid={`texture-mode-${tier}`}
                onClick={() => setTexMode(tier)}
              >
                <span className="wf-lod-mode-title">
                  {t(textureTierLabelKey(tier), tier)}
                </span>
                <span className="wf-lod-mode-hint">{t(textureTierHintKey(tier), '')}</span>
              </button>
            ))}
            {(['exact', 'downscale'] as const).map((mode) => (
              <button
                key={mode}
                type="button"
                className="wf-lod-mode-option"
                aria-pressed={texMode === mode}
                data-testid={`texture-mode-${mode}`}
                onClick={() => setTexMode(mode)}
              >
                <span className="wf-lod-mode-title">
                  {mode === 'exact'
                    ? t('lod.texModeExact', '精确贴图缩减（高级）')
                    : t('lod.texModeDownscale', '直接降分辨率（高级）')}
                </span>
                <span className="wf-lod-mode-hint">
                  {mode === 'exact'
                    ? t('lod.texModeExactHint', '仅缩减恒色或重复行列；不重采样、不改 UV')
                    : t('lod.texModeDownscaleHint', '按上限直接硬件缩放，会损失画质')}
                </span>
              </button>
            ))}
          </div>

          {isLossyTextureTier(normalizeTextureTier(texMode)) ? (
            <div className="wf-text-warning" style={{ fontSize: 11, lineHeight: 1.4 }}>
              {t('library.texdiag.lossyWarning', {
                defaultValue: '此预设会把超过 {{cap}} 的贴图降采样；仅在明确接受画质取舍时使用。',
                cap:
                  textureTierCapDim(normalizeTextureTier(texMode)) === 2048
                    ? '2K'
                    : textureTierCapDim(normalizeTextureTier(texMode)) === 1024
                      ? '1K'
                      : '4K',
              })}
            </div>
          ) : null}
          {textureTierIsDisabled(normalizeTextureTier(texMode)) ? (
            <div style={{ fontSize: 11, opacity: 0.72 }}>
              {t('library.texdiag.originalHint', '保持原样：不重写任何贴图文件。')}
            </div>
          ) : null}
          {optData && (texMode === 'downscale' || tierCapDim) ? (
            <div style={{ fontSize: 11, opacity: 0.78 }}>
              {t('lod.texDownscalePreview', {
                defaultValue: '预计影响 {{groups}} 组超过 {{cap}} 的贴图（预览基于已缓存 DDS 头）。',
                groups: optData.textureGroups.filter(
                  (group) =>
                    group.width > (texMode === 'downscale' ? texMaxDim : (tierCapDim ?? 4096)) ||
                    group.height > (texMode === 'downscale' ? texMaxDim : (tierCapDim ?? 4096)),
                ).length,
                cap:
                  texMode === 'downscale'
                    ? texMaxDim === 4096
                      ? '4K'
                      : texMaxDim === 2048
                        ? '2K'
                        : '1K'
                    : (tierCapDim ?? 4096) === 4096
                      ? '4K'
                      : (tierCapDim ?? 4096) === 2048
                        ? '2K'
                        : '1K',
              })}
            </div>
          ) : null}

          {texMode === 'downscale' ? (
            <div>
              <div style={{ fontSize: 11.5, fontWeight: 600, marginBottom: 5 }}>
                {t('lod.texMaxDim', '分辨率上限')}
              </div>
              <div className="wf-lod-choice-grid">
                {([4096, 2048, 1024] as const).map((dim) => (
                  <button
                    key={dim}
                    type="button"
                    className="wf-segment"
                    aria-pressed={texMaxDim === dim}
                    onClick={() => setTexMaxDim(dim)}
                  >
                    {dim === 4096 ? '4K' : dim === 2048 ? '2K' : '1K'}
                  </button>
                ))}
              </div>
            </div>
          ) : null}

          {texMode !== 'exact' && texMode !== 'strict' && texMode !== 'original' ? (
            <div>
              <div style={{ fontSize: 11.5, fontWeight: 600, marginBottom: 5 }}>
                {t('library.texdiag.mipPolicy', 'Mipmap 策略')}
              </div>
              <div className="wf-lod-choice-grid">
                {TEXTURE_MIP_POLICY_ORDER.map((policy) => (
                  <button
                    key={policy}
                    type="button"
                    className="wf-segment"
                    aria-pressed={texMipPolicy === policy}
                    data-testid={`texture-mip-${policy}`}
                    title={t(textureMipPolicyHintKey(policy), '')}
                    onClick={() => setTexMipPolicy(policy)}
                  >
                    {t(textureMipPolicyLabelKey(policy), policy)}
                  </button>
                ))}
              </div>
              <div style={{ fontSize: 11, opacity: 0.72, marginTop: 4 }}>
                {t(textureMipPolicyHintKey(texMipPolicy), '')}
              </div>
            </div>
          ) : null}

          <div className="wf-lod-switches">
            <ToggleRow
              label={t('lod.backupBeforeApply', '优化前备份原文件（支持一键还原）')}
              checked={backupBeforeApply}
              onChange={setBackupBeforeApply}
            />
          </div>

          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
            <button
              type="button"
              className="wf-lod-primary-btn"
              data-testid="texture-apply"
              disabled={
                (atlasMode ? optBusy : optQuickInspecting) ||
                texApplying ||
                texReverting ||
                !optData ||
                Boolean(optQuickError) ||
                (atlasMode && Boolean(optDetailError)) ||
                texMode === 'original'
              }
              onClick={() => void handleOptimizeTextures()}
            >
              {texApplying ? <Spinner size="extra-tiny" /> : t('lod.texApplyBtn', '执行贴图优化')}
            </button>
            {optData?.hasTextureBackup ? (
              <>
                <button
                  type="button"
                  className="wf-lod-secondary-btn"
                  disabled={texApplying || texReverting || texClearing}
                  onClick={() => void handleRevertTextures()}
                >
                  {texReverting ? <Spinner size="extra-tiny" /> : t('lod.texRevertBtn', '还原贴图')}
                </button>
                <button
                  type="button"
                  className="wf-lod-secondary-btn"
                  disabled={texApplying || texReverting || texClearing}
                  onClick={() => void handleClearTexBackup()}
                >
                  {texClearing ? (
                    <Spinner size="extra-tiny" />
                  ) : (
                    t('lod.clearBackupBtn', {
                      defaultValue: '清理备份 ({{mb}} MB)',
                      mb: optData.textureBackupMb.toFixed(1),
                    })
                  )}
                </button>
              </>
            ) : null}
          </div>
        </div>
      )}

      {statusMsg ? (
        <div
          className={`wf-lod-message ${
            statusMsg.tone === 'err'
              ? 'wf-lod-message-err'
              : statusMsg.tone === 'ok'
                ? 'wf-lod-message-ok'
                : ''
          }`}
        >
          {statusMsg.text}
        </div>
      ) : null}
    </div>
  );
}
