import { useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ChevronRightIcon, CloseIcon, FolderIcon, SearchIcon } from '../../components/Icons';
import { studioFileUrl } from '../../files/studioFileUrl';
import { useAppStore } from '../../stores/appStore';
import type { ViewerPackageItem } from './types';

type LoaderTab = 'efmi' | 'eff' | 'bem';

const LOADER_TABS: Array<{ id: LoaderTab; labelKey: string; fallback: string }> = [
  { id: 'efmi', labelKey: 'viewer.sourceEfmi', fallback: 'EFMI' },
  { id: 'eff', labelKey: 'viewer.sourceEff', fallback: 'EFF' },
  { id: 'bem', labelKey: 'viewer.sourceBem', fallback: 'BEM' },
];

function packageLoaderOf(pkg: ViewerPackageItem): LoaderTab {
  if (pkg.source === 'efmi' || pkg.ecosystem === 'efmi') {
    return 'efmi';
  }
  if (pkg.source === 'bem' || pkg.ecosystem === 'bem') {
    return 'bem';
  }
  return 'eff';
}

const CATEGORIES = {
  operator: ['干员', 'Operators'],
  npc: ['主要 NPC', 'Main NPCs'],
  minor: ['次要 NPC', 'Minor NPCs'],
  generic: ['通用 NPC', 'Generic NPCs'],
  weapon: ['武器', 'Weapons'],
  prop: ['道具', 'Props'],
  enemy: ['敌人', 'Enemies'],
  facility: ['设备', 'Facilities'],
  animal: ['动物', 'Animals'],
} as const;

type SortMode = 'default' | 'name' | 'size';

export interface PickerProps {
  packages: ViewerPackageItem[];
  loadingPackages: boolean;
  pathInput: string;
  onPathInputChange: (value: string) => void;
  onLoadPath: (path: string) => void;
  onLoadPackageItem: (item: ViewerPackageItem) => void;
  currentPath?: string;
  effOnly?: boolean;
}

const PICKER_SECTION_KEY = 'studio.viewer.pickerSection';
const PICKER_LOADER_KEY = 'studio.viewer.pickerLoader';
const PICKER_CATEGORY_KEY = 'studio.viewer.pickerCategory';

function readStoredSection(): 'official' | 'custom' | null {
  try {
    const raw = window.localStorage.getItem(PICKER_SECTION_KEY);
    if (raw === 'official' || raw === 'custom') {
      return raw;
    }
  } catch {
    // Storage may be unavailable.
  }
  return null;
}

function readStoredLoader(): LoaderTab | null {
  try {
    const raw = window.localStorage.getItem(PICKER_LOADER_KEY);
    if (raw === 'efmi' || raw === 'eff' || raw === 'bem') {
      return raw;
    }
  } catch {
    // Storage may be unavailable.
  }
  return null;
}

function readStoredCategory(): string | null {
  try {
    const raw = window.localStorage.getItem(PICKER_CATEGORY_KEY);
    if (raw && Object.hasOwn(CATEGORIES, raw)) {
      return raw;
    }
  } catch {
    // Storage may be unavailable.
  }
  return null;
}

export function PackageSelectorContent({
  packages,
  loadingPackages,
  pathInput,
  onPathInputChange,
  onLoadPath,
  onLoadPackageItem,
  currentPath,
  effOnly = false,
}: PickerProps) {
  const { t, i18n } = useTranslation();
  const zh = i18n.language.startsWith('zh');
  const activeEcosystem = useAppStore((s) => s.activeEcosystem);
  const current = packages.find((item) => item.path === currentPath);
  const [sectionState, setSection] = useState<'official' | 'custom'>(
    () =>
      effOnly
        ? 'custom'
        : readStoredSection() ?? (current && current.source !== 'official' ? 'custom' : 'official'),
  );
  const [loaderState, setLoader] = useState<LoaderTab>(
    () =>
      effOnly
        ? 'eff'
        : readStoredLoader() ??
          (current && current.source !== 'official' ? packageLoaderOf(current) : activeEcosystem),
  );
  const section: 'official' | 'custom' = effOnly ? 'custom' : sectionState;
  const loader: LoaderTab = effOnly ? 'eff' : loaderState;
  const [character, setCharacter] = useState('');
  const [charQuery, setCharQuery] = useState('');
  const [category, setCategory] = useState(
    () => readStoredCategory() ?? current?.category ?? 'operator',
  );

  useEffect(() => {
    if (effOnly) return;
    try {
      window.localStorage.setItem(PICKER_SECTION_KEY, section);
    } catch {
      // Storage may be unavailable.
    }
  }, [effOnly, section]);

  useEffect(() => {
    if (effOnly) return;
    try {
      window.localStorage.setItem(PICKER_LOADER_KEY, loader);
    } catch {
      // Storage may be unavailable.
    }
  }, [effOnly, loader]);

  useEffect(() => {
    if (effOnly) return;
    try {
      window.localStorage.setItem(PICKER_CATEGORY_KEY, category);
    } catch {
      // Storage may be unavailable.
    }
  }, [effOnly, category]);

  const [query, setQuery] = useState('');
  const [sort, setSort] = useState<SortMode>('default');
  const [manual, setManual] = useState(false);

  const official = section === 'official';
  const categoryNames = CATEGORIES[category as keyof typeof CATEGORIES] ?? CATEGORIES.operator;
  const searchLabel = official
    ? zh
      ? `搜索${categoryNames[0].replace(' NPC', 'NPC')}`
      : `Search ${categoryNames[1]}`
    : t('viewer.searchPackages');

  const counts = useMemo(() => {
    const next = { all: packages.length, official: 0, efmi: 0, eff: 0, bem: 0 };
    for (const item of packages) {
      if (item.source === 'official') {
        next.official++;
      } else {
        next[packageLoaderOf(item)]++;
      }
    }
    return next;
  }, [packages]);
  const customTotal = counts.all - counts.official;

  const candidates = useMemo(
    () =>
      packages.filter((pkg) =>
        official
          ? pkg.source === 'official' && (pkg.category ?? 'operator') === category
          : pkg.source !== 'official' && packageLoaderOf(pkg) === loader,
      ),
    [packages, official, category, loader],
  );

  const characterEntries = useMemo(() => {
    if (official) {
      return [];
    }
    const map = new Map<string, { count: number; activeCount: number }>();
    for (const item of candidates) {
      if (!item.charDisplay) {
        continue;
      }
      const entry = map.get(item.charDisplay) ?? { count: 0, activeCount: 0 };
      entry.count++;
      if (item.active) {
        entry.activeCount++;
      }
      map.set(item.charDisplay, entry);
    }
    return Array.from(map.entries())
      .map(([name, info]) => ({ name, count: info.count, activeCount: info.activeCount }))
      .sort((a, b) => a.name.localeCompare(b.name, i18n.language));
  }, [candidates, official, i18n.language]);

  const visibleCharacters = useMemo(() => {
    const needle = charQuery.trim().toLowerCase();
    if (!needle) {
      return characterEntries;
    }
    return characterEntries.filter((entry) => entry.name.toLowerCase().includes(needle));
  }, [characterEntries, charQuery]);

  const filtered = useMemo(() => {
    const needle = query.trim().toLowerCase();
    const base = candidates.filter(
      (pkg) =>
        (official || !character || pkg.charDisplay === character) &&
        (!needle ||
          [pkg.charDisplay, pkg.name, pkg.folderName ?? '']
            .join(' ')
            .toLowerCase()
            .includes(needle)),
    );
    if (official || sort === 'default') {
      return base;
    }
    const copy = [...base];
    if (sort === 'name') {
      copy.sort((a, b) => a.name.localeCompare(b.name, i18n.language));
    } else if (sort === 'size') {
      copy.sort(
        (a, b) =>
          (b.sizeMb ?? -1) - (a.sizeMb ?? -1) || a.name.localeCompare(b.name, i18n.language),
      );
    }
    return copy;
  }, [candidates, official, character, query, sort, i18n.language]);

  const pageSize = official ? 96 : 60;
  const [page, setPage] = useState(0);
  const pageCount = Math.max(1, Math.ceil(filtered.length / pageSize));
  const currentPage = Math.min(page, pageCount - 1);
  const visible = filtered.slice(currentPage * pageSize, (currentPage + 1) * pageSize);
  const rangeFrom = filtered.length ? currentPage * pageSize + 1 : 0;
  const rangeTo = Math.min(filtered.length, (currentPage + 1) * pageSize);

  useEffect(() => {
    setPage(0);
  }, [section, loader, category, character, query, sort, packages]);

  const portraits = useRef<HTMLDivElement>(null);
  const showCharRail = !official && characterEntries.length > 1;
  const hasActiveFilters = Boolean(query.trim() || (!official && character));

  useEffect(() => {
    const grid = portraits.current;
    if (!grid) {
      return;
    }
    const selected = grid.querySelector<HTMLButtonElement>('[aria-pressed=true]');
    grid.scrollTop = selected
      ? grid.scrollTop + selected.getBoundingClientRect().top - grid.getBoundingClientRect().top - 12
      : 0;
  }, [section, loader, category, character, query, sort, currentPage, currentPath, packages]);

  const goToPage = (nextPage: number) => {
    const clamped = Math.max(0, Math.min(pageCount - 1, nextPage));
    setPage(clamped);
    portraits.current?.scrollTo({ top: 0, left: 0 });
  };

  const resetFilters = () => {
    setQuery('');
    setCharacter('');
    setCharQuery('');
    setSort('default');
  };

  const visibleLoaderTabs = effOnly ? LOADER_TABS.filter((tab) => tab.id === 'eff') : LOADER_TABS;

  const renderSourcePills = () => (
    <div
      className="wf-filters"
      role="tablist"
      aria-label={zh ? '按加载器筛选' : 'Filter by loader'}
    >
      {visibleLoaderTabs.map(({ id, labelKey, fallback }) => (
        <button
          key={id}
          type="button"
          role="tab"
          aria-selected={loader === id}
          aria-pressed={loader === id}
          onClick={() => {
            setLoader(id);
            setCharacter('');
            setCharQuery('');
          }}
        >
          <span>{t(labelKey, fallback)}</span>
          <small>{counts[id]}</small>
        </button>
      ))}
    </div>
  );

  const renderSearchBox = () => (
    <label className="wf-search">
      <SearchIcon size={14} className="wf-search-icon" />
      <input
        type="text"
        aria-label={searchLabel}
        placeholder={searchLabel}
        value={query}
        onChange={(event) => setQuery(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === 'Escape' && query) {
            event.preventDefault();
            event.stopPropagation();
            setQuery('');
          }
        }}
      />
      {query ? (
        <button
          type="button"
          className="wf-search-clear"
          aria-label={t('common.clear', zh ? '清除' : 'Clear')}
          onClick={() => setQuery('')}
        >
          <CloseIcon size={12} />
        </button>
      ) : null}
    </label>
  );

  const renderGrid = () =>
    filtered.length ? (
      <div className="wf-portraits" ref={portraits}>
        {visible.map((pkg) => {
          const label = official ? pkg.charDisplay : pkg.name;
          const showExportBadge = !official && pkg.source === 'exports';
          return (
            <button
              type="button"
              className="wf-portrait"
              key={`${pkg.source}:${pkg.category}:${pkg.name}:${pkg.path}`}
              title={
                official
                  ? pkg.charDisplay
                  : `${pkg.name}${pkg.charDisplay ? ` · ${pkg.charDisplay}` : ''}`
              }
              aria-label={label}
              aria-pressed={pkg.path === currentPath}
              onClick={() => onLoadPackageItem(pkg)}
            >
              <span className="wf-portrait-image" data-empty={!pkg.preview}>
                {pkg.preview ? (
                  <img
                    loading="lazy"
                    alt=""
                    src={studioFileUrl(pkg.preview.rootId, pkg.preview.relativePath)}
                  />
                ) : (
                  <span className="wf-portrait-placeholder">
                    <FolderIcon size={22} />
                    {!official ? <small>{t('viewer.noPreview')}</small> : null}
                  </span>
                )}
                {!official && pkg.active ? (
                  <span className="wf-card-badge wf-card-badge-active">
                    <span className="wf-card-dot" aria-hidden="true" />
                    {t('library.active')}
                  </span>
                ) : null}
                {showExportBadge ? (
                  <span className="wf-card-badge wf-card-badge-export">
                    {t('viewer.badgeExport')}
                  </span>
                ) : null}
                {!official && (pkg.source === 'bem' || pkg.source === 'efmi') ? (
                  <span className="wf-card-badge wf-card-badge-export">
                    {pkg.source === 'bem' ? 'BEM' : 'EFMI'}
                  </span>
                ) : null}
              </span>
              {!official ? (
                <span className="wf-portrait-body">
                  <span className="wf-portrait-name">{label}</span>
                  <span className="wf-portrait-meta">
                    <span className="wf-portrait-char" title={pkg.charDisplay}>
                      {pkg.charDisplay || '—'}
                    </span>
                    {typeof pkg.sizeMb === 'number' ? (
                      <span className="wf-portrait-size">{pkg.sizeMb.toFixed(1)} MB</span>
                    ) : null}
                  </span>
                </span>
              ) : (
                <span className="wf-portrait-name">{label}</span>
              )}
            </button>
          );
        })}
      </div>
    ) : (
      <div className="wf-empty" role="status">
        <p>
          {loadingPackages
            ? t('viewer.loadingPkg')
            : packages.length
              ? t('viewer.noMatches')
              : t('viewer.noPackages')}
        </p>
        {!loadingPackages && hasActiveFilters && packages.length > 0 ? (
          <button type="button" className="wf-empty-reset" onClick={resetFilters}>
            {t('viewer.clearFilters')}
          </button>
        ) : null}
      </div>
    );

  const renderPagination = () =>
    pageCount > 1 ? (
      <div
        className="wf-pagination"
        role="navigation"
        aria-label={zh ? '分页' : 'Pagination'}
      >
        <button
          type="button"
          className="wf-icon-btn wf-scroll"
          title={t('viewer.previousPackages')}
          aria-label={t('viewer.previousPackages')}
          disabled={currentPage === 0}
          onClick={() => goToPage(currentPage - 1)}
        >
          <span style={{ display: 'inline-flex', transform: 'rotate(180deg)' }}>
            <ChevronRightIcon size={14} />
          </span>
        </button>
        <span className="wf-page-indicator">
          {currentPage + 1} / {pageCount}
        </span>
        <button
          type="button"
          className="wf-icon-btn wf-scroll"
          title={t('viewer.nextPackages')}
          aria-label={t('viewer.nextPackages')}
          disabled={currentPage >= pageCount - 1}
          onClick={() => goToPage(currentPage + 1)}
        >
          <ChevronRightIcon size={14} />
        </button>
      </div>
    ) : null;

  return (
    <div className="wf-roster" data-section={section}>
      <div className="wf-model-sections">
        <div className="wf-section-tabs" role="tablist">
          {(effOnly ? (['custom'] as const) : (['official', 'custom'] as const)).map((id) => (
            <button
              key={id}
              type="button"
              role="tab"
              aria-selected={section === id}
              aria-pressed={section === id}
              onClick={() => {
                setSection(id);
                setQuery('');
              }}
            >
              <span>{id === 'official' ? (zh ? '官方' : 'Official') : zh ? '模组' : 'Mods'}</span>
              <small>{id === 'official' ? counts.official : customTotal}</small>
            </button>
          ))}
        </div>
        {!official ? renderSourcePills() : null}
      </div>

      {!official ? (
        <div className="wf-catalog-split" data-has-rail={showCharRail}>
          {showCharRail ? (
            <aside className="wf-char-rail" aria-label={zh ? '按角色筛选' : 'Filter by character'}>
              {characterEntries.length > 8 ? (
                <label className="wf-char-search">
                  <SearchIcon size={12} className="wf-search-icon" />
                  <input
                    type="text"
                    aria-label={t('viewer.filterCharacters')}
                    placeholder={t('viewer.filterCharacters')}
                    value={charQuery}
                    onChange={(event) => setCharQuery(event.target.value)}
                    onKeyDown={(event) => {
                      if (event.key === 'Escape' && charQuery) {
                        event.preventDefault();
                        event.stopPropagation();
                        setCharQuery('');
                      }
                    }}
                  />
                  {charQuery ? (
                    <button
                      type="button"
                      className="wf-search-clear"
                      aria-label={t('common.clear', zh ? '清除' : 'Clear')}
                      onClick={() => setCharQuery('')}
                    >
                      <CloseIcon size={11} />
                    </button>
                  ) : null}
                </label>
              ) : null}
              <div className="wf-char-list">
                <button
                  type="button"
                  className="wf-char-item"
                  aria-pressed={character === ''}
                  onClick={() => setCharacter('')}
                >
                  <span className="wf-char-name">{t('viewer.allCharacters')}</span>
                  <small>{candidates.length}</small>
                </button>
                {visibleCharacters.map((entry) => (
                  <button
                    key={entry.name}
                    type="button"
                    className="wf-char-item"
                    title={entry.name}
                    aria-pressed={character === entry.name}
                    onClick={() => setCharacter(entry.name)}
                  >
                    <span className="wf-char-name">
                      {entry.activeCount > 0 ? (
                        <span className="wf-char-active-dot" aria-hidden="true" />
                      ) : null}
                      <span>{entry.name}</span>
                    </span>
                    <small>{entry.count}</small>
                  </button>
                ))}
              </div>
            </aside>
          ) : null}
          <div className="wf-catalog-main">
            <div className="wf-roster-bar">
              {renderSearchBox()}
              {character ? (
                <button
                  type="button"
                  className="wf-active-filter-chip"
                  onClick={() => setCharacter('')}
                  title={t('viewer.allCharacters')}
                >
                  <span>{character}</span>
                  <CloseIcon size={11} />
                </button>
              ) : null}
              <div
                className="wf-sort-group"
                role="group"
                aria-label={zh ? '排序方式' : 'Sort order'}
              >
                {(
                  [
                    ['default', t('viewer.sortDefault')],
                    ['name', t('viewer.sortName')],
                    ['size', t('viewer.sortSize')],
                  ] as const
                ).map(([id, label]) => (
                  <button
                    key={id}
                    type="button"
                    aria-pressed={sort === id}
                    onClick={() => setSort(id)}
                  >
                    {label}
                  </button>
                ))}
              </div>
            </div>
            {renderGrid()}
          </div>
        </div>
      ) : (
        <>
          <div className="wf-catalog-toolbar">
            <div className="wf-filters">
              {Object.entries(CATEGORIES).map(([id, labels]) => (
                <button
                  type="button"
                  key={id}
                  aria-pressed={category === id}
                  onClick={() => {
                    setCategory(id);
                    setQuery('');
                  }}
                >
                  {labels[zh ? 0 : 1]}
                </button>
              ))}
            </div>
            <div className="wf-roster-bar">{renderSearchBox()}</div>
          </div>
          {renderGrid()}
        </>
      )}

      <div className="wf-roster-tools">
        <div className="wf-tools-left">
          {!official ? (
            <button
              type="button"
              className="wf-tool-link"
              aria-expanded={manual}
              onClick={() => setManual(!manual)}
            >
              {t('viewer.manualPath')}
            </button>
          ) : null}
        </div>
        <div className="wf-tools-right">
          {filtered.length > 0 ? (
            <span className="wf-result-summary">
              {pageCount > 1
                ? t('viewer.resultRange', {
                  from: rangeFrom,
                  to: rangeTo,
                  total: filtered.length,
                })
                : t('viewer.resultCount', { count: filtered.length })}
            </span>
          ) : null}
          {renderPagination()}
        </div>
      </div>

      {!official && manual ? (
        <form
          className="wf-path"
          onSubmit={(event) => {
            event.preventDefault();
            if (pathInput.trim()) {
              onLoadPath(pathInput);
            }
          }}
        >
          <input
            autoFocus
            aria-label={t('viewer.packagePath')}
            placeholder={t('viewer.packagePath')}
            value={pathInput}
            onChange={(event) => onPathInputChange(event.target.value)}
          />
          <button type="submit" disabled={!pathInput.trim()}>
            {t('viewer.load')}
          </button>
        </form>
      ) : null}
    </div>
  );
}
