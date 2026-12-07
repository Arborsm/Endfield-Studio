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
import type { EffLodGenerateResult, EffLodInspectResult } from '../../rpc/schema';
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
import type { PackageModel } from './types';
import { SectionTitle, SliderRow } from './ViewerPanelPrimitives';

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

function fmtBytes(bytes: number): string {
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  if (bytes >= 1024) return `${(bytes / 1024).toFixed(0)} KB`;
  return `${bytes} B`;
}

function categoryMeta(cat: PartCategory, isEn: boolean): { label: string; color: string; bg: string } {
  switch (cat) {
    case 'face':
      return {
        label: isEn ? 'Face' : '脸部',
        color: '#0284C7',
        bg: 'rgba(14, 165, 233, 0.14)',
      };
    case 'hair':
      return {
        label: isEn ? 'Hair' : '头发',
        color: '#9333EA',
        bg: 'rgba(168, 85, 247, 0.14)',
      };
    case 'body':
      return {
        label: isEn ? 'Body' : '身体',
        color: '#D97706',
        bg: 'rgba(245, 158, 11, 0.14)',
      };
    case 'weapon':
      return {
        label: isEn ? 'Weapon' : '武器',
        color: '#475569',
        bg: 'rgba(100, 116, 139, 0.16)',
      };
    case 'effect':
      return {
        label: isEn ? 'VFX' : '特效',
        color: '#0D9488',
        bg: 'rgba(20, 184, 166, 0.14)',
      };
    default:
      return {
        label: isEn ? 'Outfit' : '服装',
        color: '#2563EB',
        bg: 'rgba(37, 99, 235, 0.13)',
      };
  }
}

export interface ViewerLodPanelProps {
  darkGlass: boolean;
  model: PackageModel | null;
  parts: ScenePart[];
  sceneHandle: React.RefObject<EffSceneHandle | null>;
  onReloadPackage?: () => void;
}

export function ViewerLodPanel({
  darkGlass,
  model,
  parts,
  sceneHandle,
  onReloadPackage,
}: ViewerLodPanelProps) {
  const { t, i18n } = useTranslation();
  const isEn = i18n.language.toLowerCase().startsWith('en');

  const [activeLod, setActiveLod] = useState<0 | 1 | 2 | 3>(0);
  const [preset, setPreset] = useState<LodPresetId>('balanced');
  const [ratios, setRatios] = useState<{ 1: number; 2: number; 3: number }>({
    ...LOD_PRESETS.balanced.ratios,
  });
  const [targetError, setTargetError] = useState<number>(LOD_PRESETS.balanced.targetError);
  const [protectFace, setProtectFace] = useState(true);
  const [protectHair, setProtectHair] = useState(true);
  const [lockBorder, setLockBorder] = useState(true);
  const [wireframe, setWireframe] = useState(false);
  const [simulateDistance, setSimulateDistance] = useState(false);
  const [computing, setComputing] = useState(false);
  const [showPartBreakdown, setShowPartBreakdown] = useState(true);

  // Backend inspection + write state
  const [inspecting, setInspecting] = useState(false);
  const [inspectData, setInspectData] = useState<EffLodInspectResult | null>(null);
  const [inspectError, setInspectError] = useState<string | null>(null);
  const [generating, setGenerating] = useState(false);
  const [reverting, setReverting] = useState(false);
  const [statusMsg, setStatusMsg] = useState<{ tone: 'ok' | 'err' | 'info'; text: string } | null>(
    null,
  );

  // Original LOD0 snapshots keyed by part name (captured once per loaded parts array)
  const snapshotsRef = useRef<Map<string, OriginalGeometrySnapshot>>(new Map());
  // Preview results: level -> Map<partName, SimplifiedGeometryResult>
  const resultsRef = useRef<Map<number, Map<string, SimplifiedGeometryResult>>>(new Map());
  const computeSeqRef = useRef(0);
  const [previewVersion, setPreviewVersion] = useState(0);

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

  // Sync wireframe overlay to EffScene
  useEffect(() => {
    sceneHandle.current?.setWireframeOverlay(wireframe);
  }, [wireframe, sceneHandle, primaryParts]);

  // Sync simulated camera distance when toggled or LOD switches
  useEffect(() => {
    if (!simulateDistance) return;
    sceneHandle.current?.setCameraDistanceScale(DISTANCE_BY_LOD[activeLod] ?? 1.0);
  }, [simulateDistance, activeLod, sceneHandle]);

  // Query backend EFF Format 3 LOD metadata when an EFF mod package is loaded
  const isFormat3Eff = Boolean(
    model?.packageDir &&
      model.format === '3' &&
      (!model.ecosystem || model.ecosystem === 'eff'),
  );

  const refreshInspect = useCallback(async () => {
    if (!isFormat3Eff || !model?.packageDir) {
      setInspectData(null);
      setInspectError(null);
      return;
    }
    setInspecting(true);
    setInspectError(null);
    try {
      const res = await call('eff.lod.inspect', { packageDir: model.packageDir });
      setInspectData(res);
    } catch (err) {
      setInspectData(null);
      setInspectError(err instanceof Error ? err.message : String(err));
    } finally {
      setInspecting(false);
    }
  }, [isFormat3Eff, model?.packageDir]);

  useEffect(() => {
    void refreshInspect();
  }, [refreshInspect]);

  // Compute meshoptimizer WASM previews for LOD1/2/3 whenever parameters change (debounced 90ms)
  useEffect(() => {
    if (!primaryParts.length) return;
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
  }, [primaryParts, preset, ratios, targetError, protectFace, protectHair, lockBorder]);

  // Apply the selected LOD's index buffers into the live Three.js BufferGeometries
  useEffect(() => {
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
  }, [activeLod, primaryParts, previewVersion]);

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
      {/* Live 4-tier LOD preview switcher */}
      <div>
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 6 }}>
          <span style={{ fontSize: 11.5, fontWeight: 700, opacity: 0.78 }}>
            {t('lod.livePreview', '实时 LOD 预览 (meshoptimizer)')}
          </span>
          {computing ? <Spinner size="extra-tiny" /> : null}
        </div>
        <div className="wf-lod-tier-grid">
          {([0, 1, 2, 3] as const).map((lvl) => {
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
      <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 6 }}>
        <button
          type="button"
          className={`wf-lod-chip-btn ${wireframe ? 'wf-lod-chip-btn-on' : ''}`}
          onClick={() => setWireframe((v) => !v)}
        >
          {wireframe ? '✓ ' : ''}
          {t('lod.wireframe', '线框叠加')}
        </button>
        <button
          type="button"
          className={`wf-lod-chip-btn ${simulateDistance ? 'wf-lod-chip-btn-on' : ''}`}
          onClick={() => {
            const next = !simulateDistance;
            setSimulateDistance(next);
            if (!next) {
              sceneHandle.current?.fitView();
            }
          }}
        >
          {simulateDistance ? '✓ ' : ''}
          {t('lod.simDistance', '模拟游戏视距')}
        </button>
      </div>

      {/* Preset selector */}
      <SectionTitle>{t('lod.presetTitle', '减面预设')}</SectionTitle>
      <div className="wf-lod-preset-row">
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
            className={`wf-lod-chip-btn ${preset === id ? 'wf-lod-chip-btn-on' : ''}`}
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
        <label className="wf-setting-row">
          <span>{t('lod.protectFace', '保护脸部 / 眼部拓扑')}</span>
          <input
            type="checkbox"
            role="switch"
            checked={protectFace}
            onChange={(e) => setProtectFace(e.target.checked)}
          />
        </label>
        <label className="wf-setting-row">
          <span>{t('lod.protectHair', '头发温和减面 (+20%)')}</span>
          <input
            type="checkbox"
            role="switch"
            checked={protectHair}
            onChange={(e) => setProtectHair(e.target.checked)}
          />
        </label>
        <label className="wf-setting-row">
          <span>{t('lod.lockBorder', '锁定开放边界防裂口')}</span>
          <input
            type="checkbox"
            role="switch"
            checked={lockBorder}
            onChange={(e) => setLockBorder(e.target.checked)}
          />
        </label>
      </div>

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
              const cat = categoryMeta(row.category, isEn);
              const pct =
                row.origTris > 0 ? Math.round((row.curTris / row.origTris) * 100) : 100;
              return (
                <div key={row.name} className="wf-lod-part-row">
                  <span
                    className="wf-lod-cat-pill"
                    style={{ color: cat.color, background: cat.bg }}
                  >
                    {cat.label}
                  </span>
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
      <div
        className="wf-lod-disk-box"
        style={{
          background: darkGlass ? 'rgba(255,255,255,0.05)' : 'rgba(15,23,42,0.04)',
          borderColor: darkGlass ? 'rgba(255,255,255,0.12)' : 'rgba(15,23,42,0.1)',
        }}
      >
        {isFormat3Eff ? (
          <>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6 }}>
              <span style={{ fontSize: 11.5, fontWeight: 700 }}>
                {t('lod.diskStatus', '模组磁盘状态')}
              </span>
              {inspecting ? (
                <Spinner size="extra-tiny" />
              ) : inspectError ? (
                <span
                  className="wf-lod-status-tag"
                  style={{ color: '#EF4444', background: 'rgba(239, 68, 68, 0.12)' }}
                >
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
              <div style={{ fontSize: 11, color: '#EF4444', lineHeight: 1.45 }}>
                {/method not found|unknown method|-32601/i.test(inspectError)
                  ? t(
                      'lod.staleBackend',
                      '后端服务尚未加载 LOD 接口（请重启桌面端 / 重新启动 dev 服务），实时预览仍可正常使用。',
                    )
                  : `${t('lod.inspectFailed', '读取模组 LOD 状态失败：')}${inspectError}`}
              </div>
            ) : null}

            {inspectData && !inspectData.meshoptAvailable ? (
              <div style={{ fontSize: 11, color: '#EF4444', lineHeight: 1.4 }}>
                {t(
                  'lod.missingMeshopt',
                  '未找到原生 eff_meshopt 动态库，无法写入磁盘 LOD 网格。',
                )}
              </div>
            ) : null}

            {inspectData && !inspectData.hasOfficialSource ? (
              <div style={{ fontSize: 11, color: '#D97706', lineHeight: 1.4 }}>
                {t(
                  'lod.missingSource',
                  '未找到该角色的官方解包 .eff 源包，无法写入原生 Format 3 LOD 网格（仍可实时预览）。',
                )}
              </div>
            ) : null}

            {inspectData &&
            inspectData.hasOfficialSource &&
            inspectData.availableLodLevels.every((lvl) => lvl === 0) ? (
              <div style={{ fontSize: 11, color: '#D97706', lineHeight: 1.4 }}>
                {t(
                  'lod.noTargetLods',
                  '官方源包中该模型仅包含 LOD0，无 LOD1~3 目标槽位。',
                )}
              </div>
            ) : null}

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
                  onClick={() => void refreshInspect()}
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

        {statusMsg ? (
          <div
            style={{
              fontSize: 11.5,
              lineHeight: 1.45,
              marginTop: 6,
              padding: '6px 8px',
              borderRadius: 6,
              color:
                statusMsg.tone === 'err'
                  ? '#EF4444'
                  : statusMsg.tone === 'ok'
                    ? '#16A34A'
                    : 'inherit',
              background:
                statusMsg.tone === 'err'
                  ? 'rgba(239, 68, 68, 0.10)'
                  : statusMsg.tone === 'ok'
                    ? 'rgba(22, 163, 74, 0.10)'
                    : 'rgba(59, 130, 246, 0.10)',
            }}
          >
            {statusMsg.text}
          </div>
        ) : null}
      </div>
    </div>
  );
}
