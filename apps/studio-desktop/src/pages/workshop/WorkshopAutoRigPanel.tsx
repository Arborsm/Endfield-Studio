/** Manual fine-tuning panel for native EFFPHYS v5 Auto-Rig / Auto-Weight cloth physics. */
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from '@tanstack/react-router';
import { Button, Checkbox, Slider, Spinner, Switch, Text } from '@fluentui/react-components';
import { StatusPill, StudioSelect } from '../../components/StudioPrimitives';
import { call } from '../../rpc/client';
import type {
  AiRiggingStatusResult,
  AutoRigDetectResult,
  AutoRigSolveResult,
} from '../../rpc/schema';
import type { SkirtPreviewOptions } from '../../viewer/skirtPreview';

export function WorkshopAutoRigPanel({
  packageDir,
  selectedPartId,
  detectResult,
  solution,
  previewOptions,
  onDetectResult,
  onSolution,
  onPreviewOptions,
  onApplied,
  onToast,
}: {
  packageDir: string;
  selectedPartId: string;
  detectResult: AutoRigDetectResult | null;
  solution: AutoRigSolveResult | null;
  previewOptions: SkirtPreviewOptions;
  onDetectResult: (res: AutoRigDetectResult | null) => void;
  onSolution: (res: AutoRigSolveResult | null) => void;
  onPreviewOptions: (patch: Partial<SkirtPreviewOptions>) => void;
  onApplied: () => void;
  onToast: (msg: string, tone?: 'info' | 'success' | 'warning' | 'error') => void;
}) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const [garmentType, setGarmentType] = useState<'skirt' | 'long_skirt' | 'sleeve' | 'coat' | 'ribbon' | 'hair'>('skirt');
  const [engine, setEngine] = useState<'auto' | 'ai_skinning' | 'geometry' | 'ai_full'>('auto');
  const [aiModelId, setAiModelId] = useState<string>('unirig-skin-v1');
  const [aiRigStatus, setAiRigStatus] = useState<AiRiggingStatusResult | null>(null);
  const [partId, setPartId] = useState<string>(selectedPartId);
  const [selectedComps, setSelectedComps] = useState<number[]>([]);
  const [chainCount, setChainCount] = useState<number>(12);
  const [segments, setSegments] = useState<number>(3);
  const [connectionMode, setConnectionMode] = useState<string>('auto');
  const [smoothness, setSmoothness] = useState<number>(0.65);
  const [physicsStyle, setPhysicsStyle] = useState<string>('standard_skirt');
  const [colliderMarginMm, setColliderMarginMm] = useState<number>(10);
  const [waistHeight, setWaistHeight] = useState<number | null>(null);
  const [freeHeight, setFreeHeight] = useState<number | null>(null);
  const [stripLegWeights, setStripLegWeights] = useState<boolean>(true);
  const [allowNative, setAllowNative] = useState(true);
  const [syncInnerLining, setSyncInnerLining] = useState<boolean>(true);
  const [busy, setBusy] = useState<'detect' | 'solve' | 'apply' | ''>('');
  const [audit, setAudit] = useState('');

  useEffect(() => {
    let alive = true;
    void call('deps.aiRigging.status', { probeHardware: true })
      .then((res) => {
        if (!alive) return;
        setAiRigStatus(res);
        const readyModel = (res.models ?? []).find(
          (m) => m.installed && (m.id === 'unirig-skin-v1' || m.id === 'unirig-full-v1'),
        );
        if (res.runtime?.installed && readyModel) {
          setAiModelId(readyModel.id);
        }
      })
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, []);

  useEffect(() => {
    if (selectedPartId && !partId) {
      setPartId(selectedPartId);
    }
  }, [selectedPartId, partId]);

  useEffect(() => {
    if (detectResult) {
      setPartId(detectResult.partId);
      setSelectedComps(detectResult.recommendedComponentIds ?? []);
      setWaistHeight(detectResult.suggestedWaistHeight);
      setFreeHeight(detectResult.suggestedFreeHeight);
    }
  }, [detectResult]);

  const handleDetect = async (overridePart?: string) => {
    if (!packageDir) return;
    setBusy('detect');
    try {
      const res = await call('workshop.autorig.detect', {
        packageDir,
        partId: overridePart ?? partId,
        garmentType,
        renderContactSheet: false,
      });
      onDetectResult(res);
      setPartId(res.partId);
      setSelectedComps(res.recommendedComponentIds ?? []);
      setWaistHeight(res.suggestedWaistHeight);
      setFreeHeight(res.suggestedFreeHeight);
      onToast(
        t('workshop.autorig.detected', '已识别 {{part}}（推荐 {{count}} 个连通片）', {
          part: res.partId,
          count: res.recommendedComponentIds.length,
        }),
        'info',
      );
    } catch (err) {
      onToast(String(err), 'error');
    } finally {
      setBusy('');
    }
  };

  const handleSolve = async () => {
    if (!packageDir) return;
    setBusy('solve');
    setAudit('');
    try {
      const res = await call('workshop.autorig.solve', {
        packageDir,
        partId: partId || detectResult?.partId || '',
        componentIds: selectedComps.length ? selectedComps : undefined,
        garmentType,
        engine,
        aiModelId,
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
      if (res.engineNote) {
        onToast(res.engineNote, 'warning');
      } else {
        onToast(
          t('workshop.autorig.solved', '求解完成：{{bones}} 根骨链 · 体检 {{grade}} ({{ms}}ms)', {
            bones: res.rig.bones.length,
            grade: res.evaluation.grade.toUpperCase(),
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
      const {auditCloth} = await import('./clothAudit');
      let current = solution;
      setAudit('');
      for (let attempt=0; attempt<3; attempt++) {
        const solutionPath = current.solutionPath;
        const staged = await call('workshop.autorig.apply', {solutionPath,stageOnly:true});
        const motion = await auditCloth(current.packageDir, staged.targetDir);
        const res = await call('workshop.autorig.apply', {solutionPath,candidateId:staged.candidateId,motion});
        if (res.ok) {
          onToast(t('workshop.autorig.applied'), 'success');
          onApplied();
          return;
        }
        const details = res.motion?.reasons.join('\n') ?? '';
        const retry = current.retryParams ?? solution.retryParams;
        const hasOuter = current.layers.some(l => l.role === 'outer' && l.affectedVertices > 0);
        if (!retry || attempt === 2 || (attempt === 1 && !(allowNative && hasOuter))) {
          setAudit(`${t('workshop.autorig.rejected')}\n${details}`);
          onToast(t('workshop.autorig.rejected'), 'warning');
          return;
        }
        setAudit(`${t(attempt === 1 ? 'workshop.autorig.nativeRetry' : 'workshop.autorig.retry')}\n${details}`);
        current = await call('workshop.autorig.solve', {...retry,
          preserveNative: attempt === 1});
        onSolution(current);
      }
    } catch (err) {
      setAudit(`${t('workshop.autorig.rejected')}\n${String(err)}`);
      onToast(String(err), 'error');
    } finally {
      setBusy('');
    }
  };

  const toggleComp = (cid: number) => {
    setSelectedComps((prev) => (prev.includes(cid) ? prev.filter((x) => x !== cid) : [...prev, cid]));
  };

  const ev = solution?.evaluation;

  return (
    <div className="ws-panel-stack">
      <div className="ws-card">
        <div className="ws-card-head">
          <strong style={{ fontSize: 12.5 }}>
            {t('workshop.autorig.step1', '1. 选区与部位识别')}
          </strong>
          <Button
            size="small"
            appearance="primary"
            disabled={Boolean(busy) || !packageDir}
            onClick={() => void handleDetect('')}
          >
            {busy === 'detect' ? <Spinner size="extra-small" /> : t('workshop.autorig.detectBtn', '自动识别')}
          </Button>
        </div>

        <div className="ws-two-col">
          <div>
            <span className="ws-field-label">{t('workshop.autorig.garmentType', '部位类型')}</span>
            <StudioSelect
              value={garmentType}
              onChange={(v) => setGarmentType(v as 'skirt' | 'long_skirt' | 'sleeve' | 'coat' | 'ribbon' | 'hair')}
              options={[
                { value: 'skirt', label: t('workshop.autorig.typeSkirt', '裙摆（解除绑腿）') },
                { value: 'long_skirt', label: t('workshop.autorig.typeLongSkirt', '长裙 / 落地礼服（含小腿胶囊）') },
                { value: 'sleeve', label: t('workshop.autorig.typeSleeve', '宽袖摆 / 振袖 / 广袖') },
                { value: 'coat', label: t('workshop.autorig.typeCoat', '大衣 / 披风下摆') },
                { value: 'ribbon', label: t('workshop.autorig.typeRibbon', '飘带 / 丝带') },
                { value: 'hair', label: t('workshop.autorig.typeHair', '长发 / 马尾') },
              ]}
            />
          </div>
          <div>
            <span className="ws-field-label">{t('workshop.autorig.engine', '权重引擎')}</span>
            <StudioSelect
              value={engine}
              onChange={(v) => setEngine(v as 'auto' | 'ai_skinning' | 'geometry' | 'ai_full')}
              options={[
                { value: 'auto', label: t('workshop.autorig.engineAuto', '自动优选（有本地 AI 优先用 GPU）') },
                { value: 'ai_skinning', label: t('workshop.autorig.engineAiSkin', '本地 UniRig AI 权重') },
                { value: 'geometry', label: t('workshop.autorig.engineGeo', '内置几何扩散（纯 CPU）') },
                { value: 'ai_full', label: t('workshop.autorig.engineAiFull', '本地 AI 骨架+权重') },
              ]}
            />
          </div>
        </div>

        {(() => {
          if (!aiRigStatus) return null;
          const readyUnirig =
            Boolean(aiRigStatus.runtime?.installed) &&
            (aiRigStatus.models ?? []).some(
              (m) => m.installed && (m.id === 'unirig-skin-v1' || m.id === 'unirig-full-v1'),
            );
          const gpuName = aiRigStatus.hardware?.gpus?.[0]?.name || '';
          const hasGpu = Boolean(aiRigStatus.hardware?.hasNvidia || aiRigStatus.hardware?.directmlCandidate);
          if (readyUnirig) {
            return (
              <div
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  gap: 8,
                  padding: '6px 9px',
                  borderRadius: 6,
                  border: '1px solid var(--studio-border)',
                  background: 'var(--studio-card-subtle)',
                  fontSize: 11.5,
                }}
              >
                <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                  <StatusPill tone="success">
                    {t('workshop.autorig.aiReadyBadge', 'UniRig GPU 优先')}
                  </StatusPill>
                  <Text size={100} style={{ color: 'var(--studio-text-muted)' }}>
                    {t(
                      'workshop.autorig.aiReadyHint',
                      '已检测到本机 UniRig 运行时（{{device}}），将优先使用神经网络刷权重。',
                      { device: gpuName || aiRigStatus.runtime.backend || 'GPU' },
                    )}
                  </Text>
                </div>
              </div>
            );
          }
          if (hasGpu) {
            return (
              <div
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  gap: 8,
                  flexWrap: 'wrap',
                  padding: '7px 9px',
                  borderRadius: 6,
                  border: '1px solid var(--studio-warning-border, rgba(245, 158, 11, 0.45))',
                  background: 'var(--studio-warning-bg, rgba(245, 158, 11, 0.08))',
                  fontSize: 11.5,
                }}
              >
                <Text size={100} style={{ flex: 1, minWidth: 180 }}>
                  {t(
                    'workshop.autorig.downloadGpuHint',
                    '检测到可用显卡（{{gpu}}），但本地 UniRig 权重尚未下载，当前暂用 CPU 几何引擎。下载后将自动优先启用 GPU 神经网络蒙皮。',
                    {
                      gpu: gpuName
                        ? `${gpuName}${aiRigStatus.hardware.vramGb ? ` · ${aiRigStatus.hardware.vramGb}GB` : ''}`
                        : aiRigStatus.hardware.recommendedBackend.toUpperCase(),
                    },
                  )}
                </Text>
                <Button
                  size="small"
                  appearance="primary"
                  onClick={() => void navigate({ to: '/deps', search: { tab: 'models' } as never })}
                >
                  {t('workshop.autorig.downloadAiBtn', '前往下载 UniRig →')}
                </Button>
              </div>
            );
          }
          return null;
        })()}

        {engine !== 'geometry' ? (
          <div>
            <span className="ws-field-label">{t('workshop.autorig.aiModel', '本地 AI 模型')}</span>
            <StudioSelect
              value={aiModelId}
              onChange={setAiModelId}
              options={[
                { value: 'unirig-skin-v1', label: 'UniRig Skinning (v1)' },
                { value: 'unirig-full-v1', label: 'UniRig Full (v1)' },
                { value: 'magicarticulate-skin-v1', label: 'MagicArticulate (v1)' },
              ]}
            />
          </div>
        ) : null}

        {detectResult?.partCandidates?.length ? (
          <div>
            <span className="ws-field-label">{t('workshop.autorig.targetPart', '目标部件')}</span>
            <StudioSelect
              value={partId}
              onChange={(v) => {
                setPartId(v);
                void handleDetect(v);
              }}
              options={detectResult.partCandidates.map((p) => ({
                value: p.partId,
                label: `${p.partId} (${p.vertices}v)`,
              }))}
            />
          </div>
        ) : null}

        {detectResult?.components?.length ? (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 4, maxHeight: 150, overflowY: 'auto' }}>
            <span className="ws-field-label">
              {t('workshop.autorig.components', '连通片选区（勾选需要加骨的裙片）')}
            </span>
            {detectResult.components.slice(0, 12).map((c) => (
              <div
                key={c.id}
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  gap: 6,
                  fontSize: 11.5,
                }}
              >
                <Checkbox
                  checked={selectedComps.includes(c.id)}
                  onChange={() => toggleComp(c.id)}
                  label={`#${c.id} · ${c.weldedVertices}v${c.isInnerLining ? ' [内衬]' : ''}`}
                />
                <div style={{ display: 'flex', gap: 4 }}>
                  {c.legWeightShare >= 0.2 ? (
                    <StatusPill tone="warning">
                      {t('workshop.autorig.legBound', '绑腿')} {Math.round(c.legWeightShare * 100)}%
                    </StatusPill>
                  ) : null}
                  <StatusPill tone="neutral">{c.suggestedConnectionMode}</StatusPill>
                </div>
              </div>
            ))}
          </div>
        ) : null}
      </div>

      <div className="ws-card">
        <div className="ws-card-head">
          <strong style={{ fontSize: 12.5 }}>
            {t('workshop.autorig.step2', '2. 骨架链、权重与碰撞参数')}
          </strong>
          <Button
            size="small"
            appearance="primary"
            disabled={Boolean(busy) || !packageDir}
            onClick={() => void handleSolve()}
          >
            {busy === 'solve' ? <Spinner size="extra-small" /> : t('workshop.autorig.solveBtn', '生成预览')}
          </Button>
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
          <div>
            <span className="ws-field-label">{t('workshop.autorig.connectionMode', '布面连接方式')}</span>
            <StudioSelect
              value={connectionMode}
              onChange={setConnectionMode}
              options={[
                { value: 'auto', label: t('workshop.autorig.modeAuto', '自动判别') },
                { value: 'closed_surface', label: t('workshop.autorig.modeClosed', '闭合布面（圆筒裙）') },
                { value: 'open_surface', label: t('workshop.autorig.modeOpen', '开放布面（开叉/前后摆）') },
                { value: 'chain', label: t('workshop.autorig.modeChain', '独立骨链（飘带）') },
              ]}
            />
          </div>
          <div>
            <span className="ws-field-label">{t('workshop.autorig.style', '物理手感预设')}</span>
            <StudioSelect
              value={physicsStyle}
              onChange={setPhysicsStyle}
              options={[
                { value: 'sheer_pleated', label: t('workshop.autorig.styleSheer', '轻盈百褶 / 纱裙') },
                { value: 'standard_skirt', label: t('workshop.autorig.styleStandard', '标准日常裙摆') },
                { value: 'long_gown', label: t('workshop.autorig.styleLongGown', '垂坠长裙 / 落地礼服') },
                { value: 'wide_sleeve', label: t('workshop.autorig.styleWideSleeve', '宽袖摆 / 振袖 / 广袖') },
                { value: 'structured_gown', label: t('workshop.autorig.styleGown', '挺括礼服 / 披风') },
              ]}
            />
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
              <span className="ws-field-label">{t('workshop.autorig.colliderMargin', '大腿胶囊余量')}</span>
              <code className="ws-num-tag">+{colliderMarginMm}mm</code>
            </div>
            <Slider size="small" min={0} max={24} step={1} value={colliderMarginMm} onChange={(_e, d) => setColliderMarginMm(d.value)} />
          </div>
        </div>

        <div className="ws-two-col">
          <div className="ws-field-row">
            <span className="ws-field-label">{t('workshop.autorig.stripLeg', '清除大腿骨权重')}</span>
            <Switch checked={stripLegWeights} onChange={(_e, d) => setStripLegWeights(d.checked)} />
          </div>
          <Checkbox checked={allowNative} onChange={(_, d) => setAllowNative(!!d.checked)}
            label={t('workshop.autorig.allowNative')} />
          <div className="ws-field-row">
            <span className="ws-field-label">{t('workshop.autorig.syncInner', '同步内外双面壳')}</span>
            <Switch checked={syncInnerLining} onChange={(_e, d) => setSyncInnerLining(d.checked)} />
          </div>
        </div>
      </div>

      {/* 3D Preview & Evaluation Scorecard */}
      {solution && ev ? (
        <div className="ws-card">
          <div className="ws-card-head">
            <strong style={{ fontSize: 12.5 }}>
              {t('workshop.autorig.evalTitle', '3. 3D 预览与跑步体检')}
            </strong>
            <StatusPill tone={ev.grade === 'pass' ? 'success' : ev.grade === 'warn' ? 'warning' : 'error'}>
              {ev.grade.toUpperCase()}
            </StatusPill>
          </div>

          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: 6, fontSize: 11 }}>
            <div className="ws-sub-item" style={{ padding: '6px 8px' }}>
              <div style={{ opacity: 0.7 }}>{t('workshop.autorig.metricLeg', '残留腿骨')}</div>
              <strong>{(ev.residualLegWeightMean * 100).toFixed(1)}%</strong>
            </div>
            <div className="ws-sub-item" style={{ padding: '6px 8px' }}>
              <div style={{ opacity: 0.7 }}>{t('workshop.autorig.metricSmooth', '边跳变 P95')}</div>
              <strong>{ev.weightSmoothnessP95Delta.toFixed(2)}</strong>
            </div>
            <div className="ws-sub-item" style={{ padding: '6px 8px' }}>
              <div style={{ opacity: 0.7 }}>{t('workshop.autorig.metricPen', '跑步穿透')}</div>
              <strong>{ev.runningSimulation.maxPenetrationMm.toFixed(1)} mm</strong>
            </div>
          </div>

          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
            <Checkbox
              checked={previewOptions.showBones}
              onChange={(_e, d) => onPreviewOptions({ showBones: Boolean(d.checked) })}
              label={t('workshop.autorig.visBones', '骨链')}
            />
            <Checkbox
              checked={previewOptions.showColliders}
              onChange={(_e, d) => onPreviewOptions({ showColliders: Boolean(d.checked) })}
              label={t('workshop.autorig.visColliders', '碰撞胶囊')}
            />
            <Checkbox
              checked={previewOptions.showHeightRings}
              onChange={(_e, d) => onPreviewOptions({ showHeightRings: Boolean(d.checked) })}
              label={t('workshop.autorig.visRings', '腰线环')}
            />
            <Checkbox
              checked={previewOptions.showHeatmap}
              onChange={(_e, d) => onPreviewOptions({ showHeatmap: Boolean(d.checked) })}
              label={t('workshop.autorig.visHeatmap', '权重热力图')}
            />
            <Checkbox
              checked={previewOptions.simulatePhysics}
              onChange={(_e, d) => onPreviewOptions({ simulatePhysics: Boolean(d.checked) })}
              label={t('workshop.autorig.visSim', '动态摆动')}
            />
          </div>

          <Text size={200}>{t('workshop.autorig.layers', {count:solution.layers.length,
            vertices:solution.layers.reduce((sum,l) => sum+l.affectedVertices,0)})}</Text>
          {audit && <Text role="status" style={{whiteSpace:'pre-wrap',overflowWrap:'anywhere'}}>{audit}</Text>}
          {ev.hints.map((h, idx) => (
            <Text key={idx} size={100} style={{ color: 'var(--studio-text-muted)' }}>
              • {h}
            </Text>
          ))}

          <Button
            size="medium"
            appearance="primary"
            disabled={Boolean(busy)}
            onClick={() => void handleApply()}
          >
            {busy === 'apply' ? (
              <>
                <Spinner size="extra-small" /> {t('workshop.autorig.applying', '正在通过 EFF_Blender 编包写回...')}
              </>
            ) : (
              t('workshop.autorig.applyBtn', '应用到 Mod（自动备份 · 写回 EFFPHYS v5）')
            )}
          </Button>
        </div>
      ) : null}
    </div>
  );
}
