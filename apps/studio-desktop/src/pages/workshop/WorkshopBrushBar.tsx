/**
 * Ultra-slim single-row 3D Viewport Brush HUD Pill:
 * Centered strictly inside the unobstructed 3D canvas area (never overlapping the right
 * inspector or left drawer!). Keeps only instant live toggles (active mode/channel dot,
 * Fill/Paint vs Eraser, Mirror X, quick Inspector jump, and Exit) while all detailed
 * channel/parameter/layer controls live cleanly in the right `画笔` tab.
 */
import { useTranslation } from 'react-i18next';
import { CloseIcon } from '../../components/Icons';
import type { BrushChannel, BrushToolMode, WorkshopBrushSettings } from '../../viewer/workshopBrush';

const CHANNEL_DOT: Record<BrushChannel, string> = {
  glow_mask: '#eab308',
  opacity: '#0ea5e9',
  color: '#10b981',
  pbr_gloss: '#a855f7',
};

const CHANNEL_SHORT: Record<BrushChannel, [string, string]> = {
  glow_mask: ['workshop.brush.glowMask', '发光遮罩'],
  opacity: ['workshop.brush.opacity', '局部透明'],
  color: ['workshop.brush.color', '局部涂装'],
  pbr_gloss: ['workshop.brush.pbr', '金属/高光'],
};

const MODE_SHORT: Record<BrushToolMode, [string, string]> = {
  island_mesh: ['workshop.brush.modeIsland', '零件填充'],
  island_uv: ['workshop.brush.modeUv', 'UV 岛'],
  dab: ['workshop.brush.modeDab', '精细画笔'],
  fill_part: ['workshop.brush.modePart', '整件'],
};

export function WorkshopBrushBar({
  settings,
  inspectorShowingBrush,
  leftInsetPx,
  rightInsetPx,
  onChange,
  onOpenBrushTab,
  onExit,
}: {
  settings: WorkshopBrushSettings;
  inspectorShowingBrush: boolean;
  leftInsetPx: number;
  rightInsetPx: number;
  onChange: (next: WorkshopBrushSettings) => void;
  onOpenBrushTab: () => void;
  onExit: () => void;
}) {
  const { t } = useTranslation();
  const patch = (p: Partial<WorkshopBrushSettings>) => onChange({ ...settings, ...p });

  const mode = settings.toolMode ?? 'island_mesh';
  const isDab = mode === 'dab';
  const [modeKey, modeFb] = MODE_SHORT[mode];
  const [chKey, chFb] = CHANNEL_SHORT[settings.channel];
  const dotColor = settings.eraser ? '#f43f5e' : CHANNEL_DOT[settings.channel];

  return (
    <div
      className="ws-brush-hud"
      style={{
        left: `calc(50% + ${(leftInsetPx - rightInsetPx) / 2}px)`,
        maxWidth: `calc(100% - ${leftInsetPx + rightInsetPx + 24}px)`,
      }}
    >
      <span className="ws-brush-hud-badge" title={t('workshop.brush.activeTip', '当前绘制模式与通道')}>
        <span className="ws-brush-dot" style={{ background: dotColor }} />
        <strong>{t(modeKey, modeFb)}</strong>
        <span className="ws-brush-hud-sep">·</span>
        <span>{t(chKey, chFb)}</span>
      </span>

      <div className="ws-brush-hud-divider" />

      <div className="ws-brush-track ws-brush-track-sm">
        <button
          type="button"
          className="ws-brush-track-btn"
          data-active={!settings.eraser ? '1' : undefined}
          onClick={() => patch({ eraser: false })}
        >
          {isDab ? t('workshop.brush.paint', '绘制') : t('workshop.brush.fillAction', '填充')}
        </button>
        <button
          type="button"
          className="ws-brush-track-btn"
          data-active={settings.eraser ? '1' : undefined}
          data-danger={settings.eraser ? '1' : undefined}
          onClick={() => patch({ eraser: true })}
        >
          {t('workshop.brush.eraser', '橡皮')}
        </button>
      </div>

      <button
        type="button"
        className="ws-brush-hud-chip"
        data-active={settings.mirrorX ? '1' : undefined}
        onClick={() => patch({ mirrorX: !settings.mirrorX })}
        title={t('workshop.brush.mirrorTip', '开启后按角色中线左右对称填充/绘制')}
      >
        {t('workshop.brush.mirrorShort', '镜像')}
      </button>

      {!inspectorShowingBrush ? (
        <button
          type="button"
          className="ws-brush-hud-chip"
          onClick={onOpenBrushTab}
          title={t('workshop.brush.openPanelTip', '打开右侧画笔参数与图层面板')}
        >
          {t('workshop.brush.settingsBtn', '参数')}
        </button>
      ) : null}

      <button
        type="button"
        className="ws-brush-hud-close"
        onClick={onExit}
        title={t('workshop.brush.exitTip', '退出画笔模式')}
      >
        <CloseIcon size={12} />
      </button>
    </div>
  );
}
