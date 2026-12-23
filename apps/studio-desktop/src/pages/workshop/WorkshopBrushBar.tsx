/**
 * Floating 3D Brush & Sub-Part Island Fill Toolbar shown at top-center of the 3D stage:
 * - 4 Precision Tool Modes: Mesh Island Fill (1-click small accessories!), UV Shell Fill,
 *   Fine 1024px Brush Dab (radius down to 0.002 + Shift+Wheel), Full Part Fill
 * - 4 Real-Time Channels: Glow Mask / Opacity / Color Paint / PBR Gloss
 * - Paint vs Eraser, Mirror X, Strength, Size/Hardness (dab mode), channel params, Layers button
 */
import { useTranslation } from 'react-i18next';
import { Button, Slider } from '@fluentui/react-components';
import type { BrushChannel, BrushToolMode, WorkshopBrushSettings } from '../../viewer/workshopBrush';

export function WorkshopBrushBar({
  settings,
  paintedCount,
  totalLayerCount,
  onChange,
  onOpenLayers,
  onClearChannel,
}: {
  settings: WorkshopBrushSettings;
  paintedCount: number;
  totalLayerCount: number;
  onChange: (next: WorkshopBrushSettings) => void;
  onOpenLayers: () => void;
  onClearChannel: () => void;
}) {
  const { t } = useTranslation();

  const patch = (p: Partial<WorkshopBrushSettings>) => onChange({ ...settings, ...p });

  const toolModes: ReadonlyArray<[BrushToolMode, string, string]> = [
    [
      'island_mesh',
      t('workshop.brush.modeIsland', '零件填充'),
      t('workshop.brush.modeIslandTip', '悬停高亮独立 3D 小零件（蝴蝶结/金属扣/腿环等），单击一键精准填充'),
    ],
    [
      'island_uv',
      t('workshop.brush.modeUv', 'UV 岛'),
      t('workshop.brush.modeUvTip', '按 UV 缝线一键精准填充单个 UV 岛块，绝不溢边'),
    ],
    [
      'dab',
      t('workshop.brush.modeDab', '精细画笔'),
      t('workshop.brush.modeDabTip', '1024px 自由涂抹（Shift+滚轮可精细调节画笔半径）'),
    ],
    [
      'fill_part',
      t('workshop.brush.modePart', '整件'),
      t('workshop.brush.modePartTip', '单击一键填充或擦除整个部件'),
    ],
  ];

  const channels: ReadonlyArray<[BrushChannel, string]> = [
    ['glow_mask', t('workshop.brush.glowMask', '发光遮罩')],
    ['opacity', t('workshop.brush.opacity', '局部透明')],
    ['color', t('workshop.brush.color', '局部涂装')],
    ['pbr_gloss', t('workshop.brush.pbr', '金属/高光')],
  ];

  const isDab = (settings.toolMode ?? 'dab') === 'dab';

  return (
    <div className="ws-brush-bar">
      <div className="ws-brush-row">
        <div className="ws-brush-seg">
          {toolModes.map(([mode, lbl, tip]) => (
            <button
              key={mode}
              type="button"
              className="ws-brush-seg-btn"
              data-active={(settings.toolMode ?? 'dab') === mode ? '1' : undefined}
              onClick={() => patch({ toolMode: mode })}
              title={tip}
            >
              {lbl}
            </button>
          ))}
        </div>

        <div className="ws-brush-seg">
          {channels.map(([ch, lbl]) => (
            <button
              key={ch}
              type="button"
              className="ws-brush-seg-btn"
              data-active={settings.channel === ch ? '1' : undefined}
              onClick={() => patch({ channel: ch })}
            >
              {lbl}
            </button>
          ))}
        </div>

        <div className="ws-brush-seg">
          <button
            type="button"
            className="ws-brush-seg-btn"
            data-active={!settings.eraser ? '1' : undefined}
            onClick={() => patch({ eraser: false })}
          >
            {isDab ? t('workshop.brush.paint', '绘制') : t('workshop.brush.fillAction', '填充')}
          </button>
          <button
            type="button"
            className="ws-brush-seg-btn"
            data-active={settings.eraser ? '1' : undefined}
            onClick={() => patch({ eraser: true })}
          >
            {t('workshop.brush.eraser', '橡皮')}
          </button>
        </div>

        <button
          type="button"
          className="ws-brush-toggle"
          data-active={settings.mirrorX ? '1' : undefined}
          onClick={() => patch({ mirrorX: !settings.mirrorX })}
          title={t('workshop.brush.mirrorTip', '开启后按角色中线左右对称填充/绘制')}
        >
          {t('workshop.brush.mirror', '左右镜像')}
        </button>

        <Button size="small" appearance="subtle" onClick={onOpenLayers}>
          {t('workshop.brush.layersBtn', '图层')} ({totalLayerCount})
        </Button>

        {paintedCount > 0 ? (
          <Button size="small" appearance="subtle" onClick={onClearChannel}>
            {t('workshop.brush.clear', '清空当前通道')} ({paintedCount})
          </Button>
        ) : null}
      </div>

      <div className="ws-brush-row ws-brush-controls">
        {isDab ? (
          <>
            <label
              className="ws-brush-slider"
              title={t('workshop.brush.sizeTip', '画笔半径（支持在视口中按住 Shift + 滚轮微调）')}
            >
              <span>{t('workshop.brush.size', '大小')}</span>
              <Slider
                size="small"
                min={0.002}
                max={0.12}
                step={0.001}
                value={settings.radius}
                onChange={(_e, d) => patch({ radius: d.value })}
              />
            </label>
            <label className="ws-brush-slider">
              <span>{t('workshop.brush.hardness', '硬度')}</span>
              <Slider
                size="small"
                min={0}
                max={0.95}
                step={0.05}
                value={settings.hardness}
                onChange={(_e, d) => patch({ hardness: d.value })}
              />
            </label>
          </>
        ) : (
          <span className="ws-brush-mode-hint">
            {settings.toolMode === 'island_mesh'
              ? t('workshop.brush.hintIsland', '悬停高亮独立 3D 小零件 · 单击或划过即刻精准填充')
              : settings.toolMode === 'island_uv'
                ? t('workshop.brush.hintUv', '悬停高亮单个 UV 岛块 · 沿 UV 缝线严丝合缝填充')
                : t('workshop.brush.hintPart', '悬停高亮整个部件 · 单击一键填充或擦除')}
          </span>
        )}

        <label className="ws-brush-slider">
          <span>{t('workshop.brush.strength', '强度')}</span>
          <Slider
            size="small"
            min={0.05}
            max={1}
            step={0.05}
            value={settings.strength}
            onChange={(_e, d) => patch({ strength: d.value })}
          />
        </label>

        {settings.channel === 'color' ? (
          <>
            <input
              type="color"
              className="ws-color-input"
              value={settings.color}
              onChange={(e) => patch({ color: e.target.value })}
              title={t('workshop.brush.pickColor', '画笔颜色')}
            />
            <button
              type="button"
              className="ws-brush-toggle"
              data-active={settings.blendMode === 'multiply' ? '1' : undefined}
              onClick={() => patch({ blendMode: settings.blendMode === 'multiply' ? 'normal' : 'multiply' })}
            >
              {settings.blendMode === 'multiply'
                ? t('workshop.brush.multiply', '正片叠底')
                : t('workshop.brush.normal', '柔和覆盖')}
            </button>
          </>
        ) : null}

        {settings.channel === 'opacity' ? (
          <button
            type="button"
            className="ws-brush-toggle"
            data-active={settings.opacityMode === 'cutout' ? '1' : undefined}
            onClick={() => patch({ opacityMode: settings.opacityMode === 'cutout' ? 'blend' : 'cutout' })}
          >
            {settings.opacityMode === 'cutout'
              ? t('workshop.brush.opCutout', '硬边镂空')
              : t('workshop.brush.opBlend', '柔边半透')}
          </button>
        ) : null}

        {settings.channel === 'pbr_gloss' ? (
          <>
            <label className="ws-brush-slider">
              <span>{t('workshop.brush.metallic', '金属')}</span>
              <Slider
                size="small"
                min={0}
                max={1}
                step={0.05}
                value={settings.metallic}
                onChange={(_e, d) => patch({ metallic: d.value })}
              />
            </label>
            <label className="ws-brush-slider">
              <span>{t('workshop.brush.gloss', '光滑')}</span>
              <Slider
                size="small"
                min={0}
                max={1}
                step={0.05}
                value={settings.smoothness}
                onChange={(_e, d) => patch({ smoothness: d.value })}
              />
            </label>
          </>
        ) : null}
      </div>
    </div>
  );
}
