/** Glow Flow Studio Tab:
 * - 3 engines (EFF v3 zero-VRAM track, Scheme A directional flipbook, Scheme B ring unidirectional flow)
 * - Smart target part selector with readable names + one-click "Use Selected 3D Part" button
 * - Interactive HotkeyRecorder + Draggable GradientStopEditor with editable %
 * - Contextual Help Guides (?) and live Mask Extractor synced straight to 3D viewport!
 */
import { useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button, Input, Slider, Spinner, Switch, Text } from '@fluentui/react-components';
import { PointerIcon } from '../../components/Icons';
import { StatusPill, StudioSelect } from '../../components/StudioPrimitives';
import { call } from '../../rpc/client';
import { GradientStopEditor } from './GradientStopEditor';
import { HotkeyRecorder } from './HotkeyRecorder';
import { WorkshopConditionPicker } from './WorkshopConditionPicker';
import { WorkshopHelpButton } from './WorkshopHelpButton';
import type {
  WorkshopGlowFlowSpec,
  WorkshopGlowMaskConfig,
  WorkshopInspectResult,
  WorkshopPartInfo,
  WorkshopSpec,
} from './types';

function formatPartOptionLabel(p: WorkshopPartInfo, origTag: string): string {
  const base = p.displayLabel || p.id;
  const tris = p.triangles > 0 ? ` · ${(p.triangles / 1000).toFixed(1)}k` : '';
  const suffix = base !== p.id ? ` (${p.id.slice(-10)})` : '';
  return p.isOfficialBase ? `[${origTag}] ${base}` : `${base}${tris}${suffix}`;
}

export function WorkshopGlowTab({
  info,
  spec,
  selectedPartId,
  variables,
  previewFlowId,
  onPreviewFlowId,
  onMaskPreviewUrl,
  onChangeSpec,
  onToast,
}: {
  info: WorkshopInspectResult | null;
  spec: WorkshopSpec;
  selectedPartId: string;
  variables: Record<string, number>;
  previewFlowId: string;
  onPreviewFlowId: (id: string) => void;
  onMaskPreviewUrl: (flowId: string, dataUrl: string) => void;
  onChangeSpec: (next: WorkshopSpec) => void;
  onToast: (msg: string) => void;
}) {
  const { t } = useTranslation();
  const [activeId, setActiveId] = useState<string>(spec.glowFlows[0]?.id ?? '');
  const [maskBusy, setMaskBusy] = useState(false);
  const [maskPreview, setMaskPreview] = useState<{
    maskDataUrl: string;
    sourceDataUrl: string;
    coveragePct: number;
    width: number;
    height: number;
  } | null>(null);
  const srcImgRef = useRef<HTMLImageElement | null>(null);

  useEffect(() => {
    if (!spec.glowFlows.some((g) => g.id === activeId)) {
      setActiveId(spec.glowFlows[0]?.id ?? '');
    }
  }, [spec.glowFlows, activeId]);

  const activeFlow = useMemo(
    () => spec.glowFlows.find((g) => g.id === activeId) ?? null,
    [spec.glowFlows, activeId],
  );

  const selectedPartObj = useMemo(
    () => info?.parts.find((p) => p.id === selectedPartId) ?? null,
    [info?.parts, selectedPartId],
  );

  const partOptions = useMemo(() => {
    const origTag = t('workshop.tag.officialBase', '原版');
    const lod0 = (info?.parts ?? []).filter((p) => (p.lodLevel ?? 0) === 0);
    const list = lod0.length > 0 ? lod0 : (info?.parts ?? []);
    return list.map((p) => ({
      value: p.id,
      label: formatPartOptionLabel(p, origTag),
    }));
  }, [info?.parts, t]);

  const vramInfo = useMemo(() => {
    if (!activeFlow) return null;
    if (activeFlow.mode === 'v3_track') {
      return { texCount: 0, vramMb: 0 };
    }
    const mb = (activeFlow.steps * activeFlow.resolution * activeFlow.resolution) / (1024 * 1024);
    return { texCount: activeFlow.steps, vramMb: Math.round(mb * 10) / 10 };
  }, [activeFlow]);

  const addFlow = () => {
    const idx = spec.glowFlows.length + 1;
    const id = `Glow${idx}`;
    const targetPartId = selectedPartId || info?.parts[0]?.id || '';
    const flow: WorkshopGlowFlowSpec = {
      id,
      label: `${t('workshop.glow.defaultLabel', '流光效果')} ${idx}`,
      enabled: true,
      mode: 'v3_track',
      partId: targetPartId,
      duration: 3.5,
      steps: 24,
      sampleRate: 60,
      resolution: 1024,
      direction: 'horizontal',
      brightnessMin: 1.0,
      brightnessMax: 2.5,
      toggleKey: 'CTRL+SHIFT+9',
      stops: [
        { pos: 0.0, color: '#ff2a85' },
        { pos: 0.35, color: '#00e5ff' },
        { pos: 0.7, color: '#a855f7' },
      ],
      maskTexturePath: info?.textures[0]?.path || '',
      maskConfig: {
        mode: 'luma',
        threshold: 0.35,
        invert: false,
        keyRgb: [0, 200, 255],
        tolerance: 0.2,
        softness: 0.08,
      },
    };
    onChangeSpec({ ...spec, glowFlows: [...spec.glowFlows, flow] });
    setActiveId(id);
    onPreviewFlowId(id);
  };

  const patchFlow = (patch: Partial<WorkshopGlowFlowSpec>) => {
    if (!activeFlow) return;
    onChangeSpec({
      ...spec,
      glowFlows: spec.glowFlows.map((g) => (g.id === activeFlow.id ? { ...g, ...patch } : g)),
    });
  };

  const patchMask = (patch: Partial<WorkshopGlowMaskConfig>) => {
    if (!activeFlow) return;
    const cur: WorkshopGlowMaskConfig = activeFlow.maskConfig ?? {
      mode: 'luma',
      threshold: 0.35,
      invert: false,
      keyRgb: [255, 255, 255],
      tolerance: 0.2,
      softness: 0.08,
    };
    patchFlow({ maskConfig: { ...cur, ...patch } });
  };

  const removeFlow = (id: string) => {
    onChangeSpec({ ...spec, glowFlows: spec.glowFlows.filter((g) => g.id !== id) });
    onMaskPreviewUrl(id, '');
    if (previewFlowId === id) onPreviewFlowId('');
  };

  const runMaskExtract = async () => {
    if (!info || !activeFlow?.maskTexturePath) return;
    setMaskBusy(true);
    try {
      const cfg = activeFlow.maskConfig ?? {
        mode: 'luma',
        threshold: 0.35,
        invert: false,
        keyRgb: [255, 255, 255] as [number, number, number],
        tolerance: 0.2,
        softness: 0.08,
      };
      const res = (await call('workshop.extractMask', {
        packageDir: info.packageDir,
        texturePath: activeFlow.maskTexturePath,
        mode: cfg.mode,
        threshold: cfg.threshold,
        invert: cfg.invert,
        keyRgb: cfg.keyRgb,
        tolerance: cfg.tolerance,
        softness: cfg.softness,
        previewSize: 384,
      })) as {
        maskDataUrl: string;
        sourceDataUrl: string;
        coveragePct: number;
        width: number;
        height: number;
      };
      setMaskPreview(res);
      onMaskPreviewUrl(activeFlow.id, res.maskDataUrl);
      if (previewFlowId !== activeFlow.id) {
        onPreviewFlowId(activeFlow.id);
      }
    } catch (err) {
      onToast(String(err));
    } finally {
      setMaskBusy(false);
    }
  };

  const handleEyedropperClick = (e: React.MouseEvent<HTMLImageElement>) => {
    const img = srcImgRef.current;
    if (!img) return;
    const rect = img.getBoundingClientRect();
    const rx = Math.max(0, Math.min(1, (e.clientX - rect.left) / Math.max(1, rect.width)));
    const ry = Math.max(0, Math.min(1, (e.clientY - rect.top) / Math.max(1, rect.height)));
    const canvas = document.createElement('canvas');
    canvas.width = img.naturalWidth || 64;
    canvas.height = img.naturalHeight || 64;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    ctx.drawImage(img, 0, 0);
    const px = ctx.getImageData(
      Math.min(canvas.width - 1, Math.floor(rx * canvas.width)),
      Math.min(canvas.height - 1, Math.floor(ry * canvas.height)),
      1,
      1,
    ).data;
    patchMask({ mode: 'color_key', keyRgb: [px[0], px[1], px[2]] });
    onToast(t('workshop.glow.pickedColor', '已吸取颜色 RGB({{r}}, {{g}}, {{b}})', { r: px[0], g: px[1], b: px[2] }));
  };

  const isTargetOfficial = info?.parts.find((p) => p.id === activeFlow?.partId)?.isOfficialBase;

  return (
    <div className="ws-panel-stack">
      <div className="ws-card-head">
        <div className="ws-card-title-group">
          <strong style={{ fontSize: 13 }}>{t('workshop.glow.title', '流光工坊')}</strong>
          <WorkshopHelpButton topic="glow" />
        </div>
        <Button size="small" appearance="primary" onClick={addFlow}>
          + {t('workshop.glow.add', '新建流光')}
        </Button>
      </div>

      {spec.glowFlows.length > 0 ? (
        <div style={{ display: 'flex', gap: 5, flexWrap: 'wrap' }}>
          {spec.glowFlows.map((g) => (
            <button
              key={g.id}
              type="button"
              className="studio-lod-chip"
              data-active={g.id === activeId ? '1' : undefined}
              onClick={() => {
                setActiveId(g.id);
                onPreviewFlowId(g.id);
              }}
            >
              {g.label || g.id}
            </button>
          ))}
        </div>
      ) : null}

      {!activeFlow ? (
        <div className="ws-empty-hint">
          {t('workshop.glow.empty', '点击「新建流光」或从配方页套用霓虹/方向/环形流光模板。')}
        </div>
      ) : (
        <>
          <div className="ws-card">
            {/* Clean 2-Row Header so buttons NEVER wrap or overflow */}
            <div className="ws-flex-row">
              <Input
                size="small"
                style={{ flex: 1, minWidth: 0 }}
                value={activeFlow.label}
                onChange={(_e, d) => patchFlow({ label: d.value })}
              />
              <Button
                size="small"
                appearance={previewFlowId === activeFlow.id ? 'primary' : 'secondary'}
                style={{ whiteSpace: 'nowrap', flexShrink: 0 }}
                onClick={() => onPreviewFlowId(previewFlowId === activeFlow.id ? '' : activeFlow.id)}
              >
                {previewFlowId === activeFlow.id
                  ? t('workshop.glow.stopPreview', '停止预览')
                  : t('workshop.glow.livePreview', '3D 预览')}
              </Button>
              <Button
                size="small"
                appearance="subtle"
                style={{ minWidth: 26, padding: '0 6px', flexShrink: 0 }}
                onClick={() => removeFlow(activeFlow.id)}
                title={t('common.delete', '删除')}
              >
                ×
              </Button>
            </div>

            {/* 3 Engine Modes */}
            <div>
              <span className="ws-field-label">{t('workshop.glow.modeLabel', '流光实现引擎')}</span>
              <div className="ws-mode-cards">
                {(
                  [
                    ['v3_track', t('workshop.glow.modeV3', 'EFF v3'), t('workshop.glow.modeV3Hint', '0 MB · 呼吸彩虹')],
                    ['flipbook_a', t('workshop.glow.modeA', '方案 A'), t('workshop.glow.modeAHint', '方向扫光贴图')],
                    ['geometry_b', t('workshop.glow.modeB', '方案 B'), t('workshop.glow.modeBHint', '环形单向流动')],
                  ] as const
                ).map(([m, title, hint]) => (
                  <button
                    key={m}
                    type="button"
                    className="ws-mode-card"
                    data-active={activeFlow.mode === m ? '1' : undefined}
                    onClick={() => patchFlow({ mode: m })}
                  >
                    <strong>{title}</strong>
                    <span>{hint}</span>
                  </button>
                ))}
              </div>
            </div>

            {/* Smart Target Part Picker + Direct 3D Selection Button */}
            <div style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
              <div className="ws-field-row">
                <span className="ws-field-label">{t('workshop.glow.targetPart', '作用部件')}</span>
                {selectedPartId && selectedPartId !== activeFlow.partId ? (
                  <button
                    type="button"
                    className="ws-inline-pick-btn"
                    onClick={() => {
                      patchFlow({ partId: selectedPartId });
                      onPreviewFlowId(activeFlow.id);
                    }}
                    title={selectedPartObj?.displayLabel || selectedPartId}
                  >
                    <PointerIcon size={11} />
                    <span>
                      {t('workshop.useSelected3d', '用 3D 选中: {{part}}', {
                        part: (selectedPartObj?.displayLabel || selectedPartId).slice(0, 14),
                      })}
                    </span>
                  </button>
                ) : null}
              </div>
              <StudioSelect
                value={activeFlow.partId}
                onChange={(v) => {
                  patchFlow({ partId: v });
                  onPreviewFlowId(activeFlow.id);
                }}
                options={partOptions}
              />
              {isTargetOfficial && activeFlow.mode !== 'v3_track' ? (
                <Text size={100} style={{ color: '#D97706' }}>
                  {t(
                    'workshop.glow.officialBaseHint',
                    '当前所选为官方原版未替换部件，建议使用「EFF v3」模式以原生 [Rule*] 驱动发光。',
                  )}
                </Text>
              ) : null}
            </div>

            {/* Hotkey Recorder */}
            <div className="ws-field-row">
              <span className="ws-field-label">{t('workshop.glow.toggleKey', '切换快捷键')}</span>
              <div style={{ width: 156, flexShrink: 0 }}>
                <HotkeyRecorder
                  value={activeFlow.toggleKey}
                  onChange={(next) => patchFlow({ toggleKey: next })}
                  placeholder="CTRL+SHIFT+9"
                />
              </div>
            </div>

            {/* Conditional Switch State Gate */}
            {(info?.keys.length ?? 0) > 0 ? (
              <WorkshopConditionPicker
                value={activeFlow.whenExpr}
                keys={info?.keys ?? []}
                variables={variables}
                onChange={(nextWhen) => patchFlow({ whenExpr: nextWhen || undefined })}
              />
            ) : null}

            {/* Interactive Gradient Stop Editor (drag pins + editable %) */}
            <GradientStopEditor
              stops={activeFlow.stops}
              onChange={(nextStops) => patchFlow({ stops: nextStops })}
            />

            {/* Timing & Brightness */}
            <div className="ws-slider-block">
              <div className="ws-field-row">
                <span className="ws-field-label">{t('workshop.glow.duration', '循环周期 (秒)')}</span>
                <code className="ws-num-tag">{activeFlow.duration.toFixed(1)}s</code>
              </div>
              <Slider
                size="small"
                min={0.5}
                max={12}
                step={0.5}
                value={activeFlow.duration}
                onChange={(_e, d) => patchFlow({ duration: d.value })}
              />
            </div>

            <div className="ws-two-col">
              <div className="ws-slider-block">
                <div className="ws-field-row">
                  <span className="ws-field-label">{t('workshop.glow.brightMin', '最低亮度')}</span>
                  <code className="ws-num-tag">{activeFlow.brightnessMin.toFixed(1)}</code>
                </div>
                <Slider
                  size="small"
                  min={0}
                  max={4}
                  step={0.1}
                  value={activeFlow.brightnessMin}
                  onChange={(_e, d) => patchFlow({ brightnessMin: d.value })}
                />
              </div>
              <div className="ws-slider-block">
                <div className="ws-field-row">
                  <span className="ws-field-label">{t('workshop.glow.brightMax', '最高亮度')}</span>
                  <code className="ws-num-tag">{activeFlow.brightnessMax.toFixed(1)}</code>
                </div>
                <Slider
                  size="small"
                  min={0.2}
                  max={6}
                  step={0.1}
                  value={activeFlow.brightnessMax}
                  onChange={(_e, d) => patchFlow({ brightnessMax: d.value })}
                />
              </div>
            </div>

            {/* Flipbook / Geometry Parameters + VRAM Estimate */}
            {activeFlow.mode !== 'v3_track' ? (
              <>
                <div className="ws-two-col">
                  <div>
                    <span className="ws-field-label">{t('workshop.glow.direction', '流动方向')}</span>
                    <StudioSelect
                      value={activeFlow.direction}
                      onChange={(v) => patchFlow({ direction: v as WorkshopGlowFlowSpec['direction'] })}
                      options={[
                        { value: 'horizontal', label: t('workshop.glow.dirH', '从左到右') },
                        { value: 'vertical', label: t('workshop.glow.dirV', '从上到下') },
                        { value: 'diagonal', label: t('workshop.glow.dirD', '斜向扫光') },
                        { value: 'radial', label: t('workshop.glow.dirR', '中心扩散') },
                        { value: 'ring', label: t('workshop.glow.dirRing', '环形绕圈') },
                      ]}
                    />
                  </div>
                  <div>
                    <span className="ws-field-label">{t('workshop.glow.resolution', '烘焙分辨率')}</span>
                    <StudioSelect
                      value={String(activeFlow.resolution)}
                      onChange={(v) => patchFlow({ resolution: Number(v) })}
                      options={[
                        { value: '512', label: '512×512' },
                        { value: '1024', label: '1024×1024' },
                        { value: '2048', label: '2048×2048' },
                      ]}
                    />
                  </div>
                </div>
                <div className="ws-slider-block">
                  <div className="ws-field-row">
                    <span className="ws-field-label">{t('workshop.glow.steps', '翻页级数 (N)')}</span>
                    <code className="ws-num-tag">{activeFlow.steps} 帧</code>
                  </div>
                  <Slider
                    size="small"
                    min={8}
                    max={48}
                    step={4}
                    value={activeFlow.steps}
                    onChange={(_e, d) => patchFlow({ steps: d.value })}
                  />
                </div>
              </>
            ) : null}

            {vramInfo ? (
              <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                <StatusPill tone={vramInfo.vramMb === 0 ? 'success' : vramInfo.vramMb > 32 ? 'warning' : 'info'}>
                  {vramInfo.vramMb === 0
                    ? t('workshop.glow.vramZero', '显存增量: 0 MB (纯轨道)')
                    : t('workshop.glow.vramEst', '预估显存: +{{mb}} MB ({{n}} 张 BC7)', {
                        mb: vramInfo.vramMb,
                        n: vramInfo.texCount,
                      })}
                </StatusPill>
              </div>
            ) : null}
          </div>

          {/* Built-in Mask Extractor */}
          <div className="ws-card">
            <div className="ws-card-head">
              <div className="ws-card-title-group">
                <strong style={{ fontSize: 12.5 }}>
                  {t('workshop.glow.maskTitle', '发光遮罩提取器')}
                </strong>
                <WorkshopHelpButton topic="mask" />
              </div>
              <Button
                size="small"
                appearance="secondary"
                style={{ whiteSpace: 'nowrap', flexShrink: 0 }}
                disabled={maskBusy || !activeFlow.maskTexturePath}
                onClick={() => void runMaskExtract()}
              >
                {maskBusy ? <Spinner size="extra-small" /> : t('workshop.glow.extractBtn', '提取预览')}
              </Button>
            </div>
            <div className="ws-two-col">
              <div>
                <span className="ws-field-label">{t('workshop.glow.maskTex', '源贴图')}</span>
                <StudioSelect
                  value={activeFlow.maskTexturePath || ''}
                  onChange={(v) => patchFlow({ maskTexturePath: v })}
                  options={(info?.textures ?? []).map((tx) => ({ value: tx.path, label: tx.path.split('/').pop() || tx.id }))}
                />
              </div>
              <div>
                <span className="ws-field-label">{t('workshop.glow.maskMode', '抠图方式')}</span>
                <StudioSelect
                  value={activeFlow.maskConfig?.mode || 'luma'}
                  onChange={(v) => patchMask({ mode: v as WorkshopGlowMaskConfig['mode'] })}
                  options={[
                    { value: 'luma', label: t('workshop.glow.maskLuma', '亮度阈值') },
                    { value: 'alpha', label: t('workshop.glow.maskAlpha', 'Alpha 通道') },
                    { value: 'color_key', label: t('workshop.glow.maskColorKey', '吸管颜色抠图') },
                    { value: 'existing', label: t('workshop.glow.maskExisting', '使用原发光图') },
                  ]}
                />
              </div>
            </div>

            <div className="ws-two-col" style={{ alignItems: 'center' }}>
              <div className="ws-slider-block">
                <div className="ws-field-row">
                  <span className="ws-field-label">
                    {activeFlow.maskConfig?.mode === 'color_key'
                      ? t('workshop.glow.tolerance', '容差')
                      : t('workshop.glow.threshold', '阈值')}
                  </span>
                  <code className="ws-num-tag">
                    {(activeFlow.maskConfig?.mode === 'color_key'
                      ? activeFlow.maskConfig?.tolerance ?? 0.2
                      : activeFlow.maskConfig?.threshold ?? 0.35
                    ).toFixed(2)}
                  </code>
                </div>
                <Slider
                  size="small"
                  min={0.02}
                  max={0.98}
                  step={0.02}
                  value={
                    activeFlow.maskConfig?.mode === 'color_key'
                      ? activeFlow.maskConfig?.tolerance ?? 0.2
                      : activeFlow.maskConfig?.threshold ?? 0.35
                  }
                  onChange={(_e, d) =>
                    activeFlow.maskConfig?.mode === 'color_key'
                      ? patchMask({ tolerance: d.value })
                      : patchMask({ threshold: d.value })
                  }
                />
              </div>
              <div className="ws-field-row">
                <span className="ws-field-label">{t('workshop.glow.invert', '反转遮罩')}</span>
                <Switch
                  checked={Boolean(activeFlow.maskConfig?.invert)}
                  onChange={(_e, d) => patchMask({ invert: d.checked })}
                />
              </div>
            </div>

            {maskPreview ? (
              <div className="ws-mask-preview-grid">
                <div>
                  <Text size={100} style={{ color: 'var(--studio-text-muted)' }}>
                    {t('workshop.glow.clickEyedropper', '点击原图吸取颜色')}
                  </Text>
                  <img
                    ref={srcImgRef}
                    src={maskPreview.sourceDataUrl}
                    alt="source"
                    className="ws-mask-img"
                    style={{ cursor: 'crosshair' }}
                    onClick={handleEyedropperClick}
                  />
                </div>
                <div>
                  <Text size={100} style={{ color: 'var(--studio-text-muted)' }}>
                    {t('workshop.glow.maskCoverage', '遮罩覆盖 {{pct}}%', { pct: maskPreview.coveragePct })}
                  </Text>
                  <img src={maskPreview.maskDataUrl} alt="mask" className="ws-mask-img" />
                </div>
              </div>
            ) : null}
          </div>
        </>
      )}
    </div>
  );
}
