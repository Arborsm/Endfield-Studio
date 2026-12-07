/** Shared Endfield Studio UI primitives matching PySide6 StudioCard / StatusBadge / GoldCTAButton. */
import type { CSSProperties, ReactNode } from 'react';
import { Dropdown, Option, Text } from '@fluentui/react-components';

export type CardTone = 'default' | 'warn' | 'info' | 'ok';
export type PillTone = 'success' | 'accent' | 'warning' | 'error' | 'info' | 'neutral';

const CARD_TONE_STYLES: Record<CardTone, { bg: string; bd: string }> = {
  default: { bg: 'var(--studio-card-bg)', bd: 'var(--studio-border)' },
  warn: { bg: 'var(--studio-tone-warn-bg)', bd: 'var(--studio-tone-warn-bd)' },
  info: { bg: 'var(--studio-tone-info-bg)', bd: 'var(--studio-tone-info-bd)' },
  ok: { bg: 'var(--studio-tone-ok-bg)', bd: 'var(--studio-tone-ok-bd)' },
};

export function StudioCard({
  tone = 'default',
  padding = '14px 16px',
  style,
  className,
  children,
}: {
  tone?: CardTone;
  padding?: string;
  style?: CSSProperties;
  className?: string;
  children: ReactNode;
}) {
  const palette = CARD_TONE_STYLES[tone];
  const cls = [tone === 'default' ? 'studio-glass-card' : '', className].filter(Boolean).join(' ');
  return (
    <div
      className={cls || undefined}
      style={{
        backgroundColor: palette.bg,
        border: `1px solid ${palette.bd}`,
        borderRadius: 'var(--studio-r-card, 12px)',
        padding,
        ...style,
      }}
    >
      {children}
    </div>
  );
}

const PILL_STYLES: Record<PillTone, { bg: string; fg: string; bd: string; fw: number }> = {
  success: { bg: 'var(--pill-ok-bg)', fg: 'var(--pill-ok-fg)', bd: 'var(--pill-ok-bd)', fw: 600 },
  accent: { bg: '#F2C200', fg: '#111827', bd: '#D9AD00', fw: 600 },
  warning: {
    bg: 'var(--pill-warn-bg)',
    fg: 'var(--pill-warn-fg)',
    bd: 'var(--pill-warn-bd)',
    fw: 600,
  },
  error: {
    bg: 'var(--pill-err-bg)',
    fg: 'var(--pill-err-fg)',
    bd: 'var(--pill-err-bd)',
    fw: 600,
  },
  info: {
    bg: 'var(--pill-info-bg)',
    fg: 'var(--pill-info-fg)',
    bd: 'var(--pill-info-bd)',
    fw: 600,
  },
  neutral: {
    bg: 'var(--pill-neutral-bg)',
    fg: 'var(--pill-neutral-fg)',
    bd: 'var(--pill-neutral-bd)',
    fw: 500,
  },
};

export function StatusPill({
  tone = 'neutral',
  title,
  onClick,
  style,
  children,
}: {
  tone?: PillTone;
  title?: string;
  onClick?: () => void;
  style?: CSSProperties;
  children: ReactNode;
}) {
  const p = PILL_STYLES[tone];
  return (
    <span
      title={title}
      onClick={onClick}
      style={{
        display: 'inline-flex',
        alignItems: 'center',
        justifyContent: 'center',
        gap: 4,
        height: 22,
        padding: '0 9px',
        borderRadius: 11,
        fontSize: 11,
        fontWeight: p.fw,
        lineHeight: 1,
        whiteSpace: 'nowrap',
        backgroundColor: p.bg,
        color: p.fg,
        border: `1px solid ${p.bd}`,
        cursor: onClick ? 'pointer' : undefined,
        ...style,
      }}
    >
      {children}
    </span>
  );
}

export function GoldButton({
  danger = false,
  icon,
  disabled = false,
  onClick,
  style,
  children,
}: {
  danger?: boolean;
  icon?: ReactNode;
  disabled?: boolean;
  onClick?: () => void;
  style?: CSSProperties;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      disabled={disabled}
      onClick={onClick}
      style={{
        display: 'inline-flex',
        alignItems: 'center',
        justifyContent: 'center',
        gap: 7,
        height: 36,
        padding: '0 18px',
        borderRadius: 'var(--studio-r-ctl, 8px)',
        fontSize: 13,
        fontWeight: 700,
        fontFamily: 'inherit',
        border: danger ? '1px solid #B91C1C' : '1px solid var(--studio-gold-border, #D9AD00)',
        backgroundColor: danger ? '#DC2626' : 'var(--studio-gold, #F2C200)',
        color: danger ? '#FFFFFF' : 'var(--studio-gold-ink, #111827)',
        cursor: disabled ? 'not-allowed' : 'pointer',
        opacity: disabled ? 0.52 : 1,
        transition: 'filter 0.12s ease, transform 0.08s ease',
        ...style,
      }}
      onMouseEnter={(e) => {
        if (!disabled) {
          e.currentTarget.style.filter = 'brightness(1.06)';
        }
      }}
      onMouseLeave={(e) => {
        e.currentTarget.style.filter = '';
      }}
    >
      {icon}
      <span>{children}</span>
    </button>
  );
}

export function PageContainer({
  fullHeight = false,
  style,
  children,
}: {
  fullHeight?: boolean;
  style?: CSSProperties;
  children: ReactNode;
}) {
  return (
    <div
      style={{
        display: 'flex',
        flexDirection: 'column',
        width: '100%',
        ...(fullHeight ? { flex: 1, minHeight: 0, height: '100%' } : { minHeight: '100%' }),
        ...style,
      }}
    >
      {children}
    </div>
  );
}

export function PageHeader({
  title,
  subtitle,
  badge,
  actions,
  icon,
}: {
  title: string;
  subtitle?: ReactNode;
  badge?: ReactNode;
  actions?: ReactNode;
  icon?: ReactNode;
}) {
  return (
    <div
      style={{
        display: 'flex',
        alignItems: 'center',
        gap: 10,
        flexWrap: 'wrap',
        marginBottom: 14,
      }}
    >
      {icon}
      <Text as="h1" size={600} weight="semibold" style={{ margin: 0, lineHeight: 1.2 }}>
        {title}
      </Text>
      {badge}
      {subtitle ? (
        <Text size={200} style={{ color: 'var(--studio-text-muted)' }}>
          {subtitle}
        </Text>
      ) : null}
      <div style={{ flex: 1 }} />
      {actions ? (
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
          {actions}
        </div>
      ) : null}
    </div>
  );
}

/** Warfarin-inspired crisp pill switch used in the 3D viewer and preferences. */
export function PillToggle({
  checked,
  onChange,
  dark = false,
  label,
}: {
  checked: boolean;
  onChange: (next: boolean) => void;
  dark?: boolean;
  label?: string;
}) {
  const bg = checked
    ? dark
      ? '#3B82F6'
      : '#111827'
    : dark
      ? 'rgba(255,255,255,0.16)'
      : 'rgba(15,23,42,0.18)';
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      className="wf-switch"
      style={{ backgroundColor: bg }}
      onClick={() => onChange(!checked)}
    >
      <span
        className="wf-switch-knob"
        style={{ transform: checked ? 'translateX(15px)' : 'translateX(0px)' }}
      />
    </button>
  );
}

export interface StudioSelectOption {
  value: string;
  label: string;
  disabled?: boolean;
}

const EMPTY_VALUE_SENTINEL = '__STUDIO_EMPTY__';

/** Crisp Fluent UI v9 Dropdown wrapper replacing native OS <select> controls. */
export function StudioSelect({
  value,
  onChange,
  options,
  placeholder,
  disabled = false,
  size = 'small',
  style,
  className,
  ariaLabel,
}: {
  value: string;
  onChange: (nextValue: string) => void;
  options: StudioSelectOption[];
  placeholder?: string;
  disabled?: boolean;
  size?: 'small' | 'medium';
  style?: CSSProperties;
  className?: string;
  ariaLabel?: string;
}) {
  const enc = (v: string) => (v === '' ? EMPTY_VALUE_SENTINEL : v);
  const dec = (v: string) => (v === EMPTY_VALUE_SENTINEL ? '' : v);
  const selected = options.find((o) => o.value === value);
  return (
    <Dropdown
      size={size}
      disabled={disabled}
      aria-label={ariaLabel}
      className={className ? `studio-dropdown ${className}` : 'studio-dropdown'}
      value={selected?.label ?? placeholder ?? value}
      selectedOptions={[enc(value)]}
      onOptionSelect={(_ev, data) => {
        if (typeof data.optionValue === 'string') {
          onChange(dec(data.optionValue));
        }
      }}
      style={{ minWidth: 0, width: '100%', ...style }}
    >
      {options.map((opt) => (
        <Option key={enc(opt.value)} value={enc(opt.value)} disabled={opt.disabled}>
          {opt.label}
        </Option>
      ))}
    </Dropdown>
  );
}
