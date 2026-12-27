/** Shared Endfield Studio UI primitives matching PySide6 StudioCard / StatusBadge / GoldCTAButton. */
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type ReactNode,
} from 'react';
import { createPortal } from 'react-dom';
import { Text } from '@fluentui/react-components';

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

/**
 * Custom Endfield Studio dropdown replacing native OS <select> and full-height
 * Fluent Dropdowns: frosted portal popover with max-height, crisp hover/selected
 * states, keyboard navigation, and automatic live search for long option lists.
 */
export function StudioSelect({
  value,
  onChange,
  options,
  placeholder,
  disabled = false,
  searchable,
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
  searchable?: boolean;
  size?: 'small' | 'medium';
  style?: CSSProperties;
  className?: string;
  ariaLabel?: string;
}) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [activeIdx, setActiveIdx] = useState(-1);
  const [menuPos, setMenuPos] = useState<{
    top: number;
    left: number;
    width: number;
    maxHeight: number;
  } | null>(null);

  const triggerRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const searchRef = useRef<HTMLInputElement>(null);
  const listRef = useRef<HTMLDivElement>(null);

  const showSearch = searchable ?? options.length >= 12;
  const selected = useMemo(() => options.find((o) => o.value === value), [options, value]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return options;
    return options.filter(
      (o) => o.label.toLowerCase().includes(q) || o.value.toLowerCase().includes(q),
    );
  }, [options, query]);

  const reposition = useCallback(() => {
    const el = triggerRef.current;
    if (!el) return;
    const rect = el.getBoundingClientRect();
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const margin = 8;
    const desiredW = Math.min(Math.max(rect.width, 196), vw - margin * 2);
    const left = Math.max(margin, Math.min(rect.left, vw - desiredW - margin));
    const spaceBelow = vh - rect.bottom - margin - 4;
    const spaceAbove = rect.top - margin - 4;
    const preferAbove = spaceBelow < 210 && spaceAbove > spaceBelow;
    const avail = Math.max(120, Math.min(320, preferAbove ? spaceAbove : spaceBelow));
    const top = preferAbove ? Math.max(margin, rect.top - avail - 4) : rect.bottom + 4;
    setMenuPos({ top, left, width: desiredW, maxHeight: avail });
  }, []);

  useLayoutEffect(() => {
    if (!open) return;
    reposition();
  }, [open, reposition]);

  useEffect(() => {
    if (!open) {
      setQuery('');
      setActiveIdx(-1);
      return;
    }
    const selIdx = filtered.findIndex((o) => o.value === value);
    setActiveIdx(selIdx >= 0 ? selIdx : 0);
    const raf = window.requestAnimationFrame(() => {
      if (showSearch) {
        searchRef.current?.focus();
      }
      const listEl = listRef.current;
      if (listEl) {
        const selEl = listEl.querySelector('[data-selected="1"]') as HTMLElement | null;
        selEl?.scrollIntoView({ block: 'nearest' });
      }
    });
    const onPointerDown = (ev: MouseEvent) => {
      const target = ev.target as Node | null;
      if (
        target &&
        (triggerRef.current?.contains(target) || menuRef.current?.contains(target))
      ) {
        return;
      }
      setOpen(false);
    };
    const onResize = () => reposition();
    const onScroll = (ev: Event) => {
      if (menuRef.current && ev.target instanceof Node && menuRef.current.contains(ev.target)) {
        return;
      }
      setOpen(false);
    };
    window.addEventListener('mousedown', onPointerDown, true);
    window.addEventListener('resize', onResize);
    window.addEventListener('scroll', onScroll, true);
    return () => {
      window.cancelAnimationFrame(raf);
      window.removeEventListener('mousedown', onPointerDown, true);
      window.removeEventListener('resize', onResize);
      window.removeEventListener('scroll', onScroll, true);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, reposition, showSearch]);

  const commit = (opt: StudioSelectOption) => {
    if (opt.disabled) return;
    onChange(opt.value);
    setOpen(false);
    triggerRef.current?.focus();
  };

  const onKeyNav = (ev: React.KeyboardEvent) => {
    if (disabled) return;
    if (!open) {
      if (ev.key === 'ArrowDown' || ev.key === 'ArrowUp' || ev.key === 'Enter' || ev.key === ' ') {
        ev.preventDefault();
        setOpen(true);
      }
      return;
    }
    if (ev.key === 'Escape') {
      ev.preventDefault();
      setOpen(false);
      triggerRef.current?.focus();
    } else if (ev.key === 'ArrowDown') {
      ev.preventDefault();
      setActiveIdx((i) => (filtered.length ? (i + 1) % filtered.length : -1));
    } else if (ev.key === 'ArrowUp') {
      ev.preventDefault();
      setActiveIdx((i) =>
        filtered.length ? (i <= 0 ? filtered.length - 1 : i - 1) : -1,
      );
    } else if (ev.key === 'Enter') {
      ev.preventDefault();
      const target = filtered[activeIdx] ?? filtered[0];
      if (target) commit(target);
    }
  };

  const cls = [
    'studio-select-trigger',
    size === 'medium' ? 'studio-select-md' : 'studio-select-sm',
    open ? 'studio-select-open' : '',
    className ?? '',
  ]
    .filter(Boolean)
    .join(' ');

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        role="combobox"
        aria-expanded={open}
        aria-haspopup="listbox"
        aria-label={ariaLabel}
        disabled={disabled}
        className={cls}
        style={style}
        onClick={() => !disabled && setOpen((v) => !v)}
        onKeyDown={onKeyNav}
      >
        <span className="studio-select-label" data-placeholder={!selected ? '1' : undefined}>
          {selected?.label ?? placeholder ?? value}
        </span>
        <svg
          className="studio-select-chevron"
          width="12"
          height="12"
          viewBox="0 0 12 12"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.6"
          strokeLinecap="round"
          strokeLinejoin="round"
          aria-hidden="true"
        >
          <path d="M3 4.5L6 7.5L9 4.5" />
        </svg>
      </button>

      {open && menuPos && typeof document !== 'undefined'
        ? createPortal(
            <div
              ref={menuRef}
              className="studio-select-menu"
              style={{
                top: menuPos.top,
                left: menuPos.left,
                width: menuPos.width,
                maxHeight: menuPos.maxHeight,
              }}
              onMouseDown={(e) => e.stopPropagation()}
              onKeyDown={onKeyNav}
            >
              {showSearch ? (
                <div className="studio-select-search">
                  <svg
                    width="12"
                    height="12"
                    viewBox="0 0 16 16"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="1.6"
                    strokeLinecap="round"
                    aria-hidden="true"
                  >
                    <circle cx="7" cy="7" r="4.8" />
                    <path d="M10.8 10.8L14 14" />
                  </svg>
                  <input
                    ref={searchRef}
                    type="text"
                    value={query}
                    placeholder="搜索选项…"
                    onChange={(e) => {
                      setQuery(e.target.value);
                      setActiveIdx(0);
                    }}
                  />
                </div>
              ) : null}
              <div ref={listRef} className="studio-select-list" role="listbox">
                {filtered.length === 0 ? (
                  <div className="studio-select-empty">无匹配项</div>
                ) : (
                  filtered.map((opt, idx) => {
                    const isSel = opt.value === value;
                    const isAct = idx === activeIdx;
                    return (
                      <button
                        key={opt.value || '__empty__'}
                        type="button"
                        role="option"
                        aria-selected={isSel}
                        disabled={opt.disabled}
                        data-selected={isSel ? '1' : undefined}
                        data-active={isAct ? '1' : undefined}
                        className="studio-select-option"
                        onMouseEnter={() => setActiveIdx(idx)}
                        onClick={() => commit(opt)}
                      >
                        <span className="studio-select-option-text">{opt.label}</span>
                        {isSel ? (
                          <svg
                            className="studio-select-check"
                            width="13"
                            height="13"
                            viewBox="0 0 16 16"
                            fill="none"
                            stroke="currentColor"
                            strokeWidth="2.1"
                            strokeLinecap="round"
                            strokeLinejoin="round"
                            aria-hidden="true"
                          >
                            <path d="M3.5 8.5L6.5 11.5L12.5 4.8" />
                          </svg>
                        ) : null}
                      </button>
                    );
                  })
                )}
              </div>
            </div>,
            document.body,
          )
        : null}
    </>
  );
}
