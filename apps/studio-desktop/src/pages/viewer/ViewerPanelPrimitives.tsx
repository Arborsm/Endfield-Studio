import { PillToggle } from '../../components/StudioPrimitives';
import type { ClipInfo } from '../../viewer/animation';

export function SectionTitle({ children }: { children: string }) {
  return (
    <div
      className="wf-section-heading"
      style={{
        fontSize: 11,
        fontWeight: 700,
        letterSpacing: '0.03em',
        opacity: 0.62,
        marginTop: 8,
        marginBottom: 4,
      }}
    >
      {children}
    </div>
  );
}

export interface ToggleRowProps {
  label: string;
  checked: boolean;
  onChange: (next: boolean) => void;
  darkGlass: boolean;
  disabled?: boolean;
}

export function ToggleRow({
  label,
  checked,
  onChange,
  darkGlass,
  disabled,
}: ToggleRowProps) {
  return (
    <div
      className="wf-toggle-row"
      style={{
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'space-between',
        gap: 8,
        padding: '3.5px 0',
        opacity: disabled ? 0.45 : 1,
        pointerEvents: disabled ? 'none' : undefined,
      }}
    >
      <span style={{ fontSize: 12.5, fontWeight: 500 }}>{label}</span>
      <PillToggle checked={checked} onChange={onChange} dark={darkGlass} label={label} />
    </div>
  );
}

export interface SliderRowProps {
  label: string;
  value: number;
  min: number;
  max: number;
  step: number;
  suffix?: string;
  onChange: (val: number) => void;
}

export function SliderRow({
  label,
  value,
  min,
  max,
  step,
  suffix = '',
  onChange,
}: SliderRowProps) {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 3, padding: '3.5px 0' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 11.5 }}>
        <span style={{ opacity: 0.8 }}>{label}</span>
        <span style={{ fontFamily: 'Consolas, monospace', fontWeight: 600 }}>
          {Number.isInteger(step) ? Math.round(value) : value.toFixed(step < 0.01 ? 3 : 2)}
          {suffix}
        </span>
      </div>
      <input
        type="range"
        className="wf-range"
        aria-label={label}
        min={min}
        max={max}
        step={step}
        value={value}
        onChange={(event) => onChange(Number(event.target.value))}
      />
    </div>
  );
}

export function formatSwitchLabel(raw: string): string {
  // Only prettify identifiers. Captions written by authors may include
  // punctuation, mixed case, spaces or non-Latin text.
  if (!/^\$?[A-Za-z0-9_]+$/.test(raw)) return raw;
  const clean = raw.replace(/^\$/, '').replace(/^(?:swapvar_toggle_|efmi_shape_|efmi_)/i, '')
    .replace(/_mode$/i, '').replace(/^swapkey/i, 'Swap ');
  return clean.replace(/_+/g, ' ').trim().replace(/\b[a-z]/g, (letter) => letter.toUpperCase()) || raw;
}

export function clipBucket(clip: ClipInfo): string {
  const normalized = `${clip.source} ${clip.name}`.toLowerCase();
  if (normalized.includes('idle') || normalized.includes('relax') || normalized.includes('sit')) {
    return 'idle';
  }
  if (
    normalized.includes('run') ||
    normalized.includes('walk') ||
    normalized.includes('sprint') ||
    normalized.includes('jump')
  ) {
    return 'move';
  }
  if (
    normalized.includes('battle') ||
    normalized.includes('skill') ||
    normalized.includes('ult') ||
    normalized.includes('attack')
  ) {
    return 'combat';
  }
  if (
    normalized.includes('ui') ||
    normalized.includes('gacha') ||
    normalized.includes('menu') ||
    normalized.includes('overview')
  ) {
    return 'ui';
  }
  return 'other';
}
