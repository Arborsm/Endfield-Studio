/**
 * Interactive Gradient Stop Editor:
 * - Visual gradient bar with draggable stop pins (drag horizontally to move 0%–100%)
 * - Click anywhere on the empty bar to insert a new color stop at that exact position
 * - Selected stop editor row with color picker, exact percentage numeric/range control, and delete
 */
import { useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button, Slider } from '@fluentui/react-components';

export interface GradientStop {
  pos: number;
  color: string;
}

function gradientCss(stops: GradientStop[]): string {
  if (!stops.length) return 'linear-gradient(90deg, #ff2a85, #00e5ff)';
  const sorted = [...stops].sort((a, b) => a.pos - b.pos);
  return `linear-gradient(90deg, ${sorted.map((s) => `${s.color} ${Math.round(s.pos * 100)}%`).join(', ')})`;
}

export function GradientStopEditor({
  stops,
  onChange,
}: {
  stops: GradientStop[];
  onChange: (next: GradientStop[]) => void;
}) {
  const { t } = useTranslation();
  const barRef = useRef<HTMLDivElement | null>(null);
  const [selectedIdx, setSelectedIdx] = useState(0);
  const safeIdx = Math.min(selectedIdx, Math.max(0, stops.length - 1));
  const selected = stops[safeIdx] ?? null;

  const css = useMemo(() => gradientCss(stops), [stops]);

  const updateStop = (idx: number, patch: Partial<GradientStop>) => {
    onChange(
      stops.map((s, i) =>
        i === idx
          ? {
              ...s,
              ...patch,
              pos: patch.pos !== undefined ? Math.max(0, Math.min(1, Math.round(patch.pos * 100) / 100)) : s.pos,
            }
          : s,
      ),
    );
  };

  const handleBarPointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if ((e.target as HTMLElement).closest('.ws-grad-pin')) return;
    const rect = barRef.current?.getBoundingClientRect();
    if (!rect || rect.width <= 0) return;
    const pos = Math.max(0, Math.min(1, Math.round(((e.clientX - rect.left) / rect.width) * 100) / 100));
    const next = [...stops, { pos, color: selected?.color || '#facc15' }];
    onChange(next);
    setSelectedIdx(next.length - 1);
  };

  const handlePinPointerDown = (idx: number, e: React.PointerEvent<HTMLButtonElement>) => {
    e.stopPropagation();
    setSelectedIdx(idx);
    const bar = barRef.current;
    if (!bar) return;
    const rect = bar.getBoundingClientRect();
    const onMove = (ev: PointerEvent) => {
      if (rect.width <= 0) return;
      const pos = Math.max(0, Math.min(1, Math.round(((ev.clientX - rect.left) / rect.width) * 100) / 100));
      updateStop(idx, { pos });
    };
    const onUp = () => {
      window.removeEventListener('pointermove', onMove);
      window.removeEventListener('pointerup', onUp);
    };
    window.addEventListener('pointermove', onMove);
    window.addEventListener('pointerup', onUp);
  };

  return (
    <div className="ws-grad-editor">
      <div className="ws-field-row">
        <span className="ws-field-label">{t('workshop.glow.gradient', '颜色渐变带（可拖动圆点 / 点色带加色标）')}</span>
        <Button
          size="small"
          appearance="subtle"
          onClick={() => {
            const next = [
              ...stops,
              { pos: Math.min(0.95, Math.round((((stops.length * 0.25) % 1) || 0.5) * 100) / 100), color: '#facc15' },
            ];
            onChange(next);
            setSelectedIdx(next.length - 1);
          }}
        >
          + {t('workshop.glow.addStop', '加色标')}
        </Button>
      </div>

      {/* Interactive Gradient Track with Draggable Pins */}
      <div
        ref={barRef}
        className="ws-gradient-bar ws-grad-track"
        style={{ background: css }}
        onPointerDown={handleBarPointerDown}
        title={t('workshop.glow.gradBarHint', '拖动圆点调节色标位置，点击空白处新增色标')}
      >
        {stops.map((st, idx) => (
          <button
            key={idx}
            type="button"
            className="ws-grad-pin"
            data-selected={idx === safeIdx ? '1' : undefined}
            style={{ left: `${Math.round(st.pos * 100)}%`, background: st.color }}
            onPointerDown={(e) => handlePinPointerDown(idx, e)}
            title={`${st.color} (${Math.round(st.pos * 100)}%)`}
          />
        ))}
      </div>

      {/* Selected Stop Detail Controls */}
      {selected ? (
        <div className="ws-grad-selected-row">
          <input
            type="color"
            className="ws-color-input"
            value={selected.color}
            onChange={(e) => updateStop(safeIdx, { color: e.target.value })}
          />
          <div style={{ flex: 1, minWidth: 0 }}>
            <Slider
              size="small"
              min={0}
              max={100}
              step={1}
              value={Math.round(selected.pos * 100)}
              onChange={(_e, d) => updateStop(safeIdx, { pos: d.value / 100 })}
            />
          </div>
          <label className="ws-pct-input-wrap">
            <input
              type="number"
              className="ws-pct-input"
              min={0}
              max={100}
              value={Math.round(selected.pos * 100)}
              onChange={(e) => {
                const n = Number(e.target.value);
                if (Number.isFinite(n)) {
                  updateStop(safeIdx, { pos: Math.max(0, Math.min(100, n)) / 100 });
                }
              }}
            />
            <span>%</span>
          </label>
          {stops.length > 2 ? (
            <Button
              size="small"
              appearance="subtle"
              onClick={() => {
                const next = stops.filter((_, i) => i !== safeIdx);
                onChange(next);
                setSelectedIdx(Math.max(0, safeIdx - 1));
              }}
            >
              ×
            </Button>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
