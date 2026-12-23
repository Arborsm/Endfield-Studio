/**
 * Unified 3D Brush & Sub-Part Fill Inspector Tab (`画笔`):
 * Single clean home for all 3D painting controls AND painted UV layer management:
 * - Card 1: Tool mode (Mesh Island / UV Shell / Fine Brush / Full Part), 2×2 color-coded
 *   Channel cards, Fill/Eraser + Mirror X, and contextual sliders/modes
 * - Card 2: Painted Layers list with checkerboard UV previews, DDS targets, inline mode
 *   toggles, Jump-to-paint, and Undo-backed Delete / Clear All
 */
import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button, Slider, Text } from '@fluentui/react-components';
import { BrushIcon } from '../../components/Icons';
import type {
  BrushChannel,
  BrushToolMode,
  PaintedLayerRecord,
  WorkshopBrushSettings,
} from '../../viewer/workshopBrush';
import { normalizeScenePartKey } from '../../viewer/workshopOverlay';
import type { WorkshopInspectResult, WorkshopSpec } from './types';
import { WorkshopHelpButton } from './WorkshopHelpButton';

type FilterChannel = 'all' | BrushChannel;

const CHANNEL_META: Record<
  BrushChannel,
  { labelKey: string; fallback: string; sub: string; dot: string; target: string }
> = {
  glow_mask: {
    labelKey: 'workshop.brush.glowMask',
    fallback: '发光遮罩',
    sub: '自发光区域',
    dot: '#eab308',
    target: '_EmissionMap',
  },
  opacity: {
    labelKey: 'workshop.brush.opacity',
    fallback: '局部透明',
    sub: '半透 / 镂空',
    dot: '#0ea5e9',
    target: '_BaseMap Alpha',
  },
  color: {
    labelKey: 'workshop.brush.color',
    fallback: '局部涂装',
    sub: '改色 / 叠色',
    dot: '#10b981',
    target: '_BaseMap RGB',
  },
  pbr_gloss: {
    labelKey: 'workshop.brush.pbr',
    fallback: '金属 / 高光',
    sub: '质感与反光',
    dot: '#a855f7',
    target: '_MetallicGlossMap',
  },
};

const TOOL_MODES: ReadonlyArray<[BrushToolMode, string, string]> = [
  ['island_mesh', 'workshop.brush.modeIsland', '零件填充'],
  ['island_uv', 'workshop.brush.modeUv', 'UV 岛'],
  ['dab', 'workshop.brush.modeDab', '精细画笔'],
  ['fill_part', 'workshop.brush.modePart', '整件'],
];

const CHANNEL_ORDER: ReadonlyArray<BrushChannel> = ['glow_mask', 'opacity', 'color', 'pbr_gloss'];

export function WorkshopBrushTab({
  info,
  spec,
  brushActive,
  brushSettings,
  onChangeBrushSettings,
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
  onChangeBrushSettings: (next: WorkshopBrushSettings) => void;
  onToggleBrushMode: () => void;
  onSelectToolMode: (mode: BrushToolMode) => void;
  onFocusLayer: (partId: string, channel: BrushChannel) => void;
  onUpdateLayer: (layerId: string, patch: Partial<PaintedLayerRecord>) => void;
  onDeleteLayer: (layerId: string) => void;
  onClearAll: () => void;
}) {
  const { t } = useTranslation();
  const [filter, setFilter] = useState<FilterChannel>('all');

  const patch = (p: Partial<WorkshopBrushSettings>) =>
    onChangeBrushSettings({ ...brushSettings, ...p });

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

  const activeChannels = useMemo(() => {
    const set = new Set<BrushChannel>();
    for (const l of layers) set.add(l.channel);
    return set;
  }, [layers]);

  const effectiveFilter: FilterChannel =
    filter !== 'all' && !activeChannels.has(filter) ? 'all' : filter;

  const visibleLayers = useMemo(
    () => (effectiveFilter === 'all' ? layers : layers.filter((l) => l.channel === effectiveFilter)),
    [layers, effectiveFilter],
  );

  const mode = brushSettings.toolMode ?? 'island_mesh';
  const isDab = mode === 'dab';

  return (
    <div className="ws-tab-stack">
      {/* Card 1: Clean Structured Brush & Sub-Part Fill Controls */}
      <div className="ws-card ws-brush-control-card">
        <div className="ws-card-head">
          <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
            <Text weight="semibold" size={300}>
              {t('workshop.brushPanel.controlsTitle', '3D 表面绘制')}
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
              ? t('workshop.brushPanel.paintingNow', '绘制中')
              : t('workshop.brushPanel.startPaint', '启用画笔')}
          </Button>
        </div>

        {/* Mode Segmented Track */}
        <div className="ws-brush-section">
          <div className="ws-brush-sec-label">{t('workshop.brushPanel.modeLabel', '选取方式')}</div>
          <div className="ws-brush-track">
            {TOOL_MODES.map(([m, key, fb]) => (
              <button
                key={m}
                type="button"
                className="ws-brush-track-btn"
                data-active={mode === m ? '1' : undefined}
                onClick={() => onSelectToolMode(m)}
              >
                {t(key, fb)}
              </button>
            ))}
          </div>
        </div>

        {/* 2×2 Color-Coded Channel Cards */}
        <div className="ws-brush-section">
          <div className="ws-brush-sec-label">{t('workshop.brushPanel.channelLabel', '绘制通道')}</div>
          <div className="ws-brush-ch-grid">
            {CHANNEL_ORDER.map((ch) => {
              const meta = CHANNEL_META[ch];
              const active = brushSettings.channel === ch;
              return (
                <button
                  key={ch}
                  type="button"
                  className="ws-brush-ch-card"
                  data-active={active ? '1' : undefined}
                  onClick={() => patch({ channel: ch })}
                >
                  <span className="ws-brush-dot" style={{ background: meta.dot }} />
                  <span className="ws-brush-ch-text">
                    <strong>{t(meta.labelKey, meta.fallback)}</strong>
                    <small>{meta.sub}</small>
                  </span>
                </button>
              );
            })}
          </div>
        </div>

        {/* Action & Symmetry Row */}
        <div className="ws-brush-inline-row">
          <div className="ws-brush-track" style={{ flex: 1 }}>
            <button
              type="button"
              className="ws-brush-track-btn"
              data-active={!brushSettings.eraser ? '1' : undefined}
              onClick={() => patch({ eraser: false })}
            >
              {isDab ? t('workshop.brush.paint', '绘制') : t('workshop.brush.fillAction', '填充')}
            </button>
            <button
              type="button"
              className="ws-brush-track-btn"
              data-active={brushSettings.eraser ? '1' : undefined}
              data-danger={brushSettings.eraser ? '1' : undefined}
              onClick={() => patch({ eraser: true })}
            >
              {t('workshop.brush.eraser', '橡皮')}
            </button>
          </div>
          <button
            type="button"
            className="ws-brush-mirror-btn"
            data-active={brushSettings.mirrorX ? '1' : undefined}
            onClick={() => patch({ mirrorX: !brushSettings.mirrorX })}
            title={t('workshop.brush.mirrorTip', '开启后按角色中线左右对称填充/绘制')}
          >
            {t('workshop.brush.mirror', '左右镜像')}
          </button>
        </div>

        {/* Contextual Sliders & Channel Options */}
        <div className="ws-brush-params">
          <div className="ws-brush-param-row">
            <span className="ws-brush-param-lbl">{t('workshop.brush.strength', '强度')}</span>
            <Slider
              size="small"
              min={0.05}
              max={1}
              step={0.05}
              value={brushSettings.strength}
              onChange={(_e, d) => patch({ strength: d.value })}
            />
            <code className="ws-num-tag">{Math.round(brushSettings.strength * 100)}%</code>
          </div>

          {isDab ? (
            <>
              <div
                className="ws-brush-param-row"
                title={t('workshop.brush.sizeTip', '画笔半径（支持在视口中按住 Shift + 滚轮微调）')}
              >
                <span className="ws-brush-param-lbl">{t('workshop.brush.size', '大小')}</span>
                <Slider
                  size="small"
                  min={0.002}
                  max={0.12}
                  step={0.001}
                  value={brushSettings.radius}
                  onChange={(_e, d) => patch({ radius: d.value })}
                />
                <code className="ws-num-tag">{(brushSettings.radius * 100).toFixed(1)}%</code>
              </div>
              <div className="ws-brush-param-row">
                <span className="ws-brush-param-lbl">{t('workshop.brush.hardness', '硬度')}</span>
                <Slider
                  size="small"
                  min={0}
                  max={0.95}
                  step={0.05}
                  value={brushSettings.hardness}
                  onChange={(_e, d) => patch({ hardness: d.value })}
                />
                <code className="ws-num-tag">{Math.round(brushSettings.hardness * 100)}%</code>
              </div>
            </>
          ) : null}

          {brushSettings.channel === 'color' ? (
            <div className="ws-brush-param-row ws-brush-param-extra">
              <span className="ws-brush-param-lbl">{t('workshop.brush.pickColor', '颜色')}</span>
              <input
                type="color"
                className="ws-color-input"
                value={brushSettings.color}
                onChange={(e) => patch({ color: e.target.value })}
              />
              <div className="ws-brush-track" style={{ flex: 1 }}>
                <button
                  type="button"
                  className="ws-brush-track-btn"
                  data-active={brushSettings.blendMode !== 'multiply' ? '1' : undefined}
                  onClick={() => patch({ blendMode: 'normal' })}
                >
                  {t('workshop.brush.normal', '柔和覆盖')}
                </button>
                <button
                  type="button"
                  className="ws-brush-track-btn"
                  data-active={brushSettings.blendMode === 'multiply' ? '1' : undefined}
                  onClick={() => patch({ blendMode: 'multiply' })}
                >
                  {t('workshop.brush.multiply', '正片叠底')}
                </button>
              </div>
            </div>
          ) : null}

          {brushSettings.channel === 'opacity' ? (
            <div className="ws-brush-param-row ws-brush-param-extra">
              <span className="ws-brush-param-lbl">{t('workshop.brush.opMode', '混合')}</span>
              <div className="ws-brush-track" style={{ flex: 1 }}>
                <button
                  type="button"
                  className="ws-brush-track-btn"
                  data-active={brushSettings.opacityMode !== 'cutout' ? '1' : undefined}
                  onClick={() => patch({ opacityMode: 'blend' })}
                >
                  {t('workshop.brush.opBlend', '柔边半透')}
                </button>
                <button
                  type="button"
                  className="ws-brush-track-btn"
                  data-active={brushSettings.opacityMode === 'cutout' ? '1' : undefined}
                  onClick={() => patch({ opacityMode: 'cutout' })}
                >
                  {t('workshop.brush.opCutout', '硬边镂空')}
                </button>
              </div>
            </div>
          ) : null}

          {brushSettings.channel === 'pbr_gloss' ? (
            <>
              <div className="ws-brush-param-row">
                <span className="ws-brush-param-lbl">{t('workshop.brush.metallic', '金属')}</span>
                <Slider
                  size="small"
                  min={0}
                  max={1}
                  step={0.05}
                  value={brushSettings.metallic}
                  onChange={(_e, d) => patch({ metallic: d.value })}
                />
                <code className="ws-num-tag">{Math.round(brushSettings.metallic * 100)}%</code>
              </div>
              <div className="ws-brush-param-row">
                <span className="ws-brush-param-lbl">{t('workshop.brush.gloss', '光滑')}</span>
                <Slider
                  size="small"
                  min={0}
                  max={1}
                  step={0.05}
                  value={brushSettings.smoothness}
                  onChange={(_e, d) => patch({ smoothness: d.value })}
                />
                <code className="ws-num-tag">{Math.round(brushSettings.smoothness * 100)}%</code>
              </div>
            </>
          ) : null}
        </div>

        <div className="ws-brush-tip-line">
          {mode === 'island_mesh'
            ? t('workshop.brush.hintIsland', '悬停高亮独立 3D 小零件 · 单击或划过即刻精准填充')
            : mode === 'island_uv'
              ? t('workshop.brush.hintUv', '悬停高亮单个 UV 岛块 · 沿 UV 缝线严丝合缝填充')
              : mode === 'fill_part'
                ? t('workshop.brush.hintPart', '悬停高亮整个部件 · 单击一键填充或擦除')
                : t('workshop.brush.hintDab', '1024px 精细绘制 · 视口中 Shift+滚轮可微调画笔大小')}
        </div>
      </div>

      {/* Card 2: Unified Painted Layers List */}
      <div className="ws-card">
        <div className="ws-card-head">
          <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
            <Text weight="semibold" size={300}>
              {t('workshop.brushPanel.layersTitle', '已绘制图层')}
            </Text>
            <span className="ws-brush-count-pill">{layers.length}</span>
          </div>
          {layers.length > 0 ? (
            <Button size="small" appearance="subtle" onClick={onClearAll}>
              {t('workshop.brushPanel.clearAll', '清空全部')}
            </Button>
          ) : null}
        </div>

        {activeChannels.size >= 2 ? (
          <div className="ws-brush-filter-strip">
            <button
              type="button"
              className="ws-brush-filter-pill"
              data-active={effectiveFilter === 'all' ? '1' : undefined}
              onClick={() => setFilter('all')}
            >
              {t('workshop.brushPanel.all', '全部')} ({layers.length})
            </button>
            {CHANNEL_ORDER.filter((ch) => activeChannels.has(ch)).map((ch) => {
              const meta = CHANNEL_META[ch];
              const count = layers.filter((l) => l.channel === ch).length;
              return (
                <button
                  key={ch}
                  type="button"
                  className="ws-brush-filter-pill"
                  data-active={effectiveFilter === ch ? '1' : undefined}
                  onClick={() => setFilter(ch)}
                >
                  <span className="ws-brush-dot ws-brush-dot-xs" style={{ background: meta.dot }} />
                  {t(meta.labelKey, meta.fallback)} ({count})
                </button>
              );
            })}
          </div>
        ) : null}

        {visibleLayers.length === 0 ? (
          <div className="ws-brush-empty-note">
            {t(
              'workshop.brushPanel.emptyShort',
              '暂无绘制图层。在左侧 3D 模型上点击小零件即可创建图层，支持 Ctrl+Z 撤销，保存时自动烘焙为 BC7 DDS。',
            )}
          </div>
        ) : (
          <div className="ws-brush-layer-list">
            {visibleLayers.map((layer) => {
              const meta = CHANNEL_META[layer.channel];
              const partLabel =
                partLabelMap.get(layer.partId) ||
                partLabelMap.get(normalizeScenePartKey(layer.partId)) ||
                layer.partId;
              return (
                <div key={layer.id} className="ws-brush-layer-item">
                  <div className="ws-brush-layer-top">
                    <div
                      className="ws-brush-thumb"
                      title={t('workshop.brushPanel.uvPreview', 'UV 空间绘制遮罩预览 (1024×1024)')}
                    >
                      <img src={layer.dataUrl} alt={layer.id} />
                    </div>
                    <div className="ws-brush-layer-info">
                      <div className="ws-brush-layer-head">
                        <strong className="ws-row-title" title={partLabel}>
                          {partLabel}
                        </strong>
                        <span className="ws-brush-ch-tag">
                          <span className="ws-brush-dot ws-brush-dot-xs" style={{ background: meta.dot }} />
                          {t(meta.labelKey, meta.fallback)}
                        </span>
                      </div>
                      <div className="ws-row-sub" title={layer.partId}>
                        {layer.partId}
                      </div>
                      <div className="ws-brush-layer-target">
                        <code>{meta.target}</code>
                      </div>
                    </div>
                  </div>

                  <div className="ws-brush-layer-actions">
                    {layer.channel === 'opacity' ? (
                      <button
                        type="button"
                        className="ws-brush-hud-chip"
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
                        className="ws-brush-hud-chip"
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

                    <div style={{ display: 'flex', gap: 4 }}>
                      <Button
                        size="small"
                        appearance="secondary"
                        onClick={() => onFocusLayer(layer.partId, layer.channel)}
                      >
                        {t('workshop.brushPanel.continuePaint', '继续')}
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
            })}
          </div>
        )}
      </div>
    </div>
  );
}
