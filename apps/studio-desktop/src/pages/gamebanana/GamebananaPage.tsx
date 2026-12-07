/**
 * GameBanana browser: locked full-viewport split workspace — independent scrollable
 * category/operator rail on the left, pinned sort/NSFW segmented toolbar, independent
 * scrollable modern 16:9 card grid, and pinned bottom pager with back-to-top.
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
import { activeDownloads, useDownloadStore } from '../../stores/downloadStore';
import { GbFilterRail } from './GbFilterRail';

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
    gridTemplateColumns: 'repeat(auto-fill, minmax(248px, 1fr))',
    gap: '14px',
    paddingBottom: '6px',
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
      'linear-gradient(to top, rgba(10, 14, 23, 0.78) 0%, rgba(10, 14, 23, 0) 100%)',
    display: 'flex',
    alignItems: 'flex-end',
    justifyContent: 'space-between',
    padding: '0 9px 6px',
    color: '#F1F5F9',
    fontSize: '11px',
    fontWeight: 600,
    pointerEvents: 'none',
  },
  catPill: {
    position: 'absolute',
    top: '8px',
    left: '8px',
    background: 'rgba(15, 23, 42, 0.78)',
    backdropFilter: 'blur(6px)',
    color: '#F8FAFC',
    borderRadius: '6px',
    padding: '2px 7px',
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
    background: 'rgba(220, 38, 38, 0.9)',
    color: '#FFFFFF',
    borderRadius: '6px',
    padding: '2px 6px',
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
    padding: '10px 12px',
    display: 'flex',
    flexDirection: 'column',
    gap: '8px',
    flex: 1,
  },
  cardTitle: {
    fontWeight: 600,
    fontSize: '13px',
    overflow: 'hidden',
    textOverflow: 'ellipsis',
    whiteSpace: 'nowrap',
  },
  cardBottom: {
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: '8px',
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
  const dlRecords = useDownloadStore((s) => s.records);
  const dlPanelOpen = useDownloadStore((s) => s.panelOpen);
  const setDlPanelOpen = useDownloadStore((s) => s.setPanelOpen);
  const dlActiveCount = activeDownloads(dlRecords).length;
  const gridScrollRef = useRef<HTMLDivElement>(null);

  const [notice, setNotice] = useState<{
    kind: 'ok' | 'warn' | 'info';
    message: string;
  } | null>(null);
  const [records, setRecords] = useState<GbFeedRecord[]>([]);
  const [page, setPage] = useState(1);
  const [total, setTotal] = useState(0);
  const [perPage, setPerPage] = useState(30);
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
    try {
      window.localStorage.setItem('gb.nsfwMode', mode);
    } catch {
      // Ignore storage errors.
    }
  };

  const load = useCallback(async (pg: number, srt: string, catId: number, append = false) => {
    if (append) {
      setLoadingMore(true);
    } else {
      setLoading(true);
    }
    try {
      const res = await call('gb.feed', {
        page: pg,
        sort: srt,
        categoryId: catId,
        perPage: 30,
      });
      const incoming = res.records ?? [];
      setRecords((prev) => {
        if (!append) {
          return incoming;
        }
        const seen = new Set(prev.map((r) => `${r.model}-${r.id}`));
        return [...prev, ...incoming.filter((r) => !seen.has(`${r.model}-${r.id}`))];
      });
      setTotal(res.totalRecords);
      setPerPage(res.perPage || 30);
      setIsComplete(Boolean(res.isComplete));
      if (!append) {
        gridScrollRef.current?.scrollTo({ top: 0 });
      }
    } catch (err) {
      setNotice({ kind: 'warn', message: `gb.feed: ${String(err).slice(0, 120)}` });
    } finally {
      setLoading(false);
      setLoadingMore(false);
    }
  }, []);

  useEffect(() => {
    void load(page, sort, categoryId, false);
  }, [page, sort, categoryId, load]);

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
    setPage(1);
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
            <Button
              size="small"
              appearance={dlPanelOpen || dlActiveCount > 0 ? 'primary' : 'secondary'}
              icon={<DownloadIcon size={14} />}
              onClick={() => setDlPanelOpen(!dlPanelOpen)}
            >
              {t('gb.dl.title', '下载管理')}
              {Object.keys(dlRecords).length > 0
                ? ` (${dlActiveCount || Object.keys(dlRecords).length})`
                : ''}
            </Button>
            <Button size="small" onClick={() => setShowRail((v) => !v)}>
              {showRail
                ? t('gb.hideFilters', '收起分类')
                : t('gb.showFilters', '展开分类')}
            </Button>
            <Button
              size="small"
              icon={<RefreshIcon size={14} />}
              onClick={() => void load(page, sort, categoryId, false)}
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
                      setPage(1);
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
                          <div className={styles.cardTitle} title={rec.name}>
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

                {!isComplete && page < pageCount ? (
                  <div
                    style={{
                      display: 'flex',
                      justifyContent: 'center',
                      padding: '12px 0 6px',
                    }}
                  >
                    <Button
                      size="small"
                      appearance="secondary"
                      disabled={loadingMore || loading}
                      onClick={() => {
                        const next = page + 1;
                        setPage(next);
                        void load(next, sort, categoryId, true);
                      }}
                    >
                      {loadingMore
                        ? t('common.loading', '加载中…')
                        : t('gb.loadMore', '追加下一页')}
                    </Button>
                  </div>
                ) : null}
              </>
            )}
          </div>

          <StudioCard padding="7px 12px" className={styles.pagerBar}>
            <Text size={200} style={{ color: 'var(--studio-text-muted)' }}>
              {t('gb.loadedSummary', '已显示 {{shown}} / {{total}}', {
                shown: visibleRecords.length,
                total,
              })}
            </Text>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <Button
                size="small"
                disabled={page <= 1 || loading}
                onClick={() => setPage(page - 1)}
              >
                ‹
              </Button>
              <Text size={200} weight="semibold">
                {page} / {pageCount}
              </Text>
              <Button
                size="small"
                disabled={page >= pageCount || loading}
                onClick={() => setPage(page + 1)}
              >
                ›
              </Button>
            </div>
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
