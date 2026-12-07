/** Shared filter toolbar, collapsible 3-column Operator Avatar Rail, and 6-column avatar popover for Mod Library. */
import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import {
  CloseIcon,
  GridIcon,
  ListIcon,
  SearchIcon,
  SidebarToggleIcon,
} from '../../components/Icons';
import { StudioSelect } from '../../components/StudioPrimitives';
import type { EcosystemId } from '../../ecosystems/types';
import { studioFileUrl } from '../../files/studioFileUrl';
import type { CharacterEntry } from '../../rpc/schema';
import type { SortMode, StatusFilter } from './libraryTypes';

type RailScope = 'installed' | 'all' | 'weapons';
type RailMode = 'avatar' | 'list';

interface OperatorTileModel {
  label: string;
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

function buildOperatorTiles(
  charStats: Array<[string, { count: number; hasActive: boolean }]>,
  catalogChars: CharacterEntry[],
): OperatorTileModel[] {
  const catalogByLabel = new Map<string, CharacterEntry>();
  for (const ch of catalogChars) {
    catalogByLabel.set(ch.display_name, ch);
    catalogByLabel.set(ch.id, ch);
  }

  const statByLabel = new Map<string, { count: number; hasActive: boolean }>();
  for (const [label, st] of charStats) {
    statByLabel.set(label, st);
  }

  const tiles: OperatorTileModel[] = [];
  const seen = new Set<string>();

  // 1. Installed mod characters first (sorted by active then count)
  for (const [label, st] of charStats) {
    seen.add(label);
    const cat = catalogByLabel.get(label);
    const isWeapon = Boolean(cat?.id.startsWith('wpn_') || /^wpn[_-]/i.test(label));
    tiles.push({
      label,
      searchKey: `${label} ${cat?.id ?? ''} ${cat?.internal ?? ''}`.toLowerCase(),
      count: st.count,
      hasActive: st.hasActive,
      iconUrl: cat?.icon ? studioFileUrl(cat.icon.rootId, cat.icon.relativePath) : null,
      color: colorForLabel(label),
      isWeapon,
    });
  }

  // 2. Remaining catalog characters (0 installed mods)
  for (const cat of catalogChars) {
    if (seen.has(cat.display_name)) {
      continue;
    }
    seen.add(cat.display_name);
    const st = statByLabel.get(cat.display_name) ?? { count: 0, hasActive: false };
    tiles.push({
      label: cat.display_name,
      searchKey: `${cat.display_name} ${cat.id} ${cat.internal}`.toLowerCase(),
      count: st.count,
      hasActive: st.hasActive,
      iconUrl: cat.icon ? studioFileUrl(cat.icon.rootId, cat.icon.relativePath) : null,
      color: colorForLabel(cat.display_name),
      isWeapon: cat.id.startsWith('wpn_'),
    });
  }

  return tiles;
}

function OperatorAvatarTile({
  tile,
  selected,
  onClick,
}: {
  tile: OperatorTileModel;
  selected: boolean;
  onClick: () => void;
}) {
  const [imgErr, setImgErr] = useState(false);
  const bg = `linear-gradient(145deg, ${tile.color} 0%, color-mix(in srgb, ${tile.color} 44%, #0d1016) 100%)`;
  const shortName = tile.label.replace('(女)', '♀').replace('(男)', '♂');
  return (
    <button
      type="button"
      className={selected ? 'studio-op-tile studio-op-tile-selected' : 'studio-op-tile'}
      style={{ opacity: tile.count === 0 && !selected ? 0.52 : 1 }}
      title={`${tile.label} (${tile.count})`}
      onClick={onClick}
    >
      {tile.iconUrl && !imgErr ? (
        <img
          src={tile.iconUrl}
          alt=""
          loading="lazy"
          decoding="async"
          className="studio-op-tile-img"
          onError={() => setImgErr(true)}
        />
      ) : (
        <div className="studio-op-tile-mono" style={{ background: bg }}>
          {tile.label.slice(0, 1)}
        </div>
      )}
      <div className="studio-op-tile-scrim" />
      {tile.hasActive ? <span className="studio-op-tile-dot" aria-hidden="true" /> : null}
      {tile.count > 0 ? <span className="studio-op-tile-cnt">{tile.count}</span> : null}
      <span className="studio-op-tile-name">{shortName}</span>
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
  query,
  onChangeQuery,
  sortMode,
  onChangeSortMode,
  viewMode,
  onChangeViewMode,
}: {
  showCharRail: boolean;
  onToggleCharRail: () => void;
  charFilter: string;
  onSelectChar: (charName: string) => void;
  totalCount: number;
  charStats: Array<[string, { count: number; hasActive: boolean }]>;
  catalogChars: CharacterEntry[];
  ecosystem: EcosystemId;
  enabledEcosystems: EcosystemId[];
  onSwitchEcosystem: (eco: EcosystemId) => void;
  statusFilter: StatusFilter;
  onChangeStatusFilter: (next: StatusFilter) => void;
  statusCounts: Record<StatusFilter, number>;
  query: string;
  onChangeQuery: (next: string) => void;
  sortMode: SortMode;
  onChangeSortMode: (next: SortMode) => void;
  viewMode: 'grid' | 'list';
  onChangeViewMode: (next: 'grid' | 'list') => void;
}) {
  const { t } = useTranslation();
  const [popOpen, setPopOpen] = useState(false);
  const [popSearch, setPopSearch] = useState('');
  const [popScope, setPopScope] = useState<RailScope>('installed');

  const allTiles = useMemo(
    () => buildOperatorTiles(charStats, catalogChars),
    [charStats, catalogChars],
  );
  const popTiles = useMemo(() => {
    const q = popSearch.trim().toLowerCase();
    return allTiles.filter((tile) => {
      if (popScope === 'installed' && tile.count === 0) return false;
      if (popScope === 'weapons' && !tile.isWeapon) return false;
      if (popScope === 'all' && tile.isWeapon) return false;
      if (q && !tile.searchKey.includes(q)) return false;
      return true;
    });
  }, [allTiles, popScope, popSearch]);

  const showEcoSwitch = enabledEcosystems.length > 1;

  return (
    <div className="lib-toolbar" style={{ position: 'relative' }}>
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
        <SidebarToggleIcon size={15} />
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

      <label className="lib-search-box">
        <SearchIcon size={13} className="lib-search-icon" />
        <input
          type="text"
          aria-label={t('library.search', '搜索模组…')}
          placeholder={t('library.search', '搜索模组…')}
          value={query}
          onChange={(e) => onChangeQuery(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Escape' && query) {
              e.preventDefault();
              onChangeQuery('');
            }
          }}
        />
        {query ? (
          <button
            type="button"
            className="lib-search-clear"
            aria-label={t('common.clear', '清除')}
            onClick={() => onChangeQuery('')}
          >
            <CloseIcon size={12} />
          </button>
        ) : null}
      </label>

      <div className="lib-toolbar-spacer" />

      <StudioSelect
        size="small"
        value={sortMode}
        onChange={(val) => onChangeSortMode(val as SortMode)}
        style={{ width: 136 }}
        options={[
          { value: 'active', label: t('library.sortActive', '启用优先') },
          { value: 'name', label: t('library.sortName', '按名称') },
          { value: 'size', label: t('library.sortSize', '体积优先') },
          { value: 'switches', label: t('library.sortSwitches', '按键优先') },
        ]}
      />

      <div className="studio-seg-group" role="group">
        <button
          type="button"
          className={`studio-seg-btn ${viewMode === 'grid' ? 'studio-seg-btn-active' : ''}`}
          onClick={() => onChangeViewMode('grid')}
          title={t('library.gridView', '网格视图')}
        >
          <GridIcon size={13} />
        </button>
        <button
          type="button"
          className={`studio-seg-btn ${viewMode === 'list' ? 'studio-seg-btn-active' : ''}`}
          onClick={() => onChangeViewMode('list')}
          title={t('library.listView', '列表视图')}
        >
          <ListIcon size={13} />
        </button>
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
              width: 560,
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
              <label className="lib-char-search" style={{ flex: 1, minWidth: 160 }}>
                <SearchIcon size={12} className="lib-search-icon" />
                <input
                  type="text"
                  placeholder={t('library.searchChar', '搜索干员…')}
                  value={popSearch}
                  onChange={(e) => setPopSearch(e.target.value)}
                />
              </label>
              <div className="studio-seg-group">
                {(
                  [
                    ['installed', t('library.scopeInstalled', '已有')],
                    ['all', t('library.scopeAll', '全部')],
                    ['weapons', t('library.scopeWeapons', '武器')],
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
                  charFilter === '' ? 'studio-op-tile studio-op-tile-selected' : 'studio-op-tile'
                }
                style={{ alignItems: 'center', justifyContent: 'center', gap: 2 }}
                onClick={() => {
                  onSelectChar('');
                  setPopOpen(false);
                }}
              >
                <strong style={{ fontSize: 12.5 }}>{t('library.filterAll', '全部')}</strong>
                <span style={{ fontSize: 11, color: 'var(--studio-text-muted)' }}>{totalCount}</span>
              </button>
              {popTiles.map((tile) => (
                <OperatorAvatarTile
                  key={tile.label}
                  tile={tile}
                  selected={charFilter === tile.label}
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
  totalCount,
  charStats,
  catalogChars,
  charFilter,
  onSelectChar,
  charSearch,
  onChangeCharSearch,
}: {
  totalCount: number;
  charStats: Array<[string, { count: number; hasActive: boolean }]>;
  catalogChars: CharacterEntry[];
  charFilter: string;
  onSelectChar: (charName: string) => void;
  charSearch: string;
  onChangeCharSearch: (next: string) => void;
}) {
  const { t } = useTranslation();
  const [scope, setScope] = useState<RailScope>('installed');
  const [mode, setMode] = useState<RailMode>('avatar');

  const allTiles = useMemo(
    () => buildOperatorTiles(charStats, catalogChars),
    [charStats, catalogChars],
  );

  const installedCount = useMemo(
    () => allTiles.filter((tile) => tile.count > 0 && !tile.isWeapon).length,
    [allTiles],
  );
  const allOpCount = useMemo(() => allTiles.filter((tile) => !tile.isWeapon).length, [allTiles]);

  const visibleTiles = useMemo(() => {
    const q = charSearch.trim().toLowerCase();
    return allTiles.filter((tile) => {
      if (scope === 'installed' && tile.count === 0) return false;
      if (scope === 'weapons' && !tile.isWeapon) return false;
      if (scope === 'all' && tile.isWeapon) return false;
      if (q && !tile.searchKey.includes(q)) return false;
      return true;
    });
  }, [allTiles, scope, charSearch]);

  return (
    <aside className="lib-char-rail studio-op-rail">
      <div style={{ display: 'flex', alignItems: 'center', gap: 5 }}>
        <label className="lib-char-search" style={{ flex: 1 }}>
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
        <div className="studio-seg-group" style={{ padding: 2 }}>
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
            ['weapons', t('library.scopeWeapons', '武器')],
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
              charFilter === '' ? 'studio-op-tile studio-op-tile-selected' : 'studio-op-tile'
            }
            style={{ alignItems: 'center', justifyContent: 'center', gap: 2 }}
            onClick={() => onSelectChar('')}
          >
            <strong style={{ fontSize: 12.5 }}>{t('library.filterAll', '全部')}</strong>
            <span style={{ fontSize: 11, color: 'var(--studio-text-muted)' }}>{totalCount}</span>
          </button>
          {visibleTiles.map((tile) => (
            <OperatorAvatarTile
              key={tile.label}
              tile={tile}
              selected={charFilter === tile.label}
              onClick={() => onSelectChar(tile.label)}
            />
          ))}
        </div>
      ) : (
        <div className="lib-char-list">
          <button
            type="button"
            className="lib-char-item"
            aria-pressed={charFilter === ''}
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
                {tile.hasActive ? <span className="lib-char-dot" aria-hidden="true" /> : null}
                <span className="lib-char-item-name">{tile.label}</span>
              </span>
              <span className="lib-char-count">{tile.count}</span>
            </button>
          ))}
        </div>
      )}
    </aside>
  );
}
