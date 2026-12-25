import { useLayoutEffect, useMemo, useState, type PointerEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { RotateCcwIcon } from '../../components/Icons';
import type { PackageModel, StudioPanelCanvas, StudioPanelColorItem, StudioPanelRect } from './types';
import { formatSwitchLabel } from './ViewerPanelPrimitives';
import { CanvasImage, canvasRect, FlowSwitch, Hotspot } from './ViewerStudioSwitch';
import { viewerVariableDefaults } from './viewerVariables';

type Rgb = [number, number, number];
interface Hsv {
  h: number;
  s: number;
  v: number;
}

// All three HSV components and the swatch use the full authored RGB range,
// including tint gains above 1.0. Numeric inputs stay in the original units.
export function rgbToHsv([r, g, b]: Rgb, lastHue = 0, lastSaturation = 0): Hsv {
  const v = Math.max(r, g, b);
  const delta = v - Math.min(r, g, b);
  if (!delta) return { h: lastHue, s: v ? 0 : lastSaturation, v };
  const sector = v === r ? (g - b) / delta : v === g ? 2 + (b - r) / delta : 4 + (r - g) / delta;
  const h = (sector < 0 ? sector + 6 : sector) / 6;
  return { h: h === 0 && lastHue === 1 ? 1 : h, s: delta / v, v };
}

export function hsvToRgb({ h, s, v }: Hsv): Rgb {
  const scaled = h * 6;
  const i = Math.floor(scaled);
  const f = scaled - i;
  const p = v * (1 - s);
  const q = v * (1 - s * f);
  const t = v * (1 - s * (1 - f));
  switch (i % 6) {
    case 0: return [v, t, p];
    case 1: return [q, v, p];
    case 2: return [p, v, t];
    case 3: return [p, q, v];
    case 4: return [t, p, v];
    default: return [v, p, q];
  }
}

function unit(value: number) {
  return Math.max(0, Math.min(1, value));
}

function drag(set: (x: number, y: number) => void) {
  const update = (event: PointerEvent<HTMLDivElement>) => {
    const bounds = event.currentTarget.getBoundingClientRect();
    set(unit((event.clientX - bounds.left) / bounds.width), unit((event.clientY - bounds.top) / bounds.height));
  };
  return {
    onPointerDown(event: PointerEvent<HTMLDivElement>) {
      if (event.button !== 0) return;
      event.currentTarget.setPointerCapture(event.pointerId);
      update(event);
    },
    onPointerMove(event: PointerEvent<HTMLDivElement>) {
      if (event.currentTarget.hasPointerCapture(event.pointerId)) update(event);
    },
  };
}

function CanvasTrack({ rect, aspectRatio, label, value, min, max, step, onChange, hue, rootId, trackImage }: {
  rect: StudioPanelRect;
  aspectRatio: number;
  label: string;
  value: number;
  min: number;
  max: number;
  step?: number;
  onChange: (value: number) => void;
  hue?: boolean;
  rootId: string;
  trackImage?: string;
}) {
  const vertical = rect[3] > rect[2] * aspectRatio;
  const span = max - min;
  const update = (next: number) => {
    if (step && next > min && next < max) {
      next = Number((min + Math.round((next - min) / step) * step).toPrecision(14));
    }
    onChange(Math.max(min, Math.min(max, next)));
  };
  const fraction = unit((value - min) / span);
  const position = `${100 * (vertical && !hue ? 1 - fraction : fraction)}%`;
  const shown = Number(value.toFixed(5));
  return (
    <div
      className={hue ? 'wf-studio-canvas-hue' : 'wf-studio-canvas-slider'}
      style={canvasRect(rect)}
      role="slider"
      tabIndex={0}
      aria-orientation={vertical ? 'vertical' : 'horizontal'}
      aria-valuemin={min}
      aria-valuemax={max}
      aria-valuenow={shown}
      aria-label={label}
      data-tip={`${label} · ${shown}${hue ? '°' : ''}`}
      {...drag((x, y) => update(min + (vertical ? (hue ? y : 1 - y) : x) * span))}
      onKeyDown={(event) => {
        const direction = Number(event.key === 'ArrowRight') - Number(event.key === 'ArrowLeft')
          + (vertical && hue ? -1 : 1) * (Number(event.key === 'ArrowUp') - Number(event.key === 'ArrowDown'));
        if (event.key === 'Home') update(min);
        else if (event.key === 'End') update(max);
        else if (direction) update(value + direction * (step ?? span / 100));
        else return;
        event.preventDefault();
      }}
    >
      {trackImage && <CanvasImage rootId={rootId} image={trackImage} />}
      {!hue && !trackImage && (
        <span className="wf-studio-rail"><span style={vertical ? {height: `${100 * fraction}%`} : {width: position}} /></span>
      )}
      <span className="wf-studio-thumb" style={vertical ? { top: position } : { left: position }} />
    </div>
  );
}

export interface ViewerStudioPanelProps {
  model: PackageModel;
  variables: Record<string, number>;
  onSetVariable: (variable: string, value: number) => void;
  onSetVariables: (changes: Record<string, number>) => void;
}

function ColorChannel({ label, channel, value, min, max, onChange }: {
  label: string;
  channel: string;
  value: number;
  min: number;
  max: number;
  onChange: (next: number) => void;
}) {
  // Allow the empty/partial decimal while typing without writing an invalid
  // channel to the material. Defer clamping until blur for ranges above zero.
  const [draft, setDraft] = useState<string | null>(null);
  return (
    <label>
      {channel}
      <input
        type="number"
        aria-label={label}
        min={min}
        max={max}
        step="any"
        value={draft ?? Number(value.toFixed(5))}
        onChange={({ currentTarget }) => {
          const next = currentTarget.valueAsNumber;
          setDraft(currentTarget.value);
          if (next >= min && next <= max) onChange(next);
        }}
        onBlur={({ currentTarget }) => {
          const next = currentTarget.valueAsNumber;
          if (next < min || next > max) onChange(Math.max(min, Math.min(max, next)));
          setDraft(null);
        }}
        onKeyDown={(event) => {
          if (event.key === 'Enter') event.currentTarget.blur();
        }}
      />
    </label>
  );
}

function ColorPicker({
  item, variables, onSetVariables, expanded = false, aspectRatio, rootId,
}: Pick<ViewerStudioPanelProps, 'variables' | 'onSetVariables'> & {
  item: StudioPanelColorItem & { rect?: StudioPanelRect; hueRect?: StudioPanelRect };
  expanded?: boolean;
  aspectRatio?: number;
  rootId: string;
}) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(expanded);
  // Grey has no hue, and black has no saturation either. Keep the last chosen
  // coordinates so a subsequent drag out of these edges doesn't jump to red.
  const [last, setLast] = useState({ h: 0, s: 0 });
  const { min, max, vars, defaults } = item;
  const span = max - min;
  const values = vars.map((name, i) => variables[name.replace(/^\$/, '')] ?? defaults[i]) as Rgb;
  const normalized = values.map((value) => unit((value - min) / span)) as Rgb;
  const hsv = rgbToHsv(normalized, last.h, last.s);
  const hex = '#' + normalized.map((v) => Math.round(v * 255).toString(16).padStart(2, '0')).join('').toUpperCase();
  const setRgb = ([r, g, b]: Rgb) => {
    onSetVariables({ [vars[0]]: r, [vars[1]]: g, [vars[2]]: b });
  };
  const setHsv = (next: Hsv) => {
    setLast(next);
    setRgb(hsvToRgb(next).map((v) => min + v * span) as Rgb);
  };
  const label = formatSwitchLabel(item.label);
  const svRect = item.rect;
  let hueRect = item.hueRect;
  let field = svRect;
  if (svRect && !hueRect) {
    const [x, y, width, height] = svRect;
    field = [x, y, width, height * 0.8];
    hueRect = [x, y + height * 0.84, width, height * 0.16];
  }
  const sv = (
    <div
      className="wf-studio-sv"
      style={{ ...(field && canvasRect(field)), backgroundColor: `hsl(${hsv.h * 360} 100% 50%)` }}
      role="slider"
      tabIndex={0}
      aria-label={field ? `${label} · ${t('viewer.panelSV')}` : t('viewer.panelSV')}
      aria-valuenow={Math.round(hsv.s * 100)}
      aria-valuetext={`${Math.round(hsv.s * 100)}%, ${Math.round(hsv.v * 100)}%`}
      data-tip={`${label} · ${hex}`}
      {...drag((x, y) => setHsv({ h: hsv.h, s: x, v: 1 - y }))}
      onKeyDown={(event) => {
        const horizontal = Number(event.key === 'ArrowRight') - Number(event.key === 'ArrowLeft');
        const vertical = Number(event.key === 'ArrowUp') - Number(event.key === 'ArrowDown');
        if (!horizontal && !vertical) return;
        event.preventDefault();
        setHsv({ h: hsv.h, s: unit(hsv.s + horizontal / 100), v: unit(hsv.v + vertical / 100) });
      }}
    >
      <span style={{ left: `${hsv.s * 100}%`, top: `${(1 - hsv.v) * 100}%` }} />
    </div>
  );
  if (aspectRatio && hueRect) {
    return (
      <>
        {sv}
        <CanvasTrack
          hue rootId={rootId} rect={hueRect} aspectRatio={aspectRatio}
          label={`${label} · ${t('viewer.panelHue')}`} min={0} max={360} value={hsv.h * 360}
          onChange={(degrees) => setHsv({ ...hsv, h: degrees / 360 })}
        />
      </>
    );
  }
  const resetLabel = t('viewer.panelReset', { label });
  const channelLabels = [t('viewer.panelRed'), t('viewer.panelGreen'), t('viewer.panelBlue')];
  return (
    <div className="wf-studio-color" role="group" aria-label={label}>
      <div className="wf-studio-row">
        <button
          type="button"
          className="wf-studio-swatch"
          onClick={() => setOpen(!open)}
          aria-expanded={open}
          aria-label={label}
        >
          <span style={{ backgroundColor: hex }} />
          <strong>{label}</strong>
          <code>{hex}</code>
        </button>
        <button
          type="button"
          className="wf-studio-reset-color"
          onClick={() => { setLast({ h: 0, s: 0 }); setRgb(defaults); }}
          aria-label={resetLabel}
          title={resetLabel}
        >
          <RotateCcwIcon size={13} />
        </button>
      </div>
      {open ? (
        <>
          {sv}
          <input
            className="wf-studio-hue"
            type="range"
            min={0}
            max={360}
            step={1}
            value={hsv.h * 360}
            aria-label={t('viewer.panelHue')}
            onChange={(event) => setHsv({ ...hsv, h: event.currentTarget.valueAsNumber / 360 })}
          />
          <div className="wf-studio-rgb">
            {values.map((value, i) => (
              <ColorChannel
                key={vars[i]}
                label={`${label} · ${channelLabels[i]}`}
                channel={'RGB'[i]}
                value={value}
                min={min}
                max={max}
                onChange={(next) => {
                  setLast(hsv);
                  onSetVariables({ [vars[i]]: next });
                }}
              />
            ))}
          </div>
        </>
      ) : null}
    </div>
  );
}

function OriginalPanel({ canvas, rootId, variables, onSetVariable, onSetVariables }: Omit<ViewerStudioPanelProps, 'model'> & {
  canvas: StudioPanelCanvas;
  rootId: string;
}) {
  const { t } = useTranslation();
  const [target, setTarget] = useState<HTMLElement | null>(null);
  const [tip, setTip] = useState('');
  // Read after React commits the new state icon/value, including while the
  // pointer stays still over a clicked hotspot or captured slider.
  useLayoutEffect(() => { setTip(target?.dataset.tip ?? ''); }, [target, variables]);
  return (
    <div className="wf-studio-original" role="tabpanel" aria-label={t('viewer.panelOriginal')}>
      <div className="wf-studio-fit">
        <div
          className="wf-studio-canvas"
          style={{ aspectRatio: canvas.aspectRatio, width: `min(100%, ${100 * canvas.aspectRatio}cqh)` }}
          onPointerOver={(event) => setTarget((event.target as Element).closest<HTMLElement>('[data-tip]'))}
          onPointerLeave={() => setTarget(null)}
          onFocus={(event) => setTarget(event.target)}
          onBlur={() => setTarget(null)}
        >
          <div className="wf-studio-layers">
            {canvas.layers.map((layer) => (
              <CanvasImage key={layer.id} rootId={rootId} image={layer.image} rect={layer.rect}
                opacity={layer.opacity} uv={layer.uv} zOrder={layer.zOrder} />
            ))}
          </div>
          {canvas.hotspots.map((item) => (
            <Hotspot key={item.id} item={item} rootId={rootId} onSetVariable={onSetVariable}
              current={variables[item.variable.replace(/^\$/, '')] ?? item.default} />
          ))}
          {canvas.widgets?.map((widget) => widget.type === 'color_rgb' ? (
            <ColorPicker key={widget.id} rootId={rootId} item={widget} variables={variables}
              aspectRatio={canvas.aspectRatio} onSetVariables={onSetVariables} />
          ) : (
            <CanvasTrack key={widget.id} rootId={rootId} rect={widget.rect} aspectRatio={canvas.aspectRatio}
              min={widget.min} max={widget.max} step={widget.step} trackImage={widget.trackImage}
              label={formatSwitchLabel(widget.label)} value={variables[widget.variable.replace(/^\$/, '')] ?? widget.default}
              onChange={(next) => onSetVariable(widget.variable, next)} />
          ))}
        </div>
      </div>
      <div role="tooltip" className="wf-studio-tooltip">
        {tip && <strong>{tip}</strong>}
        <span>{target?.role === 'slider' ? t('viewer.panelDrag') : t('viewer.panelCycle')}</span>
      </div>
    </div>
  );
}

export function ViewerStudioPanel({ model, variables, onSetVariable, onSetVariables }: ViewerStudioPanelProps) {
  const { t } = useTranslation();
  const panel = model.studioPanel;
  const [activeTab, setActiveTab] = useState<string | null>(panel?.canvas ? null : panel?.tabs[0]?.id ?? null);
  const defaults = useMemo(() => viewerVariableDefaults(model), [model]);
  const variant = panel?.canvas?.variants?.find(({ variable, value }) =>
    (variables[variable.slice(1)] ?? defaults[variable.slice(1)]) === value);
  const layout = variant?.canvas ?? panel?.canvas;
  const hotspots = useMemo(() => new Map(layout?.hotspots.map((item) => [item.variable, item])), [layout]);
  const selected = panel?.tabs.find((tab) => tab.id === activeTab) ?? panel?.tabs[0];
  if (!panel || !selected) return null;
  const canvas = activeTab === null ? layout : undefined;
  const { rootId } = model;
  // Localize the converter's stock captions, never an author's custom label.
  const tabLabel = ({ id, label }: { id: string; label: string }) => {
    if (id === 'outfit' && label === '服装切换') return t('viewer.panelOutfit');
    if (id === 'material' && (label === '调色与材质' || label === '调色与参数')) return t('viewer.panelMaterial');
    if (id === 'shape' && label === '形态控制') return t('viewer.panelShape');
    return label;
  };
  return (
    <div className="wf-studio-panel">
      {!canvas && <strong className="wf-studio-title" title={panel.title}>{panel.title || t('viewer.appearancePanel')}</strong>}
      <div className="wf-studio-tabs" role="tablist" aria-label={panel.title}>
        {panel.canvas && (
          <button type="button" role="tab" aria-selected={!!canvas} onClick={() => setActiveTab(null)}>
            {t('viewer.panelOriginal')}
          </button>
        )}
        {panel.tabs.map((tab) => (
          <button
            type="button"
            role="tab"
            key={tab.id}
            aria-selected={!canvas && selected.id === tab.id}
            onClick={() => setActiveTab(tab.id)}
          >
            {tabLabel(tab)}
          </button>
        ))}
      </div>
      {canvas ? (
        <OriginalPanel key={variant?.value ?? 'base'} canvas={canvas} rootId={rootId} variables={variables}
          onSetVariable={onSetVariable} onSetVariables={onSetVariables} />
      ) : (
      <div className="wf-model-scroll" key={selected.id} role="tabpanel" aria-label={tabLabel(selected)}>
        {selected.groups.map((group) => {
          const firstColor = group.items.find((item) => item.type === 'color_rgb');
          return (
            <section key={group.id} className="wf-studio-group">
              {group.label !== selected.label ? <strong>{tabLabel(group)}</strong> : null}
              {group.items.map((item) => {
                if (item.type === 'color_rgb') {
                  return (
                    <ColorPicker
                      key={item.id}
                      item={item}
                      rootId={rootId}
                      expanded={firstColor === item}
                      variables={variables}
                      onSetVariables={onSetVariables}
                    />
                  );
                }
                if (item.type === 'reset') {
                  return (
                    <button
                      key={item.id}
                      type="button"
                      className="wf-studio-reset"
                      onClick={() => {
                        const changes: Record<string, number> = {};
                        for (const variable of item.variables) {
                          const name = variable.replace(/^\$/, '');
                          if (name in defaults) changes[variable] = defaults[name];
                        }
                        onSetVariables(changes);
                      }}
                    >
                      <RotateCcwIcon size={13} />
                      {item.id === 'reset_all' && item.label === '恢复默认' ? t('viewer.resetDefaults') : item.label}
                    </button>
                  );
                }
                const current = variables[item.variable.replace(/^\$/, '')] ?? item.default;
                if (item.type === 'toggle' || item.type === 'choice') {
                  return (
                    <FlowSwitch key={item.id} rootId={rootId} item={item} current={current}
                      hotspot={hotspots.get(item.variable)} onSetVariable={onSetVariable} />
                  );
                }
                const label = formatSwitchLabel(item.label);
                return (
                  <label className="wf-studio-slider" key={item.id}>
                    <span>{label}</span>
                    <output>{Number(current.toFixed(5))}</output>
                    <span className="wf-studio-track">
                      <input
                        className="wf-range"
                        type="range"
                        aria-label={label}
                        min={item.min}
                        max={item.max}
                        step={item.step}
                        value={current}
                        onChange={(event) => onSetVariable(item.variable, event.currentTarget.valueAsNumber)}
                      />
                      <span
                        title={t('viewer.panelDefault', { value: item.default })}
                        style={{ left: `${100 * (item.default - item.min) / (item.max - item.min)}%` }}
                      />
                    </span>
                  </label>
                );
              })}
            </section>
          );
        })}
      </div>
      )}
    </div>
  );
}
