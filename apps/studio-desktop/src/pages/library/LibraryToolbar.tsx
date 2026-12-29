/** Shared top command bar, browse/sort strip, collapsible Operator Avatar Rail, and avatar popover. */
import { type ReactNode, useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import {
  CheckIcon,
  CheckSquareIcon,
  CloseIcon,
  GridIcon,
  ListIcon,
  SearchIcon,
  SidebarToggleIcon,
  SortArrowsIcon,
} from '../../components/Icons';
import type { EcosystemId } from '../../ecosystems/types';
import { studioFileUrl } from '../../files/studioFileUrl';
import type { CharacterEntry } from '../../rpc/schema';
import type { SortMode, StatusFilter } from './libraryTypes';

type RailScope = 'installed' | 'all' | 'weapons';
type RailMode = 'avatar' | 'list';
type FormTone = 'ult' | 'boss' | 'alt';

export type CharStatTuple = [string, { count: number; hasActive: boolean; charId?: string }];

export interface GroupStatModel {
  id: string;
  name: string;
  color?: string;
  count: number;
  hasActive: boolean;
}

interface OperatorTileModel {
  label: string;
  shortName: string;
  formBadge: string | null;
  formTone: FormTone | null;
  searchKey: string;
  count: number;
  hasActive: boolean;
  iconUrl: string | null;
  color: string;
  isWeapon: boolean;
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

function colorForLabel(label: string): string {
  let h = 0;
  for (let i = 0; i < label.length; i++) {
    h = (h * 31 + label.charCodeAt(i)) | 0;
  }
  return TILE_HUES[Math.abs(h) % TILE_HUES.length];
}

function parseTileForm(
  label: string,
  cat: CharacterEntry | undefined,
  isEn: boolean,
): { shortName: string; formBadge: string | null; formTone: FormTone | null } {
  const cid = (cat?.id ?? '').toLowerCase();
  const vk = (cat?.variant_kind ?? '').toLowerCase();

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

function buildOperatorTiles(
  charStats: CharStatTuple[],
  catalogChars: CharacterEntry[],
  isEn: boolean,
): OperatorTileModel[] {
  const catalogByLabel = new Map<string, CharacterEntry>();
  const catalogById = new Map<string, CharacterEntry>();
  for (const ch of catalogChars) {
    catalogByLabel.set(ch.display_name, ch);
    catalogByLabel.set(ch.id, ch);
    catalogById.set(ch.id.toLowerCase(), ch);
  }

  const resolveIcon = (cat: CharacterEntry | undefined): string | null => {
    if (cat?.icon) {
      return studioFileUrl(cat.icon.rootId, cat.icon.relativePath);
    }
    const baseId = cat?.base_id?.toLowerCase();
    if (baseId) {
      const base = catalogById.get(baseId);
      if (base?.icon) {
        return studioFileUrl(base.icon.rootId, base.icon.relativePath);
      }
    }
    return null;
  };

  const statByLabel = new Map<string, { count: number; hasActive: boolean; charId?: string }>();
  for (const [label, st] of charStats) {
    statByLabel.set(label, st);
  }

  const tiles: OperatorTileModel[] = [];
  const seen = new Set<string>();

  // 1. Installed mod targets first
  for (const [label, st] of charStats) {
    seen.add(label);
    const statId = (st.charId ?? '').toLowerCase();
    const cat = (statId ? catalogById.get(statId) : undefined) ?? catalogByLabel.get(label);
    const isWeapon = Boolean(
      cat?.kind === 'weapon' ||
        cat?.id.toLowerCase().startsWith('wpn_') ||
        statId.startsWith('wpn_') ||
        /^wpn[_-]/i.test(label),
    );
    const { shortName, formBadge, formTone } = isWeapon
      ? { shortName: label, formBadge: null, formTone: null }
      : parseTileForm(label, cat, isEn);
    tiles.push({
      label,
      shortName,
      formBadge,
      formTone,
      searchKey: `${label} ${shortName} ${formBadge ?? ''} ${statId} ${cat?.id ?? ''} ${cat?.internal ?? ''}`.toLowerCase(),
      count: st.count,
      hasActive: st.hasActive,
      iconUrl: resolveIcon(cat),
      color: colorForLabel(label),
      isWeapon,
    });
  }

  // 2. Remaining catalog characters & weapons (0 installed mods)
  for (const cat of catalogChars) {
    if (seen.has(cat.display_name)) {
      continue;
    }
    seen.add(cat.display_name);
    const st = statByLabel.get(cat.display_name) ?? { count: 0, hasActive: false };
    const isWeapon = cat.kind === 'weapon' || cat.id.toLowerCase().startsWith('wpn_');
    const { shortName, formBadge, formTone } = isWeapon
      ? { shortName: cat.display_name, formBadge: null, formTone: null }
      : parseTileForm(cat.display_name, cat, isEn);
    tiles.push({
      label: cat.display_name,
      shortName,
      formBadge,
      formTone,
      searchKey: `${cat.display_name} ${shortName} ${formBadge ?? ''} ${cat.id} ${cat.internal}`.toLowerCase(),
      count: st.count,
      hasActive: st.hasActive,
      iconUrl: resolveIcon(cat),
      color: colorForLabel(cat.display_name),
      isWeapon,
    });
  }

  return tiles;
}

function OperatorAvatarTile({
  tile,
  selected,
  eager = false,
  onClick,
}: {
  tile: OperatorTileModel;
  selected: boolean;
  eager?: boolean;
  onClick: () => void;
}) {
  const [imgErr, setImgErr] = useState(false);
  useEffect(() => {
    setImgErr(false);
  }, [tile.iconUrl]);

  const bg = `linear-gradient(145deg, ${tile.color} 0%, color-mix(in srgb, ${tile.color} 42%, #0d1016) 100%)`;
  return (
    <button
      type="button"
      className={selected ? 'studio-op-tile studio-op-tile-selected' : 'studio-op-tile'}
      data-empty={tile.count === 0 && !selected ? '1' : undefined}
      title={`${tile.label} (${tile.count})`}
      onClick={onClick}
    >
      <div className="studio-op-tile-media" data-weapon={tile.isWeapon ? '1' : undefined}>
        {tile.iconUrl && !imgErr ? (
          <img
            src={tile.iconUrl}
            alt=""
            loading={eager ? 'eager' : 'lazy'}
            decoding="async"
            className="studio-op-tile-img"
            onError={() => setImgErr(true)}
          />
        ) : (
          <div className="studio-op-tile-mono" style={{ background: bg }}>
            {tile.shortName.slice(0, 1)}
          </div>
        )}
        {tile.hasActive ? <span className="studio-op-tile-dot" aria-hidden="true" /> : null}
        {tile.count > 0 ? <span className="studio-op-tile-cnt">{tile.count}</span> : null}
        {tile.formBadge && tile.formTone ? (
          <span className={`studio-op-tile-form studio-op-tile-form-${tile.formTone}`}>
            {tile.formBadge}
          </span>
        ) : null}
      </div>
      <span className="studio-op-tile-name">
        <span className="studio-op-tile-name-text">{tile.shortName}</span>
      </span>
    </button>
  );
}

export function LibraryToolbar({
  showCharRail,
  onToggleCharRail,
  charFilter,
  onSelectChar,
  totalCount,
  charStats,
  catalogChars,
  ecosystem,
  enabledEcosystems,
  onSwitchEcosystem,
  statusFilter,
  onChangeStatusFilter,
  statusCounts,
  activeBadge,
  leftExtra,
  query,
  onChangeQuery,
  sortMode,
  onChangeSortMode,
  viewMode,
  onChangeViewMode,
  selectMode,
  onToggleSelectMode,
  selectedCount,
  toolsCapsule,
  primaryAction,
}: {
  showCharRail: boolean;
  onToggleCharRail: () => void;
  charFilter: string;
  onSelectChar: (charName: string) => void;
  totalCount: number;
  charStats: CharStatTuple[];
  catalogChars: CharacterEntry[];
  ecosystem: EcosystemId;
  enabledEcosystems: EcosystemId[];
  onSwitchEcosystem: (eco: EcosystemId) => void;
  statusFilter: StatusFilter;
  onChangeStatusFilter: (next: StatusFilter) => void;
  statusCounts: Record<StatusFilter, number>;
  activeBadge?: ReactNode;
  leftExtra?: ReactNode;
  query: string;
  onChangeQuery: (next: string) => void;
  sortMode: SortMode;
  onChangeSortMode: (next: SortMode) => void;
  viewMode: 'grid' | 'list';
  onChangeViewMode: (next: 'grid' | 'list') => void;
  selectMode?: boolean;
  onToggleSelectMode?: () => void;
  selectedCount?: number;
  toolsCapsule?: ReactNode;
  primaryAction?: ReactNode;
}) {
  const { t, i18n } = useTranslation();
  const isEn = i18n.language.toLowerCase().startsWith('en');
  const [popOpen, setPopOpen] = useState(false);
  const [popSearch, setPopSearch] = useState('');
  const [popScope, setPopScope] = useState<RailScope>('installed');
  const [searchOpen, setSearchOpen] = useState(false);
  const [sortOpen, setSortOpen] = useState(false);
  const searchInputRef = useRef<HTMLInputElement>(null);

  const isSearchExpanded = searchOpen || query.length > 0;

  useEffect(() => {
    const onKey = (ev: KeyboardEvent) => {
      if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === 'f') {
        const tag = (ev.target as HTMLElement | null)?.tagName;
        if (tag === 'INPUT' || tag === 'TEXTAREA') return;
        ev.preventDefault();
        setSortOpen(false);
        setSearchOpen(true);
        requestAnimationFrame(() => searchInputRef.current?.focus());
      } else if (ev.key === 'Escape' && sortOpen) {
        setSortOpen(false);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [sortOpen]);

  const sortOptions: { value: SortMode; label: string }[] = useMemo(
    () => [
      { value: 'active', label: t('library.sortActive', '启用优先') },
      { value: 'imported_desc', label: t('library.sortImportedDesc', '最新导入') },
      { value: 'imported_asc', label: t('library.sortImportedAsc', '最早导入') },
      { value: 'name', label: t('library.sortName', '按名称') },
      { value: 'size', label: t('library.sortSize', '体积优先') },
      { value: 'switches', label: t('library.sortSwitches', '按键优先') },
    ],
    [t],
  );
  const currentSortLabel =
    sortOptions.find((o) => o.value === sortMode)?.label ?? t('library.sortActive', '启用优先');

  const allTiles = useMemo(
    () => buildOperatorTiles(charStats, catalogChars, isEn),
    [charStats, catalogChars, isEn],
  );
  const installedWeaponCount = useMemo(
    () => allTiles.filter((tile) => tile.count > 0 && tile.isWeapon).length,
    [allTiles],
  );
  const popTiles = useMemo(() => {
    const q = popSearch.trim().toLowerCase();
    return allTiles.filter((tile) => {
      if (popScope === 'installed' && (tile.count === 0 || tile.isWeapon)) return false;
      if (popScope === 'weapons' && !tile.isWeapon) return false;
      if (popScope === 'all' && tile.isWeapon) return false;
      if (q && !tile.searchKey.includes(q)) return false;
      return true;
    });
  }, [allTiles, popScope, popSearch]);

  const showEcoSwitch = !showCharRail && enabledEcosystems.length > 1;

  return (
    <div className="lib-single-bar" style={{ position: 'relative' }}>
      <div className="lib-single-left">
        <button
          type="button"
          className="lib-rail-toggle"
          aria-pressed={showCharRail}
          title={
            showCharRail
              ? t('library.hideChars', '收起角色栏')
              : t('library.showChars', '展开角色栏')
          }
          aria-label={
            showCharRail
              ? t('library.hideChars', '收起角色栏')
              : t('library.showChars', '展开角色栏')
          }
          onClick={() => {
            setPopOpen(false);
            onToggleCharRail();
          }}
        >
          <SidebarToggleIcon size={14} />
        </button>

        {!showCharRail ? (
          <button
            type="button"
            className="studio-gallery-chip"
            style={{ cursor: 'pointer', color: 'var(--studio-text)', fontWeight: 600 }}
            onClick={() => setPopOpen((v) => !v)}
          >
            <span>{charFilter || t('library.allChars', '全部干员')}</span>
            <span style={{ opacity: 0.65 }}>▾</span>
          </button>
        ) : null}

        {showEcoSwitch ? (
          <div className="studio-seg-group" role="group">
            {enabledEcosystems.map((eco) => (
              <button
                key={eco}
                type="button"
                className={`studio-seg-btn ${ecosystem === eco ? 'studio-seg-btn-active' : ''}`}
                onClick={() => onSwitchEcosystem(eco)}
              >
                <span>{eco.toUpperCase()}</span>
                {eco !== 'eff' ? (
                  <span className="studio-exp-badge" style={{ fontSize: 9.5, padding: '0 4px' }}>
                    {t('eco.experimentalShort', '实验')}
                  </span>
                ) : null}
              </button>
            ))}
          </div>
        ) : null}

        <div className="studio-seg-group" role="group">
          {(['all', 'active', 'archived'] as const).map((st) => {
            const label =
              st === 'all'
                ? t('library.filterAll', '全部')
                : st === 'active'
                  ? t('library.filterActive', '已启用')
                  : t('library.filterArchived', '未启用');
            return (
              <button
                key={st}
                type="button"
                className={`studio-seg-btn ${statusFilter === st ? 'studio-seg-btn-active' : ''}`}
                onClick={() => onChangeStatusFilter(st)}
              >
                <span>{label}</span>
                <span className="lib-seg-count">{statusCounts[st]}</span>
              </button>
            );
          })}
        </div>

        {leftExtra}
        {activeBadge}
      </div>

      <div className="lib-single-right">
        {/* Click-to-expand Search Icon Button */}
        {isSearchExpanded ? (
          <label className="lib-search-pill" data-open="true">
            <SearchIcon size={13} className="lib-search-icon" />
            <input
              ref={searchInputRef}
              type="text"
              aria-label={t('library.search', '搜索模组、角色或备注…')}
              placeholder={t('library.search', '搜索模组、角色或备注…')}
              value={query}
              onChange={(e) => onChangeQuery(e.target.value)}
              onBlur={() => {
                if (!query.trim()) {
                  setSearchOpen(false);
                }
              }}
              onKeyDown={(e) => {
                if (e.key === 'Escape') {
                  e.preventDefault();
                  onChangeQuery('');
                  setSearchOpen(false);
                  searchInputRef.current?.blur();
                }
              }}
            />
            <button
              type="button"
              className="lib-search-clear"
              aria-label={t('common.clear', '清除')}
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => {
                onChangeQuery('');
                setSearchOpen(false);
              }}
            >
              <CloseIcon size={12} />
            </button>
          </label>
        ) : (
          <button
            type="button"
            className="lib-search-pill"
            data-open="false"
            title={`${t('library.search', '搜索模组、角色或备注…')} (Ctrl+F)`}
            aria-label={t('library.search', '搜索模组、角色或备注…')}
            onClick={() => {
              setSortOpen(false);
              setSearchOpen(true);
              requestAnimationFrame(() => searchInputRef.current?.focus());
            }}
          >
            <SearchIcon size={14} />
          </button>
        )}

        {/* Capsule 1: Browse Controls (Sort / View / Multi-select) */}
        <div className="lib-icon-capsule">
          <div className="lib-cap-slot">
            <button
              type="button"
              className={`lib-cap-btn ${sortOpen ? 'is-active' : ''}`}
              aria-expanded={sortOpen}
              title={`${t('library.sortLabel', '排序')}：${currentSortLabel}`}
              aria-label={`${t('library.sortLabel', '排序')}：${currentSortLabel}`}
              onClick={() => setSortOpen((v) => !v)}
            >
              <SortArrowsIcon size={14} />
              {sortMode !== 'active' ? (
                <span className="lib-cap-dot is-accent" aria-hidden="true" />
              ) : null}
            </button>
            {sortOpen ? (
              <>
                <div
                  className="lib-manage-backdrop"
                  onClick={() => setSortOpen(false)}
                />
                <div className="lib-sort-popover" role="menu">
                  {sortOptions.map((opt) => (
                    <button
                      key={opt.value}
                      type="button"
                      role="menuitemradio"
                      aria-checked={sortMode === opt.value}
                      className={`lib-manage-item ${sortMode === opt.value ? 'is-selected' : ''}`}
                      onClick={() => {
                        onChangeSortMode(opt.value);
                        setSortOpen(false);
                      }}
                    >
                      <span className="lib-manage-lbl">{opt.label}</span>
                      {sortMode === opt.value ? (
                        <span className="lib-sort-check">
                          <CheckIcon size={13} />
                        </span>
                      ) : null}
                    </button>
                  ))}
                </div>
              </>
            ) : null}
          </div>

          <button
            type="button"
            className="lib-cap-btn"
            title={
              viewMode === 'grid'
                ? t('library.listView', '切换为列表视图')
                : t('library.gridView', '切换为网格视图')
            }
            aria-label={
              viewMode === 'grid'
                ? t('library.listView', '切换为列表视图')
                : t('library.gridView', '切换为网格视图')
            }
            onClick={() => onChangeViewMode(viewMode === 'grid' ? 'list' : 'grid')}
          >
            {viewMode === 'grid' ? <GridIcon size={14} /> : <ListIcon size={14} />}
          </button>

          {onToggleSelectMode ? (
            <button
              type="button"
              className={`lib-cap-btn ${selectMode ? 'is-primary' : ''}`}
              aria-pressed={selectMode}
              title={t('library.multiSelectHint', '进入多选模式，点击卡片勾选')}
              aria-label={t('library.multiSelect', '多选')}
              onClick={onToggleSelectMode}
            >
              <CheckSquareIcon size={14} />
              {selectMode && (selectedCount ?? 0) > 0 ? (
                <span className="lib-cap-count">{selectedCount}</span>
              ) : null}
            </button>
          ) : null}
        </div>

        {/* Capsule 2: Library Tools (VRAM / Manage / Refresh) */}
        {toolsCapsule ? <div className="lib-icon-capsule">{toolsCapsule}</div> : null}

        {primaryAction}
      </div>

      {/* 6-Column Full-Roster Avatar Popover when rail is collapsed */}
      {!showCharRail && popOpen ? (
        <>
          <div
            style={{ position: 'fixed', inset: 0, zIndex: 70 }}
            onClick={() => setPopOpen(false)}
          />
          <div
            className="studio-glass-card"
            style={{
              position: 'absolute',
              top: 38,
              left: 0,
              width: 580,
              maxWidth: 'calc(100vw - 44px)',
              zIndex: 75,
              borderRadius: 'var(--studio-r-card)',
              border: '1px solid var(--studio-border-strong)',
              background: 'var(--studio-card-bg)',
              boxShadow: '0 18px 46px rgba(0,0,0,0.34)',
              padding: 12,
              display: 'flex',
              flexDirection: 'column',
              gap: 10,
            }}
          >
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
              <label className="lib-char-search" style={{ flex: 1, minWidth: 140 }}>
                <SearchIcon size={12} className="lib-search-icon" />
                <input
                  type="text"
                  placeholder={t('library.searchChar', '搜索干员…')}
                  value={popSearch}
                  onChange={(e) => setPopSearch(e.target.value)}
                />
              </label>
              <div className="studio-seg-group" style={{ flexShrink: 0 }}>
                {(
                  [
                    ['installed', t('library.scopeInstalled', '已有')],
                    ['all', t('library.scopeAll', '全部')],
                    [
                      'weapons',
                      installedWeaponCount > 0
                        ? `${t('library.scopeWeapons', '武器')} ${installedWeaponCount}`
                        : t('library.scopeWeapons', '武器'),
                    ],
                  ] as [RailScope, string][]
                ).map(([sc, label]) => (
                  <button
                    key={sc}
                    type="button"
                    className={`studio-seg-btn ${popScope === sc ? 'studio-seg-btn-active' : ''}`}
                    onClick={() => setPopScope(sc)}
                  >
                    {label}
                  </button>
                ))}
              </div>
            </div>
            <div className="studio-op-popover-grid">
              <button
                type="button"
                className={
                  charFilter === ''
                    ? 'studio-op-tile studio-op-tile-all studio-op-tile-selected'
                    : 'studio-op-tile studio-op-tile-all'
                }
                onClick={() => {
                  onSelectChar('');
                  setPopOpen(false);
                }}
              >
                <strong style={{ fontSize: 12.5 }}>{t('library.filterAll', '全部')}</strong>
                <span style={{ fontSize: 11, color: 'var(--studio-text-muted)' }}>{totalCount}</span>
              </button>
              {popTiles.map((tile, idx) => (
                <OperatorAvatarTile
                  key={tile.label}
                  tile={tile}
                  selected={charFilter === tile.label}
                  eager={idx < 30}
                  onClick={() => {
                    onSelectChar(tile.label);
                    setPopOpen(false);
                  }}
                />
              ))}
            </div>
          </div>
        </>
      ) : null}
    </div>
  );
}

export function LibraryCharRail({
  ecosystem,
  enabledEcosystems,
  onSwitchEcosystem,
  totalCount,
  charStats,
  catalogChars,
  charFilter,
  onSelectChar,
  charSearch,
  onChangeCharSearch,
  groups,
  groupFilter,
  onSelectGroup,
  onManageGroups,
  onNewGroup,
  showGroups = false,
}: {
  ecosystem?: EcosystemId;
  enabledEcosystems?: EcosystemId[];
  onSwitchEcosystem?: (eco: EcosystemId) => void;
  totalCount: number;
  charStats: CharStatTuple[];
  catalogChars: CharacterEntry[];
  charFilter: string;
  onSelectChar: (charName: string) => void;
  charSearch: string;
  onChangeCharSearch: (next: string) => void;
  groups?: GroupStatModel[];
  groupFilter?: string;
  onSelectGroup?: (groupId: string) => void;
  onManageGroups?: () => void;
  onNewGroup?: () => void;
  showGroups?: boolean;
}) {
  const { t, i18n } = useTranslation();
  const isEn = i18n.language.toLowerCase().startsWith('en');
  const [scope, setScope] = useState<RailScope>('installed');
  const [mode, setMode] = useState<RailMode>('avatar');
  const showEcoSwitch =
    Boolean(onSwitchEcosystem) && (enabledEcosystems?.length ?? 0) > 1;

  const allTiles = useMemo(
    () => buildOperatorTiles(charStats, catalogChars, isEn),
    [charStats, catalogChars, isEn],
  );

  const installedCount = useMemo(
    () => allTiles.filter((tile) => tile.count > 0 && !tile.isWeapon).length,
    [allTiles],
  );
  const allOpCount = useMemo(() => allTiles.filter((tile) => !tile.isWeapon).length, [allTiles]);
  const installedWeaponCount = useMemo(
    () => allTiles.filter((tile) => tile.count > 0 && tile.isWeapon).length,
    [allTiles],
  );

  const visibleTiles = useMemo(() => {
    const q = charSearch.trim().toLowerCase();
    return allTiles.filter((tile) => {
      if (scope === 'installed' && (tile.count === 0 || tile.isWeapon)) return false;
      if (scope === 'weapons' && !tile.isWeapon) return false;
      if (scope === 'all' && tile.isWeapon) return false;
      if (q && !tile.searchKey.includes(q)) return false;
      return true;
    });
  }, [allTiles, scope, charSearch]);

  return (
    <aside className="lib-char-rail studio-op-rail">
      {showEcoSwitch ? (
        <div className="studio-seg-group" role="group" style={{ width: '100%' }}>
          {(enabledEcosystems ?? []).map((eco) => (
            <button
              key={eco}
              type="button"
              className={`studio-seg-btn ${ecosystem === eco ? 'studio-seg-btn-active' : ''}`}
              style={{ flex: 1, justifyContent: 'center', padding: '0 6px' }}
              onClick={() => onSwitchEcosystem?.(eco)}
            >
              <span>{eco.toUpperCase()}</span>
            </button>
          ))}
        </div>
      ) : null}
      <div className="lib-char-top-row">
        <label className="lib-char-search">
          <SearchIcon size={12} className="lib-search-icon" />
          <input
            type="text"
            aria-label={t('library.searchChar', '筛选干员…')}
            placeholder={t('library.searchChar', '筛选干员…')}
            value={charSearch}
            onChange={(e) => onChangeCharSearch(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Escape' && charSearch) {
                e.preventDefault();
                onChangeCharSearch('');
              }
            }}
          />
          {charSearch ? (
            <button
              type="button"
              className="lib-search-clear"
              aria-label={t('common.clear', '清除')}
              onClick={() => onChangeCharSearch('')}
            >
              <CloseIcon size={11} />
            </button>
          ) : null}
        </label>
        <div className="studio-seg-group" style={{ padding: 2, flexShrink: 0 }}>
          <button
            type="button"
            className={`studio-seg-btn ${mode === 'avatar' ? 'studio-seg-btn-active' : ''}`}
            style={{ height: 22, padding: '0 6px', fontSize: 11 }}
            onClick={() => setMode('avatar')}
          >
            {t('library.railAvatar', '头像')}
          </button>
          <button
            type="button"
            className={`studio-seg-btn ${mode === 'list' ? 'studio-seg-btn-active' : ''}`}
            style={{ height: 22, padding: '0 6px', fontSize: 11 }}
            onClick={() => setMode('list')}
          >
            {t('library.railList', '列表')}
          </button>
        </div>
      </div>

      <div className="studio-seg-group" style={{ width: '100%' }}>
        {(
          [
            ['installed', `${t('library.scopeInstalled', '已有')} ${installedCount}`],
            ['all', `${t('library.scopeAll', '全部')} ${allOpCount}`],
            [
              'weapons',
              installedWeaponCount > 0
                ? `${t('library.scopeWeapons', '武器')} ${installedWeaponCount}`
                : t('library.scopeWeapons', '武器'),
            ],
          ] as [RailScope, string][]
        ).map(([sc, label]) => (
          <button
            key={sc}
            type="button"
            className={`studio-seg-btn ${scope === sc ? 'studio-seg-btn-active' : ''}`}
            style={{ flex: 1, justifyContent: 'center', padding: '0 4px', fontSize: 11 }}
            onClick={() => setScope(sc)}
          >
            {label}
          </button>
        ))}
      </div>

      {mode === 'avatar' ? (
        <div className="studio-op-grid" style={{ flex: 1, minHeight: 0 }}>
          <button
            type="button"
            className={
              charFilter === '' && groupFilter === ''
                ? 'studio-op-tile studio-op-tile-all studio-op-tile-selected'
                : 'studio-op-tile studio-op-tile-all'
            }
            onClick={() => onSelectChar('')}
          >
            <strong style={{ fontSize: 12.5 }}>{t('library.filterAll', '全部')}</strong>
            <span style={{ fontSize: 11, color: 'var(--studio-text-muted)' }}>{totalCount}</span>
          </button>
          {visibleTiles.map((tile, idx) => (
            <OperatorAvatarTile
              key={tile.label}
              tile={tile}
              selected={charFilter === tile.label}
              eager={idx < 30}
              onClick={() => onSelectChar(tile.label)}
            />
          ))}
          {showGroups && scope !== 'weapons'
            ? (groups ?? []).map((group) => (
                <button
                  key={`group-${group.id}`}
                  type="button"
                  className={
                    groupFilter === group.id
                      ? 'studio-op-tile studio-op-tile-group studio-op-tile-selected'
                      : 'studio-op-tile studio-op-tile-group'
                  }
                  title={group.name}
                  onClick={() => onSelectGroup?.(group.id)}
                >
                  <div className="studio-op-tile-media">
                    <div
                      className="studio-op-tile-mono"
                      style={{
                        background: `linear-gradient(145deg, ${group.color || colorForLabel('group:' + group.name)} 0%, color-mix(in srgb, ${group.color || colorForLabel('group:' + group.name)} 42%, #0d1016) 100%)`,
                      }}
                    >
                      {group.name.slice(0, 1)}
                    </div>
                    {group.hasActive ? <span className="studio-op-tile-dot" aria-hidden="true" /> : null}
                    {group.count > 0 ? (
                      <span className="studio-op-tile-cnt">{group.count}</span>
                    ) : null}
                  </div>
                  <span className="studio-op-tile-name">
                    <span className="studio-op-tile-name-text">{group.name}</span>
                  </span>
                </button>
              ))
            : null}
          {showGroups && scope !== 'weapons' && (onNewGroup ?? onManageGroups) ? (
            <button
              type="button"
              className="studio-op-tile studio-op-tile-add"
              title={t('library.newGroup', '新建分组')}
              aria-label={t('library.newGroup', '新建分组')}
              onClick={onNewGroup ?? onManageGroups}
            >
              <span className="studio-op-tile-add-plus">＋</span>
              <span className="studio-op-tile-name">
                <span className="studio-op-tile-name-text">{t('library.newGroup', '新建分组')}</span>
              </span>
            </button>
          ) : null}
        </div>
      ) : (
        <div className="lib-char-list">
          <button
            type="button"
            className="lib-char-item"
            aria-pressed={charFilter === '' && groupFilter === ''}
            onClick={() => onSelectChar('')}
          >
            <span className="lib-char-item-main">
              <span className="lib-char-item-name">{t('library.allChars', '全部干员')}</span>
            </span>
            <span className="lib-char-count">{totalCount}</span>
          </button>
          {visibleTiles.map((tile) => (
            <button
              key={tile.label}
              type="button"
              className="lib-char-item"
              title={tile.label}
              aria-pressed={charFilter === tile.label}
              onClick={() => onSelectChar(tile.label)}
            >
              <span className="lib-char-item-main">
                {tile.iconUrl ? (
                  <img
                    src={tile.iconUrl}
                    alt=""
                    loading="eager"
                    decoding="async"
                    className="lib-char-mini-avatar"
                  />
                ) : tile.hasActive ? (
                  <span className="lib-char-dot" aria-hidden="true" />
                ) : null}
                <span className="lib-char-item-name">{tile.shortName}</span>
                {tile.formBadge && tile.formTone ? (
                  <span className={`lib-char-form-tag lib-char-form-${tile.formTone}`}>
                    {tile.formBadge}
                  </span>
                ) : null}
              </span>
              <span className="lib-char-item-right">
                {tile.hasActive && tile.iconUrl ? (
                  <span className="lib-char-dot" aria-hidden="true" />
                ) : null}
                <span className="lib-char-count">{tile.count}</span>
              </span>
            </button>
          ))}
          {showGroups
            ? (groups ?? []).map((group) => (
                <button
                  key={`group-${group.id}`}
                  type="button"
                  className="lib-char-item"
                  title={group.name}
                  aria-pressed={groupFilter === group.id}
                  onClick={() => onSelectGroup?.(group.id)}
                >
                  <span className="lib-char-item-main">
                    <span
                      className="lib-group-dot"
                      style={{ background: group.color || 'var(--studio-accent)' }}
                      aria-hidden="true"
                    />
                    <span className="lib-char-item-name">{group.name}</span>
                  </span>
                  <span className="lib-char-item-right">
                    {group.hasActive ? <span className="lib-char-dot" aria-hidden="true" /> : null}
                    <span className="lib-char-count">{group.count}</span>
                  </span>
                </button>
              ))
            : null}
          {showGroups && (onNewGroup ?? onManageGroups) ? (
            <button
              type="button"
              className="lib-char-item"
              onClick={onNewGroup ?? onManageGroups}
            >
              <span className="lib-char-item-main">
                <span className="lib-char-item-name">{t('library.newGroup', '新建分组')} ＋</span>
              </span>
            </button>
          ) : null}
        </div>
      )}
    </aside>
  );
}
