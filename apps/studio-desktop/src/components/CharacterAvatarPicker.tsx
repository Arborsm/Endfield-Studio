/**
 * Shared Character & Weapon Avatar/Thumbnail Picker (reuses the crisp Studio
 * portrait tile design from the Mod Library across Queue and Workspace pages).
 */
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
} from 'react';
import { createPortal } from 'react-dom';
import { useTranslation } from 'react-i18next';
import { studioFileUrl } from '../files/studioFileUrl';
import type { CharacterEntry } from '../rpc/schema';
import { CloseIcon, SearchIcon } from './Icons';

export type CharFormTone = 'ult' | 'boss' | 'alt';

export interface ResolvedCharVisual {
  id: string;
  label: string;
  shortName: string;
  formBadge: string | null;
  formTone: CharFormTone | null;
  iconUrl: string | null;
  isWeapon: boolean;
  color: string;
  searchKey: string;
}

const TILE_HUES = [
  '#7c3aed',
  '#0284c7',
  '#be185d',
  '#0f766e',
  '#c2410c',
  '#4f46e5',
  '#047857',
  '#b45309',
  '#9333ea',
  '#0369a1',
];

function colorForKey(text: string): string {
  let h = 0;
  for (let i = 0; i < text.length; i++) {
    h = (h * 31 + text.charCodeAt(i)) | 0;
  }
  return TILE_HUES[Math.abs(h) % TILE_HUES.length];
}

export function parseCharFormDisplay(
  label: string,
  entry: CharacterEntry | undefined,
  isEn: boolean,
): { shortName: string; formBadge: string | null; formTone: CharFormTone | null } {
  const cid = (entry?.id ?? '').toLowerCase();
  const vk = (entry?.variant_kind ?? '').toLowerCase();

  let shortName = label
    .replace('(女)', '♀')
    .replace('(男)', '♂')
    .replace('（女）', '♀')
    .replace('（男）', '♂');

  if (vk === 'ult' || cid.endsWith('_ult') || /（大招）|\(Ultimate\)/i.test(label)) {
    shortName = shortName.replace(/\s*[（(](?:大招|Ultimate)[）)]/gi, '').trim();
    return { shortName: shortName || label, formBadge: isEn ? 'Ult' : '大招', formTone: 'ult' };
  }
  if (vk === 'boss' || cid.endsWith('_boss') || /（首领）|\(Boss\)/i.test(label)) {
    shortName = shortName.replace(/\s*[（(](?:首领|Boss)[）)]/gi, '').trim();
    return { shortName: shortName || label, formBadge: isEn ? 'Boss' : '首领', formTone: 'boss' };
  }
  if (cid.includes('unmasked') || /无面具|Unmasked/i.test(label)) {
    shortName = shortName
      .replace(/\(女·无面具\)|（女·无面具）/g, '♀')
      .replace(/\(男·无面具\)|（男·无面具）/g, '♂')
      .replace(/\(F\s*·\s*Unmasked\)/i, '♀')
      .replace(/\(M\s*·\s*Unmasked\)/i, '♂')
      .trim();
    return { shortName: shortName || label, formBadge: isEn ? 'Mask-' : '无面具', formTone: 'alt' };
  }
  if (cid.endsWith('ink') || /·墨|·\s*Ink/i.test(label)) {
    shortName = shortName
      .replace(/\(女·墨\)|（女·墨）/g, '♀')
      .replace(/\(男·墨\)|（男·墨）/g, '♂')
      .replace(/\(F\s*·\s*Ink\)/i, '♀')
      .replace(/\(M\s*·\s*Ink\)/i, '♂')
      .trim();
    return { shortName: shortName || label, formBadge: isEn ? 'Ink' : '墨', formTone: 'alt' };
  }
  if (cid === 'chenpast' || /往昔|\(Past\)/i.test(label)) {
    shortName = shortName.replace(/\s*[（(](?:往昔|Past)[）)]/gi, '').trim();
    return { shortName: shortName || label, formBadge: isEn ? 'Past' : '往昔', formTone: 'alt' };
  }
  return { shortName, formBadge: null, formTone: null };
}

export function buildCharVisualList(
  chars: CharacterEntry[],
  isEn: boolean,
): ResolvedCharVisual[] {
  const byId = new Map<string, CharacterEntry>();
  for (const c of chars) {
    byId.set(c.id.toLowerCase(), c);
  }
  return chars.map((c) => {
    const isWeapon = c.kind === 'weapon' || c.id.toLowerCase().startsWith('wpn_');
    let iconUrl: string | null = null;
    if (c.icon) {
      iconUrl = studioFileUrl(c.icon.rootId, c.icon.relativePath);
    } else if (c.base_id) {
      const base = byId.get(c.base_id.toLowerCase());
      if (base?.icon) {
        iconUrl = studioFileUrl(base.icon.rootId, base.icon.relativePath);
      }
    }
    const { shortName, formBadge, formTone } = isWeapon
      ? { shortName: c.display_name, formBadge: null, formTone: null }
      : parseCharFormDisplay(c.display_name, c, isEn);
    return {
      id: c.id,
      label: c.display_name,
      shortName,
      formBadge,
      formTone,
      iconUrl,
      isWeapon,
      color: colorForKey(c.display_name || c.id),
      searchKey: `${c.display_name} ${shortName} ${formBadge ?? ''} ${c.id} ${c.internal}`.toLowerCase(),
    };
  });
}

export function findCharVisual(
  idOrName: string | undefined,
  visuals: ResolvedCharVisual[],
): ResolvedCharVisual | null {
  const key = (idOrName ?? '').trim().toLowerCase();
  if (!key) return null;
  return (
    visuals.find((v) => v.id.toLowerCase() === key) ??
    visuals.find((v) => v.label.toLowerCase() === key) ??
    null
  );
}

/** Crisp standalone avatar/weapon thumbnail used in queue cards & config headers. */
export function CharacterThumb({
  visual,
  fallbackText = '?',
  size = 38,
  radius = 9,
  showFormBadge = false,
}: {
  visual: ResolvedCharVisual | null;
  fallbackText?: string;
  size?: number;
  radius?: number;
  showFormBadge?: boolean;
}) {
  const [err, setErr] = useState(false);
  useEffect(() => {
    setErr(false);
  }, [visual?.iconUrl]);

  const bg = visual
    ? `linear-gradient(145deg, ${visual.color} 0%, color-mix(in srgb, ${visual.color} 42%, #0d1016) 100%)`
    : 'linear-gradient(145deg, #475569 0%, #1e293b 100%)';

  return (
    <div
      className="studio-char-thumb"
      data-weapon={visual?.isWeapon ? '1' : undefined}
      style={{
        width: size,
        height: size,
        borderRadius: radius,
        flexShrink: 0,
      }}
    >
      {visual?.iconUrl && !err ? (
        <img
          src={visual.iconUrl}
          alt=""
          loading="eager"
          decoding="async"
          className="studio-op-tile-img"
          onError={() => setErr(true)}
        />
      ) : (
        <div
          className="studio-op-tile-mono"
          style={{ background: bg, fontSize: Math.max(12, Math.round(size * 0.42)) }}
        >
          {(visual?.shortName || fallbackText).slice(0, 1).toUpperCase()}
        </div>
      )}
      {showFormBadge && visual?.formBadge && visual.formTone ? (
        <span className={`studio-op-tile-form studio-op-tile-form-${visual.formTone}`}>
          {visual.formBadge}
        </span>
      ) : null}
    </div>
  );
}

function PickerTile({
  visual,
  selected,
  eager,
  onClick,
}: {
  visual: ResolvedCharVisual;
  selected: boolean;
  eager: boolean;
  onClick: () => void;
}) {
  const [err, setErr] = useState(false);
  useEffect(() => {
    setErr(false);
  }, [visual.iconUrl]);

  const bg = `linear-gradient(145deg, ${visual.color} 0%, color-mix(in srgb, ${visual.color} 42%, #0d1016) 100%)`;
  return (
    <button
      type="button"
      className={selected ? 'studio-op-tile studio-op-tile-selected' : 'studio-op-tile'}
      title={`${visual.label} (${visual.id})`}
      onClick={onClick}
    >
      <div className="studio-op-tile-media" data-weapon={visual.isWeapon ? '1' : undefined}>
        {visual.iconUrl && !err ? (
          <img
            src={visual.iconUrl}
            alt=""
            loading={eager ? 'eager' : 'lazy'}
            decoding="async"
            className="studio-op-tile-img"
            onError={() => setErr(true)}
          />
        ) : (
          <div className="studio-op-tile-mono" style={{ background: bg }}>
            {visual.shortName.slice(0, 1)}
          </div>
        )}
        {visual.formBadge && visual.formTone ? (
          <span className={`studio-op-tile-form studio-op-tile-form-${visual.formTone}`}>
            {visual.formBadge}
          </span>
        ) : null}
      </div>
      <span className="studio-op-tile-name">
        <span className="studio-op-tile-name-text">{visual.shortName}</span>
      </span>
    </button>
  );
}

/**
 * Reusable Avatar/Thumbnail Picker trigger + frosted 6-column portal grid
 * with Characters / Weapons tabs and instant search.
 */
export function CharacterAvatarPicker({
  value,
  detectedId,
  chars,
  allowAuto = true,
  disabled = false,
  compact = false,
  style,
  onChange,
}: {
  value: string;
  detectedId?: string;
  chars: CharacterEntry[];
  allowAuto?: boolean;
  disabled?: boolean;
  compact?: boolean;
  style?: CSSProperties;
  onChange: (nextId: string) => void;
}) {
  const { t, i18n } = useTranslation();
  const isEn = i18n.language.toLowerCase().startsWith('en');
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [scope, setScope] = useState<'characters' | 'weapons'>('characters');
  const [pos, setPos] = useState<{ top: number; left: number; width: number } | null>(null);

  const triggerRef = useRef<HTMLButtonElement>(null);
  const popRef = useRef<HTMLDivElement>(null);
  const searchRef = useRef<HTMLInputElement>(null);

  const visuals = useMemo(() => buildCharVisualList(chars, isEn), [chars, isEn]);
  const selectedVisual = useMemo(() => findCharVisual(value, visuals), [value, visuals]);
  const detectedVisual = useMemo(
    () => (!value && detectedId ? findCharVisual(detectedId, visuals) : null),
    [value, detectedId, visuals],
  );
  const shownVisual = selectedVisual ?? detectedVisual;

  const charCount = useMemo(() => visuals.filter((v) => !v.isWeapon).length, [visuals]);
  const weaponCount = useMemo(() => visuals.filter((v) => v.isWeapon).length, [visuals]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return visuals.filter((v) => {
      if (!q) {
        if (scope === 'characters' && v.isWeapon) return false;
        if (scope === 'weapons' && !v.isWeapon) return false;
        return true;
      }
      return v.searchKey.includes(q);
    });
  }, [visuals, scope, query]);

  const reposition = useCallback(() => {
    const el = triggerRef.current;
    if (!el) return;
    const rect = el.getBoundingClientRect();
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const margin = 12;
    const width = Math.min(576, vw - margin * 2);
    const left = Math.max(margin, Math.min(rect.left, vw - width - margin));
    const estH = 440;
    const below = vh - rect.bottom - margin;
    const above = rect.top - margin;
    const top =
      below >= Math.min(estH, 320) || below >= above
        ? Math.min(rect.bottom + 6, vh - 260)
        : Math.max(margin, rect.top - Math.min(estH, above) - 6);
    setPos({ top, left, width });
  }, []);

  useLayoutEffect(() => {
    if (!open) return;
    reposition();
  }, [open, reposition]);

  useEffect(() => {
    if (!open) {
      setQuery('');
      return;
    }
    if (shownVisual?.isWeapon) {
      setScope('weapons');
    } else {
      setScope('characters');
    }
    const raf = window.requestAnimationFrame(() => searchRef.current?.focus());
    const onDown = (ev: MouseEvent) => {
      const target = ev.target as Node | null;
      if (target && (triggerRef.current?.contains(target) || popRef.current?.contains(target))) {
        return;
      }
      setOpen(false);
    };
    const onKey = (ev: KeyboardEvent) => {
      if (ev.key === 'Escape') {
        setOpen(false);
        triggerRef.current?.focus();
      }
    };
    window.addEventListener('mousedown', onDown, true);
    window.addEventListener('keydown', onKey);
    window.addEventListener('resize', reposition);
    return () => {
      window.cancelAnimationFrame(raf);
      window.removeEventListener('mousedown', onDown, true);
      window.removeEventListener('keydown', onKey);
      window.removeEventListener('resize', reposition);
    };
  }, [open, reposition, shownVisual?.isWeapon]);

  const isAuto = !value;

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        disabled={disabled}
        className={`studio-avatar-picker-trigger ${open ? 'studio-select-open' : ''}`}
        data-compact={compact ? '1' : undefined}
        style={style}
        onClick={() => !disabled && setOpen((v) => !v)}
      >
        <CharacterThumb
          visual={shownVisual}
          fallbackText={isAuto ? t('queue.autoGlyph', '自') : value}
          size={compact ? 22 : 28}
          radius={compact ? 5 : 6}
        />
        <span className="studio-avatar-picker-info">
          <span className="studio-avatar-picker-name">
            {shownVisual
              ? shownVisual.shortName
              : isAuto
                ? t('queue.autoChar', '自动识别')
                : value}
          </span>
          {shownVisual?.formBadge && shownVisual.formTone ? (
            <span className={`lib-char-form-tag lib-char-form-${shownVisual.formTone}`}>
              {shownVisual.formBadge}
            </span>
          ) : null}
          {isAuto && shownVisual ? (
            <span className="studio-avatar-picker-sub">{t('queue.autoShort', '自动')}</span>
          ) : shownVisual ? (
            <span className="studio-avatar-picker-sub">{shownVisual.id}</span>
          ) : null}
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

      {open && pos && typeof document !== 'undefined'
        ? createPortal(
            <div
              ref={popRef}
              className="studio-avatar-picker-pop"
              style={{ top: pos.top, left: pos.left, width: pos.width }}
            >
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                <label className="studio-select-search" style={{ flex: 1, minWidth: 160, height: 31 }}>
                  <SearchIcon size={12} />
                  <input
                    ref={searchRef}
                    type="text"
                    value={query}
                    placeholder={t('queue.searchTarget', '搜索角色、形态、武器或 ID…')}
                    onChange={(e) => setQuery(e.target.value)}
                  />
                  {query ? (
                    <button
                      type="button"
                      className="lib-search-clear"
                      onClick={() => setQuery('')}
                      aria-label={t('common.clear', '清除')}
                    >
                      <CloseIcon size={11} />
                    </button>
                  ) : null}
                </label>

                <div className="studio-seg-group" style={{ flexShrink: 0 }}>
                  <button
                    type="button"
                    className={`studio-seg-btn ${scope === 'characters' && !query ? 'studio-seg-btn-active' : ''}`}
                    onClick={() => {
                      setQuery('');
                      setScope('characters');
                    }}
                  >
                    {t('library.scopeAll', '干员')} {charCount}
                  </button>
                  <button
                    type="button"
                    className={`studio-seg-btn ${scope === 'weapons' && !query ? 'studio-seg-btn-active' : ''}`}
                    onClick={() => {
                      setQuery('');
                      setScope('weapons');
                    }}
                  >
                    {t('library.scopeWeapons', '武器')} {weaponCount}
                  </button>
                </div>
              </div>

              <div className="studio-op-popover-grid">
                {allowAuto && !query ? (
                  <button
                    type="button"
                    className={
                      value === ''
                        ? 'studio-op-tile studio-op-tile-all studio-op-tile-selected'
                        : 'studio-op-tile studio-op-tile-all'
                    }
                    onClick={() => {
                      onChange('');
                      setOpen(false);
                    }}
                  >
                    <strong style={{ fontSize: 12 }}>{t('queue.autoChar', '自动识别')}</strong>
                    <span
                      style={{
                        fontSize: 10.5,
                        color: 'var(--studio-text-muted)',
                        maxWidth: '90%',
                        overflow: 'hidden',
                        textOverflow: 'ellipsis',
                        whiteSpace: 'nowrap',
                      }}
                    >
                      {detectedVisual?.shortName || detectedId || 'Auto'}
                    </span>
                  </button>
                ) : null}
                {filtered.map((visual, idx) => (
                  <PickerTile
                    key={visual.id}
                    visual={visual}
                    selected={value.toLowerCase() === visual.id.toLowerCase()}
                    eager={idx < 36}
                    onClick={() => {
                      onChange(visual.id);
                      setOpen(false);
                    }}
                  />
                ))}
                {filtered.length === 0 ? (
                  <div
                    className="studio-select-empty"
                    style={{ gridColumn: '1 / -1', padding: '28px 12px' }}
                  >
                    {t('queue.noMatchTarget', '未找到匹配的角色或武器')}
                  </div>
                ) : null}
              </div>
            </div>,
            document.body,
          )
        : null}
    </>
  );
}
