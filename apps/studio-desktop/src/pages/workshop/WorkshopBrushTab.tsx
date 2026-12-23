/**
 * Unified 3D Brush Layers & Overview Inspector Tab (`画笔`):
 * Displays every painted UV layer across all parts and channels with:
 * - Checkerboard UV mask thumbnail previews
 * - Part display label, channel badge, and exact DDS bake target (`_EmissionMap`, `_BaseMap`, `_MetallicGlossMap`)
 * - Inline blend / opacity mode switchers (live 3D update + Undo/Redo)
 * - Jump-to-paint & per-layer delete actions (all Undo/Redo-backed)
 */
import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button, Text } from '@fluentui/react-components';
import { BrushIcon } from '../../components/Icons';
import { StatusPill } from '../../components/StudioPrimitives';
import type { BrushChannel, BrushToolMode, PaintedLayerRecord, WorkshopBrushSettings } from '../../viewer/workshopBrush';
import { normalizeScenePartKey } from '../../viewer/workshopOverlay';
import type { WorkshopInspectResult, WorkshopSpec } from './types';
import { WorkshopHelpButton } from './WorkshopHelpButton';

type FilterChannel = 'all' | BrushChannel;

const CHANNEL_META: Record<
  BrushChannel,
  { labelKey: string; fallback: string; tone: 'accent' | 'info' | 'success' | 'neutral'; target: string }
> = {
  glow_mask: {
    labelKey: 'workshop.brush.glowMask',
    fallback: '发光遮罩',
    tone: 'accent',
    target: '_EmissionMap (BC7)',
  },
  opacity: {
    labelKey: 'workshop.brush.opacity',
    fallback: '局部透明',
    tone: 'info',
    target: '_BaseMap Alpha (BC7)',
  },
  color: {
    labelKey: 'workshop.brush.color',
    fallback: '局部涂装',
    tone: 'success',
    target: '_BaseMap RGB (BC7)',
  },
  pbr_gloss: {
    labelKey: 'workshop.brush.pbr',
    fallback: '金属/高光',
    tone: 'neutral',
    target: '_MetallicGlossMap (BC7)',
  },
};

export function WorkshopBrushTab({
  info,
  spec,
  brushActive,
  brushSettings,
  onToggleBrushMode,
  onSelectToolMode,
  onFocusLayer,
  onUpdateLayer,
  onDeleteLayer,
  onClearAll,
}: {
  info: WorkshopInspectResult | null;
  spec: WorkshopSpec;
  brushActive: boolean;
  brushSettings: WorkshopBrushSettings;
  onToggleBrushMode: () => void;
  onSelectToolMode: (mode: BrushToolMode) => void;
  onFocusLayer: (partId: string, channel: BrushChannel) => void;
  onUpdateLayer: (layerId: string, patch: Partial<PaintedLayerRecord>) => void;
  onDeleteLayer: (layerId: string) => void;
  onClearAll: () => void;
}) {
  const { t } = useTranslation();
  const [filter, setFilter] = useState<FilterChannel>('all');

  const layers = spec.paintedTextures ?? [];

  const partLabelMap = useMemo(() => {
    const map = new Map<string, string>();
    for (const p of info?.parts ?? []) {
      const label = p.displayLabel || p.id;
      map.set(p.id, label);
      if (p.sceneName) map.set(p.sceneName, label);
      map.set(normalizeScenePartKey(p.id), label);
    }
    return map;
  }, [info?.parts]);

  const counts = useMemo(() => {
    const c: Record<FilterChannel, number> = {
      all: layers.length,
      glow_mask: 0,
      opacity: 0,
      color: 0,
      pbr_gloss: 0,
    };
    for (const l of layers) {
      c[l.channel] = (c[l.channel] ?? 0) + 1;
    }
    return c;
  }, [layers]);

  const uniquePartCount = useMemo(() => new Set(layers.map((l) => l.partId)).size, [layers]);

  const visibleLayers = useMemo(
    () => (filter === 'all' ? layers : layers.filter((l) => l.channel === filter)),
    [layers, filter],
  );

  const filterOptions: ReadonlyArray<[FilterChannel, string]> = [
    ['all', t('workshop.brushPanel.all', '全部')],
    ['glow_mask', t('workshop.brush.glowMask', '发光')],
    ['opacity', t('workshop.brush.opacity', '透明')],
    ['color', t('workshop.brush.color', '涂装')],
    ['pbr_gloss', t('workshop.brush.pbr', '质感')],
  ];

  return (
    <div className="ws-tab-stack">
      <div className="ws-card">
        <div className="ws-card-head">
          <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
            <Text weight="semibold" size={300}>
              {t('workshop.brushPanel.title', '3D 贴图画笔图层')}
            </Text>
            <WorkshopHelpButton topic="material" />
          </div>
          <Button
            size="small"
            appearance={brushActive ? 'primary' : 'secondary'}
            icon={<BrushIcon size={13} />}
            onClick={onToggleBrushMode}
          >
            {brushActive
              ? t('workshop.brushPanel.paintingNow', '正在绘制')
              : t('workshop.brushPanel.startPaint', '启用画笔')}
          </Button>
        </div>

        <div className="ws-brush-summary-row">
          <StatusPill tone={layers.length > 0 ? 'accent' : 'neutral'}>
            {t('workshop.brushPanel.layerCount', '{{count}} 个图层', { count: layers.length })}
          </StatusPill>
          <StatusPill tone="neutral">
            {t('workshop.brushPanel.partCount', '{{count}} 个部件', { count: uniquePartCount })}
          </StatusPill>
          <StatusPill tone="info">
            {t(CHANNEL_META[brushSettings.channel].labelKey, CHANNEL_META[brushSettings.channel].fallback)}
            {brushSettings.eraser ? ` · ${t('workshop.brush.eraser', '橡皮')}` : ''}
          </StatusPill>
        </div>

        <div className="ws-brush-quick-modes">
          {(
            [
              ['island_mesh', t('workshop.brush.modeIsland', '零件填充')],
              ['island_uv', t('workshop.brush.modeUv', 'UV 岛填充')],
              ['dab', t('workshop.brush.modeDab', '精细画笔')],
              ['fill_part', t('workshop.brush.modePart', '整件填充')],
            ] as ReadonlyArray<[BrushToolMode, string]>
          ).map(([mode, lbl]) => (
            <button
              key={mode}
              type="button"
              className="ws-switch-val-btn"
              data-active={brushActive && brushSettings.toolMode === mode ? '1' : undefined}
              onClick={() => onSelectToolMode(mode)}
            >
              {lbl}
            </button>
          ))}
        </div>

        <div className="ws-brush-filter-row">
          {filterOptions.map(([ch, lbl]) => (
            <button
              key={ch}
              type="button"
              className="ws-switch-val-btn"
              data-active={filter === ch ? '1' : undefined}
              onClick={() => setFilter(ch)}
            >
              {lbl} ({counts[ch]})
            </button>
          ))}
        </div>
      </div>

      {visibleLayers.length === 0 ? (
        <div className="ws-card">
          <div className="ws-empty-hint" style={{ padding: '14px 8px' }}>
            {layers.length === 0
              ? t(
                  'workshop.brushPanel.empty',
                  '尚未绘制任何贴图图层。点击上方「启用画笔」后，直接在 3D 模型表面左键涂抹即可生成局部发光、透明、涂装或金属/高光图层，保存时自动烘焙为 BC7 DDS。',
                )
              : t('workshop.brushPanel.emptyFilter', '当前通道下没有绘制图层。')}
          </div>
        </div>
      ) : (
        visibleLayers.map((layer) => {
          const meta = CHANNEL_META[layer.channel];
          const partLabel =
            partLabelMap.get(layer.partId) ||
            partLabelMap.get(normalizeScenePartKey(layer.partId)) ||
            layer.partId;
          return (
            <div key={layer.id} className="ws-card ws-brush-layer-card">
              <div className="ws-brush-layer-top">
                <div
                  className="ws-brush-thumb"
                  title={t('workshop.brushPanel.uvPreview', 'UV 空间绘制遮罩预览 (512×512)')}
                >
                  <img src={layer.dataUrl} alt={layer.id} />
                </div>
                <div className="ws-brush-layer-info">
                  <div className="ws-brush-layer-head">
                    <strong className="ws-row-title" title={partLabel}>
                      {partLabel}
                    </strong>
                    <StatusPill tone={meta.tone} style={{ height: 18, fontSize: 10 }}>
                      {t(meta.labelKey, meta.fallback)}
                    </StatusPill>
                  </div>
                  <div className="ws-row-sub" title={layer.partId}>
                    {layer.partId}
                  </div>
                  <div className="ws-brush-layer-target">
                    {t('workshop.brushPanel.bakeTarget', '烘焙目标')}: <code>{meta.target}</code>
                  </div>
                </div>
              </div>

              <div className="ws-brush-layer-actions">
                {layer.channel === 'opacity' ? (
                  <button
                    type="button"
                    className="ws-brush-toggle"
                    data-active={layer.opacityMode === 'cutout' ? '1' : undefined}
                    onClick={() =>
                      onUpdateLayer(layer.id, {
                        opacityMode: layer.opacityMode === 'cutout' ? 'blend' : 'cutout',
                      })
                    }
                  >
                    {layer.opacityMode === 'cutout'
                      ? t('workshop.brush.opCutout', '硬边镂空')
                      : t('workshop.brush.opBlend', '柔边半透')}
                  </button>
                ) : layer.channel === 'color' ? (
                  <button
                    type="button"
                    className="ws-brush-toggle"
                    data-active={layer.blendMode === 'multiply' ? '1' : undefined}
                    onClick={() =>
                      onUpdateLayer(layer.id, {
                        blendMode: layer.blendMode === 'multiply' ? 'normal' : 'multiply',
                      })
                    }
                  >
                    {layer.blendMode === 'multiply'
                      ? t('workshop.brush.multiply', '正片叠底')
                      : t('workshop.brush.normal', '柔和覆盖')}
                  </button>
                ) : (
                  <span />
                )}

                <div style={{ display: 'flex', gap: 5 }}>
                  <Button
                    size="small"
                    appearance="secondary"
                    onClick={() => onFocusLayer(layer.partId, layer.channel)}
                  >
                    {t('workshop.brushPanel.continuePaint', '继续绘制')}
                  </Button>
                  <Button
                    size="small"
                    appearance="subtle"
                    onClick={() => onDeleteLayer(layer.id)}
                  >
                    {t('workshop.brushPanel.delete', '删除')}
                  </Button>
                </div>
              </div>
            </div>
          );
        })
      )}

      {layers.length > 0 ? (
        <div className="ws-card" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
          <Text size={200} style={{ color: 'var(--studio-text-muted)' }}>
            {t('workshop.brushPanel.undoHint', '支持 Ctrl+Z 逐笔撤销与重做')}
          </Text>
          <Button size="small" appearance="subtle" onClick={onClearAll}>
            {t('workshop.brushPanel.clearAll', '清空全部图层')}
          </Button>
        </div>
      ) : null}
    </div>
  );
}
