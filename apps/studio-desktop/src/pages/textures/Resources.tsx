/** Game texture/sprite visual gallery browser, deduplicated variant inspector, and batch UI replacement workflow. */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useVirtualizer } from '@tanstack/react-virtual';
import {
  Button,
  Dialog,
  DialogBody,
  DialogContent,
  DialogSurface,
  DialogTitle,
  Spinner,
  Text,
} from '@fluentui/react-components';
import {
  CheckIcon,
  ChevronDownIcon,
  CloseIcon,
  CopyIcon,
  DownloadIcon,
  GridIcon,
  ImageIcon,
  ListIcon,
  MaximizeIcon,
  PlusIcon,
  RefreshIcon,
  SearchIcon,
  SlidersIcon,
  StarIcon,
} from '../../components/Icons';
import { StatusPill, StudioCard, StudioSelect } from '../../components/StudioPrimitives';
import { call } from '../../rpc/client';
import type {
  TextureAsset,
  TextureDetail,
  TextureDraft,
  TextureFrame,
  TextureRule,
  TextureSlot,
} from '../../rpc/schema';
import { useJobStore } from '../../stores/jobStore';
import { AtlasRegion } from './AtlasRegion';
import { ConfirmDialog, type ConfirmDialogState } from './TextureDialogs';

type ViewDensity = 'compact' | 'comfortable' | 'list';
type PreviewBg = 'checker' | 'dark' | 'light';

const PAGE_SIZE = 120;
const THUMB_LIMIT = 192;
const THUMB_CACHE_MAX = 420;
const THUMB_CONCURRENCY = 3;

const thumbCache = new Map<string, string>();
let activeThumbLoads = 0;
const thumbQueue: Array<() => void> = [];

function scheduleThumb<T>(fn: () => Promise<T>): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const run = () => {
      activeThumbLoads++;
      fn()
        .then(resolve, reject)
        .finally(() => {
          activeThumbLoads--;
          const next = thumbQueue.shift();
          if (next) next();
        });
    };
    if (activeThumbLoads < THUMB_CONCURRENCY) run();
    else thumbQueue.push(run);
  });
}

function cacheThumb(key: string, src: string) {
  if (thumbCache.size >= THUMB_CACHE_MAX) {
    const oldest = thumbCache.keys().next().value;
    if (oldest !== undefined) thumbCache.delete(oldest);
  }
  thumbCache.set(key, src);
}

const filters = {
  query: '',
  category: 'ui',
  kind: '',
  scroll: 0,
  favorites: false,
  recent: false,
  width: '',
  height: '',
  version: '',
  dedupe: true,
  density: 'compact' as ViewDensity,
};

let selectedDetail: TextureDetail | undefined;
let selectedVariants: TextureAsset[] = [];

function Thumbnail({
  row,
  className = 'tx-gallery-thumb',
}: {
  row: TextureAsset;
  className?: string;
}) {
  const key = `${row.version}:${row.assetId}:${THUMB_LIMIT}`;
  const [src, setSrc] = useState(() => thumbCache.get(key) || '');

  useEffect(() => {
    const cached = thumbCache.get(key);
    if (cached) {
      setSrc(cached);
      return;
    }
    setSrc('');
    let alive = true;
    void scheduleThumb(async () => {
      if (!alive) return;
      const image = await call('textures.thumbnail', {
        assetId: row.assetId,
        version: row.version,
        limit: THUMB_LIMIT,
      });
      if (image) cacheThumb(key, image);
      if (alive) setSrc(image);
    }).catch(() => {});
    return () => {
      alive = false;
    };
  }, [key, row.assetId, row.version]);

  return (
    <span className={className}>
      {src ? <img src={src} alt="" loading="lazy" /> : <ImageIcon size={18} />}
    </span>
  );
}

function shortVariantPath(target: string): string {
  const parts = target.replace(/\\/g, '/').split('/').filter(Boolean);
  if (parts.length <= 2) return target;
  return parts.slice(-2).join('/');
}

export function Resources({
  bind,
  append,
  draft,
  fail,
  rebindingName,
  onCancelRebind,
}: {
  draft: TextureDraft;
  bind: (rule: TextureRule, preview?: string) => void;
  append: (rules: TextureRule[], rows: TextureFrame[]) => void;
  fail: (msg: string) => void;
  rebindingName?: string;
  onCancelRebind?: () => void;
}) {
  const { t } = useTranslation();
  const [filter, setFilter] = useState({ ...filters });
  const [versions, setVersions] = useState<{ version: string; current: boolean; label: string }[]>(
    [],
  );
  const current = versions.find((v) => v.current)?.version;
  const historical = !!filter.version && filter.version !== current;

  const [rows, setRows] = useState<TextureAsset[]>([]);
  const [searching, setSearching] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [detail, setDetail] = useState<TextureDetail | undefined>(selectedDetail);
  const [activeVariants, setActiveVariants] = useState<TextureAsset[]>(selectedVariants);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [checked, setChecked] = useState<TextureAsset[]>([]);
  const [targets, setTargets] = useState<TextureAsset[]>([]);
  const [more, setMore] = useState(false);
  const [favorites, setFavorites] = useState<string[]>(() =>
    JSON.parse(localStorage.getItem('textures-stars') || '[]'),
  );
  const [recent, setRecent] = useState<string[]>(() =>
    JSON.parse(localStorage.getItem('textures-recent') || '[]'),
  );
  const [slots, setSlots] = useState<TextureSlot[]>([]);
  const [materialFrame, setMaterialFrame] = useState('');
  const [confirmState, setConfirmState] = useState<ConfirmDialogState | null>(null);

  const [showAdvanced, setShowAdvanced] = useState(false);
  const [showNonUiMenu, setShowNonUiMenu] = useState(false);
  const [previewBg, setPreviewBg] = useState<PreviewBg>('checker');
  const [lightboxOpen, setLightboxOpen] = useState(false);
  const [copiedPath, setCopiedPath] = useState(false);

  const [scrollEl, setScrollEl] = useState<HTMLDivElement | null>(null);
  const [gridCols, setGridCols] = useState(5);
  const requestSeq = useRef(0);
  const detailSeq = useRef(0);
  const loadingMoreRef = useRef(false);

  const density = filter.density;

  useEffect(() => {
    let active = true;
    void call('textures.versions')
      .then((v) => {
        if (!active) return;
        setVersions(v);
        if (filters.version && !v.some((item) => item.version === filters.version)) {
          change({ version: '' });
        }
        if (
          selectedDetail &&
          selectedDetail.version !== (filters.version || v.find((item) => item.current)?.version)
        ) {
          selectedDetail = undefined;
          selectedVariants = [];
          setDetail(undefined);
          setActiveVariants([]);
        }
      })
      .catch((e) => {
        if (active) fail(String(e));
      });
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    let alive = true;
    setSlots([]);
    if (!historical && detail && ['character', 'weapon'].includes(detail.category)) {
      void call('textures.material', { assetId: detail.assetId, version: detail.version })
        .then((v) => {
          if (alive && Array.isArray(v)) setSlots(v);
        })
        .catch((e) => fail(String(e)));
    }
    return () => {
      alive = false;
    };
  }, [detail, historical]);

  useEffect(() => {
    if (!scrollEl || density === 'list') return;
    const minCardWidth = density === 'compact' ? 132 : 172;
    const gap = 8;
    const measure = () => {
      const width = Math.max(240, scrollEl.clientWidth - 16);
      const cols = Math.max(2, Math.floor((width + gap) / (minCardWidth + gap)));
      setGridCols((prev) => (prev === cols ? prev : cols));
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(scrollEl);
    return () => observer.disconnect();
  }, [scrollEl, density, Boolean(detail)]);

  const gridRows = useMemo(() => {
    if (density === 'list') return [];
    const chunked: TextureAsset[][] = [];
    for (let i = 0; i < rows.length; i += gridCols) {
      chunked.push(rows.slice(i, i + gridCols));
    }
    return chunked;
  }, [rows, gridCols, density]);

  const rowHeight = density === 'list' ? 58 : density === 'compact' ? 150 : 188;
  const virtualCount = density === 'list' ? rows.length : gridRows.length;

  const virtualizer = useVirtualizer({
    count: virtualCount,
    getScrollElement: () => scrollEl,
    estimateSize: () => rowHeight,
    overscan: 4,
    initialOffset: filters.scroll,
  });

  useEffect(() => {
    virtualizer.measure();
  }, [rowHeight, gridCols, density, rows.length, virtualizer]);

  function change(p: Partial<typeof filters>) {
    if (p.version !== undefined) {
      detailSeq.current++;
      selectedDetail = undefined;
      selectedVariants = [];
      setDetail(undefined);
      setActiveVariants([]);
      setRows([]);
      setChecked([]);
    }
    const shouldResetScroll =
      p.query !== undefined ||
      p.category !== undefined ||
      p.kind !== undefined ||
      p.favorites !== undefined ||
      p.recent !== undefined ||
      p.width !== undefined ||
      p.height !== undefined ||
      p.version !== undefined ||
      p.dedupe !== undefined;
    Object.assign(filters, p, shouldResetScroll ? { scroll: 0 } : {});
    setFilter({ ...filters });
    if (shouldResetScroll) scrollEl?.scrollTo(0, 0);
  }

  function resetFilters() {
    change({
      query: '',
      kind: '',
      width: '',
      height: '',
      favorites: false,
      recent: false,
      category: 'ui',
    });
  }

  const search = useCallback(
    async (offset = 0) => {
      const id = ++requestSeq.current;
      if (offset) {
        if (loadingMoreRef.current) return;
        loadingMoreRef.current = true;
        setLoadingMore(true);
      } else {
        setSearching(true);
      }
      try {
        const { query, category, kind, dedupe } = filter;
        const subset = filter.recent ? recent : filter.favorites ? favorites : undefined;
        const data = await call('textures.search', {
          query,
          category,
          kind,
          version: filter.version || undefined,
          width: Number(filter.width) || undefined,
          height: Number(filter.height) || undefined,
          offset,
          limit: PAGE_SIZE,
          dedupe,
          ids: subset?.map((v) => Number(v.split(':')[1])),
        });
        if (id !== requestSeq.current) return;
        const items = subset
          ? data.filter((r) => subset.includes(r.version + ':' + r.assetId))
          : data;
        setRows((old) => (offset ? [...old, ...items] : items));
        setMore(data.length === PAGE_SIZE);
      } catch (e) {
        if (id === requestSeq.current) fail(String(e));
      } finally {
        if (offset) {
          loadingMoreRef.current = false;
          setLoadingMore(false);
        } else if (id === requestSeq.current) {
          setSearching(false);
        }
      }
    },
    [filter, recent, favorites, fail],
  );

  useEffect(() => {
    const timer = setTimeout(() => void search(0), 200);
    return () => {
      clearTimeout(timer);
      requestSeq.current++;
    };
  }, [
    filter.query,
    filter.category,
    filter.kind,
    filter.version,
    filter.width,
    filter.height,
    filter.favorites,
    filter.recent,
    filter.dedupe,
  ]);

  async function openDetail(
    row: TextureAsset,
    atlas = false,
    manual?: TextureFrame['region'],
    variantsOverride?: TextureAsset[],
  ) {
    const id = ++detailSeq.current;
    setLoadingDetail(true);
    const nextVariants =
      variantsOverride !== undefined
        ? variantsOverride
        : row.variants && row.variants.length > 1
          ? row.variants
          : activeVariants.some((v) => v.assetId === row.assetId && v.version === row.version)
            ? activeVariants
            : [];
    selectedVariants = nextVariants;
    setActiveVariants(nextVariants);
    try {
      const data = await call('textures.detail', {
        version: row.version,
        assetId: row.assetId,
        atlas,
        allowManual: true,
        manual,
      });
      if (detailSeq.current === id) {
        const key = data.version + ':' + data.assetId;
        const history = [key, ...recent.filter((v) => v !== key)].slice(0, 60);
        setRecent(history);
        localStorage.setItem('textures-recent', JSON.stringify(history));
        selectedDetail = data;
        setDetail(data);
        // Backfill measured dimensions into visible row/variant list immediately
        setRows((prev) =>
          prev.map((r) => {
            if (r.assetId === data.assetId && r.version === data.version) {
              return { ...r, width: data.width, height: data.height };
            }
            if (r.variants?.some((v) => v.assetId === data.assetId && v.version === data.version)) {
              return {
                ...r,
                variants: r.variants.map((v) =>
                  v.assetId === data.assetId && v.version === data.version
                    ? { ...v, width: data.width, height: data.height }
                    : v,
                ),
              };
            }
            return r;
          }),
        );
        if (nextVariants.length) {
          const updatedVariants = nextVariants.map((v) =>
            v.assetId === data.assetId && v.version === data.version
              ? { ...v, width: data.width, height: data.height }
              : v,
          );
          selectedVariants = updatedVariants;
          setActiveVariants(updatedVariants);
        }
      }
    } catch (e) {
      if (detailSeq.current === id) fail(String(e));
    } finally {
      if (detailSeq.current === id) setLoadingDetail(false);
    }
  }

  function closeInspector() {
    selectedDetail = undefined;
    selectedVariants = [];
    setDetail(undefined);
    setActiveVariants([]);
  }

  // Keyboard navigation across gallery cards + Esc to close inspector
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (lightboxOpen) return;
      const tag = (e.target as HTMLElement | null)?.tagName;
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
      if (e.key === 'Escape' && detail) {
        e.preventDefault();
        closeInspector();
        return;
      }
      if (!rows.length) return;
      const step =
        e.key === 'ArrowRight'
          ? 1
          : e.key === 'ArrowLeft'
            ? -1
            : e.key === 'ArrowDown'
              ? density === 'list'
                ? 1
                : gridCols
              : e.key === 'ArrowUp'
                ? density === 'list'
                  ? -1
                  : -gridCols
                : 0;
      if (!step) return;
      const curIdx = detail
        ? rows.findIndex(
            (r) =>
              r.assetId === detail.assetId ||
              r.variants?.some((v) => v.assetId === detail.assetId),
          )
        : -1;
      const nextIdx =
        curIdx < 0 ? 0 : Math.max(0, Math.min(rows.length - 1, curIdx + step));
      if (nextIdx !== curIdx && rows[nextIdx]) {
        e.preventDefault();
        void openDetail(rows[nextIdx]);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [rows, detail, density, gridCols, lightboxOpen]);

  async function doExportMaterial(selection: TextureSlot) {
    const frame = draft.rows.find((f) => f.id === materialFrame);
    if (!detail || !frame) return;
    try {
      const { path } = await call('app.pickDirectory', {});
      if (!path) return;
      const result = await call('textures.material', {
        assetId: detail.assetId,
        version: detail.version,
        id: draft.id,
        frame,
        selection,
        output: path,
      });
      if (!Array.isArray(result)) {
        fail(t('textures.exportedTo', '已导出至 {{path}}', { path: result.path }));
      }
    } catch (e) {
      fail(String(e));
    }
  }

  function requestExportMaterial(selection: TextureSlot) {
    setConfirmState({
      title: t('textures.res.exportMaterialTitle', '导出官方模型副本'),
      description: t(
        'textures.res.exportMaterialConfirm',
        '将在官方模型副本中替换贴图 {{texture}}，所有引用这张贴图的材质槽都会同步变化。是否继续选择导出目录？',
        { texture: selection.texture },
      ),
      confirmLabel: t('textures.res.chooseExportDir', '选择导出目录'),
      onConfirm: () => doExportMaterial(selection),
    });
  }

  const jobId = useJobStore((s) => s.order.find((id) => s.jobs[id]?.kind === 'textures') || '');
  const job = useJobStore((s) => s.jobs[jobId]);

  useEffect(() => {
    if (job?.artifacts?.operation === 'measure') void search(0);
  }, [job?.artifacts?.report]);

  async function runBatch(measure = false, retry?: string) {
    try {
      const output = measure ? undefined : (await call('app.pickDirectory', {})).path;
      if (!measure && !output) return;
      const assets = measure ? rows.filter((r) => !r.width) : checked;
      const started = await call(
        'textures.batch',
        retry
          ? { retry, output: output || undefined }
          : { assets, measure, output: output || undefined },
      );
      useJobStore.getState().upsertJob({
        ...started,
        label: measure
          ? t('textures.res.measureJob', '读取贴图尺寸')
          : t('textures.res.exportJob', '导出贴图原图'),
        kind: 'textures',
      });
    } catch (e) {
      fail(String(e));
    }
  }

  function requestBindCurrent() {
    if (!detail) return;
    const targetDetail = detail;
    setConfirmState({
      title: rebindingName
        ? t('textures.res.rebindConfirmTitle', '确认重新绑定目标')
        : t('textures.res.bindConfirmTitle', '确认按资源范围新建替换'),
      description: t(
        'textures.res.bindConfirmDesc',
        '资源范围将作用于游戏中所有同名、同尺寸且原图属性匹配的位置。若只需替换某一页面上的单个控件，请使用游戏内「拾取」功能。',
      ),
      confirmLabel: rebindingName
        ? t('textures.res.rebindConfirmBtn', '确认重新绑定')
        : t('textures.res.bindConfirmBtn', '确认全部位置'),
      tone: 'warn',
      onConfirm: () => {
        const { name, width, height, target, rect, border, texture } = targetDetail;
        bind(
          {
            id: crypto.randomUUID(),
            assetId: targetDetail.assetId,
            version: targetDetail.version,
            name,
            width,
            height,
            target,
            rect,
            border,
            pivot: targetDetail.pivot,
            ppu: targetDetail.ppu,
            texture,
            textureWidth: targetDetail.textureWidth,
            textureHeight: targetDetail.textureHeight,
            type: targetDetail.kind === 'Sprite' ? 'Sprite' : 'RawImage',
            scope: 'resource',
            all: 1,
            frames: [],
          },
          targetDetail.showingAtlas ? undefined : targetDetail.preview,
        );
      },
    });
  }

  function toggleChecked(row: TextureAsset) {
    setChecked((prev) =>
      prev.some((r) => r.assetId === row.assetId)
        ? prev.filter((r) => r.assetId !== row.assetId)
        : [...prev, row],
    );
  }

  const versionOptions = useMemo(() => {
    const cur = versions.find((v) => v.current);
    return [
      {
        value: '',
        label: cur
          ? `${t('textures.res.currentIndex', '当前索引')} · ${cur.label}`
          : t('textures.res.currentIndex', '当前索引'),
      },
      ...versions
        .filter((v) => !v.current)
        .map((v) => ({
          value: v.version,
          label: `${t('textures.res.historicalPrefix', '历史')} · ${v.label}`,
        })),
    ];
  }, [versions, t]);

  const kindOptions = useMemo(
    () => [
      { value: '', label: t('textures.res.allKinds', '全部类型') },
      { value: 'Sprite', label: 'Sprite' },
      { value: 'Texture2D', label: 'Texture2D' },
    ],
    [t],
  );

  const materialOptions = useMemo(
    () => [
      { value: '', label: t('textures.res.pickMaterialFrame', '选择已导入的替换素材…') },
      ...draft.rows
        .filter((r) => !r.error && !r.excluded)
        .map((r) => ({ value: r.id, label: `${r.name} (${r.width}×${r.height})` })),
    ],
    [draft.rows, t],
  );

  const nonUiCategories = useMemo(
    () => [
      { id: 'character', label: t('textures.cat.character', '角色') },
      { id: 'weapon', label: t('textures.cat.weapon', '武器') },
      { id: 'scene', label: t('textures.cat.scene', '场景材质') },
    ],
    [t],
  );

  const uiTags = useMemo(
    () => [
      { query: '', label: t('textures.res.tagAll', '全部 UI') },
      { query: 'activity', label: t('textures.tag.activity', '活动') },
      { query: 'signin', label: t('textures.tag.signin', '签到') },
      { query: 'mainhud', label: t('textures.tag.mainhud', '主界面') },
      { query: 'gacha', label: t('textures.tag.gacha', '卡池') },
      { query: 'shop', label: t('textures.tag.shop', '商店') },
      { query: 'avatar', label: t('textures.tag.avatar', '头像') },
      { query: 'portrait', label: t('textures.tag.portrait', '立绘') },
      { query: 'icon', label: t('textures.tag.icon', '图标') },
    ],
    [t],
  );

  const starKey = detail ? `${detail.version}:${detail.assetId}` : '';
  const isStarred = Boolean(starKey && favorites.includes(starKey));
  const unmeasuredCount = rows.filter((r) => !r.width).length;
  const foldedDuplicates = useMemo(
    () => rows.reduce((sum, r) => sum + Math.max(0, (r.variants?.length ?? 1) - 1), 0),
    [rows],
  );
  const advancedFilterCount =
    (filter.kind ? 1 : 0) +
    (filter.version ? 1 : 0) +
    (filter.width || filter.height ? 1 : 0);
  const hasActiveFilters = Boolean(
    filter.query || filter.kind || filter.width || filter.height || filter.favorites || filter.recent,
  );
  const activeNonUiLabel = nonUiCategories.find((c) => c.id === filter.category)?.label;

  const previewBgClass =
    previewBg === 'dark'
      ? 'tx-bg-dark'
      : previewBg === 'light'
        ? 'tx-bg-light'
        : 'tx-checker';

  if (targets.length) {
    return (
      <BatchReview
        targets={targets}
        draft={draft}
        append={append}
        fail={fail}
        cancel={() => setTargets([])}
      />
    );
  }

  return (
    <div className="tx-stack" style={{ flex: 1, minHeight: 0 }}>
      {rebindingName ? (
        <StudioCard tone="info" padding="9px 12px">
          <div className="tx-notice-row">
            <StatusPill tone="info">{t('textures.res.rebindingBadge', '重新绑定模式')}</StatusPill>
            <span className="tx-notice-text">
              {t(
                'textures.res.rebindingBanner',
                '正在为目标「{{name}}」重新选择原图，将保留当前已导入素材和播放设置。',
                { name: rebindingName },
              )}
            </span>
            {onCancelRebind ? (
              <Button size="small" appearance="subtle" onClick={onCancelRebind}>
                {t('textures.res.cancelRebind', '取消重绑')}
              </Button>
            ) : null}
          </div>
        </StudioCard>
      ) : null}

      <div className="tx-split">
        {/* Main Full-Width Visual Gallery Pane */}
        <section className="tx-panel tx-gallery-pane">
          <div className="tx-panel-head-col" style={{ gap: 7 }}>
            {/* Row 1: Search + Dedupe + Quick Collections + Advanced Filter + Non-UI Collapsed Toggle + View Density */}
            <div className="tx-row" style={{ gap: 6 }}>
              <div className="tx-search-box" style={{ flex: '1 1 220px', maxWidth: 380 }}>
                <SearchIcon size={13} className="lib-search-icon" />
                <input
                  value={filter.query}
                  placeholder={t('textures.res.searchPlaceholder', '搜索名称、路径、角色或活动…')}
                  onChange={(e) => change({ query: e.target.value })}
                />
                {filter.query ? (
                  <button
                    type="button"
                    className="tx-search-clear"
                    aria-label={t('common.clear', '清空')}
                    onClick={() => change({ query: '' })}
                  >
                    <CloseIcon size={11} />
                  </button>
                ) : null}
              </div>

              <button
                type="button"
                className="tx-chip"
                aria-pressed={filter.dedupe}
                title={t(
                  'textures.res.dedupeTip',
                  '自动折叠同名与不同分辨率/类型的重复资源，点击卡片可在右侧切换任意规格',
                )}
                onClick={() => change({ dedupe: !filter.dedupe })}
              >
                <CheckIcon size={11} />
                <span>{t('textures.res.dedupeBtn', '去重合并')}</span>
              </button>

              <button
                type="button"
                className="tx-chip"
                aria-pressed={filter.favorites}
                onClick={() => change({ favorites: !filter.favorites, recent: false })}
              >
                <StarIcon size={11} filled={filter.favorites} />
                <span>
                  {t('textures.res.favorites', '已收藏')}
                  {favorites.length > 0 ? ` ${favorites.length}` : ''}
                </span>
              </button>

              <button
                type="button"
                className="tx-chip"
                aria-pressed={filter.recent}
                onClick={() => change({ recent: !filter.recent, favorites: false })}
              >
                <RefreshIcon size={11} />
                <span>
                  {t('textures.res.recent', '最近查看')}
                  {recent.length > 0 ? ` ${recent.length}` : ''}
                </span>
              </button>

              <button
                type="button"
                className="tx-chip"
                aria-pressed={showAdvanced || advancedFilterCount > 0}
                onClick={() => setShowAdvanced((v) => !v)}
              >
                <SlidersIcon size={11} />
                <span>
                  {t('textures.res.moreFilters', '筛选')}
                  {advancedFilterCount > 0 ? ` · ${advancedFilterCount}` : ''}
                </span>
              </button>

              {/* Non-UI categories collapsed by default */}
              <button
                type="button"
                className="tx-chip"
                aria-pressed={showNonUiMenu || filter.category !== 'ui'}
                onClick={() => setShowNonUiMenu((v) => !v)}
              >
                <span>
                  {activeNonUiLabel
                    ? `${t('textures.res.nonUiPrefix', '非 UI')}：${activeNonUiLabel}`
                    : t('textures.res.nonUiToggle', '其他资源')}
                </span>
                <ChevronDownIcon size={11} />
              </button>

              <div className="tx-spacer" />

              <div className="studio-seg-group" role="group" aria-label={t('textures.res.viewMode', '视图密度')}>
                <button
                  type="button"
                  className={
                    density === 'compact' ? 'studio-seg-btn studio-seg-btn-active' : 'studio-seg-btn'
                  }
                  title={t('textures.res.densityCompact', '紧凑小图（一屏看更多）')}
                  onClick={() => change({ density: 'compact' })}
                >
                  <GridIcon size={12} />
                  <span>{t('textures.res.compactShort', '小图')}</span>
                </button>
                <button
                  type="button"
                  className={
                    density === 'comfortable'
                      ? 'studio-seg-btn studio-seg-btn-active'
                      : 'studio-seg-btn'
                  }
                  title={t('textures.res.densityComfortable', '清晰中图')}
                  onClick={() => change({ density: 'comfortable' })}
                >
                  <span>{t('textures.res.mediumShort', '中图')}</span>
                </button>
                <button
                  type="button"
                  className={
                    density === 'list' ? 'studio-seg-btn studio-seg-btn-active' : 'studio-seg-btn'
                  }
                  title={t('textures.res.densityList', '紧凑列表')}
                  onClick={() => change({ density: 'list' })}
                >
                  <ListIcon size={12} />
                  <span>{t('textures.res.listShort', '列表')}</span>
                </button>
              </div>
            </div>

            {/* Collapsible Non-UI Category Strip (collapsed by default!) */}
            {showNonUiMenu || filter.category !== 'ui' ? (
              <div className="tx-filter-drawer">
                <span className="tx-field-label">
                  {t('textures.res.nonUiDrawerLabel', '非 UI 资源分类（默认收起）')}
                </span>
                <button
                  type="button"
                  className="tx-chip"
                  aria-pressed={filter.category === 'ui'}
                  onClick={() => {
                    change({ category: 'ui', favorites: false, recent: false });
                    setShowNonUiMenu(false);
                  }}
                >
                  {t('textures.cat.ui', '游戏 UI')}
                </button>
                {nonUiCategories.map((cat) => (
                  <button
                    key={cat.id}
                    type="button"
                    className="tx-chip"
                    aria-pressed={filter.category === cat.id}
                    onClick={() => change({ category: cat.id, favorites: false, recent: false })}
                  >
                    {cat.label}
                  </button>
                ))}
                <div className="tx-spacer" />
                {filter.category === 'ui' ? (
                  <Button size="small" appearance="subtle" onClick={() => setShowNonUiMenu(false)}>
                    {t('textures.plugin.collapse', '收起')}
                  </Button>
                ) : (
                  <Button
                    size="small"
                    appearance="subtle"
                    onClick={() => {
                      change({ category: 'ui' });
                      setShowNonUiMenu(false);
                    }}
                  >
                    {t('textures.res.backToUi', '返回游戏 UI')}
                  </Button>
                )}
              </div>
            ) : null}

            {/* Collapsible Advanced Filter Row (Version / Type / Dimensions) */}
            {showAdvanced ? (
              <div className="tx-filter-drawer">
                <div style={{ width: 205 }}>
                  <StudioSelect
                    ariaLabel={t('textures.res.versionSelect', '游戏资源版本')}
                    value={filter.version}
                    options={versionOptions}
                    onChange={(val) => change({ version: val })}
                  />
                </div>
                <div style={{ width: 118 }}>
                  <StudioSelect
                    ariaLabel={t('textures.res.kindFilter', '资源类型')}
                    value={filter.kind}
                    options={kindOptions}
                    onChange={(val) => change({ kind: val })}
                  />
                </div>
                <div className="tx-dim-group">
                  <input
                    type="number"
                    min={1}
                    className="tx-num-input"
                    placeholder={t('textures.atlas.width', '宽')}
                    aria-label={t('textures.res.widthFilter', '资源宽度')}
                    value={filter.width}
                    onChange={(e) => change({ width: e.target.value })}
                  />
                  <span className="tx-muted">×</span>
                  <input
                    type="number"
                    min={1}
                    className="tx-num-input"
                    placeholder={t('textures.atlas.height', '高')}
                    aria-label={t('textures.res.heightFilter', '资源高度')}
                    value={filter.height}
                    onChange={(e) => change({ height: e.target.value })}
                  />
                </div>
                <span className="tx-muted">
                  {historical
                    ? t('textures.res.historicalHint', '历史版本只可浏览已有缓存。')
                    : t('textures.res.sizeHint', '按已读取的尺寸筛选，可先搜索再读取尺寸。')}
                </span>
                {advancedFilterCount > 0 ? (
                  <Button
                    size="small"
                    appearance="subtle"
                    onClick={() => change({ version: '', kind: '', width: '', height: '' })}
                  >
                    {t('textures.res.resetFilters', '重置筛选')}
                  </Button>
                ) : null}
              </div>
            ) : null}

            {/* Row 2: UI Quick Tag Chips + Summary Counts */}
            {filter.category === 'ui' ? (
              <div className="tx-row-between" style={{ gap: 6 }}>
                <div className="tx-tag-strip">
                  {uiTags.map((tag) => {
                    const active = tag.query === '' ? !filter.query : filter.query === tag.query;
                    return (
                      <button
                        key={tag.query || '__all__'}
                        type="button"
                        className="tx-chip"
                        aria-pressed={active}
                        onClick={() =>
                          change({
                            query: tag.query === '' ? '' : filter.query === tag.query ? '' : tag.query,
                          })
                        }
                      >
                        {tag.label}
                      </button>
                    );
                  })}
                </div>
                <div className="tx-row" style={{ gap: 6, flexShrink: 0 }}>
                  <span className="tx-muted tx-tabular">
                    {filter.dedupe && foldedDuplicates > 0
                      ? t('textures.res.countWithFolded', '显示 {{shown}} 项 · 已合并 {{folded}} 个重复规格', {
                          shown: rows.length,
                          folded: foldedDuplicates,
                        })
                      : t('textures.res.countShown', '显示 {{shown}} 项', { shown: rows.length })}
                  </span>
                </div>
              </div>
            ) : null}
          </div>

          {/* Virtualized Visual Gallery / List Viewport */}
          <div
            ref={setScrollEl}
            className="tx-scroll-flush"
            onScroll={(e) => {
              const el = e.currentTarget;
              filters.scroll = el.scrollTop;
              if (more && !loadingMoreRef.current && el.scrollTop + el.clientHeight >= el.scrollHeight - 280) {
                void search(rows.length);
              }
            }}
          >
            {searching && rows.length === 0 ? (
              <div className="tx-empty-state" style={{ minHeight: 280 }}>
                <Spinner size="small" />
                <Text size={200}>{t('textures.res.searching', '正在检索游戏资源…')}</Text>
              </div>
            ) : rows.length === 0 ? (
              <div className="tx-empty-state" style={{ minHeight: 280 }}>
                <div className="tx-empty-icon">
                  <SearchIcon size={18} />
                </div>
                <Text size={300} weight="semibold">
                  {t('textures.res.emptyTitle', '没有匹配的资源')}
                </Text>
                <Text size={200} className="tx-muted">
                  {hasActiveFilters
                    ? t('textures.res.emptyFilteredDesc', '尝试清空关键词或放宽尺寸与类型筛选。')
                    : t('textures.res.emptyNoIndexDesc', '请先在设置中配置游戏目录以建立本地索引。')}
                </Text>
                {hasActiveFilters ? (
                  <Button size="small" onClick={resetFilters}>
                    {t('textures.res.resetFilters', '重置筛选')}
                  </Button>
                ) : null}
              </div>
            ) : (
              <>
                <div style={{ height: virtualizer.getTotalSize(), position: 'relative' }}>
                  {virtualizer.getVirtualItems().map((v) => {
                    if (density === 'list') {
                      const row = rows[v.index];
                      if (!row) return null;
                      const isChecked = checked.some((r) => r.assetId === row.assetId);
                      const isSelected =
                        detail?.assetId === row.assetId ||
                        Boolean(row.variants?.some((vr) => vr.assetId === detail?.assetId));
                      const varCount = row.variants?.length ?? 1;
                      return (
                        <div
                          key={row.version + ':' + row.assetId}
                          className="tx-result-row"
                          style={{ transform: `translateY(${v.start}px)`, height: rowHeight }}
                        >
                          <input
                            type="checkbox"
                            className="tx-result-check"
                            checked={isChecked}
                            aria-label={row.name || row.target}
                            onChange={() => toggleChecked(row)}
                          />
                          <button
                            type="button"
                            className="tx-result-btn"
                            title={row.target}
                            aria-pressed={isSelected}
                            onClick={() => void openDetail(row)}
                          >
                            <Thumbnail row={row} className="tx-thumb-box" />
                            <span className="tx-result-info">
                              <span className="tx-row" style={{ gap: 6 }}>
                                <span className="tx-result-name">{row.name || row.target}</span>
                                {varCount > 1 ? (
                                  <StatusPill tone="info">×{varCount}</StatusPill>
                                ) : null}
                              </span>
                              <span className="tx-result-meta">
                                {row.kind}
                                {row.width ? ` · ${row.width} × ${row.height}` : ''} · {row.target}
                              </span>
                            </span>
                          </button>
                        </div>
                      );
                    }

                    const items = gridRows[v.index] || [];
                    return (
                      <div
                        key={v.index}
                        className="tx-gallery-row"
                        style={{
                          transform: `translateY(${v.start}px)`,
                          height: rowHeight,
                          gridTemplateColumns: `repeat(${gridCols}, minmax(0, 1fr))`,
                        }}
                      >
                        {items.map((row) => {
                          const isChecked = checked.some((r) => r.assetId === row.assetId);
                          const isSelected =
                            detail?.assetId === row.assetId ||
                            Boolean(row.variants?.some((vr) => vr.assetId === detail?.assetId));
                          const isFav = favorites.includes(`${row.version}:${row.assetId}`);
                          const varCount = row.variants?.length ?? 1;
                          return (
                            <div
                              key={row.version + ':' + row.assetId}
                              className="tx-gallery-card"
                              data-selected={isSelected ? '1' : undefined}
                              data-checked={isChecked ? '1' : undefined}
                              title={`${row.name}\n${row.target}`}
                              onClick={() => void openDetail(row)}
                            >
                              <div className="tx-gallery-stage tx-checker">
                                <Thumbnail row={row} />
                                <label
                                  className="tx-card-check"
                                  onClick={(e) => e.stopPropagation()}
                                >
                                  <input
                                    type="checkbox"
                                    checked={isChecked}
                                    aria-label={row.name || row.target}
                                    onChange={() => toggleChecked(row)}
                                  />
                                </label>
                                <div className="tx-card-badges">
                                  {varCount > 1 ? (
                                    <span
                                      className="tx-variant-badge"
                                      title={t('textures.res.variantCountTip', '合并了 {{count}} 个规格/分辨率变体', {
                                        count: varCount,
                                      })}
                                    >
                                      ×{varCount}
                                    </span>
                                  ) : null}
                                  {isFav ? (
                                    <span className="tx-fav-badge">
                                      <StarIcon size={10} filled />
                                    </span>
                                  ) : null}
                                </div>
                              </div>
                              <div className="tx-gallery-caption">
                                <span className="tx-gallery-name">{row.name || row.target}</span>
                                <span className="tx-gallery-meta">
                                  {row.width ? `${row.width}×${row.height}` : row.kind}
                                  {row.width ? ` · ${row.kind === 'Sprite' ? 'Sp' : 'Tex'}` : ''}
                                </span>
                              </div>
                            </div>
                          );
                        })}
                      </div>
                    );
                  })}
                </div>

                {more ? (
                  <div className="tx-row" style={{ justifyContent: 'center', padding: '10px 0' }}>
                    {loadingMore ? (
                      <div className="tx-loading-inline">
                        <Spinner size="tiny" />
                        <Text size={200}>{t('textures.res.loadingMore', '正在加载更多资源…')}</Text>
                      </div>
                    ) : (
                      <Button size="small" onClick={() => void search(rows.length)}>
                        {t('textures.res.loadMore', '加载更多')}
                      </Button>
                    )}
                  </div>
                ) : null}
              </>
            )}
          </div>

          {/* Slim Bottom Action Bar */}
          <div className="tx-footer-bar">
            {job?.error ? <div className="tx-error-text">{job.error}</div> : null}

            <div className="tx-row" style={{ gap: 6, width: '100%' }}>
              {job?.status === 'running' ? (
                <>
                  <Spinner size="tiny" />
                  <Text size={200}>{job.label}</Text>
                  <div className="tx-spacer" />
                  <Button size="small" onClick={() => void call('job.cancel', { jobId })}>
                    {t('textures.res.cancelJob', '取消任务')}
                  </Button>
                </>
              ) : (
                <>
                  <Button
                    size="small"
                    disabled={historical || unmeasuredCount === 0}
                    onClick={() => void runBatch(true)}
                  >
                    {t('textures.res.measureSizes', '读取尺寸 ({{count}})', {
                      count: unmeasuredCount,
                    })}
                  </Button>
                  {checked.length > 0 ? (
                    <>
                      <StatusPill tone="info">
                        {t('textures.res.selectedCount', '已选 {{count}} 项', {
                          count: checked.length,
                        })}
                      </StatusPill>
                      <Button size="small" appearance="subtle" onClick={() => setChecked([])}>
                        {t('textures.res.clearSelection', '取消选择')}
                      </Button>
                    </>
                  ) : null}
                  <div className="tx-spacer" />
                  <Button
                    size="small"
                    icon={<DownloadIcon size={12} />}
                    disabled={historical || !checked.length}
                    onClick={() => void runBatch(false)}
                  >
                    {t('textures.res.exportOriginal', '导出原图 ({{count}})', {
                      count: checked.length,
                    })}
                  </Button>
                  <Button
                    size="small"
                    appearance="primary"
                    disabled={
                      historical ||
                      !checked.length ||
                      checked.some((row) => row.category !== 'ui')
                    }
                    onClick={() => setTargets(checked)}
                  >
                    {t('textures.res.batchReplaceUi', '逐项替换 UI ({{count}})', {
                      count: checked.length,
                    })}
                  </Button>
                </>
              )}
            </div>

            {job?.artifacts?.report ||
            (job?.artifacts?.retry && Number(job.artifacts.pending) > 0) ? (
              <div className="tx-row" style={{ gap: 6, width: '100%' }}>
                {job?.artifacts?.report ? (
                  <Button
                    size="small"
                    appearance="subtle"
                    onClick={() => void call('app.openPath', { path: job.artifacts!.report })}
                  >
                    {t('textures.res.openReport', '打开报告 · 失败 {{count}}', {
                      count: Number(job.artifacts.failed ?? 0),
                    })}
                  </Button>
                ) : null}
                {job?.artifacts?.retry && Number(job.artifacts.pending) > 0 ? (
                  <Button
                    size="small"
                    onClick={() =>
                      void runBatch(job.artifacts?.operation === 'measure', job.artifacts?.retry)
                    }
                  >
                    {t('textures.res.retryPending', '重试未完成项 ({{count}})', {
                      count: Number(job.artifacts.pending ?? 0),
                    })}
                  </Button>
                ) : null}
              </div>
            ) : null}
          </div>
        </section>

        {/* Collapsible Right Detail Inspector Drawer (only shown when an asset is selected!) */}
        {detail ? (
          <aside className="tx-panel tx-inspector-drawer">
            <div className="tx-panel-head">
              <div className="tx-result-info">
                <div className="tx-row" style={{ gap: 6 }}>
                  <Text weight="semibold" size={300} className="tx-ellipsis" title={detail.name}>
                    {detail.name}
                  </Text>
                  {loadingDetail ? <Spinner size="extra-small" /> : null}
                </div>
                <div className="tx-row" style={{ gap: 4 }}>
                  <span className="tx-mono tx-muted tx-ellipsis" title={detail.target}>
                    {detail.target}
                  </span>
                  <button
                    type="button"
                    className="tx-search-clear"
                    title={t('textures.res.copyTarget', '复制资源路径')}
                    aria-label={t('textures.res.copyTarget', '复制资源路径')}
                    onClick={() => {
                      void navigator.clipboard
                        .writeText(detail.target)
                        .then(() => {
                          setCopiedPath(true);
                          window.setTimeout(() => setCopiedPath(false), 1500);
                        })
                        .catch((e) => fail(String(e)));
                    }}
                  >
                    {copiedPath ? <CheckIcon size={11} /> : <CopyIcon size={11} />}
                  </button>
                </div>
              </div>
              <div className="tx-row" style={{ gap: 5, flexShrink: 0 }}>
                <button
                  type="button"
                  className="tx-icon-toggle"
                  aria-pressed={isStarred}
                  title={
                    isStarred
                      ? t('textures.res.unfavorite', '取消收藏')
                      : t('textures.res.favorite', '收藏')
                  }
                  aria-label={
                    isStarred
                      ? t('textures.res.unfavorite', '取消收藏')
                      : t('textures.res.favorite', '收藏')
                  }
                  onClick={() => {
                    const values = isStarred
                      ? favorites.filter((v) => v !== starKey)
                      : [...favorites, starKey];
                    setFavorites(values);
                    localStorage.setItem('textures-stars', JSON.stringify(values));
                  }}
                >
                  <StarIcon size={14} filled={isStarred} />
                </button>
                <button
                  type="button"
                  className="tx-icon-toggle"
                  title={t('textures.res.closeInspector', '关闭详情面板（Esc）')}
                  aria-label={t('textures.res.closeInspector', '关闭详情面板（Esc）')}
                  onClick={closeInspector}
                >
                  <CloseIcon size={13} />
                </button>
              </div>
            </div>

            <div className="tx-scroll">
              <div className="tx-stack">
                {/* Resolution / Duplicate Variant Switcher */}
                {activeVariants.length > 1 ? (
                  <div className="tx-subcard">
                    <div className="tx-row-between">
                      <span className="tx-field-label">
                        {t('textures.res.variantsHeading', '同名 / 不同分辨率规格 ({{count}})', {
                          count: activeVariants.length,
                        })}
                      </span>
                      <StatusPill tone="info">{t('textures.res.variantsHint', '点击切换')}</StatusPill>
                    </div>
                    <div className="tx-variant-list">
                      {activeVariants.map((variant) => {
                        const isCur = variant.assetId === detail.assetId;
                        return (
                          <button
                            key={variant.version + ':' + variant.assetId}
                            type="button"
                            className="tx-variant-item"
                            aria-pressed={isCur}
                            title={variant.target}
                            onClick={() => void openDetail(variant, false, undefined, activeVariants)}
                          >
                            <div className="tx-row-between" style={{ width: '100%' }}>
                              <span className="tx-tabular" style={{ fontWeight: 600 }}>
                                {variant.width
                                  ? `${variant.width} × ${variant.height}`
                                  : t('textures.res.unmeasured', '未测尺寸')}
                              </span>
                              <StatusPill tone={variant.kind === 'Sprite' ? 'info' : 'neutral'}>
                                {variant.kind}
                              </StatusPill>
                            </div>
                            <span className="tx-mono tx-muted tx-ellipsis">
                              {variant.name} · {shortVariantPath(variant.target)}
                            </span>
                          </button>
                        );
                      })}
                    </div>
                  </div>
                ) : null}

                {/* Preview Stage with Background Mode & Zoom */}
                <div className="tx-stage-card">
                  <div className="tx-stage-label">
                    <div className="studio-seg-group">
                      <button
                        type="button"
                        className={
                          !detail.showingAtlas
                            ? 'studio-seg-btn studio-seg-btn-active'
                            : 'studio-seg-btn'
                        }
                        onClick={() => void openDetail(detail, false, undefined, activeVariants)}
                      >
                        {t('textures.res.viewOriginal', '原图')}
                      </button>
                      <button
                        type="button"
                        className={
                          detail.showingAtlas
                            ? 'studio-seg-btn studio-seg-btn-active'
                            : 'studio-seg-btn'
                        }
                        onClick={() => void openDetail(detail, true, undefined, activeVariants)}
                      >
                        {t('textures.res.viewAtlas', '整图')}
                      </button>
                    </div>
                    <div className="tx-row" style={{ gap: 4 }}>
                      <div className="studio-seg-group" role="group" aria-label={t('textures.res.previewBg', '预览底色')}>
                        {(
                          [
                            ['checker', t('textures.res.bgChecker', '格')],
                            ['dark', t('textures.res.bgDark', '深')],
                            ['light', t('textures.res.bgLight', '浅')],
                          ] as const
                        ).map(([bgKey, label]) => (
                          <button
                            key={bgKey}
                            type="button"
                            style={{ padding: '0 7px' }}
                            className={
                              previewBg === bgKey
                                ? 'studio-seg-btn studio-seg-btn-active'
                                : 'studio-seg-btn'
                            }
                            onClick={() => setPreviewBg(bgKey)}
                          >
                            {label}
                          </button>
                        ))}
                      </div>
                      <button
                        type="button"
                        className="tx-search-clear"
                        title={t('textures.res.zoomPreview', '大图查看')}
                        aria-label={t('textures.res.zoomPreview', '大图查看')}
                        onClick={() => setLightboxOpen(true)}
                      >
                        <MaximizeIcon size={12} />
                      </button>
                    </div>
                  </div>

                  <div
                    className={`tx-stage-viewport ${previewBgClass}`}
                    style={{ cursor: 'zoom-in', height: 'clamp(170px, 26vh, 280px)' }}
                    onClick={() => setLightboxOpen(true)}
                  >
                    {detail.showingAtlas && detail.atlasRegion ? (
                      <svg
                        className="tx-preview-media"
                        role="img"
                        aria-label={t('textures.res.atlasSelectionAlt', '图集中的选中区域')}
                        viewBox={`0 0 ${detail.textureWidth} ${detail.textureHeight}`}
                      >
                        <image
                          href={detail.preview}
                          width={detail.textureWidth}
                          height={detail.textureHeight}
                          preserveAspectRatio="none"
                        />
                        <rect
                          className="tx-outline"
                          transform={`scale(${detail.atlasRegion.scale ?? 1})`}
                          x={detail.atlasRegion.rect[0]}
                          y={detail.atlasRegion.rect[1]}
                          width={detail.atlasRegion.rect[2]}
                          height={detail.atlasRegion.rect[3]}
                        />
                      </svg>
                    ) : (
                      <img className="tx-preview-media" alt={detail.name} src={detail.preview} />
                    )}
                  </div>
                </div>

                {detail.regionError ? (
                  <StudioCard tone="warn" padding="10px 12px">
                    <div className="tx-stack-sm" role="alert">
                      <Text size={200}>
                        {t(
                          'textures.res.regionErrorMsg',
                          '无法自动还原子图：{{error}}。需先手动框选确认区域后才可绑定。',
                          { error: detail.regionError },
                        )}
                      </Text>
                      {!historical ? (
                        <div>
                          <AtlasRegion
                            id={draft.id}
                            frame={{
                              id: String(detail.assetId),
                              name: detail.name,
                              width: detail.textureWidth,
                              height: detail.textureHeight,
                              source: '',
                            }}
                            sheet={{
                              preview: detail.preview,
                              width: detail.width,
                              height: detail.height,
                            }}
                            apply={(region) => void openDetail(detail, false, region, activeVariants)}
                          />
                        </div>
                      ) : null}
                    </div>
                  </StudioCard>
                ) : null}

                <div className="tx-meta-grid">
                  <div className="tx-meta-item">
                    <span className="tx-meta-key">Texture2D</span>
                    <span className="tx-meta-val">
                      {detail.textureWidth} × {detail.textureHeight}
                    </span>
                  </div>
                  {detail.rect ? (
                    <div className="tx-meta-item">
                      <span className="tx-meta-key">Sprite Rect</span>
                      <span className="tx-meta-val">{detail.rect}</span>
                    </div>
                  ) : null}
                  <div className="tx-meta-item">
                    <span className="tx-meta-key">{t('textures.res.alphaBounds', '非透明区域')}</span>
                    <span className="tx-meta-val">{detail.alpha?.join(', ') || '—'}</span>
                  </div>
                  <div className="tx-meta-item">
                    <span className="tx-meta-key">{t('textures.res.border', '九宫格边框')}</span>
                    <span className="tx-meta-val">{detail.border || '—'}</span>
                  </div>
                </div>

                {detail.atlasRegion ? (
                  <div className="tx-subcard">
                    <div className="tx-row">
                      <StatusPill tone={detail.atlasRegion.manual ? 'info' : 'neutral'}>
                        {detail.atlasRegion.manual
                          ? t('textures.res.manualRegion', '手动确认区域')
                          : t('textures.res.baseRegion', '底图区域')}
                      </StatusPill>
                      <span className="tx-mono tx-muted">
                        {detail.atlasRegion.rect.join(', ')}
                      </span>
                    </div>
                    <div className="tx-muted tx-tabular">
                      {t('textures.res.atlasTransform', '偏移 {{offset}} · 逆时针 {{rot}}°', {
                        offset: detail.atlasRegion.offset.join(', '),
                        rot: detail.atlasRegion.rotation,
                      })}
                      {detail.atlasRegion.flip === 'horizontal'
                        ? ` · ${t('textures.res.flipH', '水平翻转')}`
                        : detail.atlasRegion.flip === 'vertical'
                          ? ` · ${t('textures.res.flipV', '垂直翻转')}`
                          : ''}
                    </div>
                  </div>
                ) : null}

                {!historical && ['character', 'weapon'].includes(detail.category) ? (
                  <div className="tx-subcard">
                    <Text weight="semibold" size={200}>
                      {t('textures.res.officialMaterials', '官方模型材质引用')}
                    </Text>
                    {!slots.length ? (
                      <Text size={200} className="tx-muted">
                        {t(
                          'textures.res.noOfficialModel',
                          '未定位到本地官方模型，请核对资源与材质槽。',
                        )}
                      </Text>
                    ) : (
                      <>
                        <StudioSelect
                          ariaLabel={t('textures.res.pickMaterialFrame', '选择已导入的替换素材')}
                          value={materialFrame}
                          options={materialOptions}
                          onChange={setMaterialFrame}
                        />
                        <div className="tx-stack-sm">
                          {slots.map((s, i) => (
                            <div key={i} className="tx-row-between">
                              <div className="tx-result-info">
                                <span className="tx-result-name" style={{ fontSize: 12 }}>
                                  {s.model}
                                </span>
                                <span className="tx-result-meta">
                                  {s.material} / {s.slot}
                                </span>
                              </div>
                              <Button
                                size="small"
                                disabled={!materialFrame}
                                onClick={() => requestExportMaterial(s)}
                              >
                                {t('textures.res.exportEffCopy', '导出 EFF 副本')}
                              </Button>
                            </div>
                          ))}
                        </div>
                      </>
                    )}
                  </div>
                ) : null}
              </div>
            </div>

            {!historical && !detail.regionError && detail.category === 'ui' ? (
              <div className="tx-footer-bar">
                <span className="tx-muted tx-tabular">
                  {t('textures.res.replaceSizeNote', '实际替换尺寸：{{w}} × {{h}}', {
                    w: detail.width,
                    h: detail.height,
                  })}
                </span>
                <Button
                  appearance="primary"
                  size="small"
                  icon={<PlusIcon size={13} />}
                  onClick={requestBindCurrent}
                >
                  {rebindingName
                    ? t('textures.res.rebindTargetBtn', '绑定到此资源')
                    : t('textures.res.newReplacement', '新建替换')}
                </Button>
              </div>
            ) : null}
          </aside>
        ) : null}
      </div>

      {/* Full-size Preview Lightbox */}
      <Dialog
        open={lightboxOpen && Boolean(detail)}
        onOpenChange={(_, data) => {
          if (!data.open) setLightboxOpen(false);
        }}
      >
        <DialogSurface className="tx-dialog-surface tx-dialog-lg">
          <DialogBody>
            <DialogTitle>
              <div className="tx-row-between">
                <div className="tx-row">
                  <span>{detail?.name}</span>
                  {detail ? (
                    <StatusPill tone="neutral">
                      {detail.width} × {detail.height} · {detail.kind}
                    </StatusPill>
                  ) : null}
                </div>
                <div className="studio-seg-group">
                  {(
                    [
                      ['checker', t('textures.res.bgCheckerFull', '棋盘格')],
                      ['dark', t('textures.res.bgDarkFull', '深色底')],
                      ['light', t('textures.res.bgLightFull', '浅色底')],
                    ] as const
                  ).map(([bgKey, label]) => (
                    <button
                      key={bgKey}
                      type="button"
                      className={
                        previewBg === bgKey
                          ? 'studio-seg-btn studio-seg-btn-active'
                          : 'studio-seg-btn'
                      }
                      onClick={() => setPreviewBg(bgKey)}
                    >
                      {label}
                    </button>
                  ))}
                </div>
              </div>
            </DialogTitle>
            <DialogContent>
              {detail ? (
                <div className={`tx-lightbox-stage ${previewBgClass}`}>
                  <img className="tx-preview-media" alt={detail.name} src={detail.preview} />
                </div>
              ) : null}
            </DialogContent>
          </DialogBody>
        </DialogSurface>
      </Dialog>

      <ConfirmDialog state={confirmState} onClose={() => setConfirmState(null)} />
    </div>
  );
}

function BatchReview({
  targets,
  draft,
  append,
  fail,
  cancel,
}: {
  targets: TextureAsset[];
  draft: TextureDraft;
  append: (rules: TextureRule[], rows: TextureFrame[]) => void;
  fail: (msg: string) => void;
  cancel: () => void;
}) {
  const { t } = useTranslation();
  const [rules, setRules] = useState<TextureRule[]>([]);
  const [rows, setRows] = useState<TextureFrame[]>([]);
  const [choice, setChoice] = useState('');
  const [fit, setFit] = useState<NonNullable<TextureFrame['fit']>>('contain');
  const [detail, setDetail] = useState<TextureDetail>();
  const [preview, setPreview] = useState('');
  const [loadingPreview, setLoadingPreview] = useState(false);

  const target = targets[rules.length];
  const sources = useMemo(
    () => [...draft.rows, ...rows].filter((r) => !r.error && !r.excluded),
    [draft.rows, rows],
  );
  const frame = sources.find((r) => r.id === choice);

  useEffect(() => {
    let live = true;
    setDetail(undefined);
    if (target) {
      void call('textures.detail', { assetId: target.assetId, version: target.version })
        .then((d) => {
          if (live) setDetail(d);
        })
        .catch((e) => {
          if (live) fail(String(e));
        });
    }
    return () => {
      live = false;
    };
  }, [target]);

  useEffect(() => {
    let live = true;
    setPreview('');
    if (!frame || !detail) {
      setLoadingPreview(false);
      return;
    }
    setLoadingPreview(true);
    void call('textures.preview', {
      id: draft.id,
      frame: { ...frame, fit },
      size: [detail.width, detail.height],
    })
      .then((src) => {
        if (live) setPreview(src);
      })
      .catch((e) => {
        if (live) fail(String(e));
      })
      .finally(() => {
        if (live) setLoadingPreview(false);
      });
    return () => {
      live = false;
    };
  }, [frame, fit, detail, draft.id]);

  async function importRows() {
    try {
      const result = await call('app.pickFile', { multiple: true });
      if (!result.path) return;
      const paths = 'paths' in result && Array.isArray(result.paths) ? result.paths : [result.path];
      const incoming = await call('textures.sources', { id: draft.id, paths });
      setRows((old) => [...old, ...incoming]);
      const errMsg = incoming
        .filter((r) => r.error)
        .map((r) => `${r.name}: ${r.error}`)
        .join(' · ');
      if (errMsg) fail(errMsg);
    } catch (e) {
      fail(String(e));
    }
  }

  function approve() {
    if (!detail || !frame || !preview) return;
    const { assetId, version, name, width, height, target: targetPath, rect, border, texture, kind } =
      detail;
    setRules([
      ...rules,
      {
        assetId,
        version,
        name,
        width,
        height,
        target: targetPath,
        rect,
        border,
        pivot: detail.pivot,
        ppu: detail.ppu,
        texture,
        textureWidth: detail.textureWidth,
        textureHeight: detail.textureHeight,
        id: crypto.randomUUID(),
        type: kind === 'Sprite' ? 'Sprite' : 'RawImage',
        scope: 'resource',
        all: 1,
        frames: [{ ...frame, fit }],
      },
    ]);
    setDetail(undefined);
    setChoice('');
    setPreview('');
    setFit('contain');
  }

  const sourceOptions = useMemo(
    () => [
      { value: '', label: t('textures.batch.pickSource', '为此目标选择替换素材…') },
      ...sources.map((r) => ({ value: r.id, label: `${r.name} · ${r.width} × ${r.height}` })),
    ],
    [sources, t],
  );

  const fitOptions = useMemo(
    () => [
      { value: 'contain', label: t('textures.fit.contain', '透明补边') },
      { value: 'crop', label: t('textures.fit.crop', '等比裁切') },
      { value: 'stretch', label: t('textures.fit.stretch', '拉伸') },
    ],
    [t],
  );

  const pct = Math.round((rules.length / Math.max(1, targets.length)) * 100);

  return (
    <section className="tx-panel" style={{ flex: 1 }}>
      <div className="tx-panel-head-col">
        <div className="tx-row-between">
          <div className="tx-row">
            <Text weight="semibold" size={400}>
              {t('textures.batch.title', '批量替换 UI')}
            </Text>
            <StatusPill tone="info">
              {t('textures.batch.progress', '已确认 {{done}} / {{total}}', {
                done: rules.length,
                total: targets.length,
              })}
            </StatusPill>
          </div>
          <Button size="small" onClick={cancel}>
            {t('textures.batch.cancelBack', '取消并返回')}
          </Button>
        </div>
        <div className="tx-progress-track">
          <div className="tx-progress-fill" style={{ width: `${pct}%` }} />
        </div>
      </div>

      <div className="tx-scroll">
        <div className="tx-stack">
          {target ? (
            <>
              <div className="tx-row-between">
                <div>
                  <Text weight="semibold" size={300}>
                    {target.name}
                  </Text>
                  <div className="tx-mono tx-muted">{target.target}</div>
                </div>
                {detail ? (
                  <StatusPill tone="neutral">
                    {detail.width} × {detail.height}
                  </StatusPill>
                ) : null}
              </div>

              <div className="tx-row">
                <Button size="small" icon={<PlusIcon size={13} />} onClick={() => void importRows()}>
                  {t('textures.batch.importMore', '导入多张素材')}
                </Button>
                <div style={{ flex: '1 1 220px', minWidth: 180 }}>
                  <StudioSelect
                    ariaLabel={t('textures.batch.pickSource', '为此目标选择替换素材')}
                    value={choice}
                    options={sourceOptions}
                    onChange={(val) => {
                      setChoice(val);
                      setPreview('');
                    }}
                  />
                </div>
                <div style={{ width: 120 }}>
                  <StudioSelect
                    ariaLabel={t('textures.mapping.fitPolicy', '尺寸策略')}
                    value={fit}
                    options={fitOptions}
                    onChange={(val) => {
                      setFit(val as NonNullable<TextureFrame['fit']>);
                      setPreview('');
                    }}
                  />
                </div>
              </div>

              <div className="tx-preview-pair">
                <div className="tx-stage-card">
                  <div className="tx-stage-label">
                    <span>{t('textures.originalRef', '原图参考')}</span>
                    {detail ? (
                      <span className="tx-tabular">
                        {detail.width} × {detail.height}
                      </span>
                    ) : null}
                  </div>
                  <div className="tx-stage-viewport tx-checker">
                    {detail ? (
                      <img className="tx-preview-media" src={detail.preview} alt={target.name} />
                    ) : (
                      <Spinner size="small" />
                    )}
                  </div>
                </div>
                <div className="tx-stage-card">
                  <div className="tx-stage-label">
                    <span>{t('textures.replacementPreview', '替换预览')}</span>
                    {frame ? <span className="tx-ellipsis">{frame.name}</span> : null}
                  </div>
                  <div className="tx-stage-viewport tx-checker">
                    {loadingPreview ? (
                      <Spinner size="small" />
                    ) : preview ? (
                      <img
                        className="tx-preview-media"
                        src={preview}
                        alt={t('textures.replacementPreview', '替换预览')}
                      />
                    ) : (
                      <Text size={200} className="tx-muted">
                        {t('textures.batch.selectToPreview', '选择替换素材以生成预览')}
                      </Text>
                    )}
                  </div>
                </div>
              </div>

              <div className="tx-row">
                <Button appearance="primary" disabled={!preview} onClick={approve}>
                  {t('textures.batch.confirmOne', '确认替换该资源所有匹配位置')}
                </Button>
              </div>
            </>
          ) : (
            <StudioCard tone="ok" padding="14px">
              <div className="tx-row-between">
                <Text weight="semibold" size={300}>
                  {t('textures.batch.allReady', '全部 {{count}} 项替换已核对完成', {
                    count: rules.length,
                  })}
                </Text>
                <Button
                  appearance="primary"
                  onClick={() =>
                    append(
                      rules,
                      rows.filter((row) => rules.some((r) => r.frames[0].id === row.id)),
                    )
                  }
                >
                  {t('textures.batch.applyAll', '将全部替换加入草稿')}
                </Button>
              </div>
            </StudioCard>
          )}

          {rules.length > 0 ? (
            <div className="tx-subcard">
              <span className="tx-field-label">
                {t('textures.batch.confirmedList', '已确认清单')}
              </span>
              <div className="tx-stack-sm">
                {rules.map((r) => (
                  <div key={r.id} className="tx-row-between">
                    <span style={{ fontSize: 12.5 }}>
                      <strong>{r.name}</strong> ← {r.frames[0].name}
                    </span>
                    <StatusPill tone="success">
                      {r.width} × {r.height}
                    </StatusPill>
                  </div>
                ))}
              </div>
            </div>
          ) : null}
        </div>
      </div>
    </section>
  );
}
