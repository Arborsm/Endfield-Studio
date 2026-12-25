import { memo, useState, type MouseEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { studioFileUrl } from '../../files/studioFileUrl';
import type {
  StudioPanelChoiceItem, StudioPanelChoiceOption, StudioPanelHotspot, StudioPanelRect, StudioPanelToggleItem,
} from './types';
import { formatSwitchLabel } from './ViewerPanelPrimitives';

export function canvasRect([x, y, w, h]: StudioPanelRect) {
  return { left: `${100 * x}%`, top: `${100 * y}%`, width: `${100 * w}%`, height: `${100 * h}%` };
}

const full: StudioPanelRect = [0, 0, 1, 1];

// Position an entire atlas behind the clipped destination, stretching just
// the sampled region to the authored size, not the source image's aspect.
function cropStyle([u, v, w, h]: StudioPanelRect) {
  return canvasRect([-u / w, -v / h, 1 / w, 1 / h]);
}

export const CanvasImage = memo(function CanvasImage({ rootId, image, rect = full, uv, opacity, zOrder, className = '' }: {
  rootId: string;
  image: string;
  rect?: StudioPanelRect;
  uv?: StudioPanelRect;
  opacity?: number;
  zOrder?: number;
  className?: string;
}) {
  return (
    <span className={`wf-studio-art ${className}`} style={{ ...canvasRect(rect), opacity, zIndex: zOrder }}>
      <img alt="" draggable={false} src={studioFileUrl(rootId, image)} style={uv && cropStyle(uv)} />
    </span>
  );
});

function PanelIcon({ rootId, icon, uv }: Pick<StudioPanelChoiceOption, 'icon' | 'uv'> & { rootId: string }) {
  const [failed, setFailed] = useState(false);
  const [aspect, setAspect] = useState(1);
  if (!icon || failed) return null;
  const src = studioFileUrl(rootId, icon);
  if (!uv) {
    return <img className="wf-studio-icon" src={src} loading="lazy" alt="" onError={() => setFailed(true)} />;
  }
  const [u, v, endU, endV] = uv;
  const width = endU - u;
  const height = endV - v;
  return (
    <span className="wf-studio-icon">
      <span className="wf-studio-crop" style={{ aspectRatio: aspect, width: `min(100%, ${56 * aspect}px)` }}>
        <img
          src={src}
          loading="lazy"
          alt=""
          onLoad={({ currentTarget }) => setAspect(currentTarget.naturalWidth * width / (currentTarget.naturalHeight * height))}
          onError={() => setFailed(true)}
          style={cropStyle([u, v, width, height])}
        />
      </span>
    </span>
  );
}

// A JSON numeric key need not use JavaScript's preferred decimal spelling.
function atValue<T>(map: Record<string, T> | undefined, value: number) {
  return map && (map[value] ?? Object.entries(map).find(([key]) => Number(key) === value)?.[1]);
}

function cycle(count: number, index: number, set: (index: number) => void) {
  return {
    onClick: () => set((index + 1) % count),
    onContextMenu: (event: MouseEvent) => {
      event.preventDefault();
      set(index <= 0 ? count - 1 : index - 1);
    },
  };
}

function useStateLabel() {
  const { t } = useTranslation();
  return (label: string | undefined, index: number, off: boolean, binary: boolean) => {
    if (label === 'Default') return t('viewer.panelInitial');
    if (label === 'Off') return t('viewer.panelOff');
    if (label === 'On') return t('viewer.panelOn');
    if (label === `Style ${index + 1}`) return t('viewer.panelOption', { number: index + 1 });
    if (label && !Number.isFinite(Number(label))) return formatSwitchLabel(label);
    if (off) return t('viewer.panelOff');
    if (binary) return t('viewer.panelOn');
    return t('viewer.panelOption', { number: index + 1 });
  };
}

interface SwitchProps {
  rootId: string;
  current: number;
  onSetVariable: (variable: string, value: number) => void;
}

export const Hotspot = memo(function Hotspot({ rootId, item, current, onSetVariable }: SwitchProps & {
  item: StudioPanelHotspot;
}) {
  const { t } = useTranslation();
  const stateLabel = useStateLabel();
  const { rect, values, slotImage, hoverImage, iconRect } = item;
  const stateIcon = atValue(item.stateIcons, current);
  const icon = stateIcon?.image ?? item.icon;
  const offValue = item.offValue ?? (values.includes(-1) ? -1 : values.length === 2 && values.includes(0) ? 0 : undefined);
  const off = current === offValue;
  const index = values.indexOf(current);
  const label = formatSwitchLabel(item.label);
  const state = index < 0 ? String(current) : stateLabel(atValue(item.valueLabels, current), index, off,
    values.length === 2 && offValue !== undefined);
  const position = index < 0 ? '—' : `${index + 1}/${values.length}`;
  const tip = `${label} · ${state}${values.length > 2 ? ` (${position})` : ''}`;
  // iconRect is absolute in the canvas, but the clickable box (its parent)
  // must stay at rect even when the icon is offset or extends past it.
  const relative: StudioPanelRect | undefined = iconRect && [
    (iconRect[0] - rect[0]) / rect[2], (iconRect[1] - rect[1]) / rect[3],
    iconRect[2] / rect[2], iconRect[3] / rect[3],
  ];
  return (
    <button
      className="wf-studio-hotspot"
      type="button"
      data-id={item.id}
      data-off={off}
      data-tip={tip}
      aria-label={label}
      aria-description={`${tip} — ${t('viewer.panelCycle')}`}
      aria-pressed={values.length === 2 && offValue !== undefined ? !off : undefined}
      style={canvasRect(rect)}
      {...cycle(values.length, index, (next) => onSetVariable(item.variable, values[next]))}
    >
      {slotImage && <CanvasImage rootId={rootId} className="wf-studio-slot" image={slotImage} />}
      {icon && (
        <CanvasImage
          rootId={rootId} className="wf-studio-hotspot-icon" image={icon}
          rect={relative} uv={stateIcon ? stateIcon.uv : item.uv}
        />
      )}
      {hoverImage && <CanvasImage rootId={rootId} className="wf-studio-hover" image={hoverImage} />}
      {values.length > 2 && <span className="wf-studio-badge">{position}</span>}
    </button>
  );
});

function representativeIcon(options: StudioPanelChoiceOption[]) {
  const first = options.find((option) => option.icon);
  if (!first) return undefined;
  const uv = first.uv ?? full;
  for (const option of options) {
    if (!option.icon || option === first) continue;
    if (option.icon !== first.icon || (option.uv ?? full).some((n, i) => n !== uv[i])) {
      return null; // Distinct images or distinct regions in the same atlas.
    }
  }
  return first;
}

export const FlowSwitch = memo(function FlowSwitch({ rootId, item, current, onSetVariable, hotspot }: SwitchProps & {
  item: StudioPanelToggleItem | StudioPanelChoiceItem;
  hotspot?: StudioPanelHotspot;
}) {
  const { t } = useTranslation();
  const stateLabel = useStateLabel();
  const label = formatSwitchLabel(item.label);
  const set = (value: number) => onSetVariable(item.variable, value);
  if (item.type === 'toggle') {
    const on = current === item.onValue;
    return (
      <button
        type="button" className="wf-studio-option" aria-pressed={on} data-off={!on}
        title={`${label} · ${t(on ? 'viewer.panelOn' : 'viewer.panelOff')}`}
        {...cycle(2, Number(on), (next) => set(next ? item.onValue : item.offValue))}
      >
        <PanelIcon rootId={rootId} icon={item.icon} />
        <span>{label}</span>
      </button>
    );
  }
  const { options } = item;
  const index = options.findIndex((option) => option.value === current);
  const representative = representativeIcon(options);
  // Negative source states may have been reassigned a positive EFF id.
  const off = hotspot?.offValue ?? options.find((option) => Number(option.label) === -1)?.value
    ?? options.find((option) => option.value === -1 || /^off$/i.test(option.label))?.value
    ?? (options.length === 2 ? options.find((option) => option.value === 0)?.value : undefined);
  const caption = (option: StudioPanelChoiceOption, i: number) => stateLabel(
    atValue(hotspot?.valueLabels, option.value) ?? option.label, i, option.value === off,
    options.length === 2 && off !== undefined,
  );
  if (representative === null) {
    return (
      <div className="wf-studio-choice" role="group" aria-label={label}>
        <div>{label}</div>
        {options.map((option, i) => (
          <button
            type="button" className="wf-studio-option" key={option.value}
            aria-pressed={current === option.value} data-off={option.value === off}
            title={`${label} · ${caption(option, i)}`}
            onClick={() => set(option.value)}
          >
            <PanelIcon rootId={rootId} icon={option.icon} uv={option.uv} />
            <span>{caption(option, i)}</span>
          </button>
        ))}
      </div>
    );
  }
  const state = index < 0 ? String(current) : caption(options[index], index);
  return (
    <div className="wf-studio-tile" role="group" aria-label={label}>
      <button
        type="button" className="wf-studio-option" aria-label={label} data-off={current === off}
        title={`${label} · ${state} — ${t('viewer.panelCycle')}`}
        {...cycle(options.length, index, (next) => set(options[next].value))}
      >
        {representative && <PanelIcon rootId={rootId} icon={representative.icon} uv={representative.uv} />}
        <strong>{label}</strong>
        <small>{state}</small>
      </button>
      <div className="wf-studio-segments">
        {options.map((option, i) => (
          <button
            type="button" key={option.value} title={`${label} · ${caption(option, i)}`}
            aria-label={caption(option, i)} aria-pressed={current === option.value}
            onClick={() => set(option.value)}
          />
        ))}
      </div>
    </div>
  );
});
