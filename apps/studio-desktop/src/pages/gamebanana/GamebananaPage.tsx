/**
 * GameBanana browser: locked full-viewport split workspace — independent scrollable
 * category/operator rail on the left, pinned sort/NSFW segmented toolbar, smooth
 * race-free infinite stream 16:9 card grid, and compact status footer with back-to-top.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from '@tanstack/react-router';
import { Button, Input, makeStyles, Spinner, Text } from '@fluentui/react-components';
import {
  ChevronUpIcon,
  DownloadIcon,
  EyeIcon,
  GlobeIcon,
  RefreshIcon,
  SearchIcon,
  ShieldIcon,
} from '../../components/Icons';
import {
  PageContainer,
  PageHeader,
  StatusPill,
  StudioCard,
} from '../../components/StudioPrimitives';
import { call } from '../../rpc/client';
import type { GbCategoryRecord, GbFeedRecord } from '../../rpc/schema';
import { GbFilterRail } from './GbFilterRail';

const FEED_PAGE_SIZE = 24;
const TARGET_INITIAL_VISIBLE = 20;
const MAX_AUTO_TOPUP_PAGES = 2;

const useStyles = makeStyles({
  layout: {
    display: 'flex',
    gap: '14px',
    flex: 1,
    minHeight: 0,
    overflow: 'hidden',
  },
  mainCol: {
    flex: 1,
    minWidth: 0,
    minHeight: 0,
    display: 'flex',
    flexDirection: 'column',
    gap: '10px',
  },
  toolbar: {
    display: 'flex',
    gap: '8px',
    alignItems: 'center',
    flexWrap: 'wrap',
    flexShrink: 0,
  },
  gridViewport: {
    flex: 1,
    minHeight: 0,
    overflowY: 'auto',
    paddingRight: '4px',
  },
  grid: {
    display: 'grid',
    gridTemplateColumns: 'repeat(auto-fill, minmax(276px, 1fr))',
    gap: '16px',
    paddingBottom: '8px',
  },
  thumbWrap: {
    position: 'relative',
    width: '100%',
    aspectRatio: '16/9',
    backgroundColor: 'var(--studio-card-subtle)',
    overflow: 'hidden',
    cursor: 'pointer',
  },
  thumb: {
    width: '100%',
    height: '100%',
    objectFit: 'cover',
    display: 'block',
  },
  thumbScrim: {
    position: 'absolute',
    left: 0,
    right: 0,
    bottom: 0,
    height: '44px',
    background:
      'linear-gradient(to top, rgba(10, 14, 23, 0.8) 0%, rgba(10, 14, 23, 0) 100%)',
    display: 'flex',
    alignItems: 'flex-end',
    justifyContent: 'space-between',
    padding: '0 10px 7px',
    color: '#F1F5F9',
    fontSize: '11.5px',
    fontWeight: 600,
    fontVariantNumeric: 'tabular-nums',
    pointerEvents: 'none',
  },
  catPill: {
    position: 'absolute',
    top: '8px',
    left: '8px',
    background: 'rgba(15, 23, 42, 0.8)',
    backdropFilter: 'blur(6px)',
    color: '#F8FAFC',
    borderRadius: '6px',
    padding: '2px 8px',
    fontSize: '11px',
    fontWeight: 600,
    maxWidth: '72%',
    overflow: 'hidden',
    textOverflow: 'ellipsis',
    whiteSpace: 'nowrap',
  },
  nsfwPill: {
    position: 'absolute',
    top: '8px',
    right: '8px',
    background: 'rgba(220, 38, 38, 0.92)',
    color: '#FFFFFF',
    borderRadius: '6px',
    padding: '2px 7px',
    fontSize: '10.5px',
    fontWeight: 700,
  },
  blurGate: {
    position: 'absolute',
    inset: 0,
    background: 'rgba(15, 23, 42, 0.44)',
    display: 'flex',
    flexDirection: 'column',
    alignItems: 'center',
    justifyContent: 'center',
    gap: '4px',
    color: '#F8FAFC',
  },
  cardBody: {
    padding: '11px 13px 12px',
    display: 'flex',
    flexDirection: 'column',
    gap: '8px',
    flex: 1,
  },
  cardTitle: {
    fontWeight: 600,
    fontSize: '13.5px',
    lineHeight: '1.35',
    minHeight: '36px',
    display: '-webkit-box',
    WebkitLineClamp: 2,
    WebkitBoxOrient: 'vertical',
    overflow: 'hidden',
    cursor: 'pointer',
  },
  cardBottom: {
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: '8px',
    marginTop: 'auto',
  },
  author: {
    flex: 1,
    minWidth: 0,
    overflow: 'hidden',
    textOverflow: 'ellipsis',
    whiteSpace: 'nowrap',
    color: 'var(--studio-text-muted)',
    fontSize: '12px',
  },
  streamFooter: {
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    gap: '10px',
    padding: '14px 0 10px',
    minHeight: '44px',
  },
  pagerBar: {
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: '10px',
    flexWrap: 'wrap',
    flexShrink: 0,
  },
});

type NsfwMode = 'hide' | 'blur' | 'show';

const SORTS = [
  'default',
  'Generic_Newest',
  'Generic_MostLiked',
  'Generic_MostDownloaded',
] as const;

export function GamebananaPage() {
  const styles = useStyles();
  const { t } = useTranslation();
  const navigate = useNavigate();
  const gridScrollRef = useRef<HTMLDivElement>(null);
  const sentinelRef = useRef<HTMLDivElement>(null);

  // Request sequencing & streaming refs to eliminate append/replace races.
  const reqSeqRef = useRef(0);
  const loadedPageRef = useRef(0);
  const fetchingRef = useRef(false);
  const autoTopupCountRef = useRef(0);

  const [notice, setNotice] = useState<{
    kind: 'ok' | 'warn' | 'info';
    message: string;
  } | null>(null);
  const [records, setRecords] = useState<GbFeedRecord[]>([]);
  const [loadedPage, setLoadedPage] = useState(0);
  const [total, setTotal] = useState(0);
  const [perPage, setPerPage] = useState(FEED_PAGE_SIZE);
  const [isComplete, setIsComplete] = useState(false);
  const [sort, setSort] = useState<string>('default');
  const [categoryId, setCategoryId] = useState(0);
  const [searchText, setSearchText] = useState('');
  const [charSearch, setCharSearch] = useState('');
  const [loading, setLoading] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [showRail, setShowRail] = useState(true);

  const [nsfwMode, setNsfwMode] = useState<NsfwMode>(() => {
    try {
      const saved = window.localStorage.getItem('gb.nsfwMode');
      if (saved === 'hide' || saved === 'blur' || saved === 'show') {
        return saved;
      }
    } catch {
      // Ignore storage errors.
    }
    return 'hide';
  });
  const [revealedIds, setRevealedIds] = useState<Record<number, boolean>>({});

  const [categories, setCategories] = useState<{
    root: GbCategoryRecord[];
    skinsSubcategories: GbCategoryRecord[];
    operators: GbCategoryRecord[];
  }>({ root: [], skinsSubcategories: [], operators: [] });

  useEffect(() => {
    call('gb.categories', {})
      .then((res) => setCategories(res))
      .catch(() => undefined);
  }, []);

  const changeNsfwMode = (mode: NsfwMode) => {
    setNsfwMode(mode);
    autoTopupCountRef.current = 0;
    try {
      window.localStorage.setItem('gb.nsfwMode', mode);
    } catch {
      // Ignore storage errors.
    }
  };

  const fetchFeedPage = useCallback(
    async (pg: number, srt: string, catId: number, append: boolean) => {
      if (append && fetchingRef.current) {
        return;
      }
      const seq = append ? reqSeqRef.current : ++reqSeqRef.current;
      fetchingRef.current = true;
      if (append) {
        setLoadingMore(true);
      } else {
        setLoading(true);
        setNotice(null);
        autoTopupCountRef.current = 0;
      }
      try {
        const res = await call('gb.feed', {
          page: pg,
          sort: srt,
          categoryId: catId,
          perPage: FEED_PAGE_SIZE,
        });
        if (seq !== reqSeqRef.current) {
          return;
        }
        const incoming = res.records ?? [];
        const effPerPage = res.perPage || FEED_PAGE_SIZE;
        const totalCount = res.totalRecords ?? incoming.length;
        const reachedEnd =
          Boolean(res.isComplete) ||
          incoming.length === 0 ||
          pg * effPerPage >= totalCount;

        loadedPageRef.current = pg;
        setLoadedPage(pg);
        setTotal(totalCount);
        setPerPage(effPerPage);
        setIsComplete(reachedEnd);
        setRecords((prev) => {
          if (!append) {
            return incoming;
          }
          const seen = new Set(prev.map((r) => `${r.model}-${r.id}`));
          const fresh = incoming.filter((r) => !seen.has(`${r.model}-${r.id}`));
          if (fresh.length === 0) {
            setIsComplete(true);
          }
          return [...prev, ...fresh];
        });
        if (!append) {
          gridScrollRef.current?.scrollTo({ top: 0 });
        }
      } catch (err) {
        if (seq === reqSeqRef.current) {
          setNotice({ kind: 'warn', message: `gb.feed: ${String(err).slice(0, 120)}` });
        }
      } finally {
        if (seq === reqSeqRef.current) {
          fetchingRef.current = false;
          setLoading(false);
          setLoadingMore(false);
        }
      }
    },
    [],
  );

  // Reset and load page 1 whenever sort or category changes.
  useEffect(() => {
    loadedPageRef.current = 0;
    setLoadedPage(0);
    setIsComplete(false);
    void fetchFeedPage(1, sort, categoryId, false);
  }, [sort, categoryId, fetchFeedPage]);

  const loadMore = useCallback(() => {
    if (fetchingRef.current || isComplete || loadedPageRef.current < 1) {
      return;
    }
    void fetchFeedPage(loadedPageRef.current + 1, sort, categoryId, true);
  }, [fetchFeedPage, isComplete, sort, categoryId]);

  const openDetail = useCallback(
    (rec: GbFeedRecord) => {
      void navigate({
        to: '/gamebanana/$modId',
        params: { modId: String(rec.id) },
        search: { model: rec.model },
      });
    },
    [navigate],
  );

  const { visibleRecords, hiddenNsfwCount } = useMemo(() => {
    const q = searchText.trim().toLowerCase();
    let hidden = 0;
    const out: GbFeedRecord[] = [];
    for (const r of records) {
      if (nsfwMode === 'hide' && r.nsfw) {
        hidden++;
        continue;
      }
      if (q) {
        const hay = `${r.name} ${r.submitter} ${r.subCategory ?? ''} ${r.category}`.toLowerCase();
        if (!hay.includes(q)) {
          continue;
        }
      }
      out.push(r);
    }
    return { visibleRecords: out, hiddenNsfwCount: hidden };
  }, [records, nsfwMode, searchText]);

  // Auto top-up when NSFW hiding leaves the first viewport sparse (< TARGET_INITIAL_VISIBLE).
  useEffect(() => {
    if (
      loading ||
      loadingMore ||
      isComplete ||
      loadedPageRef.current < 1 ||
      searchText.trim().length > 0
    ) {
      return;
    }
    if (
      visibleRecords.length < TARGET_INITIAL_VISIBLE &&
      autoTopupCountRef.current < MAX_AUTO_TOPUP_PAGES
    ) {
      autoTopupCountRef.current += 1;
      void fetchFeedPage(loadedPageRef.current + 1, sort, categoryId, true);
    }
  }, [
    visibleRecords.length,
    loading,
    loadingMore,
    isComplete,
    searchText,
    fetchFeedPage,
    sort,
    categoryId,
  ]);

  // Smooth infinite scroll via IntersectionObserver inside gridViewport.
  useEffect(() => {
    const rootEl = gridScrollRef.current;
    const sentinel = sentinelRef.current;
    if (!rootEl || !sentinel || isComplete || loading) {
      return undefined;
    }
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) {
          loadMore();
        }
      },
      { root: rootEl, rootMargin: '280px 0px' },
    );
    observer.observe(sentinel);
    return () => observer.disconnect();
  }, [isComplete, loading, loadMore, visibleRecords.length]);

  const filteredOperators = useMemo(() => {
    const q = charSearch.trim().toLowerCase();
    if (!q) {
      return categories.operators;
    }
    return categories.operators.filter((op) => op.name.toLowerCase().includes(q));
  }, [categories.operators, charSearch]);

  const selectedCategoryLabel = useMemo(() => {
    if (categoryId === 0) {
      return t('gb.allMods', '全部模组');
    }
    const all = [
      ...categories.root,
      ...categories.skinsSubcategories,
      ...categories.operators,
    ];
    return all.find((c) => c.id === categoryId)?.name ?? `#${categoryId}`;
  }, [categoryId, categories, t]);

  const pageCount = Math.max(1, Math.ceil(total / perPage));

  const selectCategory = (id: number) => {
    setCategoryId(id);
  };

  const nsfwShortLabels: Record<NsfwMode, string> = {
    hide: t('gb.nsfwShort.hide', '安全'),
    blur: t('gb.nsfwShort.blur', '模糊'),
    show: t('gb.nsfwShort.show', '18+'),
  };

  const nsfwTooltips: Record<NsfwMode, string> = {
    hide: t('gb.nsfw.hide', '安全模式（隐藏 18+）'),
    blur: t('gb.nsfw.blur', '模糊预览（点击解锁）'),
    show: t('gb.nsfw.show', '显示全部（含 18+）'),
  };

  return (
    <PageContainer fullHeight>
      <PageHeader
        title={t('nav.gamebanana', '模组站')}
        icon={<GlobeIcon size={20} />}
        badge={
          <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
            <StatusPill tone="info">{t('gb.total', { count: total })}</StatusPill>
            {categoryId > 0 ? (
              <StatusPill
                tone="success"
                onClick={() => selectCategory(0)}
                title={t('gb.allMods', '点击重置为全部')}
              >
                {selectedCategoryLabel} ×
              </StatusPill>
            ) : null}
            {hiddenNsfwCount > 0 ? (
              <StatusPill tone="warning">
                {t('gb.nsfwHiddenCount', {
                  count: hiddenNsfwCount,
                  defaultValue: `已隐藏 ${hiddenNsfwCount} 个成人内容`,
                })}
              </StatusPill>
            ) : null}
          </div>
        }
        actions={
          <>
            <Button size="small" onClick={() => setShowRail((v) => !v)}>
              {showRail
                ? t('gb.hideFilters', '收起分类')
                : t('gb.showFilters', '展开分类')}
            </Button>
            <Button
              size="small"
              icon={<RefreshIcon size={14} />}
              title={t('common.refresh', '刷新')}
              onClick={() => {
                loadedPageRef.current = 0;
                setIsComplete(false);
                void fetchFeedPage(1, sort, categoryId, false);
              }}
              disabled={loading}
            />
          </>
        }
      />

      {notice ? (
        <StudioCard
          tone={notice.kind}
          padding="8px 12px"
          style={{ marginBottom: 10, flexShrink: 0 }}
        >
          <Text size={200}>{notice.message}</Text>
        </StudioCard>
      ) : null}

      <div className={styles.layout}>
        {showRail ? (
          <GbFilterRail
            categories={categories}
            filteredOperators={filteredOperators}
            categoryId={categoryId}
            onSelectCategory={selectCategory}
            charSearch={charSearch}
            onChangeCharSearch={setCharSearch}
          />
        ) : null}

        <div className={styles.mainCol}>
          <div className={styles.toolbar}>
            <Input
              size="small"
              style={{ flex: '1 1 200px', minWidth: 180 }}
              contentBefore={<SearchIcon size={13} />}
              placeholder={t('gb.searchLocal', '筛选当前列表模组 / 作者 / 干员…')}
              value={searchText}
              onChange={(e) => setSearchText(e.target.value)}
            />

            <div className="studio-seg-group" role="group" aria-label="Sort">
              {SORTS.map((s) => (
                <button
                  key={s}
                  type="button"
                  className={`studio-seg-btn ${sort === s ? 'studio-seg-btn-active' : ''}`}
                  onClick={() => {
                    if (sort !== s) {
                      setSort(s);
                    }
                  }}
                >
                  {t(`gb.sort.${s}`, s)}
                </button>
              ))}
            </div>

            <div className="studio-seg-group" role="group" aria-label="NSFW Filter">
              {(['hide', 'blur', 'show'] as const).map((mode) => (
                <button
                  key={mode}
                  type="button"
                  title={nsfwTooltips[mode]}
                  className={`studio-seg-btn ${mode === 'show' ? 'studio-seg-btn-danger' : ''} ${
                    nsfwMode === mode ? 'studio-seg-btn-active' : ''
                  }`}
                  onClick={() => changeNsfwMode(mode)}
                >
                  {mode === 'blur' ? <ShieldIcon size={12} /> : null}
                  {nsfwShortLabels[mode]}
                </button>
              ))}
            </div>
          </div>

          <div className={styles.gridViewport} ref={gridScrollRef}>
            {loading && records.length === 0 ? (
              <div style={{ padding: 56, textAlign: 'center' }}>
                <Spinner />
              </div>
            ) : (
              <>
                <div className={styles.grid}>
                  {visibleRecords.map((rec) => {
                    const isBlurred =
                      nsfwMode === 'blur' && Boolean(rec.nsfw) && !revealedIds[rec.id];
                    const thumbSrc =
                      isBlurred && rec.thumbnailSfw ? rec.thumbnailSfw : rec.thumbnail;
                    return (
                      <div key={`${rec.model}-${rec.id}`} className="studio-mod-card">
                        <div
                          className={styles.thumbWrap}
                          onClick={() => {
                            if (isBlurred) {
                              setRevealedIds((p) => ({ ...p, [rec.id]: true }));
                            } else if (rec.hasFiles) {
                              openDetail(rec);
                            }
                          }}
                        >
                          {thumbSrc ? (
                            <img
                              className={`${styles.thumb} studio-cover-img`}
                              src={thumbSrc}
                              alt=""
                              loading="lazy"
                              referrerPolicy="no-referrer"
                              style={{
                                filter:
                                  isBlurred && !rec.thumbnailSfw
                                    ? 'blur(18px) brightness(0.72)'
                                    : undefined,
                              }}
                            />
                          ) : (
                            <div
                              style={{
                                width: '100%',
                                height: '100%',
                                display: 'flex',
                                alignItems: 'center',
                                justifyContent: 'center',
                                color: 'var(--studio-text-muted)',
                              }}
                            >
                              <Text size={200}>
                                {rec.subCategory || rec.category || 'Mod'}
                              </Text>
                            </div>
                          )}
                          <span className={styles.catPill}>
                            {rec.subCategory || rec.category || rec.model}
                          </span>
                          {rec.nsfw ? <span className={styles.nsfwPill}>18+</span> : null}
                          <div className={styles.thumbScrim}>
                            <div style={{ display: 'flex', gap: 10 }}>
                              {rec.likes ? <span>♥ {rec.likes}</span> : null}
                              {rec.downloads ? <span>↓ {rec.downloads}</span> : null}
                            </div>
                          </div>
                          {isBlurred ? (
                            <div className={styles.blurGate}>
                              <ShieldIcon size={20} />
                              <span style={{ fontSize: 11, fontWeight: 600 }}>
                                {t('gb.clickToReveal', '成人内容 · 点击查看')}
                              </span>
                            </div>
                          ) : null}
                        </div>

                        <div className={styles.cardBody}>
                          <div
                            className={styles.cardTitle}
                            title={rec.name}
                            onClick={() => {
                              if (rec.hasFiles) openDetail(rec);
                            }}
                          >
                            {rec.name}
                          </div>
                          <div className={styles.cardBottom}>
                            <span className={styles.author} title={rec.submitter}>
                              {rec.submitter}
                            </span>
                            <div
                              style={{
                                display: 'flex',
                                gap: 5,
                                alignItems: 'center',
                                flexShrink: 0,
                              }}
                            >
                              {isBlurred ? (
                                <Button
                                  size="small"
                                  icon={<EyeIcon size={13} />}
                                  onClick={() =>
                                    setRevealedIds((p) => ({ ...p, [rec.id]: true }))
                                  }
                                  title={t('gb.revealThumb', '解除模糊')}
                                />
                              ) : null}
                              <Button
                                size="small"
                                appearance="primary"
                                icon={<DownloadIcon size={13} />}
                                disabled={!rec.hasFiles}
                                onClick={() => openDetail(rec)}
                              >
                                {t('gb.files')}
                              </Button>
                            </div>
                          </div>
                        </div>
                      </div>
                    );
                  })}
                </div>

                <div ref={sentinelRef} className={styles.streamFooter}>
                  {loadingMore ? (
                    <>
                      <Spinner size="tiny" />
                      <Text size={200} style={{ color: 'var(--studio-text-muted)' }}>
                        {t('common.loading', '加载中…')}
                      </Text>
                    </>
                  ) : !isComplete && loadedPage > 0 ? (
                    <Button
                      size="small"
                      appearance="secondary"
                      disabled={loading}
                      onClick={() => loadMore()}
                    >
                      {t('gb.loadMore', '加载更多')}
                    </Button>
                  ) : records.length > 0 ? (
                    <Text size={200} style={{ color: 'var(--studio-text-muted)' }}>
                      {t('gb.allLoaded', '已加载全部模组')}
                    </Text>
                  ) : null}
                </div>
              </>
            )}
          </div>

          <StudioCard padding="7px 12px" className={styles.pagerBar}>
            <Text size={200} style={{ color: 'var(--studio-text-muted)', fontVariantNumeric: 'tabular-nums' }}>
              {t('gb.loadedSummary', '已显示 {{shown}} / {{total}}', {
                shown: visibleRecords.length,
                total,
              })}
              {loadedPage > 0 ? ` · ${t('gb.streamPages', '已加载 {{loaded}} / {{pages}} 页', { loaded: loadedPage, pages: pageCount })}` : ''}
            </Text>
            <Button
              size="small"
              appearance="subtle"
              icon={<ChevronUpIcon size={13} />}
              onClick={() =>
                gridScrollRef.current?.scrollTo({ top: 0, behavior: 'smooth' })
              }
            >
              {t('gb.backToTop', '回到顶部')}
            </Button>
          </StudioCard>
        </div>
      </div>
    </PageContainer>
  );
}
